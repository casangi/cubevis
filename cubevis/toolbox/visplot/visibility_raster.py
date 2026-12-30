"""
visibility_raster.py
====================
Datashader-rendered raster plot for visibility data.

Derives from ``VisibilityPlot`` which owns all CommMgr/Comm wiring,
``_state_source`` management, figure construction, tick formatters, hover
tool, and pan/zoom rerender trigger.

Raster-specific additions
--------------------------
* ``query_raster`` backend call → 2D float64 agg
* Two-level pan/zoom: Level-1 resample of the cached agg (fast, no
  backend query) vs Level-2 backend re-query when zoomed past agg
  resolution and ``is_decimated=True``
* Cells are drawn where their coordinates say they are
  (``raster_grid``): gaps in time or frequency are blank, a Baseline
  axis shows the baselines side by side in number or length order, and
  a cell larger than a pixel is drawn with its true value, never
  interpolated.  The same cell rule serves the cursor readout, flag
  boxes and flag overlays
* ``_state_source`` extra fields: ``agg_n_x``, ``agg_n_y`` for the 1:1
  zoom button
* ``update_axes(quantity=, polarization=)`` extends the base signature
* ``_data_to_pixel()`` converts hover data-space coordinates to agg indices

Package location
----------------
``cubevis/cubevis/toolbox/visplot/visibility_raster.py``
"""

from __future__ import annotations

import logging
import os
import time
import asyncio
from typing import Optional, TYPE_CHECKING
from uuid import uuid4

import numpy as np

from bokeh.models import ColumnDataSource

import dataclasses
from .visibility_plot import _composite_flag_mask, _gaps_closed
from .visibility_plot import _CV_SET_BUSY_JS
from .visibility_plot import (
    VisibilityPlot, _img_to_uint32, _json_num, wrap_title,
)
from ..gridplot.panel_spec import ColorBand, PanelSpec
from ..gridplot import colormap_scaling as _cms
from . import colormap_sync as _csync
from .data.reader import (
    CHANNEL_AXIS_ATTR, CHANNEL_REF_ATTR,
    _agg_value, _cell_bounds, channel_range_to_freq,
)
from ..gridplot import raster_grid as _rg
from ..gridplot.raster_grid import BaselineAxis, normalize_baseline_order
from ..gridplot.raster_grid import GapAxis, TimeAxis, normalize_time_gaps
from .axes import Axis
from .data._antenna_matrix import ANTENNA_DIMS as _ANT_DIM_MAP

#: Raster dimensions of the antenna x antenna matrix (HRS H7).
_ANT_DIMS = tuple(_ANT_DIM_MAP.values())
from ..gridplot import palettes as _palettes
from .selection import normalize_averaging, normalize_baseline_combine
from .data._raster_average import combines_baselines
from .data._raster_diff import DIFF_QUANTITIES, describe_diff_window
from .data._raster_stats import (
    describe_windows, normalize_chan_window, normalize_time_window,
)
from .data._scatter_render import _DEFAULT_ZSCORE_THRESHOLD, zscore_cell_cutoff
from .scaling_memory import (
    ScalingMemory, ScalingSettings, default_scaling_settings,
)

if TYPE_CHECKING:
    import xarray as xr
    from .visibility_reader import VisibilityReader
    from .selection import SelectionSpec

log = logging.getLogger(__name__)

# Part 6 (2026-09): the per-SAMPLE Z-Score cutoff (Iglewicz & Hoaglin's
# 3.5, shared with the scatter's own default). Used here only as the
# provisional cutoff set when the quantity switches to Z_SCORE, before the
# first render reports how many samples each cell is the max of; after
# that VisibilityRaster._apply_zscore_cell_cutoff() replaces it with the
# n-aware per-CELL cutoff (zscore_cell_cutoff) unless the user set one.
_ZSCORE_THRESHOLD_VMIN = _DEFAULT_ZSCORE_THRESHOLD

try:
    import datashader as ds
    import datashader.transfer_functions as tf
    HAS_DATASHADER = True
except ImportError:
    HAS_DATASHADER = False

# Serialise datashader's numba-parallel kernels across panel threads
# (see _numba_gate's docstring: concurrent entry aborts the process).
if HAS_DATASHADER:
    from . import _numba_gate
    _numba_gate.install()

_DEFAULT_CMAP = [
    "#0d0887", "#46039f", "#7201a8", "#9c179e", "#bd3786",
    "#d8576b", "#ed7953", "#fb9f3a", "#fdcb26", "#f0f921",
]

_DEFAULT_SCALING = "eq_hist"


_COMBINE_WORDS = {"mean": "mean of baselines", "max": "max of baselines",
                  "median": "median of baselines",
                  "coherent": "baselines added coherently"}


def _auto_title(quantity: "Axis", y_label: str, x_label: str,
                polarization: str, averaging: Optional[str] = None,
                detrend: Optional[bool] = None, windows: str = "",
                baselines: str = "") -> str:
    """Compose the default panel title.

    Takes *resolved* axis names, not ``Axis`` members: a title reading
    "[Time vs Channel]" over an axis labelled "Frequency [Hz]" is the same
    divergence AxisInfo exists to prevent, one layer up.  Callers pass
    ``self._y_info.label`` / ``self._x_info.label``.

    Bare names, without the unit suffix -- "[Time vs Frequency]" reads
    better in a title than "[Time [s] vs Frequency [Hz]]", and the axis
    labels carry the units already.

    *averaging* (``"vector"`` / ``"scalar"``) is named after the quantity
    for Amplitude and Phase, the two quantities it changes -- "Amplitude
    (vector)".  Added 2026-10-05: two panels showing the same data
    averaged differently had identical titles, so a screenshot could not
    say which was which.  Other quantities do not depend on it and are
    titled as before.
    """
    q_label = quantity.label
    # *baselines* (HRS H4): how the baselines a cell covers were
    # combined, given only when the cell does cover several and the
    # quantity depends on it -- "Amplitude (vector, max of baselines)".
    if quantity in (Axis.AMPLITUDE, Axis.PHASE):
        notes = [n for n in (averaging, baselines) if n]
        if notes:
            q_label = f"{q_label} ({', '.join(notes)})"
    # Phase RMS / Coherence (HRS H2): say whether the slope was removed,
    # for the same reason -- it changes the picture completely on data
    # with a residual delay, and nothing else on the plot shows it.
    # ...and the window it was taken within, when there is one beyond
    # "the samples the cell covers" (slice 2): "per scan", "60 s x 16 ch".
    if detrend is not None and quantity in (Axis.PHASE_RMS, Axis.COHERENCE):
        note = "slope removed" if detrend else "slope kept"
        if windows:
            note = f"{note}, {windows}"
        q_label = f"{q_label} ({note})"
    # Difference from the window mean: the window is the whole point.
    if quantity in DIFF_QUANTITIES and (windows or baselines):
        q_label = f"{q_label} ({', '.join(x for x in (windows, baselines) if x)})"
    axes = f"[{y_label} vs {x_label}]"
    if {y_label, x_label} == {Axis.ANTENNA1.label, Axis.ANTENNA2.label}:
        # HRS H7: say what a cell is.
        axes = "[Antenna \u00d7 Antenna, each baseline over time and channels]"
    from .data.reader import is_parallel
    pol = "parallel hands (mean)" if is_parallel(polarization) else polarization
    return (
        f"{q_label}  "
        f"{axes}"
        f"  pol={pol}"
    )


@dataclasses.dataclass
class _Detail:
    """A second, finer aggregate for part of a decimated raster.

    ``VisibilityRaster._agg`` always holds the aggregate of the whole
    selection.  When that had to be decimated and the user zooms in past
    its resolution, the zoomed region is queried again and kept here.
    The full aggregate is never replaced, so zooming back out, color
    scaling, the color bar, the axis ranges and the time origin all go
    on working from the whole selection.  See ``_ensure_detail``.
    """
    agg:          object            # DataArray, in the full raster's coordinates
    x_extent:     tuple             # the data range that was asked for
    y_extent:     tuple
    is_decimated: bool
    overlays:     list              # [(rgba, flag-fraction DataArray), ...]


_DETAIL_OVERSCAN = 0.5
"""A detail query covers the viewport plus this fraction of its width on
each side, so a small pan is served from what is already held."""

_DETAIL_ZOOM = 0.4
"""A (further) detail query is worth making only when the viewport is
narrower than this fraction of what is held along an axis that can be
narrowed.  Below 0.5 on purpose: a fresh detail holds twice the
viewport (the overscan), so the viewport it was made for must not ask
for another."""

_DETAIL_BUDGET = 4
"""A detail query may hold this many times ``max_cells``."""


class VisibilityRaster(VisibilityPlot):
    """Datashader raster plot for a single visibility quantity.

    Parameters
    ----------
    backend : VisibilityReader
        Opened reader (``LocalVisibilityReader`` wrapping an
        ``MSv2Backend`` or ``MSv4Backend``, or a
        ``RemoteReductionContext`` for remote sessions).
    selection : SelectionSpec
        Data selection.
    y_dim : Axis
        Native axis for the raster y dimension (rows).
    x_dim : Axis
        Native axis for the raster x dimension (columns).
    quantity : Axis
        Derived quantity rendered as color (AMPLITUDE, PHASE, etc.).
    polarization : str
        Correlation product label, e.g. ``"XX"``.
    width, height : int
        Canvas dimensions in pixels.
    title : str | None
        Figure title; ``None`` → auto-generated.
    comm_mgr :
        ``CommMgr`` from the active ``BokehAppContext``.
    cmap : list[str] | None
        Color map hex strings.  Defaults to Plasma.
    max_cells : int
        Agg cell budget for ``query_raster`` decimation.
    scaling : str
        Value-to-color transfer function.  One of
        ``colormap_scaling.ALL_SCALINGS``:
        ``"linear"``, ``"log"``, ``"eq_hist"`` (default), ``"sqrt"``,
        ``"square"``, ``"gamma"``, ``"power"``.  ``"eq_hist"``
        (histogram equalization) is the default because linear scaling
        saturates badly on real visibility data — a small high-amplitude
        population dominates the colormap while the populous
        low-amplitude region collapses to a featureless gradient.
    scaling_alpha : float
        Parameter for ``"log"`` and ``"power"`` scalings.
    scaling_gamma : float
        Parameter for ``"gamma"`` scaling.
    """

    def __init__(
        self,
        backend: "VisibilityReader",
        selection: "SelectionSpec",
        y_dim: "Axis",
        x_dim: "Axis",
        quantity: "Axis",
        polarization: str = "XX",
        width: int  = 900,
        height: int = 600,
        title: Optional[str] = None,
        comm_mgr=None,
        cmap: Optional[list] = None,
        max_cells: int = 2_000_000,
        color_mode: str = "global",
        scaling: str = _DEFAULT_SCALING,
        scaling_alpha: float = 10.0,
        scaling_gamma: float = 1.0,
        raster_interpolate: str = "auto",
        probe_debug: bool = False,
        averaging: Optional[str] = None,
        detrend: bool = True,
        stat_time_window="auto",
        stat_chan_window="off",
        baseline_order: Optional[str] = None,
        baseline_combine: Optional[str] = None,
        time_gaps: str = "shown",
        freq_gaps: str = "shown",
        **kwargs,
    ) -> None:
        self._quantity     = quantity
        # HRS H4 (2026-10-07): how THIS raster combines the baselines a
        # cell covers when Baseline is not one of its axes -- "mean" |
        # "max" | "coherent".  Per panel, stamped onto a copy of the
        # selection at query time, exactly like averaging.
        self._baseline_combine = normalize_baseline_combine(baseline_combine)
        # HRS H3/H4 (2026-10-07): how THIS raster orders a displayed
        # Baseline axis -- "number" | "length" -- and the mapping from
        # positions along that axis to baseline numbers that the last
        # render built (None when no Baseline axis is displayed).  See
        # raster_grid.BaselineAxis.
        self._baseline_order = normalize_baseline_order(baseline_order)
        self._bl_axis: Optional[BaselineAxis] = None
        # debug-0003: "shown" (time to scale, gaps blank) or "closed" --
        # the Time axis laid out in positions, one per time cell, a blank
        # one at each break (raster_grid.TimeAxis, built by each render;
        # None when the gaps are shown or Time is not an axis).
        self._time_gaps = normalize_time_gaps(time_gaps)
        self._time_axis: Optional[TimeAxis] = None
        # #36 part 3: the same for a Frequency axis (in Hz, not a channel
        # index): "closed" puts the spectral windows side by side.
        self._freq_gaps = normalize_time_gaps(freq_gaps, "freq_gaps")
        self._freq_axis: Optional[GapAxis] = None
        # Where elapsed-time labels count from: the first cell's centre,
        # which is not the axis range's low end now that the range runs
        # to the cells' edges (None until the first render).
        self._x_origin: Optional[float] = None
        self._y_origin: Optional[float] = None
        # HRS H1 (2026-10): how THIS raster's cells combine the samples
        # they cover -- "vector" | "scalar" (None = DEFAULT_AVERAGING).
        # Per panel, so two rasters can show the same selection averaged
        # differently; stamped onto a copy of the selection at query
        # time (see _render), never onto the shared selection itself.
        self._averaging    = normalize_averaging(averaging)
        # HRS H2 (2026-10): remove a linear phase slope (residual delay /
        # rate) before this raster's Phase RMS / Coherence statistic.
        # Per panel and stamped at query time, exactly like averaging.
        self._detrend      = bool(detrend)
        # HRS H2 slice 2: the windows a Phase RMS / Coherence statistic
        # is taken within (see SelectionSpec.stat_time_window).  Per
        # panel, stamped at query time, like detrend.
        self._stat_time_window = normalize_time_window(stat_time_window)
        self._stat_chan_window = normalize_chan_window(stat_chan_window)
        self._polarization = polarization
        self._cmap         = cmap or _DEFAULT_CMAP
        self._max_cells    = max_cells
        self._color_mode   = color_mode
        self._scaling       = scaling if scaling in _cms.ALL_SCALINGS else _DEFAULT_SCALING
        self._scaling_alpha = scaling_alpha
        self._scaling_gamma = scaling_gamma
        self._scaling_vmin: Optional[float] = None  # manual override; None = auto
        # True while a Z_SCORE raster's threshold cutoff is the automatic,
        # n-aware one (not a value the user typed/dragged). See
        # _apply_zscore_cell_cutoff().
        self._zscore_vmin_auto: bool = False
        self._scaling_vmax: Optional[float] = None  # (see update_scaling, _shade_agg)
        # Per-quantity scaling memory (see scaling_memory.py). _scaling_owner
        # is the quantity the LIVE settings above belong to -- tracked
        # separately from self._quantity because the plotter resets that to
        # None right before update_axes().
        self._scaling_memory = ScalingMemory()
        self._scaling_owner = None
        self._init_scaling_state()

        # Raster-specific state (set by _render)
        self._agg:          Optional["xr.DataArray"] = None
        self._is_decimated: bool                     = False
        # Finer aggregate for the zoomed region of a decimated raster,
        # and whether the image currently shown was drawn from it (the
        # cursor readout follows the image).  See _Detail.
        self._detail:    Optional[_Detail] = None
        self._detail_on: bool              = False

        # Upsample method for Canvas.raster().  "auto" (default) picks
        # "nearest" whenever either axis is upsampling and "linear"
        # otherwise -- see _resample_method for why linear is wrong on
        # a categorical baseline axis and a gapped time axis.  Force
        # "nearest" or "linear" to override; "nearest" unconditionally
        # is defensible for this display class and is the setting to
        # use when comparing against a reference tool that does no
        # interpolation of its own.
        if raster_interpolate not in ("auto", "nearest", "linear"):
            raise ValueError(
                f"raster_interpolate must be 'auto', 'nearest', or "
                f"'linear'; got {raster_interpolate!r}"
            )
        self._raster_interpolate: str = raster_interpolate

        # Log one INFO line per hover with the resolved grid indices,
        # agg shape, and the cell window the backend derived.  Also
        # honours VISPLOT_PROBE_DEBUG so it can be enabled without
        # editing a notebook cell.  Mirrors VisibilityScatter.
        self._probe_debug: bool = bool(probe_debug) or bool(
            os.environ.get("VISPLOT_PROBE_DEBUG")
        )

        # Per-instance uuid for the update_axes message
        self._msg_update_axes = str(uuid4())
        self._msg_color_mode  = str(uuid4())
        self._msg_update_scaling = str(uuid4())

        super().__init__(
            backend   = backend,
            selection = selection,
            y_dim     = y_dim,
            x_dim     = x_dim,
            width     = width,
            height    = height,
            title     = title,
            comm_mgr  = comm_mgr,
            **kwargs,
        )

    # ------------------------------------------------------------------
    # Public API extensions
    # ------------------------------------------------------------------

    @property
    def agg(self) -> Optional["xr.DataArray"]:
        """Cached float64 2D DataArray from the last ``query_raster`` call."""
        return self._agg

    @property
    def averaging(self) -> str:
        """This raster's cell averaging: ``"vector"`` or ``"scalar"``.

        Change it with ``update_axes(averaging=...)``.
        """
        return self._averaging

    @property
    def detrend(self) -> bool:
        """Whether a linear phase slope is removed before this raster's
        Phase RMS / Coherence statistic.

        Change it with ``update_axes(detrend=...)``.
        """
        return self._detrend

    @property
    def stat_time_window(self):
        """Time window of this raster's Phase RMS / Coherence statistic:
        ``"auto"``, ``"off"``, ``"scan"`` or seconds.  Change it with
        ``update_axes(stat_time_window=...)``."""
        return self._stat_time_window

    @property
    def stat_chan_window(self):
        """Channel window of this raster's Phase RMS / Coherence
        statistic: ``"off"`` or a number of channels.  Change it with
        ``update_axes(stat_chan_window=...)``."""
        return self._stat_chan_window

    @property
    def baseline_order(self) -> str:
        """How this raster orders a displayed Baseline axis: ``"number"``
        or ``"length"``.  Change it with ``update_axes(baseline_order=...)``."""
        return self._baseline_order

    @property
    def baseline_combine(self) -> str:
        """How this raster combines several baselines in one cell:
        ``"mean"``, ``"max"`` or ``"coherent"``.  Change it with
        ``update_axes(baseline_combine=...)``."""
        return self._baseline_combine

    @property
    def _antenna_matrix(self) -> bool:
        """Antenna 1 x Antenna 2 (HRS H7): one baseline per cell."""
        return {self._y_dim, self._x_dim} == {Axis.ANTENNA1, Axis.ANTENNA2}

    def _baselines_note(self) -> str:
        """Words for the title when the cells cover several baselines and
        the quantity depends on how they are combined; else ``""``."""
        if Axis.BASELINE in (self._y_dim, self._x_dim) or self._antenna_matrix:
            return ""
        if not combines_baselines(self._quantity, ("baseline_id",),
                                  self._baseline_combine):
            return ""
        if (self._baseline_combine in ("max", "median")
                and self._quantity == Axis.PHASE):
            return _COMBINE_WORDS["mean"]       # no max / median of a direction
        # Amp V Diff / Phase Diff: the mean over everything is what they
        # always were (and coherent is the same thing); only Maximum is
        # worth naming.
        if (self._quantity in DIFF_QUANTITIES
                and self._baseline_combine not in ("max", "median")):
            return ""
        n = self.n_baselines_combined
        if n is not None and n < 2:
            return ""
        return _COMBINE_WORDS[self._baseline_combine]

    @property
    def n_baselines_combined(self) -> Optional[int]:
        """How many baselines each cell of this raster covers, when
        Baseline is not one of its axes (those with data in the current
        selection); ``None`` when Baseline is an axis or it is unknown."""
        if Axis.BASELINE in (self._y_dim, self._x_dim) or self._antenna_matrix:
            return None
        tables = getattr(self, "_identity_tables", None)
        with_data = getattr(tables, "baselines_with_data", None)
        if with_data is not None:
            return len(with_data)
        pairs = getattr(tables, "baseline_antennas", None)
        return len(pairs) if pairs else None

    @property
    def baseline_axis(self) -> Optional[BaselineAxis]:
        """The displayed Baseline axis (positions to baseline numbers), or
        ``None`` when neither axis is Baseline or nothing is drawn yet."""
        return self._bl_axis

    def _query_correlation(self, ticked):
        """The correlations this raster's query reads (2026-10-18): the
        ticked ones, unless the panel shows the parallel hands or a
        product that is not ticked -- the panel's own choice then decides
        (``reader.correlation_for_query``)."""
        from .data.reader import correlation_for_query, is_parallel
        pol = self._polarization
        if pol is None:
            return ticked
        if is_parallel(pol) or (ticked is not None and str(pol) not in ticked):
            return correlation_for_query(pol)
        return ticked

    def update_axes(
        self,
        y_dim: Optional["Axis"]  = None,
        x_dim: Optional["Axis"]  = None,
        quantity: Optional["Axis"] = None,
        polarization: Optional[str] = None,
        title: Optional[str] = None,
        averaging: Optional[str] = None,
        detrend: Optional[bool] = None,
        stat_time_window=None,
        stat_chan_window=None,
        baseline_order: Optional[str] = None,
        baseline_combine: Optional[str] = None,
        time_gaps: Optional[str] = None,
        freq_gaps: Optional[str] = None,
    ) -> None:
        """Change axes, quantity, polarization or averaging and re-render
        in place.

        Extends the base ``update_axes`` with ``quantity``,
        ``polarization`` and ``averaging`` parameters specific to raster
        mode.  ``averaging`` is ``"vector"`` or ``"scalar"``; ``detrend``
        is a bool (Phase RMS / Coherence slope removal); ``None`` leaves
        either as it is.
        """
        changed = False
        if time_gaps is not None:
            tg = normalize_time_gaps(time_gaps)
            if tg != self._time_gaps:
                self._time_gaps = tg;  changed = True
        if freq_gaps is not None:
            fg = normalize_time_gaps(freq_gaps, "freq_gaps")
            if fg != self.freq_gaps:
                self._freq_gaps = fg;  changed = True
        if baseline_combine is not None:
            bc = normalize_baseline_combine(baseline_combine)
            if bc != self._baseline_combine:
                self._baseline_combine = bc;  changed = True
        if baseline_order is not None:
            bo = normalize_baseline_order(baseline_order)
            if bo != self._baseline_order:
                self._baseline_order = bo;  changed = True
        if detrend is not None and bool(detrend) != self._detrend:
            self._detrend = bool(detrend);  changed = True
        # Windows: None leaves the setting alone (so "auto" has to be
        # asked for by name).
        if stat_time_window is not None:
            tw = normalize_time_window(stat_time_window)
            if tw != self._stat_time_window:
                self._stat_time_window = tw;  changed = True
        if stat_chan_window is not None:
            cw = normalize_chan_window(stat_chan_window)
            if cw != self._stat_chan_window:
                self._stat_chan_window = cw;  changed = True
        if averaging is not None:
            averaging = normalize_averaging(averaging)
            if averaging != self._averaging:
                self._averaging = averaging;  changed = True
        if quantity is not None and quantity != self._quantity:
            self._quantity = quantity;  changed = True
            # Scaling settings are per-quantity (Part 6 follow-up): leaving a
            # quantity stores its settings, arriving restores them or applies
            # that quantity's first-visit default (Z-Score: threshold at the
            # n-aware cutoff -- see scaling_memory.py and
            # _apply_zscore_cell_cutoff). Keyed on _scaling_owner, NOT on the
            # previous self._quantity, because VisibilityPlotter._handle_plot
            # sets panel._quantity = None before calling us; logic that looks
            # at the previous quantity silently never fires in the real GUI.
            # Done here, in the same call that just set self._quantity, so the
            # self._render() below can never observe an inconsistent pairing
            # (an earlier design sent a separate comm message and raced it).
            self._switch_scaling_owner(quantity)
        if polarization is not None and polarization != self._polarization:
            self._polarization = polarization;  changed = True

        # A never-yet-rendered (defer_initial_render=True) panel must
        # render on its first update_axes() call regardless of what else
        # changed — see the same guard and rationale in the base class's
        # update_axes(). Without it, activating a deferred panel by
        # calling update_axes() with no args, or with only unrelated
        # kwargs, would silently stay blank.
        if self._agg is None:
            changed = True

        # Delegate y_dim / x_dim / title changes to base; it calls _render
        # and _notify_axes_changed.  If only quantity/polarization changed
        # (or the panel has never rendered) we must trigger those ourselves.
        if y_dim is not None or x_dim is not None or title is not None or changed:
            if y_dim is not None and y_dim != self._y_dim:
                self._y_dim = y_dim
            if x_dim is not None and x_dim != self._x_dim:
                self._x_dim = x_dim
            if title is not None:
                self._title = title
            self._render(self._selection)
            self._notify_axes_changed()

    # ------------------------------------------------------------------
    # VisibilityPlot abstract interface
    # ------------------------------------------------------------------

    def _comm_description(self) -> str:
        return "visibility raster"

    def _effective_title(self) -> str:
        # A long default title goes on two lines (wrap_title); a title
        # the caller supplied is left exactly as given.
        baselines = self._baselines_note()
        # Where the baselines are combined by mean or max and nothing
        # else is reduced (Time x Channel), each baseline contributes
        # one sample per cell, so there is nothing for "vector" or
        # "scalar" to describe: leave it out of the title.
        shown = {self._y_dim, self._x_dim}
        only_baselines = (
            Axis.TIME in shown
            and bool(shown & {Axis.CHANNEL, Axis.FREQUENCY}))
        averaging = self._averaging
        if baselines and only_baselines and self._baseline_combine != "coherent":
            averaging = None
        return self._title or wrap_title(self._titled(_auto_title(
            self._quantity, self._y_info.label, self._x_info.label,
            self._polarization, averaging, self._detrend,
            describe_diff_window(self._stat_time_window)
            if self._quantity in DIFF_QUANTITIES else
            describe_windows(
                self._stat_time_window, self._stat_chan_window,
                time_displayed=Axis.TIME in (self._y_dim, self._x_dim),
                chan_displayed=any(a in (self._y_dim, self._x_dim)
                                   for a in (Axis.CHANNEL, Axis.FREQUENCY))),
            baselines,
        )))

    def set_cmap(self, cmap) -> None:
        """Swap the colormap and re-shade from the cached agg.

        A ``SHADE``-level change (``refresh.py``): the aggregation, the
        extent and the transfer function are all untouched, so this must
        not re-query.
        """
        self._cmap = list(cmap)
        self._reshade()

    def _shade_cmap(self):
        """The ramp the image is shaded with: the panel's colormap, except
        for Phase, which is an angle and gets the cyclic ramp so the
        +/-180 degree wrap is not drawn as an edge (HRS H3).  The
        panel's own colormap is kept and comes back with the next
        quantity."""
        if self._quantity == Axis.PHASE:
            return list(_palettes.cyclic_cmap())
        return self._cmap

    # ------------------------------------------------------------------
    # Where the cells are (raster_grid)
    # ------------------------------------------------------------------

    def _axis_half(self, dim_name: str) -> Optional[float]:
        """Fixed half-width of a cell along *dim_name*, or ``None`` when
        the width comes from the coordinate spacing.  A Baseline axis is
        drawn in whole positions (see ``_place_baselines``).  (A Time
        axis with its gaps closed was too, until #36; it is now to scale
        within each run: ``_axis_runs``.)"""
        # The antenna matrix (HRS H7) is drawn in whole positions too.
        if dim_name in ("baseline_id",) + _ANT_DIMS:
            return BaselineAxis.HALF
        return None

    def _axis_runs(self, dim_name: str):
        """``(starts, ends)`` of the runs of an axis with its gaps closed
        (``GapAxis.run_bounds``), for ``raster_grid.cell_edges``: a cell
        stays inside its run.  ``None`` for any other axis."""
        axis = self._gap_axis(dim_name)
        return axis.run_bounds() if axis is not None else None

    def _gap_axis(self, dim_name: str) -> Optional[GapAxis]:
        """The closed axis (``GapAxis``) of *dim_name* while its gaps are
        closed -- ``time`` or ``frequency`` -- else ``None``."""
        if dim_name == "time":
            return getattr(self, "_time_axis", None)
        if dim_name == "frequency":
            return getattr(self, "_freq_axis", None)
        return None

    def _axis_width(self, agg, dim_name: str):
        """The true cell widths *agg* carries along *dim_name* (one per
        cell; ``raster_grid.cell_edges``, issue #38) -- or ``None``: on an
        axis with a fixed half-width (``_axis_half``), or when the reader
        sent none (a kernel from before #38: drawn as before)."""
        if self._axis_half(dim_name) is not None:
            return None
        return _rg.cell_widths(agg, dim_name)

    def _gap_runs(self, dim: str = "time") -> Optional[list]:
        """The runs of the panel's selection along *dim* (``"time"`` or
        ``"frequency"``), from the reader
        (``axis_runs``: full resolution, so a decimated full view and a
        zoomed detail share one closed axis, #36), or ``None`` if it
        cannot say (a kernel from before #36): the panel's own aggregate
        then decides."""
        sel = getattr(self, "_selection", None)
        fn = getattr(self._backend, "axis_runs", None)
        if sel is None or fn is None:
            return None
        try:
            return fn(sel, dim)
        except Exception:                                 # noqa: BLE001
            log.debug("axis_runs failed", exc_info=True)
            return None

    @property
    def time_gaps(self) -> str:
        return self._time_gaps

    @property
    def freq_gaps(self) -> str:
        """``"shown"`` or ``"closed"``: a Frequency axis (in Hz) with the
        gaps between spectral windows closed (#36)."""
        return getattr(self, "_freq_gaps", "shown")

    def _place_gaps(self, agg, primary: bool = False):
        """``_place_times`` then ``_place_freqs``: every axis with its
        gaps closed, on its closed axis."""
        return self._place_freqs(self._place_times(agg, primary=primary),
                                 primary=primary)

    def _place_freqs(self, agg, primary: bool = False):
        """``_place_times`` for a Frequency axis in Hz (#36 part 3): the
        spectral windows side by side, every gap between them removed.
        Not for a Channel axis (``CHANNEL_AXIS_ATTR``): a channel index
        has no gaps."""
        closed = self.freq_gaps == "closed"
        attrs = getattr(agg, "attrs", None) or {}
        if (agg is None or "frequency" not in getattr(agg, "dims", ())
                or not closed or attrs.get(CHANNEL_AXIS_ATTR) is not None):
            if primary:
                self._freq_axis = None
            return agg
        f = np.asarray(agg.coords["frequency"].values, dtype=np.float64)
        if primary:
            runs = self._gap_runs("frequency")
            if runs:
                self._freq_axis = GapAxis.from_runs(runs)
                if not np.isfinite(self._freq_axis.positions_of(f)).all():
                    runs = None
            if not runs:
                self._freq_axis = GapAxis.build(f, width=_rg.cell_widths(agg, "frequency"))
        axis = getattr(self, "_freq_axis", None)
        if axis is None:
            return agg
        pos = axis.positions_of(f)
        keep = np.flatnonzero(np.isfinite(pos))
        out = agg.isel(frequency=keep)
        out = out.assign_coords(frequency=pos[keep])
        return out.sortby("frequency")

    def _place_times(self, agg, primary: bool = False):
        """With the gaps closed, put *agg*'s ``time`` dimension on the
        closed axis (``raster_grid.GapAxis``), as ``_place_baselines``
        does for baselines.  *primary* is the panel's own aggregate: the
        axis is made then, from the selection's runs (``_gap_runs``), or
        from the aggregate's own cells when the reader cannot say.
        Anything else (a flag overlay, a zoomed detail) is placed on it,
        and its cells outside every run are dropped.  The true widths
        (``time_cell_width``) stay as they are: the closed axis is in
        seconds within a run."""
        closed = getattr(self, "_time_gaps", "shown") == "closed"
        if agg is None or "time" not in getattr(agg, "dims", ()) or not closed:
            if primary:
                self._time_axis = None
            return agg
        t = np.asarray(agg.coords["time"].values, dtype=np.float64)
        if primary:
            runs = self._gap_runs()
            if runs:
                self._time_axis = GapAxis.from_runs(runs)
                # A cell the runs miss (they and the aggregate disagree):
                # fall back on the aggregate's own cells.
                if not np.isfinite(self._time_axis.positions_of(t)).all():
                    runs = None
            if not runs:
                self._time_axis = GapAxis.build(t, width=_rg.cell_widths(agg, "time"))
        axis = self._time_axis
        if axis is None:
            return agg
        pos = axis.positions_of(t)
        keep = np.flatnonzero(np.isfinite(pos))
        out = agg.isel(time=keep)
        out = out.assign_coords(time=pos[keep])
        return out.sortby("time")

    def _place_baselines(self, agg, primary: bool = False):
        """Put *agg*'s baseline dimension, if it has one, in display
        positions.

        The backend returns a Baseline axis labelled with baseline
        numbers: whichever survive the selection, so an arbitrary subset
        with holes.  Here the baselines that have data are laid side by
        side at positions 0, 1, 2 ... in this panel's order (number or
        length) and the dimension's coordinate becomes the position.
        Everything that has to name a baseline afterwards goes back
        through ``self._bl_axis``.

        *primary* is the panel's own aggregate: it decides the mapping.
        Anything else (a flag overlay) is laid out on the mapping already
        decided, so the two cannot differ.
        """
        if agg is None or "baseline_id" not in getattr(agg, "dims", ()):
            if primary:
                self._bl_axis = None
            return agg
        ids = np.asarray(agg.coords["baseline_id"].values)
        if primary:
            tables = getattr(self, "_identity_tables", None)
            names = {}
            for bid, pair in (getattr(tables, "baseline_antennas", None) or {}).items():
                try:
                    names[int(bid)] = f"{pair[0]}&{pair[1]}"
                except Exception:
                    pass
            lengths = getattr(tables, "baseline_lengths", None) or {}
            lengths = {int(k): v for k, v in lengths.items()}
            present = [int(i) for i in ids.tolist()]
            # xarray-ms lays the baseline dimension out as the full
            # antenna-pair grid, observed or not (see
            # IdentityTables.baselines_with_data): leave out the pairs
            # with no rows rather than drawing them as blank columns.
            with_data = getattr(tables, "baselines_with_data", None)
            if with_data is not None:
                have = {int(b) for b in with_data}
                kept = [i for i in present if i in have]
                if kept:
                    present = kept
            self._bl_axis = BaselineAxis.build(
                present, self._baseline_order, lengths, names)
        axis = self._bl_axis
        if axis is None:
            return agg
        pos = axis.positions_of(ids)
        keep = np.flatnonzero(pos >= 0)
        out = agg.isel(baseline_id=keep)
        out = out.assign_coords(baseline_id=pos[keep].astype(np.float64))
        return out.sortby("baseline_id")

    def _grid_extent(self, agg, x_range, y_range):
        """Axis ranges that show every cell of *agg* whole.

        The backend reports the first and last cell *centres* (of the
        undecimated data).  The image is drawn out to the cells' edges,
        so that the first and last rows and columns are not cut in half
        and an axis with a single baseline can be drawn at all.
        """
        out = []
        for dim, (b0, b1) in ((agg.dims[1], x_range), (agg.dims[0], y_range)):
            ext = _rg.extent(agg.coords[dim].values, self._axis_half(dim),
                             self._axis_width(agg, dim), self._axis_runs(dim))
            if ext is None or ext[0] == ext[1]:
                out.append((float(b0), float(b1)))
            elif (dim == "baseline_id" or dim in _ANT_DIMS
                  or self._gap_axis(dim) is not None):
                # In positions: the backend's range (real values) does
                # not apply.
                out.append(ext)
            else:
                out.append((min(ext[0], float(b0)), max(ext[1], float(b1))))
        return out[0], out[1]

    def _drawable(self, agg, x_range, y_range) -> bool:
        return (agg is not None and agg.ndim == 2
                and agg.shape[0] >= 1 and agg.shape[1] >= 1
                and x_range[0] != x_range[1] and y_range[0] != y_range[1])

    def _resample(self, agg, x_range, y_range, width=None, height=None):
        """Draw *agg* into this panel's pixels for a data range.

        Every cell is drawn where its coordinate says it is
        (``raster_grid.resample``): a gap between scans or spectral
        windows is blank, a cell bigger than a pixel is drawn with its
        true value (no interpolation: adjacent baselines are not
        neighbours and a gap is not data), and where several cells share
        a pixel it shows their mean.

        Phase (HRS H1b) is averaged as a direction: the unit vector
        (cos, sin) is drawn and the angle taken afterwards, because the
        arithmetic mean of +179 and -179 degrees is 0, the opposite
        direction.  A pixel whose cells cancel exactly has no direction
        and is left blank.

        Returns a ``DataArray`` over pixel centres, row 0 at the low end
        of *y_range*, as ``datashader.Canvas.raster`` did.
        """
        import xarray as xr
        width = int(self._width if width is None else width)
        height = int(self._height if height is None else height)
        y_name, x_name = agg.dims
        yc = np.asarray(agg.coords[y_name].values, dtype=np.float64)
        xc = np.asarray(agg.coords[x_name].values, dtype=np.float64)
        kw = dict(y_half=self._axis_half(y_name), x_half=self._axis_half(x_name),
                  y_width=self._axis_width(agg, y_name),
                  x_width=self._axis_width(agg, x_name),
                  y_runs=self._axis_runs(y_name), x_runs=self._axis_runs(x_name))

        def draw(values):
            return _rg.resample(values, yc, xc, x_range, y_range,
                                width, height, **kw)

        vals = np.asarray(agg.values, dtype=np.float64)
        if self._quantity == Axis.PHASE:
            rad = np.deg2rad(vals)
            c, s_ = draw(np.cos(rad)), draw(np.sin(rad))
            with np.errstate(invalid="ignore"):
                img = np.rad2deg(np.arctan2(s_, c))
                img = np.where(np.hypot(s_, c) > 1e-9, img, np.nan)
        else:
            img = draw(vals)

        def centres(lo, hi, n):
            e = np.linspace(float(lo), float(hi), n + 1)
            return (e[:-1] + e[1:]) / 2.0

        return xr.DataArray(
            img, dims=[y_name, x_name],
            coords={y_name: centres(y_range[0], y_range[1], height),
                    x_name: centres(x_range[0], x_range[1], width)})

    def _reshade(self) -> None:
        """Re-shade the cached agg at the current viewport.

        ``update_scaling()`` re-shades at whatever range it finds, so
        ``_current_viewport`` has to be honest for a theme or palette
        change to redraw the *zoomed* view rather than snapping back to
        the full extent.  Recording it is why
        ``_do_viewport_rerender`` sets it on both branches.
        """
        if self._agg is None:
            return
        self.update_scaling()      # no-op args: re-shades with current settings

    def set_color_mode(self, mode: str) -> None:
        """Toggle color mode and re-render.

        Parameters
        ----------
        mode : ``"global"`` | ``"local"``
            ``"global"`` — value-domain anchor = full cached agg's value
            range; colors stable on zoom.
            ``"local"`` — value-domain anchor = current viewport crop's
            value range; reveals detail.
        """
        if mode not in ("global", "local"):
            raise ValueError(f"color_mode must be 'global' or 'local', got {mode!r}")
        self._color_mode = mode
        self._render(self._selection)

    # ------------------------------------------------------------------
    # Per-quantity scaling memory (save/restore unit: scaling_memory.py)
    # ------------------------------------------------------------------

    def _current_scaling_settings(self) -> ScalingSettings:
        """The live scaling fields as one settings object."""
        return ScalingSettings(
            scaling=self._scaling, alpha=self._scaling_alpha,
            gamma=self._scaling_gamma, vmin=self._scaling_vmin,
            vmax=self._scaling_vmax,
            auto_cutoff=bool(getattr(self, "_zscore_vmin_auto", False)),
        )

    def _load_scaling_settings(self, s: ScalingSettings) -> None:
        """Make the live fields equal *s* (does not re-render)."""
        self._scaling = s.scaling
        self._scaling_alpha = s.alpha
        self._scaling_gamma = s.gamma
        self._scaling_vmin = s.vmin
        self._scaling_vmax = s.vmax
        self._zscore_vmin_auto = s.auto_cutoff

    def _init_scaling_state(self) -> None:
        """Called from __init__ once the scaling fields exist.  The live
        settings belong to the constructor's quantity.  A panel BORN as
        Z_SCORE (e.g. ``preset="zscore"``) gets Z-Score's first-visit default,
        unless the caller passed an explicit non-default ``scaling=``."""
        self._scaling_owner = self._quantity
        # The constructor's alpha/gamma seed every quantity's first-visit
        # default (NOT the live values, which may have been tuned for another
        # quantity by the time a new one is first visited).
        self._scaling_alpha_default = self._scaling_alpha
        self._scaling_gamma_default = self._scaling_gamma
        # ...and likewise a panel born as PHASE (fixed linear -180..180 for
        # the cyclic colormap), unless the caller also gave a range.
        _special = (self._quantity == Axis.Z_SCORE
                    or (self._quantity == Axis.PHASE
                        and self._scaling_vmin is None
                        and self._scaling_vmax is None))
        if _special and self._scaling == _DEFAULT_SCALING:
            self._load_scaling_settings(default_scaling_settings(
                self._quantity, self._scaling_alpha_default, self._scaling_gamma_default))

    def _switch_scaling_owner(self, new_quantity) -> None:
        """Store the live settings under their current owner, then load
        *new_quantity*'s remembered (or default) settings.  A no-op when the
        owner does not change -- which is also what makes the plotter's
        reset-to-None-then-update_axes(same quantity) pattern harmless."""
        old = getattr(self, "_scaling_owner", None)
        if new_quantity is None or new_quantity == old:
            return
        memory = getattr(self, "_scaling_memory", None)
        if memory is None:
            memory = self._scaling_memory = ScalingMemory()
        if old is not None:
            memory.remember(old.name, self._current_scaling_settings())
        settings = memory.recall(new_quantity.name) or default_scaling_settings(
            new_quantity,
            getattr(self, "_scaling_alpha_default", self._scaling_alpha),
            getattr(self, "_scaling_gamma_default", self._scaling_gamma))
        self._load_scaling_settings(settings)
        self._scaling_owner = new_quantity

    def capture_scaling_state(self) -> dict:
        """JSON-serializable snapshot of this panel's scaling memory,
        including the live settings of the current owner (see
        ``RasterScalingUnit`` for the format)."""
        snapshot = ScalingMemory.from_dict(self._scaling_memory.to_dict())
        owner = getattr(self, "_scaling_owner", None)
        if owner is not None:
            snapshot.remember(owner.name, self._current_scaling_settings())
        return {"owner": owner.name if owner is not None else None,
                "by_quantity": snapshot.to_dict()}

    def apply_scaling_state(self, state: dict) -> None:
        """Restore a snapshot from :meth:`capture_scaling_state`: replace the
        memory table, load the settings for the panel's CURRENT quantity if the
        snapshot has any, and re-shade.  The saved ``owner`` is informational:
        the quantity itself is restored by whichever unit owns the axes."""
        self._scaling_memory = ScalingMemory.from_dict(state.get("by_quantity", {}))
        owner = getattr(self, "_scaling_owner", None)
        saved = self._scaling_memory.recall(owner.name) if owner is not None else None
        if saved is not None:
            self._load_scaling_settings(saved)
        self._reshade_image()

    def _apply_zscore_cell_cutoff(self, agg) -> None:
        """Set the automatic threshold for a Z_SCORE raster from its own
        data (Part 6, 2026-09).

        Each cell shows the MAX Z-Score over ``n`` reduced samples (e.g.
        every channel of a Time x Baseline cell), so a per-sample cutoff
        of 3.5 flags most cells of pure noise once ``n`` is a few
        hundred. The backend records ``n`` on the array
        (``attrs["zscore_n_reduced"]``) and ``zscore_cell_cutoff`` turns
        it into the cutoff that keeps the per-CELL false-alarm rate equal
        to the per-sample one -- see that function for the statistics.

        Only acts while the cutoff is still automatic (set by
        ``update_axes``, or restored by the reset button); a value the
        user typed or dragged is never touched. Silently does nothing
        when the backend supplied no count, leaving the provisional
        per-sample cutoff in place.
        """
        if (agg is None
                or not getattr(self, "_zscore_vmin_auto", False)
                or self._quantity != Axis.Z_SCORE
                or self._scaling != "threshold"):
            return
        n = getattr(agg, "attrs", {}).get("zscore_n_reduced")
        if n is None:
            return
        self._scaling_vmin = zscore_cell_cutoff(n, _ZSCORE_THRESHOLD_VMIN)

    def update_scaling(
        self,
        scaling: Optional[str] = None,
        alpha: Optional[float] = None,
        gamma: Optional[float] = None,
        vmin: Optional[float] = None,
        vmax: Optional[float] = None,
        reset_range: bool = False,
    ) -> None:
        """Change the value-to-color transfer function and re-shade.

        Does NOT re-query the backend — operates on the cached ``agg``
        array, mirroring the fast re-composite pattern used by
        ``VisibilityScatter.set_alpha()``.

        Parameters
        ----------
        scaling : str | None
            One of ``colormap_scaling.ALL_SCALINGS``.  ``None`` keeps the
            current value.
        alpha : float | None
            Parameter for ``"log"`` / ``"power"`` scalings.  ``None``
            keeps the current value.
        gamma : float | None
            Parameter for ``"gamma"`` scaling.  ``None`` keeps the
            current value.
        vmin, vmax : float | None
            Manual value-domain clip range, overriding the automatic
            ``color_mode``-based range (see ``_shade_agg``) once set.
            ``None`` keeps the current value — matching ``alpha``/
            ``gamma``'s convention, this does NOT clear a
            previously-set override on its own; use ``reset_range=True``
            for that (``colormap_controls()``'s reset button). Clips the
            input (rather than setting a Datashader ``span=``) for
            ``"eq_hist"`` scaling — see ``_shade_agg``.
        reset_range : bool
            If ``True``, clears both ``vmin`` and ``vmax`` back to
            ``None`` (automatic ranging resumes), applied before any
            ``vmin``/``vmax`` passed in the same call — in practice
            they're never passed together (the reset button sends only
            ``reset_range``), but this ordering means an explicit
            ``vmin``/``vmax`` would still win if it somehow were.
        """
        if scaling is not None:
            if scaling not in _cms.ALL_SCALINGS:
                raise ValueError(
                    f"scaling must be one of {_cms.ALL_SCALINGS}, got {scaling!r}"
                )
            self._scaling = scaling
            if scaling != "threshold":
                # Left threshold scaling: whatever cutoff was in effect is
                # no longer the automatic Z-Score one.
                self._zscore_vmin_auto = False
        if alpha is not None:
            self._scaling_alpha = alpha
        if gamma is not None:
            self._scaling_gamma = gamma
        if reset_range:
            self._scaling_vmin = None
            self._scaling_vmax = None
            # Reset means "back to automatic" -- for a Z_SCORE threshold
            # view that is the n-aware cutoff, not an unset (array-minimum)
            # one.
            if self._quantity == Axis.Z_SCORE and self._scaling == "threshold":
                self._scaling_vmin = _ZSCORE_THRESHOLD_VMIN
                self._zscore_vmin_auto = True
                self._apply_zscore_cell_cutoff(self._agg)
        if vmin is not None:
            self._scaling_vmin = vmin
            # An explicit cutoff is the user's own; stop overriding it.
            self._zscore_vmin_auto = False
        if vmax is not None:
            self._scaling_vmax = vmax

        self._reshade_image()

    def _reshade_image(self) -> None:
        """Re-shade the cached aggregation with the live scaling and push the
        image.  No backend query.  A no-op before anything has rendered (the
        new settings then take effect on the next ``_render``)."""
        if self._agg is None:
            return

        # At the viewport on screen (issue #48): the full extent here
        # replaced a zoomed panel's image with the whole raster.
        if self._current_viewport is not None:
            vx0, vx1, vy0, vy1 = self._current_viewport
            xr, yr = (vx0, vx1), (vy0, vy1)
        else:
            xr, yr = self._x_range, self._y_range
        img32 = self._shade_viewport(xr, yr)
        new_data = {
            "image": [img32],
            "x":     [xr[0]],
            "y":     [yr[0]],
            "dw":    [xr[1] - xr[0]],
            "dh":    [yr[1] - yr[0]],
        }
        if self._image_source is None:
            self._image_source = ColumnDataSource(data=new_data)
        else:
            self._image_source.data = new_data
        self._update_state_source()

    def histogram(self, bins: int = 254) -> tuple[np.ndarray, np.ndarray]:
        """Return ``(counts, bin_edges)`` for the current ``agg`` values.

        Used by ``colormap_controls()`` for an eventual histogram display
        alongside the scaling controls.  Returns empty arrays if nothing
        has been rendered yet.
        """
        if self._agg is None:
            return np.array([]), np.array([])
        finite = self._agg.values[np.isfinite(self._agg.values)]
        if finite.size == 0:
            return np.array([]), np.array([])
        # float64: see colormap_scaling.equalize_histogram.
        finite = finite.astype(np.float64)
        counts, edges = np.histogram(finite, bins=bins)
        return counts, edges

    def colormap_state(self) -> dict:
        """What the color-scaling controls should show now: this
        raster's histogram and scaling settings (``colormap_sync``).
        Sent with every Plot response and live scaling reply, so the
        controls follow the picture rather than what was drawn when the
        sidebar was built."""
        counts, edges = self.histogram()
        return _csync.colormap_state(
            counts, edges, scaling=self._scaling,
            alpha=self._scaling_alpha, gamma=self._scaling_gamma,
            vmin=self._scaling_vmin, vmax=self._scaling_vmax)

    def colormap_controls(self):
        """Return a Bokeh widget column for scaling / range controls.

        ``VisibilityPlotter``'s sidebar embeds this directly — see Phase 0
        CM-4 in the implementation plan.

        Every control is wired via ``CustomJS``/``js_on_change``/
        ``js_on_event`` calling ``comm.send(self._msg_update_scaling,
        ...)`` directly — the same pattern already used for hover/probe
        and pan-zoom rerender in ``VisibilityPlot._add_comm_hover``/
        ``_add_rerender_trigger``. This function used to wire the
        dropdown and alpha/gamma inputs via plain Bokeh
        ``widget.on_change()`` Python callbacks, which never fire
        without a Bokeh server (this deployment has none — see the
        testing handoff's core architectural constraint); min/max had
        no wiring attempted at all. Fixed here for all five controls.

        Layout, in order:
            - Scaling dropdown (linear, log, eq_hist, sqrt, square,
              gamma, power)
            - Equation label (``Div``, updates with scaling choice —
              client-side only, no round-trip, via a small static
              scaling->equation-string map passed in as CustomJS args)
            - Alpha numeric input (visible for log / power)
            - Gamma numeric input (visible for gamma)
            - Histogram of the current cached agg's values (via
              ``histogram()``), with a draggable ``EditSpan`` pair
              marking the min/max clip range, modeled on ``iclean``'s
              ``colormap_adjust()`` (``_cube.py``) — see that
              function's own docstring in this codebase's history for
              the reference design. Dragging fires a comm round-trip
              only on release (via the EditSpan ``dragging`` property,
              not the ``location`` change itself), not continuously, so
              dragging doesn't flood the comm channel; intermediate
              drag positions update only the paired numeric field,
              client-side.
            - Min / max numeric range inputs, kept in sync with the
              spans in both directions: dragging a span updates its
              paired field's displayed value; submitting a field moves
              its paired span. Either one submits the same
              ``vmin``/``vmax`` update.

        By design (per team decision), the histogram is built fresh
        each time this function is called and is NOT kept live during
        pan/zoom — it reflects ``self._agg``, the full cached
        aggregation, which itself only changes on a real re-query (a
        Plot/Reload press), not a viewport crop. Rebuilding it on every
        such press is a separate integration piece in
        ``VisibilityPlotter``'s Plot-button flow (``_handle_plot()`` /
        ``doPlot()``), not implemented here — see conversation history;
        this function always reflects whatever ``self._agg`` holds at
        the moment it's called.

        Text inputs fire on ``ValueSubmit`` (Enter / blur), not on
        every keystroke, to avoid a comm round-trip per character.

        The widget construction itself (Bokeh `Select`, `TextInput`,
        `Div`, and the `column`/`row` layout) is implemented inline here
        rather than factored further, since both display classes need an
        essentially identical control set and any divergence is better
        caught early than abstracted prematurely.
        """
        from bokeh.layouts import column, row
        from bokeh.models import Select, TextInput, Div, CustomJS, Button, BuiltinIcon, InlineStyleSheet, Spacer
        from bokeh.plotting import figure
        from bokeh.events import ValueSubmit
        from cubevis.bokeh.models._edit_span import EditSpan

        equation = Div(text=_cms.scaling_equation_label(self._scaling))
        scaling_select = Select(
            title="Color scaling",
            value=self._scaling,
            options=list(_cms.ALL_SCALINGS),
        )
        alpha_input = TextInput(
            title="alpha", value=str(self._scaling_alpha),
            visible=self._scaling in ("log", "power"),
        )
        gamma_input = TextInput(
            title="gamma", value=str(self._scaling_gamma),
            visible=self._scaling == "gamma",
        )

        # --- Histogram + draggable min/max span pair ------------------
        counts, edges = self.histogram()
        if counts.size == 0:
            # Nothing rendered yet -- placeholder range so the figure
            # and spans aren't degenerate; real data appears once
            # colormap_controls() is next called after a render.
            edges = np.array([0.0, 1.0])
            counts = np.array([0])
        hist_lo, hist_hi = float(edges[0]), float(edges[-1])
        min_loc = self._scaling_vmin if self._scaling_vmin is not None else hist_lo
        max_loc = self._scaling_vmax if self._scaling_vmax is not None else hist_hi

        hist_source = ColumnDataSource(data={
            "left":   edges[:-1],
            "right":  edges[1:],
            "top":    counts,
            "bottom": np.zeros_like(counts),
        })
        hist_fig = figure(
            height=100, width=260,
            # REVERTED: previously tried toolbar_location="right",
            # tools="pan,wheel_zoom,reset" here as a hypothesis for the
            # multi-click drag issue (modeled on iclean's histogram,
            # which has a full toolbar). Live testing showed this made
            # it WORSE (2 clicks -> 3), so reverted back to no toolbar.
            # The actual root cause turned out to be unrelated -- see
            # the EditSpan `dragging` property fix (edit_span.ts,
            # _edit_span.py) and its wiring below.
            toolbar_location=None, tools="",
            y_axis_label=None,
        )
        hist_fig.quad(
            left="left", right="right", top="top", bottom="bottom",
            source=hist_source, fill_color="#89b4fa", line_color=None,
            fill_alpha=0.8,
        )
        hist_fig.yaxis.visible = False
        hist_fig.ygrid.visible = False
        # Dim background so the (usually white-by-default) histogram
        # doesn't glare against the app's dark theme, while staying
        # light enough that the blue bars stay legible against it.
        # Reuses the border_fill_color tone already established for the
        # main panel figures elsewhere (VisibilityPlotter, dark-mode
        # construction-time styling) for palette consistency. This is
        # just the initial (dark-mode-default) value, matching how the
        # main figures are styled dark by default without waiting for
        # the user to press the dark/light toggle -- VisibilityPlotter.
        # _style_cmap_column() collects this figure (and the reset
        # button below) so the toggle's dedicated cmap_figs/cmap_icons
        # JS block can re-color them on demand, using a deliberately
        # dimmer light-mode background than the main panels' stark
        # white for the same "keep the distribution legible" reason.
        hist_fig.background_fill_color = "#1e1e2e"
        hist_fig.border_fill_color     = "#1e1e2e"
        hist_fig.xaxis.axis_line_color        = "#45475a"
        hist_fig.xaxis.major_tick_line_color  = "#45475a"
        hist_fig.xaxis.minor_tick_line_color  = "#45475a"
        hist_fig.xaxis.major_label_text_color = "#cdd6f4"
        hist_fig.xgrid.grid_line_color        = "#45475a"
        hist_fig.xgrid.grid_line_alpha        = 0.3
        hist_fig.outline_line_color           = "#45475a"

        # line_width also sets the pan hit-test tolerance in Bokeh's
        # own SpanView (tolerance = max(2.5px, line_width/2)) -- tried
        # widening this to 8 (4px tolerance) as an experiment, per
        # earlier conversation history. Confirmed (live testing, then
        # explained by reading ui_events.ts's actual pan dispatch
        # algorithm) that this was the wrong direction: Bokeh's
        # UIEventBus.hit_test_renderers() collects EVERY renderer whose
        # interactive_hit() succeeds at the click point, and __trigger()
        # hands the gesture to the FIRST candidate (in reversed
        # add-order, i.e. most-recently-added first) whose
        # on_pan_start() succeeds -- there is no distance comparison at
        # all. Since max_span is added after min_span, it always wins
        # any tie when both spans' tolerance zones overlap at the click
        # point, regardless of which one is actually closer. Widening
        # line_width only makes that overlap MORE likely. Reverted to 2
        # (floored to the fixed 2.5px tolerance either way) -- see the
        # `sibling`-aware interactive_hit override in edit_span.ts for
        # the actual fix attempt.
        min_span = EditSpan(
            location=min_loc, dimension="height", editable=True,
            line_color="#f38ba8", line_dash="dashed", line_width=2,
        )
        max_span = EditSpan(
            location=max_loc, dimension="height", editable=True,
            line_color="#f38ba8", line_dash="dashed", line_width=2,
        )
        hist_fig.add_layout(min_span)
        hist_fig.add_layout(max_span)
        # See edit_span.ts's interactive_hit override / EditSpan.sibling
        # in _edit_span.py for the full rationale: without this,
        # whichever span is added last (max_span here) always wins any
        # click that falls within both spans' overlapping hit-test
        # tolerance zones, regardless of which one is actually closer.
        min_span.sibling = max_span
        max_span.sibling = min_span

        # Narrower than Bokeh's stretch-to-fill default -- these hold a
        # handful of digits, not a sentence.
        min_input = TextInput(title="min", value=f"{min_loc:.6g}", width=110)
        max_input = TextInput(title="max", value=f"{max_loc:.6g}", width=110)
        # Icon-only button using Bokeh's own built-in "reset" icon (the
        # same one the toolbar's ResetTool uses). Colors are NOT set
        # here beyond this initial dark-mode default -- VisibilityPlotter
        # ._style_cmap_column() PREPENDS a shared, toggle-managed
        # stylesheet ahead of this one (see that method's docstring),
        # so only non-color properties (padding) belong in this
        # button's own stylesheet, or they'd permanently override the
        # toggle's colors regardless of light/dark state.
        reset_button = Button(
            icon=BuiltinIcon(icon_name="reset", size="1.1em", color="#cdd6f4"),
            label="", width=36, height=36, button_type="default",
            stylesheets=[InlineStyleSheet(css="""
                :host(.bk-btn), .bk-btn {
                    padding: 2px;
                }
            """)],
        )
        # align="end" alone bottom-aligns the row's children, but the
        # button (no label above it) is intrinsically shorter than a
        # TextInput (title label + box), so bottom-aligning still
        # leaves the button's TOP sitting higher than the input boxes'
        # tops -- reads as "too high" even though the bottoms match.
        # A spacer approximating the label row's height fixes this by
        # giving the button the same total height budget. 19px is a
        # rough estimate of Bokeh's default TextInput title height +
        # margin; may need a pixel or two of adjustment once actually
        # rendered.
        reset_button_col = column(Spacer(height=19), reset_button)

        # Threshold uses only the lower cutoff (2026-11-18): one line
        # and one field, titled "cutoff" -- see colormap_sync.
        if self._scaling == "threshold":
            max_span.visible = False
            max_input.visible = False
            min_input.title = "cutoff"

        controls = column(
            scaling_select,
            equation,
            row(alpha_input, gamma_input),
            hist_fig,
            row(reset_button_col, min_input, max_input),
        )

        # Sync source (colormap_sync, 2026-11-18): the Plot response and
        # the live scaling replies write this raster's colormap_state()
        # here, and every control above follows.
        cmap_sync = _csync.sync_source()
        self._cmap_sync = [cmap_sync]
        cmap_sync.js_on_change("data", CustomJS(
            args={"hist_source": hist_source, "min_span": min_span,
                  "max_span": max_span, "min_input": min_input,
                  "max_input": max_input, "scaling_select": scaling_select,
                  "alpha_input": alpha_input, "gamma_input": gamma_input,
                  "equation": equation,
                  "equations": {k: _cms.scaling_equation_label(k)
                                for k in _cms.ALL_SCALINGS}},
            code=_csync.APPLY_JS))

        if self._comm is None:
            # No comm channel (e.g. static/offline construction) --
            # controls render but are inert, matching the rest of
            # VisibilityPlot's convention of gating comm-only wiring
            # behind `self._comm is not None` (see _add_rerender_trigger
            # and friends).
            return controls

        comm                = self._comm
        image_source        = self._image_source
        colorbar_div        = self._colorbar_content
        msg_update_scaling  = self._msg_update_scaling
        equations           = {s: _cms.scaling_equation_label(s) for s in _cms.ALL_SCALINGS}

        # Shared response handler: apply the returned image to
        # image_source, mirroring _add_rerender_trigger's callback body
        # exactly so both the pan/zoom path and this one keep the image
        # in sync the same way. Logs the response, matching doPlot()'s
        # own left-in diagnostic-logging convention (see testing
        # handoff) -- added specifically to make it possible to tell,
        # from the console, whether a min/max update actually reached
        # the server and came back with a changed image, or failed
        # silently somewhere, without more guessing from this end.
        _apply_image_js = """
    console.log('[visplot colormap] update_scaling response:', resp);
    if (!resp || resp.status !== 'ok') {
        console.warn('[visplot colormap] update_scaling failed or no response:', resp);
        return;
    }
    if (resp.image != null) {
        image_source.data['image'] = [resp.image];
        image_source.data['x']     = [resp.x0];
        image_source.data['y']     = [resp.y0];
        image_source.data['dw']    = [resp.x1 - resp.x0];
        image_source.data['dh']    = [resp.y1 - resp.y0];
        image_source.change.emit();
        // Permanent info block's colorbar (info_panel.py): assigning
        // .text is what makes the block re-derive its visibility.
        if (resp.colorbar_html != null && colorbar_div) {
            colorbar_div.text = resp.colorbar_html;
        }
    } else {
        console.warn('[visplot colormap] response had no image:', resp);
    }
""" + _csync.APPLY_REPLY_JS

        scaling_js = CustomJS(
            args={
                "comm": comm, "image_source": image_source, "colorbar_div": colorbar_div,
                "equation": equation, "alpha_input": alpha_input,
                "gamma_input": gamma_input, "equations": equations,
                "cmap_sync": cmap_sync, "min_span": min_span,
                "max_span": max_span, "min_input": min_input,
                "max_input": max_input,
            },
            code=f"""
const s = cb_obj.value;
alpha_input.visible = (s === 'log' || s === 'power');
gamma_input.visible = (s === 'gamma');
equation.text = equations[s] || s;
{_csync.THRESHOLD_JS}
// Set by the plotter when it only shows a scaling that Plot applies
// (a drill-down from the grid, gridplot G3), and by colormap_sync when a
// reply only shows the display's own scaling: nothing to send.
{_csync.QUIET_GUARD_JS}
if (window.__cvQuietScaling) return;
console.log('[visplot colormap] sending:', {{scaling: s}});
{_CV_SET_BUSY_JS}
// Busy until the reply lands (2026-11-18): live scaling changes
// used to show no busy state, inviting more changes mid-flight.
window.__cvSetBusy(true);
comm.send('{msg_update_scaling}', {{scaling: s}}, function(resp) {{
window.__cvSetBusy(false);
{_apply_image_js}
}});
""",
        )
        scaling_select.js_on_change("value", scaling_js)

        def _numeric_submit_js(field_key: str) -> "CustomJS":
            """CustomJS for a TextInput whose ValueSubmit sends one
            numeric field (alpha/gamma) to update_scaling.
            Non-numeric input is silently ignored (matches the old
            Python callbacks' try/except ValueError: pass behaviour)."""
            return CustomJS(
                args={"comm": comm, "image_source": image_source, "colorbar_div": colorbar_div,
                      "cmap_sync": cmap_sync},
                code=f"""
const v = parseFloat(cb_obj.value);
if (isNaN(v)) return;
console.log('[visplot colormap] sending:', {{{field_key}: v}});
{_CV_SET_BUSY_JS}
// Busy until the reply lands (2026-11-18): live scaling changes
// used to show no busy state, inviting more changes mid-flight.
window.__cvSetBusy(true);
comm.send('{msg_update_scaling}', {{{field_key}: v}}, function(resp) {{
window.__cvSetBusy(false);
{_apply_image_js}
}});
""",
            )

        alpha_input.js_on_event(ValueSubmit, _numeric_submit_js("alpha"))
        gamma_input.js_on_event(ValueSubmit, _numeric_submit_js("gamma"))

        # --- min/max <-> span bidirectional wiring ---------------------
        def _span_drag_visual_js(paired_input) -> "CustomJS":
            """Span 'location' change (fires continuously during drag):
            update the paired numeric field's displayed value only.
            No comm round-trip here -- see _span_release_js below.

            Guards against cb_obj.location being null/undefined: a
            "dead" first pan gesture (mousedown+release with no actual
            movement) still fires this callback but with location not
            yet set, and `undefined.toFixed()` throws uncaught -- see
            conversation history for the console-log evidence that
            diagnosed this."""
            return CustomJS(
                args={"paired_input": paired_input},
                code="""
if (cb_obj.location == null || isNaN(cb_obj.location)) return;
paired_input.value = String(parseFloat(Number(cb_obj.location).toPrecision(6)));
""",
            )

        def _span_release_js(field_key: str, paired_input) -> "CustomJS":
            """Span 'dragging' property change (fires on both drag-start,
            dragging=True, and drag-end, dragging=False) -- acts only on
            the latter.

            Replaces a former LODEnd-based approach: LODEnd is a
            documented Plot-scoped event (bokeh.events.LODEnd ->
            PlotEvent) and never dispatched to any js_on_event listener
            when triggered from a non-Plot origin (this Span), confirmed
            by two rounds of live console output with zero LOD-related
            entries at all, whether listened for on the span or on the
            containing figure. `dragging` is a genuine EditSpan property
            (added to edit_span.ts/_edit_span.py) using the same
            property-change dispatch already proven reliable for
            `location` above."""
            return CustomJS(
                args={"comm": comm, "image_source": image_source, "colorbar_div": colorbar_div,
                      "paired_input": paired_input, "cmap_sync": cmap_sync},
                code=f"""
if (cb_obj.dragging) return;  // only act when the drag just ENDED
const v = cb_obj.location;
if (v == null || isNaN(v)) return;
paired_input.value = String(parseFloat(Number(v).toPrecision(6)));
console.log('[visplot colormap] sending (span release):', {{{field_key}: v}});
{_CV_SET_BUSY_JS}
// Busy until the reply lands (2026-11-18): live scaling changes
// used to show no busy state, inviting more changes mid-flight.
window.__cvSetBusy(true);
comm.send('{msg_update_scaling}', {{{field_key}: v}}, function(resp) {{
window.__cvSetBusy(false);
{_apply_image_js}
}});
""",
            )

        def _range_submit_js(field_key: str, paired_span) -> "CustomJS":
            """Numeric field ValueSubmit: move the paired span visually,
            then send the same update_scaling round-trip as dragging.
            Unaffected by the LODEnd/dragging issue above -- ValueSubmit
            is a standard widget event, already confirmed reachable."""
            return CustomJS(
                args={"comm": comm, "image_source": image_source, "colorbar_div": colorbar_div,
                      "paired_span": paired_span, "cmap_sync": cmap_sync},
                code=f"""
const v = parseFloat(cb_obj.value);
if (isNaN(v)) return;
paired_span.location = v;
console.log('[visplot colormap] sending (field submit):', {{{field_key}: v}});
{_CV_SET_BUSY_JS}
// Busy until the reply lands (2026-11-18): live scaling changes
// used to show no busy state, inviting more changes mid-flight.
window.__cvSetBusy(true);
comm.send('{msg_update_scaling}', {{{field_key}: v}}, function(resp) {{
window.__cvSetBusy(false);
{_apply_image_js}
}});
""",
            )

        min_span.js_on_change("location", _span_drag_visual_js(min_input))
        max_span.js_on_change("location", _span_drag_visual_js(max_input))
        min_span.js_on_change("dragging", _span_release_js("vmin", min_input))
        max_span.js_on_change("dragging", _span_release_js("vmax", max_input))
        min_input.js_on_event(ValueSubmit, _range_submit_js("vmin", min_span))
        max_input.js_on_event(ValueSubmit, _range_submit_js("vmax", max_span))

        # Reset: move both spans/fields back to the histogram's own
        # edges, client-side, and tell the server to clear the override
        # entirely (self._scaling_vmin/_vmax back to None, not just set
        # to the full range -- see update_scaling(reset_range=)) so
        # subsequent auto (global/local) ranging resumes.
        reset_js = CustomJS(
            args={"comm": comm, "image_source": image_source, "colorbar_div": colorbar_div,
                  "min_span": min_span, "max_span": max_span,
                  "min_input": min_input, "max_input": max_input,
                  "hist_source": hist_source, "cmap_sync": cmap_sync},
            code=f"""
{_csync.RESET_EDGES_JS}
console.log('[visplot colormap] sending (reset):', {{reset_range: true}});
{_CV_SET_BUSY_JS}
// Busy until the reply lands (2026-11-18): live scaling changes
// used to show no busy state, inviting more changes mid-flight.
window.__cvSetBusy(true);
comm.send('{msg_update_scaling}', {{reset_range: true}}, function(resp) {{
window.__cvSetBusy(false);
{_apply_image_js}
}});
""",
        )
        reset_button.js_on_click(reset_js)

        return controls

    def _panel_spec(self) -> PanelSpec:
        """Describe this raster: one color band, the quantity.

        ``status`` is ``"empty"`` whenever ``_render()`` took its
        degenerate branch — a deferred panel, a sub-2-cell agg, an
        all-NaN agg, or a zero-width range.  The browser ignores it (the
        blank image already says as much next to a live sidebar), but an
        exported PNG has no sidebar, so the compositor needs to know to
        draw a framed cell with a note instead of a black rectangle.
        """
        agg = self._agg
        # Grid resolution "at full extent": what the 1:1 zoom and the
        # export's cell size divide the range by.  On an axis with gaps
        # that is NOT the number of cells -- 410 integrations of 6 s
        # spread over 94 minutes would give 13.8 s per "cell" -- so it
        # is the number of typical cells the range would hold.
        n_x = n_y = 1
        if agg is not None and agg.ndim == 2:
            n_y, n_x = agg.shape
            for which, dim, rng_ in (("x", agg.dims[1], self._x_range),
                                     ("y", agg.dims[0], self._y_range)):
                lo, hi = _rg.cell_edges(agg.coords[dim].values,
                                        self._axis_half(dim),
                                        self._axis_width(agg, dim),
                                        self._axis_runs(dim))
                w = np.median(hi - lo) if lo.size else 0.0
                if w > 0 and rng_[1] > rng_[0]:
                    n = max(1, int(round((rng_[1] - rng_[0]) / w)))
                    if which == "x":
                        n_x = n
                    else:
                        n_y = n
        x_is_time, y_is_time = self._axis_flags()

        band = ColorBand(
            label         = self._quantity.label,
            cmap          = tuple(self._shade_cmap()),
            scaling       = self._scaling,
            scaling_alpha = self._scaling_alpha,
            scaling_gamma = self._scaling_gamma,
            vmin          = self._scaling_vmin,
            vmax          = self._scaling_vmax,
            alpha         = 1.0,
            visible       = True,
        )

        # Read what _render() recorded rather than re-deriving it: the
        # two would drift, and only _render() can tell `defer` apart from
        # a genuinely empty selection.
        reason = getattr(self, "_degenerate_reason", None)
        if agg is None and reason is None:
            reason = "not rendered yet"
        status, note = ("empty", reason) if reason else ("ok", None)

        # A Baseline axis is drawn in positions; its ticks read the
        # baseline number, or the length when ordered by length.
        x_is_bl = y_is_bl = False
        bl_ticks = None
        if agg is not None and agg.ndim == 2 and self._bl_axis is not None:
            y_is_bl = agg.dims[0] == "baseline_id"
            x_is_bl = agg.dims[1] == "baseline_id"
            if x_is_bl or y_is_bl:
                bl_ticks = self._bl_axis.tick_labels()
        bl_suffix = (" (by length)" if self._bl_axis is not None
                     and self._bl_axis.order == "length" else "")

        # A Time axis with its gaps closed is in closed coordinates: its
        # ticks read the real time there (UTC or elapsed, as the time
        # labels say), a blank nothing -- the tick formatter converts
        # through the runs (tick_format.GAP_AXIS_JS, #36).
        x_truns = y_truns = None
        if agg is not None and agg.ndim == 2:
            xa, ya = self._gap_axis(agg.dims[1]), self._gap_axis(agg.dims[0])
            x_truns = xa.state() if xa is not None else None
            y_truns = ya.state() if ya is not None else None

        # The antenna matrix (HRS H7): its positions are named by the
        # labels the backend attached.
        if agg is not None and agg.ndim == 2 and set(agg.dims) <= set(_ANT_DIMS):
            from .data._antenna_matrix import labels_of
            ant = labels_of(agg)
            if ant:
                bl_ticks = tuple(ant)
                x_is_bl = y_is_bl = True
                bl_suffix = ""

        return PanelSpec(
            kind       = "raster",
            title      = self._effective_title(),
            x_label    = _gaps_closed(self.x_label, x_truns) + (bl_suffix if x_is_bl else ""),
            y_label    = _gaps_closed(self.y_label, y_truns) + (bl_suffix if y_is_bl else ""),
            x_range    = (float(self._x_range[0]), float(self._x_range[1])),
            y_range    = (float(self._y_range[0]), float(self._y_range[1])),
            x_is_time  = x_is_time,
            y_is_time  = y_is_time,
            agg_n_x    = n_x,
            agg_n_y    = n_y,
            color_mode = self._color_mode,
            bands      = (band,),
            status     = status,
            note       = note,
            theme      = self._theme_hint(),
            x_unit     = self._x_info.unit,
            y_unit     = self._y_info.unit,
            x_origin   = self._x_origin,
            y_origin   = self._y_origin,
            x_ticks    = bl_ticks if x_is_bl else None,
            y_ticks    = bl_ticks if y_is_bl else None,
            x_runs     = x_truns,
            y_runs     = y_truns,
            time_labels = self._time_labels,
        )

    def _bands_with_mappings(self, spec, viewport=None):
        """One mapping, from the same reference _shade_agg would use.

        ``color_mode`` decides the reference exactly as in ``_shade_agg``:
        ``"global"`` anchors to ``self._agg`` (the full cached
        aggregation) so colors stay put under zoom; ``"local"`` anchors
        to the viewport crop.  A manual ``vmin``/``vmax`` override wins
        over both, again matching the shade.
        """
        from dataclasses import replace
        from ..gridplot.colormap_scaling import ScalarMapping

        if self._agg is None or not spec.bands:
            return spec.bands
        crop = self._crop_agg(viewport) if viewport is not None else self._agg
        values = np.asarray((crop if crop is not None else self._agg).values)
        shared = self._shared_reference
        reference = (shared if shared is not None and shared.size
                     else np.asarray(self._agg.values)
                     if self._color_mode == "global" else None)
        m = ScalarMapping.from_values(
            values, self._scaling,
            reference     = reference,
            alpha         = self._scaling_alpha,
            gamma         = self._scaling_gamma,
            vmin          = self._scaling_vmin,
            vmax          = self._scaling_vmax,
        )
        return (replace(spec.bands[0], kind="value", mapping=m),)

    def _crop_agg(self, viewport):
        """Cached agg cropped to *viewport*, or ``None`` if not possible."""
        try:
            x0, x1, y0, y1 = viewport
            dy, dx = self._agg.dims
            return self._agg.sel({dx: slice(min(x0, x1), max(x0, x1)),
                                  dy: slice(min(y0, y1), max(y0, y1))})
        except Exception as exc:
            log.debug("_crop_agg failed, using full agg: %s", exc)
            return None

    _QUERY_PATH = "raster"

    _shared_reference: "Optional[np.ndarray]" = None
    """Values this panel's colors are scaled against with others', or
    ``None`` (its own).  Set by a grid (``VisGridSource``) whose cells
    share a color range: the range, and for ``eq_hist`` the curve, come
    from it -- a common scale needs common normalisation, not only a
    common vmin/vmax.  A manual vmin/vmax still wins."""

    _degenerate_reason: "Optional[str]" = None
    """Why the last render produced a blank image, or ``None``.

    Set by ``_render()`` and read by ``_panel_spec()``, so the export's
    empty-cell note says which condition tripped.  See the branch in
    ``_render`` for why a boolean was not enough.
    """

    _current_viewport: "Optional[tuple[float, float, float, float]]" = None
    """Sub-range currently displayed, or ``None`` for the full extent.

    Mirrors ``VisibilityScatter._current_viewport``.  The raster tracked
    the viewport only in the browser, so Python believed it was always
    showing the full extent -- harmless while every consumer passed a
    viewport explicitly, but it meant a palette re-shade snapped a
    zoomed panel back to full range.  The two classes now agree.
    """

    def _shade_for_export(self, viewport=None) -> Optional[np.ndarray]:
        """Re-shade from the cached agg at *viewport*; no backend query."""
        if self._agg is None:
            return None
        if viewport is None:
            if self._current_viewport is not None:
                vx0, vx1, vy0, vy1 = self._current_viewport
                return self._shade_viewport((vx0, vx1), (vy0, vy1))
            xr, yr = self._x_range, self._y_range
        else:
            x0, x1, y0, y1 = viewport
            xr, yr = (x0, x1), (y0, y1)
        return self._shade_viewport(xr, yr)

    def _build_glyphs(self) -> None:
        """Add the single image_rgba glyph for the raster."""
        self._fig.image_rgba(
            source = self._image_source,
            image  = "image",
            x = "x", y = "y", dw = "dw", dh = "dh",
        )

    def _render(
        self,
        selection: "SelectionSpec",
        max_cells: Optional[int] = None,
        defer: bool = False,
    ) -> None:
        """Run query_raster → shade → update _image_source.

        Parameters
        ----------
        defer : bool
            If ``True``, skip the backend query entirely and populate a
            blank placeholder image with sane (non-degenerate) axis
            ranges, reusing the existing degenerate-agg fallback path
            below rather than a new code path. Used to construct a panel
            object — e.g. a slot's inactive kind — without paying its
            query/render cost until it actually becomes active; see
            decision 11 in the grid/iteration design notes.
            ``self._agg`` is left ``None`` (an already-handled state
            elsewhere — see ``_shade_viewport``'s own ``agg is None``
            check), so a later real ``_render()`` call is not mistaken
            for a redundant one.
        """
        # Re-resolve axis labels before anything reads them: this is the
        # one place that knows both the current axes and the current
        # selection, and every axis- or selection-changing path funnels
        # through it.  Resolving here rather than in _panel_spec()
        # matters -- the backend counts partitions to decide whether
        # Axis.CHANNEL is unique, and _panel_spec() runs on every push.
        self._refresh_axis_info(selection)
        self._flag_stale = False
        # New data covers the full extent again; mirrors scatter.
        self._current_viewport = None
        t0     = time.perf_counter()
        budget = max_cells if max_cells is not None else self._max_cells

        if defer:
            agg, x_range, y_range, is_decimated = None, (0.0, 1.0), (0.0, 1.0), False
        else:
            agg, x_range, y_range, is_decimated = self._backend.query_raster(
                y_dim        = self._y_dim,
                x_dim        = self._x_dim,
                quantity     = self._quantity,
                # This panel's own averaging, on a copy: the caller's
                # selection (shared with the other panels) is untouched.
                selection    = dataclasses.replace(
                    selection, averaging=self._averaging,
                    correlation=self._query_correlation(selection.correlation),
                    baseline_combine=self._baseline_combine,
                    detrend=self._detrend,
                    stat_time_window=self._stat_time_window,
                    stat_chan_window=self._stat_chan_window),
                polarization = self._polarization,
                max_cells    = budget,
            )
            log.debug(
                "query_raster: agg=%s  x=%s  y=%s  decimated=%s  (%.3fs)",
                agg.shape, x_range, y_range, is_decimated,
                time.perf_counter() - t0,
            )
            # Warm the hover-probe identity-tables cache here rather
            # than waiting for the first hover -- see
            # VisibilityPlot._ensure_identity_tables. Cheap: a no-op
            # whenever (selection, polarization) hasn't changed since
            # the last render, which covers every pan/zoom and scaling
            # change (neither touches either). Skipped under `defer`
            # since there's nothing to warm for a panel that isn't
            # even shown yet.
            # (Not for a grid's color sample, gridplot G3: it is never
            # shown or probed, only its values are pooled.)
            if not getattr(self, "_values_only", False):
                self._ensure_identity_tables(polarization=self._polarization)
            # Elapsed-time labels count from the first cell's centre.
            self._x_origin, self._y_origin = float(x_range[0]), float(y_range[0])
            # Baselines side by side in this panel's order, then ranges
            # that reach the cells' edges (see raster_grid).
            agg = self._place_baselines(agg, primary=True)
            agg = self._place_gaps(agg, primary=True)
            x_range, y_range = self._grid_extent(agg, x_range, y_range)

        self._agg          = agg
        self._detail, self._detail_on = None, False
        self._overlay_budget = budget
        self._overlay_aggs = [] if defer else self._query_flag_overlays(selection, budget)
        # Before any shading below reads _scaling_vmin.
        self._apply_zscore_cell_cutoff(agg)
        self._x_range      = x_range
        self._y_range      = y_range
        self._is_decimated = is_decimated

        x0, x1 = x_range
        y0, y1 = y_range

        # `defer` first so the rest short-circuits — agg is None in that
        # case and must never be touched (no agg.shape access below).
        #
        # Record WHICH condition tripped, not merely that one did.  For
        # the GUI a blank panel beside a live sidebar is self-explanatory,
        # so a boolean sufficed; an exported PNG has no sidebar, and
        # "not rendered yet" / "everything flagged" / "one channel
        # selected" are different things a reader needs to tell apart.
        # _panel_spec() previously re-derived this from self._agg, which
        # duplicated the logic and could not distinguish `defer` at all.
        if defer:
            self._degenerate_reason = "not rendered yet"
        elif agg.shape[0] < 1 or agg.shape[1] < 1:
            self._degenerate_reason = (
                f"aggregation too small to draw ({agg.shape[1]}x"
                f"{agg.shape[0]} cells)")
        elif not np.isfinite(agg.values).any():
            self._degenerate_reason = (
                "no unflagged data in this selection")
        elif x0 == x1 or y0 == y1:
            axis = "x" if x0 == x1 else "y"
            self._degenerate_reason = (
                f"{axis} axis has zero width; a single value cannot be "
                f"rastered")
        else:
            self._degenerate_reason = None

        _degenerate = self._degenerate_reason is not None

        if _degenerate:
            log.debug("_render: degenerate agg (%s) — blank image",
                      self._degenerate_reason)
            img32 = np.zeros((self._height, self._width), dtype=np.uint32)
        else:
            # Same drawing rule as _shade_viewport: cells at their true
            # coordinates (see _resample).
            ds_agg = self._resample(agg, (x0, x1), (y0, y1))
            shaded = self._shade_agg(ds_agg)
            img32  = _img_to_uint32(shaded)
            self._apply_flag_overlays(img32, (x0, x1), (y0, y1))

        new_data = {
            "image": [img32],
            "x":     [x0],
            "y":     [y0],
            "dw":    [x1 - x0],
            "dh":    [y1 - y0],
        }
        if self._image_source is None:
            self._image_source = ColumnDataSource(data=new_data)
        else:
            self._image_source.data = new_data

        # Keep _state_source in sync (no-op before _state_source exists)
        self._update_state_source()

    def _do_viewport_rerender(
        self, x0: float, x1: float, y0: float, y1: float
    ) -> dict:
        """Pan / zoom: draw the requested viewport.

        Level 1: resample what is held (no backend query).  Level 2,
        only for a raster that had to be decimated: when the viewport is
        finer than what is held, query that region again at higher
        resolution and keep it *beside* the full aggregate
        (``_ensure_detail``).  Always answers with the viewport that was
        asked for.

        Until 2026-10-07 level 2 re-rendered the panel on the zoomed
        selection, replacing the full aggregate: zooming back out showed
        the zoomed region alone on a blank plot, the readout's time
        origin moved while the axis kept the old one, and on a Channel
        axis the query raised (channel numbers were used as Hz).
        """
        try:
            self._ensure_detail(x0, x1, y0, y1)
        except Exception:
            # A failed detail query must not cost the user the picture:
            # the full aggregate still draws, just coarsely.
            log.warning("raster detail query failed; drawing from the "
                        "full aggregate", exc_info=True)
            self._detail = None
        img32 = self._shade_viewport((x0, x1), (y0, y1))
        self._current_viewport = (x0, x1, y0, y1)
        # Keep _image_source what the browser shows, as the scatter does
        # (_push_image).  Plot ▶ with the axes unchanged answers with
        # _image_source's image and no extent (the browser keeps its
        # zoom), so a full-extent image left here was drawn into the
        # zoomed box: the picture looked reset to the full view while
        # the ranges -- and so flagging -- stayed zoomed (issue #48).
        # Theme switches, reattach and the scaling handlers read it too.
        new_data = {
            "image": [img32],
            "x":     [x0],
            "y":     [y0],
            "dw":    [x1 - x0],
            "dh":    [y1 - y0],
        }
        if self._image_source is None:
            self._image_source = ColumnDataSource(data=new_data)
        else:
            self._image_source.data = new_data
        return {
            "image": img32,
            "x0": x0, "x1": x1,
            "y0": y0, "y1": y1,
        }

    # ------------------------------------------------------------------
    # Level 2: detail for the zoomed region of a decimated raster
    # ------------------------------------------------------------------

    _NARROWABLE = ("time", "frequency")
    """Dimensions a detail query can gain resolution along.  Baseline is
    not one: its axis is laid out from the full aggregate and a zoom
    does not add baselines to it (the detail is asked for the baselines
    already on the axis, see ``_detail_selection``)."""

    def _typical_cell(self, agg, dim: str) -> float:
        lo, hi = _rg.cell_edges(agg.coords[dim].values, self._axis_half(dim),
                                self._axis_width(agg, dim), self._axis_runs(dim))
        return float(np.median(hi - lo)) if lo.size else 0.0

    def _finer_than(self, agg, extent_x, extent_y, x0, x1, y0, y1) -> bool:
        """Whether a viewport asks for more than *agg* (held over
        *extent_x* by *extent_y*) can show, in a way a narrower query
        could supply: along a narrowable axis, pixels smaller than the
        cells, and a viewport well inside what is held."""
        if agg is None or agg.ndim != 2 or agg.shape[0] < 1 or agg.shape[1] < 1:
            return False
        for dim, (v0, v1), ext, npx in (
                (agg.dims[1], (x0, x1), extent_x, self._width),
                (agg.dims[0], (y0, y1), extent_y, self._height)):
            if dim not in self._NARROWABLE:
                continue
            span, held = abs(v1 - v0), abs(ext[1] - ext[0])
            if span <= 0 or held <= 0 or span >= _DETAIL_ZOOM * held:
                continue
            if span / max(npx, 1) < self._typical_cell(agg, dim):
                return True
        return False

    @staticmethod
    def _within(extent, v0, v1) -> bool:
        lo, hi = min(extent), max(extent)
        tol = 1e-9 * max(abs(lo), abs(hi), 1.0)
        return lo - tol <= min(v0, v1) and max(v0, v1) <= hi + tol

    def _detail_serves(self, x0, x1, y0, y1) -> bool:
        """Whether the held detail covers this viewport and is fine
        enough for it (or as fine as the data get)."""
        d = self._detail
        if d is None:
            return False
        if not (self._within(d.x_extent, x0, x1) and self._within(d.y_extent, y0, y1)):
            return False
        return not (d.is_decimated and self._finer_than(
            d.agg, d.x_extent, d.y_extent, x0, x1, y0, y1))

    _DETAIL_QUANTITIES = (Axis.AMPLITUDE, Axis.PHASE, Axis.REAL,
                          Axis.IMAGINARY, Axis.FLAG)
    """Quantities a detail query is made for: those whose cell value
    depends only on the samples in the cell.  The others are computed
    against more than the cell -- Z-Score against the baseline's whole
    selection, Phase RMS / Coherence and the Diff quantities within
    time windows (scans) -- so a query narrowed to the viewport would
    give different numbers from the picture it replaces, worst at its
    edges.  They stay on the full aggregate when zoomed (coarse, but
    the same numbers) until the narrowing learns to respect those
    windows."""

    def _ensure_detail(self, x0, x1, y0, y1) -> None:
        """Hold a detail aggregate for this viewport if one is needed."""
        if self._quantity not in self._DETAIL_QUANTITIES:
            return
        # (Closed gaps: until #36 the axis was in positions of the full
        # aggregate's cells, which a finer query could not share; the
        # runs-based axis is shared, _detail_selection converts.)
        if not self._is_decimated or not self._finer_than(
                self._agg, self._x_range, self._y_range, x0, x1, y0, y1):
            return                       # the full aggregate is enough
        if self._detail_serves(x0, x1, y0, y1):
            return
        t0 = time.perf_counter()
        self._detail = self._query_detail(x0, x1, y0, y1)
        d = self._detail
        log.debug("raster detail query: %s (%.3fs)",
                  None if d is None else (d.agg.shape, d.is_decimated),
                  time.perf_counter() - t0)

    def _detail_selection(self, x_ext, y_ext):
        """This panel's selection narrowed to a data range, or ``None``
        if neither axis can be narrowed.

        Time is narrowed by ``time_range``.  A frequency axis is
        narrowed by ``freq_range`` -- unless the selection already
        carries a ``channel_range``, which takes precedence over
        ``freq_range`` in the backends: then a Channel axis narrows that
        instead, and a Frequency axis is left alone.  A Channel axis is
        in channel numbers of the *selection*, converted through the
        full aggregate's reference frequencies; passing the numbers as
        Hz, as was done before, matches nothing.
        """
        full = self._agg
        sel = self._selection.copy()
        narrowed = False
        chan_axis = full.attrs.get(CHANNEL_AXIS_ATTR) if hasattr(full, "attrs") else None
        for which, dim, (lo, hi) in (("x", full.dims[1], x_ext),
                                     ("y", full.dims[0], y_ext)):
            lo, hi = min(lo, hi), max(lo, hi)
            gap = self._gap_axis(dim)
            if gap is not None and not (dim == "frequency" and chan_axis == which):
                # Closed gaps: the viewport is in closed coordinates (#36).
                span = gap.real_span(lo, hi)
                if span is None:
                    return None           # outside the data: nothing finer
                lo, hi = span
            if dim == "time":
                if sel.time_range is not None:
                    lo, hi = max(lo, min(sel.time_range)), min(hi, max(sel.time_range))
                sel.time_range = (lo, hi)
                narrowed = True
            elif dim == "frequency" and chan_axis == which:
                ref = np.asarray(full.attrs[CHANNEL_REF_ATTR], dtype=np.float64)
                if ref.size == 0:
                    continue
                i_lo = int(np.clip(np.floor(lo + 0.5), 0, ref.size - 1))
                i_hi = int(np.clip(np.ceil(hi - 0.5), 0, ref.size - 1))
                if sel.channel_range is not None:
                    c0 = int(sel.channel_range[0])
                    sel.channel_range = (c0 + i_lo, c0 + i_hi + 1)
                else:
                    step = (np.min(np.abs(np.diff(ref))) if ref.size > 1 else 0.0)
                    f = (ref[i_lo], ref[i_hi])
                    f_lo, f_hi = min(f) - 0.25 * step, max(f) + 0.25 * step
                    if sel.freq_range is not None:
                        f_lo = max(f_lo, min(sel.freq_range))
                        f_hi = min(f_hi, max(sel.freq_range))
                    sel.freq_range = (float(f_lo), float(f_hi))
                narrowed = True
            elif dim == "frequency" and sel.channel_range is None:
                if sel.freq_range is not None:
                    lo, hi = max(lo, min(sel.freq_range)), min(hi, max(sel.freq_range))
                sel.freq_range = (lo, hi)
                narrowed = True
            elif dim == "baseline_id" and self._bl_axis is not None:
                # Ask for exactly the baselines drawn in this stretch of
                # the axis.  Not counted as narrowing (it adds no
                # resolution by itself), but without it a raster that
                # was strided along Baseline as well would get back a
                # different subset of baselines -- striding again from
                # the first -- and none of them might be on the axis.
                tables = getattr(self, "_identity_tables", None)
                pairs = getattr(tables, "baseline_antennas", None) or {}
                want = [pairs.get(int(i)) for i in self._bl_axis.ids_in(lo, hi)]
                want = [tuple(p) for p in want if p is not None]
                if want:
                    sel.baselines = want
        return sel if narrowed else None

    def _to_full_coordinates(self, agg):
        """Put a detail aggregate on the full raster's axes, or ``None``
        if it cannot be.

        A Channel axis comes back numbered from 0 within the narrowed
        selection; renumber it to the full selection's channels (through
        the frequencies both carry).  A Baseline axis is laid out on the
        positions the full raster already uses.
        """
        full = self._agg
        chan_axis = full.attrs.get(CHANNEL_AXIS_ATTR) if hasattr(full, "attrs") else None
        if chan_axis is not None:
            if agg.attrs.get(CHANNEL_AXIS_ATTR) != chan_axis:
                return None              # one is in channels, the other in Hz
            dim = agg.dims[1] if chan_axis == "x" else agg.dims[0]
            full_ref = np.asarray(full.attrs[CHANNEL_REF_ATTR], dtype=np.float64)
            sub_ref = np.asarray(agg.attrs[CHANNEL_REF_ATTR], dtype=np.float64)
            idx = np.asarray(agg.coords[dim].values).astype(np.int64)
            if full_ref.size == 0 or idx.size == 0 or idx.max() >= sub_ref.size:
                return None
            order = np.argsort(full_ref, kind="stable")
            f = sub_ref[idx]
            k = np.clip(np.searchsorted(full_ref[order], f), 0, full_ref.size - 1)
            left = np.clip(k - 1, 0, full_ref.size - 1)
            use_left = np.abs(full_ref[order][left] - f) < np.abs(full_ref[order][k] - f)
            new = order[np.where(use_left, left, k)]
            attrs = dict(agg.attrs)
            attrs[CHANNEL_REF_ATTR] = full_ref
            agg = agg.assign_coords({dim: new.astype(np.int64)})
            agg.attrs = attrs
            agg = agg.sortby(dim)
        elif hasattr(agg, "attrs") and agg.attrs.get(CHANNEL_AXIS_ATTR) is not None:
            return None
        # And a Time axis with its gaps closed, on the panel's closed axis.
        return self._place_gaps(self._place_baselines(agg))

    def _query_detail(self, x0, x1, y0, y1) -> Optional[_Detail]:
        """Query the viewport (plus an overscan margin) at higher
        resolution.  ``None`` when it cannot be narrowed or holds no
        data; the full aggregate then draws it."""
        def padded(v0, v1, full):
            lo, hi = min(v0, v1), max(v0, v1)
            pad = _DETAIL_OVERSCAN * (hi - lo)
            return (max(lo - pad, min(full)), min(hi + pad, max(full)))
        x_ext = padded(x0, x1, self._x_range)
        y_ext = padded(y0, y1, self._y_range)
        sel = self._detail_selection(x_ext, y_ext)
        if sel is None:
            return None
        budget = self._max_cells * _DETAIL_BUDGET
        agg, _xr, _yr, is_decimated = self._backend.query_raster(
            y_dim        = self._y_dim,
            x_dim        = self._x_dim,
            quantity     = self._quantity,
            selection    = dataclasses.replace(
                sel, averaging=self._averaging,
                correlation=self._query_correlation(sel.correlation),
                baseline_combine=self._baseline_combine,
                detrend=self._detrend,
                stat_time_window=self._stat_time_window,
                stat_chan_window=self._stat_chan_window),
            polarization = self._polarization,
            max_cells    = budget,
        )
        if (agg is None or agg.ndim != 2 or tuple(agg.dims) != tuple(self._agg.dims)
                or not np.isfinite(agg.values).any()):
            return None
        agg = self._to_full_coordinates(agg)
        if agg is None or agg.shape[0] < 1 or agg.shape[1] < 1:
            return None
        overlays = []
        for rgba, oagg in self._query_flag_overlays(sel, budget, place=False):
            oagg = self._to_full_coordinates(oagg)
            if oagg is not None:
                overlays.append((rgba, oagg))
        return _Detail(agg=agg, x_extent=x_ext, y_extent=y_ext,
                       is_decimated=bool(is_decimated), overlays=overlays)

    def _shown_agg(self):
        """The aggregate the image now on screen was drawn from: what
        the cursor readout has to read."""
        if self._detail_on and self._detail is not None:
            return self._detail.agg
        return self._agg

    def _handle_probe(self, message: dict) -> dict:
        x = float(message.get("x", 0.0))
        y = float(message.get("y", 0.0))

        x0, x1 = self._x_range
        y0, y1 = self._y_range
        if not (x0 <= x <= x1 and y0 <= y <= y1):
            return self._probe_envelope(
                "out_of_range", "<i>out of range</i>", x=x, y=y,
            )

        px, py = self._data_to_pixel(x, y)
        if px is None:
            # Inside the plot but in no cell: a gap between scans or
            # spectral windows.  Say so, rather than reporting the
            # nearest cell as though the cursor were on it.
            return self._probe_envelope(
                "no_data", "<i>no data here (a gap in the data)</i>",
                x=x, y=y,
            )
        try:
            info  = self._probe_raster_pixel_local(px, py)
            label = self._format_probe(info, self._quantity.label)
            if self._probe_debug:
                log.info(
                    "[probe raster] x=%.9g y=%.9g -> (%d,%d) shape=%s "
                    "value=%r x_range=%r y_range=%r",
                    x, y, px, py, self._shown_agg().shape,
                    info.get("value"), info.get("x_range"),
                    info.get("y_range"),
                )
        except Exception as exc:
            log.warning("probe_raster_pixel (local) failed: %s", exc)
            return self._probe_envelope(
                "error",
                f"<span style='color:#f38ba8'>probe error: {exc}</span>",
                x=x, y=y, error=str(exc),
            )

        # `empty` is carried explicitly rather than left to be inferred
        # from `value is None`: "the backend found no sample here" and
        # "the sample's value was non-finite and _json_num dropped it"
        # collapse to the same None, and only the first is routine.
        value = _json_num(info.get("value"))
        return self._probe_envelope(
            "ok", label,
            x = x, y = y,
            value = value,
            empty = info.get("value") is None,
            pixel = [int(px), int(py)],
            # Coordinate identity for FlagDB; see _flag_key.
            flag_key = self._flag_key(info),
        )

    def _probe_raster_pixel_local(self, gx: int, gy: int) -> dict:
        """Value + identity for raw grid cell (gx, gy), entirely locally.

        POST-2026-09: replaces a per-hover
        ``self._backend.probe_raster_pixel(...)`` call, which re-scanned
        every selected partition's coordinate arrays on every single
        hover event. That scan never touched VISIBILITY data even
        before this change -- it only ever read partition *coordinate*
        arrays -- so nothing about its correctness needed to change,
        only how often it runs: once per (selection, polarization) via
        ``VisibilityPlot._ensure_identity_tables``/``_match_identity``,
        not once per mouse-move. See ``IdentityTables``'s docstring in
        ``data/reader.py`` for the full rationale.

        The value/cell-bounds half of this was already local (``self._agg``
        is always cached client-side -- raster's shading design was
        never part of the wire-cost problem this whole redesign
        addressed) -- only the identity half is new here.
        """
        agg = self._shown_agg()
        if agg is None or agg.ndim != 2:
            raise ValueError("no cached aggregation to probe")
        h, w = agg.shape
        if not (0 <= gx < w and 0 <= gy < h):
            raise IndexError(
                f"Pixel ({gx}, {gy}) out of range for grid ({w}x{h})"
            )

        value = _agg_value(agg.values, gy, gx)

        y_dim_name = agg.dims[0]
        x_dim_name = agg.dims[1]
        x_coords = agg.coords[x_dim_name].values
        y_coords = agg.coords[y_dim_name].values
        x_centre = float(x_coords[gx])
        y_centre = float(y_coords[gy])
        x_range  = _cell_bounds(x_coords, gx, self._axis_half(x_dim_name),
                                self._axis_width(agg, x_dim_name),
                                self._axis_runs(x_dim_name))
        y_range  = _cell_bounds(y_coords, gy, self._axis_half(y_dim_name),
                                self._axis_width(agg, y_dim_name),
                                self._axis_runs(y_dim_name))

        t_range = bl_range = freq_range = None
        if {x_dim_name, y_dim_name} <= set(_ANT_DIMS):
            # Antenna matrix (HRS H7): the cell is one baseline, over the
            # whole selection.  The readout names it ("BL: A&B").
            return self._probe_antenna_cell(agg, value, x_centre, y_centre,
                                            x_range, y_range)
        # A Time axis with its gaps closed is in positions: the readout
        # and the identity lookup need the real time (debug-0003).
        # (And a Frequency axis with its gaps closed, #36 part 3.)
        for gdim in ("time", "frequency"):
            ta = self._gap_axis(gdim)
            if ta is None or gdim not in (x_dim_name, y_dim_name):
                continue
            pos = x_centre if x_dim_name == gdim else y_centre
            rng = x_range if x_dim_name == gdim else y_range
            real_c = ta.time_at(pos)
            r = ta.real_of([rng[0], rng[1]])
            real_r = (float(r[0]), float(r[1])) if np.isfinite(r).all() else None
            if real_c is not None and real_r is not None:
                if x_dim_name == gdim:
                    x_centre, x_range = real_c, real_r
                else:
                    y_centre, y_range = real_c, real_r
        if x_dim_name == "time":
            t_range = x_range
        elif y_dim_name == "time":
            t_range = y_range
        # A Baseline axis is in display positions: name the baseline
        # through the panel's mapping (an exact id, not a range of ids,
        # which would be meaningless in length order).
        bl_ids = None
        bl_pos = (x_centre if x_dim_name == "baseline_id"
                  else y_centre if y_dim_name == "baseline_id" else None)
        bl_number = bl_length = None
        if bl_pos is not None:
            axis = self._bl_axis
            if axis is not None and axis.id_at(bl_pos) is not None:
                i = int(np.floor(bl_pos + axis.HALF))
                bl_number = axis.ids[i]
                bl_ids = [bl_number]
                if i < len(axis.lengths) and np.isfinite(axis.lengths[i]):
                    bl_length = float(axis.lengths[i])
            else:
                bl_range = x_range if x_dim_name == "baseline_id" else y_range
        if x_dim_name == "frequency":
            freq_range = x_range
        elif y_dim_name == "frequency":
            freq_range = y_range

        if freq_range is not None:
            # Same inversion as the pre-redesign inline code: when the
            # axis was relabelled as a channel index, these bounds are
            # indices, not Hz, and comparing them to the tables'
            # frequency arrays as-is would silently match nothing.
            inv = channel_range_to_freq(agg, *freq_range)
            if inv is not None:
                freq_range = inv

        identity = self._match_identity(
            t_range=t_range, bl_range=bl_range, bl_ids=bl_ids,
            freq_range=freq_range,
            polarization=self._polarization,
        )

        # The readout names the baseline by its number (the one the
        # sidebar's Baseline table shows), not by where it is drawn.
        if bl_number is not None:
            if x_dim_name == "baseline_id":
                x_centre = float(bl_number)
            else:
                y_centre = float(bl_number)

        return {
            "value":    value,
            "x_range":  x_range,
            "y_range":  y_range,
            "x_centre": x_centre,
            "y_centre": y_centre,
            "baseline_length_m": bl_length,
            **identity,
        }

    def _probe_antenna_cell(self, agg, value, x_centre, y_centre, x_range, y_range):
        """Readout of an antenna-matrix cell: the baseline it is, field and
        scans from the identity tables; no axis numbers (positions)."""
        from .data._antenna_matrix import labels_of
        names = labels_of(agg) or []
        i, j = int(round(y_centre)), int(round(x_centre))
        identity = {}
        if 0 <= i < len(names) and 0 <= j < len(names):
            a, b = names[i], names[j]
            tables = getattr(self, "_identity_tables", None)
            pairs = getattr(tables, "baseline_antennas", None) or {}
            bid = next((k for k, p in pairs.items()
                        if tuple(p) in ((a, b), (b, a))), None)
            if bid is not None:
                identity = self._match_identity(
                    t_range=None, bl_range=None, bl_ids=[bid], freq_range=None,
                    polarization=self._polarization)
            if not identity.get("antenna_pairs"):
                identity["antenna_pairs"] = [(a, b)]
        return {
            "value":    value,
            "x_range":  x_range,
            "y_range":  y_range,
            "x_centre": None,
            "y_centre": None,
            "baseline_length_m": None,
            **identity,
        }

    # ------------------------------------------------------------------
    # Raster-specific internals
    # ------------------------------------------------------------------

    def _shade_agg(
        self,
        ds_agg: "xr.DataArray",
    ) -> "object":
        """Shade a Datashader canvas agg using the current scaling state.

        Single call site for the value-to-color transform so that every
        re-shade — whether triggered by ``_render``, ``_shade_viewport``,
        or ``update_scaling`` — reads ``self._scaling`` rather than a
        hardcoded default (Phase 0 CM-6).

        ``color_mode`` behaviour, uniform across every scaling family:
        in ``"global"`` mode, the value-domain anchor (``vmin``/``vmax``)
        is derived from ``self._agg`` (the full cached aggregation)'s
        own finite value range and passed explicitly to every branch —
        never from the y-axis coordinate range. The two are unrelated
        whenever the y-axis differs from the rendered quantity (e.g. a
        TIME vs. CHANNEL raster colored by AMPLITUDE), which is the
        common case. In ``"local"`` mode, ``vmin``/``vmax`` are left
        ``None`` so each branch derives its own range from ``ds_agg``
        (the current viewport crop) — Datashader's native auto-ranging
        for ``linear``/``log``, ``apply_explicit_scaling()``'s own
        finite-range derivation for the explicit-transform scalings.
        Either way, a manual override set via ``update_scaling(vmin=,
        vmax=)`` (``colormap_controls()``'s min/max fields) takes
        precedence over both the ``"global"`` and ``"local"``
        derivation above once set. ``"eq_hist"`` additionally clips its
        input values (and, in ``"global"`` mode, the reference array) to
        the override range before equalizing, rather than using it as a
        Datashader ``span=`` directly — see the ``"eq_hist"`` branch
        below.

        * ``"linear"``, ``"log"`` — Datashader-native ``how=``
          reductions. In ``"global"`` mode, ``vmin``/``vmax`` are passed
          straight through as Datashader's own ``span=``; in ``"local"``
          mode ``span=`` is omitted entirely, letting Datashader
          auto-range from ``ds_agg``. Either way, no manual numpy
          pre-transform is needed for these two scalings.
        * ``"eq_hist"`` — Datashader's native ``how="eq_hist"`` rejects
          ``span=`` outright (raises ``ValueError``), so there is no way
          to anchor it to an external range through the public API.
          Implemented here as an explicit pre-transform via
          ``colormap_scaling.equalize_histogram()`` instead, which
          reimplements Datashader's own CDF-based algorithm but accepts
          a separate *reference* array to build the equalization curve
          from. ``"global"`` passes ``self._agg`` as that reference, so
          colors stay anchored to the full data's distribution
          regardless of zoom level — useful when zoomed in and wanting
          flagging-stable colors. ``"local"`` passes ``None`` (equalize
          against the crop itself), matching Datashader's native
          behaviour and auto-revealing whatever structure is currently
          visible.
        * ``"sqrt"``, ``"square"``, ``"gamma"``, ``"power"`` (explicit
          pre-transform) — ``vmin``/``vmax`` are passed straight to
          ``apply_explicit_scaling()`` as the clip range for the
          transform; in ``"local"`` mode that means passing ``None``,
          letting ``apply_explicit_scaling()`` derive the range from
          ``ds_agg`` itself, same as it always has.

        HISTORY: this function used to be inconsistent — the
        ``"linear"``/``"log"`` branch anchored ``"global"`` mode's
        ``span=`` to a y-axis coordinate range passed in by the caller
        instead of a value range. That was a bug: it silently clipped
        every agg value to a single bin whenever the y-axis range didn't
        numerically overlap the data-value range, producing a flat image
        regardless of scaling. The other five scalings already derived
        their ``"global"``-mode anchor correctly from ``self._agg``;
        this makes ``"linear"``/``"log"`` consistent with them, and
        removes the y-axis-range ``span`` parameter from this call path
        entirely so the two concepts (Datashader's ``span=`` meaning
        "value domain" vs. this codebase's old ``span`` meaning "y-axis
        range") can't collide again. ``"local"`` mode's behaviour is
        unchanged for every scaling — it was never affected by this bug.

        Returns the raw Datashader ``Image`` (not yet converted to
        ``uint32``) — callers apply ``_img_to_uint32`` themselves.
        """
        shared = self._shared_reference
        if shared is not None and shared.size:
            # a grid's shared color range: the values of the cells
            # colored together (finite already), whatever color_mode says
            vmin, vmax = float(shared.min()), float(shared.max())
        elif self._color_mode == "global" and self._agg is not None:
            finite = self._agg.values[np.isfinite(self._agg.values)]
            vmin = float(finite.min()) if finite.size else None
            vmax = float(finite.max()) if finite.size else None
        else:
            vmin = None  # local mode: let apply_explicit_scaling / Datashader
            vmax = None  # derive their own range from ds_agg, as before

        # Manual override (colormap_controls' min/max fields) takes
        # precedence over the automatic global/local derivation above,
        # in either color_mode.
        if self._scaling_vmin is not None:
            vmin = self._scaling_vmin
        if self._scaling_vmax is not None:
            vmax = self._scaling_vmax

        if self._scaling in _cms.DATASHADER_HOW:
            shade_kw = dict(
                cmap=self._shade_cmap(),
                how=_cms.DATASHADER_HOW[self._scaling],
            )
            if vmin is not None and vmax is not None:
                shade_kw["span"] = [vmin, vmax]
            return tf.shade(ds_agg, **shade_kw)

        if self._scaling == "eq_hist":
            reference = (
                shared if shared is not None and shared.size
                else self._agg.values
                if self._color_mode == "global" and self._agg is not None
                else None
            )
            # Manual vmin/vmax override applies to eq_hist too, by
            # restricting the REFERENCE population (the array
            # equalize_histogram() builds its CDF from) to the in-range
            # subset, rather than clipping ds_agg's values in place.
            # eq_hist is rank-based, so clipping values without also
            # restricting the reference has ~no effect on interior color
            # resolution — pinning outliers to the boundary doesn't
            # change the interior rank order, verified empirically
            # before landing this. Restricting the reference population
            # does work: equalize_histogram()'s own np.interp(...,
            # left=cdf[0], right=cdf[-1]) automatically pins out-of-range
            # values to the extreme colors, so ds_agg.values itself is
            # passed through unmodified — only `reference` narrows.
            if self._scaling_vmin is not None or self._scaling_vmax is not None:
                pool = reference if reference is not None else ds_agg.values
                pool_finite = pool[np.isfinite(pool)]
                lo = self._scaling_vmin if self._scaling_vmin is not None else (
                    float(pool_finite.min()) if pool_finite.size else None)
                hi = self._scaling_vmax if self._scaling_vmax is not None else (
                    float(pool_finite.max()) if pool_finite.size else None)
                if lo is not None and hi is not None and hi > lo:
                    in_band = pool_finite[(pool_finite >= lo) & (pool_finite <= hi)]
                    if in_band.size > 0:
                        reference = in_band
            transformed = _cms.equalize_histogram(
                ds_agg.values, reference=reference,
            )
            scaled_agg = ds_agg.copy(data=transformed)
            return tf.shade(scaled_agg, cmap=self._shade_cmap(), how="linear", span=[0.0, 1.0])

        transformed = _cms.apply_explicit_scaling(
            ds_agg.values,
            self._scaling,
            alpha=self._scaling_alpha,
            gamma=self._scaling_gamma,
            vmin=vmin,
            vmax=vmax,
        )
        scaled_agg = ds_agg.copy(data=transformed)
        return tf.shade(scaled_agg, cmap=self._shade_cmap(), how="linear", span=[0.0, 1.0])

    def _resample_method(
        self,
        agg: "xr.DataArray",
        x_range: tuple[float, float],
        y_range: tuple[float, float],
    ) -> str:
        """Whether drawing *agg* into *x/y_range* upsamples or downsamples.

        Returns ``"nearest"`` when either display axis is being
        **upsampled** -- one agg cell spans more than one screen pixel --
        and ``"linear"`` otherwise, or the constructor's
        ``raster_interpolate`` if that was forced.

        Kept for callers that ask which regime a view is in.  **The
        image itself no longer depends on it** (2026-10-07): ``_resample``
        always draws an upsampled cell with its true value and a
        downsampled pixel as the mean of its cells, which is what
        ``"nearest"`` and ``"linear"`` meant in those two regimes.  What
        is gone is linear *interpolation* between cells, which was only
        ever reachable by forcing ``raster_interpolate="linear"`` and was
        wrong for this display: adjacent baselines are not neighbours,
        a gap between scans is not data, and a single bad integration at
        amplitude 90 against a background of 10 rendered at 82.1 at a
        2.5x upsample.  ``raster_interpolate`` is still accepted so
        existing calls do not fail.
        """
        if self._raster_interpolate != "auto":
            return self._raster_interpolate

        x0, x1 = x_range
        y0, y1 = y_range
        agg_cell_w = (self._x_range[1] - self._x_range[0]) / agg.shape[1]
        agg_cell_h = (self._y_range[1] - self._y_range[0]) / agg.shape[0]
        upsampling = (
            (x1 - x0) / self._width  < agg_cell_w
            or (y1 - y0) / self._height < agg_cell_h
        )
        return "nearest" if upsampling else "linear"

    def _shade_viewport(
        self,
        x_range: tuple[float, float],
        y_range: tuple[float, float],
    ) -> np.ndarray:
        """Draw a viewport from what is held: the detail aggregate when
        it covers the viewport and is fine enough for it, otherwise the
        full one.  Colors are anchored to the full aggregate either
        way (``_shade_agg``), so they do not shift between the two."""
        x0, x1 = x_range
        y0, y1 = y_range
        agg, overlays = self._agg, None
        self._detail_on = self._detail_serves(x0, x1, y0, y1)
        if self._detail_on:
            agg, overlays = self._detail.agg, self._detail.overlays

        if not self._drawable(agg, (x0, x1), (y0, y1)):
            return np.zeros((self._height, self._width), dtype=np.uint32)

        ds_agg = self._resample(agg, (x0, x1), (y0, y1))
        shaded = self._shade_agg(ds_agg)
        return self._apply_flag_overlays(_img_to_uint32(shaded), (x0, x1), (y0, y1),
                                         overlays=overlays)

    # ------------------------------------------------------------------ #
    # FlagDB v2 overlays                                                   #
    # ------------------------------------------------------------------ #

    def _query_flag_overlays(self, selection, budget, place: bool = True) -> list:
        """One Flag-fraction aggregate per overlay view.

        In the ``pending``/``proposal`` views only the samples whose state
        the pending flags (or the proposal) change are "unflagged", so a
        cell is painted when its fraction is below 1.  Restricted to the
        displayed correlation: the Flag quantity otherwise averages over
        correlations and would tint cells for flags on another one.
        """
        out = []
        from .flag_controls import overlay_applies
        for view, rgba in getattr(self, "_flag_overlays", ()) or ():
            if not overlay_applies(view, selection):
                continue
            try:
                sel = dataclasses.replace(selection, flag_view=view)
                if self._polarization is not None:
                    from .data.reader import correlation_for_query
                    sel = dataclasses.replace(
                        sel, correlation=correlation_for_query(self._polarization))
                oagg, *_ = self._backend.query_raster(
                    y_dim=self._y_dim, x_dim=self._x_dim, quantity=Axis.FLAG,
                    selection=sel, polarization=self._polarization, max_cells=budget)
                main = getattr(self, "_agg", None)
                if main is not None and oagg.ndim > 2:
                    extra = [d for d in oagg.dims if d not in main.dims]
                    oagg = oagg.min(dim=extra, skipna=True).transpose(*main.dims)
                # On the positions the image itself was laid out in
                # (a detail query does its own placing, with the
                # channel renumbering: place=False).
                if place:
                    oagg = self._place_gaps(self._place_baselines(oagg))
                out.append((rgba, oagg))
            except Exception:
                log.debug("flag overlay query failed", exc_info=True)
        return out

    def _refresh_flag_overlays(self) -> None:
        sel = getattr(self, "_selection", None)
        if sel is None or self._agg is None:
            return
        self._overlay_aggs = self._query_flag_overlays(
            sel, getattr(self, "_overlay_budget", None))
        # A held detail carries overlays of its own, now out of date;
        # the next viewport draw queries it again if it is needed.
        self._detail, self._detail_on = None, False

    def _apply_flag_overlays(self, img32, x_range, y_range, overlays=None):
        """Paint the overlays over *img32* for the viewport (in place):
        the full aggregate's, or *overlays* (a detail's)."""
        if overlays is None:
            overlays = getattr(self, "_overlay_aggs", ()) or ()
        for rgba, oagg in overlays:
            if oagg is None or oagg.ndim != 2 or oagg.shape[0] < 1 or oagg.shape[1] < 1:
                continue
            try:
                # A cell is painted when its fraction is below 1.  "any"
                # keeps a cell containing a changed sample visible when
                # several cells fall in one pixel; cells are placed by
                # the same rule as the image (raster_grid).
                ov = np.asarray(oagg.values, dtype=np.float64)
                with np.errstate(invalid="ignore"):
                    hit = (np.isfinite(ov) & (ov < 1.0 - 1e-9)).astype(np.float64)
                y_name, x_name = oagg.dims
                mask = _rg.resample(
                    hit, oagg.coords[y_name].values, oagg.coords[x_name].values,
                    tuple(x_range), tuple(y_range), img32.shape[1], img32.shape[0],
                    y_half=self._axis_half(y_name), x_half=self._axis_half(x_name),
                    y_width=self._axis_width(oagg, y_name),
                    x_width=self._axis_width(oagg, x_name),
                    y_runs=self._axis_runs(y_name), x_runs=self._axis_runs(x_name),
                    how="any") > 0
                _composite_flag_mask(img32, mask, rgba)
            except Exception:
                log.debug("flag overlay composite failed", exc_info=True)
        return img32

    def _data_to_pixel(
        self, x: float, y: float
    ) -> tuple[Optional[int], Optional[int]]:
        """Map data-space (x, y) to agg grid indices (px, py), or
        ``(None, None)`` when the point is in a gap between cells."""
        if self._agg is None:
            return None, None
        agg        = self._shown_agg()
        y_dim_name = agg.dims[0]
        x_dim_name = agg.dims[1]
        if x_dim_name not in agg.coords or y_dim_name not in agg.coords:
            return None, None
        x_coords = agg.coords[x_dim_name].values
        y_coords = agg.coords[y_dim_name].values
        if len(x_coords) == 0 or len(y_coords) == 0:
            return None, None
        # The cell that contains the point -- not the nearest centre,
        # which in a gap is a cell the cursor is not on.  A point beyond
        # either end of an axis still clips to the end cell, as it
        # always has (callers range-check first).
        def find(coords, v, half, width, runs):
            ext = _rg.extent(coords, half, width, runs)
            if v <= ext[0]:
                return int(np.argmin(coords))
            if v >= ext[1]:
                return int(np.argmax(coords))
            return _rg.locate(coords, v, half, width, runs)
        px = find(x_coords, x, self._axis_half(x_dim_name),
                  self._axis_width(agg, x_dim_name), self._axis_runs(x_dim_name))
        py = find(y_coords, y, self._axis_half(y_dim_name),
                  self._axis_width(agg, y_dim_name), self._axis_runs(y_dim_name))
        if px < 0 or py < 0:
            return None, None
        return px, py

    def _register_extra_comm_handlers(self) -> None:
        self._comm.register(self._msg_update_axes, self._handle_update_axes_raster)
        self._comm.register(self._msg_color_mode,  self._handle_set_color_mode_raster)
        self._comm.register(self._msg_update_scaling, self._handle_update_scaling_raster)

    async def _handle_set_color_mode_raster(self, message: dict) -> dict:
        """Handle j2p message to toggle color mode: {mode: "global"|"local"}.

        Async + to_thread (2026-09, matching visibility_scatter.py's
        identical treatment): set_color_mode() ends in a real re-render
        (a backend query), which can run long enough to starve this
        connection's own ping/pong keepalive if run inline on the event
        loop. Safe now via CommMgr._handle_request's per-comm Lock
        (this instance's self._render_lock, shared with
        self._flag_comm -- see visibility_plot.py).
        """
        mode = message.get("mode", "global")
        try:
            await asyncio.to_thread(self.set_color_mode, mode)
        except ValueError as exc:
            return {"status": "error", "message": str(exc)}
        # Return the new image so JS can update image_source directly
        src = self._image_source.data
        # Off the event loop: for a raster the colorbar's mapping is a
        # histogram of the whole aggregation (see colorbar_html()).
        colorbar_html = await asyncio.to_thread(self._update_colorbar)
        return {
            "status":     "ok",
            "color_mode": self._color_mode,
            "image":      src["image"][0],
            "x0":         src["x"][0],
            "x1":         src["x"][0] + src["dw"][0],
            "y0":         src["y"][0],
            "y1":         src["y"][0] + src["dh"][0],
            "colorbar_html": colorbar_html,
        }

    async def _handle_update_scaling_raster(self, message: dict) -> dict:
        """Handle j2p 'vr_update_scaling': {scaling, alpha, gamma, vmin, vmax, reset_range}.

        All fields optional; omitted fields keep their current value.
        Returns the re-shaded image so JS can update image_source
        directly, mirroring _handle_set_color_mode_raster.

        Async + to_thread -- see that method's docstring; update_scaling()
        also ends in a real re-render.
        """
        try:
            await asyncio.to_thread(
                self.update_scaling,
                scaling     = message.get("scaling"),
                alpha       = message.get("alpha"),
                gamma       = message.get("gamma"),
                vmin        = message.get("vmin"),
                vmax        = message.get("vmax"),
                reset_range = bool(message.get("reset_range", False)),
            )
        except ValueError as exc:
            return {"status": "error", "message": str(exc)}
        if self._image_source is None:
            return {"status": "ok", "scaling": self._scaling}
        src = self._image_source.data
        colorbar_html = await asyncio.to_thread(self._update_colorbar)
        return {
            "status":        "ok",
            "scaling":       self._scaling,
            "scaling_alpha": self._scaling_alpha,
            "scaling_gamma": self._scaling_gamma,
            "scaling_vmin":  self._scaling_vmin,
            "scaling_vmax":  self._scaling_vmax,
            # The controls follow from this (colormap_sync): a Reset on
            # a Z-Score threshold, say, comes back with the automatic
            # cutoff rather than the histogram's edge.
            "cmap":          self.colormap_state(),
            "image":         src["image"][0],
            "x0":            src["x"][0],
            "x1":            src["x"][0] + src["dw"][0],
            "y0":            src["y"][0],
            "y1":            src["y"][0] + src["dh"][0],
            "colorbar_html": colorbar_html,
        }

    async def _handle_update_axes_raster(self, message: dict) -> dict:
        """Handle j2p 'vr_update_axes' with raster-specific fields.

        Async + to_thread -- see _handle_set_color_mode_raster's
        docstring; update_axes() (this is the handler behind "change
        the raster's axis/quantity and replot") also ends in a real
        re-render.
        """
        await asyncio.to_thread(
            self.update_axes,
            y_dim        = self._parse_axis(message, "y_dim"),
            x_dim        = self._parse_axis(message, "x_dim"),
            quantity     = self._parse_axis(message, "quantity"),
            polarization = message.get("polarization"),
            title        = message.get("title"),
        )
        return {"status": "ok"}
