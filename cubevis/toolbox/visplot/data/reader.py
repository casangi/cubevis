"""XArrayReader — abstract base class and MSv4 backend.

``XArrayReader`` is the single data-access abstraction used by all
``visplot`` source classes.  It wraps either ``xarray-ms`` (for MSv2
files) or ``xradio`` (for MSv4 Zarr), and presents an identical
MSv4-structured DataTree interface to every layer above.

Key design principles
---------------------
* **No Bokeh dependency** — pure Python / xarray / Dask.
* **Accepts ``Axis`` members**, not bare strings, for all axis
  arguments; uses ``Axis.axis_type`` to dispatch the correct xarray
  operation (coordinate passthrough vs. derived computation).
* **Read-only** — flag persistence is entirely the ``FlagDB``'s
  responsibility; no write methods here.
* **Always includes metadata labels** — ``query_columns`` returns
  ``scan_name``, ``field_name``, ``baseline_antenna1_name``, and
  ``baseline_antenna2_name`` alongside the requested data so that
  layers above can annotate plots without a second round-trip.
* **Lazy / Dask-backed** — nothing is materialised until Datashader
  calls ``.compute()`` implicitly during aggregation.

Module layout
-------------
``XArrayReader``     — abstract base class (this file)
``MSv4Backend``      — xradio implementation (this file)
``MSv2Backend``      — xarray-ms/arcae implementation (msv2_backend.py)

References
----------
msvis_design.md §4.2 (XArrayReader), §4.6 (MSv4 coordinate model),
§6 (MSv2 I/O)
"""

from __future__ import annotations

import abc
import logging
from dataclasses import dataclass
import collections
import dataclasses
import os
import sys
import threading
import time
import uuid
import weakref
from typing import Optional, Union

from matplotlib.pyplot import axis
import numpy as np
import pandas as pd
import xarray as xr

from ..axes import Axis, AxisInfo, AxisType
from ..selection import SelectionSpec

log = logging.getLogger(__name__)


# ======================================================================
# Scatter render DTOs (2026-09)
# ======================================================================
#
# Replace the old dict[(Axis,pol), pd.DataFrame] query_columns() contract.
# See ScatterRenderResult's docstring for why: that contract shipped up
# to ~30,913,392 raw rows over the wire for a remote session (confirmed
# against a real MS), which outran dispatch_fast's 30s default timeout
# well before any bug in the encode/decode logic itself. Binning and
# shading now happen wherever query_columns() itself runs -- in-process
# for LocalVisibilityReader, in the worker subprocess for a remote
# session -- so only a small, bounded per-layer result crosses a
# process or wire boundary either way.

# ----------------------------------------------------------------------
# Colorize-by-axis (Part 3, 2026-09): axis -> per-row column name
# ----------------------------------------------------------------------
# Source of truth requested by visplot-colorize-by-axis-handoff-part3.md
# ("Build the Axis -> column name lookup table ... it doesn't exist yet
# -- the [What landed] table is the source of truth for what to put in
# it"). Mirrors that table exactly; do not hand-derive column names from
# an Axis elsewhere -- go through this dict (or ``colorizable_axes()``
# below) so a future column rename only has to happen here.
COLORIZE_AXIS_COLUMNS: dict[Axis, str] = {
    Axis.SCAN:        "scan_name",
    # Part 5b (2026-09): Field and Baseline.  Both are per-row
    # ``pandas.Categorical`` columns (small integer codes into a small
    # category list), NOT per-row strings -- see
    # ``XArrayReader._identity_categoricals`` for why, and for what it
    # costs.  The dict's order is the axis picker's order.
    Axis.FIELD:       "field_name",
    Axis.ANTENNA1:    "baseline_antenna1_name",
    Axis.ANTENNA2:    "baseline_antenna2_name",
    Axis.BASELINE:    "baseline_name",
    Axis.CORRELATION: "polarization",
    Axis.SPW:         "spw",
}

DEGENERATE_COLORIZE_AXES: frozenset = frozenset({Axis.CORRELATION})
"""Colorizable axes that can never show more than one category on a
single layer.

``ScatterLayerSpec.polarization`` is a scalar -- a layer already plots
exactly one polarization -- so a per-row ``polarization`` column is
always exactly one category for that layer (see the design doc's §4.1
finding). The column is real and correctly populated (kept for
uniformity with the other axes, and it costs nothing), so rendering it
works fine; it just never shows more than one legend entry. Left as a
flag rather than removed from ``COLORIZE_AXIS_COLUMNS`` -- Part 4's
call whether a degenerate axis is worth excluding from the axis-picker
UI (a `ScatterLayerSpec` field is not the right place to hide it, since
"never useful for one layer" is a UI-plumbing statement, not a data
statement -- see visplot-colorize-by-axis-handoff-part3.md's "Axes
dropped or deferred" section).
"""


CATEGORY_PRIORITIES: tuple[str, ...] = ("rarest", "majority")
"""How a categorical layer resolves a pixel that several categories share.

A pixel of the display canvas routinely holds samples from more than one
category (every scan of a baseline lands in the same UV column; every
antenna's amplitudes overlap at a given time).  The image can show only
one color there, so *something* has to decide which -- and the two
sensible answers serve different questions, which is why this is a
choice rather than a fixed rule:

``"rarest"`` (default)
    The category with the **smallest population over the whole current
    selection** wins, whatever the per-pixel counts are.  Guarantees a
    small group -- the one deviant antenna, the one odd scan -- is never
    buried under a large one, at any density.  The order is a property of
    the selection, not of the viewport, so it does not flip as the user
    pans and zooms.  Answers "what is present here?".
``"majority"``
    The category with the **most samples in that pixel** wins.  Answers
    "what dominates here?", and is what this module did before the
    setting existed.

Both are derived from the same per-pixel count aggregation, so the choice
costs nothing extra to compute (measured; see the Part 5a notes).  Neither
ever blends: every pixel is exactly one legend color.
"""

DEFAULT_CATEGORY_PRIORITY = "rarest"

EXCLUDED_DISPLAYS: tuple[str, ...] = ("hide", "gray")
"""What a categorical layer does with the values the user left unchecked.

``"hide"`` (default; what excluded values always did)
    Not drawn at all.
``"gray"`` (Part 5b, "highlight mode")
    Drawn in one neutral gray under every colored category, as the
    context the highlighted values sit in.  Strictly opt-in (Part 5c).  It
    earns its place when a categorical layer stands alone or every layer is
    categorical: with 210 baselines you cannot color them all usefully, but
    you can color the two or three you care about and still see where every
    other sample lies (PlotMS cannot do this -- it can only re-select).  In a
    panel that also has a continuous layer the context is redundant -- that
    layer already draws all the data -- and gray over it only muddies it.

The gray group is an ordinary last entry in ``categories`` /
``category_colors`` / ``category_members`` (label ``OTHER_CATEGORY_LABEL``,
its members being the unchecked values present in the data), so the
legend, hover titles and PNG export show it with no special handling.  Only
the shading knows it must always lose to a real category.
"""

DEFAULT_EXCLUDED_DISPLAY = "hide"

HIGH_CARDINALITY_THRESHOLD = 20
"""An axis with more distinct values than this cannot be colored value-by-value
(the render bins them -- see ``_scatter_render.CATEGORY_CAP``, which this MUST
equal; a test pins that).  The GUI uses it to choose sensible defaults for
such an axis: a hint that the values share the palette and how to narrow them
(Part 5c: every axis, including these, starts with all values checked)."""

OTHER_CATEGORY_LABEL = "Other (not selected)"
OTHER_CATEGORY_COLOR = "#8c8fa1"
OTHER_CATEGORY_ALPHA = 120
"""Neutral gray, at ~47% opacity so the context recedes behind the opaque
highlighted colors.  Not a palette gray (``#7f7f7f``/``#c7c7c7`` are in the
categorical palette), so it cannot be mistaken for a real category's color.
The client scales it by the user's layer alpha (see
``VisibilityScatter._collapse_and_composite``)."""


def colorizable_axes() -> tuple[Axis, ...]:
    """``Axis`` members with a real per-row column to colorize by.

    Convenience for Part 4's axis-picker UI -- built from
    ``COLORIZE_AXIS_COLUMNS`` so the picker's options and the render
    path's column lookup can never drift apart. Does not exclude
    ``DEGENERATE_COLORIZE_AXES``; a UI can consult that set separately
    if it wants to warn about or omit a degenerate choice.
    """
    return tuple(COLORIZE_AXIS_COLUMNS)


@dataclass(frozen=True)
class ScatterLayerSpec:
    """One layer's rendering parameters, as ``query_columns`` needs them.

    Deliberately NOT ``VisibilityScatter.ScatterLayer`` itself --
    ``XArrayReader`` subclasses live in the data layer and must not
    import upward from the widget layer. ``VisibilityScatter``
    constructs one of these per ``ScatterLayer`` at the call site
    (``label`` and other widget-only fields are dropped).

    A plain frozen dataclass of JSON-primitive/Enum/tuple fields --
    round-trips via ``cubevis.utils._conversion``'s existing generic
    dataclass wire support with no new registration needed.

    ``alpha`` is carried through even though the actual opacity blend
    happens client-side (see ``ScatterLayerRender``): it is used only
    by ``compute_canvas_size`` to exclude a hidden (``alpha <= 0``)
    layer from the shared adaptive canvas-size estimate, matching
    ``VisibilityScatter._compute_canvas_size``'s pre-redesign behavior.
    It does NOT skip shading a hidden layer (see
    ``_scatter_render.render_layer``'s 2026-09 correction note) --
    that would leave nothing cached for
    ``VisibilityScatter.set_alpha()`` to un-hide without a backend call.

    ``coloring``/``colorize_axis`` (Part 3, 2026-09): select
    colorize-by-axis. ``coloring`` is a string, not a bool, on purpose
    -- see the design doc's §7.7 touchpoint: Part 6's color-source-
    column capability (``coloring="statistical"``, added 2026-09 --
    settled from that touchpoint's own placeholder name, "computed")
    needed a third value alongside ``"continuous"``/``"categorical"``,
    and a two-state boolean would have needed a real rework to grow a
    third state later. ``scaling``/``scaling_*``/``cmap`` keep their
    existing continuous-coloring meaning when ``coloring="continuous"``
    (the default, so every pre-Part-3 caller is unaffected) -- and,
    deliberately reused rather than duplicated, the SAME meaning again
    when ``coloring="statistical"``, just applied to the decoupled color
    source (see ``_scatter_render.render_layer``'s own "statistical"
    branch) instead of the plotted Y column; the design doc's §4.3 keeps
    ``"categorical"`` mutually exclusive with the other two, not
    combinable, so nothing here reads ``scaling``/``scaling_*`` when
    ``coloring="categorical"``.

    ``cmap`` is reused, not duplicated, for the categorical case: an
    ordered, already-theme-conditioned set of discrete colors (e.g.
    ``palettes.categorical_cmap(...)``) rather than a gradient --
    assigned to categories in sorted order, cycling modulo its length
    exactly the way ``palettes.scatter_cmaps()`` already documents for
    per-layer ramp assignment. This mirrors the existing division of
    labour (the widget resolves a palette *name* to concrete hex
    colors and hands the backend/render path already-concrete colors;
    ``_scatter_render.py`` never imports ``palettes.py``) rather than
    adding a second, mode-specific palette field.

    ``coloring="statistical"`` (Part 6, 2026-09): colors an existing
    continuous layer BY the per-baseline Z-Score (visplot-colorize-by-
    axis-design.md §7.4) instead of by the plotted Y column itself --
    ``y_axis``/``polarization`` still say what's PLOTTED (e.g. Amplitude
    vs. Time stays Amplitude vs. Time); only the COLOR comes from the
    Z-Score. Needs no new field of its own: ``colorize_axis``/
    ``excluded_categories`` stay rejected here exactly as they are for
    ``"continuous"`` (both fall through the same "not categorical" else
    branch below), and ``scaling``/``scaling_*``/``cmap`` are reused
    unchanged for the color source's own display (continuous gradient or
    ``scaling="threshold"``), per the paragraph above. The actual Z-Score
    computation and the merge that attaches it to a layer plotting
    something else both happen in ``MSv2Backend.query_columns`` (see
    that method's own "statistical" handling) -- not here; this class
    only needs to accept the mode and stay out of its way.

    ``colorize_axis`` must be one of ``COLORIZE_AXIS_COLUMNS`` and must
    (only) be set when ``coloring="categorical"`` -- validated eagerly
    in ``__post_init__`` so a Part 4 wiring bug surfaces at
    ``ScatterLayerSpec`` construction, not three calls later inside
    ``_scatter_render.render_layer``.

    ``excluded_categories`` (Part 5, 2026-09): raw per-sample values
    (e.g. individual antenna names -- not a post-binning display label
    like a bucketed range) to leave out of both the render and the
    returned ``categories``/``category_colors``/``category_members``.
    Raw, not display, values because the checklist that populates this
    is built from cheap, already-cached ``IdentityTables`` metadata
    (the widget layer's own "similar to SPW" enumeration -- see
    ``VisibilityScatter.colorize_controls()``), which only ever
    enumerates individual real values, never how a particular render
    will eventually bucket them (see ``_resolve_categories``'s
    docstring for the full reasoning). Only meaningful when
    ``coloring="categorical"`` -- validated the same way
    ``colorize_axis`` is, and for the same reason: a continuous layer
    has no categories to exclude, so a non-empty value here on one
    would silently do nothing rather than surface the caller's mistake.
    A tuple, not a ``frozenset``, so this round-trips over the same
    JSON-primitive wire support as every other field here; converted to
    a set only where membership testing actually happens
    (``_resolve_categories``).

    ``category_priority`` (Part 5a, 2026-09): which category a pixel
    shows when several share it -- one of ``CATEGORY_PRIORITIES``; see
    that constant's docstring for what each means.  Unlike
    ``excluded_categories`` it is *not* rejected on a continuous layer:
    it carries a default in both modes, so "non-default on a continuous
    layer" is not a distinguishable mistake, and it is simply unused
    there.  Validated by value only.

    ``excluded_display`` (Part 5b): ``"hide"`` or ``"gray"`` -- what to do
    with ``excluded_categories``; see ``EXCLUDED_DISPLAYS``.  Same
    validation-by-value-only rule as ``category_priority``.
    """
    y_axis:        Axis
    polarization:  str
    cmap:          tuple[str, ...]
    alpha:         float = 1.0
    scaling:       str   = "eq_hist"
    scaling_alpha: float = 10.0
    scaling_gamma: float = 1.0
    scaling_vmin:  Optional[float] = None
    scaling_vmax:  Optional[float] = None
    coloring:      str = "continuous"
    colorize_axis: Optional[Axis] = None
    excluded_categories: tuple[str, ...] = ()
    category_priority: str = DEFAULT_CATEGORY_PRIORITY
    excluded_display: str = DEFAULT_EXCLUDED_DISPLAY

    def __post_init__(self) -> None:
        if self.coloring not in ("continuous", "categorical", "statistical"):
            raise ValueError(
                "ScatterLayerSpec.coloring must be 'continuous', "
                f"'categorical', or 'statistical', got {self.coloring!r}"
            )
        if self.excluded_display not in EXCLUDED_DISPLAYS:
            raise ValueError(
                "ScatterLayerSpec.excluded_display must be one of "
                f"{EXCLUDED_DISPLAYS!r}, got {self.excluded_display!r}"
            )
        if self.category_priority not in CATEGORY_PRIORITIES:
            raise ValueError(
                "ScatterLayerSpec.category_priority must be one of "
                f"{CATEGORY_PRIORITIES!r}, got {self.category_priority!r}"
            )
        if self.coloring == "categorical":
            if self.colorize_axis is None:
                raise ValueError(
                    "ScatterLayerSpec.coloring='categorical' requires "
                    "colorize_axis to be set"
                )
            if self.colorize_axis not in COLORIZE_AXIS_COLUMNS:
                raise ValueError(
                    f"Axis.{self.colorize_axis.name} is not a "
                    "colorizable axis -- see COLORIZE_AXIS_COLUMNS"
                )
            if not self.cmap:
                raise ValueError(
                    "ScatterLayerSpec.coloring='categorical' requires "
                    "a non-empty cmap (the per-category color set)"
                )
        else:
            if self.colorize_axis is not None:
                raise ValueError(
                    "ScatterLayerSpec.colorize_axis is only valid when "
                    "coloring='categorical'"
                )
            if self.excluded_categories:
                raise ValueError(
                    "ScatterLayerSpec.excluded_categories is only valid "
                    "when coloring='categorical'"
                )


@dataclass(frozen=True)
class AntennaZScoreSummary:
    """Slice 2's per-antenna quantitative readout (visplot-colorize-by-
    axis-design.md §7.6, §7.10): sample count, median score, and
    fraction over threshold, for whichever single antenna the current
    selection names -- computed once per eligible layer's own Z-Score
    values, never a qualitative verdict (§7.2's own explicit
    requirement: "present statistics, not a verdict").

    Deliberately shows several numbers side by side rather than
    collapsing to one, per the design doc's own resolution of the
    per-antenna-color question: this needs no color of its own (Slice
    1's per-baseline "statistical" coloring already covers that,
    narrowed by whatever selection antenna iteration applies -- see
    ``ScatterLayerSpec.coloring``'s own docstring), only a readout.

    Attributes
    ----------
    antenna_name : str
        The one antenna this summary is FOR -- resolved from
        ``SelectionSpec.antenna_names`` naming exactly one antenna
        (see ``MSv2Backend.query_columns``'s own antenna-summary
        handling for exactly which selections qualify).
    count : int
        Number of finite Z-Score samples this summary was computed
        from. Zero, not a missing summary, when a layer is eligible
        (carries Z-Score data, exactly one antenna selected) but every
        sample happened to be non-finite -- ``median_score``/
        ``fraction_over_threshold`` are ``None`` in that case, matching
        how ``compute_baseline_zscore`` itself reports "nothing to
        show" via NaN rather than raising.
    median_score : float | None
        Median of the finite Z-Score samples, or ``None`` when
        ``count == 0``.
    fraction_over_threshold : float | None
        Fraction of the finite samples strictly greater than
        ``threshold``, or ``None`` when ``count == 0``.
    threshold : float
        The cutoff this summary was computed against -- see
        ``_scatter_render.compute_antenna_zscore_summary``'s own
        docstring for where this comes from (the layer's own
        ``scaling_vmin`` when set, else the literature-standard 3.5).
        Carried here, not just implied, so the info-panel text can
        report which threshold produced the fraction shown -- a bare
        percentage with no stated cutoff would be a number with no way
        to judge its own meaning.
    """
    antenna_name:              str
    count:                     int
    median_score:              Optional[float]
    fraction_over_threshold:   Optional[float]
    threshold:                 float


@dataclass(frozen=True)
class ScatterLayerRender:
    """One layer's rendered result from ``query_columns``.

    ``image`` carries Datashader's own per-pixel occupancy alpha (via
    ``tf.shade(..., min_alpha=...)``), deliberately NOT yet collapsed
    to a single density-derived opacity value.  (Categorical layers,
    Part 5a: every occupied pixel is fully opaque -- alpha 255 -- and the
    client's density-based collapse deliberately skips them; only the
    user's own layer alpha applies.  See ``_scatter_render._priority_shade``.) That collapse
    (``layer_alpha = auto_alpha * lyr.alpha``, where ``auto_alpha``
    derives from ``n_in_view`` and the canvas pixel count) is cheap
    and stays client-side -- it's what keeps
    ``VisibilityScatter.set_alpha()`` a free, no-requery operation,
    exactly as it is today.

    ``hist_counts``/``hist_edges`` and ``mapping_x``/``mapping_u`` are
    computed against the *true* per-sample reference population (the
    real column values, filtered to the viewport for
    ``color_mode="local"``) -- not an approximation from the binned
    agg -- because this is the one place that population still exists.
    They feed ``VisibilityScatter.histogram()``/``colormap_controls()``
    and ``_bands_with_mappings()``'s ``ScalarMapping`` respectively;
    reconstruct the latter via
    ``ScalarMapping(mapping_x, mapping_u, lyr.scaling)``.
    """
    image:       np.ndarray             # HxW uint32 RGBA
    n_in_view:   int
    skip_reason: Optional[str]
    peak_value:  Optional[float]
    hist_counts: Optional[np.ndarray]
    hist_edges:  Optional[np.ndarray]
    mapping_x:   Optional[np.ndarray]
    mapping_u:   Optional[np.ndarray]

    # ---- hover-probe redesign piece 2 (2026-09) -------------------- #
    # A second, much coarser per-bin grid of native-coordinate ranges,
    # computed alongside `image` in the same render (see
    # `_scatter_render.render_layer`'s `probe_grid_max_cells` handling).
    # Six 2D float arrays, all shaped (id_grid_height, id_grid_width) --
    # min/max of (time, baseline_id, frequency) for whatever samples
    # landed in each coarse bin. `None` (all six) when this layer had no
    # samples at all (skip_reason set) -- there is nothing to grid.
    #
    # Deliberately a SEPARATE, coarser canvas from `image`, not a reuse
    # of the display resolution: the whole point (see
    # XArrayReader.query_columns' `probe_grid_max_cells` docstring) is
    # that this only has to narrow a hover to "roughly this range", so a
    # ~64x48 grid keeps the extra payload to tens of KB even when the
    # display canvas itself is much larger. `id_grid_x_range`/
    # `id_grid_y_range` are carried explicitly rather than assumed equal
    # to the layer's own display range, since a per-layer local
    # color_mode range can differ from what was actually binned here --
    # this grid is always binned over the SAME (x0,x1,y0,y1) the display
    # image used, but recording it explicitly avoids ever having to
    # assume that alignment holds if this ever changes.
    id_grid_t_lo:    Optional[np.ndarray] = None
    id_grid_t_hi:    Optional[np.ndarray] = None
    id_grid_bl_lo:   Optional[np.ndarray] = None
    id_grid_bl_hi:   Optional[np.ndarray] = None
    id_grid_freq_lo: Optional[np.ndarray] = None
    id_grid_freq_hi: Optional[np.ndarray] = None
    id_grid_x_range: Optional[tuple[float, float]] = None
    id_grid_y_range: Optional[tuple[float, float]] = None
    # Coarse per-bin mean value (same grid, same summary() pass as the
    # six ranges above) -- added so a local hover can report an
    # approximate reading alongside coarse identity, matching what the
    # pre-redesign per-hover backend call used to provide for both at
    # once. Deliberately the mean of the SAME quantity `image` shades
    # (lyr's y-axis quantity), not a separate concept -- "coarse but
    # free" for both value and identity together, with
    # probe_scatter_region (click-to-exact) remaining the source of an
    # exact reading, exactly as it already is for identity.
    id_grid_value:   Optional[np.ndarray] = None

    # ---- colorize-by-axis (Part 3, 2026-09) ------------------------- #
    # Populated only when this layer rendered with
    # ``ScatterLayerSpec.coloring == "categorical"`` (``None``, all
    # three, for a continuous layer or a skipped/empty categorical one
    # -- see ``_scatter_render.render_layer``'s no-data-available skip
    # path, which reports through the existing ``skip_reason``
    # mechanism rather than adding a second one here; there is no
    # longer a cardinality-cap skip reason -- see ``category_members``
    # below and ``_scatter_render.CATEGORY_CAP``'s docstring).
    #
    # ``categories`` is the full, sorted, DISPLAY set for this layer's
    # ``colorize_axis`` in the CURRENT SELECTION -- not narrowed to the
    # current viewport, and not necessarily the raw distinct values
    # themselves (see ``category_members``). Category-to-color
    # assignment (``category_colors``) is keyed off this same list, in
    # this same order, precisely so a pan/zoom re-render (a new
    # viewport, same selection) cannot reassign an already-shown
    # category to a different color -- see
    # ``_scatter_render._resolve_categories``'s docstring for why
    # viewport-scoping this would be a real (if subtle) correctness
    # bug, not a cosmetic one.
    #
    # ``category_colors`` maps each entry of ``categories`` to the hex
    # color ``image`` actually used for it -- Part 4's legend widget
    # and PNG-export swatches are the intended readers; this is the
    # "categorical palette" artifact the design doc's Part 3 scope
    # calls for, carried on the render result rather than recomputed
    # by the caller (which has no access to ``lyr.cmap``'s modulo-
    # cycling once a layer's category count exceeds its color count).
    #
    # ``category_members`` maps each entry of ``categories`` to the
    # tuple of RAW underlying values it represents -- always a 1-tuple
    # containing just that value when the real distinct-value count was
    # within ``CATEGORY_CAP`` (the common case), or several real values
    # grouped into one contiguous bucket (see
    # ``_scatter_render._bin_categories``) when it wasn't -- e.g. an
    # ngVLA-scale antenna axis with 263 real antennas renders at most
    # ``CATEGORY_CAP`` buckets like ``"DA05\u2013DA19"``, each mapping
    # to the ~13 real antenna names it covers. Always populated
    # alongside ``categories`` on a successful render -- deliberately
    # NOT ``None`` in the unbucketed case, so a consumer never needs to
    # branch on "was this binned?" before using it; checking
    # ``len(category_members[cat]) > 1`` per entry answers that already
    # where it matters (e.g. a legend tooltip listing real members).
    # Bucketing a bird's-eye view like this does not cost any real
    # per-point diagnostic power: identifying the actual antenna/scan/
    # SPW under the cursor for any given rendered point already goes
    # through the exact per-row identity mechanism (``IdentityTables``/
    # the hover-probe id grid above/``probe_scatter_region``), never
    # through decoding a pixel's color back into a category -- so a
    # bucketed color only limits how many colors are shown side by
    # side in one glance, not what can be found out about any one point.
    categories:       Optional[tuple[str, ...]] = None
    category_colors:  Optional[dict[str, str]] = None
    category_members: Optional[dict[str, tuple[str, ...]]] = None

    # ---- Slice 2 per-antenna readout (Part 6, 2026-09) --------------- #
    # Populated only when BOTH hold: this layer carries Z-Score data
    # (``y_axis == Axis.Z_SCORE`` directly, or ``coloring ==
    # "statistical"``), AND the current selection's own
    # ``antenna_names`` names exactly one antenna -- see
    # ``MSv2Backend.query_columns``'s own antenna-summary handling for
    # the exact eligibility check. ``None`` otherwise: a continuous/
    # categorical layer, a Z-Score layer with no antenna narrowed down,
    # or multiple antennas selected at once (matches
    # ``_antenna_iteration_position``'s own "exactly one" requirement
    # on the widget side, computed independently here from
    # ``SelectionSpec`` alone -- no dependency on the widget layer's own
    # ``meta``/``antenna_str`` state).
    antenna_summary: Optional[AntennaZScoreSummary] = None

    # ---- two-level (Level-1/Level-2) scatter rendering (2026-09) ---- #
    # Populated only when ``query_columns(ref_scale=...)`` was given a
    # non-None ``ref_scale`` -- see that parameter's docstring. ``None``
    # on every call before this feature existed, and on any call that
    # doesn't request it (a plain re-render with no interest in caching
    # a reference, e.g. a one-off PNG export at an already-known
    # viewport). See ``ScatterLayerReference`` below for what it holds
    # and the scatter two-level rendering handoff notes (2026-09) for
    # the full design.
    reference: Optional["ScatterLayerReference"] = None


@dataclass(frozen=True)
class ScatterLayerReference:
    """One layer's cached reference structures for LOCAL (Level-1)
    pan/zoom resampling -- everything ``VisibilityScatter`` needs to
    redraw a new viewport with no backend call, provided the viewport
    doesn't need finer resolution than this reference has (see
    ``needs_level2_requery``).

    Built once per backend call that requests it (an axis/selection
    change, or a Level-2 re-query -- never a Level-1 resample itself,
    which by construction makes no backend call) -- see the scatter
    two-level rendering handoff notes §1 for why this must live and be
    resampled client-side (``VisibilityRaster``'s own ``self._agg``
    precedent), not backend-side.

    Exactly one of ``ref_agg``/``ref_cube`` is set for a layer with
    data (continuous vs. categorical, mirroring ``ScatterLayerRender``'s
    own image-producing branch in ``_scatter_render.render_layer``);
    both are ``None``, and ``skip_reason`` is set, for a layer with none
    (mirrors ``ScatterLayerRender.skip_reason``'s own convention exactly
    -- a caller can check this one field the same way).

    ``ref_x_range``/``ref_y_range`` -- the extent this reference was
    built over. This is the OUTER bound for Level-1: a requested
    viewport reaching outside it has no aggregated data to resample from
    at all (not merely "coarser than needed") and must fall back to
    Level-2 regardless of cell size -- see ``needs_level2_requery``.

    ``ref_agg`` -- mean(y) aggregation, an ``xr.DataArray`` shaped
    (ref_h, ref_w), at ``REF_SCALE`` × the display canvas's resolution.
    Datashader's own ``Canvas.raster()`` resamples this directly for any
    viewport within ``ref_x_range``/``ref_y_range`` -- the same
    operation ``VisibilityRaster._shade_viewport`` already performs on
    its own ``self._agg``.

    ``ref_count`` -- sample count over the SAME (ref_h, ref_w) grid and
    extent as ``ref_agg`` (one extra reduction in the same
    ``ds_agg.summary()`` pass that built the mean -- see
    ``_scatter_render.build_layer_reference``). Exists ONLY to let a
    Level-1 resample estimate ``ScatterLayerRender.n_in_view`` (which
    feeds the client's density-based ``auto_alpha``) without touching
    raw rows; deliberately not held to the same correctness bar as the
    id-grid's dilated extrema below -- an approximate density estimate
    changes how vibrant a sparse layer looks, not what data is shown.

    ``eq_curve`` -- a ``colormap_scaling.EqualizeCurve``, or ``None``.
    Built only when the layer's ``scaling == "eq_hist"`` AND the panel's
    ``color_mode == "global"`` -- the one case (see the handoff notes
    §2.2) where the eq_hist reference population (the whole selection's
    raw y-values) is viewport-independent and therefore safe to cache
    once and reuse across every Level-1 resample via
    ``colormap_scaling.apply_equalize_curve``. ``color_mode == "local"``
    never reaches Level-1 at all (see
    ``VisibilityScatter._can_resample_locally``), so this is always
    ``None`` in that mode -- not built, not just unused.

    ``ref_cube`` -- the per-category count cube, an ``xr.DataArray``
    shaped (ref_h, ref_w, K [+1 gray]), ``float32`` (NOT the native
    ``ds_agg.count()`` ``uint32`` -- see
    ``_scatter_render.build_layer_reference``'s docstring: a fractional
    mean, from Datashader's own downsample reduction when a Level-1
    viewport zooms OUT toward this reference's full extent, floor-
    truncates to 0 the instant it lands back in an integer dtype,
    silently erasing sparse category presence; float32 exactly
    represents every integer count this cube ever holds while letting
    that fractional mean survive), at the same ``REF_SCALE`` resolution,
    dims ``(y, x, category)`` -- Datashader's own ``ds_agg.by()`` output
    order. NOTE: this is NOT the dim order ``Canvas.raster()`` expects
    for a 3D array (band dimension first, per its own docstring,
    confirmed directly against a real call);
    ``_scatter_render.resample_layer_reference`` transposes before and
    after resampling it -- never resample this cube without doing the
    same.

    ``population``/``other_index`` are the two categorical fields
    ``ScatterLayerRender`` does NOT already expose (they are internal to
    ``_scatter_render._Categorization``, needed only for shading) --
    everything else a Level-1 categorical resample needs
    (``categories``, ``category_colors``) is already sitting in the
    paired ``ScatterLayerRender`` from the same call that built this
    reference, cached client-side already, and viewport-independent
    over the whole selection -- so it is deliberately NOT duplicated
    here.

    ``ref_id_*`` -- the six coarse per-bin native-coordinate-range
    fields (mirrors ``ScatterLayerRender.id_grid_t_lo`` etc.) plus
    ``ref_id_value`` (mirrors ``id_grid_value``), all ``xr.DataArray``s
    at the id-grid's own resolution (``_id_grid_size``, independent of
    ``REF_SCALE`` -- see ``build_layer_reference``'s docstring for why).
    The three ``*_lo`` fields have already been passed through
    ``scipy.ndimage.minimum_filter`` and the three ``*_hi`` fields
    through ``maximum_filter`` (radius 1) at build time -- see
    ``_scatter_render._dilate_bounds`` -- which is what makes resampling
    them at Level-1 provably conservative (handoff notes §2.1: zero
    boundary violations across every zoom depth × bound-pair
    combination tested, versus 3-in-2919 without the dilation). Callers
    must never resample the RAW (non-dilated) grid this way; there is no
    raw copy kept precisely to make that mistake impossible.
    """
    ref_x_range: tuple[float, float]
    ref_y_range: tuple[float, float]
    skip_reason: Optional[str] = None

    # continuous
    ref_agg:   Optional[xr.DataArray] = None
    ref_count: Optional[xr.DataArray] = None
    eq_curve:  Optional[object] = None   # colormap_scaling.EqualizeCurve

    # categorical
    ref_cube:    Optional[xr.DataArray] = None
    population:  Optional[np.ndarray] = None
    other_index: Optional[int] = None

    # hover-probe id grid (both layer types) -- see docstring above for
    # the dilation guarantee these fields carry
    ref_id_t_lo:    Optional[xr.DataArray] = None
    ref_id_t_hi:    Optional[xr.DataArray] = None
    ref_id_bl_lo:   Optional[xr.DataArray] = None
    ref_id_bl_hi:   Optional[xr.DataArray] = None
    ref_id_freq_lo: Optional[xr.DataArray] = None
    ref_id_freq_hi: Optional[xr.DataArray] = None
    ref_id_value:   Optional[xr.DataArray] = None
    # How far apart the samples are along X when the reference was held
    # to one column per sample (``_scatter_render.reference_size``'s
    # x_step: X = Time, Frequency or Channel), else None.  A reference
    # with a column per sample has all the detail there is along X, so a
    # zoom in X needs no Level-2 query (``needs_level2_requery``; #36,
    # 2026-11-22).
    ref_x_step:     Optional[float] = None


@dataclass(frozen=True)
class ScatterRenderResult:
    """Return type of ``query_columns`` (see the DTOs above)."""
    x_range:       tuple[float, float]   # resolved full-data extent
    y_range:       tuple[float, float]
    canvas_width:  int                   # adaptive size actually used
    canvas_height: int
    layers:        tuple[ScatterLayerRender, ...]
    # Two-level rendering (2026-09): the resolution each layer's
    # ``ScatterLayerRender.reference`` was built at, when one was
    # requested (``ref_scale`` given) -- ``None`` otherwise. Reported
    # once here rather than per-layer since every layer's reference
    # shares the same resolution (derived from this same
    # canvas_width/canvas_height × ref_scale) -- see
    # ``VisibilityScatter._can_resample_locally``.
    ref_canvas_width:  Optional[int] = None
    ref_canvas_height: Optional[int] = None
    # How far apart the samples are along X (``scatter_x_step``: X = Time,
    # Frequency or Channel), else None: the canvas has no more columns than
    # samples in view (``compute_canvas_size``, #36).  The scatter keeps it
    # so a resize, which scales the canvas, holds to the same cap
    # (``VisibilityScatter._pixel_size_changed``, 2026-11-23).
    x_step:            Optional[float] = None


@dataclass(frozen=True)
class ScanInfo:
    """One scan's time span and field, for local hover-probe identity
    matching (see ``VisibilityPlot._match_identity``)."""
    scan_name:  str
    field_name: str
    t_start:    float
    t_end:      float


@dataclass(frozen=True)
class SpwInfo:
    """One spectral window's per-channel frequency array, for local
    hover-probe frequency->channel matching.

    ``spw_id`` may be an ``int`` (a real SPW id) or a ``str`` (a
    spectral window name, when no numeric id is available -- see
    ``MSv2Backend._partition_spw_ident``). A partition with no
    identity at all (``None``) is excluded from
    ``IdentityTables.spws`` entirely -- an unidentifiable window
    cannot be addressed in a flag command, so carrying it here would
    only be reported later anyway.
    """
    spw_id:           object   # int | str
    frequencies:      np.ndarray   # Hz, per-channel, local index = position
    channel_width_hz: Optional[float]


@dataclass(frozen=True)
class IdentityTables:
    """Static per-(selection, polarization) identity tables.

    Built once from partition *coordinate* arrays only -- no
    VISIBILITY read, see ``MSv2Backend.identity_tables`` -- and cached
    client-side by ``VisibilityPlot._ensure_identity_tables``. Used by
    both ``VisibilityRaster`` and ``VisibilityScatter``'s hover probes
    to resolve field/scan/antenna/spw identity from native-coordinate
    ranges entirely locally, with no per-hover backend call -- see
    ``VisibilityPlot._match_identity``.

    Replaces the pre-2026-09 design where this same information was
    re-scanned from every selected partition on every single hover
    event (``probe_raster_pixel``'s original inline implementation).
    That scan touched no VISIBILITY data even then -- it was always
    this cheap -- it just ran far more often than the data underlying
    it ever changed (once per selection, not once per mouse-move).
    """
    scans:             tuple[ScanInfo, ...]
    baseline_antennas: dict   # baseline_id (int) -> (ant1_name, ant2_name)
    spws:              tuple[SpwInfo, ...]
    # Part 5b follow-up (2026-09): the baseline ids that have at least one
    # row in the selection, sorted; ``None`` when that could not be
    # determined (then nothing is filtered, i.e. the old behavior).
    #
    # Why it exists: ``baseline_antennas`` comes from the partitions'
    # ``baseline_id`` COORDINATE, which xarray-ms lays out as the FULL
    # antenna-pair grid -- 325 pairs for 26 antennas -- whether or not a
    # baseline was ever observed.  This MS has data on 210 of those 325, and
    # five antennas (DA41, DV01, DV04, DV07, DV21) have no rows at all.  A
    # checklist built from ``baseline_antennas`` therefore offered values
    # that could never color anything (a user ticked three DA41 baselines and
    # got an all-gray plot with no hint why).  Deliberately a SEPARATE field:
    # ``baseline_antennas`` also feeds the hover probe, and changing what
    # that dict contains would change hover behavior this fix has no business
    # touching.  A tuple (not a set) so it survives the same generic wire
    # serialization as ``scans``.
    baselines_with_data: Optional[tuple] = None
    # HRS H3/H4 (2026-10-07): length in metres of each baseline in
    # ``baseline_antennas`` (baseline_id -> float), from the antenna
    # positions; ``None`` when the data carry no positions.  Lets a raster
    # order its Baseline axis by length (``raster_grid.BaselineAxis``)
    # without a second round trip.  A baseline whose antennas have no
    # position is simply absent from the dict.
    baseline_lengths: Optional[dict] = None


@dataclass(frozen=True)
class _PartitionIdentity:
    """Stable, hashable identity for one raw (pre-selection) partition.

    ``_iter_visibility_partitions()`` yields a fresh ``Dataset`` wrapper
    object on every call even though the underlying data doesn't change
    -- ``id(ds)`` differs call to call, confirmed directly on real data
    -- so this exists to give repeated calls something to agree on for
    caching purposes (see ``XArrayReader._scan_lookup_for_partition``).
    Built from the partition's own SPW identity plus its raw time
    coordinate's span and length; verified stable across repeated
    ``_iter_visibility_partitions()`` calls and unique across every
    partition of a real multi-partition MS (including one where every
    partition shares the same single SPW, so SPW identity alone would
    not have been sufficient).

    Must be computed from the *raw* partition, before
    ``_apply_selection`` — a ``time_range`` selection narrows
    ``t_min``/``t_max``, so computing this from an already-selected
    ``Dataset`` would silently produce a different key for the same
    underlying partition queried under two different selections
    (missing the cache every time) or, worse, collide with a genuinely
    different partition's key.
    """
    spw_ident: object   # int | str | None -- see _partition_spw_ident
    t_min:     float
    t_max:     float
    t_size:    int


@dataclass(frozen=True)
class _PartitionScanLookup:
    """One partition's ``scan_name`` lookup, built once and cached for
    the life of the open backend.

    Added 2026-09 (colorize-by-axis Part 2 follow-up) to replace
    broadcasting ``scan_name`` across the full per-partition sample
    grid (measured at ~1.45s of near-identical fixed overhead in both
    the fused and serial ``_query_partition_scatter`` paths, on a
    modest test MS -- see ``visplot-colorize-by-axis-design.md``'s
    performance-regression note). ``time_values``/``scan_names`` are
    this partition's own raw ``time``/``scan_name`` coordinate values,
    stored **pre-sorted by time value** (sorted once here rather than
    on every ``_scan_time_index`` call, since this object is built once
    and reused for the life of the open backend).

    Applied via ``_scan_time_index`` + a fancy-index lookup at the
    caller, not a per-row value comparison -- see that method's
    docstring for why a first attempt at this (looking scan names up by
    the ``time`` *value* directly, at full output-row scale) turned out
    to still be expensive, and what replaced it.
    """
    identity:    _PartitionIdentity
    time_values: np.ndarray   # sorted ascending
    scan_names:  np.ndarray   # parallel to time_values
    # Part 5b (2026-09): the same partition's per-time FIELD, as int32
    # codes into ``XArrayReader._field_categories()`` (MS-wide, so every
    # partition's codes index one shared category list and frames from
    # different partitions concatenate without leaving the categorical
    # dtype).  ``None`` when the partition has no ``field_name``
    # coordinate.  Rides on this object -- rather than a lookup of its
    # own -- because field, like scan, is a per-``time`` coordinate: the
    # SAME ``_scan_time_index`` array indexes both, so no new lazy column,
    # argument or tuple element has to be threaded through either backend.
    field_codes: Optional[np.ndarray] = None   # parallel to time_values
    # Part 6b (2026-09): the per-time SCAN as int16 codes into
    # ``XArrayReader._scan_categories()`` -- the scan analogue of
    # ``field_codes``, so ``scan_name`` too can be a small-integer Categorical
    # instead of a per-row object column.  ``scan_names`` above is kept.
    scan_codes: Optional[np.ndarray] = None    # parallel to time_values


# ======================================================================
# Probe geometry helpers
# ======================================================================
#
# Shared by MSv2Backend and MSv4Backend so the two probe implementations
# cannot drift apart again.  Both previously carried copy-pasted cell
# geometry with the same defects; see the 2026-08 probe-miss notes in
# VisibilityScatter._handle_probe.

def partition_cell_width(ds, dim: str) -> Optional[float]:
    """The true width of one cell of partition *ds* along *dim*, or ``None``.

    ``time``: the integration time; ``frequency``: the channel width --
    both as xarray-ms and xradio store them in the coordinate's attrs,
    a number or ``{"attrs": {...}, "data": value}``.  The same attrs the
    backends already read for the Time range box and the channel axis.
    It is a raster cell's own width (``raster_grid.cell_edges``, issue
    #38), so a lone integration or channel is drawn as wide as it is,
    not as wide as the gap beside it.  The width is a magnitude:
    a lower-sideband window's negative channel width counts as positive.
    """
    key = {"time": "integration_time", "frequency": "channel_width"}.get(dim)
    coords = getattr(ds, "coords", None)
    if key is None or coords is None or dim not in coords:
        return None
    v = getattr(coords[dim], "attrs", {}).get(key)
    if isinstance(v, dict):
        v = v.get("data")
    try:
        v = abs(float(np.asarray(v, dtype=np.float64).ravel()[0]))
    except (TypeError, ValueError, IndexError):
        return None
    return v if np.isfinite(v) and v > 0 else None


def with_cell_widths(arr, ds):
    """*arr* (a partition's 2-D raster) with the true cell widths of *ds*
    as coordinates on its ``time`` / ``frequency`` dimensions
    (``raster_grid.cell_width_name``), where *ds* says what they are.
    Carried through decimation (``isel``), the partition merge and the
    remote wire format, for ``raster_grid.cell_edges`` (issue #38)."""
    from ...gridplot.raster_grid import cell_width_name
    if arr is None:
        return arr
    add = {}
    for dim in ("time", "frequency"):
        if dim in arr.dims:
            w = partition_cell_width(ds, dim)
            if w is not None:
                add[cell_width_name(dim)] = (dim, np.full(arr.sizes[dim], w))
    return arr.assign_coords(add) if add else arr


def scale_cell_widths(agg, strides: dict):
    """*agg* after striding (``_decimate_agg``): each cell now stands for
    *stride* cells along its dimension, so its width is that many times
    wider.  Without this a decimated run would be drawn as separate
    narrow cells with gaps between (``raster_grid.cell_edges``, #38)."""
    from ...gridplot.raster_grid import cell_width_name
    add = {}
    for dim, k in strides.items():
        name = cell_width_name(dim)
        if k and k > 1 and name in agg.coords:
            add[name] = (dim, np.asarray(agg.coords[name].values, dtype=np.float64) * k)
    return agg.assign_coords(add) if add else agg


def _scan_sort_key(name: str):
    """Scan names in scan order: numbers numerically, then the rest."""
    s = str(name).strip()
    try:
        return (0, int(s), s)
    except ValueError:
        return (1, 0, s)


def _cell_bounds(coords: np.ndarray, idx: int,
                 half: Optional[float] = None,
                 width=None, runs=None) -> tuple[float, float]:
    """Data-space ``(lo, hi)`` bounds of cell *idx* in *coords*.

    The rule is ``raster_grid.cell_edges`` -- the same one the image is
    drawn with and the flag engine selects with, so the readout, the
    picture and a flag box cannot disagree about where a cell is.  In
    short: a cell's width comes from its nearer neighbour, so on a
    gapped axis (``time`` between scans, ``frequency`` between spectral
    windows) a cell does not reach into the gap, and the field / scan /
    antenna lookup does not sweep in rows from the neighbouring scan.

    History: a global ``(c[-1] - c[0]) / (N - 1)`` average came first
    (wrong across gaps), then half the distance to each neighbour
    (2026-08; right inside a run, but the cell beside a gap reached
    halfway across it).  *half* gives an index axis (Baseline position)
    its fixed half-width; *width* the cells' true widths (what the
    aggregate carries, issue #38).  Handles the single-element case
    (zero width unless *half* or *width* is given).
    """
    from ...gridplot.raster_grid import cell_edges
    n = len(coords)
    if n == 0:
        raise IndexError("empty coordinate array")
    if not (0 <= idx < n):
        raise IndexError(f"index {idx} out of range for {n} coordinates")
    lo, hi = cell_edges(coords, half, width, runs)
    return float(lo[idx]), float(hi[idx])


def _widen_if_degenerate(
    bounds: tuple[float, float], coords: np.ndarray
) -> tuple[float, float]:
    """Give a zero-width bin window a usable width.

    ``_cell_bounds`` returns ``(c, c)`` for a single-element coordinate
    axis, which the adaptive scatter canvas can produce at extreme zoom
    on sparse data.  A closed test against a zero-width window requires
    exact float equality, so the sample count comes back 0 even when the
    bin plainly contains points.

    The pad is sized to absorb float32 round-trip error rather than to
    guess a bin width: MS columns are frequently float32 while the agg
    coordinates are float64, so a sample and its bin centre can differ
    in the seventh significant figure while being the same number.  It
    deliberately does *not* widen far enough to capture genuinely
    different values — with a single-bin canvas there is no bin width to
    recover, and ``_compute_canvas_size`` clamps the canvas to at least
    10x10 anyway, so this is a guard against an unreachable state rather
    than a routine code path.
    """
    lo, hi = bounds
    if hi > lo:
        return bounds
    if coords.size > 1:
        pad = abs(float(coords[-1]) - float(coords[0])) / 2.0
    else:
        pad = abs(lo) * 1e-6 or 1e-9
    return lo - pad, hi + pad


def _bin_membership(
    series: "pd.Series",
    bounds: tuple[float, float],
    idx: int,
    n_bins: int,
):
    """Half-open ``[lo, hi)`` membership, closed on the final bin.

    Matches Datashader's own binning rule
    (``floor((v - v0) / (v1 - v0) * N)``).  The previous
    closed-on-both-ends test double-counted samples lying exactly on the
    edge shared by two adjacent bins.
    """
    lo, hi = bounds
    if idx >= n_bins - 1:
        return (series >= lo) & (series <= hi)
    return (series >= lo) & (series < hi)


def _agg_value(values: np.ndarray, iy: int, ix: int) -> Optional[float]:
    """Value at ``values[iy, ix]``, or ``None`` when that bin is empty.

    Empty-bin sentinels differ by reduction: ``mean``/``max``/``min``
    leave NaN, but ``count`` leaves integer ``0`` and ``any`` leaves
    ``False``.  A bare ``np.isnan`` test therefore reports every bin of
    an integer agg as populated, which would make a switch of reduction
    silently break the "is there data here?" readout.
    """
    raw = values[iy, ix]
    if np.issubdtype(values.dtype, np.floating):
        return None if np.isnan(raw) else float(raw)
    if np.issubdtype(values.dtype, np.bool_):
        return 1.0 if bool(raw) else None
    return None if raw == 0 else float(raw)


# ======================================================================
# Axis dispatch helpers
# ======================================================================

def _compute_axis_values(
    ds: xr.Dataset,
    axis: Axis,
    data_column: str = "DATA",
) -> xr.DataArray:
    """Compute the values for *axis* from *ds*.

    Returns a DataArray with dimensions drawn from the MSv4 DataTree
    schema (``time``, ``baseline_id``, ``frequency``, ``polarization``).

    Parameters
    ----------
    ds:
        An xarray Dataset from a single partition of the MSv4 DataTree.
        Expected data variables: ``VISIBILITY`` (or whatever column is
        selected), ``UVW``, ``FLAG``, ``WEIGHT``, ``WEIGHT_SPECTRUM``.
    axis:
        The axis to compute.
    data_column:
        One of ``'DATA'``, ``'CORRECTED'``, ``'MODEL'`` — selects which
        xarray variable holds the complex visibilities.  The MSv4 schema
        uses ``VISIBILITY`` for the primary data column; mapping from the
        MSv2 column names is done at open time in the backend.

    Raises
    ------
    NotImplementedError
        For calibration axes (handled by a future CalTableReader).
    ValueError
        For axis members that cannot be extracted from a visibility DS.
    """
    vis_var = _resolve_vis_variable(ds, data_column)

    match axis:
        # --- native continuous: return the coordinate directly ----------
        case Axis.TIME:
            return ds["time"]
        case Axis.FREQUENCY:
            return ds["frequency"]
        case Axis.CHANNEL:
            # channel index along the frequency dimension
            freq = ds["frequency"]
            chan = xr.DataArray(
                np.arange(freq.sizes["frequency"]),
                dims=["frequency"],
                attrs={"long_name": "Channel", "units": ""},
            )
            return chan
        case Axis.VELOCITY:
            # radio velocity — requires rest_frequency attribute on the
            # frequency coordinate; fall back gracefully
            freq = ds["frequency"]
            rest = float(freq.attrs.get("rest_frequency", np.nan))
            if np.isnan(rest):
                raise ValueError(
                    "Axis.VELOCITY requires rest_frequency to be set "
                    "on the 'frequency' coordinate."
                )
            c = 299_792_458.0  # m/s
            return (c * (rest - freq) / rest).assign_attrs(
                {"long_name": "Radio Velocity", "units": "m/s"}
            )
        case Axis.U:
            return ds["UVW"].sel(uvw_index=0).drop_vars("uvw_index")
        case Axis.V:
            return ds["UVW"].sel(uvw_index=1).drop_vars("uvw_index")
        case Axis.W:
            return ds["UVW"].sel(uvw_index=2).drop_vars("uvw_index")
        case Axis.UVDIST:
            u = ds["UVW"].sel(uvw_index=0)
            v = ds["UVW"].sel(uvw_index=1)
            return np.sqrt(u ** 2 + v ** 2).assign_attrs(
                {"long_name": "UV Distance", "units": "m"}
            )
        case Axis.INTERVAL:
            return ds["INTERVAL"]
        case Axis.ROW:
            # Row is MSv2 provenance info; in MSv4 we use a simple index
            n = ds.sizes.get("time", 1) * ds.sizes.get("baseline_id", 1)
            return xr.DataArray(
                np.arange(n),
                attrs={"long_name": "Row", "units": ""},
            )

        # --- native discrete: return non-index coordinate labels --------
        case Axis.BASELINE:
            # Return a composite label "ant1 & ant2" for display
            a1 = ds["baseline_antenna1_name"]
            a2 = ds["baseline_antenna2_name"]
            return (a1 + " & " + a2).assign_attrs({"long_name": "Baseline"})
        case Axis.ANTENNA1:
            return ds["baseline_antenna1_name"].assign_attrs(
                {"long_name": "Antenna 1"}
            )
        case Axis.ANTENNA2:
            return ds["baseline_antenna2_name"].assign_attrs(
                {"long_name": "Antenna 2"}
            )
        case Axis.CORRELATION:
            return ds["polarization"].assign_attrs({"long_name": "Correlation"})
        case Axis.SCAN:
            return ds["scan_name"].assign_attrs({"long_name": "Scan"})
        case Axis.FIELD:
            return ds["field_name"].assign_attrs({"long_name": "Field"})
        case Axis.SPW:
            # SPW is a partition-level scalar in MSv4; expose as a
            # broadcast scalar DataArray for consistency
            spw_id = int(ds.attrs.get("spectral_window_id", -1))
            return xr.DataArray(spw_id, attrs={"long_name": "SPW"})
        case Axis.OBSERVATION:
            obs_id = int(ds.attrs.get("observation_id", -1))
            return xr.DataArray(obs_id, attrs={"long_name": "Observation"})
        case Axis.INTENT:
            intent = str(ds.attrs.get("intent", ""))
            return xr.DataArray(intent, attrs={"long_name": "Intent"})

        # --- derived: compute from visibility data ----------------------
        case Axis.AMPLITUDE:
            return np.abs(ds[vis_var]).assign_attrs(
                {"long_name": "Amplitude", "units": ""}
            )
        case Axis.PHASE:
            return np.angle(ds[vis_var]).assign_attrs(
                {"long_name": "Phase", "units": "rad"}
            )
        case Axis.REAL:
            return ds[vis_var].real.assign_attrs(
                {"long_name": "Real", "units": ""}
            )
        case Axis.IMAGINARY:
            return ds[vis_var].imag.assign_attrs(
                {"long_name": "Imaginary", "units": ""}
            )
        case Axis.WEIGHT:
            return ds["WEIGHT"].assign_attrs({"long_name": "Weight"})
        case Axis.WEIGHT_SPECTRUM:
            return ds["WEIGHT_SPECTRUM"].assign_attrs(
                {"long_name": "Weight Spectrum"}
            )
        case Axis.FLAG:
            return ds["FLAG"].assign_attrs({"long_name": "Flag"})
        case Axis.UVDIST_LAMBDA:
            u = ds["UVW"].sel(uvw_index=0)
            v = ds["UVW"].sel(uvw_index=1)
            uvdist_m = np.sqrt(u ** 2 + v ** 2)
            freq = ds["frequency"]
            c = 299_792_458.0
            wavelength = c / freq  # broadcasts over (baseline_id, frequency)
            return (uvdist_m / wavelength).assign_attrs(
                {"long_name": "UV Distance", "units": "λ"}
            )
        case Axis.U_LAMBDA | Axis.V_LAMBDA:
            i = 0 if axis == Axis.U_LAMBDA else 1
            comp = ds["UVW"].sel(uvw_index=i).drop_vars("uvw_index")
            return (comp * ds["frequency"] / 299_792_458.0).assign_attrs(
                {"long_name": axis.label, "units": "λ"}
            )
        case Axis.AZIMUTH | Axis.ELEVATION | Axis.HOUR_ANGLE | Axis.PARALLACTIC_ANGLE:
            # Observational geometry: requires POINTING subtable.
            # Stub — implementation deferred until POINTING integration.
            raise NotImplementedError(
                f"{axis.label} requires the POINTING subtable; "
                "not yet implemented."
            )

        # --- calibration table axes ------------------------------------
        case (
            Axis.GAIN_AMPLITUDE | Axis.GAIN_PHASE | Axis.DELAY
            | Axis.TSYS | Axis.SNR | Axis.OPACITY
        ):
            raise NotImplementedError(
                f"{axis.label} is a calibration-table axis and requires "
                "a CalTableReader; not supported on a visibility dataset."
            )

        case _:
            raise ValueError(f"Unknown Axis member: {axis!r}")


def _resolve_vis_variable(ds: xr.Dataset, data_column: str) -> str:
    """Map *data_column* name to the variable name in *ds*.

    MSv4 uses 'VISIBILITY' for the primary column; the backend may
    expose 'CORRECTED_DATA' and 'MODEL_DATA' as-is or under translated
    names.  This function probes the dataset and returns the first name
    that matches.
    """
    column_map = {
        "DATA": ["VISIBILITY", "DATA"],
        "CORRECTED": ["CORRECTED_DATA", "CORRECTED", "VISIBILITY_CORRECTED"],
        "MODEL": ["MODEL_DATA", "MODEL", "VISIBILITY_MODEL"],
    }
    candidates = column_map.get(data_column.upper(), [data_column])
    for name in candidates:
        if name in ds:
            return name
    raise KeyError(
        f"data_column={data_column!r} not found in dataset.  "
        f"Available variables: {list(ds.data_vars)}"
    )


# ======================================================================
# Flag view (FlagDB v2)
# ======================================================================

import contextvars as _contextvars

_FLAG_VIEW: "_contextvars.ContextVar[str]" = _contextvars.ContextVar(
    "cubevis_visplot_flag_view", default="effective")


class _FlagViewContext:
    """``with backend.flag_view("disk"): ...`` -- sets the view read by
    ``XArrayReader._flag_mask`` for queries made in this context.  The
    dask graph is built inside the query call, so the view is captured at
    graph-construction time, in the calling thread."""

    def __init__(self, view: str) -> None:
        if view not in ("effective", "disk", "pending", "proposal", "none", "flagged",
                        "calflag", "user"):
            raise ValueError(f"unknown flag view {view!r}")
        self._view = view
        self._token = None

    def __enter__(self):
        self._token = _FLAG_VIEW.set(self._view)
        return self

    def __exit__(self, *exc):
        _FLAG_VIEW.reset(self._token)
        return False


# ======================================================================
# Abstract base class
# ======================================================================

# ---------------------------------------------------------------------------
# metadata() contract
# ---------------------------------------------------------------------------

METADATA_KEYS = frozenset({
    "scan_names",
    "field_names",
    "antenna_names",
    "spw_ids",
    "correlation_labels",
    "time_range",
    "freq_range",
    "n_baselines",
    "baselines",
    "data_columns",
    "spws",
    # Median integration (s), 2026-10-12: the half-integration around a
    # single time, read through the metadata so a remote kernel gives it.
    "integration_time",
})
"""Exactly the keys every ``metadata()`` implementation must return.

Defined here rather than repeated in each backend's test suite, which is
how the two drifted: ``test_msv4_backend`` asserted **exact** equality
against one hardcoded list while ``test_msv2_backend`` asserted a
**subset** against another.  So the suites disagreed about what the
contract was, and neither actually compared the backends -- each compared
one backend to a list a human had to keep in sync.

Exact equality is the right rule in both directions.  A *missing* key
breaks whichever consumer reads it.  An *extra* key on one backend is a
feature that silently works against one store and not the other -- which
has happened three times (``_axis_to_dim`` arity, the DDID qualifier, the
kind resolution), each time surviving until someone ran the other
backend.

Adding a key means editing this set, which is also the place to say what
the key means:

``spw_ids``
    Window identities, as ``_partition_spw_ident`` reports them --
    numeric where the store provides ids, otherwise names.  **Not
    necessarily ints.**
``spws``
    Per-window detail: ``id``, ``kind``, ``name``, ``n_channels``,
    ``centre_freq_hz``, ``bandwidth_hz``, ``channel_width_hz``,
    ``freq_min_hz``, ``freq_max_hz``.  One entry per id in ``spw_ids``,
    in the same order.
``baselines``
    Every baseline in the data as ``[baseline_id, antenna1_name,
    antenna2_name]``, in id order (added 2026-10).  The names are in the
    data's own orientation: ``SelectionSpec.baselines`` is matched as an
    ordered pair, so this is the spelling a selection must use.
    ``baseline_id`` is the value the Baseline axis of a raster shows.
    Empty for single-dish data.  Built by
    ``_baseline_meta.collect_baselines`` in both backends.
"""

METADATA_OPTIONAL_KEYS = frozenset({
    "field_ids",
})
"""Keys a backend *may* return, with a known consumer and a known gap.

Separate from ``METADATA_KEYS`` because these represent real asymmetries
rather than drift, and collapsing the two would hide them.  A key belongs
here only while there is a documented reason a backend cannot supply it.

``field_ids``
    Authoritative FIELD_IDs, positionally aligned with ``field_names``.
    **MSv2 supplies these; MSv4 does not.**  Without them
    ``ObservationMetadata`` falls back to a positional index, which is
    *wrong* whenever the source FIELD_IDs are non-contiguous -- confirmed
    on a real MS, where alphabetically sorted ``field_names`` do not line
    up with FIELD_ID order at all.  Numeric ``field=`` selection against
    a Processing Set is therefore unreliable until MSv4 grows an
    equivalent source.  See ``ObservationMetadata.from_backend_metadata``.
"""


# ---------------------------------------------------------------------------
# Channel-index axis support (shared by both backends)
# ---------------------------------------------------------------------------
#
# Lives here rather than in each backend because per-backend copies of
# spectral-window logic have diverged three times already (``_axis_to_dim``
# arity, the DDID qualifier, the kind resolution).  The probe-geometry
# helpers were hoisted for the same reason.

CHANNEL_AXIS_ATTR = "cubevis_channel_axis"
"""Agg attribute naming which axis carries a channel index (``"x"``/``"y"``)."""

CHANNEL_REF_ATTR = "cubevis_channel_ref_hz"
"""Agg attribute holding the reference frequency coordinate, in Hz.

Kept alongside the index so the mapping is **invertible**: the probe must
turn a channel range back into a frequency range to look up fields,
scans and antennas, and ``FlagDB`` needs frequencies because they survive
the ``split``/``mstransform`` renumbering that invalidates ids.
"""


def channel_axis_is_unambiguous(freq_coords: "list[np.ndarray]") -> bool:
    """Whether a channel index is well defined across *freq_coords*.

    Requires that every partition present the **same** frequency
    coordinate.  Two partitions of one spectral window do (they differ by
    scan, field or observation, never by channel); two *different*
    windows do not, and there is no global channel numbering to fall back
    on -- MSv4 has no notion of one.

    Compared by value rather than by counting spectral windows, because
    the window identity may be only a name (see ``_partition_spw_ident``)
    and the coordinate is the thing that actually has to match.
    """
    if not freq_coords:
        return False
    first = np.asarray(freq_coords[0])
    for other in freq_coords[1:]:
        other = np.asarray(other)
        if other.shape != first.shape or not np.array_equal(other, first):
            return False
    return True


def to_channel_index(agg, axis: str, ref_freq: "np.ndarray"):
    """Relabel *agg*'s frequency coordinate as a channel index.

    Indices are positions in *ref_freq*, **not** ``arange(len(coord))``:
    ``_decimate_agg`` may have strided the axis, and after striding the
    retained cells are channels 0, 4, 8 ... not 0, 1, 2.  Numbering them
    consecutively would produce an axis that looks right and is wrong,
    and it would be wrong precisely on the zoomed-out views where
    decimation applies.

    The original frequencies are stored in ``CHANNEL_REF_ATTR`` so the
    mapping can be inverted; see ``channel_range_to_freq``.
    """
    dim = agg.dims[1] if axis == "x" else agg.dims[0]
    coord = np.asarray(agg.coords[dim].values, dtype=np.float64)
    ref = np.asarray(ref_freq, dtype=np.float64)

    # searchsorted + neighbour comparison rather than exact equality:
    # concat and decimation can perturb the last bit of a float.
    pos = np.searchsorted(ref, coord)
    pos = np.clip(pos, 0, len(ref) - 1)
    left = np.clip(pos - 1, 0, len(ref) - 1)
    take_left = np.abs(ref[left] - coord) < np.abs(ref[pos] - coord)
    idx = np.where(take_left, left, pos).astype(np.int64)

    out = agg.assign_coords({dim: idx})
    from ...gridplot.raster_grid import cell_width_name
    if cell_width_name(dim) in out.coords:
        # The widths were in Hz.  On a channel index a channel is 1 wide,
        # and a cell of a decimated axis as many channels as it stands
        # for (its Hz width already carries the stride).
        whz = np.asarray(out.coords[cell_width_name(dim)].values, dtype=np.float64)
        step = float(np.median(np.abs(np.diff(ref)))) if ref.size > 1 else 0.0
        if step > 0:
            with np.errstate(invalid="ignore"):
                wi = np.where(np.isfinite(whz), np.maximum(1.0, np.rint(whz / step)), 1.0)
        else:
            wi = np.ones(idx.size)
        out = out.assign_coords({cell_width_name(dim): (dim, wi)})
    out.attrs = dict(agg.attrs)
    out.attrs[CHANNEL_AXIS_ATTR] = axis
    out.attrs[CHANNEL_REF_ATTR] = ref
    return out


def channel_range_to_freq(agg, lo: float, hi: float):
    """Invert a channel-index range on *agg* back to Hz, or ``None``.

    The probe compares its cell bounds against each partition's
    ``frequency`` coordinate.  When the axis has been relabelled those
    bounds are channel indices, and comparing them to Hz silently matches
    nothing -- which would look like an empty cell rather than an error.
    """
    ref = agg.attrs.get(CHANNEL_REF_ATTR) if hasattr(agg, "attrs") else None
    if ref is None:
        return None
    ref = np.asarray(ref, dtype=np.float64)
    if ref.size == 0:
        return None
    i_lo = int(np.clip(np.floor(lo), 0, ref.size - 1))
    i_hi = int(np.clip(np.ceil(hi), 0, ref.size - 1))
    f_a, f_b = float(ref[i_lo]), float(ref[i_hi])
    return (min(f_a, f_b), max(f_a, f_b))



# ======================================================================
# Frame cache (Part 6, 2026-09)
# ======================================================================
#
# Why this exists.  Since binning and shading moved backend-side (so a
# remote cluster can render and only images cross the wire), EVERY
# ``query_columns`` call re-read the selected data from disk: a pan, a zoom, a
# colorize change or a PNG export each paid the full read again.  Measured on a
# 4M-sample slice, one layer: the read is ~1.8 s and the render ~0.26 s, so a
# pan/zoom cost ~2.0 s where the render alone is ~0.26 s.  The reads are
# viewport-independent, so they can be kept.
#
# It lives here, on the backend, deliberately.  The per-row frames never leave
# this process (only the small ``ScatterRenderResult`` does), so a cache on
# the backend object -- which ``VisplotRemoteBackend`` constructs once per
# session and calls repeatedly -- keeps the remote model intact: local display,
# remote rendering, images and coarse grids on the wire, no rows.

FRAME_CACHE_ENV = "CUBEVIS_VISPLOT_FRAME_CACHE_MB"
"""Environment override for the cache budget, in MiB.  ``0`` disables the
cache entirely (every call re-reads, exactly as before this feature)."""

# Default budget, by the size of the host (2026-11-11, Darrell: "a larger
# cache really does make a difference"; TW Hya's two frames, ~1.5 GiB each,
# did not fit the old 2.4 GiB on a 24 GB Mac, so every redraw re-read one).
#
# * a small machine (under 12 GiB): a tenth of memory, as before.  A read's
#   transient memory peaks at ~4x the final frame (measured: 1.7 GB RSS for a
#   0.44 GB frame) and the cache keeps OTHER frames alive during it; a quarter
#   of RAM on a 4 GB machine made a combined test run swap and fail a timing
#   test that passes alone.
# * otherwise: 40 % of memory (a quarter until 2026-12-13), but no more than
#   half of what is free when the cache is made (what else the machine is
#   doing), up to 32 GiB (16 until 2026-12-13).
# * a large host with much free -- a compute node, the usual remote kernel's
#   host, not a shared interactive one: 40 % of what is free, up to 64 GiB.
#   What is free tells the two apart better than any setting would.
#
# With the floor below (2026-12-13) -- free memory can be measured and the
# floor is not turned off -- the default is half of memory, up to 48 GiB,
# with no cap from what is free at start-up.  That cap read macOS badly:
# on Darrell's 24 GB Mac it saw 7.9 GiB "free", gave the cache 4.0 GiB, and
# the two 2.2 GiB frames of the ngVLA-shaped benchmark MS evicted each
# other (a 25 % zoom took 8.8 s instead of 3.2 s), while the server then
# grew to 9 GiB without free memory ever reaching the floor.  The floor
# watches the whole session, not one moment at start-up; the budget is
# the most the cache may hold, not what it holds whatever happens.  Without
# the floor the rules above stand.
_FRAME_CACHE_FRACTION_FLOOR = 0.50     # of physical memory, with the floor on
_FRAME_CACHE_MAX_FLOOR = 48 << 30
_FRAME_CACHE_FRACTION = 0.10           # small machines
_FRAME_CACHE_SMALL_HOST = 12 << 30
_FRAME_CACHE_FRACTION_LARGE = 0.40     # of physical memory
_FRAME_CACHE_FREE_SHARE = 0.5          # at most this share of what is free
_FRAME_CACHE_MAX_DEFAULT = 32 << 30
_FRAME_CACHE_NODE_FREE = 48 << 30      # this much free: a compute node
_FRAME_CACHE_NODE_SHARE = 0.4
_FRAME_CACHE_NODE_MAX = 64 << 30
_FRAME_CACHE_MIN_BYTES = 256 << 20
_FRAME_CACHE_FALLBACK = 512 << 20

# A budget set with $CUBEVIS_VISPLOT_FRAME_CACHE_MB (or frame_cache_mb=) is
# held to this share of physical memory, with a warning (2026-12-13).  A
# cache past physical memory can only live in swap or compressed memory:
# on macOS, once both are full, the whole system stops (all but Finder,
# Darrell's run of the suite in one process); on Linux without swap the
# kernel kills the process.  A value ending in "!" is taken as given.
_FRAME_CACHE_SET_MAX_FRACTION = 0.85

MEMORY_FLOOR_ENV = "CUBEVIS_VISPLOT_MEMORY_FLOOR_MB"
"""Free memory (MiB) the frame cache leaves to everything else.  Below it
the cache gives back frames, least recently used first, and caches no new
ones until memory is free again.  ``0`` turns this off.  Default: 15 % of
physical memory, at least 2 GiB, at most a quarter of memory."""

# The floor (2026-12-13).  The budget alone does not protect the machine:
# a read peaks at ~4x its frame, a grid may take the cache 25 % past its
# size, and in a local session the browser, Jupyter and CASA share the
# memory.  So the cache yields: whenever a frame is about to be read or
# cached it looks at what is free now and, below the floor, gives back
# frames (which frees memory only for frames no panel still holds) and
# stores no new one.
_MEMORY_FLOOR_FRACTION = 0.15
_MEMORY_FLOOR_MIN = 2 << 30
_MEMORY_FLOOR_MAX_FRACTION = 0.25
_FREE_MEMORY_TTL = 1.0                 # seconds a reading of free memory is reused

GRID_OVERFLOW_ENV = "CUBEVIS_VISPLOT_GRID_OVERFLOW"
"""How far, in percent of the frame cache's size, the rows a grid holds in
memory (``XArrayReader.preload``) may take the cache past its size.  The
rows count in the cache: while they are held, frames are evicted so that
frames and rows together stay within the size plus this share.  ``0``: the
rows must fit within the cache's size."""

_GRID_OVERFLOW_DEFAULT = 0.25     # Darrell, 2026-11-17: the cache plus a share


def _grid_overflow_share() -> float:
    """``$CUBEVIS_VISPLOT_GRID_OVERFLOW`` (percent) as a fraction; 25 % by
    default."""
    env = os.environ.get(GRID_OVERFLOW_ENV)
    if env is not None and env.strip():
        try:
            return max(0.0, float(env) / 100.0)
        except ValueError:
            log.warning("%s=%r is not a number; using %.0f %%", GRID_OVERFLOW_ENV, env,
                        100 * _GRID_OVERFLOW_DEFAULT)
    return _GRID_OVERFLOW_DEFAULT


def _physical_memory_bytes() -> Optional[int]:
    """Total physical memory, or ``None`` if it cannot be determined.

    ``os.sysconf`` covers Linux; macOS often lacks ``SC_PHYS_PAGES``, so fall
    back to psutil and then ``sysctl hw.memsize``.
    """
    try:
        return int(os.sysconf("SC_PAGE_SIZE") * os.sysconf("SC_PHYS_PAGES"))
    except (ValueError, OSError, AttributeError):
        pass
    try:
        import psutil
        return int(psutil.virtual_memory().total)
    except Exception:
        pass
    try:
        import subprocess
        return int(subprocess.check_output(["sysctl", "-n", "hw.memsize"], timeout=2))
    except Exception:
        return None


def _default_frame_cache_bytes() -> int:
    """The cache budget: ``$CUBEVIS_VISPLOT_FRAME_CACHE_MB`` if set (held to
    85 % of physical memory unless it ends in ``!``), else by the host (see
    the constants above): a tenth of memory under 12 GiB; above, half of
    memory up to 48 GiB when the memory floor is on, else 40 %, at most
    half of what is free and 32 GiB; on a host with 48 GiB or more free,
    at least 40 % of what is free, up to 64 GiB.  Never under 256 MiB;
    512 MiB when the memory size is unknown."""
    env = os.environ.get(FRAME_CACHE_ENV)
    if env is not None and env.strip():
        b = _set_frame_cache_bytes(env, FRAME_CACHE_ENV)
        if b is not None:
            return b
    b, why = _frame_cache_budget(_physical_memory_bytes(), _available_memory_bytes(),
                                 floor_on=_floor_active())
    log.info("visplot frame cache: %.1f GiB (%s; %s=<MiB> to set it)",
             b / 2 ** 30, why, FRAME_CACHE_ENV)
    return b


def _floor_active() -> bool:
    """Whether the memory floor will protect this process: a floor is set
    (not 0) and free memory can be measured here."""
    return _memory_floor_bytes() > 0 and _free_memory_now() is not None


def _set_frame_cache_bytes(value, source: str, phys: Optional[int] = None) -> Optional[int]:
    """A budget the user set (MiB, a number or a string; ``"N!"`` is taken
    as given), in bytes and held to ``_FRAME_CACHE_SET_MAX_FRACTION`` of
    physical memory; ``None`` if it is not a number.  *source* names where
    it came from, for the messages."""
    text = str(value).strip()
    forced = text.endswith("!")
    if forced:
        text = text[:-1].strip()
    try:
        b = max(0, int(float(text) * (1 << 20)))
    except ValueError:
        log.warning("%s=%r is not a number; using the default budget", source, value)
        return None
    if forced or b == 0:
        return b
    phys = _physical_memory_bytes() if phys is None else phys
    if phys:
        cap = int(_FRAME_CACHE_SET_MAX_FRACTION * phys)
        if b > cap:
            log.warning("visplot frame cache: %s=%s MiB is more than %.0f %% of the %.0f GiB "
                        "of memory; using %.0f MiB (a cache past memory lives in swap: the "
                        "system may stop).  End the value with '!' to use it anyway.",
                        source, text, 100 * _FRAME_CACHE_SET_MAX_FRACTION, phys / 2 ** 30,
                        cap / 2 ** 20)
            return cap
    return b


def _memory_floor_bytes(phys: Optional[int] = None) -> int:
    """Free memory the cache leaves alone (``MEMORY_FLOOR_ENV`` if set; 0
    turns the floor off), in bytes; 0 when the memory size is unknown."""
    env = (os.environ.get(MEMORY_FLOOR_ENV) or "").strip()
    if env:
        try:
            return max(0, int(float(env) * (1 << 20)))
        except ValueError:
            log.warning("%s=%r is not a number of MiB; using the default", MEMORY_FLOOR_ENV, env)
    phys = _physical_memory_bytes() if phys is None else phys
    if not phys:
        return 0
    return int(min(max(_MEMORY_FLOOR_FRACTION * phys, _MEMORY_FLOOR_MIN),
                   _MEMORY_FLOOR_MAX_FRACTION * phys))


def _free_memory_now() -> Optional[int]:
    """What the system could give a process now, or ``None`` if it cannot
    be told (unlike ``_available_memory_bytes``, no guess from the memory
    size: the floor needs a measurement or nothing).  Linux
    ``MemAvailable``; else psutil; else, on macOS, ``kern.memorystatus_level``
    (the percentage of memory available, as ``memory_pressure`` reports it)."""
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except OSError:
        pass
    try:
        import psutil
        return int(psutil.virtual_memory().available)
    except Exception:
        pass
    if sys.platform == "darwin":
        try:
            import subprocess
            pct = int(subprocess.check_output(["sysctl", "-n", "kern.memorystatus_level"],
                                              timeout=2))
            phys = _physical_memory_bytes()
            if phys and 0 <= pct <= 100:
                return phys * pct // 100
        except Exception:
            pass
    return None


def _frame_cache_budget(phys: Optional[int], avail: Optional[int],
                        floor_on: bool = False) -> tuple:
    """``(bytes, reason)`` for a host with *phys* bytes of memory, *avail*
    of them free now (either may be ``None``: unknown); *floor_on*: the
    memory floor will protect the process (``_floor_active``)."""
    g = 2 ** 30
    if not phys:
        return _FRAME_CACHE_FALLBACK, "memory size unknown"
    node = avail is not None and avail >= _FRAME_CACHE_NODE_FREE
    node_b = min(_FRAME_CACHE_NODE_MAX, _FRAME_CACHE_NODE_SHARE * avail) if node else 0
    if phys < _FRAME_CACHE_SMALL_HOST:
        b = _FRAME_CACHE_FRACTION * phys
        why = f"a tenth of {phys / g:.0f} GiB"
    elif floor_on:
        b = min(_FRAME_CACHE_MAX_FLOOR, _FRAME_CACHE_FRACTION_FLOOR * phys)
        why = f"half of {phys / g:.0f} GiB; frames are given back if free memory runs low"
        if node_b > b:
            b, why = node_b, f"40 % of the {avail / g:.0f} GiB free on a large host"
    elif node:
        b = node_b
        why = f"40 % of the {avail / g:.0f} GiB free on a large host"
    else:
        b = min(_FRAME_CACHE_MAX_DEFAULT, _FRAME_CACHE_FRACTION_LARGE * phys)
        why = f"40 % of {phys / g:.0f} GiB"
        if avail is not None and _FRAME_CACHE_FREE_SHARE * avail < b:
            b = _FRAME_CACHE_FREE_SHARE * avail
            why = f"half of the {avail / g:.1f} GiB free"
    return int(max(_FRAME_CACHE_MIN_BYTES, b)), why


# --------------------------------------------------------------------------
# Raster correlation: one product, or the parallel hands together (2026-10-18)
# --------------------------------------------------------------------------
# A raster reduces one correlation.  Until 2026-10-18 it was always the
# first ticked one, so on RR / LL data a problem in LL alone did not show
# unless RR was unticked.  Each raster panel now chooses: a product, or
# PARALLEL_HANDS -- the mean of the two parallel hands, (XX+YY)/2 or
# (RR+LL)/2, the Stokes I-like view AIPS editors default to.  A sample of
# that view is valid only where both hands are unflagged, and a flag drawn
# on it applies to both hands.
PARALLEL_HANDS = "parallel"
_PARALLEL_PAIRS = (("XX", "YY"), ("RR", "LL"))
_PARALLEL_LABELS = tuple(h for pair in _PARALLEL_PAIRS for h in pair)


def is_parallel(pol) -> bool:
    return pol is not None and str(pol).lower() == PARALLEL_HANDS


def expand_polarization(pol, available) -> list:
    """The correlation labels *pol* stands for among *available* (in the
    data's order): ``[pol]`` for a product the data have, both parallel
    hands for ``PARALLEL_HANDS`` (one if only one is present), ``[]`` when
    nothing matches.  ``None`` stands for everything available."""
    avail = [str(p) for p in available]
    if pol is None:
        return avail
    if not is_parallel(pol):
        return [str(pol)] if str(pol) in avail else []
    for a, b in _PARALLEL_PAIRS:
        if a in avail and b in avail:
            return [p for p in avail if p in (a, b)]
    return [p for p in avail if p in _PARALLEL_LABELS][:1]


def parallel_label(available) -> str:
    """How the parallel-hands choice is named for data with *available*
    correlations, e.g. ``"(XX+YY)/2"``."""
    hands = expand_polarization(PARALLEL_HANDS, available)
    return f"({'+'.join(hands)})/2" if len(hands) == 2 else "parallel hands"


def select_polarization(vis, flag, pol):
    """``(vis, flag)`` reduced to what a raster of *pol* shows, or ``None``
    when this partition has none of it.  ``PARALLEL_HANDS`` averages the
    two hands' visibilities and flags a sample where either is flagged."""
    hands = expand_polarization(pol, vis.coords["polarization"].values)
    if not hands:
        return None
    if len(hands) == 1:
        return vis.sel(polarization=hands[0]), flag.sel(polarization=hands[0])
    with xr.set_options(keep_attrs=True):
        v = (vis.sel(polarization=hands[0], drop=True)
             + vis.sel(polarization=hands[1], drop=True)) * 0.5
        f = (flag.sel(polarization=hands[0], drop=True)
             | flag.sel(polarization=hands[1], drop=True))
    return v, f


def correlation_for_query(pol) -> Optional[list]:
    """The ``SelectionSpec.correlation`` that reads what *pol* needs (both
    hands for ``PARALLEL_HANDS``; ``_apply_selection`` keeps the labels a
    partition has)."""
    if pol is None:
        return None
    return list(_PARALLEL_LABELS) if is_parallel(pol) else [str(pol)]


# --------------------------------------------------------------------------
# Memory guard for scatter frames (2026-10-18)
# --------------------------------------------------------------------------
# A scatter holds every selected sample as a row of a DataFrame while it is
# built, binned and cached: about 65 bytes per sample on 10-20 M sample
# selections and 110 on 34 M (TW Hya, 8 GB Linux).  On a machine without
# swap (the 8 GB sandbox, some cluster nodes) a selection that does not fit
# gets the process killed -- with a remote kernel, a dead kernel.  On a
# laptop with swap and compressed memory the same selection loads, more
# slowly, and "available memory" says little about what will fit.
#
# So by default nothing is refused: a selection estimated to need more than
# 70 % of the memory available now is logged as a warning (it may be slow)
# and loaded.  A hard limit is opt-in: CUBEVIS_VISPLOT_MEMORY_GUARD=<MB>
# refuses, before reading, a scatter estimated to need more than that, with
# a message saying what to narrow.  (A first version refused by default and
# turned away selections that load fine on a Mac; Darrell, 2026-10-18.)
# Scatter averaging is applied to the read samples, so it does not lower
# the estimate.
MEMORY_GUARD_ENV = "CUBEVIS_VISPLOT_MEMORY_GUARD"
SCATTER_BYTES_PER_SAMPLE = 110
_MEMORY_WARN_FRACTION = 0.7


class SelectionTooLargeError(ValueError):
    """A selection whose scatter exceeds the limit set with
    ``CUBEVIS_VISPLOT_MEMORY_GUARD``; the message is for the user (status
    area, panel notice, exception)."""


def _available_memory_bytes() -> Optional[int]:
    """Memory the system can give this process now (Linux ``MemAvailable``,
    psutil elsewhere), else half the physical memory, else ``None``."""
    try:
        with open("/proc/meminfo") as f:
            for line in f:
                if line.startswith("MemAvailable:"):
                    return int(line.split()[1]) * 1024
    except OSError:
        pass
    try:
        import psutil
        return int(psutil.virtual_memory().available)
    except Exception:
        pass
    phys = _physical_memory_bytes()
    return phys // 2 if phys else None


def scatter_memory_budget() -> Optional[int]:
    """The hard limit in bytes from ``$CUBEVIS_VISPLOT_MEMORY_GUARD`` (MB),
    or ``None``: unset, ``off`` or not a number means no limit."""
    env = (os.environ.get(MEMORY_GUARD_ENV) or "").strip().lower()
    if not env or env in ("off", "0", "no", "false", "none"):
        return None
    try:
        return int(float(env) * (1 << 20))
    except ValueError:
        log.warning("%s=%r is not a number of MB or 'off'; no limit",
                    MEMORY_GUARD_ENV, env)
        return None


def _gb(n: float) -> str:
    return f"{n / (1 << 30):.1f} GB"


def check_scatter_memory(n_samples: int, n_layers: int) -> None:
    """Before a scatter of *n_samples* (summed over its *n_layers* layers)
    is read: raise ``SelectionTooLargeError`` if it exceeds the limit set
    with ``CUBEVIS_VISPLOT_MEMORY_GUARD``; otherwise only log a warning when
    it is large for the memory available now."""
    if n_samples <= 0:
        return
    need = n_samples * SCATTER_BYTES_PER_SAMPLE
    per = f" in {n_layers} layers" if n_layers > 1 else ""
    budget = scatter_memory_budget()
    if budget is not None:
        if need > budget:
            raise SelectionTooLargeError(
                f"Scatter: {n_samples / 1e6:.1f} M samples{per} need about "
                f"{_gb(need)}, over the {MEMORY_GUARD_ENV} limit of "
                f"{_gb(budget)}. Narrow the selection (field, scan, time, "
                f"SPW, antennas, correlations) or use a raster.")
        return
    avail = _available_memory_bytes()
    if avail and need > _MEMORY_WARN_FRACTION * avail:
        log.warning(
            "visplot: scatter of %.1f M samples%s needs about %s; %s is "
            "available now, so it may be slow (swapping). Set %s=<MB> to "
            "refuse selections above a limit instead.",
            n_samples / 1e6, per, _gb(need), _gb(avail), MEMORY_GUARD_ENV)


def _freeze(v):
    """A hashable stand-in for *v* (lists/tuples/sets/dicts/arrays -> tuples
    and frozensets), for building cache keys from a ``SelectionSpec``."""
    if isinstance(v, (list, tuple)):
        return tuple(_freeze(x) for x in v)
    if isinstance(v, (set, frozenset)):
        return frozenset(_freeze(x) for x in v)
    if isinstance(v, dict):
        return tuple(sorted(((k, _freeze(x)) for k, x in v.items()), key=lambda kv: repr(kv[0])))
    if isinstance(v, np.ndarray):
        return tuple(v.tolist())
    return v


#: Set (per thread) while a finalizer runs: cleanup must not block.
_FINALIZING = threading.local()


class finalizing:
    """``with finalizing(): obj.close()`` -- inside, cleanup that would wait
    for a lock (the frame cache's) skips instead.  For ``__del__``."""

    def __enter__(self):
        self._prev = getattr(_FINALIZING, "on", False)
        _FINALIZING.on = True
        return self

    def __exit__(self, *exc):
        _FINALIZING.on = self._prev
        return False


def _Axis_Z_SCORE():
    from ..axes import Axis
    return Axis.Z_SCORE


#: Selection fields a raw scatter frame does not depend on: they are
#: applied to the cached rows (flag view, scatter averaging).
_NOT_IN_RAW_KEY = ("flag_view", "avg_time", "avg_chan", "averaging")

#: Selection fields no frame depends on: freshness tokens compared
#: separately (``_FrameCache.get``), and ``uv_mirror``, applied to the
#: frames at render time (uvcoverage slice 2).
_NOT_IN_FINGERPRINT = ("cache_generation", "pending_version", "uv_mirror")


# Phase timing for the "visplot timing: Plot handled" line (2026-12-13):
# the backends add how long the parts of a scatter render took, in the
# thread doing the render; the plotter collects them around each panel's
# update.  Off (no list) unless a collector started it in this thread.
_PHASES = threading.local()


def phases_start() -> None:
    _PHASES.items = []


def phases_add(name: str, seconds: float) -> None:
    items = getattr(_PHASES, "items", None)
    if items is not None:
        items.append((name, seconds))


def phases_take() -> list:
    items = getattr(_PHASES, "items", None)
    _PHASES.items = None
    return items or []


RASTER_CACHE_ENV = "CUBEVIS_VISPLOT_RASTER_CACHE_MB"
"""MiB of raster results kept per data set (default 256; 0: none)."""
_RASTER_CACHE_DEFAULT_MB = 256


def _raster_cache_limit() -> int:
    env = (os.environ.get(RASTER_CACHE_ENV) or "").strip()
    try:
        mb = float(env) if env else _RASTER_CACHE_DEFAULT_MB
    except ValueError:
        mb = _RASTER_CACHE_DEFAULT_MB
    return max(0, int(mb * (1 << 20)))


def _columns_without(df: "pd.DataFrame", drop) -> "pd.DataFrame":
    """*df* without the columns in *drop*, sharing the other columns'
    data (``DataFrame.drop`` may copy them); a fresh 0..n-1 index."""
    cols = [c for c in df.columns if c not in drop]
    out = pd.DataFrame({c: df[c] for c in cols}, copy=False)   # keeps each column's dtype
    if not isinstance(out.index, pd.RangeIndex) or out.index.start != 0 or out.index.step != 1:
        out.reset_index(drop=True, inplace=True)
    out.attrs.update(df.attrs)
    return out


def _rows_without(df: "pd.DataFrame", rows: np.ndarray, drop) -> "pd.DataFrame":
    """Rows *rows* (positions) of *df*, without the columns in *drop*; a
    fresh 0..n-1 index; each column's dtype kept."""
    out = {}
    for c in df.columns:
        if c in drop:
            continue
        col = df[c]
        if isinstance(col.dtype, np.dtype):
            out[c] = np.take(col.to_numpy(copy=False), rows)
        else:                                   # categorical, string, ...
            out[c] = col.array.take(rows)
    res = pd.DataFrame(out, copy=False)
    res.attrs.update(df.attrs)
    return res


def _log_frame_read(xaxis, built: dict, seconds: float, hits: int) -> None:
    """One INFO line per read of scatter frames (2026-12-13): with the
    redraw lines it tells a re-read from a slow redraw.  *hits*: frames of
    the same request found in the cache."""
    try:
        nbytes = sum(_frame_nbytes(df) for df in built.values())
        rows = sum(len(df) for df in built.values())
        ys = ", ".join(f"{getattr(a, 'name', a)} {p}" for a, p in built)
    except Exception:
        return
    log.info("visplot timing: read %d scatter frame(s) vs %s (%s; %.0f MiB, %d rows) in %.2f s%s",
             len(built), getattr(xaxis, "name", xaxis), ys, nbytes / 2 ** 20, rows, seconds,
             f"; {hits} from the cache" if hits else "")


def _selection_fingerprint(selection) -> Optional[tuple]:
    """Hashable identity of everything in *selection* that decides which rows
    are read -- every field EXCEPT ``cache_generation``, which is a freshness
    token compared separately (see ``_FrameCache.get``).  ``None`` if it
    cannot be made hashable (the caller then simply does not cache)."""
    try:
        if dataclasses.is_dataclass(selection):
            fp = tuple((f.name, _freeze(getattr(selection, f.name)))
                       for f in dataclasses.fields(selection)
                       if f.name not in _NOT_IN_FINGERPRINT)
        else:
            fp = _freeze(selection)
        hash(fp)
        return fp
    except TypeError:
        return None


def _rows_of(df: "pd.DataFrame", sel) -> "pd.DataFrame":
    """The rows of a raw frame that *sel*'s baselines, antennas, fields and
    scans select -- the same rules as the backends' ``_apply_selection``
    (a baseline in its data orientation; an antenna at either end)."""
    if len(df) == 0:
        return df.copy()
    keep = np.ones(len(df), dtype=bool)
    a1 = df["baseline_antenna1_name"] if "baseline_antenna1_name" in df.columns else None
    a2 = df["baseline_antenna2_name"] if "baseline_antenna2_name" in df.columns else None
    if sel.baselines is not None and a1 is not None:
        m = np.zeros(len(df), dtype=bool)
        for p, q in sel.baselines:
            m |= ((a1 == p) & (a2 == q)).to_numpy()
        keep &= m
    elif sel.antenna_names is not None and a1 is not None:
        want = list(sel.antenna_names)
        keep &= (a1.isin(want) | a2.isin(want)).to_numpy()
    if sel.field_names is not None and "field_name" in df.columns:
        keep &= df["field_name"].isin(list(sel.field_names)).to_numpy()
    if sel.scan is not None and "scan_name" in df.columns:
        keep &= df["scan_name"].isin([str(x) for x in sel.scan]).to_numpy()
    out = df.loc[keep].reset_index(drop=True)
    out.attrs = dict(df.attrs)
    return out


def _frame_nbytes(df: pd.DataFrame) -> int:
    """Approximate in-memory size of *df*.  Shallow on purpose: ``deep=True``
    walks every element of an ``object`` column (seconds at 4M rows), and
    those columns hold pointers to a few shared strings, so the shallow
    figure is the honest one."""
    return int(df.memory_usage(index=False, deep=False).sum())


def _frame_extent(df: Optional[pd.DataFrame]) -> Optional[tuple]:
    """``(x_min, x_max, y_min, y_max)`` of *df*, or ``None`` if it is empty or
    missing.  Uses the value memoized in ``df.attrs["extent"]`` when the frame
    came from the cache (saving four O(N) passes per call)."""
    if df is None or len(df) == 0:
        return None
    ext = df.attrs.get("extent")
    if ext is not None:
        return ext
    return (float(df["x"].min()), float(df["x"].max()),
            float(df["y"].min()), float(df["y"].max()))


class _FrameCache:
    """Byte-budgeted LRU of per-layer frames.

    One entry per ``(backend token, x axis, y axis, polarization, selection
    fingerprint)``,
    so adding or dropping a layer reuses the others.  Each entry remembers the
    ``cache_generation`` it was built under: a lookup under a different
    generation is a miss and the stale entry is dropped on the spot, which is
    how "Reload" forces a fresh read with no extra call to the backend.  A
    frame larger than the whole budget is never stored.  Thread-safe: the
    lock is re-entrant so ``XArrayReader._query_columns_cached`` can hold it
    across a get-or-build.
    """

    def __init__(self, max_bytes: int, overflow: Optional[float] = None,
                 floor: Optional[int] = None, free_memory=None) -> None:
        self.max_bytes = int(max_bytes)
        #: free memory the cache leaves to everything else (``MEMORY_FLOOR_ENV``;
        #: 0: no floor) and how free memory is measured (tests pass their own)
        self.floor = _memory_floor_bytes() if floor is None else max(0, int(floor))
        self._free_memory = _free_memory_now if free_memory is None else free_memory
        self._free_seen = (None, -1e9)          # (bytes, monotonic time) of the last reading
        self._under_floor = False               # logged once per episode
        #: how far past ``max_bytes`` reserved memory may take the cache
        #: (a share of ``max_bytes``; ``GRID_OVERFLOW_ENV``)
        self.overflow = _grid_overflow_share() if overflow is None else max(0.0, float(overflow))
        self.lock = threading.RLock()
        self._d: "collections.OrderedDict" = collections.OrderedDict()
        self.bytes = 0
        #: memory held outside the frames but counted in the cache: a grid's
        #: rows in memory (``XArrayReader.preload``), by owner (backend token)
        self._reserved: dict = {}
        #: owners collected while the lock was busy (``try_drop_token``):
        #: their reservations go at the next locked call
        self._gone: set = set()
        self.hits = 0
        self.misses = 0
        self.evictions = 0
        #: frames given back, and frames not cached, because memory was low
        self.floor_evictions = 0
        self.floor_skips = 0

    def get(self, key, generation: int) -> Optional[pd.DataFrame]:
        with self.lock:
            entry = self._d.get(key)
            if entry is None:
                self.misses += 1
                return None
            gen, nbytes, frame = entry
            if gen != generation:
                self._drop(key)
                self.misses += 1
                return None
            self._d.move_to_end(key)
            self.hits += 1
            return frame

    # -- memory reserved in the cache (a grid's rows, gridplot 2026-11-17) --
    def _purge_gone(self) -> None:
        """(lock held) Reservations of owners collected meanwhile."""
        while self._gone:
            self._reserved.pop(self._gone.pop(), None)

    @property
    def reserved_bytes(self) -> int:
        with self.lock:
            self._purge_gone()
            return sum(self._reserved.values())

    def _ceiling(self) -> int:
        """Frames and reservations together never exceed this."""
        return int(self.max_bytes * (1.0 + self.overflow))

    def frame_budget(self) -> int:
        """What frames may take now: ``max_bytes`` with nothing reserved;
        otherwise what the reservations leave of ``max_bytes`` plus the
        overflow share (never more than ``max_bytes``)."""
        with self.lock:
            self._purge_gone()
            r = sum(self._reserved.values())
            if r <= 0:
                return self.max_bytes
            return max(0, min(self.max_bytes, self._ceiling() - r))

    def reserve_limit(self, owner) -> int:
        """The most *owner* may reserve: the cache's size plus the overflow
        share, less what the others have reserved."""
        with self.lock:
            others = sum(b for o, b in self._reserved.items() if o != owner)
            return max(0, self._ceiling() - others)

    def reserve(self, owner, nbytes: int) -> bool:
        """Count *nbytes* held by *owner* in the cache (replacing what it
        held), evicting frames to make room; False, and nothing reserved,
        if it is over ``reserve_limit``."""
        with self.lock:
            nbytes = int(nbytes)
            if self.max_bytes <= 0 or nbytes > self.reserve_limit(owner):
                return False
            self._reserved[owner] = nbytes
            self._shrink("rows held for a grid")
            return True

    def release(self, owner, blocking: bool = True) -> None:
        """*owner*'s reservation ends (non-blocking from a finalizer: left
        to the next ``reserve``/``release`` then)."""
        if not self.lock.acquire(blocking=blocking):
            self._gone.add(owner)
            return
        try:
            self._reserved.pop(owner, None)
        finally:
            self.lock.release()

    def _shrink(self, why: str = FRAME_CACHE_ENV) -> None:
        budget = self.frame_budget()
        while self.bytes > budget and self._d:
            old_key, (_g, old_bytes, _f) = self._d.popitem(last=False)
            self.bytes -= old_bytes
            log.info("visplot frame cache: evicted a %.0f MiB frame to stay within "
                     "%.0f MiB (%s)", old_bytes / 2**20, budget / 2**20, why)
            self.evictions += 1

    # -- the floor: free memory the cache leaves alone (2026-12-13) ---------
    def _free_now(self, fresh: bool = False) -> Optional[int]:
        """Free memory, re-measured at most every ``_FREE_MEMORY_TTL``
        seconds unless *fresh*."""
        b, t = self._free_seen
        now = time.monotonic()
        if fresh or b is None or now - t > _FREE_MEMORY_TTL:
            try:
                b = self._free_memory()
            except Exception:
                b = None
            self._free_seen = (b, now)
        return b

    def relieve(self) -> int:
        """If free memory is under the floor, give back frames, least
        recently used first, until what they held covers the shortfall (or
        none is left).  Returns the shortfall in bytes (0: memory is fine,
        or cannot be measured, or there is no floor).  Called before a
        frame is read and before one is cached."""
        if self.floor <= 0:
            return 0
        with self.lock:
            free = self._free_now(fresh=True)
            if free is None or free >= self.floor:
                if self._under_floor and free is not None:
                    log.info("visplot frame cache: %.1f GiB free again; caching resumes",
                             free / 2 ** 30)
                self._under_floor = False
                return 0
            short = self.floor - free
            given = 0
            while given < short and self._d:
                _k, (_g, nb, _f) = self._d.popitem(last=False)
                self.bytes -= nb
                given += nb
                self.evictions += 1
                self.floor_evictions += 1
            if not self._under_floor:
                log.warning("visplot frame cache: memory is low (%.1f GiB free, %.1f GiB kept "
                            "free); gave back %.0f MiB of frames and caches no more until "
                            "memory is free again (%s=<MiB> sets what is kept free; 0: off)",
                            free / 2 ** 30, self.floor / 2 ** 30, given / 2 ** 20,
                            MEMORY_FLOOR_ENV)
                self._under_floor = True
            # Frames given back free memory when garbage collected, if no
            # panel still holds them: take the estimate, not a new reading
            # that has not caught up yet.
            self._free_seen = (free + given, time.monotonic())
            return short

    def put(self, key, generation: int, frame: pd.DataFrame) -> bool:
        with self.lock:
            self._drop(key)
            nbytes = _frame_nbytes(frame)
            if self.max_bytes > 0 and nbytes <= self.max_bytes and self.relieve() > 0:
                # Memory is low: this frame is not kept (it is freed once
                # its panel lets it go) -- the next redraw re-reads it.
                self.floor_skips += 1
                return False
            if self.max_bytes > 0 and self.max_bytes >= nbytes > self.frame_budget():
                log.info("visplot frame cache: a %.0f MiB frame is not cached while a "
                         "grid holds %.0f MiB of rows in the cache", nbytes / 2**20,
                         self.reserved_bytes / 2**20)
                return False
            if self.max_bytes <= 0 or nbytes > self.max_bytes:
                if self.max_bytes > 0:
                    # A frame larger than the whole budget is re-read from
                    # disk on EVERY redraw / flag operation -- say so.
                    log.warning("visplot frame cache: a %.0f MiB frame exceeds the %.0f MiB "
                                "budget and is not cached (every redraw re-reads it); set "
                                "%s to raise the budget", nbytes / 2**20,
                                self.max_bytes / 2**20, FRAME_CACHE_ENV)
                return False
            self._d[key] = (generation, nbytes, frame)
            self.bytes += nbytes
            self._shrink()
            return key in self._d

    def _drop(self, key) -> None:
        entry = self._d.pop(key, None)
        if entry is not None:
            self.bytes -= entry[1]

    def drop_token(self, token) -> int:
        """Drop every entry belonging to backend *token* (the first element of
        each key); returns how many.  Called when a backend closes.  Blocks
        for the lock like any ordinary method here -- for an explicit,
        user-initiated close() a brief wait is fine and expected. See
        ``try_drop_token`` for the non-blocking variant a ``weakref.finalize``
        callback must use instead."""
        with self.lock:
            keys = [k for k in self._d if k[0] == token]
            for k in keys:
                self._drop(k)
            return len(keys)

    def try_drop_token(self, token) -> int:
        """Non-blocking sibling of ``drop_token``, for ``_drop_backend_frames``
        -- a ``weakref.finalize`` callback, which can fire at essentially any
        allocation point (2026-09 fix, found via a real hang's full stack
        trace: this callback firing on a dask worker thread while
        ``XArrayReader._query_columns_cached`` held this same lock across its
        own build call deadlocked the two -- see that method's own comment
        for the full cycle). A finalizer must never block: if the lock is
        contended right now, this backend's entries are simply left for the
        normal LRU/budget eviction to reclaim later rather than making the
        callback wait on a lock some unrelated thread might be holding for an
        unbounded time. Returns 0 (not the true count) when skipped this way
        -- there is no count to report since nothing was inspected.
        """
        if not self.lock.acquire(blocking=False):
            self._gone.add(token)          # its reservation, at the next locked call
            return 0
        try:
            self._reserved.pop(token, None)
            keys = [k for k in self._d if k[0] == token]
            for k in keys:
                self._drop(k)
            return len(keys)
        finally:
            self.lock.release()

    def count_token(self, token) -> int:
        with self.lock:
            return sum(1 for k in self._d if k[0] == token)

    def clear(self) -> None:
        with self.lock:
            self._d.clear()
            self.bytes = 0

    def stats(self) -> dict:
        with self.lock:
            return {"entries": len(self._d), "bytes": self.bytes,
                    "max_bytes": self.max_bytes, "reserved_bytes": sum(self._reserved.values()),
                    "frame_budget": self.frame_budget(), "overflow": self.overflow,
                    "hits": self.hits,
                    "misses": self.misses, "evictions": self.evictions,
                    "floor": self.floor, "floor_evictions": self.floor_evictions,
                    "floor_skips": self.floor_skips}


_GLOBAL_FRAME_CACHE: Optional[_FrameCache] = None
_GLOBAL_FRAME_CACHE_LOCK = threading.Lock()


def _global_frame_cache() -> _FrameCache:
    """The ONE frame cache of this process, created on first use.

    Process-wide on purpose (Part 6): a per-backend budget of "a quarter of
    memory" multiplies by the number of backends -- three plotters in one
    Jupyter kernel would claim three quarters of RAM, and a backend that was
    never closed would hold its frames until garbage collection.  One shared
    budget bounds the total whatever the number of backends; each backend's
    entries carry its own token (the first element of every key), so a
    backend can never be served another's frames, and closing or collecting a
    backend drops exactly its entries.
    """
    global _GLOBAL_FRAME_CACHE
    with _GLOBAL_FRAME_CACHE_LOCK:
        if _GLOBAL_FRAME_CACHE is None:
            _GLOBAL_FRAME_CACHE = _FrameCache(_default_frame_cache_bytes())
        return _GLOBAL_FRAME_CACHE


def _drop_backend_frames(token) -> None:
    """``weakref.finalize`` callback: a backend was collected without close().

    Uses ``try_drop_token`` (non-blocking), not ``drop_token`` -- see that
    method's own docstring for why a finalizer must never block on this
    lock.
    """
    cache = _GLOBAL_FRAME_CACHE
    if cache is not None:
        cache.try_drop_token(token)


class XArrayReader(abc.ABC):
    """Abstract base class for MSv2 and MSv4 data readers.

    Subclasses wrap either ``xarray-ms`` (MSv2 via ``arcae``) or
    ``xradio`` (MSv4 Zarr), presenting an identical MSv4-structured
    interface to the layers above.

    All public methods accept ``Axis`` members — never bare strings —
    for axis arguments.  Selection parameters are conveyed through
    ``SelectionSpec`` instances whose fields use human-readable string
    identifiers.

    Instances are **read-only**.  Flag persistence is the
    ``FlagDB``'s responsibility.
    """

    # ------------------------------------------------------------------ #
    # Lifecycle                                                            #
    # ------------------------------------------------------------------ #

    # ------------------------------------------------------------------ #
    # UV range (HRS A1, 2026-10-11) -- shared by both backends'           #
    # _apply_selection                                                     #
    # ------------------------------------------------------------------ #

    @staticmethod
    def _apply_autocorr(ds, sel):
        """Drop (``"exclude"``) or keep only (``"only"``) the baselines from
        an antenna to itself, per ``sel.autocorr``.  Under ``"exclude"`` an
        autocorrelation named in ``sel.baselines`` stays.  Shared by both
        backends' ``_apply_selection``."""
        mode = getattr(sel, "autocorr", None)
        if mode not in ("exclude", "only"):
            return ds
        if not ("baseline_antenna1_name" in ds.coords
                and "baseline_antenna2_name" in ds.coords):
            return ds
        a1 = np.asarray(ds.coords["baseline_antenna1_name"].values).astype(str)
        a2 = np.asarray(ds.coords["baseline_antenna2_name"].values).astype(str)
        auto = a1 == a2
        if mode == "only":
            keep = auto
        else:
            keep = ~auto
            named = {(str(x), str(y)) for x, y in (sel.baselines or ())}
            if named:
                keep |= auto & np.array([(x, y) in named for x, y in zip(a1, a2)],
                                        dtype=bool)
        if keep.all():
            return ds
        bdim = ds.coords["baseline_antenna1_name"].dims[0]
        return ds.isel({bdim: keep})

    @staticmethod
    def _uv_ref_frequency(ds) -> Optional[float]:
        """Centre frequency (Hz) of *ds*'s spectral window, the frequency
        a UV range in wavelengths is measured at; ``None`` if unknown."""
        try:
            f = np.asarray(ds.coords["frequency"].values, dtype=np.float64)
            f = f[np.isfinite(f)]
            return float(0.5 * (f.min() + f.max())) if f.size else None
        except Exception:
            return None

    @staticmethod
    def _apply_uv_range(ds, uv_range, ref_freq: Optional[float]):
        """Make the rows of *ds* whose UV distance is outside *uv_range*
        look like rows the data do not have.

        A row is one baseline at one time, and its UV distance is one
        number, so the selection is by row -- as CASA's ``uvrange`` is.
        xarray-ms (and Processing Sets made from it) represent an absent
        row as NaN visibilities, weights, UVW and effective integration
        time with every flag set; out-of-range rows are given exactly
        that, lazily.  Everything downstream then leaves them out the way
        it already leaves out absent rows: plots and statistics (NaN),
        the flag evaluator (``flag_engine.valid_mask``: such samples are
        never changed by a flag), and baseline stepping
        (``baselines_with_rows``: finite UVW).

        ``uv_range`` is ``[[lo, hi, unit], ...]`` (see
        ``SelectionSpec.uv_range``).  Without UVW, or without a frequency
        for a range in wavelengths, nothing can be decided and *ds* is
        returned unchanged (logged).
        """
        if not uv_range or "UVW" not in ds.data_vars:
            if uv_range:
                log.warning("uv_range ignored: no UVW in this data")
            return ds
        uvw = ds["UVW"]
        lab = next((d for d in uvw.dims if d not in ("time",)
                    and d in ds.coords and ds.coords[d].size == 3), None)
        if lab is None:
            log.warning("uv_range ignored: cannot find the UVW component axis")
            return ds
        u = uvw.isel({lab: 0})
        v = uvw.isel({lab: 1})
        dist = np.sqrt(u * u + v * v)              # metres, (time, baseline)
        keep = None
        for lo, hi, unit in uv_range:
            x = dist
            if unit == "lambda":
                if not ref_freq:
                    log.warning("uv_range in wavelengths ignored: no frequency")
                    return ds
                x = dist * (ref_freq / 299_792_458.0)
            m = xr.ones_like(x, dtype=bool)
            if lo is not None:
                m = m & (x >= float(lo))
            if hi is not None:
                m = m & (x <= float(hi))
            keep = m if keep is None else (keep | m)
        # NaN distance (an absent row) is already absent: leave it.
        drop = ~keep & np.isfinite(dist)
        bdims = set(dist.dims)
        out = {}
        for name, var in ds.data_vars.items():
            if not bdims.issubset(var.dims):
                continue
            if var.dtype.kind in "fc":
                out[name] = var.where(~drop)
            elif var.dtype.kind in "biu" and name.upper().startswith("FLAG"):
                # DataArray.where, not xr.where: it keeps the variable's
                # and its coordinates' attrs (the spectral window name
                # lives on the frequency coordinate's attrs).
                out[name] = var.where(~drop, 1).astype(var.dtype)
        if not out:
            return ds
        res = ds.assign(out)
        for c in ds.coords:                      # belt and braces
            if res.coords[c].attrs != ds.coords[c].attrs:
                res.coords[c].attrs = dict(ds.coords[c].attrs)
        return res

    @abc.abstractmethod
    def open(self) -> None:
        """Open the underlying data source.

        Called once after construction.  Should be idempotent if called
        more than once.
        """

    @abc.abstractmethod
    def close(self) -> None:
        """Release resources held by the underlying data source."""

    def __enter__(self) -> "XArrayReader":
        self.open()
        return self

    def __exit__(self, *_: object) -> None:
        self.close()

    # ------------------------------------------------------------------ #
    # Cached per-MS scan/antenna lookups (colorize-by-axis Part 2         #
    # follow-up, 2026-09)                                                 #
    # ------------------------------------------------------------------ #
    #
    # Shared here (concrete methods on the ABC, not abstract) rather than
    # duplicated per-backend, unlike e.g. _partition_spw_ident -- both
    # only ever need coordinates Part 2 already made uniform across both
    # backends (scan_name, baseline_id, baseline_antenna1_name/2), so
    # there's no backend-specific logic that would force a split. This
    # is also, deliberately, the same specific bug class this project
    # already hit once (OPT-B carrying its own copy of the id-cols logic
    # and quietly missing an update the other copy got) -- putting this
    # here instead means it structurally cannot recur for this piece.
    #
    # Cache storage is lazily attached to instances via getattr/setattr
    # rather than requiring an __init__ on this ABC (it doesn't have
    # one, and neither concrete backend's own __init__ needs to know
    # this exists). Each backend's close() clears both caches for
    # hygiene, but note neither holds anything but small coordinate
    # arrays/strings -- never VISIBILITY data -- so the memory cost of
    # not clearing them would be negligible even if a call site forgot.

    def _partition_identity(self, raw_ds: "xr.Dataset") -> _PartitionIdentity:
        """Stable identity for *raw_ds* -- see ``_PartitionIdentity``.

        Must be called with the raw (pre-``_apply_selection``) partition,
        never an already-selected one.
        """
        spw_ident, _kind = self._partition_spw_ident(raw_ds)
        t = raw_ds.coords["time"].values
        return _PartitionIdentity(
            spw_ident=spw_ident,
            t_min=float(t.min()) if t.size else 0.0,
            t_max=float(t.max()) if t.size else 0.0,
            t_size=int(t.size),
        )

    def _scan_lookup_for_partition(
        self, raw_ds: "xr.Dataset"
    ) -> Optional[_PartitionScanLookup]:
        """Return *raw_ds*'s scan lookup, building and caching it on
        first use; ``None`` if this partition has no ``scan_name``
        coordinate at all.

        Must be called with the raw partition (see
        ``_partition_identity``'s docstring) -- the returned lookup is
        applied afterward via ``_scan_time_index`` against the
        *selected* dataset's own (small) ``time`` coordinate, which is
        what makes correctness independent of which subset of the
        partition that particular query selected.
        """
        if "scan_name" not in raw_ds.coords or "time" not in raw_ds.coords:
            return None
        cache = getattr(self, "_scan_lookup_cache", None)
        if cache is None:
            cache = {}
            self._scan_lookup_cache = cache
        key = self._partition_identity(raw_ds)
        hit = cache.get(key)
        if hit is not None:
            return hit
        t = np.asarray(raw_ds.coords["time"].values)
        s = raw_ds.coords["scan_name"].values.astype(str)
        order = np.argsort(t)
        field_codes = None
        field_names = self._field_categories()
        if field_names is not None and "field_name" in raw_ds.coords:
            f = raw_ds.coords["field_name"].values.astype(str)
            # ``field_names`` is sorted and contains every partition's
            # names, so searchsorted is an exact lookup here.
            field_codes = np.searchsorted(field_names, f[order]).astype(np.int32)
        scan_codes = None
        scan_cats = self._scan_categories()
        if scan_cats is not None:
            scan_codes = np.searchsorted(scan_cats, s[order]).astype(np.int16)
        lookup = _PartitionScanLookup(
            identity=key, time_values=t[order], scan_names=s[order],
            field_codes=field_codes, scan_codes=scan_codes,
        )
        cache[key] = lookup
        return lookup

    def _scan_time_index(
        self,
        lookup: Optional[_PartitionScanLookup],
        ds: "xr.Dataset",
    ) -> Optional["xr.DataArray"]:
        """Small integer-position array mapping *ds*'s own ``time``
        coordinate values to their index in *lookup*'s sorted
        ``time_values`` -- e.g. shape ``(n_time,)`` for this partition,
        never the full sample grid.

        This exists because of a real, measured lesson from the first
        version of this fix: looking scan names up by *value* (via
        ``np.searchsorted`` against the millions of already-broadcast/
        raveled/filtered ``time`` values a query produces) still cost
        ~250ms per ~4M output rows in practice -- ``searchsorted``'s
        cost scales with the *query* array size, and the query array
        here is the full per-row output, not the small per-partition
        table. Antenna names never had this problem because
        ``baseline_id`` is already a small integer, cheap to fancy-index
        directly (~20ms for the same ~4M rows, confirmed by direct
        microbenchmark) -- this function gives scan_name the same
        property by doing the one *value*-based comparison exactly once,
        here, against ``ds``'s own small ``time`` coordinate (a few
        hundred elements, not millions), and returning a small integer
        array to broadcast/ravel/filter exactly like ``baseline_id``
        already is. The caller fancy-indexes ``lookup.scan_names`` with
        this (already broadcast, raveled, and filtered) index array at
        the end, rather than calling any per-row value-lookup at all.
        """
        if lookup is None or "time" not in ds.coords:
            return None
        t = np.asarray(ds.coords["time"].values)
        idx = np.searchsorted(lookup.time_values, t)
        idx = np.clip(idx, 0, len(lookup.time_values) - 1)
        return xr.DataArray(idx, dims=("time",), coords={"time": ds.coords["time"]})

    def _antenna_lookup_table(
        self,
    ) -> Optional[tuple[np.ndarray, np.ndarray]]:
        """MS-wide antenna-name lookup arrays, indexed directly by
        ``baseline_id`` (``ant1_names[bid]``, ``ant2_names[bid]``),
        built once and cached for the life of the open backend.
        ``None`` if no partition carries the needed coordinates at all.

        Matches ``identity_tables()``'s own existing assumption that
        this mapping is consistent across every partition of an open MS
        (first partition to report a given ``baseline_id`` wins) --
        unlike scan_name, this is not partition-scoped, so one MS-wide
        table suffices rather than a per-partition cache.
        """
        _unset = "_unset"
        cached = getattr(self, "_antenna_lookup", _unset)
        if cached is not _unset:
            return cached
        table: dict[int, tuple[str, str]] = {}
        for raw_ds in self._iter_visibility_partitions():
            if not ("baseline_antenna1_name" in raw_ds.coords
                    and "baseline_id" in raw_ds.coords):
                continue
            bl_ids = raw_ds.coords["baseline_id"].values.astype(np.int64)
            ant1 = raw_ds.coords["baseline_antenna1_name"].values.astype(str)
            ant2 = raw_ds.coords["baseline_antenna2_name"].values.astype(str)
            uniq_ids, first_idx = np.unique(bl_ids, return_index=True)
            for bid, idx in zip(uniq_ids, first_idx):
                bid_i = int(bid)
                if bid_i not in table:
                    table[bid_i] = (str(ant1[idx]), str(ant2[idx]))
        if not table:
            self._antenna_lookup = None
            return None
        max_bid = max(table)
        ant1_arr = np.full(max_bid + 1, "", dtype=object)
        ant2_arr = np.full(max_bid + 1, "", dtype=object)
        for bid, (a1, a2) in table.items():
            ant1_arr[bid] = a1
            ant2_arr[bid] = a2
        result = (ant1_arr, ant2_arr)
        self._antenna_lookup = result
        return result

    @staticmethod
    def _apply_antenna_lookup(
        lookup: Optional[tuple[np.ndarray, np.ndarray]],
        baseline_id_column: np.ndarray,
    ) -> Optional[tuple[np.ndarray, np.ndarray]]:
        """Vectorized map of *baseline_id_column* to (ant1, ant2) name
        arrays via *lookup* (from ``_antenna_lookup_table``)."""
        if lookup is None:
            return None
        ant1_arr, ant2_arr = lookup
        bid = baseline_id_column.astype(np.int64)
        # Out-of-range ids shouldn't occur, but this is a rendering hot
        # path -- fail soft (empty string) rather than raise.
        oob = (bid < 0) | (bid >= len(ant1_arr))
        safe = np.clip(bid, 0, len(ant1_arr) - 1)
        ant1 = np.where(oob, "", ant1_arr[safe])
        ant2 = np.where(oob, "", ant2_arr[safe])
        return ant1, ant2

    @staticmethod
    def _baseline_ids_with_data(ds: "xr.Dataset") -> Optional[np.ndarray]:
        """Baseline ids in *ds* that have at least one row, or ``None`` if
        that cannot be told from a cheap, non-visibility variable.

        ``TIME_CENTROID`` (dims ``time`` x ``baseline_id``) is NaN exactly
        where the regular ``(time, baseline_id)`` grid has no row, so
        ``isfinite(...).any('time')`` is the presence mask.  It is a small
        float array -- read in ~ms for a partition, against the GBs of
        VISIBILITY it stands in for (measured on the test MS: 210 of 325
        baselines, agreeing with the ANTENNA1/ANTENNA2 columns read via
        casacore).  Returns ``None`` (never raises) if the variable is
        absent or shaped unexpectedly, so a backend without it simply gets
        no filtering.
        """
        try:
            if "TIME_CENTROID" not in ds.data_vars or "baseline_id" not in ds.coords:
                return None
            tc = ds["TIME_CENTROID"]
            if set(tc.dims) != {"time", "baseline_id"}:
                return None
            ok = np.isfinite(tc.transpose("time", "baseline_id").values).any(axis=0)
            return ds.coords["baseline_id"].values.astype(np.int64)[ok]
        except Exception:
            return None

    def _scan_categories(self) -> Optional[np.ndarray]:
        """MS-wide, sorted, unique scan names (the shared category list every
        partition's scan codes index into); ``None`` if no partition has a
        ``scan_name`` coordinate.  Built once from coordinate arrays only."""
        _unset = "_unset"
        cached = getattr(self, "_scan_cats", _unset)
        if cached is not _unset:
            return cached
        names: set[str] = set()
        for raw_ds in self._iter_visibility_partitions():
            if "scan_name" in raw_ds.coords:
                names.update(str(v) for v in np.unique(raw_ds.coords["scan_name"].values.astype(str)))
        result = np.array(sorted(names), dtype=object) if names else None
        self._scan_cats = result
        return result

    def _spw_categories(self) -> Optional[np.ndarray]:
        """MS-wide, sorted, unique ``str(spw identity)`` over every partition
        (an identity may be an int id or a name string -- see
        ``_partition_spw_ident`` -- so both are compared as strings, which is
        also how ``_categorize`` compares them)."""
        _unset = "_unset"
        cached = getattr(self, "_spw_cats", _unset)
        if cached is not _unset:
            return cached
        idents: set[str] = set()
        for raw_ds in self._iter_visibility_partitions():
            ident, _kind = self._partition_spw_ident(raw_ds)
            if ident is not None:
                idents.add(str(ident))
        result = np.array(sorted(idents), dtype=object) if idents else None
        self._spw_cats = result
        return result

    def _antenna_code_tables(self):
        """``(names, code1_by_bid, code2_by_bid)`` for the two antenna
        columns, or ``None``: MS-wide sorted antenna names plus, for each
        baseline id, the int16 code of its first / second antenna (``-1`` for
        an id no partition reported).  Derived once from
        ``_antenna_lookup_table`` and cached."""
        _unset = "_unset"
        cached = getattr(self, "_ant_code_tab", _unset)
        if cached is not _unset:
            return cached
        lookup = self._antenna_lookup_table()
        if lookup is None:
            self._ant_code_tab = None
            return None
        ant1, ant2 = lookup
        p1, p2 = np.asarray(ant1 != ""), np.asarray(ant2 != "")
        names = sorted({str(a) for a in ant1[p1]} | {str(a) for a in ant2[p2]})
        if not names:
            self._ant_code_tab = None
            return None
        cats = np.array(names, dtype=object)

        def codes(arr, present):
            out = np.full(len(arr), -1, dtype=np.int16)
            out[present] = np.searchsorted(cats, arr[present].astype(str))
            return out

        result = (cats, codes(ant1, p1), codes(ant2, p2))
        self._ant_code_tab = result
        return result

    def _field_categories(self) -> Optional[np.ndarray]:
        """MS-wide, sorted, unique field names -- the shared category list
        every partition's field codes index into.  ``None`` if no partition
        carries a ``field_name`` coordinate.

        Built once (coordinate arrays only -- no VISIBILITY read) and cached
        for the life of the open backend, like ``_antenna_lookup_table``.
        Names, not ids: that is what the hover line shows ("Field: 3c279")
        and what a user recognizes.  Two distinct fields sharing one name
        (a mosaic whose pointings are all called the same) therefore share
        a category, which for colorizing is the right reading of "color by
        field".
        """
        _unset = "_unset"
        cached = getattr(self, "_field_cats", _unset)
        if cached is not _unset:
            return cached
        names: set[str] = set()
        for raw_ds in self._iter_visibility_partitions():
            if "field_name" in raw_ds.coords:
                names.update(str(v) for v in
                             np.unique(raw_ds.coords["field_name"].values.astype(str)))
        result = np.array(sorted(names), dtype=object) if names else None
        self._field_cats = result
        return result

    def _baseline_table(self) -> Optional[tuple[np.ndarray, np.ndarray]]:
        """``(code_of_bid, labels)`` for the Baseline colorize axis, built
        once from ``_antenna_lookup_table`` and cached.

        ``labels[c]`` is ``"ant1&ant2"`` -- the same spelling the hover line
        uses ("BL: DA42&DA48") -- unique across the MS; ``code_of_bid[bid]``
        is that baseline's index into ``labels`` (``-1`` for a baseline id
        no partition reported).  Unique labels are required by
        ``Categorical.from_codes``; two baseline ids that resolve to the
        same antenna pair (possible across sub-arrays) share a label and
        therefore a category.
        """
        _unset = "_unset"
        cached = getattr(self, "_baseline_tab", _unset)
        if cached is not _unset:
            return cached
        lookup = self._antenna_lookup_table()
        if lookup is None:
            self._baseline_tab = None
            return None
        ant1, ant2 = lookup
        used = np.flatnonzero(np.asarray(ant1 != "") | np.asarray(ant2 != ""))
        if used.size == 0:
            self._baseline_tab = None
            return None
        raw = [f"{ant1[b]}&{ant2[b]}" for b in used]
        label_codes, labels = pd.factorize(np.array(raw, dtype=object))
        code_of_bid = np.full(len(ant1), -1, dtype=np.int32)
        code_of_bid[used] = label_codes.astype(np.int32)
        result = (code_of_bid, np.asarray(labels, dtype=object))
        self._baseline_tab = result
        return result

    def antenna_positions(self) -> dict:
        """``{antenna_name: (x, y, z)}`` in metres, from the store's antenna
        sub-tables; empty when it has none.  Read once and cached.

        Both formats attach an ``antenna_xds`` node (``ANTENNA_POSITION``
        over ``antenna_name``) to each visibility partition.  Positions
        are taken from every such node, first seen wins: partitions of
        one observation agree, and an antenna present in only some of
        them is still found.
        """
        cached = getattr(self, "_antenna_pos", None)
        if cached is not None:
            return cached
        out: dict = {}
        dt = getattr(self, "_datatree", None)
        try:
            nodes = list(dt.subtree) if dt is not None else []
        except Exception:
            nodes = []
        for node in nodes:
            try:
                ds = node.ds
                if ("ANTENNA_POSITION" not in ds.data_vars
                        or "antenna_name" not in ds.coords):
                    continue
                pos = ds["ANTENNA_POSITION"]
                other = [d for d in pos.dims if d != "antenna_name"]
                if len(other) != 1:
                    continue
                vals = np.asarray(pos.transpose("antenna_name", other[0]).values,
                                  dtype=np.float64)
                names = np.asarray(ds.coords["antenna_name"].values).astype(str)
                for name, xyz in zip(names, vals):
                    if name not in out and xyz.size >= 3 and np.isfinite(xyz[:3]).all():
                        out[str(name)] = (float(xyz[0]), float(xyz[1]), float(xyz[2]))
            except Exception:
                log.debug("antenna_positions: node skipped", exc_info=True)
        self._antenna_pos = out
        return out

    def _baseline_lengths(self, baseline_antennas: dict) -> Optional[dict]:
        """``{baseline_id: metres}`` for *baseline_antennas*
        (``baseline_id -> (ant1, ant2)``), or ``None`` without positions."""
        pos = self.antenna_positions()
        if not pos:
            return None
        out = {}
        for bid, (a1, a2) in baseline_antennas.items():
            p1, p2 = pos.get(str(a1)), pos.get(str(a2))
            if p1 is None or p2 is None:
                continue
            d = float(np.linalg.norm(np.subtract(p1, p2)))
            if np.isfinite(d):
                out[int(bid)] = d
        return out

    def _identity_categoricals(
        self,
        scan_lookup: Optional[_PartitionScanLookup],
        scan_time_idx: Optional[np.ndarray],
        baseline_id: Optional[np.ndarray],
        *,
        spw_ident: object = None,
        pol: Optional[str] = None,
        n: Optional[int] = None,
    ) -> dict[str, "pd.Categorical"]:
        """Every per-row IDENTITY column for one partition's already-filtered
        output rows, as ``pandas.Categorical``: ``scan_name``, ``field_name``,
        ``baseline_name``, ``baseline_antenna1_name``,
        ``baseline_antenna2_name``, ``spw`` and ``polarization`` (the last two
        need *n*, the row count, and *spw_ident* / *pol*).

        Part 6b (2026-09) extended this from Field and Baseline to ALL of
        them.  Before, scan and the two antennas were per-row ``object``
        columns (~0.17 s each per 4M rows to build, 8 B/row of pointers) and
        ``spw`` / ``polarization`` were per-row pandas ``str`` columns (38 and
        10 B/row): ~80 of a frame's 111 B/row and ~0.65 s of a 1.7 s read,
        paid on every read whether or not any layer colored by them -- and now
        also held by every cached frame.  As Categoricals they are 1-2 B/row
        each and a fancy-index of a small int array to build.

        Why categorical and not strings.  ``scan_name`` and the two antenna
        columns are per-row ``object`` strings, and measured at ~0.17 s per
        4M rows *per column* (see ``_as_object_column``) -- paid on every
        render whether or not any layer colors by them.  Adding two more of
        those would grow that always-on cost.  A ``Categorical`` is a small
        integer code per row plus one shared category list: building it is a
        fancy-index of an int array and ``from_codes`` (a range check), a few
        tens of ms at 4M rows, and it is 1-4 bytes per row instead of a
        pointer to a Python string.  ``_scatter_render._categorize`` reads
        the codes directly, so it is also cheaper to *consume*.

        Every partition shares the same category list (``_field_categories``
        / ``_baseline_table`` are MS-wide), so ``pd.concat`` of the
        per-partition frames keeps the categorical dtype instead of falling
        back to ``object`` -- the reason the lists are MS-wide rather than
        per-partition.

        *scan_time_idx* is the same integer array the caller already used
        to look up ``scan_name`` (see ``_scan_time_index``).  Returns only
        the columns that could be built (possibly ``{}``).
        """
        out: dict[str, pd.Categorical] = {}
        scan_cats = self._scan_categories()
        if (scan_cats is not None and scan_lookup is not None
                and scan_lookup.scan_codes is not None
                and scan_time_idx is not None):
            out["scan_name"] = pd.Categorical.from_codes(
                scan_lookup.scan_codes[scan_time_idx], categories=scan_cats)
        cats = self._field_categories()
        if (cats is not None and scan_lookup is not None
                and scan_lookup.field_codes is not None
                and scan_time_idx is not None):
            out["field_name"] = pd.Categorical.from_codes(
                scan_lookup.field_codes[scan_time_idx], categories=cats)
        if baseline_id is not None:
            bid = np.asarray(baseline_id).astype(np.int64)

            def by_bid(table):
                """*table* indexed by baseline id; ``-1`` for an id outside it."""
                oob = (bid < 0) | (bid >= len(table))
                codes = table[np.clip(bid, 0, len(table) - 1)]
                return np.where(oob, -1, codes) if oob.any() else codes

            tab = self._baseline_table()
            if tab is not None:
                code_of_bid, labels = tab
                out["baseline_name"] = pd.Categorical.from_codes(
                    by_bid(code_of_bid), categories=labels)
            ants = self._antenna_code_tables()
            if ants is not None:
                names, code1, code2 = ants
                out["baseline_antenna1_name"] = pd.Categorical.from_codes(
                    by_bid(code1), categories=names)
                out["baseline_antenna2_name"] = pd.Categorical.from_codes(
                    by_bid(code2), categories=names)
        if spw_ident is not None and n is not None:
            spw_cats = self._spw_categories()
            if spw_cats is not None:
                code = int(np.searchsorted(spw_cats, str(spw_ident)))
                # searchsorted returns an INSERTION point for a value that is
                # not in the list -- which would silently label every row with
                # a neighbouring SPW.  The list is built from these same
                # partitions so it cannot happen, but a wrong label is the
                # worst failure here, so verify instead of trusting.
                if code < len(spw_cats) and spw_cats[code] == str(spw_ident):
                    out["spw"] = pd.Categorical.from_codes(
                        np.full(n, code, dtype=np.int16), categories=spw_cats)
        if pol is not None and n is not None:
            out["polarization"] = pd.Categorical.from_codes(
                np.zeros(n, dtype=np.int8),
                categories=np.array([str(pol)], dtype=object))
        return out

    @staticmethod
    def _as_object_column(values: np.ndarray, index) -> pd.Series:
        """Wrap *values* (a numpy object-dtype array of many distinct
        strings) as a plain-``object``-dtype pandas Series, explicitly
        bypassing pandas 3.0's default string-dtype inference
        (``future.infer_string``, on by default).

        Real, measured finding, not a defensive guess: a bare
        ``df[col] = values`` assignment of an array of many distinct
        string values gets silently upgraded by pandas to its newer
        ``str`` dtype, and that conversion cost ~5x what constructing
        this Series explicitly does (~245ms vs. ~49ms, confirmed by
        direct benchmark at 4M rows) -- this turned out to be the
        single largest remaining cost in the scan/antenna lookup path,
        well past the lookup computation itself (a plain fancy-index,
        ~20ms at the same scale). Works identically whether the result
        is assigned onto an existing DataFrame (``_query_partition_scatter``)
        or passed as a dict value before a single ``pd.DataFrame(...)``
        call (OPT-B) -- both measured and confirmed.

        Deliberately local to these specific columns, not a global
        ``pd.set_option("future.infer_string", False)`` -- that would
        change pandas string-column behavior for the entire process,
        well beyond this one lookup, which is a call for the
        application to make deliberately, not something to reach for
        inside a data-reading method.

        NOT used for a *scalar* fill (``polarization``/``spw``): a
        direct ``df[col] = scalar`` assignment already uses a fast
        broadcast path despite also picking up the ``str`` dtype, and
        measured *more* expensive when wrapped this way instead --
        this helper is for the output of a fancy-index lookup (many
        distinct values), not a constant one.
        """
        return pd.Series(values, dtype=object, index=index)

    def _clear_lookup_caches(self) -> None:
        """Reset the scan/antenna lookup caches -- call from each
        backend's ``close()`` for hygiene (see this section's docstring
        for why this is a hygiene measure, not a correctness necessity).

        Also drops the frame cache: unlike the lookup tables that one holds
        real data (up to GBs), so releasing it on ``close()`` is a
        correctness-of-resources matter, not hygiene."""
        self._scan_lookup_cache = {}
        self._antenna_lookup = None
        self._cv_spw_table = None
        self._antenna_pos = None
        self._clear_frame_cache()

    # ------------------------------------------------------------------ #
    # Pending flags (FlagDB v2)                                            #
    # ------------------------------------------------------------------ #
    #
    # Pending (not yet committed) flags are applied here, in the one method
    # every render path of both backends already calls for flags.  The
    # subclasses supply the on-disk flags as ``_disk_flag_mask``; this adds
    # the ordered pending deltas on top (see ``flag_engine.apply_pending``).
    # With ``apply=False`` (the "overlay" display mode) the render sees the
    # on-disk flags only and pending flags are drawn as a separate layer.

    def set_pending_flags(self, deltas, version: int = 0, apply: bool = True,
                          proposal=None) -> None:
        """Install the pending flag state.

        *deltas*: ``FlagDelta`` objects (or ``to_dict()`` forms), in order.
        *version*: the plotter's pending-state counter; must match
        ``SelectionSpec.pending_version`` of later queries.  *proposal*: an
        optional ``FlagDelta`` under review (drawn with
        ``flag_view="proposal"``, never applied).  *apply* is kept for
        compatibility; the per-query ``SelectionSpec.flag_view`` decides.
        """
        from ..flag_model import FlagDelta

        def conv(d):
            return d if isinstance(d, FlagDelta) else FlagDelta.from_dict(d)
        self._cv_pending = tuple(conv(d) for d in (deltas or ()))
        self._cv_pending_version = int(version)
        self._cv_pending_apply = bool(apply)
        self._cv_proposal = conv(proposal) if proposal is not None else None

    def pending_flag_state(self) -> dict:
        return {"version": getattr(self, "_cv_pending_version", 0),
                "n_deltas": len(getattr(self, "_cv_pending", ()) or ()),
                "proposal": getattr(self, "_cv_proposal", None) is not None}

    def _pending_deltas(self) -> tuple:
        return getattr(self, "_cv_pending", ()) or ()

    @staticmethod
    def flag_view(view: Optional[str]):
        """Context manager selecting the flag view for queries made inside
        it (see ``SelectionSpec.flag_view``)."""
        return _FlagViewContext(view or "effective")

    def _disk_flag_mask(self, ds: "xr.Dataset") -> "xr.DataArray":
        return ds["FLAG"].astype(bool)

    def _solution_flag_mask(self, ds: "xr.Dataset"):
        """Samples of *ds* flagged only by their calibration solutions
        (True), or None: the scratch data of calibration on the fly know
        them (A1c, ``calibration_flags``); every other reader has none."""
        return None

    def _flag_mask(self, ds: "xr.Dataset") -> "xr.DataArray":
        """Flags as the current view sees them (True = not drawn).

        ``effective``: on-disk flags with the pending deltas applied, which
        is also what flag evaluation always uses.  See
        ``SelectionSpec.flag_view`` for the other views.
        """
        base = self._disk_flag_mask(ds)
        view = _FLAG_VIEW.get()
        if view == "none":
            # Raw scatter frames: every valid sample; the on-disk flag is
            # carried as a column instead (flag_engine.annotate_raw_frames).
            return xr.zeros_like(base, dtype=bool)
        # Samples flagged by their solutions (calibration on the fly, A1c):
        # never data, never the user's flags (``base`` is the user's).
        sol = self._solution_flag_mask(ds)
        if view == "disk":
            return base if sol is None else (base | sol)
        pend = self._pending_deltas()
        from ..flag_engine import apply_pending
        eff = apply_pending(self, ds, base, pend) if pend else base
        if view == "user":
            # the user's flags with pending ones applied, without the
            # solutions' (what a Flag or Unflag box counts and changes)
            return eff
        if view == "calflag":
            # "Show flagged data": the samples flagged by their solutions
            # only, in their own color (the user's flagged ones are drawn
            # by "flagged", the Unflag target)
            if sol is None:
                return xr.ones_like(base, dtype=bool)
            return ~(sol & ~eff)
        if view == "pending":
            return eff == base
        if view == "flagged":
            # Only the samples that ARE flagged (on disk and/or pending) are
            # drawn -- the "show flagged data" overlay, so an Unflag box has
            # something to aim at.  Padding (EFFECTIVE_INTEGRATION_TIME NaN,
            # flagged by xarray-ms) is never data and never drawn.
            from ..flag_engine import valid_mask, _bdim
            v = valid_mask(self, ds)
            if v is None:
                return ~eff
            vda = xr.DataArray(v, dims=("time", _bdim(self)))
            return ~(eff & vda)
        if view == "proposal":
            prop = getattr(self, "_cv_proposal", None)
            if prop is None:
                return xr.ones_like(base, dtype=bool)
            return apply_pending(self, ds, eff, (prop,)) == eff
        return eff if sol is None else (eff | sol)

    def pending_flag_mask(self, ds: "xr.Dataset") -> "xr.DataArray":
        """Samples of *ds* whose state the pending deltas change."""
        with self.flag_view("pending"):
            return ~self._flag_mask(ds)

    def _antenna_order(self) -> list:
        """Antenna names in the data's order (the Antenna table's), for the
        antenna x antenna matrix (HRS H7).  Cached."""
        cached = getattr(self, "_cv_antenna_order", None)
        if cached is None:
            try:
                cached = [str(a) for a in (self.metadata().get("antenna_names") or [])]
            except Exception:
                cached = []
            self._cv_antenna_order = cached
        return cached

    def _matrix_fn(self, ds, y_name, x_name):
        """For ``_raster_weight``: per-baseline counts of *ds* -> the
        antenna matrix on (*y_name*, *x_name*)."""
        from ._antenna_matrix import to_matrix
        order = self._antenna_order()
        bdim = getattr(self, "_baseline_dim", "baseline_id")
        if not isinstance(bdim, str):
            bdim = "baseline_id"
        return lambda vec: to_matrix(vec, ds, order, y_name, x_name, bdim=bdim)

    def _raster_weight(self, ds, y_name, x_name, quantity, polarization,
                       drop_coords, matrix=None):
        """A callable returning, per (y, x) raster cell of partition *ds*,
        how many samples ``_raster_2d`` reduced there: unflagged samples of
        *polarization*, or for the Flag quantity every recorded (not padded)
        sample of every polarization.  The weights of a cell several
        partitions cover (``merge_raster_partitions``, 2026-10-11); only
        called when such a cell exists.  ``None`` when they cannot be
        made (the merge then uses equal weights).
        """
        try:
            flag = self._flag_mask(ds)
        except Exception:
            return None
        name = getattr(quantity, "name", str(quantity))
        if name == "FLAG":
            ok = xr.ones_like(flag, dtype=bool)
        else:
            pols = {str(p) for p in flag.coords["polarization"].values} \
                if "polarization" in flag.coords else set()
            if polarization is None or str(polarization) not in pols:
                return None
            ok = ~flag.sel(polarization=polarization)
        eit = ds.get("EFFECTIVE_INTEGRATION_TIME")
        if eit is not None:
            ok = ok & np.isfinite(eit)
        if matrix is not None:
            # Antenna matrix (HRS H7): count per baseline, then lay out.
            bdim = getattr(self, "_baseline_dim", "baseline_id")
            if not isinstance(bdim, str):
                bdim = "baseline_id"
            red = [d for d in ok.dims if d != bdim]
            wb = ok.sum(dim=red) if red else ok.astype("float64")

            def _compute_matrix():
                return matrix(wb.compute().astype("float64"))
            return _compute_matrix
        red = [d for d in ok.dims if d not in (y_name, x_name)]
        w = ok.sum(dim=red) if red else ok.astype("float64")
        if set(w.dims) != {y_name, x_name}:
            return None
        w = drop_coords(w, y_name, x_name).transpose(y_name, x_name)

        def _compute():
            return w.compute().astype("float64")
        return _compute

    def baselines_with_rows(self, selection=None) -> Optional[list]:
        """``[(ant1, ant2), ...]``: the baselines with at least one row in
        what *selection* picks by field, scan, spectral window and time
        range.  Its antenna / baseline choice is ignored: this answers
        "which baselines are there to step through", for Baseline and
        Antenna Prev / Next (2026-10-10).

        A row is a (time, baseline) cell with finite UVW: xarray-ms (and
        Processing Sets made from it) pad absent rows with NaN.  Flags do
        not matter, so a fully flagged baseline counts.  UVW is small next
        to the visibilities (three numbers a row), and the answer is cached
        per field / scan / SPW / time range.  ``None`` when it cannot be
        told (no UVW), meaning "do not narrow".
        """
        import dataclasses
        sel = selection if selection is not None else SelectionSpec()
        key = repr((sel.field_names, sel.scan, sel.spw, sel.time_range,
                    getattr(sel, "uv_range", None), getattr(sel, "autocorr", None)))
        cache = self.__dict__.setdefault("_bl_rows_cache", {})
        if key in cache:
            return cache[key]
        sel = dataclasses.replace(sel, antenna_names=None, baselines=None)
        found: set = set()
        seen_uvw = False
        for ds in self._iter_visibility_partitions(sel):
            if "UVW" not in ds.data_vars:
                continue
            sub = self._apply_selection(ds, sel)
            if sub.sizes.get("time", 0) == 0:
                seen_uvw = True
                continue
            uvw = sub["UVW"]
            bdim = next((d for d in uvw.dims if d not in ("time", "uvw_label")), None)
            if bdim is None or "baseline_antenna1_name" not in sub.coords:
                continue
            seen_uvw = True
            first = uvw.isel(uvw_label=0) if "uvw_label" in uvw.dims else uvw
            present = np.asarray(np.isfinite(first).any("time").values, bool)
            a1 = np.asarray(sub.coords["baseline_antenna1_name"].values).astype(str)
            a2 = np.asarray(sub.coords["baseline_antenna2_name"].values).astype(str)
            found.update(zip(a1[present].tolist(), a2[present].tolist()))
        out = sorted(found) if seen_uvw else None
        cache[key] = out
        return out

    def _values_by_baseline_with_rows(self, axis, selection=None):
        """Return iteration-axis values with finite UVW rows, grouped by baseline.

        The queried axis and antenna/baseline filters are cleared. All other
        selection filters remain active.

        Returns:
            A tuple containing:
                found: mapping of (antenna1, antenna2) to available values
                n_parts: number of partitions inspected
                seen_valid: whether at least one usable partition was found
                unavailable: whether a partition lacked required data
                malformed: whether coordinate and data shapes were inconsistent

            The result is cached independently of antenna/baseline selections.
        """
        import dataclasses
        if axis not in ("field", "scan", "spw"):
            raise ValueError(f"Unsupported iteration axis: {axis!r}")
        sel = selection if selection is not None else SelectionSpec()
        coord_name = {
            "field": "field_name",
            "scan": "scan_name",
        }.get(axis)
        cache_key = repr((
            axis,
            sel.field_names if axis != "field" else None,
            sel.scan if axis != "scan" else None,
            sel.spw if axis != "spw" else None,
            sel.time_range,
            getattr(sel, "uv_range", None),
            getattr(sel, "autocorr", None),
        ))
        cache = self.__dict__.setdefault("_values_with_rows_cache", {})
        if cache_key in cache:
            return cache[cache_key]
        # Clear the queried axis and antenna/baseline filters so that
        # availability can be reused for different baseline selections.
        base_sel = dataclasses.replace(
            sel,
            field_names=None if axis == "field" else sel.field_names,
            scan=None if axis == "scan" else sel.scan,
            spw=None if axis == "spw" else sel.spw,
            antenna_names=None,
            baselines=None,
        )
        found = {}
        n_parts = 0
        seen_valid = False
        unavailable = False
        malformed = False
        for raw_ds in self._iter_visibility_partitions(base_sel):
            n_parts += 1
            if "UVW" not in raw_ds.data_vars:
                unavailable = True
                continue
            if axis == "spw":
                ident, _kind = self._partition_spw_ident(raw_ds)
                if ident is None:
                    unavailable = True
                    continue
            else:
                if coord_name not in raw_ds.coords:
                    unavailable = True
                    continue
            sub = self._apply_selection(raw_ds, base_sel)
            if axis != "spw" and coord_name not in sub.coords:
                unavailable = True
                continue
            seen_valid = True
            if sub.sizes.get("time", 0) == 0:
                continue
            uvw = sub["UVW"]
            first = (
                uvw.isel(uvw_label=0)
                if "uvw_label" in uvw.dims
                else uvw
            )
            # Identify the baseline dimension and reduce any remaining
            # dimensions other than baseline and time.
            bdim = next(
                (dim for dim in first.dims if dim != "time"),
                None,
            )
            if (
                bdim is None
                or "baseline_antenna1_name" not in sub.coords
                or "baseline_antenna2_name" not in sub.coords
            ):
                malformed = True
                break
            other_dims = [
                dim for dim in first.dims
                if dim not in (bdim, "time")
            ]
            finite = np.isfinite(first)
            if other_dims:
                finite = finite.any(dim=other_dims)
            present = np.asarray(
                finite.transpose(bdim, "time").compute().values,
                dtype=bool,
            )
            a1 = np.asarray(
                sub.coords["baseline_antenna1_name"].values
            ).astype(str)
            a2 = np.asarray(
                sub.coords["baseline_antenna2_name"].values
            ).astype(str)
            if axis == "spw":
                names = np.full(
                    present.shape[1],
                    ident,
                    dtype=object,
                )
            else:
                names = np.asarray(
                    sub.coords[coord_name].values
                ).astype(str)
            if (
                present.shape[0] != len(a1)
                or len(a1) != len(a2)
                or present.shape[1] != len(names)
            ):
                malformed = True
                break
            for i, (ant1, ant2) in enumerate(zip(a1, a2)):
                values = names[present[i]]
                if len(values):
                    pair = (ant1, ant2)
                    found.setdefault(pair, set()).update(values.tolist())
        result = (found, n_parts, seen_valid, unavailable, malformed)
        cache[cache_key] = result
        return result

    def scans_with_rows(self, selection=None) -> Optional[list]:
        """``["7", "9", ...]``: the names of the scans with at least one
        row in what *selection* picks by field, spectral window, time
        range, UV range and autocorrelations.  Its scan choice is ignored
        -- this answers "which scans are there to step through", for Scan
        Prev / Next (issue #37) -- and so is its antenna / baseline
        choice, as in ``baselines_with_rows``: a tick change does not ask
        the reader again (stage, then plot), so the answer cannot go stale
        between Plots, and it never hides a scan that has data.

        A row is as in ``baselines_with_rows`` (finite UVW; flags do not
        matter, so a fully flagged scan counts).  Uses the shared
        ``_values_with_rows_cache`` from ``values_with_rows``, which stores
        available values per baseline and selection, so stepping through
        the scans asks nothing new.  Names in scan order (numerically where
        they are numbers).  ``[]`` when no partition matches the selection
        (nothing has data); ``None`` when availability cannot be determined
        (no usable partition with the required UVW and ``scan_name``),
        meaning "do not narrow".
        """
        found, n_parts, seen_valid, unavailable, malformed = (
            self._values_by_baseline_with_rows("scan", selection)
        )
        # Preserve the existing behavior: partitions missing scan_name
        # or UVW are skipped if another usable partition is available.
        if malformed or not seen_valid:
            return [] if n_parts == 0 else None
        scans = set()
        for available in found.values():
            scans.update(available)
        return sorted(scans, key=_scan_sort_key)

    def values_with_rows(self, axis, selection=None):
        """Return iteration-axis values that have at least one visibility row
        within the supplied selection.

        The filter for the axis being queried is cleared, while all other
        selection filters remain active.

        For field and scan, presence is cached per baseline. This allows
        subsequent queries with different baseline selections to reuse
        the same partition pass.

        Returns:
            A list of available values.
            [] if the selection was checked and no values have rows.
            None if availability cannot be determined.
        """
        import dataclasses
        sel = selection if selection is not None else SelectionSpec()
        # --------------------------------------------------------------
        # Field and scan: cache the values that have rows per baseline.
        # This avoids rereading every partition when the grid iterates
        # over baselines and queries the inner field or scan axis.
        # --------------------------------------------------------------
        if axis in ("field", "scan"):
            (
                result,
                _,
                seen_valid,
                unavailable,
                malformed,
            ) = self._values_by_baseline_with_rows(axis, selection)
            # Preserve the existing behavior: availability is unknown if
            # any partition lacks the required coordinate or UVW data.
            if unavailable or malformed or not seen_valid:
                return None
            # Apply the baseline/antenna filters to the cached mapping.
            selected_baselines = (
                set(tuple(pair) for pair in sel.baselines)
                if sel.baselines is not None
                else None
            )
            selected_antennas = (
                set(str(name) for name in sel.antenna_names)
                if sel.antenna_names is not None
                else None
            )
            values = set()
            for (ant1, ant2), available in result.items():
                if selected_baselines is not None:
                    if (ant1, ant2) not in selected_baselines:
                        continue
                elif selected_antennas is not None:
                    if (
                        ant1 not in selected_antennas
                        and ant2 not in selected_antennas
                    ):
                        continue
                values.update(available)
            out = list(values)
            if axis == "scan":
                out.sort(key=_scan_sort_key)
            else:
                # Preserve the existing field ordering for now.
                out.sort()
            return out
        # --------------------------------------------------------------
        # SPW: it is a partition property rather than a dimension.
        # Cache the answer for the same selection.
        # --------------------------------------------------------------
        if axis == "spw":
            (
                result,
                _,
                seen_valid,
                unavailable,
                malformed,
            ) = XArrayReader._values_by_baseline_with_rows(self, axis, selection)
            if unavailable or malformed or not seen_valid:
                return None
            selected_baselines = (
                set(tuple(pair) for pair in sel.baselines)
                if sel.baselines is not None
                else None
            )
            selected_antennas = (
                set(str(name) for name in sel.antenna_names)
                if sel.antenna_names is not None
                else None
            )
            values = set()
            for (ant1, ant2), available in result.items():
                if selected_baselines is not None:
                    if (ant1, ant2) not in selected_baselines:
                        continue
                elif selected_antennas is not None:
                    if (
                        ant1 not in selected_antennas
                        and ant2 not in selected_antennas
                    ):
                        continue
                values.update(available)
            return list(values)
        raise ValueError(f"Unsupported iteration axis: {axis!r}")

    def scatter_time_step(self, selection=None) -> Optional[float]:
        """How far apart a scatter's samples are along X = Time, for
        ``_scatter_render.compute_canvas_size`` (``x_step``): the
        shortest integration time of the selected partitions, or the
        averaging length when the scatter averages over time and that is
        longer.  ``None`` -- the canvas is left alone -- when averaging
        is per scan (no fixed spacing) or no partition says its
        integration time.  Cached per partition choice (attrs only)."""
        from ._scatter_average import normalize_avg_time
        sel = selection if selection is not None else SelectionSpec()
        try:
            at = normalize_avg_time(getattr(sel, "avg_time", "off"))
        except ValueError:
            at = "off"
        if at == "scan":
            return None
        key = repr((sel.field_names, sel.spw))
        cache = self.__dict__.setdefault("_scatter_step_cache", {})
        if key not in cache:
            widths = [partition_cell_width(ds, "time")
                      for ds in self._iter_visibility_partitions(sel)]
            widths = [w for w in widths if w]
            cache[key] = min(widths) if widths else None
        step = cache[key]
        if step is None:
            return None
        return max(step, at) if isinstance(at, float) else step

    def scatter_freq_step(self, selection=None) -> Optional[float]:
        """How far apart a scatter's samples are along X = Frequency, for
        ``_scatter_render.compute_canvas_size`` (``x_step``): the
        narrowest channel width of the selected partitions, times the
        number of channels averaged when the scatter averages channels.
        ``None`` -- the canvas is left alone -- when every channel of a
        window is averaged into one (no fixed spacing) or no partition
        says its channel width.  The frequency counterpart of
        ``scatter_time_step`` (#36: channels just over a pixel apart
        leave empty columns, drawn as stripes)."""
        from ._scatter_average import normalize_avg_chan
        sel = selection if selection is not None else SelectionSpec()
        try:
            ac = normalize_avg_chan(getattr(sel, "avg_chan", "off"))
        except ValueError:
            ac = "off"
        if ac == "all":
            return None
        key = repr((sel.field_names, sel.spw))
        cache = self.__dict__.setdefault("_scatter_fstep_cache", {})
        if key not in cache:
            widths = [partition_cell_width(ds, "frequency")
                      for ds in self._iter_visibility_partitions(sel)]
            widths = [w for w in widths if w]
            cache[key] = min(widths) if widths else None
        step = cache[key]
        if step is None:
            return None
        return step * ac if isinstance(ac, int) else step

    def scatter_x_step(self, selection=None, xaxis=None) -> Optional[float]:
        """``scatter_time_step`` for X = Time, ``scatter_freq_step`` for
        X = Frequency, ``scatter_chan_step`` for X = Channel, else
        ``None``."""
        if xaxis == Axis.TIME:
            return self.scatter_time_step(selection)
        if xaxis == Axis.FREQUENCY:
            return self.scatter_freq_step(selection)
        if xaxis == Axis.CHANNEL:
            return self.scatter_chan_step(selection)
        return None

    def scatter_chan_step(self, selection=None) -> Optional[float]:
        """How far apart a scatter's samples are along X = Channel: one
        (a channel index, ``_compute_axis_values``), times the number of
        channels averaged; ``None`` when every channel of a window is
        averaged into one.  A few hundred channels across a wider panel
        otherwise leave every other column empty: thin background lines
        between the channels (2026-11-22, seen stepping baselines)."""
        from ._scatter_average import normalize_avg_chan
        sel = selection if selection is not None else SelectionSpec()
        try:
            ac = normalize_avg_chan(getattr(sel, "avg_chan", "off"))
        except ValueError:
            ac = "off"
        if ac == "all":
            return None
        return float(ac) if isinstance(ac, int) else 1.0

    def axis_runs(self, selection=None, dim: str = "time") -> Optional[list]:
        """``[[lo, hi], ...]``: the stretches of *dim* (``"time"`` or
        ``"frequency"``) with data in what *selection* picks, at full
        resolution -- what an axis with its gaps closed lays out
        (``raster_grid.GapAxis``, issue #36).

        Each partition's cells (its coordinate, with their true widths:
        ``partition_cell_width``) make runs where their edges meet
        (``GapAxis.runs_of``); runs of all partitions that touch or
        overlap are merged.  From coordinates only, so cheap, and cached
        per selection.  The antenna / baseline choice is ignored (times
        and frequencies are shared by every baseline of a partition), and
        so are flags.  ``[]`` when nothing is selected; ``None`` when
        *dim* is not one of the two.
        """
        import dataclasses
        from ...gridplot.raster_grid import GapAxis
        if dim not in ("time", "frequency"):
            return None
        sel = selection if selection is not None else SelectionSpec()
        key = repr((dim, sel.field_names, sel.spw, sel.scan, sel.time_range,
                    getattr(sel, "uv_range", None), getattr(sel, "autocorr", None),
                    getattr(sel, "freq_range", None), getattr(sel, "channel_range", None)))
        cache = self.__dict__.setdefault("_axis_runs_cache", {})
        if key in cache:
            return cache[key]
        sel = dataclasses.replace(sel, antenna_names=None, baselines=None)
        runs: list = []
        for ds in self._iter_visibility_partitions(sel):
            sub = self._apply_selection(ds, sel)
            if dim not in sub.coords or sub.sizes.get(dim, 0) == 0:
                continue
            v = np.asarray(sub.coords[dim].values, dtype=np.float64)
            runs.extend(GapAxis.runs_of(v, partition_cell_width(sub, dim)))
        ax = GapAxis.from_runs(runs)
        out = [[float(a), float(b)] for a, b in zip(ax.lo, ax.hi)]
        cache[key] = out
        return out

    def spw_casa_ids(self) -> dict:
        """``{SpwKey: CASA spw id}`` for windows whose numeric id is known.
        Backends that can read the SPECTRAL_WINDOW table override this."""
        from ..flag_engine import spw_table
        return {k: int(k.ident) for k, _f in spw_table(self) if k.kind == "spw"}

    def flag_spw_table(self) -> list:
        """Every window's ``SpwKey`` as dicts (crosses the remote wire)."""
        from ..flag_engine import spw_table
        return [k.to_dict() for k, _f in spw_table(self)]

    def probe_flag_region(self, request: dict) -> dict:
        """InfoTool box identity via the flag engine; see
        ``flag_engine.probe_region`` (identical sample set to a Flag box)."""
        from ..flag_engine import probe_region
        return probe_region(self, request)

    def flag_commit_capabilities(self) -> dict:
        """What Export / commit may offer here (``flag_commit.capabilities``)."""
        from ..flag_commit import capabilities
        return capabilities(self)

    def commit_pending_flags(self, deltas, **options) -> dict:
        """Make *deltas* (``FlagDelta`` objects or their dicts, in order)
        permanent in this data set; see ``flag_commit``.  Clears this
        backend's pending state on success."""
        from ..flag_commit import commit
        from ..flag_model import FlagDelta
        objs = [d if isinstance(d, FlagDelta) else FlagDelta.from_dict(d) for d in deltas]
        try:
            report = commit(self, objs, **options)
        finally:
            self._forget_rasters()          # disk flags may have changed, even on failure
        self.set_pending_flags([], int(options.get("version", 0) or 0))
        return report

    def list_flag_backups(self) -> list:
        """Commit backups next to this data set, newest first."""
        from ..flag_commit import list_backups
        return list_backups(self)

    def restore_flag_backup(self, backup_path: str) -> dict:
        """MSv4: undo a commit from its side-file backup."""
        from ..flag_commit import restore_backup
        try:
            return restore_backup(self, backup_path)
        finally:
            self._forget_rasters()

    def evaluate_flag_request(self, request: dict) -> dict:
        """Resolve a box/filter flag request; see ``flag_engine.evaluate_request``."""
        from ..flag_engine import evaluate_request
        return evaluate_request(self, request)

    def _finalize_zscore_frame(self, df: "pd.DataFrame") -> "pd.DataFrame":
        """Turn a staged Z-Score frame (``__zscore_real``/``__zscore_imag``,
        no ``y`` yet) into a normal one (``y``, no staged columns).

        Part 6 Slice 1 (2026-09; see visplot-colorize-by-axis-design.md
        §7.3/§7.4/§7.5 -- unrelated to this file's OWN "Part 6", the
        frame cache just below). Shared here, on the base class, rather
        than duplicated per backend: ``MSv2Backend`` and ``MSv4Backend``
        both stage ``Axis.Z_SCORE`` the same way (real/imaginary fetched
        via the existing ``Axis.REAL``/``Axis.IMAGINARY`` computation,
        under ``__zscore_real``/``__zscore_imag`` instead of a final
        ``y``, per-partition, since neither backend's own per-partition
        query methods can see the whole selection at once), and this
        finalization step -- run once, per ``(axis, pol)`` key, after
        every partition's rows are concatenated -- is pure pandas/numpy
        with no backend-specific state, exactly like
        ``_identity_categoricals`` above.

        The reference population is "the whole current selection"
        (§7.3/§7.5) -- i.e. THIS concatenation across every partition
        the selection spans (and, for ``MSv4Backend``'s OPT-B path,
        every partition fused into one ``dask.compute()`` call), not any
        single partition's rows -- which is exactly why this runs here,
        after concatenation, rather than inside either backend's own
        per-partition query method.
        """
        if "__zscore_real" not in df.columns:
            # No partition contributed any rows for this key at all (the
            # `pd.DataFrame({"x": [], "y": []})` placeholder both
            # backends build when a key gets no rows from anywhere) --
            # nothing was ever staged, nothing to finalize.
            return df if "y" in df.columns else df.assign(y=pd.Series([], dtype=np.float64))
        if len(df) == 0 or "baseline_id" not in df.columns:
            # Either already empty, or baseline_id genuinely wasn't
            # available for this selection (rare -- see
            # _query_partition_scatter's own "conditional per
            # coordinate" precedent for id columns generally, which
            # applies here too: no group key means no reference
            # population, so there is nothing to score). Either way,
            # the right output is an EMPTY frame with the right schema
            # -- not a NaN-filled one: `df["y"] = pd.Series([], ...)`
            # on a non-empty df would align by index and silently
            # produce all-NaN rows rather than zero rows (found by
            # testing this exact case during Slice 1's MSv2Backend
            # work, not by inspection).
            df = df.drop(columns=["__zscore_real", "__zscore_imag"]).iloc[0:0].copy()
            df["y"] = pd.Series([], dtype=np.float64)
            return df
        from . import _scatter_render
        df = df.copy()
        df["y"] = _scatter_render.compute_baseline_zscore(
            df["__zscore_real"].to_numpy(),
            df["__zscore_imag"].to_numpy(),
            df["baseline_id"].to_numpy(),
        )
        df = df.drop(columns=["__zscore_real", "__zscore_imag"])
        # A degenerate (single-member-group) baseline scores NaN (see
        # compute_baseline_zscore's own docstring) -- drop those rows
        # now, matching every other axis's existing "NaN means nothing
        # to plot here" convention (the .where(~flag_pol) + isfinite
        # filter every other derived axis already goes through
        # upstream, applied here instead since the NaN in this case only
        # exists after this cross-partition step, not before it).
        return df[np.isfinite(df["y"])].reset_index(drop=True)

    # ------------------------------------------------------------------ #
    # Frame cache (Part 6)                                                 #
    # ------------------------------------------------------------------ #

    _frame_extent = staticmethod(_frame_extent)

    # ------------------------------------------------------------------ #
    # Read once, split (gridplot G3, 2026-11-13)                           #
    # ------------------------------------------------------------------ #
    #
    # A grid draws one small plot per baseline, antenna, SPW, ... of a
    # selection.  Each cell's query on its own costs a lazy read and a dask
    # graph of its own (G0: 0.37 s a raster cell, 0.58 s of a scatter
    # cell's 0.79 s on the VLBA-sized test MS) although every cell reads a
    # slice of the same rows.  ``preload`` reads the cells' union ONCE into
    # memory -- the union's time rows and baselines of each partition, every
    # channel and correlation, the data column, FLAG, WEIGHT and UVW -- and
    # a query whose selection carries the returned key (``SelectionSpec.
    # preload``) and asks for rows within that union is served from it:
    # ``_iter_visibility_partitions`` yields the in-memory partitions, and
    # the query applies its own selection to them exactly as it would to
    # the lazy ones.  Channels, correlations, UV range and autocorrelations
    # are not narrowed in the copy, so any choice of those is served too;
    # what decides "within" is the rows: partitions (SPW), time (field,
    # scan, time range) and baselines.
    #
    # Opt-in by key, never automatic: flagging, commits and the panels
    # read the data as before, and the frames read from the copy are kept
    # apart by the key in their cache fingerprint.  One copy per reader;
    # a commit, a Reload (cache generation) or close drops it.
    #
    # The copy counts in the frame cache (2026-11-17, Darrell): it is
    # reserved there, frames are evicted to make room, and the two together
    # may run past the cache's size by ``GRID_OVERFLOW_ENV``'s share (25 %),
    # no more.  Before, the copy was sized against the cache but held beside
    # it, so the two could reach twice the budget.

    #: the fields that narrow rows within the copy's partitions
    _PRELOAD_ROW_FIELDS = ("spw", "field_names", "scan", "time_range",
                           "baselines", "antenna_names")

    def preload(self, selection, budget_mb: Optional[float] = None) -> dict:
        """Hold *selection*'s rows in memory for the grid's cells; returns
        ``{"key": str | None, "mb": float, "reason": str}`` (``key`` None:
        nothing held -- too big, or nothing to hold; the cells then read as
        before).  Replaces any copy held before."""
        import uuid
        from ..selection import SelectionSpec
        self.drop_preload()
        base = SelectionSpec(
            spw=selection.spw, field_names=selection.field_names, scan=selection.scan,
            time_range=selection.time_range, baselines=selection.baselines,
            antenna_names=selection.antenna_names, autocorr="include",
            data_column=selection.data_column,
            cache_generation=int(getattr(selection, "cache_generation", 0) or 0))
        cache = self._frame_cache_obj()
        owner = self._frame_token()
        # the cache's size plus its overflow share, less what other grids hold
        budget = float(cache.reserve_limit(owner))
        if budget_mb is not None:
            budget = min(budget, float(budget_mb) * 2**20)
        parts, all_pairs, nbytes = [], set(), 0
        for raw in self._iter_visibility_partitions(base):
            if ("baseline_antenna1_name" in raw.coords
                    and "baseline_antenna2_name" in raw.coords):
                all_pairs.update(zip(raw.coords["baseline_antenna1_name"].values.tolist(),
                                     raw.coords["baseline_antenna2_name"].values.tolist()))
            ds = self._apply_selection(raw, base)
            if ds.sizes.get("time", 0) == 0 or ds.sizes.get("baseline_id", 1) == 0:
                continue
            try:
                vis = _resolve_vis_variable(ds, base.data_column or "DATA")
            except KeyError:
                vis = None
            heavy = [v for v in (vis, "FLAG", "WEIGHT", "UVW") if v and v in ds.data_vars]
            nbytes += sum(int(ds[v].nbytes) for v in heavy)
            if nbytes > budget:
                why = (f"the selection is {nbytes / 2**20:.0f} MiB or more, over the "
                       f"{budget / 2**20:.0f} MiB the frame cache allows (its size plus "
                       f"{100 * cache.overflow:.0f} %; {FRAME_CACHE_ENV}, "
                       f"{GRID_OVERFLOW_ENV}): the cells read one by one")
                log.info("visplot grid: not held in memory (%s)", why)
                return {"key": None, "mb": round(nbytes / 2**20, 1), "reason": why}
            parts.append((ds, heavy))
        if not parts:
            return {"key": None, "mb": 0.0, "reason": "no rows"}
        if not cache.reserve(owner, nbytes):            # another grid took the room
            why = (f"{nbytes / 2**20:.0f} MiB does not fit beside what other grids hold "
                   f"in the frame cache: the cells read one by one")
            log.info("visplot grid: not held in memory (%s)", why)
            return {"key": None, "mb": round(nbytes / 2**20, 1), "reason": why}
        t0 = __import__("time").perf_counter()
        held = []
        for ds, heavy in parts:
            ds = ds.copy()
            for v in heavy:
                ds[v] = ds[v].load()
            held.append(ds)
        key = uuid.uuid4().hex[:12]
        self._cv_preload = {"key": key, "base": base, "parts": held,
                            "all_pairs": all_pairs, "nbytes": nbytes}
        log.info("visplot grid: %.0f MiB held in memory for the cells (%.2f s)",
                 nbytes / 2**20, __import__("time").perf_counter() - t0)
        return {"key": key, "mb": round(nbytes / 2**20, 1), "reason": ""}

    def drop_preload(self, key: Optional[str] = None) -> None:
        """Release the in-memory copy (*key*: only if it is that one)."""
        pre = getattr(self, "_cv_preload", None)
        if pre is not None and (key is None or pre["key"] == key):
            self._cv_preload = None
            self._frame_cache_obj().release(self._frame_token())

    def _preloaded_partitions(self, selection) -> Optional[list]:
        """The in-memory partitions for *selection*, if it carries the
        copy's key and its rows are within the copy's; else ``None``."""
        pre = getattr(self, "_cv_preload", None)
        key = getattr(selection, "preload", None) if selection is not None else None
        if pre is None or key is None or key != pre["key"]:
            return None
        base = pre["base"]
        if int(getattr(selection, "cache_generation", 0) or 0) != base.cache_generation:
            return None
        if not self._preload_covers(selection, base, pre["all_pairs"]):
            log.debug("visplot grid: a query outside the held rows reads as usual")
            return None
        return pre["parts"]

    #: what a cell's raw frame is cut from the union's by (the frame's own
    #: identity columns); SPW cells already skip whole partitions
    _SPLIT_FIELDS = ("baselines", "antenna_names", "field_names", "scan")

    def _split_from_union(self, xaxis, keys, selection, cache) -> Optional[dict]:
        """Raw frames for a grid cell's *selection*, cut from the frames of
        the grid's union (``preload``'s rows with the cell's other
        settings), which are read once and cached; ``None`` when this is
        not a cell within the held union, or is the union itself."""
        pre = getattr(self, "_cv_preload", None)
        if pre is None or getattr(selection, "preload", None) != pre["key"]:
            return None
        base = pre["base"]
        if not self._preload_covers(selection, base, pre["all_pairs"]):
            return None
        if pre.get("no_split"):
            return None
        parent = dataclasses.replace(selection, **{f: getattr(base, f)
                                                   for f in self._SPLIT_FIELDS})
        if _selection_fingerprint(parent) == _selection_fingerprint(selection):
            return None
        frames = self._raw_frames(xaxis, keys, parent, cache=cache)
        if not frames:
            return None
        # The union's frames must stay cached for the cells to be cut from
        # them; when they take more than half the cache (vector averaging
        # needs Amplitude, Real and Imaginary for each correlation), they
        # would push each other out and be read again for every cell --
        # worse than no split.  Then the cells read on their own, from the
        # held rows (this one is cut from what was just read).
        big = sum(_frame_nbytes(df) for df in frames.values())
        room = cache.frame_budget()        # what the held rows leave for frames
        if big > room / 2:
            pre["no_split"] = True
            log.info("visplot grid: the union's frames (%.0f MiB) take more than half "
                     "of the frame cache's %.0f MiB left beside the rows held: each "
                     "cell reads its own rows", big / 2**20, room / 2**20)
        return {k: _rows_of(df, selection) for k, df in frames.items()}

    @staticmethod
    def _preload_covers(sel, base, all_pairs) -> bool:
        """Whether *sel*'s rows are within *base*'s (see ``preload``)."""
        def within(a, b):
            return b is None or (a is not None and set(a) <= set(b))
        if not (within(sel.spw, base.spw) and within(sel.field_names, base.field_names)
                and within(sel.scan, base.scan)):
            return False
        if base.time_range is not None:
            if sel.time_range is None:
                return False
            if sel.time_range[0] < base.time_range[0] or sel.time_range[1] > base.time_range[1]:
                return False
        if base.baselines is None and base.antenna_names is None:
            return True

        def pairs(s):
            if s.baselines is not None:
                return {tuple(p) for p in s.baselines}
            if s.antenna_names is not None:
                want = set(s.antenna_names)
                return {p for p in all_pairs if p[0] in want or p[1] in want}
            return set(all_pairs)
        return (pairs(sel) & all_pairs) <= pairs(base)

    # -- raster results (2026-12-13) ----------------------------------------
    # A raster's result is a small grid (at most ``max_cells`` float64
    # cells), but computing it reads the selection from the data.  Without
    # this every view change re-read it: returning to radplot on the
    # ngVLA-shaped benchmark MS (22 791 baselines) took 11 s of Python,
    # ~8 s of it the Baseline x Time raster, though its scatter frames were
    # cached.  Kept per backend, least recently used first, within
    # ``RASTER_CACHE_ENV`` MiB.  Valid for one data generation (Reload), one
    # pending-flag state (``SelectionSpec.pending_version``, which the flag
    # controls bump with every change of the pending flags or the proposal)
    # and one on-disk flag state (``_cv_disk_epoch``, bumped by a commit or
    # a restore here).
    def query_raster_cached(self, y_dim, x_dim, quantity, selection,
                            polarization=None, max_cells: int = 2_000_000):
        """``query_raster``, keeping results; same arguments and result.
        The flag view must already be set (``flag_view``), as for
        ``query_raster``; it is part of the selection and so of the key."""
        limit = _raster_cache_limit()
        keysel = selection
        if (dataclasses.is_dataclass(selection) and hasattr(selection, "baseline_combine")
                and (Axis.BASELINE in (y_dim, x_dim)
                     or {y_dim, x_dim} == {Axis.ANTENNA1, Axis.ANTENNA2})):
            # How a cell combines several baselines cannot matter when each
            # cell is one baseline, and a preset that sets it ("max" for the
            # all-baseline waterfall) leaves it set: without this, returning
            # from waterfall-all to radplot missed (found on the ngVLA MS).
            keysel = dataclasses.replace(
                selection, baseline_combine=type(selection)().baseline_combine)
        fp = _selection_fingerprint(keysel) if limit > 0 else None
        sel_ver = int(getattr(selection, "pending_version", 0) or 0)
        if fp is None or sel_ver != int(getattr(self, "_cv_pending_version", 0) or 0):
            # not hashable, or the pending state installed here is not the
            # one this selection was built for: compute, keep nothing
            return self.query_raster(y_dim=y_dim, x_dim=x_dim, quantity=quantity,
                                     selection=selection, polarization=polarization,
                                     max_cells=max_cells)
        key = (str(y_dim), str(x_dim), str(quantity), polarization, int(max_cells), fp,
               int(getattr(selection, "cache_generation", 0) or 0), sel_ver,
               getattr(self, "_cv_disk_epoch", 0))
        lock = self.__dict__.setdefault("_cv_raster_lock", threading.Lock())
        with lock:
            cache = self.__dict__.setdefault("_cv_raster_cache", collections.OrderedDict())
            hit = cache.get(key)
            if hit is not None:
                cache.move_to_end(key)
        what = f"{getattr(y_dim, 'name', y_dim)} x {getattr(x_dim, 'name', x_dim)}"
        if hit is not None:
            agg, xr_, yr_, dec, _nb = hit
            log.info("visplot timing: raster %s (%s %s) from the cache",
                     what, getattr(quantity, "name", quantity), polarization or "")
            return agg.copy(), xr_, yr_, dec
        t0 = time.perf_counter()
        agg, xr_, yr_, dec = self.query_raster(y_dim=y_dim, x_dim=x_dim, quantity=quantity,
                                               selection=selection, polarization=polarization,
                                               max_cells=max_cells)
        log.info("visplot timing: read raster %s (%s %s) in %.2f s", what,
                 getattr(quantity, "name", quantity), polarization or "",
                 time.perf_counter() - t0)
        try:
            nb = int(agg.nbytes) + sum(int(c.nbytes) for c in agg.coords.values())
        except Exception:
            return agg, xr_, yr_, dec
        if nb <= limit:
            with lock:
                cache[key] = (agg.copy(), xr_, yr_, dec, nb)
                total = sum(v[4] for v in cache.values())
                while total > limit and cache:
                    _k, v = cache.popitem(last=False)
                    total -= v[4]
        return agg, xr_, yr_, dec

    def _forget_rasters(self) -> None:
        """On-disk flags changed: no kept raster is valid any more."""
        self._cv_disk_epoch = getattr(self, "_cv_disk_epoch", 0) + 1
        cache = self.__dict__.get("_cv_raster_cache")
        if cache is not None:
            with self.__dict__.setdefault("_cv_raster_lock", threading.Lock()):
                cache.clear()

    def _frame_cache_obj(self) -> "_FrameCache":
        """The process-wide cache (see ``_global_frame_cache``)."""
        return _global_frame_cache()

    def _frame_token(self) -> str:
        """This backend's identity in the shared cache: the first element of
        every key it stores.  Created on first use; entries are dropped when
        the backend is collected, whether or not it was closed."""
        token = getattr(self, "_frame_cache_token", None)
        if token is None:
            token = uuid.uuid4().hex
            self._frame_cache_token = token
            weakref.finalize(self, _drop_backend_frames, token)
        return token

    def set_frame_cache_limit_mb(self, mb) -> None:
        """Set the (process-wide) frame cache budget in MiB.  ``0`` disables
        it (and frees what it holds); lowering it evicts down to the new
        limit.  Applies to every backend in this process.  Held to 85 % of
        this host's memory unless given as a string ending in ``!``
        (``"40000!"``); a value that is not a number changes nothing."""
        b = _set_frame_cache_bytes(mb, "frame_cache_mb")
        if b is None:
            return
        cache = self._frame_cache_obj()
        with cache.lock:
            cache.max_bytes = b
            if cache.max_bytes == 0:
                cache.clear()
            while cache.bytes > cache.max_bytes and cache._d:
                _k, (_g, nb, _f) = cache._d.popitem(last=False)
                cache.bytes -= nb
                cache.evictions += 1

    def frame_cache_stats(self) -> dict:
        """Entries / bytes / budget / hits / misses / evictions of the shared
        cache, plus ``backend_entries`` (how many of them are this backend's),
        for tests and diagnostics."""
        cache = self._frame_cache_obj()
        stats = cache.stats()
        stats["backend_entries"] = cache.count_token(self._frame_token())
        return stats

    def _clear_frame_cache(self) -> None:
        """Drop THIS backend's frames (not other backends').

        Non-blocking when called from a finalizer (``finalizing()``): a
        plotter's ``__del__`` closes its reader, and ``__del__`` can run on
        any thread at any allocation -- including a dask worker while
        another thread holds the cache lock and waits for that worker
        (seen 2026-10-11 as a hang of two plotters built in one process).
        """
        self._cv_preload = None        # the grid's in-memory copy goes with them
        cache = _GLOBAL_FRAME_CACHE
        token = getattr(self, "_frame_cache_token", None)
        if cache is not None and token is not None:
            cache.release(token, blocking=not getattr(_FINALIZING, "on", False))
        if cache is not None and token is not None:
            if getattr(_FINALIZING, "on", False):
                cache.try_drop_token(token)
            else:
                cache.drop_token(token)

    def _query_columns_cached(
        self, xaxis: "Axis", yaxes: list, selection: "SelectionSpec",
    ) -> dict:
        """``_query_columns_raw`` with a per-layer, byte-budgeted cache.

        Same return contract as ``_query_columns_raw``.  Layers already cached
        under the current ``selection.cache_generation`` are reused; only the
        missing ones are read (together, so the fused read is still shared).
        The frames handed back are shallow copies, so a caller adding or
        replacing a column cannot alter what the cache holds -- and rendering
        never writes into a frame (a test pins that).  Any inability to cache
        (disabled, unhashable selection, frame over budget) degrades to the
        uncached behavior, never to an error.

        Holds ``cache.lock`` across the entire get-or-build, including the
        actual ``_query_columns_raw`` call -- this is deliberate, not an
        oversight: it's what makes concurrent requests for the same missing
        key coalesce into a single real read (confirmed directly: a
        regression test drives four threads at the same key and asserts
        exactly one backend read happens) rather than each thread
        redundantly repeating the same expensive query. See
        ``_drop_backend_frames``'s own docstring for how a weakref
        finalizer can safely coexist with a lock held this long: that
        callback uses ``try_drop_token`` (non-blocking) specifically so it
        never becomes the other half of a cross-thread deadlock against
        this lock, which is what actually caused a real, confirmed hang
        this method holding the lock here did NOT need to stop causing --
        an earlier attempt to fix the hang by splitting this method's own
        critical section instead worked for the deadlock but silently
        broke the coalescing guarantee above (found via that regression
        test immediately failing), which is why the fix lives on the
        finalizer's side instead.
        """
        cache = self._frame_cache_obj()
        sel_fp = _selection_fingerprint(selection)
        # uv coverage at window level (uvcoverage slice 2): one row per
        # integration, baseline and window, read from UVW and the flags;
        # cached per flag state like the frames below, never as raw
        # per-sample frames (see data._uv_coverage).
        from ._uv_coverage import window_mode
        uvwin = window_mode(xaxis, [k[0] for k in yaxes], selection)
        build = self._uv_window_frames if uvwin else self._query_columns_raw
        if cache.max_bytes <= 0 or sel_fp is None:
            return build(xaxis, yaxes, selection)
        if not uvwin and not getattr(self, "_cv_raw_unsupported", False):
            raw = self._query_columns_cached_raw(xaxis, yaxes, selection, cache, sel_fp)
            if raw is not None:
                return raw
        gen = (int(getattr(selection, "cache_generation", 0) or 0),
               int(getattr(selection, "pending_version", 0) or 0))
        token = self._frame_token()
        def key_of(k):
            return (token, xaxis, k[0], k[1], sel_fp, "uvwin" if uvwin else "")
        out: dict = {}
        with cache.lock:
            missing = []
            for k in yaxes:
                if k in out:
                    continue
                frame = cache.get(key_of(k), gen)
                if frame is None:
                    missing.append(k)
                else:
                    out[k] = frame
            if missing:
                cache.relieve()                 # room for the read's peak, if memory is low
                t_read = time.perf_counter()
                built = build(xaxis, missing, selection)
                _log_frame_read(xaxis, built, time.perf_counter() - t_read, len(out))
                for k, df in built.items():
                    ext = _frame_extent(df)
                    if ext is not None:
                        df.attrs["extent"] = ext
                    cache.put(key_of(k), gen, df)
                    out[k] = df
        return {k: out[k].copy(deep=False) for k in yaxes if k in out}

    def _uv_window_frames(self, xaxis, yaxes, selection) -> dict:
        """Scatter frames of a uv plot at window level (uvcoverage slice
        2): one row per integration, baseline and spectral window, at the
        mean frequency of the window's selected channels, drawn when any
        of its channels is drawn in the current flag view.  Reads UVW and
        the flags only.  Same return contract as ``_query_columns_raw``
        (plus ``avg_n``, the channels drawn behind each point).  See
        ``data._uv_coverage``."""
        from ._uv_coverage import (window_values, window_frequency, window_time,
                                   time_bins, bin_mean, bin_sum)
        from ..flag_engine import _bdim, _canon
        self._require_open()
        bdim = _bdim(self)
        canon = _canon(self)
        # Time averaging (slice 3): each partition's integrations go into
        # time windows; a row is then one window x baseline.
        avg_t = window_time(selection)
        parts: dict = {k: [] for k in yaxes}
        for raw_ds in self._iter_visibility_partitions(selection):
            ds = self._apply_selection(raw_ds, selection)
            if any(ds.sizes.get(d, 0) == 0 for d in canon[:3]):
                continue
            pols = ([str(p) for p in ds.coords["polarization"].values]
                    if "polarization" in ds.coords else [])
            keys = [k for k in yaxes if k[1] in pols]
            if not keys:
                continue
            scan_lookup = self._scan_lookup_for_partition(raw_ds)
            hidden = np.asarray(self._flag_mask(ds).transpose(*canon).values, dtype=bool)
            xv = window_values(self, ds, xaxis, bdim)
            fmean = window_frequency(ds)
            times = np.asarray(ds.coords["time"].values)
            bids = np.asarray(ds.coords[bdim].values)
            spw_ident, _kind = self._partition_spw_ident(ds)
            tidx = self._scan_time_index(scan_lookup, ds)
            tidx = None if tidx is None else np.asarray(tidx.values)
            if avg_t != "off":
                bins = time_bins(ds, avg_t)
                nb = int(bins.max()) + 1 if bins.size else 0
                xv = bin_mean(xv, bins, nb)
                # The window's first integration carries its scan and
                # field (a window never spans two scans).
                first = np.full(nb, len(times), np.int64)
                np.minimum.at(first, bins, np.arange(len(times)))
                times = bin_mean(times.astype(np.float64)[:, None], bins, nb)[:, 0]
                if tidx is not None:
                    tidx = tidx[first]
            yv_of = {}
            for axis, pol in keys:
                if axis not in yv_of:
                    yv_of[axis] = window_values(self, ds, axis, bdim)
                    if avg_t != "off":
                        yv_of[axis] = bin_mean(yv_of[axis], bins, nb)
                yv = yv_of[axis]
                n_drawn = (~hidden[..., pols.index(pol)]).sum(axis=2)
                if avg_t != "off":
                    n_drawn = bin_sum(n_drawn, bins, nb)
                with np.errstate(invalid="ignore"):
                    ok = (n_drawn > 0) & np.isfinite(xv) & np.isfinite(yv)
                ti, bi = np.nonzero(ok)
                df = pd.DataFrame({
                    "x": xv[ok], "y": yv[ok],
                    "time": times[ti], "baseline_id": bids[bi],
                    "frequency": np.full(len(ti), fmean),
                    "avg_n": n_drawn[ok].astype(np.int64),
                }, copy=False)
                for name, cat in self._identity_categoricals(
                        scan_lookup, None if tidx is None else tidx[ti], bids[bi],
                        spw_ident=spw_ident, pol=pol, n=len(df)).items():
                    df[name] = cat
                parts[(axis, pol)].append(df)
        return {k: (pd.concat(v, ignore_index=True) if v
                    else pd.DataFrame({"x": [], "y": []}))
                for k, v in parts.items()}

    def _raw_frames(self, xaxis, yaxes, selection, cache=None) -> Optional[dict]:
        """``{(y_axis, pol): raw frame}`` for *yaxes* -- every valid sample
        with its plotted (x, y), identity (time, baseline, frequency,
        ``__spw``/``__chan``) and ``__disk_flag`` -- from the frame cache,
        reading only what is missing.  ``None`` when this backend's frames
        cannot carry identity (single-dish) or the selection is unhashable.

        Keyed without the pending-flag version AND without the flag view:
        a raw frame depends on neither.  Shared by the scatter render
        (``_query_columns_cached_raw``) and scatter-box flag evaluation
        (``flag_engine``), so a box is resolved against exactly the rows
        the panel draws, with no MS read.
        """
        if getattr(self, "_cv_raw_unsupported", False):
            return None
        # Decide BEFORE reading: a single-dish store (no baseline_id) cannot
        # carry sample identity, and discovering that after a raw read would
        # cost a second, legacy read of the same frames.
        from ..flag_engine import _bdim
        if _bdim(self) != "baseline_id":
            self._cv_raw_unsupported = True
            return None
        cache = cache if cache is not None else self._frame_cache_obj()
        sel_fp = _selection_fingerprint(selection)
        if cache.max_bytes <= 0 or sel_fp is None:
            return None
        # Raw frames depend neither on the flag view nor on how the
        # scatter averages them (HRS H6): those are applied to the cached
        # rows, so changing them re-reads nothing.
        sel_fp = tuple(kv for kv in sel_fp
                       if not (isinstance(kv, tuple) and kv and kv[0] in _NOT_IN_RAW_KEY))
        gen = ("raw", int(getattr(selection, "cache_generation", 0) or 0))
        token = self._frame_token()

        def key_of(k):
            return (token, xaxis, k[0], k[1], sel_fp)
        raw: dict = {}
        with cache.lock:
            missing = []
            for k in yaxes:
                if k in raw:
                    continue
                frame = cache.get(key_of(k), gen)
                if frame is None:
                    missing.append(k)
                else:
                    raw[k] = frame
            if missing:
                # A grid cell (read once, split): its rows cut from the
                # grid's union frames, read once (G3, 2026-11-13).
                split = self._split_from_union(xaxis, missing, selection, cache)
                for k, df in (split or {}).items():
                    cache.put(key_of(k), gen, df)
                    raw[k] = df
                missing = [k for k in missing if k not in raw]
            if missing:
                cache.relieve()                 # room for the read's peak, if memory is low
                t_read = time.perf_counter()
                with _FlagViewContext("none"):
                    built = self._query_columns_raw(xaxis, missing, selection)
                _log_frame_read(xaxis, built, time.perf_counter() - t_read, len(raw))
                if getattr(self, "_cv_raw_unsupported", False):
                    return None
                for k, df in built.items():
                    if len(df) and "__disk_flag" not in df.columns:
                        self._cv_raw_unsupported = True
                        return None
                    cache.put(key_of(k), gen, df)
                    raw[k] = df
        return raw

    def _query_columns_cached_raw(self, xaxis, yaxes, selection, cache, sel_fp):
        """FlagDB v2 (2026-09-30): cache RAW frames -- every valid sample
        plus its on-disk flag and identity -- keyed WITHOUT the pending-flag
        version, and apply the current flag view row by row
        (``flag_engine.frame_keep_mask``).  A flag, unflag, undo or view
        change then costs a vectorised mask over the cached rows instead of
        re-reading the MS.  Returns ``None`` (caller falls back to the
        per-state cache) when this backend's frames lack the identity
        columns (single-dish stores).

        Z-Score frames are finalized AFTER the view is applied: their
        per-baseline reference is the drawn (unflagged) population, exactly
        as before.  One filtered result per layer is memoised for repeated
        pan/zoom at an unchanged flag state.
        """
        from ..flag_engine import RAW_HELPER_COLUMNS, frame_keep_mask
        view = _FLAG_VIEW.get()
        gen = ("raw", int(getattr(selection, "cache_generation", 0) or 0))
        from ._scatter_average import scatter_average_of, averages
        avg = scatter_average_of(selection)
        memo = self.__dict__.setdefault("_cv_view_memo", {})
        state = (view, int(getattr(selection, "pending_version", 0) or 0), gen, sel_fp, xaxis, avg)
        out: dict = {}
        # Averaged points answer from the memo without the raw frames
        # (2026-10-10).  When the raw frames are too large for the frame
        # cache they are re-read on every call, so the identity check below
        # never matched, and every redraw of an averaged scatter re-read and
        # re-averaged the whole selection: as slow as the Plot, and after a
        # Plot each panel asks for one or two redraws.  The state alone
        # fixes the result (frame token, selection, generation, pending-flag
        # version, flag view, averaging; a commit clears the memo), and an
        # averaged result is small, so it may outlive its raw frame.
        if avg is not None:
            for k in yaxes:
                hit = memo.get(k)
                if (averages(k[0]) and hit is not None and len(hit) > 3
                        and hit[3] == "avg" and hit[0] == state):
                    out[k] = hit[2]
            if out and all(k in out for k in yaxes):
                return {k: out[k].copy(deep=False) for k in yaxes}
        need = [k for k in yaxes if k not in out]
        # Averaged layers go straight to averaged_view, which reads the
        # layer with its Real and Imaginary frames in one go; reading the
        # layer first as well read it twice when frames are not cached.
        if avg is not None:
            for k in list(need):
                if not averages(k[0]):
                    continue
                got = self.averaged_view(xaxis, k, selection, view, cache=cache)
                if got is None:
                    continue
                df = got[0].drop(columns=[c for c in RAW_HELPER_COLUMNS if c in got[0].columns])
                ext = _frame_extent(df)
                if ext is not None:
                    df.attrs["extent"] = ext
                memo[k] = (state, None, df, "avg")
                out[k] = df
                need.remove(k)
            if not need:
                return {k: out[k].copy(deep=False) for k in yaxes if k in out}
        raw = self._raw_frames(xaxis, need, selection, cache=cache)
        if raw is None:
            return None
        for k in need:
            if k not in raw:
                continue
            hit = memo.get(k)
            if hit is not None and hit[0] == state and hit[1] is raw[k]:
                out[k] = hit[2]
                continue
            df = raw[k]
            if len(df) and "__disk_flag" in df.columns:
                _t_m = time.perf_counter()
                keep = np.asarray(frame_keep_mask(self, df, k[1], view), dtype=bool)
                phases_add("flag mask", time.perf_counter() - _t_m)
                _t_c = time.perf_counter()
                if keep.all():
                    # Nothing hidden in this view -- the usual case before
                    # any flagging: the cached columns as they are, not a
                    # copy of every row (2026-12-13; on the ngVLA-shaped
                    # benchmark MS the copy was 2 x 2.2 GiB and seconds per
                    # Plot).  Readers of a frame never change it in place
                    # (cached frames are handed out as shallow copies too).
                    df = _columns_without(df, RAW_HELPER_COLUMNS)
                else:
                    # Only the columns kept, by position (2026-12-13): the
                    # boolean .loc copied the helper columns too and then
                    # dropped them.  On 20 M synthetic rows 0.62 -> 0.20 s;
                    # on the ngVLA-shaped benchmark MS (a 24 GB Mac) the
                    # Plot's "frames" went 4.27 -> 3.47 s.
                    df = _rows_without(df, np.flatnonzero(keep), RAW_HELPER_COLUMNS)
                phases_add("flag copy", time.perf_counter() - _t_c)
            else:
                df = df.drop(columns=[c for c in RAW_HELPER_COLUMNS if c in df.columns])
            if k[0] == _Axis_Z_SCORE():
                df = self._finalize_zscore_frame(df)
            ext = _frame_extent(df)
            if ext is not None:
                df.attrs["extent"] = ext
            memo[k] = (state, raw[k], df)
            out[k] = df
        return {k: out[k].copy(deep=False) for k in yaxes if k in out}


    def averaged_view(self, xaxis, key, selection, view, cache=None):
        """Averaged scatter points (HRS H6) for layer *key* = ``(y_axis,
        pol)`` in flag *view*: ``(avg_df, rows, codes)``, where *avg_df*
        has one row per point (helper columns kept), *rows* are the
        positions in the raw frame of the samples averaged, and *codes*
        the point each of them went into.  ``None`` when this cannot be
        done (no averaging asked for, a quantity that is not averaged, no
        raw frames, or frames that do not line up); the caller then draws
        or flags the samples themselves.
        """
        from ._scatter_average import (scatter_average_of, averages, aligned,
                                       group_rows, average_frame, needs_complex)
        from ..flag_engine import frame_keep_mask
        spec = scatter_average_of(selection)
        if spec is None or not averages(key[0]):
            return None
        pol = key[1]
        # The uv-plane positions average their own values (uvcoverage,
        # 2026-12): no Real / Imaginary frames, so no VISIBILITY read.
        cplx = needs_complex(key[0])
        need = [key, (Axis.REAL, pol), (Axis.IMAGINARY, pol)] if cplx else [key]
        raw = self._raw_frames(xaxis, need, selection, cache=cache)
        if raw is None or any(k not in raw for k in need):
            return None
        base = raw[key]
        if len(base) == 0 or "__disk_flag" not in base.columns:
            return None          # nothing to average: the caller draws the rows
        if cplx:
            rr, ri = raw[need[1]], raw[need[2]]
            if not (aligned(base, rr) and aligned(base, ri)):
                log.warning("scatter averaging: the frames of %s do not line up; "
                            "drawing samples instead", pol)
                return None
        keep = frame_keep_mask(self, base, pol, view)
        rows = np.flatnonzero(keep)
        sub = base.iloc[rows]
        codes = group_rows(sub, spec)
        if cplx:
            avg = average_frame(key[0], sub, rr["y"].to_numpy(np.float64)[rows],
                                ri["y"].to_numpy(np.float64)[rows], codes, spec)
        else:
            avg = average_frame(key[0], sub, None, None, codes, spec)
        return avg, rows, codes

    # ------------------------------------------------------------------ #
    # Metadata                                                             #
    # ------------------------------------------------------------------ #

    @abc.abstractmethod
    def metadata(self) -> dict:
        """Return human-readable metadata for populating GUI controls.

        The returned dict has the following keys (all values are
        human-readable strings or Python scalars, never internal
        integer indices):

        ``scan_names`` : list[str]
            All scan name strings present in the dataset.
        ``field_names`` : list[str]
            All field name strings.
        ``field_ids`` : list[Optional[int]], optional
            Real MS/PS FIELD_ID for each entry in ``field_names``,
            aligned by position. Concrete backends SHOULD populate this
            from an authoritative source (e.g. the MS's ``FIELD``
            subtable row order for ``MSv2Backend``) rather than
            omitting it -- without it, ``ObservationMetadata`` falls
            back to a bare positional index, which silently gives wrong
            results whenever the real FIELD_IDs are non-contiguous
            (confirmed on a real MS: alphabetically-sorted field names
            do not line up with FIELD_ID order). Omit this key entirely
            (rather than returning wrong values) if no authoritative
            source is available yet.
        ``antenna_names`` : list[str]
            All antenna name strings (sorted).
        ``spw_ids`` : list[int]
            Spectral window indices present.
        ``correlation_labels`` : list[str]
            Polarization product labels, e.g. ``['XX', 'YY']``.
        ``time_range`` : tuple[float, float]
            ``(t_min, t_max)`` in MJD seconds.
        ``freq_range`` : tuple[float, float]
            ``(f_min, f_max)`` in Hz, across all SPWs.
        ``n_baselines`` : int
            Total number of unique baselines.
        ``baselines`` : list[list]
            ``[baseline_id, antenna1_name, antenna2_name]`` per baseline,
            in id order, names in the data's own orientation; empty for
            single-dish data.  See ``METADATA_KEYS`` for the details.
        ``data_columns`` : list[str]
            Available data columns, e.g. ``['DATA', 'CORRECTED']``.
        """

    # ------------------------------------------------------------------ #
    # Scatter / line mode query                                            #
    # ------------------------------------------------------------------ #

    @abc.abstractmethod
    def query_columns(
        self,
        xaxis: Axis,
        layers: list["ScatterLayerSpec"],
        selection: SelectionSpec,
        *,
        x_range: Optional[tuple[float, float]] = None,
        y_range: Optional[tuple[float, float]] = None,
        color_mode: str = "global",
        width: int = 800,
        height: int = 600,
        probe_grid_max_cells: int = 3072,
        ref_scale: Optional[float] = None,
        x_runs: Optional[list] = None,
    ) -> "ScatterRenderResult":
        """Query, bin, and shade scatter layers; return a bounded result.

        See ``MSv2Backend.query_columns`` for the full contract and
        ``ScatterRenderResult``/``ScatterLayerRender`` for the return
        shape. Binning (Datashader ``Canvas.points()``) and shading
        (``tf.shade()``, plus the eq_hist/explicit-scaling transforms in
        ``colormap_scaling``) both happen inside this method now, not in
        ``VisibilityScatter`` -- see ``ScatterRenderResult``'s docstring
        for why (in short: the old raw-DataFrame contract shipped up to
        ~30M rows over the wire for a remote session).

        ``probe_grid_max_cells`` (2026-09, hover-probe redesign piece 2)
        controls the resolution of a second, much coarser per-bin
        native-coordinate-range grid computed alongside the display
        image -- see ``ScatterLayerRender.id_grid_*``'s docstring for
        what it carries and why it exists. Default ~3072 (about 64x48)
        is deliberately far coarser than the display canvas
        (``width``/``height``): the identity grid only has to narrow a
        hover to "roughly this range of scans/antennas/SPWs", not
        pinpoint a single sample -- that precision is what
        ``probe_scatter_region``'s click-to-exact path is for. Adjustable
        via ``VisibilityScatter.set_probe_grid_resolution()``.

        ``ref_scale`` (two-level rendering, 2026-09): when not ``None``,
        each returned ``ScatterLayerRender.reference`` additionally
        carries a ``ScatterLayerReference`` -- the aggregated structures
        ``VisibilityScatter`` needs to resample later pan/zooms locally,
        at ``ref_scale`` times this call's own (adaptive) canvas
        resolution, over this call's own resolved ``(x0, x1, y0, y1)``
        (the full data extent when ``x_range``/``y_range`` are ``None``,
        or the requested viewport otherwise -- a Level-2 re-query passes
        its own tightened viewport here to rebuild the reference at that
        new, presumably higher-resolution, extent, exactly like
        ``VisibilityRaster``'s own ``self._agg`` on a Level-2 re-query).
        ``None`` (the default) never builds one, matching every call
        site that existed before this feature -- see the scatter
        two-level rendering handoff notes (2026-09) for the full design
        and ``ScatterLayerReference`` for what it holds.

        ``x_runs`` (issue #36): X = Time with its gaps closed -- the
        selection's runs (``axis_runs``), and every ``x`` is put on the
        closed axis they make (``_scatter_render.close_x_gaps``);
        ``x_range`` is then in closed coordinates too.  ``None``: real
        times, as before.

        Implemented identically by both ``MSv2Backend`` and
        ``MSv4Backend`` (2026-09).
        """

    # ------------------------------------------------------------------ #
    # Raster mode query                                                    #
    # ------------------------------------------------------------------ #

    @abc.abstractmethod
    def query_raster(
        self,
        y_dim: Axis,
        x_dim: Axis,
        quantity: Axis,
        selection: SelectionSpec,
        polarization: Optional[str] = None,
        max_cells: int = 2_000_000,
    ) -> tuple[xr.DataArray, tuple[float, float], tuple[float, float], bool]:
        """Return a computed 2D DataArray suitable for ``Canvas.raster()``.

        The backend reduces the selected data to a 2D float64 array by
        averaging over all dimensions not in ``(y_dim, x_dim)``, then
        decimates the result to at most ``max_cells`` cells by applying a
        uniform stride in each dimension.  The caller (``VisibilityRaster``)
        is responsible for Datashader resampling, color mapping, and RGBA
        conversion.

        Two-level rendering contract
        ----------------------------
        The ``is_decimated`` return value drives ``VisibilityRaster``'s
        pan/zoom strategy:

        * ``is_decimated=False`` — the agg contains every data point that
          matched the selection.  Datashader resamples it for all zoom
          levels; no backend re-query is ever needed on zoom-in.
        * ``is_decimated=True`` — the agg was strided to fit within
          ``max_cells``.  Detail exists in the MS that is not in the agg.
          When the viewer zooms in past one agg cell (viewport pixel size <
          agg cell size in data units), ``VisibilityRaster`` should call
          ``query_raster`` again with a tightened ``SelectionSpec`` and a
          higher ``max_cells`` to fetch the sub-window at full resolution.

        Separating the data reduction (backend) from the canvas sizing and
        color mapping (``VisibilityRaster``) keeps the backend free of
        canvas-size knowledge and lets the caller re-color without
        re-reading data.

        Parameters
        ----------
        y_dim :
            Native axis for the y (row) dimension.  Must be one of
            ``Axis.TIME``, ``Axis.BASELINE``, ``Axis.FREQUENCY``,
            ``Axis.CHANNEL``.
        x_dim :
            Native axis for the x (column) dimension — same vocabulary.
        quantity :
            Derived axis to render as color.  Must be one of
            ``Axis.AMPLITUDE``, ``Axis.PHASE``, ``Axis.REAL``,
            ``Axis.IMAGINARY``, ``Axis.FLAG``.
        selection :
            Data selection constraints (field, scan, SPW, time range,
            baselines, channel range, …).
        polarization :
            Polarization product label (e.g. ``"XX"``).  Required for
            visibility-derived quantities; ignored for ``Axis.FLAG``.
            If ``None`` and required, the backend logs a warning and
            uses the first available correlation.
        max_cells : int
            Maximum number of cells (rows × columns) in the returned agg.
            Defaults to 2,000,000 (≈16 MB at float64), which comfortably
            covers a 1000×600 canvas with ~3× oversampling.  For very
            large MSes the backend strides the reduced 2D grid to fit
            within this budget before calling ``.compute()``, so that
            only the strided rows/columns are read from disk via Dask.

        Returns
        -------
        agg : xr.DataArray
            Computed (not lazy) 2D float64 DataArray with named
            coordinates on both dimensions.  Shape is at most
            ``(n_y_cells, n_x_cells)`` where ``n_y_cells * n_x_cells
            <= max_cells``.  Passed directly to
            ``datashader.Canvas.raster()``.
        x_range : tuple[float, float]
            ``(x_min, x_max)`` — the full extent of the x coordinate in
            the *original unreduced* data (not the strided agg).  Used to
            set the Bokeh figure x_range so the axis reflects real data
            bounds even when the agg is decimated.
        y_range : tuple[float, float]
            ``(y_min, y_max)`` — the full extent of the y coordinate.
        is_decimated : bool
            ``True`` if a stride > 1 was applied in either dimension,
            meaning the agg does not contain every data point.  ``False``
            when the full reduced grid fit within ``max_cells``.
        """

    # ------------------------------------------------------------------ #
    # Pixel hover probe                                                    #
    # ------------------------------------------------------------------ #
    #
    # NOTE (2026-09, hover-probe redesign piece 3 / Chunk 2c): the
    # remote/backend forms of ``probe_raster_pixel`` and
    # ``probe_scatter_pixel`` that used to live here were removed.
    #
    # ``probe_raster_pixel`` (took a whole ``raw_grid`` DataArray and
    # shipped it P_local -> worker on every hover) was already dead:
    # piece 1 replaced raster's hover with a fully local lookup against
    # the already-cached agg (``VisibilityRaster._probe_raster_pixel_local``).
    # Nothing has called the backend/remote version since.
    #
    # ``probe_scatter_pixel`` (took a Datashader ``canvas_agg`` *and* the
    # raw per-sample ``scatter_df``) predates the "coarse but free"
    # scatter redesign and was never updated to match it -- since that
    # redesign, nothing keeps a ``scatter_df`` around to pass it (see
    # ``VisibilityScatter._layer_dfs``'s vestigial-list docstring), so
    # this method could not actually have been called successfully.
    # Confirmed dead by inspection: nothing outside this relay chain
    # ever called either method.
    #
    # ``probe_scatter_region`` below is piece 3's real replacement for
    # scatter -- see its docstring. Raster has no equivalent because it
    # never needed one: piece 1's local lookup already gives raster's
    # hover exact answers for free, and a click/drag on raster can reuse
    # the same local path (see ``VisibilityRaster._probe_raster_pixel_local``)
    # rather than a new backend method.
    # ------------------------------------------------------------------ #

    @abc.abstractmethod
    def probe_scatter_region(
        self,
        x_axis: Axis,
        yaxes: list[tuple[Axis, str]],
        selection: SelectionSpec,
        x_range: tuple[float, float],
        y_range: tuple[float, float],
        max_samples: int = 200_000,
    ) -> dict[tuple[Axis, str], dict]:
        """Exact identity for every sample of each layer inside a data-space
        rectangle (hover-probe redesign piece 3, "click-to-exact").

        Complements the coarse per-bin identity grid ``query_columns``
        already computes alongside each render (see
        ``ScatterLayerRender.id_grid_*``): that grid is free (piggy-backed
        on the render pass) but coarse -- a hover reports a *range*, not
        an exact match. This method is the opposite trade: a real,
        targeted backend round trip that visits every sample actually
        inside the rectangle, in exchange for an exact answer. Meant to
        be called rarely (a user click or a drawn box), never on every
        mouse-move the way the coarse grid effectively is.

        A single clicked point and a drawn box are the same call here --
        the caller (``VisibilityScatter``) collapses a click to a tiny
        rectangle (about one canvas pixel wide, in data units) around
        the click location before calling this. There is no separate
        "point" contract to keep in sync with the "region" one.

        For each requested ``(y_axis, polarization)`` pair, this method:

        1. Computes the *exact* lazy x/y arrays for that one layer (the
           same ``_lazy_x_axis``/``_lazy_quantity`` machinery
           ``query_columns`` uses for the full render), never the
           already-binned Datashader agg.
        2. Builds a per-sample boolean mask: ``x_range[0] <= x <=
           x_range[1] and y_range[0] <= y <= y_range[1]``.
        3. Counts matches. If the running count exceeds ``max_samples``
           (checked per layer, independently -- one dense layer being
           over budget does not block a sparser overlaid layer from
           reporting normally), further partitions are skipped for that
           layer and it reports ``status="too_many_points"`` with a
           lower-bound count rather than paying to finish an answer
           nobody asked to see in full.
        4. Otherwise, reduces the mask along every dimension but one to
           get native-coordinate spans (``t_range`` over time,
           ``bl_range`` over baseline_id, ``freq_range`` over frequency
           -- Hz, not GHz) covering only the *matched* samples -- not
           the whole partition, and not a coordinate-value range test
           the way ``probe_raster_pixel`` used to do (scatter's axes are
           usually derived quantities like amplitude or UV distance, not
           native coordinates, so there is no shortcut range test to run
           against the coordinates directly -- the mask has to come from
           the actual x/y values).

        Deliberately does *not* resolve field/scan/antenna/SPW names
        itself -- the caller does that afterward via the same
        ``VisibilityPlot._match_identity`` helper pieces 1 and 2 already
        use, against ``IdentityTables`` it already has cached. That
        keeps identity-resolution logic in exactly one place.

        ``bl_range`` alone would inherit ``_match_identity``'s existing
        imprecision for pieces 1/2: matching every baseline_id
        *between* the observed min and max, not just the discrete ids
        actually present. That's an acceptable trade for a coarse hover,
        but wrong for a method whose entire purpose is being the exact
        counterpart to it -- a click whose matched baseline_ids happen
        to be non-contiguous would otherwise report antenna pairs that
        were never in the rectangle, and this is also the natural
        eventual input to a real flag command, where over-reporting
        means flagging visibilities that were never selected. So this
        method also returns ``bl_ids`` (see below) -- the literal set of
        matched baseline_ids, already sitting in the same reduced mask
        ``bl_range`` comes from, at no extra cost -- and the caller
        passes both to ``_match_identity``, which resolves antenna pairs
        by exact dict lookup when ``bl_ids`` is given instead of the
        range scan. Time -> scan/field and frequency -> SPW/channels are
        left on the existing range-based path: the same imprecision
        applies to them in principle, but a scan and an SPW are each
        already contiguous blocks, so it takes a click landing across a
        scan or SPW boundary to matter at all -- much lower probability
        and lower consequence than baseline_id, which has no such
        structure. Revisit if that assumption ever proves wrong in
        practice.

        Parameters
        ----------
        x_axis :
            Axis used for the x column of every layer (a scatter plot's
            x-axis is shared across all overlaid layers).
        yaxes :
            ``(Axis, polarization)`` pairs, one per layer to probe --
            same shape as ``query_columns``'s internal ``yaxes``. Pass
            every currently *visible* layer (``alpha > 0``); a hidden
            layer contributed nothing to what the user clicked on.
        selection :
            Data selection constraints (same selection the current
            render used).
        x_range, y_range :
            The rectangle, in data-space units for this plot's x/y axes.
            Order-independent (min/max is taken internally).
        max_samples :
            Per-layer budget on exact matches before giving up and
            reporting ``too_many_points`` instead of finishing the scan.
            Protects both the backend (a huge box can otherwise mean a
            near-full-selection scan) and the round trip (a "too many"
            answer is small regardless of how big the true count is).

        Returns
        -------
        dict keyed by ``(y_axis, polarization)``, one entry per
        requested layer, each a dict with keys:

        ``"status"`` : ``"ok"`` | ``"no_data"`` | ``"too_many_points"``
            ``"no_data"`` -- the layer has no partitions matching the
            selection, or none had a sample inside the rectangle.
        ``"n_samples"`` : int
            Exact count when ``status="ok"``; a lower bound (the count
            at the point iteration stopped) when ``"too_many_points"``;
            ``0`` for ``"no_data"``.
        ``"t_range"`` : tuple[float, float] or None
            MJD-seconds span of matched samples' ``time`` coordinate.
            ``None`` if the layer's partitions carry no ``time``
            coordinate, or ``status`` is not ``"ok"``.
        ``"bl_range"`` : tuple[float, float] or None
            ``baseline_id`` span of matched samples -- kept alongside
            ``bl_ids`` as a cheap display summary (e.g. "baselines
            12-47"). Same ``None`` conditions as ``t_range``.
        ``"bl_ids"`` : list[int] or None
            The literal, discrete set of matched ``baseline_id`` values
            (sorted), for exact antenna-pair resolution -- see the
            note above. ``None`` under the same conditions as
            ``bl_range``; empty list is possible only if ``bl_range``
            is also present but degenerate, which should not occur in
            practice since both come from the same non-empty mask.
        ``"freq_range"`` : tuple[float, float] or None
            Hz span of matched samples' ``frequency`` coordinate --
            deliberately Hz, not GHz, to match

            ``IdentityTables.spws.frequencies``'s units and
            ``VisibilityPlot._match_identity``'s ``freq_range``
            parameter directly. Same ``None`` conditions as ``t_range``.

        Implemented identically by both ``MSv2Backend`` and
        ``MSv4Backend``.
        """

    @abc.abstractmethod
    def identity_tables(
        self,
        selection: SelectionSpec,
        *,
        polarization: Optional[str] = None,
    ) -> IdentityTables:
        """Static per-selection identity tables for local hover-probe matching.

        Scans partition *coordinate* arrays only -- no VISIBILITY read,
        same access pattern ``probe_raster_pixel``'s identity lookup
        already used -- to build: every scan's (name, field, time
        span); every baseline's antenna-pair names; every SPW's
        per-channel frequency array. See ``IdentityTables``'s
        docstring for the full rationale.

        Parameters
        ----------
        selection :
            Data selection constraints.
        polarization :
            When given, a partition that doesn't locally carry this
            polarization is excluded entirely -- mirrors
            ``probe_raster_pixel``'s identical parameter and
            rationale: such a partition contributes no rendered
            pixels for that polarization, so its identity shouldn't
            be reported either. ``None`` (the default) includes every
            partition regardless of polarization -- the right default
            for a caller with no single displayed polarization to
            pass (e.g. a multi-polarization scatter overlay).

        Returns
        -------
        IdentityTables
        """

    # ------------------------------------------------------------------ #
    # Convenience                                                          #
    # ------------------------------------------------------------------ #

    # ``probe_raster_pixel`` result keys used for flagging
    # ---------------------------------------------------------------
    # ``spw_channels`` : dict[int, [c_lo, c_hi]]
    #     Channel span touched by the probed cell, per spectral window.
    #     Read from each partition's own ``frequency`` coordinate, so it
    #     is exact -- not reconstructed from an average channel width,
    #     which would be wrong on a concatenated or irregular SPW.
    #     A dict rather than a single range because one raster cell can
    #     span several concatenated SPWs.
    #
    #     This is the CASA addressing form (``spw='0:137~139'``) and is
    #     what makes a probe actionable: it is the string the astronomer
    #     retypes into ``flagdata``.
    #
    # ``spw_ids`` : list[int]
    #     The spectral windows touched, sorted.  Convenience view of
    #     ``spw_channels``' keys.
    #
    # Partitions that declare no SPW id contribute to neither, rather
    # than being reported under a sentinel key -- an unidentified window
    # cannot be addressed in a flag command, so claiming otherwise would
    # be worse than omitting it.

    def axis_info(
        self, axis: Axis, selection: Optional[SelectionSpec] = None,
        query: str = "columns",
    ) -> AxisInfo:
        """Resolve what will actually be plotted along *axis*.

        The single authority for an axis's label, unit, and dimension —
        callers must not derive any of those from the ``Axis`` enum
        directly, because a backend may substitute a different axis for
        the one requested and the label has to follow.  See ``AxisInfo``
        for why that divergence was previously possible.

        The *selection* argument matters: the answer can differ between
        "one spectral window selected, the channel index is unique" and
        "four selected, fall back to frequency".  A backend that cannot
        honour *axis* under *selection* returns
        ``AxisInfo.substituted(...)`` with a note explaining what would
        restore it.

        *query* names the path the caller will actually use --
        ``"columns"`` (scatter, via ``query_columns``) or ``"raster"``
        (via ``query_raster``).  It matters because **capability is
        per-path, not per-backend**: ``query_columns`` returns
        ``_compute_axis_values(Axis.CHANNEL)``, a real channel index,
        while ``query_raster`` resolves through ``_axis_to_dim`` to the
        frequency *coordinate*.  A single backend-level answer made the
        two panels of one plotter disagree about the same requested axis
        -- scatter labelled "Channel", raster "Frequency [GHz]".

        This default returns the axis unchanged, which is correct for
        every axis a backend does not special-case.  ``Axis.CHANNEL`` is
        marked as an index axis so it takes no unit suffix.
        """
        return AxisInfo.direct(
            axis,
            dim      = "",
            is_index = axis in (Axis.CHANNEL, Axis.ROW),
        )

    def available_axes(self) -> list[Axis]:
        """Return the subset of ``Axis`` members valid for this reader.

        Excludes ``CALIBRATION`` axes (only valid against cal tables)
        and any axes whose underlying data variables are absent from the
        open dataset.

        Override in subclasses to refine based on actual variable
        availability.
        """
        return [
            ax for ax in Axis
            if ax.axis_type is not AxisType.CALIBRATION
        ]
