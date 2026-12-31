"""MSv4Backend — ``XArrayReader`` implementation for MSv4 Zarr Processing Sets.

MSv4 Processing Sets (``*.ps.zarr``) are plain Zarr DataTrees produced by
``xradio.measurement_set.convert_msv2_to_processing_set()`` or by writing
an ``xarray-ms``-opened MSv2 DataTree to Zarr via ``DataTree.to_zarr()``.
Two readers open them (``MSv4Backend(reader=)``, or
``$CUBEVIS_VISPLOT_MSV4_READER`` when that is not given):

* ``"zarr"`` (the default for now) -- ``xarray.open_datatree(path,
  engine="zarr")``, xarray's own Zarr engine; needs only ``zarr``.
* ``"xradio"`` (opt-in; cubevis issue #5, for RADPS: MSv4 on disk read
  through xradio rather than by opening the Zarr store directly) --
  ``xradio.measurement_set.open_processing_set()``, which also accepts
  ``s3://`` URLs; needs ``cubevis[xradio]``.  Meant to become the default.

Both give the same DataTree, so nothing past ``open()`` depends on which
reader was used.  ``xarray-ms`` is not involved in either.

The on-disk structure is a DataTree whose leaf nodes fall into two categories:

1. **Visibility partition nodes** — identified by ``ds.attrs["type"] == "visibility"``.
   These contain the correlated data and share the same dimension vocabulary
   as ``MSv2Backend``:

       Dimensions: (time, baseline_id, frequency, polarization, uvw_label)
       Coords:     time, baseline_id, frequency, polarization, uvw_label,
                   field_name (on time), scan_name (on time),
                   baseline_antenna1_name (on baseline_id),
                   baseline_antenna2_name (on baseline_id)
       Data vars:  VISIBILITY, FLAG, UVW, WEIGHT, EFFECTIVE_INTEGRATION_TIME

2. **Sub-dataset nodes** — ``antenna_xds``, ``field_and_source_*_xds``, etc.
   These are children of the visibility partition nodes and are skipped by
   all query methods.

Key differences from ``MSv2Backend``
--------------------------------------
* **Open path**: ``"zarr"`` reader -- ``xr.open_datatree(path,
  engine="zarr")`` with ``consolidated=True`` (fast single-file metadata
  read) falling back to the default walk if consolidated metadata is
  absent, ``chunks`` passed to the open.  ``"xradio"`` reader --
  ``xradio.measurement_set.open_processing_set(path)`` (lazy, Dask arrays
  on the store's own chunks), then ``chunks`` applied with ``Dataset.chunk``.
* **Partition cache**: ``self._partitions`` is built once at ``open()`` and
  reused by every query call, avoiding repeated DataTree subtree walks that
  grow linearly with partition count.
* **Partition filter**: visibility nodes are identified by
  ``ds.attrs.get("type") == "visibility"``.
* **UVW label coordinate**: MSv4 Zarr uses string labels ``"u"/"v"/"w"``
  on the ``uvw_label`` dimension.  ``sel(uvw_label="u")`` works identically.
* **SPW attribute key**: ``ds.attrs.get("spectral_window_id")``.

Performance optimizations for large Processing Sets
----------------------------------------------------
Three complementary optimizations apply at TB-scale while remaining neutral
or beneficial for small stores like sis14:

**A — Partition cache** (``self._partitions``, built at ``open()``):
  Eliminates repeated DataTree subtree walks.  Each walk is O(N_nodes) Python
  overhead; at 100 partitions × 3 nodes/partition = 300 checks per call.
  Two calls per ``query_raster`` = 600 checks avoided per render.

**B — Cross-partition fused ``dask.compute()``**:
  ``query_raster`` and ``query_columns`` collect all per-partition lazy arrays
  and issue a single ``dask.compute(*all_lazy)`` instead of one ``.compute()``
  per partition.  Dask's threaded scheduler then parallelises reads across
  partitions.  Benchmarked at 16x speedup on 16 partitions (all-zeros arrays)
  versus the sequential loop.  Zarr reads are thread-safe.

**C — Two-step chunk-aligned ``isel`` for ``time_range`` and ``freq_range``**:
  When ``sel.time_range`` or ``sel.freq_range`` is the sole constraint on that
  dimension, ``_apply_selection`` first issues a chunk-aligned ``isel(slice)``
  to tell Dask which Zarr chunks to read (eliminating partial chunk reads at
  the boundaries), then immediately applies an exact boolean mask within the
  already-narrowed dataset to trim to the precise requested bounds.  The two
  steps are cheap: the slice controls which chunks Dask schedules; the mask
  runs on a small in-memory/dask array.  The snapped region is at most
  ``chunk_size - 1`` elements wider than the requested range per boundary —
  but the final result is always exactly the requested range, preserving the
  correctness invariant that ``_apply_selection`` returns only what was asked
  for.  At 100K rows and chunk_size=100, the worst-case overhead is 99 extra
  rows read in step 1, immediately discarded in step 2.

Conversion from MSv2
---------------------
The recommended way to create test data is to convert the existing
``sis14_twhya_calibrated_flagged.ms`` MSv2 to a ``.ps.zarr`` using the
``create_test_msv4.py`` script included alongside this file, which uses
``xarray-ms`` to open the MSv2 and then ``DataTree.to_zarr()`` to write it.

References
----------
msvis_design.md §4.2 (XArrayReader), §4.6 (MSv4 coordinate model)
xarray-ms docs: https://xarray-ms.readthedocs.io/
xarray Zarr IO: https://docs.xarray.dev/en/stable/user-guide/io.html#zarr
"""

from __future__ import annotations

import logging
import math
import threading
import warnings
from dataclasses import replace as _dc_replace
from typing import Optional, Iterator

import time
import numpy as np
import pandas as pd
import xarray as xr

try:
    import dask
    import dask.array as da
    HAS_DASK = True
except ImportError:
    HAS_DASK = False

from . import reader as _reader_mod
from .reader import (
    check_scatter_memory,
    expand_polarization,
    select_polarization,
    channel_axis_is_unambiguous,
    to_channel_index,
    with_cell_widths,
    scale_cell_widths,
    XArrayReader,
    _compute_axis_values,
    ScatterLayerSpec,
    ScatterRenderResult,
    ScanInfo,
    SpwInfo,
    IdentityTables,
    _PartitionIdentity,
    _PartitionScanLookup,
)
from . import _scatter_render
from ._raster_merge import coord_extent, combine_rule, merge_raster_partitions
from . import _antenna_matrix as _am
from ._raster_average import (
    reduce_amp_phase_baselines, reduce_plain_baselines,
)
from ._baseline_meta import baselines_to_meta, collect_baselines
from ._raster_diff import DIFF_QUANTITIES, diff_from_window_mean
from ._raster_stats import (
    STAT_QUANTITIES, paint_phase_stat, reduce_phase_stat, scatter_stat_spec,
)
from ..selection import DEFAULT_AVERAGING, DEFAULT_BASELINE_COMBINE
from ..axes import Axis, AxisInfo, AxisType, UV_PLANE_AXES
from . import _uv_coverage as _uvc
from ..selection import SelectionSpec

log = logging.getLogger(__name__)

# Adaptive pipeline thresholds — identical to MSv2Backend (confirmed by test_11)
_THRESH_FUSED = 500_000
_THRESH_PAR   = 5_000_000

# Speed of light
_C_MS = 299_792_458.0

# Zarr engine name — xarray's own built-in engine, no extra backend needed
_ZARR_ENGINE = "zarr"

# Which reader opens a Processing Set (see the module docstring).  "zarr"
# is the default until "xradio" (issue #5) becomes it; the environment
# variable picks one for every MSv4Backend made without reader= -- which is
# how visplot makes them, locally and in a remote kernel (set it where the
# kernel runs for a remote one).
MSV4_READER_ENV = "CUBEVIS_VISPLOT_MSV4_READER"
MSV4_READERS = ("zarr", "xradio")
DEFAULT_MSV4_READER = "zarr"


def _resolve_reader(reader: Optional[str]) -> str:
    """*reader*, else ``$CUBEVIS_VISPLOT_MSV4_READER``, else the default;
    ``ValueError`` for a name that is not one of ``MSV4_READERS``."""
    import os
    source = "reader="
    if reader is None:
        reader = os.environ.get(MSV4_READER_ENV, "").strip() or None
        source = MSV4_READER_ENV
    if reader is None:
        return DEFAULT_MSV4_READER
    name = str(reader).strip().lower()
    if name not in MSV4_READERS:
        raise ValueError(
            f"MSv4Backend: {source} must be one of {list(MSV4_READERS)}, "
            f"got {reader!r}"
        )
    return name



def _raw_view() -> str:
    from . import reader as _rd
    return _rd._FLAG_VIEW.get()


class MSv4Backend(XArrayReader):
    """``XArrayReader`` backed by MSv4 Zarr Processing Sets.

    Opens an MSv4 ``*.ps.zarr`` store produced by ``xradio`` or by exporting
    an ``xarray-ms`` DataTree to Zarr, with xarray's Zarr engine (the
    default) or, opted into with ``reader="xradio"``, with
    ``xradio.measurement_set.open_processing_set`` (cubevis issue #5), which
    also opens ``s3://`` URLs.  ``xarray-ms`` is not needed here.

    The interface is identical to ``MSv2Backend``.  The query, selection, and
    probe methods share the same signatures and return types.

    Parameters
    ----------
    path :
        Path to the ``*.ps.zarr`` directory (the Processing Set root).
    chunks :
        Dask chunk specification: forwarded to ``xarray.open_datatree``
        (``"zarr"`` reader), or applied with ``Dataset.chunk`` after xradio
        opens the store on its own chunks (``"xradio"`` reader).
        ``None`` uses ``{"time": 100, "baseline_id": 100}`` which matches
        the ``MSv2Backend`` default; ``{}`` keeps the store's chunks.
    reader :
        ``"zarr"`` or ``"xradio"``: which reader opens the store (see the
        module docstring).  ``None`` (default) uses
        ``$CUBEVIS_VISPLOT_MSV4_READER`` if set, else ``"zarr"``.  An
        unknown name raises ``ValueError`` here, not at ``open()``.
    data_group :
        Which MSv4 ``data_group`` to read visibility and flag data from.
        MSv4 stores can contain multiple copies of VISIBILITY/FLAG/WEIGHT/UVW
        (e.g. ``'base'`` for raw data, ``'imaging'`` for calibrated data, or
        pipeline-specific names like ``'VLASS_v3'``).  The ``data_group``
        attribute in the dataset specifies which variable names to use —
        for example ``{'correlated_data': 'VISIBILITY_CORRECTED', 'flag':
        'FLAG', 'weight': 'WEIGHT_IMAGING', 'uvw': 'UVW'}``.

        ``None`` (default) uses the first available data group if
        ``data_groups`` is present in ``ds.attrs``, or falls back to reading
        ``VISIBILITY`` / ``DATA`` / ``SPECTRUM`` directly by name if
        ``data_groups`` is absent (the xarray-ms-written store case).

        This is the one parameter that cannot be auto-detected: if a store
        has both raw and calibrated visibility arrays, the backend cannot
        know which one the caller wants.
    observation_mode :
        ``'interferometer'``, ``'single_dish'``, or ``'auto'`` (default).
        Controls which primary data variable and baseline dimension to expect:

        * ``'interferometer'``: VISIBILITY on ``[time, baseline_id, frequency,
          polarization]``.  Baseline-based queries (UV-coverage, antenna pair
          selection) are available.
        * ``'single_dish'``: SPECTRUM on ``[time, antenna_name, frequency,
          polarization]``.  Baseline-based queries return empty results.
        * ``'auto'``: detected at ``open()`` time by inspecting the first
          partition's dimensions.  If ``baseline_id`` is present it is
          interferometer; if ``antenna_name`` is present it is single dish.

        In practice ``'auto'`` is almost always the right choice.  An explicit
        value is useful when opening a store before the first partition's
        structure can be inspected (e.g. for schema validation tooling).
    """

    _DEFAULT_CHUNKS: dict = {"time": 100, "baseline_id": 100}

    #: Valid observation mode strings accepted at construction time.
    OBSERVATION_MODES = frozenset({"interferometer", "single_dish", "auto"})

    def __init__(
        self,
        path: str,
        chunks: Optional[dict] = None,
        data_group: Optional[str] = None,
        observation_mode: str = "auto",
        reader: Optional[str] = None,
    ) -> None:
        if observation_mode not in self.OBSERVATION_MODES:
            raise ValueError(
                f"observation_mode must be one of {sorted(self.OBSERVATION_MODES)}, "
                f"got {observation_mode!r}"
            )
        self._reader           = _resolve_reader(reader)
        self._path             = path
        self._chunks           = chunks if chunks is not None else self._DEFAULT_CHUNKS
        self._data_group       = data_group
        self._observation_mode = observation_mode
        self._datatree: Optional[xr.DataTree] = None
        # OPT-A: partition cache — populated at open(), cleared at close()
        self._partitions: list[xr.Dataset] = []
        # Resolved at open() time — 'interferometer' or 'single_dish'
        self._resolved_mode: Optional[str] = None
        self._lock = threading.Lock()

    # ------------------------------------------------------------------ #
    # Lifecycle                                                            #
    # ------------------------------------------------------------------ #

    def open(self) -> None:
        """Open the ``.ps.zarr`` store with the backend's reader:
        ``xarray.open_datatree`` (``"zarr"``) or
        ``xradio.measurement_set.open_processing_set`` (``"xradio"``).

        Idempotent — safe to call multiple times.

        Also builds the partition cache (``self._partitions``) and resolves
        ``self._resolved_mode`` (``'interferometer'`` or ``'single_dish'``)
        by inspecting the first partition's dimensions.

        Raises
        ------
        ImportError
            If ``zarr`` is not installed, or, for the ``"xradio"`` reader,
            ``xradio`` -- an explicit choice, so no silent fallback.
        RuntimeError
            If the store fails to open (wraps original error).
        """
        with self._lock:
            if self._datatree is not None:
                return
            if self._reader == "xradio":
                _check_xradio()
                opener = _open_processing_set
            else:
                _check_zarr()
                opener = _open_zarr_datatree
            log.debug("MSv4Backend: opening %s (%s reader)",
                      self._path, self._reader)
            try:
                self._datatree = opener(self._path, chunks=self._chunks)
            except Exception as exc:
                raise RuntimeError(
                    f"MSv4Backend failed to open {self._path!r}: {exc}"
                ) from exc
            # OPT-A: build partition cache — single walk at open time
            self._partitions = list(_collect_visibility_partitions(self._datatree))
            # Resolve observation mode
            self._resolved_mode = _resolve_observation_mode(
                self._observation_mode, self._partitions
            )

        n = len(self._partitions)
        log.debug(
            "MSv4Backend: opened — %d partition(s), mode=%s",
            n, self._resolved_mode,
        )
        if n == 0:
            log.warning("MSv4Backend: no visibility partitions in %s",
                        self._path)

    def close(self) -> None:
        """Release the open DataTree and clear the partition cache."""
        with self._lock:
            if self._datatree is not None:
                try:
                    self._datatree.close()
                except Exception:
                    pass
                finally:
                    self._datatree    = None
                    self._partitions  = []
                    self._resolved_mode = None
        # See XArrayReader._clear_lookup_caches's docstring -- hygiene,
        # not a correctness necessity (these hold no VISIBILITY data).
        self._clear_lookup_caches()

    def __enter__(self) -> "MSv4Backend":
        self.open()
        return self

    def __exit__(self, *_) -> None:
        self.close()

    # ------------------------------------------------------------------ #
    # Internal helpers                                                     #
    # ------------------------------------------------------------------ #

    def _require_open(self) -> xr.DataTree:
        dt = self._datatree
        if dt is None:
            raise RuntimeError(
                "MSv4Backend is not open.  Call open() or use as a "
                "context manager."
            )
        return dt



    _SUPPORTS_RASTER_CHANNEL_INDEX = True
    """Whether ``query_raster`` plots ``Axis.CHANNEL`` as a channel index.

    Named for the *raster path specifically*: ``query_columns`` (which
    the scatter uses) already returns a real channel index via
    ``_compute_axis_values``, so capability is per-path and a single
    backend-level flag made the two panels of one plotter disagree.

    ``True`` since 2026-08-18: ``query_raster`` relabels the frequency
    coordinate as a channel index (``to_channel_index``) when a single
    spectral window survives selection, so the values match the label.
    ``axis_info`` reads this to decide whether the single-window case may
    honestly report a channel index.

    Set to ``False`` to fall back to plotting frequency under a
    substituted label -- the behaviour before the relabelling existed.

    Channel number is CASA's public selection key, not an internal
    index: an RFI spike found in the plot is acted on with
    ``flagdata(spw='0:137~139')``, and edge-channel and bandpass work are
    channel-domain by nature.  It is worth implementing -- see the
    handoff -- and flipping this flag is what turns it on here.
    """

    def axis_info(self, axis, selection=None, query="columns"):
        """Resolve *axis* for *selection*, substituting where necessary.

        ``Axis.CHANNEL`` is the case that matters.  ``_axis_to_dim`` maps
        it to the ``"frequency"`` dimension, the same as
        ``Axis.FREQUENCY``, and ``query_raster`` takes its extent from
        that coordinate -- so before this method existed, selecting
        CHANNEL produced an axis labelled "Channel" with ticks in Hz.
        Correct picture, wrong label.

        A channel index is unique *within* a partition but not across
        them: with four SPWs there are four channels numbered 5, and
        ``query_raster`` concatenates partitions.  Frequency has no such
        problem -- globally unique, monotonic, and it orders the
        partitions correctly -- so the backend plots frequency and must
        say so rather than leaving the user to infer it from tick
        magnitudes.

        There is no global channel index available, and MSv4 deliberately
        has no notion of a global spectral axis (SPWs may differ in
        channel count and width, and may overlap).  Inventing one would
        break whenever ``partition_schema`` or a selection changed, and it
        is not needed for flagging: frequency inverts exactly to
        ``(partition, local channel index)`` via a lookup in that
        partition's ``frequency`` coordinate, and ``FlagDB`` already
        stores coordinate ranges rather than indices.

        The partition count must come from the iteration, not from
        ``len(selection.spw)``: a non-default partition schema splitting
        by scan or field yields several partitions within one SPW, and
        their frequency coordinates would be identical.
        """
        info = super().axis_info(axis, selection, query)
        try:
            dim = _axis_to_dim(axis, self._baseline_dim)
        except ValueError:
            # Derived axes have no dimension; that is not an error here.
            dim = ""

        if axis is not Axis.CHANNEL:
            return AxisInfo(axis=info.axis, requested=info.requested,
                            dim=dim, is_index=info.is_index)

        parts = list(self._iter_visibility_partitions(selection))
        # Count distinct SPWs, NOT partitions.  Channel numbering is a
        # property of the spectral window, so partitions that share an
        # SPW share its frequency coordinate exactly and its channel
        # numbering is identical -- several partitions carrying one SPW
        # is completely unambiguous.  Partition schemas routinely split
        # on other keys: MSv2's default is
        # ["DATA_DESC_ID", "OBSERVATION_ID"], and a multi-field MS then
        # yields several partitions per SPW.  Counting partitions here
        # substituted frequency for datasets where the channel index was
        # perfectly well defined.
        spw_ids = {self._partition_spw_id(ds) for ds in parts}
        spw_ids.discard(None)
        n_spws = len(spw_ids)

        if n_spws > 1:
            return AxisInfo.substituted(
                Axis.CHANNEL, Axis.FREQUENCY, dim=dim,
                note=("channel index is not unique across the "
                      + str(n_spws) + " selected spectral windows; showing "
                      "frequency. Select a single spw to plot channel "
                      "number."),
            )

        if n_spws == 0:
            # No partition declared an SPW id, so uniqueness is
            # unknowable.  Substitute rather than claim a channel index
            # that might span several windows -- the same tolerance
            # _spw_selected applies in the opposite direction, where
            # keeping an undeclared partition is the safe choice.
            return AxisInfo.substituted(
                Axis.CHANNEL, Axis.FREQUENCY, dim=dim,
                note=("spectral window is not declared by this dataset, so "
                      "channel numbering cannot be shown to be unique; "
                      "showing frequency."),
            )

        if query == "raster" and not self._SUPPORTS_RASTER_CHANNEL_INDEX:
            # One partition, so the index *would* be unambiguous -- but
            # query_raster still resolves Axis.CHANNEL through
            # _axis_to_dim to the "frequency" dimension and takes its
            # extent from ds.coords["frequency"].  Labelling this axis
            # "Channel" while the ticks carry Hz is the original defect,
            # reasserted more confidently.  Substitute until the values
            # follow the label; flipping _SUPPORTS_CHANNEL_INDEX is then
            # the only change needed here.
            return AxisInfo.substituted(
                Axis.CHANNEL, Axis.FREQUENCY, dim=dim,
                note=("the raster path does not yet plot a channel index; "
                      "showing frequency.  Scatter panels can plot "
                      "channel number."),
            )

        # Unambiguous, and the backend plots the index.  Carry the spw so
        # the number is never orphaned from the scope it indexes into --
        # "Channel 137" is ambiguous, "Channel (spw 0)" is what a user
        # retypes as spw='0:137'.
        spw_id = next(iter(spw_ids)) if spw_ids else None

        # Qualifier wording follows the kind, and the kind must be read
        # rather than assumed.  This branch hardcoded "spw {id}", so it
        # would label a spectral window *name* as
        # "spw ALMA_RB_07#BB_2#SW-01#FULL_RES" -- the same mislabelling
        # §8.11 fixed in MSv2 and never applied here, because MSv4 was
        # assumed always to carry a numeric id.  It does not: xarray-ms
        # 0.5.6 provides only the name.
        #
        # A name is self-describing and takes no prefix; a numeric id
        # needs one, because "137" alone says nothing about what it
        # indexes.
        kinds = {self._partition_spw_ident(ds)[1] for ds in parts}
        kinds.discard("none")
        kind = kinds.pop() if len(kinds) == 1 else None
        if spw_id is None:
            context = None
        elif kind == "name":
            context = str(spw_id)
        elif kind in ("spw", "ddid"):
            context = f"{kind} {spw_id}"
        else:
            # Partitions disagree about how they identify their window;
            # say nothing rather than pick one and be wrong about the rest.
            context = None

        return AxisInfo.direct(
            Axis.CHANNEL, dim=dim, is_index=True, context=context,
        )

    @staticmethod
    def _partition_spw_ident(ds):
        """``(identity, kind)`` for the partition's spectral window.

        *kind* is ``"spw"`` (a numeric id, directly usable as CASA's
        ``spw=``), ``"ddid"`` (a DATA_DESC_ID -- **not** the same number,
        it indexes DATA_DESCRIPTION, a (spw, polarization setup) pair),
        ``"name"`` (the spectral window name), or ``"none"``.

        Lookup order, and why it ends where it does:

        1. ``ds.attrs["spectral_window_id"]`` -- xradio-written stores.
        2. ``ds.attrs["DATA_DESC_ID"]`` -- some stores; reported as
           ``"ddid"`` so a caller never prints it as an spw.
        3. ``ds.frequency.attrs["spectral_window_name"]`` -- what
           **xarray-ms 0.5.6 actually provides**.  Verified 2026-08-18 on
           a real MS: ``ds.attrs`` carries none of the above, and the only
           spectral identity in the MSv4 view is the name
           (``'ALMA_RB_07#BB_2#SW-01#FULL_RES'``).

        **The numeric id is therefore not always obtainable.** Turning a
        name into CASA's ``spw=N`` needs a NAME -> row lookup in the MS's
        SPECTRAL_WINDOW subtable, which this backend cannot reach.  That
        is why FlagDB keys on *frequency ranges*: exact, always available,
        and they survive the ``split``/``mstransform`` renumbering that
        would invalidate an id anyway.
        """
        spw_id = ds.attrs.get("spectral_window_id")
        if spw_id is not None:
            return int(spw_id), "spw"
        ddid = ds.attrs.get("DATA_DESC_ID")
        if ddid is not None:
            return int(ddid), "ddid"
        freq = ds.coords.get("frequency") if hasattr(ds, "coords") else None
        if freq is not None:
            name = getattr(freq, "attrs", {}).get("spectral_window_name")
            if name:
                return str(name), "name"
        return None, "none"

    @staticmethod
    def _partition_channel_width(ds):
        """Channel width in Hz from ``frequency.attrs``, or ``None``.

        Stored as ``{"attrs": {...}, "data": 610351.5625}`` in xarray-ms
        0.5.6.  Exists so the uniform-width assumption behind treating
        channel index and frequency as affine can be *checked* rather
        than assumed -- an irregular or concatenated window breaks the
        affinity silently.
        """
        freq = ds.coords.get("frequency") if hasattr(ds, "coords") else None
        if freq is None:
            return None
        cw = getattr(freq, "attrs", {}).get("channel_width")
        if isinstance(cw, dict):
            cw = cw.get("data")
        try:
            return float(cw) if cw is not None else None
        except (TypeError, ValueError):
            return None


    @classmethod
    def _partition_spw_id(cls, ds):
        """Bare identity for grouping and filtering; kind discarded.

        Callers that *display* the value must use
        ``_partition_spw_ident`` and branch on the kind -- a DATA_DESC_ID
        printed as "spw 3" names something ``spw='3'`` does not select.
        """
        ident, _kind = cls._partition_spw_ident(ds)
        return ident

    def _spw_selected(self, ds, selection) -> bool:
        """Whether *ds* passes *selection*'s SPW filter.

        A partition that declares no SPW id is **kept**: refusing to plot
        data because a store omits an optional attribute would be a worse
        failure than plotting slightly more than asked for, and
        ``metadata()`` has the same tolerance when collecting ``spw_ids``.
        """
        if selection is None or getattr(selection, "spw", None) is None:
            return True
        ident, kind = self._partition_spw_ident(ds)
        if ident is None:
            return True
        # Compare identities directly, whatever kind they are.
        # ``SelectionSpec.spw`` holds whatever ``_partition_spw_ident``
        # returns -- a numeric id where the store provides one, otherwise
        # the spectral window *name* -- so a name selects a name.  An
        # earlier version bailed out on names because the field was
        # assumed to hold parsed integers; that made SPW filtering a
        # silent no-op on every xarray-ms store (see the handoff).
        wanted = set(selection.spw)
        if ident in wanted:
            return True
        # A caller may still supply a name where the store reports an id,
        # or the reverse, if it resolved against different metadata.
        # Compare stringified as a last resort rather than dropping the
        # partition, which would silently show *less* data than asked
        # for -- the worse of the two failure directions.
        if str(ident) in {str(w) for w in wanted}:
            return True
        return False

    def _iter_visibility_partitions(
        self, selection=None
    ) -> Iterator[xr.Dataset]:
        """Yield each cached visibility partition Dataset.

        When *selection* carries an ``spw`` constraint, partitions whose
        SPW is not listed are skipped entirely.  Filtering here rather
        than in ``_apply_selection`` is deliberate: SPW is a *partition*
        property in MSv4, not a dimension within one, so skipping avoids
        reading the partition at all.

        SPW selection was silently ignored before 2026-08: the field
        existed on ``SelectionSpec``, ``VisibilityPlotter.__init__``
        accepted ``spw=``, ``_parse_spw_string`` converted it to ids, and
        ``_build_selection`` populated ``SelectionSpec.spw`` -- and then
        no backend ever read it.  ``visplot(ms=..., spw='0')`` plotted
        every SPW, with no error and no warning.

        Callers that must see the whole store regardless of selection --
        ``metadata()``, and MSv2's ``open()`` -- pass no *selection* and
        are unaffected.

        After ``open()``, simply iterates ``self._partitions`` — a Python
        list of ``xr.Dataset`` objects — avoiding repeated DataTree subtree
        walks (OPT-A).

        Falls back to a live DataTree walk if called before the cache is
        populated (e.g. from within ``open()`` itself before the cache is
        ready), preserving the same behaviour as the original implementation.
        """
        held = self._preloaded_partitions(selection)       # read once, split (G3)
        if held is not None:
            yield from (ds for ds in held if self._spw_selected(ds, selection))
            return
        if self._partitions:
            source = iter(self._partitions)
        else:
            # Fallback: live walk (only used transiently during open())
            source = _collect_visibility_partitions(self._require_open())

        n_total = n_kept = 0
        for ds in source:
            n_total += 1
            if not self._spw_selected(ds, selection):
                continue
            n_kept += 1
            yield ds

        if n_total and not n_kept:
            # Every partition filtered out.  Callers handle "no data"
            # gracefully, but silence here would look identical to an
            # empty selection range, so say which constraint emptied it.
            log.warning(
                "SPW selection %r matched none of the %d partitions in %s",
                getattr(selection, "spw", None), n_total, self._path,
            )

    @property
    def is_single_dish(self) -> bool:
        """True if this store contains single-dish (spectrum) data.

        Resolved at ``open()`` time.  Always ``False`` before ``open()``
        is called.
        """
        return self._resolved_mode == "single_dish"

    def _get_data_group(self, ds: xr.Dataset) -> Optional[dict]:
        """Return the resolved data_group dict for *ds*, or ``None``.

        Looks up ``ds.attrs['data_groups']`` and returns the entry for
        ``self._data_group``.  If ``self._data_group`` is ``None``, returns
        the first data group found.  Returns ``None`` if ``data_groups`` is
        absent from ``ds.attrs`` (xarray-ms written stores, which don't
        populate this attribute).
        """
        data_groups = ds.attrs.get("data_groups")
        if not data_groups:
            return None
        if self._data_group is not None:
            group = data_groups.get(self._data_group)
            if group is None:
                available = list(data_groups.keys())
                raise KeyError(
                    f"data_group {self._data_group!r} not found in partition.  "
                    f"Available: {available}"
                )
            return group
        # Default: first group (insertion order preserved in Python 3.7+)
        return next(iter(data_groups.values()))

    def _disk_flag_mask(self, ds: xr.Dataset) -> xr.DataArray:
        """Return boolean FLAG DataArray (True = flagged or nonzero bit).

        Respects ``data_group`` to select the correct FLAG variable.  The
        MSv4 FLAG can be bool, uint8, uint16, uint32, or uint64 (bit-field
        encoding of flag reasons); ``astype(bool)`` handles all cases
        uniformly — any nonzero value is treated as flagged.
        """
        group = self._get_data_group(ds)
        flag_name = group["flag"] if group and "flag" in group else "FLAG"
        if flag_name not in ds.data_vars:
            log.warning(
                "_disk_flag_mask: %r not in data_vars; falling back to 'FLAG'",
                flag_name,
            )
            flag_name = "FLAG"
        return ds[flag_name].astype(bool)

    def _resolve_vis(self, ds: xr.Dataset) -> xr.DataArray:
        """Return the correlated data DataArray for this partition.

        Respects ``data_group`` to select the correct variable.  Falls back
        through the standard MSv4 names in priority order when no
        ``data_groups`` attr is present:

        1. Variable named by ``data_group['correlated_data']`` (if set)
        2. ``VISIBILITY`` (interferometer, canonical MSv4 name)
        3. ``SPECTRUM``   (single dish, canonical MSv4 name)
        4. ``DATA``       (xarray-ms written stores using the MSv2 column name)
        """
        group = self._get_data_group(ds)
        if group and "correlated_data" in group:
            var_name = group["correlated_data"]
            if var_name in ds.data_vars:
                return ds[var_name]
            log.warning(
                "_resolve_vis: data_group variable %r not found; "
                "falling back to name-based search",
                var_name,
            )
        for name in ("VISIBILITY", "SPECTRUM", "DATA"):
            if name in ds.data_vars:
                return ds[name]
        raise KeyError(
            f"No correlated data variable found in partition with "
            f"dims={dict(ds.sizes)}.  Available: {list(ds.data_vars)}"
        )

    def _resolve_uvw(self, ds: xr.Dataset) -> xr.DataArray:
        """Return the UVW DataArray, respecting ``data_group``."""
        group = self._get_data_group(ds)
        uvw_name = group["uvw"] if group and "uvw" in group else "UVW"
        if uvw_name not in ds.data_vars:
            log.warning(
                "_resolve_uvw: %r not in data_vars; falling back to 'UVW'",
                uvw_name,
            )
            uvw_name = "UVW"
        return ds[uvw_name]
        """Return the VISIBILITY DataArray.

        MSv4 always names it ``VISIBILITY``.  Falls back to ``DATA`` for
        stores written by tools that use the MSv2 column name directly.
        """
        for name in ("VISIBILITY", "DATA"):
            if name in ds.data_vars:
                return ds[name]
        raise KeyError(
            f"No VISIBILITY or DATA variable in partition with "
            f"dims={dict(ds.sizes)}.  Available: {list(ds.data_vars)}"
        )

    def _uvdist_m(self, ds: xr.Dataset) -> xr.DataArray:
        """UV-distance in metres, shape (time, baseline_id).

        Raises ``NotImplementedError`` for single-dish data, which has no
        baselines or UVW coordinates.
        """
        if self.is_single_dish:
            raise NotImplementedError(
                "UV-distance is not defined for single-dish (spectrum) data: "
                "there are no baselines, only individual antenna pointings."
            )
        uvw = self._resolve_uvw(ds)
        u = uvw.sel(uvw_label="u")
        v = uvw.sel(uvw_label="v")
        return np.sqrt(u**2 + v**2)

    def _uvdist_lambda(self, ds: xr.Dataset) -> xr.DataArray:
        """UV-distance in wavelengths, shape (time, baseline_id, frequency)."""
        return self._uvdist_m(ds) * ds.coords["frequency"] / _C_MS

    def _uv_plane(self, ds: xr.Dataset, axis: Axis) -> xr.DataArray:
        """U or V (uvcoverage, 2026-12), as ``MSv2Backend._uv_plane``:
        metres, (time, baseline_id); or wavelengths at each channel's
        frequency, (time, baseline_id, frequency).  Lazy; UVW only.
        Single-dish data has no UVW: refused as for UV distance."""
        if self.is_single_dish:
            raise NotImplementedError(
                f"Axis.{axis.name} is not defined for single-dish data: "
                "there is no UVW.")
        label = "u" if axis in (Axis.U, Axis.U_LAMBDA) else "v"
        comp = self._resolve_uvw(ds).sel(uvw_label=label)
        if axis in (Axis.U_LAMBDA, Axis.V_LAMBDA):
            return comp * ds.coords["frequency"] / _C_MS
        return comp

    def _estimate_samples(
        self,
        ds: xr.Dataset,
        sel: SelectionSpec,
        n_quantities: int,
    ) -> int:
        """Estimate sample count for the adaptive pipeline decision."""
        n_time = _count_selected_time(ds, sel)
        n_bl   = _count_selected_baselines(ds, sel, self._baseline_dim)
        n_chan  = _count_selected_channels(ds, sel)
        return n_time * n_bl * n_chan * n_quantities

    @property
    def _baseline_dim(self) -> str:
        """The primary 'second dimension' name for the current observation mode.

        * Interferometer: ``"baseline_id"`` — antenna pairs
        * Single dish:    ``"antenna_name"`` — individual antennas

        This is the single point in the class where the two modes diverge for
        dimension naming.  All methods that need to reference this dimension
        should use this property rather than hardcoding ``"baseline_id"``.
        """
        return "antenna_name" if self.is_single_dish else "baseline_id"

    # ------------------------------------------------------------------ #
    # Selection  (OPT-C: chunk-aligned isel for range constraints)        #
    # ------------------------------------------------------------------ #

    def _apply_selection(
        self, ds: xr.Dataset, sel: SelectionSpec
    ) -> xr.Dataset:
        """Apply *sel* constraints via xarray isel.

        All selections reduce true array sizes (not just NaN-mask), matching
        ``MSv2Backend._apply_selection()`` exactly.

        OPT-C — two-step range selection for time and frequency:
        When ``sel.time_range`` is the only constraint on the time dimension
        (no field/scan name mask), the implementation first issues a
        chunk-aligned ``isel(time=slice(...))`` to load only the Zarr chunks
        that overlap the requested range, then applies an exact boolean mask
        within that reduced dataset to trim to the precise requested bounds.

        The two-step approach preserves the correctness invariant
        (``_apply_selection`` always returns exactly the requested range, not
        a chunk-boundary-expanded superset) while still keeping the Dask task
        graph simple: the slice tells Dask which chunks to read, and the mask
        runs cheaply on the already-narrowed in-memory/dask array.

        The same treatment applies to ``freq_range`` when ``channel_range`` is
        not also set.

        Antenna / baseline selection
        ----------------------------
        * **Interferometer**: ``sel.baselines`` selects exact antenna pairs
          from ``baseline_antenna1_name`` / ``baseline_antenna2_name``.
          ``sel.antenna_names`` selects all baselines that involve any of the
          named antennas.
        * **Single dish**: ``sel.baselines`` is ignored (no baselines exist).
          ``sel.antenna_names`` selects from the ``antenna_name`` dimension
          directly — it is an explicit per-antenna selection, not a baseline
          filter.
        """
        # UV range (HRS A1): the reference frequency is the window's own
        # centre, taken before any channel selection narrows it.
        uv_ref = (self._uv_ref_frequency(ds)
                  if getattr(sel, "uv_range", None) else None)

        # --- time dimension ---
        time_mask = None

        if "field_name" in ds.coords and sel.field_names is not None:
            m = ds.coords["field_name"].isin(sel.field_names)
            time_mask = m if time_mask is None else time_mask & m

        if "scan_name" in ds.coords and sel.scan is not None:
            m = ds.coords["scan_name"].isin(sel.scan)
            time_mask = m if time_mask is None else time_mask & m

        if sel.time_range is not None:
            t0, t1 = sel.time_range
            if time_mask is None and HAS_DASK:
                # OPT-C step 1: chunk-aligned read boundary — only loads relevant chunks
                t_coord = ds.coords["time"].values   # already numpy (pre-loaded)
                t_chunk = _get_chunk_size(ds, "time")
                ds = ds.isel(time=_chunk_aligned_range(t_coord, t0, t1, t_chunk))
                # OPT-C step 2: exact trim within the loaded chunks
                t_exact = (ds.coords["time"] >= t0) & (ds.coords["time"] <= t1)
                ds = ds.isel(time=t_exact.values)
            else:
                # Field/scan mask already in play — combine as boolean and apply together
                m = (ds.coords["time"] >= t0) & (ds.coords["time"] <= t1)
                time_mask = m if time_mask is None else time_mask & m

        if time_mask is not None:
            ds = ds.isel(time=time_mask.values)

        # --- frequency dimension ---
        if sel.freq_range is not None and sel.channel_range is None:
            f0, f1 = sel.freq_range
            f_coord = ds.coords["frequency"].values   # already numpy
            f_chunk = _get_chunk_size(ds, "frequency")
            # OPT-C step 1: chunk-aligned read boundary
            ds = ds.isel(frequency=_chunk_aligned_range(f_coord, f0, f1, f_chunk))
            # OPT-C step 2: exact trim
            f_exact = (ds.coords["frequency"] >= f0) & (ds.coords["frequency"] <= f1)
            ds = ds.isel(frequency=f_exact.values)
        elif sel.freq_range is not None and sel.channel_range is not None:
            # channel_range takes precedence; apply freq_range as exact bool
            f0, f1 = sel.freq_range
            freq_mask = (
                (ds.coords["frequency"] >= f0) &
                (ds.coords["frequency"] <= f1)
            )
            ds = ds.isel(frequency=freq_mask.values)

        if sel.channel_range is not None:
            c0, c1 = sel.channel_range
            ds = ds.isel(frequency=slice(c0, c1))

        # --- polarization dimension ---
        if sel.correlation is not None:
            pol_mask = ds.coords["polarization"].isin(sel.correlation)
            ds = ds.isel(polarization=pol_mask.values)

        # --- baseline / antenna dimension ---
        if self.is_single_dish:
            # Single dish: antenna_name is the second dimension.
            # sel.baselines is meaningless (no pairs) and is silently ignored.
            # sel.antenna_names selects individual antennas by name.
            if sel.antenna_names is not None and "antenna_name" in ds.coords:
                ant_vals = ds.coords["antenna_name"].values
                ant_set  = set(sel.antenna_names)
                ant_mask = np.isin(ant_vals, list(ant_set))
                ds = ds.isel(antenna_name=ant_mask)
        else:
            # Interferometer: baseline_id dimension with pair coords.
            _has_bl_coords = ("baseline_antenna1_name" in ds.coords and
                              "baseline_antenna2_name" in ds.coords)

            if sel.baselines is not None and _has_bl_coords:
                ant1 = ds.coords["baseline_antenna1_name"].values
                ant2 = ds.coords["baseline_antenna2_name"].values
                bl_mask = np.zeros(len(ant1), dtype=bool)
                for a1, a2 in sel.baselines:
                    bl_mask |= (ant1 == a1) & (ant2 == a2)
                ds = ds.isel(baseline_id=bl_mask)
            elif sel.antenna_names is not None and _has_bl_coords:
                ant1 = ds.coords["baseline_antenna1_name"].values
                ant2 = ds.coords["baseline_antenna2_name"].values
                ant_set = set(sel.antenna_names)
                bl_mask = np.isin(ant1, list(ant_set)) | np.isin(ant2, list(ant_set))
                ds = ds.isel(baseline_id=bl_mask)

        # --- autocorrelations (HRS, 2026-10-11) ---
        ds = self._apply_autocorr(ds, sel)

        # --- UV range (HRS A1): rows outside are made to look absent ---
        if uv_ref is not None or getattr(sel, "uv_range", None):
            ds = self._apply_uv_range(ds, sel.uv_range, uv_ref)

        return ds

    # ------------------------------------------------------------------ #
    # Metadata                                                             #
    # ------------------------------------------------------------------ #

    def metadata(self) -> dict:
        """Collect human-readable metadata from all visibility partitions.

        Reads only coordinate values (no VISIBILITY), so it is fast and
        does not trigger any large Dask computes.  Uses the partition cache
        (OPT-A) to avoid DataTree subtree walks.

        The returned dict is identical in structure for both interferometer and
        single-dish modes.  In single-dish mode ``n_baselines`` is replaced by
        the antenna count, and ``antenna_names`` is collected from the
        ``antenna_name`` dimension coordinate directly rather than from the
        ``baseline_antenna1/2_name`` pair coordinates.
        """
        self._require_open()

        scan_names:   set[str] = set()
        field_names:  set[str] = set()
        ant_names:    set[str] = set()
        spw_ids:      set = set()
        spw_detail:   dict = {}
        pol_labels:   set[str] = set()
        t_min = float("inf");  t_max = float("-inf")
        int_times: list = []
        f_min = float("inf");  f_max = float("-inf")
        n_baselines  = 0
        baselines:    dict = {}
        data_columns: set[str] = set()

        for ds in self._iter_visibility_partitions():
            _collect_string_coord(ds, "scan_name",  scan_names)
            _collect_string_coord(ds, "field_name", field_names)

            if self.is_single_dish:
                # Single dish: antennas are a direct dimension coordinate
                _collect_string_coord(ds, "antenna_name", ant_names)
                n_baselines = max(n_baselines, ds.sizes.get("antenna_name", 0))
            else:
                # Interferometer: antennas appear as pair coordinates on baseline_id
                _collect_string_coord(ds, "baseline_antenna1_name", ant_names)
                _collect_string_coord(ds, "baseline_antenna2_name", ant_names)
                n_baselines = max(n_baselines, ds.sizes.get("baseline_id", 0))
                # The pairs themselves, in the data's own orientation,
                # for the sidebar's Baseline table (see _baseline_meta).
                # Single dish (the branch above) has none.
                collect_baselines(ds, baselines)

            # Spectral window identity and per-window detail.
            #
            # Goes through _partition_spw_ident rather than reading
            # attrs directly: xarray-ms 0.5.6 puts the identity on the
            # *frequency coordinate* as a name, not in ds.attrs, so the
            # old attrs-only lookup reported no spectral windows at all
            # ("spws=0") on a perfectly ordinary MS.  With nothing to
            # list, the SPW control had nothing to filter by and
            # _spw_selected fell through to keeping every partition.
            ident, ident_kind = self._partition_spw_ident(ds)
            if ident is not None:
                spw_ids.add(ident)
                if ident not in spw_detail and "frequency" in ds.coords:
                    fv = np.asarray(ds.coords["frequency"].values,
                                    dtype=np.float64)
                    width = self._partition_channel_width(ds)
                    if fv.size:
                        # Bandwidth spans the channel *edges*, not the
                        # centres, so a single-channel window still has a
                        # non-zero width.
                        half = (width or 0.0) / 2.0
                        spw_detail[ident] = {
                            "id":             ident,
                            "kind":           ident_kind,
                            "name":           str(
                                ds.coords["frequency"].attrs.get(
                                    "spectral_window_name", "") or ""),
                            "n_channels":     int(fv.size),
                            "centre_freq_hz": float((fv.min() + fv.max()) / 2),
                            "bandwidth_hz":   float(
                                (fv.max() + half) - (fv.min() - half)),
                            "channel_width_hz": width,
                            "freq_min_hz":    float(fv.min()),
                            "freq_max_hz":    float(fv.max()),
                        }

            if "polarization" in ds.coords:
                pol_labels.update(
                    str(p) for p in ds.coords["polarization"].values
                )

            if "time" in ds.coords:
                t = ds.coords["time"].values
                t_min = min(t_min, float(t.min()))
                # Integration time (2026-10-12): for a single time typed in
                # the Time range box, also when the plotter is remote.
                _it = ds.coords["time"].attrs.get("integration_time") if "time" in ds.coords else None
                _it = _it.get("data") if isinstance(_it, dict) else _it
                try:
                    if _it and float(_it) > 0:
                        int_times.append(float(_it))
                except (TypeError, ValueError):
                    pass
                t_max = max(t_max, float(t.max()))

            if "frequency" in ds.coords:
                f = ds.coords["frequency"].values
                f_min = min(f_min, float(f.min()))
                f_max = max(f_max, float(f.max()))

            # Data column detection
            if "VISIBILITY" in ds.data_vars or "SPECTRUM" in ds.data_vars:
                data_columns.add("DATA")
            if "CORRECTED_DATA" in ds.data_vars:
                data_columns.add("CORRECTED")
            if "MODEL_DATA" in ds.data_vars:
                data_columns.add("MODEL")

        return {
            "scan_names":         sorted(scan_names),
            "field_names":        sorted(field_names),
            "antenna_names":      sorted(ant_names),
            "spw_ids":            sorted(spw_ids, key=lambda v: (isinstance(v, str), v)),
            "spws": [spw_detail[k] for k in
                     sorted(spw_detail, key=lambda v: (isinstance(v, str), v))],
            "correlation_labels": sorted(pol_labels),
            "time_range":         (t_min, t_max),
            "integration_time":   float(np.median(int_times)) if int_times else 0.0,
            "freq_range":         (f_min, f_max),
            "n_baselines":        n_baselines,
            "baselines":          baselines_to_meta(baselines),
            "data_columns":       sorted(data_columns),
        }

    # ------------------------------------------------------------------ #
    # Scatter / line mode query  (OPT-B: cross-partition fused compute)   #
    # ------------------------------------------------------------------ #

    def query_columns(
        self,
        xaxis: Axis,
        layers: list[ScatterLayerSpec],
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
    ) -> ScatterRenderResult:
        """Query, bin, and shade scatter layers; return a bounded render result.

        Mirrors ``MSv2Backend.query_columns`` exactly — same signature,
        same return type, same two-step structure (query via
        ``_query_columns_raw``, then bin+shade via ``_scatter_render``).
        See ``ScatterRenderResult``'s docstring in ``reader.py`` for the
        full rationale for this contract, and ``MSv2Backend.query_columns``
        for the parameter docs (identical here, including
        ``probe_grid_max_cells`` -- 2026-09 hover-probe redesign piece 2 --
        and ``ref_scale`` -- 2026-09 two-level rendering).
        """
        self._require_open()
        if not layers:
            raise ValueError("query_columns: layers must be non-empty")

        yaxes = [(lyr.y_axis, lyr.polarization) for lyr in layers]
        # Part 6 (2026-09): a "statistical" layer also needs the
        # Z-Score, decoupled from whatever its own y_axis is -- requested
        # here as an ADDITIONAL (axis, pol) key, reusing Slice 1's
        # existing Z-Score staging/finalization machinery completely
        # unchanged (see XArrayReader._finalize_zscore_frame), rather
        # than teaching the (axis, pol)-keyed cache itself about a
        # second, coloring-only shape of data under the SAME key a plain
        # continuous layer would use for the same (y_axis, pol) -- that
        # would make the cache ambiguous about which shape of DataFrame
        # a given key actually holds. A set, not a list, to de-duplicate
        # when multiple statistical layers share a polarization. Mirrors
        # MSv2Backend.query_columns' own identical handling exactly --
        # see that method's own comments for the full rationale.
        color_keys = {
            (Axis.Z_SCORE, lyr.polarization)
            for lyr in layers if lyr.coloring == "statistical"
        }
        all_keys = yaxes + [k for k in color_keys if k not in yaxes]
        # Part 6: frames come from the per-layer cache when this selection
        # was already read (a pan, zoom, recolor or export), else from disk.
        _t_ph = time.perf_counter()
        dataframes = self._query_columns_cached(xaxis, all_keys, selection)
        _reader_mod.phases_add("frames", time.perf_counter() - _t_ph)
        # uv coverage (uvcoverage slice 2): the mirror points (-u, -v),
        # appended after every cache -- the same visibilities drawn twice,
        # so extents, the canvas and the hover grid all follow.
        _uv_y = [lyr.y_axis for lyr in layers]
        if _uvc.mirror_on(xaxis, _uv_y, selection):
            dataframes = {k: _uvc.mirror_frame(df) for k, df in dataframes.items()}
        # Gaps closed (issue #36): X = Time or Frequency on the closed
        # axis the widget made from the selection's runs (reader.axis_runs).
        if x_runs and xaxis in (Axis.TIME, Axis.FREQUENCY):
            dataframes = _scatter_render.close_x_gaps(dataframes, x_runs)

        # Part 6: merge each statistical layer's own (y_axis, pol) frame
        # with its (Z_SCORE, pol) frame on the identity columns every
        # scatter frame already carries (time/baseline_id/frequency --
        # see _query_partition_scatter's hover-probe id-column addition),
        # giving a "color" column alongside "x"/"y" without the
        # (axis, pol) cache ever needing to know about it. A LEFT join,
        # not inner -- see MSv2Backend.query_columns' own identical
        # handling for the full rationale (a row missing from the
        # Z-Score population still gets plotted, just uncolored). Built
        # once per layer, used only for rendering below --
        # full_x_range/full_y_range above still read the plain, unmerged
        # frame.
        render_dataframes: list[Optional[pd.DataFrame]] = []
        for lyr in layers:
            base_df = dataframes.get((lyr.y_axis, lyr.polarization))
            if lyr.coloring != "statistical" or base_df is None or len(base_df) == 0:
                render_dataframes.append(base_df)
                continue
            color_df = dataframes.get((Axis.Z_SCORE, lyr.polarization))
            id_cols = [c for c in ("time", "baseline_id", "frequency")
                      if color_df is not None and c in base_df.columns and c in color_df.columns]
            if color_df is None or len(color_df) == 0 or not id_cols:
                merged = base_df.copy()
                merged["color"] = np.nan
            else:
                merged = base_df.merge(
                    color_df[id_cols + ["y"]].rename(columns={"y": "color"}),
                    on=id_cols, how="left",
                )
            render_dataframes.append(merged)

        x0_all, x1_all, y0_all, y1_all = [], [], [], []
        for lyr in layers:
            ext = self._frame_extent(dataframes.get((lyr.y_axis, lyr.polarization)))
            if ext is not None:
                x0_all.append(ext[0]); x1_all.append(ext[1])
                y0_all.append(ext[2]); y1_all.append(ext[3])
        # nonzero_span: a constant X or Y (one sample / one time / one
        # channel / constant quantity) gives a zero-width extent, which
        # datashader divides by -- see _scatter_render.nonzero_span.
        full_x_range = _scatter_render.nonzero_span(
            *((min(x0_all), max(x1_all)) if x0_all else (0.0, 1.0)))
        full_y_range = _scatter_render.nonzero_span(
            *((min(y0_all), max(y1_all)) if y0_all else (0.0, 1.0)))
        # uv coverage: equal scales on both axes, centred on (0, 0), for
        # the frame the plot is drawn in -- the full extent, so Plot and
        # Reset show it; a zoom is free (uvcoverage slice 2).
        if _uvc.uv_pair(xaxis, _uv_y) and x0_all:
            full_x_range, full_y_range = _uvc.equal_scale_ranges(
                full_x_range, full_y_range, width, height)

        xr_ = x_range if x_range is not None else full_x_range
        yr_ = y_range if y_range is not None else full_y_range
        x0, x1 = _scatter_render.nonzero_span(min(xr_), max(xr_))
        y0, y1 = _scatter_render.nonzero_span(min(yr_), max(yr_))

        # X = Time: no more columns than samples in view (#36): see
        # compute_canvas_size's x_step.
        x_step = self.scatter_x_step(selection, xaxis)
        canvas_w, canvas_h = _scatter_render.compute_canvas_size(
            dataframes, layers, x0, x1, y0, y1, width, height, x_step=x_step,
        )

        _t_ph = time.perf_counter()
        rendered = tuple(
            _scatter_render.render_layer(
                render_df, lyr,
                x0, x1, y0, y1, canvas_w, canvas_h, color_mode, full_y_range,
                probe_grid_max_cells=probe_grid_max_cells,
            )
            for lyr, render_df in zip(layers, render_dataframes)
        )
        _reader_mod.phases_add("bin", time.perf_counter() - _t_ph)

        ref_canvas_width = ref_canvas_height = None
        if ref_scale is not None:
            ref_canvas_width, ref_canvas_height = _scatter_render.reference_size(
                canvas_w, canvas_h, ref_scale, x0, x1, x_step)
            # Part 6: two-level rendering's Level-1 fast path is not yet
            # taught about "statistical" coloring -- see
            # MSv2Backend.query_columns' own identical comment for the
            # full rationale (building a reference for one now would
            # silently aggregate by the plotted Y column instead of the
            # color source on every subsequent pan/zoom).
            _t_ph = time.perf_counter()
            rendered = tuple(
                render if lyr.coloring == "statistical" else _dc_replace(
                    render,
                    reference=_scatter_render.build_layer_reference(
                        render_df, lyr,
                        x0, x1, y0, y1,
                        ref_canvas_width, ref_canvas_height, canvas_w, canvas_h,
                        color_mode, probe_grid_max_cells=probe_grid_max_cells,
                        x_step=x_step,
                    ),
                )
                for lyr, render, render_df in zip(layers, rendered, render_dataframes)
            )
            _reader_mod.phases_add("reference", time.perf_counter() - _t_ph)

        # Part 6 Slice 2 (2026-09): the per-antenna quantitative readout
        # -- mirrors MSv2Backend.query_columns' own identical handling
        # exactly (see that method's own comments for the full
        # eligibility rationale: SelectionSpec.antenna_names naming
        # exactly one antenna, and either y_axis == Axis.Z_SCORE
        # directly or coloring == "statistical").
        if selection.antenna_names is not None and len(selection.antenna_names) == 1:
            antenna_name = selection.antenna_names[0]
            with_summaries = []
            for lyr, render, render_df in zip(layers, rendered, render_dataframes):
                score_column = None
                if lyr.y_axis == Axis.Z_SCORE:
                    score_column = "y"
                elif lyr.coloring == "statistical":
                    score_column = "color"
                if (score_column is None or render_df is None
                        or score_column not in render_df.columns):
                    with_summaries.append(render)
                    continue
                threshold = (lyr.scaling_vmin if lyr.scaling_vmin is not None
                            else _scatter_render._DEFAULT_ZSCORE_THRESHOLD)
                summary = _scatter_render.compute_antenna_zscore_summary(
                    render_df[score_column].to_numpy(), antenna_name,
                    threshold=threshold,
                )
                with_summaries.append(_dc_replace(render, antenna_summary=summary))
            rendered = tuple(with_summaries)

        return ScatterRenderResult(
            x_range=full_x_range, y_range=full_y_range,
            canvas_width=canvas_w, canvas_height=canvas_h,
            layers=rendered,
            ref_canvas_width=ref_canvas_width, ref_canvas_height=ref_canvas_height,
            x_step=x_step,
        )

    def _query_columns_raw(
        self,
        xaxis: Axis,
        yaxes: list[tuple[Axis, str]],   # (Axis, polarization_label)
        selection: SelectionSpec,
    ) -> dict[tuple[Axis, str], pd.DataFrame]:
        """Return flat DataFrames for scatter mode, one per (axis, pol) pair.

        Internal step of ``query_columns`` (2026-09) -- unchanged since
        before that redesign; mirrors ``MSv2Backend._query_columns_raw``
        exactly, same signature, same return type, same adaptive
        pipeline logic. This eager, per-partition-concatenated
        DataFrame this builds was never the problem (see
        ``ScatterRenderResult``'s docstring in ``reader.py``), and stays
        exactly as it was. What changed is that this result no longer
        leaves this process -- ``query_columns`` now bins and shades it
        here instead of returning it directly.

        OPT-B: when the total sample count across all partitions exceeds
        ``_THRESH_FUSED``, all per-partition lazy arrays (y values for every
        requested axis×pol pair, plus x values) are collected first and then
        materialised with a single ``dask.compute(*all_lazy)`` call.  This
        lets Dask schedule reads from all partitions in parallel (Zarr is
        thread-safe) rather than computing them one by one.
        """
        self._require_open()

        # Collect selected partitions and estimate total sample count.
        # Each entry also carries that partition's scan lookup (2026-09
        # follow-up), computed here while the raw partition is still in
        # scope -- see _PartitionIdentity's docstring for why it must
        # be computed from the raw partition, not the selected `ds`.
        selected: list[tuple[xr.Dataset, Optional[_PartitionScanLookup]]] = []
        total_samples = 0
        for raw_ds in self._iter_visibility_partitions(selection):
            ds = self._apply_selection(raw_ds, selection)
            if ds.sizes.get("time", 0) == 0:
                continue
            scan_lookup = self._scan_lookup_for_partition(raw_ds)
            selected.append((ds, scan_lookup))
            total_samples += self._estimate_samples(ds, selection, len(yaxes))

        if not selected:
            return {key: pd.DataFrame({"x": [], "y": []}) for key in yaxes}
        # Refuse before reading what will not fit (2026-10-18).
        check_scatter_memory(total_samples, len(yaxes))

        use_fused    = HAS_DASK and total_samples >= _THRESH_FUSED
        use_parallel = HAS_DASK and total_samples >= _THRESH_PAR

        # How a Phase RMS / Coherence layer is windowed for this x axis
        # (HRS H2 slice 3); unused by other quantities.
        _stat = scatter_stat_spec(
            xaxis, getattr(selection, "stat_time_window", "auto"),
            getattr(selection, "stat_chan_window", "off"),
            getattr(selection, "detrend", True))

        if use_fused and len(selected) > 1 and _raw_view() != "none":
            # OPT-B: collect ALL lazy arrays across ALL partitions, compute once
            return self._query_all_partitions_scatter_fused(
                selected, xaxis, yaxes, stat=_stat,
            )
        else:
            # Per-partition path (serial, or single partition)
            partition_frames: dict[tuple[Axis, str], list[pd.DataFrame]] = {
                key: [] for key in yaxes
            }
            for ds, scan_lookup in selected:
                n_samp = self._estimate_samples(ds, selection, len(yaxes))
                fused_part = HAS_DASK and n_samp >= _THRESH_FUSED
                frames = self._query_partition_scatter(
                    ds, xaxis, yaxes,
                    use_fused=fused_part,
                    use_parallel=use_parallel,
                    scan_lookup=scan_lookup,
                    stat=_stat,
                )
                for key, df in frames.items():
                    if df is not None and len(df) > 0:
                        partition_frames[key].append(df)
            result = {}
            for key, frames in partition_frames.items():
                if frames:
                    df = pd.concat(frames, ignore_index=True)
                else:
                    df = pd.DataFrame({"x": [], "y": []})
                if key[0] == Axis.Z_SCORE and _raw_view() != "none":
                    df = self._finalize_zscore_frame(df)
                result[key] = df
            return result

    def _query_all_partitions_scatter_fused(
        self,
        selected: list[tuple[xr.Dataset, Optional[_PartitionScanLookup]]],
        xaxis: Axis,
        yaxes: list[tuple[Axis, str]],
        stat=None,
    ) -> dict[tuple[Axis, str], pd.DataFrame]:
        """Materialise all partition scatter data with one ``dask.compute()``.

        OPT-B core: builds the full list of lazy DataArrays across every
        partition, issues a single ``dask.compute(*all_lazy)`` so Dask can
        schedule all Zarr chunk reads in parallel, then ravels and filters
        each result into a DataFrame.

        Not every partition carries every polarization requested in
        ``yaxes`` -- see ``_query_partition_scatter`` for the full
        rationale (mirrored here since this is an independent code path,
        not a caller of that method).  ``yaxes`` is filtered down to
        each partition's locally-present polarizations before any lazy
        array for that partition is built; a partition missing every
        requested polarization contributes no ``all_lazy``/``layout``
        entries at all.  This also fixes the x-axis template, which
        previously always used ``yaxes[0]``'s polarization even for a
        partition that didn't carry it -- the template now comes from
        that partition's own first *locally-present* key instead.

        colorize-by-axis Part 2 (2026-09): this path is independent of
        ``_query_partition_scatter`` (see above), so it never picked up
        that method's hover-probe id-cols addition (2026-09 piece 2) --
        confirmed on real data: any selection wide enough to span
        multiple partitions and cross ``_THRESH_FUSED`` (routing here
        instead of the per-partition path) silently dropped
        ``time``/``baseline_id``/``frequency`` entirely, not just the
        new categorical columns Part 2 adds. Fixed here alongside the
        new columns rather than left half-working: both sets are
        per-row/per-partition data that this method was already reading
        selection/partition metadata for, so there is no separate "just
        the old bug" fix that wouldn't also touch this same code.
        ``layout`` entries now carry a tag (``"y"``/``"x"``/``"id"``) so
        the reconstruction below can tell all three apart in the single
        flat ``computed`` tuple, mirroring ``_query_partition_scatter``'s
        conditional-per-coordinate gate for which id columns exist.

        2026-09 follow-up: ``scan_name``/``baseline_antenna1_name``/
        ``baseline_antenna2_name`` no longer ride the broadcast above --
        see ``_query_partition_scatter``'s equivalent comment for why
        (a measured ~1.45s of near-identical fixed overhead in both
        pipelines on a modest test MS). Each ``selected`` entry now
        carries its partition's pre-built scan lookup alongside the
        dataset, computed by the caller while the raw partition was
        still in scope; antenna names come from the same MS-wide cached
        table ``_query_partition_scatter`` uses.
        """
        # Build flat list: [y00, y01, ..., y0K, x0, id0a, id0b, ..., y10, ...]
        # where each entry is tagged by its (partition_idx, tag, extra) in
        # `layout`, at the same position -- extra is the (axis, pol) key
        # for "y", None for "x", or the coordinate name for "id".
        all_lazy: list[xr.DataArray] = []
        layout: list[tuple[int, str, object]] = []
        # SPW identity, constant per partition -- no dask array needed,
        # same rationale as _query_partition_scatter's identical
        # addition (see that method's docstring).
        spw_by_partition: dict[int, object] = {}
        scan_lookup_by_partition: dict[int, Optional[_PartitionScanLookup]] = {}

        for p_idx, (ds, scan_lookup) in enumerate(selected):
            vis  = self._resolve_vis(ds)
            flag = self._flag_mask(ds)

            local_pols = ({str(p) for p in ds.coords["polarization"].values}
                          if "polarization" in ds.coords else set())
            yaxes_local = [key for key in yaxes if key[1] in local_pols]
            if not yaxes_local:
                continue

            # Part 6 Slice 1 (2026-09): Axis.Z_SCORE tagged "y" for its
            # real part (so it flows through the existing y_by_partition_
            # key reconstruction below unchanged) plus a new "zscore_imag"
            # tag for its imaginary part -- mirrors
            # _query_partition_scatter's staging (real/imaginary via the
            # existing Axis.REAL/Axis.IMAGINARY computation, finalized
            # once by XArrayReader._finalize_zscore_frame after this
            # method returns), adapted to this method's own flat
            # all_lazy/layout shape since this is an independent code
            # path, not a caller of that method (see this method's own
            # docstring above for why colorize-by-axis Part 2 needed the
            # same "independent path" treatment).
            for key in yaxes_local:
                axis, pol = key
                if axis == Axis.Z_SCORE:
                    all_lazy.append(self._lazy_quantity(vis, flag, Axis.REAL, pol))
                    layout.append((p_idx, "y", key))
                    all_lazy.append(self._lazy_quantity(vis, flag, Axis.IMAGINARY, pol))
                    layout.append((p_idx, "zscore_imag", key))
                else:
                    # stat= only where needed: see _query_partition_scatter.
                    _kw = {"stat": stat} if axis in STAT_QUANTITIES else {}
                    if axis in UV_PLANE_AXES:
                        _kw["ds"] = ds
                    lazy_y = self._lazy_quantity(vis, flag, axis, pol, **_kw)
                    all_lazy.append(lazy_y)
                    layout.append((p_idx, "y", key))
            # x — use a representative *locally-present* y to get the
            # right shape for broadcast (yaxes_local[0], guaranteed
            # present on this partition -- yaxes[0] is not). Z_SCORE
            # itself isn't a computable quantity via _lazy_quantity (see
            # that method's own NotImplementedError) -- REAL stands in
            # for it here, same shape as either part.
            template_axis, template_pol = yaxes_local[0]
            if (template_axis == Axis.Z_SCORE or template_axis in STAT_QUANTITIES
                    or template_axis in UV_PLANE_AXES):
                # Only the shape matters for the template.
                template_axis = Axis.REAL
            template = self._lazy_quantity(vis, flag, template_axis, template_pol)
            all_lazy.append(self._lazy_x_axis(ds, xaxis, template))
            layout.append((p_idx, "x", None))

            # id columns, one shared entry per partition (reused for
            # every key in that partition below), exactly like x above
            # -- see _query_partition_scatter's docstring for the full
            # per-column rationale, including why scan_name/antenna
            # names are deliberately *not* here anymore.
            for coord_name in ("time", "baseline_id", "frequency"):
                if coord_name in ds.coords:
                    all_lazy.append(
                        ds.coords[coord_name].broadcast_like(template)
                    )
                    layout.append((p_idx, "id", coord_name))
            # Small (~n_time-sized) integer array -- see
            # XArrayReader._scan_time_index's docstring. Rides the same
            # broadcast/compute/ravel/filter machinery as the id
            # columns above via all_lazy/layout, under a name no real
            # MS coordinate uses.
            scan_time_idx = self._scan_time_index(scan_lookup, ds)
            if scan_time_idx is not None:
                all_lazy.append(scan_time_idx.broadcast_like(template))
                layout.append((p_idx, "id", "__scan_time_idx"))

            spw_ident, _spw_kind = self._partition_spw_ident(ds)
            if spw_ident is not None:
                spw_by_partition[p_idx] = spw_ident
            scan_lookup_by_partition[p_idx] = scan_lookup

        if not all_lazy:
            return {key: pd.DataFrame({"x": [], "y": []}) for key in yaxes}

        # Single fused compute across all partitions
        computed = dask.compute(*all_lazy)

        # Reconstruct: group x / y / id arrays by partition (and, for y,
        # by key too), dispatching on each layout entry's tag.
        x_by_partition: dict[int, np.ndarray] = {}
        y_by_partition_key: dict[tuple[int, tuple], np.ndarray] = {}
        # Part 6 Slice 1: the imaginary half of a staged Z_SCORE key,
        # keyed the same way as y_by_partition_key -- see the comment
        # where "zscore_imag" entries get added to layout, above.
        zscore_imag_by_partition_key: dict[tuple[int, tuple], np.ndarray] = {}
        id_by_partition: dict[int, dict[str, np.ndarray]] = {}
        for (p_idx, tag, extra), value in zip(layout, computed):
            if tag == "x":
                x_by_partition[p_idx] = np.asarray(value)
            elif tag == "y":
                y_by_partition_key[(p_idx, extra)] = np.asarray(value)
            elif tag == "zscore_imag":
                zscore_imag_by_partition_key[(p_idx, extra)] = np.asarray(value)
            else:  # tag == "id"
                id_by_partition.setdefault(p_idx, {})[extra] = np.asarray(value)

        # Ravel, mask NaN, build DataFrames per key
        accumulator: dict[tuple, list[pd.DataFrame]] = {k: [] for k in yaxes}
        # MS-wide, memoized after the first call regardless of which
        # partition/selection triggered it -- see
        # XArrayReader._antenna_lookup_table's docstring.
        antenna_lookup = self._antenna_lookup_table()
        for p_idx in range(len(selected)):
            # A partition that carried none of the requested polarizations
            # has no x entry either (see the ``continue`` above).
            if p_idx not in x_by_partition:
                continue
            x_arr = x_by_partition[p_idx]
            id_arrs = id_by_partition.get(p_idx, {})
            spw_ident = spw_by_partition.get(p_idx)
            scan_lookup = scan_lookup_by_partition.get(p_idx)
            for key in yaxes:
                if (p_idx, key) not in y_by_partition_key:
                    continue
                y_arr = y_by_partition_key[(p_idx, key)]
                x_flat = x_arr.ravel()
                y_flat = y_arr.ravel()
                # broadcast x to y shape if needed (e.g. time-only x vs time×bl×freq y)
                if x_flat.shape != y_flat.shape:
                    x_flat = np.broadcast_to(x_arr, y_arr.shape).ravel()
                if key[0] == Axis.Z_SCORE:
                    # Part 6 Slice 1: y_flat here is actually the REAL
                    # part (staged under the "y" tag -- see the comment
                    # in the partition loop above); fold in its
                    # imaginary counterpart the same way x gets folded
                    # in, and stage both under __zscore_real/
                    # __zscore_imag instead of finishing as "y" -- the
                    # actual score is computed once, after this whole
                    # method returns, by
                    # XArrayReader._finalize_zscore_frame.
                    imag_arr = zscore_imag_by_partition_key.get((p_idx, key))
                    if imag_arr is None:
                        continue
                    imag_flat = imag_arr.ravel()
                    if imag_flat.shape != y_flat.shape:
                        imag_flat = np.broadcast_to(imag_arr, y_arr.shape).ravel()
                    ok = np.isfinite(x_flat) & np.isfinite(y_flat) & np.isfinite(imag_flat)
                else:
                    ok = np.isfinite(x_flat) & np.isfinite(y_flat)
                if ok.any():
                    if key[0] == Axis.Z_SCORE:
                        cols = {
                            "x": x_flat[ok],
                            "__zscore_real": y_flat[ok],
                            "__zscore_imag": imag_flat[ok],
                        }
                    else:
                        cols = {"x": x_flat[ok], "y": y_flat[ok]}
                    for cname, carr in id_arrs.items():
                        # Same broadcast-shape defensiveness as x above --
                        # an id column is a coordinate array, same shape
                        # concerns as x, not a derived quantity like y.
                        c_flat = carr.ravel()
                        if c_flat.shape != y_flat.shape:
                            c_flat = np.broadcast_to(carr, y_arr.shape).ravel()
                        cols[cname] = c_flat[ok]
                    # "polarization" always applies (this key's own pol);
                    # "spw" only when this partition declared an identity.
                    # See _query_partition_scatter's docstring for the
                    # degenerate-Correlation finding this carries forward.
                    # Part 6b (2026-09): every identity column as a small-integer
                    # Categorical in one call -- see
                    # XArrayReader._identity_categoricals.  "__scan_time_idx" is
                    # bookkeeping only, popped here.
                    scan_time_idx_col = cols.pop("__scan_time_idx", None)
                    cols.update(self._identity_categoricals(
                        scan_lookup, scan_time_idx_col, cols.get("baseline_id"),
                        spw_ident=spw_ident, pol=key[1], n=len(cols["x"]),
                    ))
                    accumulator[key].append(
                        pd.DataFrame(cols, copy=False)
                    )

        result = {
            key: (
                pd.concat(frames, ignore_index=True) if frames
                else pd.DataFrame({"x": [], "y": []})
            )
            for key, frames in accumulator.items()
        }
        # Part 6 Slice 1: finalize any staged Z_SCORE keys the same way
        # _query_columns_raw's own per-partition branch does -- this
        # method is called directly from there (see its docstring), not
        # through that branch, so it needs the same finalization call
        # applied to its own result before returning.
        for key in result:
            if key[0] == Axis.Z_SCORE:
                result[key] = self._finalize_zscore_frame(result[key])
        return result

    def _query_partition_scatter(
        self,
        ds: xr.Dataset,
        xaxis: Axis,
        yaxes: list[tuple[Axis, str]],
        *,
        use_fused: bool,
        use_parallel: bool,
        scan_lookup: Optional[_PartitionScanLookup] = None,
        stat=None,
    ) -> dict[tuple[Axis, str], pd.DataFrame]:
        """Build scatter DataFrames for a single partition.

        Mirrors ``MSv2Backend._query_partition_scatter`` exactly: not
        every partition carries every polarization requested in
        ``yaxes`` (an MS can split one nominal SPW across DDIDs with
        different correlation setups), so ``yaxes`` is filtered down to
        this partition's locally-present polarizations before any lazy
        array is built.  A partition missing every requested
        polarization contributes no keys at all; the caller's
        accumulator is pre-seeded with every key in the full,
        unfiltered ``yaxes``, so a missing key here just stays empty for
        this partition while other partitions that do carry it still
        contribute -- no polarization becomes globally unreachable.
        """
        vis  = self._resolve_vis(ds)
        flag = self._flag_mask(ds)

        local_pols = ({str(p) for p in ds.coords["polarization"].values}
                      if "polarization" in ds.coords else set())
        yaxes_local = [key for key in yaxes if key[1] in local_pols]
        if not yaxes_local:
            return {}

        # Part 6 Slice 1 (2026-09): mirrors MSv2Backend._query_partition_
        # scatter's identical staging exactly (same rationale -- Z-Score's
        # reference population is the whole selection, which this method
        # can't see, so only real/imaginary get staged here, under
        # "__zscore_real"/"__zscore_imag" instead of a final "y"; the
        # actual score is computed once, after concatenation, by
        # XArrayReader._finalize_zscore_frame, shared with MSv2Backend).
        # The only difference from that method is this backend's
        # _lazy_quantity (ds only for the uv-plane axes).
        lazy_y: dict[tuple[Axis, str], xr.DataArray] = {}
        lazy_zscore_imag: dict[tuple[Axis, str], xr.DataArray] = {}
        for axis, pol in yaxes_local:
            if axis == Axis.Z_SCORE:
                lazy_y[(axis, pol)] = self._lazy_quantity(vis, flag, Axis.REAL, pol)
                lazy_zscore_imag[(axis, pol)] = self._lazy_quantity(
                    vis, flag, Axis.IMAGINARY, pol,
                )
            else:
                # stat= only for the quantities that need it: tests (and
                # any subclass) replace _lazy_quantity with functions of
                # the original signature.
                _kw = {"stat": stat} if axis in STAT_QUANTITIES else {}
                if axis in UV_PLANE_AXES:
                    _kw["ds"] = ds
                lazy_y[(axis, pol)] = self._lazy_quantity(vis, flag, axis, pol,
                                                          **_kw)

        template = next(iter(lazy_y.values()))
        lazy_x   = self._lazy_x_axis(ds, xaxis, template)

        # Hover-probe redesign piece 2 (2026-09): native-coordinate
        # columns alongside x/y, broadcast to the same template shape --
        # mirrors MSv2Backend._query_partition_scatter's identical
        # addition exactly (same rationale, same conditional-per-
        # coordinate gate); see that method's comment for the full
        # explanation.
        #
        # colorize-by-axis Part 2 (2026-09) originally put "scan_name"/
        # "baseline_antenna1_name"/"baseline_antenna2_name" in this same
        # broadcast tuple too, mirroring MSv2Backend -- superseded by a
        # cached-lookup approach (2026-09 follow-up) for the same
        # performance reason; see MSv2Backend._query_partition_scatter's
        # equivalent comment for the measured overhead and the
        # replacement mechanism (shared in ``XArrayReader``, used
        # identically by both backends).
        lazy_id_cols: dict[str, xr.DataArray] = {}
        for coord_name in ("time", "baseline_id", "frequency"):
            if coord_name in ds.coords:
                lazy_id_cols[coord_name] = (
                    ds.coords[coord_name].broadcast_like(template)
                )

        # colorize-by-axis Part 2: SPW identity, constant across this
        # partition -- see MSv2Backend._query_partition_scatter's
        # identical addition for the full rationale (same method, same
        # docstring, mirrored on this backend per the class's existing
        # symmetry contract).
        spw_ident, _spw_kind = self._partition_spw_ident(ds)
        # MS-wide, memoized after the first call regardless of which
        # partition/selection triggered it -- see
        # XArrayReader._antenna_lookup_table's docstring.
        antenna_lookup = self._antenna_lookup_table()
        # Small (~n_time-sized, not full-grid-sized) integer array --
        # see XArrayReader._scan_time_index's docstring.
        scan_time_idx = self._scan_time_index(scan_lookup, ds)
        if scan_time_idx is not None:
            lazy_id_cols["__scan_time_idx"] = scan_time_idx.broadcast_like(template)

        if use_fused:
            id_col_names = list(lazy_id_cols.keys())
            zscore_keys  = list(lazy_zscore_imag.keys())
            all_lazy = (list(lazy_y.values()) + [lazy_x] +
                        [lazy_id_cols[c] for c in id_col_names] +
                        [lazy_zscore_imag[k] for k in zscore_keys])
            computed  = dask.compute(*all_lazy)
            n_y = len(lazy_y)
            y_computed = dict(zip(lazy_y.keys(), computed[:n_y]))
            x_computed = computed[n_y]
            n_id = len(id_col_names)
            id_computed = dict(zip(id_col_names, computed[n_y + 1 : n_y + 1 + n_id]))
            zscore_imag_computed = dict(zip(zscore_keys, computed[n_y + 1 + n_id:]))

            def _ravel_df(x_arr, y_arr, key) -> pd.DataFrame:
                x_flat = np.asarray(x_arr).ravel()
                y_flat = np.asarray(y_arr).ravel()
                if x_flat.shape != y_flat.shape:
                    x_flat = np.broadcast_to(np.asarray(x_arr), np.asarray(y_arr).shape).ravel()
                if key in zscore_imag_computed:
                    # Part 6 Slice 1: stage real/imag, not y -- see the
                    # comment where lazy_zscore_imag is built above.
                    imag_np = np.asarray(zscore_imag_computed[key])
                    imag_flat = imag_np.ravel()
                    if imag_flat.shape != y_flat.shape:
                        imag_flat = np.broadcast_to(imag_np, np.asarray(y_arr).shape).ravel()
                    ok = np.isfinite(x_flat) & np.isfinite(y_flat) & np.isfinite(imag_flat)
                    cols = {
                        "x": x_flat[ok],
                        "__zscore_real": y_flat[ok],
                        "__zscore_imag": imag_flat[ok],
                    }
                else:
                    ok = np.isfinite(x_flat) & np.isfinite(y_flat)
                    cols = {"x": x_flat[ok], "y": y_flat[ok]}
                for cname, carr in id_computed.items():
                    # Same broadcast-shape defensiveness as x above --
                    # an id column is a coordinate array, same shape
                    # concerns as lazy_x, not a derived quantity like y.
                    c_np = np.asarray(carr)
                    c_flat = c_np.ravel()
                    if c_flat.shape != y_flat.shape:
                        c_flat = np.broadcast_to(c_np, np.asarray(y_arr).shape).ravel()
                    cols[cname] = c_flat[ok]
                return pd.DataFrame(cols, copy=False)

            frames = {
                key: _ravel_df(x_computed, y_arr, key)
                for key, y_arr in y_computed.items()
            }
        else:
            # BUGFIX (2026-09) -- see MSv2Backend._query_partition_scatter's
            # identical fix for the full explanation (stack()/to_dataframe()
            # promoted id columns into the MultiIndex instead of leaving
            # them as columns, so [keep_cols] always raised KeyError once
            # any id column was requested -- confirmed on real MSv2 and
            # MSv4 data). Mirrors this backend's own fused branch's
            # shape-check defensiveness, since MSv4's fused _ravel_df has
            # it and MSv2's doesn't -- an existing, real divergence
            # between the two backends, not something to homogenize away
            # as part of this fix.
            x_c = lazy_x.compute()
            id_c = {c: arr.compute() for c, arr in lazy_id_cols.items()}
            zscore_imag_c = {k: arr.compute() for k, arr in lazy_zscore_imag.items()}
            frames = {}
            for key, lazy in lazy_y.items():
                y_c    = lazy.compute()
                y_flat = np.asarray(y_c).ravel()

                x_bc   = x_c.broadcast_like(y_c)
                x_flat = np.asarray(x_bc).ravel()
                if x_flat.shape != y_flat.shape:
                    x_flat = np.broadcast_to(np.asarray(x_bc), np.asarray(y_c).shape).ravel()

                if key in zscore_imag_c:
                    # Part 6 Slice 1: stage real/imag, not y.
                    imag_bc   = zscore_imag_c[key].broadcast_like(y_c)
                    imag_np   = np.asarray(imag_bc)
                    imag_flat = imag_np.ravel()
                    if imag_flat.shape != y_flat.shape:
                        imag_flat = np.broadcast_to(imag_np, np.asarray(y_c).shape).ravel()
                    ok = np.isfinite(x_flat) & np.isfinite(y_flat) & np.isfinite(imag_flat)
                    cols = {
                        "x": x_flat[ok],
                        "__zscore_real": y_flat[ok],
                        "__zscore_imag": imag_flat[ok],
                    }
                else:
                    ok   = np.isfinite(x_flat) & np.isfinite(y_flat)
                    cols = {"x": x_flat[ok], "y": y_flat[ok]}
                for cname, carr in id_c.items():
                    c_bc   = carr.broadcast_like(y_c)
                    c_np   = np.asarray(c_bc)
                    c_flat = c_np.ravel()
                    if c_flat.shape != y_flat.shape:
                        c_flat = np.broadcast_to(c_np, np.asarray(y_c).shape).ravel()
                    cols[cname] = c_flat[ok]
                frames[key] = pd.DataFrame(cols, copy=False)

        # colorize-by-axis Part 2: attach the constant-per-partition
        # columns to every key's frame, whichever branch above built it
        # -- mirrors MSv2Backend._query_partition_scatter's identical
        # addition exactly; see that method's comment for the full
        # rationale (including the degenerate-Correlation finding for
        # Part 3/4). scan_name/antenna names (2026-09 follow-up): via a
        # fast fancy-index lookup against columns already computed/
        # filtered above ("__scan_time_idx", "baseline_id"), not a
        # full-grid broadcast, and explicitly wrapped to avoid pandas
        # 3.0's expensive default string-dtype conversion -- see
        # MSv2Backend's identical comment and
        # XArrayReader._scan_time_index/_as_object_column's docstrings.
        for (_axis, _pol), _df in frames.items():
            # Part 6b (2026-09): every identity column -- scan, field,
            # baseline, both antennas, spw, polarization -- is a small-integer
            # Categorical built in one call (see
            # XArrayReader._identity_categoricals for the why and the numbers).
            # "__scan_time_idx" is bookkeeping only, popped here rather than
            # left in the DataFrame.
            idx = None
            if "__scan_time_idx" in _df.columns:
                idx = _df.pop("__scan_time_idx").to_numpy()
            for _name, _cat in self._identity_categoricals(
                scan_lookup, idx,
                _df["baseline_id"].to_numpy() if "baseline_id" in _df.columns else None,
                spw_ident=spw_ident, pol=_pol, n=len(_df),
            ).items():
                _df[_name] = _cat

        from . import reader as _rd
        if _rd._FLAG_VIEW.get() == "none":
            from ..flag_engine import annotate_raw_frames
            frames = annotate_raw_frames(self, ds, frames)
        return frames

    def _lazy_quantity(
        self,
        vis: xr.DataArray,
        flag: xr.DataArray,
        axis: Axis,
        pol: str,
        ds: Optional[xr.Dataset] = None,
        stat=None,
    ) -> xr.DataArray:
        """Return a lazy DataArray for the requested axis and polarization.

        ``ds`` (uvcoverage, 2026-12): the source Dataset, needed only for
        the uv-plane axes (``axes.UV_PLANE_AXES``), which come from UVW.
        Callers pass it only for those, as they pass ``stat`` only for
        the window statistics, so replacements of this method with the
        original four-argument signature (tests) keep working.  Until
        then this backend had no U/V-as-Y path at all, while the Y
        dropdown offered them: a NotImplementedError on MSv4 only.
        """
        vis_pol  = vis.sel(polarization=pol)
        flag_pol = flag.sel(polarization=pol)

        if axis in UV_PLANE_AXES:
            # As MSv2Backend._lazy_quantity: geometry, masked by flags.
            if ds is None:
                raise ValueError(
                    f"Axis.{axis.name} requires ds (the source Dataset) "
                    f"for the UVW array; pass ds= from the caller."
                )
            return self._uv_plane(ds, axis).broadcast_like(vis_pol).where(~flag_pol)

        if axis in STAT_QUANTITIES:
            # HRS H2 slice 3 (2026-10): Phase RMS / Coherence as a
            # scatter quantity -- see MSv2Backend._lazy_quantity.
            if stat is None:
                raise ValueError(
                    f"Axis.{axis.name} needs stat= (a ScatterStatSpec); "
                    f"the caller resolves it from the x axis.")
            return paint_phase_stat(vis_pol, flag_pol, axis, stat).where(~flag_pol)

        if axis == Axis.AMPLITUDE:
            q = xr.DataArray(
                da.absolute(vis_pol.data),
                coords={k: v for k, v in vis_pol.coords.items()},
                dims=vis_pol.dims,
                attrs=vis_pol.attrs,
            )
        elif axis == Axis.PHASE:
            q = xr.DataArray(
                da.angle(vis_pol.data) * (180.0 / np.pi),
                coords={k: v for k, v in vis_pol.coords.items()},
                dims=vis_pol.dims,
                attrs=vis_pol.attrs,
            )
        elif axis == Axis.REAL:
            q = vis_pol.real
        elif axis == Axis.IMAGINARY:
            q = vis_pol.imag
        else:
            raise NotImplementedError(
                f"Axis {axis} is not a supported scatter y-axis. "
                f"Use AMPLITUDE, PHASE, REAL, IMAGINARY, U, V, U (λ) or V (λ)."
            )

        return q.where(~flag_pol)

    def _lazy_x_axis(
        self,
        ds: xr.Dataset,
        xaxis: Axis,
        template: xr.DataArray,
    ) -> xr.DataArray:
        """Return a lazy x-axis DataArray broadcast to *template*'s shape.

        ``Axis.UVDIST``, ``Axis.UVDIST_LAMBDA``, ``Axis.U``, and ``Axis.V`` are not
        applicable in single-dish mode and raise ``NotImplementedError``
        immediately so the caller receives a clear message rather than a
        confusing KeyError from a missing UVW variable.
        """
        _UV_AXES = (Axis.UVDIST, Axis.UVDIST_LAMBDA) + tuple(UV_PLANE_AXES)
        if self.is_single_dish and xaxis in _UV_AXES:
            raise NotImplementedError(
                f"Axis.{xaxis.name} is not applicable for single-dish data: "
                "no UVW coordinates exist. Use Axis.TIME, Axis.FREQUENCY, "
                "or Axis.CHANNEL as the x-axis."
            )
        if xaxis == Axis.TIME:
            return ds.coords["time"].broadcast_like(template)
        elif xaxis == Axis.UVDIST:
            return self._uvdist_m(ds).broadcast_like(template)
        elif xaxis == Axis.UVDIST_LAMBDA:
            return self._uvdist_lambda(ds).broadcast_like(template)
        elif xaxis == Axis.FREQUENCY:
            return ds.coords["frequency"].broadcast_like(template)
        elif xaxis == Axis.CHANNEL:
            chan = xr.DataArray(
                np.arange(ds.sizes["frequency"]),
                dims=["frequency"],
            )
            return chan.broadcast_like(template)
        elif xaxis in UV_PLANE_AXES:
            return self._uv_plane(ds, xaxis).broadcast_like(template)
        else:
            raise NotImplementedError(
                f"Axis {xaxis} is not a supported scatter x-axis."
            )

    # ------------------------------------------------------------------ #
    # Raster mode query  (OPT-B: cross-partition fused compute)           #
    # ------------------------------------------------------------------ #

    def query_raster(
        self,
        y_dim: Axis,
        x_dim: Axis,
        quantity: Axis,
        selection: SelectionSpec,
        polarization: Optional[str] = None,
        max_cells: int = 2_000_000,
    ) -> tuple[xr.DataArray, tuple[float, float], tuple[float, float], bool]:
        """Return a computed 2D DataArray, coordinate extents, and decimation flag.

        Mirrors ``MSv2Backend.query_raster`` exactly — see that method's
        docstring for the full two-level rendering contract.

        OPT-B: all per-partition lazy 2D arrays (after reduction and optional
        per-partition decimation) are collected and then materialised with a
        single ``dask.compute(*all_lazy)`` so that Zarr reads across partitions
        execute in parallel.
        """
        self._require_open()

        y_name = _axis_to_dim(y_dim, self._baseline_dim)
        x_name = _axis_to_dim(x_dim, self._baseline_dim)

        lazy_arrs:  list[xr.DataArray] = []
        # Per-partition sample counts, for cells several partitions share.
        weight_fns: list = []
        all_x_vals: list[float]        = []
        all_y_vals: list[float]        = []
        # Frequency coordinates, for the Axis.CHANNEL relabelling below.
        freq_coords: list = []
        # Per-partition count of samples reduced per Z_SCORE cell.
        zscore_n_list: list = []
        # Whether any partition was strided to fit max_cells.
        any_partition_decimated = False

        for raw_ds in self._iter_visibility_partitions(selection):
            ds = self._apply_selection(raw_ds, selection)
            if ds.sizes.get("time", 0) == 0:
                continue

            if x_name in ds.coords:
                xv = ds.coords[x_name].values
                if np.issubdtype(xv.dtype, np.number):
                    all_x_vals.extend(coord_extent(xv))
            if y_name in ds.coords:
                yv = ds.coords[y_name].values
                if np.issubdtype(yv.dtype, np.number):
                    all_y_vals.extend(coord_extent(yv))

            if "frequency" in ds.coords:
                freq_coords.append(np.asarray(ds.coords["frequency"].values))

            arr = self._raster_2d(ds, y_dim, x_dim, quantity, polarization,
                                  averaging=getattr(selection, "averaging", DEFAULT_AVERAGING),
                                  baseline_combine=getattr(
                                      selection, "baseline_combine",
                                      DEFAULT_BASELINE_COMBINE),
                                  detrend=getattr(selection, "detrend", True),
                                  time_window=getattr(selection, "stat_time_window", "auto"),
                                  chan_window=getattr(selection, "stat_chan_window", "off"))
            if arr is not None:
                _n = arr.attrs.get('zscore_n_reduced')
                if _n is not None:
                    zscore_n_list.append(int(_n))
                # The true cell widths (integration time, channel width),
                # for a cell with no neighbour to take a width from
                # (raster_grid.cell_edges, issue #38).
                arr = with_cell_widths(arr, ds)
                arr, _dec = _decimate_agg(arr, y_name, x_name, max_cells)
                any_partition_decimated = any_partition_decimated or _dec
                lazy_arrs.append(arr)
                weight_fns.append(self._raster_weight(
                    ds, y_name, x_name, quantity, polarization,
                    _drop_non_raster_coords,
                    matrix=(self._matrix_fn(ds, y_name, x_name)
                            if _am.is_antenna_matrix(y_dim, x_dim) else None)))

        if not lazy_arrs:
            log.warning("query_raster: no data matched selection in %s",
                        self._path)
            empty = xr.DataArray(
                np.full((1, 1), np.nan, dtype=np.float32),
                dims=[y_name, x_name],
                coords={
                    y_name: np.array([0.0]),
                    x_name: np.array([0.0]),
                },
            )
            return empty, (0.0, 1.0), (0.0, 1.0), False

        # OPT-B: single fused compute across all partitions
        # Z_SCORE only (2026-09): same narrow "All-NaN slice encountered"
        # suppression as MSv2Backend's own query_raster, and for the same
        # reason -- see that method's own comment for the full rationale
        # (confirmed from a live traceback that this fires here, at
        # compute time, not inside _raster_2d's own lazy graph
        # construction, and that the result is already correct when it
        # does). Covers both the fused dask.compute() and the per-array
        # fallback below, since either can be taken depending on
        # partition count.
        # ...and a median over baselines (HRS H4), which meets the same
        # all-NaN slices (a cell flagged on every baseline) and is equally
        # right to leave them NaN.
        if (quantity == Axis.Z_SCORE or getattr(
                selection, "baseline_combine", None) == "median"):
            with warnings.catch_warnings():
                warnings.filterwarnings(
                    "ignore", message="All-NaN slice encountered",
                    category=RuntimeWarning,
                )
                if HAS_DASK and len(lazy_arrs) > 1:
                    computed_arrs = list(dask.compute(*lazy_arrs))
                else:
                    computed_arrs = [arr.compute() for arr in lazy_arrs]
        elif HAS_DASK and len(lazy_arrs) > 1:
            computed_arrs = list(dask.compute(*lazy_arrs))
        else:
            computed_arrs = [arr.compute() for arr in lazy_arrs]

        if len(computed_arrs) == 1:
            agg = computed_arrs[0]
        else:
            try:
                # Merge on the union of BOTH axes -- not xr.concat along
                # y, which stacks SPWs as extra time rows for Time x
                # Channel (see _raster_merge's module docstring).
                agg = merge_raster_partitions(
                    computed_arrs, y_name, x_name,
                    rule=combine_rule(quantity, getattr(
                        selection, "baseline_combine", DEFAULT_BASELINE_COMBINE)),
                    weights=weight_fns)
            except Exception as exc:
                log.warning("query_raster: could not concat partitions: %s", exc)
                agg = computed_arrs[0]

        if _am.is_antenna_matrix(y_dim, x_dim):
            # Antennas with no data leave the matrix; the rest are named.
            agg = _am.compact(agg, self._antenna_order())
        if all_x_vals:
            x_range = (min(all_x_vals), max(all_x_vals))
        else:
            if x_name in agg.coords:
                xv = agg.coords[x_name].values
                if np.issubdtype(xv.dtype, np.number):
                    x_range = (float(xv.min()), float(xv.max()))
                else:
                    # String dimension (e.g. antenna_name): use integer index range
                    x_range = (0.0, float(len(xv) - 1))
            else:
                x_range = (0.0, 1.0)
        if all_y_vals:
            y_range = (min(all_y_vals), max(all_y_vals))
        else:
            if y_name in agg.coords:
                yv = agg.coords[y_name].values
                if np.issubdtype(yv.dtype, np.number):
                    y_range = (float(yv.min()), float(yv.max()))
                else:
                    y_range = (0.0, float(len(yv) - 1))
            else:
                y_range = (0.0, 1.0)

        agg, is_decimated = _decimate_agg(agg, y_name, x_name, max_cells)
        # A partition strided in the loop above is decimation too.  Only
        # this final pass was reported until 2026-10-07, so a store with
        # one partition (or whose partitions each fitted after their own
        # striding) came back "not decimated" however much had been left
        # out, and the raster never asked for detail on zooming in.
        is_decimated = bool(is_decimated or any_partition_decimated)
        # Relabel the frequency axis as a channel index when asked, and
        # when a channel index is actually well defined.  Done *after*
        # the final decimation so the indices are true positions in the
        # original coordinate -- striding retains channels 0, 4, 8 ...,
        # and numbering those consecutively would produce an axis that
        # looks right and is wrong, precisely on zoomed-out views.
        #
        # The reference frequencies ride along in the agg's attrs so the
        # mapping stays invertible: the probe has to turn a channel range
        # back into Hz to look up fields, scans and antennas, and FlagDB
        # needs frequencies because they outlive spectral-window
        # renumbering.
        if x_dim is Axis.CHANNEL and channel_axis_is_unambiguous(freq_coords):
            agg = to_channel_index(agg, "x", freq_coords[0])
            x_range = (float(agg.coords[x_name].values.min()),
                       float(agg.coords[x_name].values.max()))
        elif y_dim is Axis.CHANNEL and channel_axis_is_unambiguous(freq_coords):
            agg = to_channel_index(agg, "y", freq_coords[0])
            y_range = (float(agg.coords[y_name].values.min()),
                       float(agg.coords[y_name].values.max()))

        if zscore_n_list:
            # Largest partition's count: the cutoff grows with n, so
            # the biggest reduction is the conservative choice when
            # partitions differ (e.g. different channel counts).
            agg.attrs = {**agg.attrs, 'zscore_n_reduced': max(zscore_n_list)}
        return agg, x_range, y_range, is_decimated

    def _raster_2d(
        self,
        ds: xr.Dataset,
        y_dim: Axis,
        x_dim: Axis,
        quantity: Axis,
        polarization: Optional[str],
        averaging: str = DEFAULT_AVERAGING,
        detrend: bool = True,
        baseline_combine: str = DEFAULT_BASELINE_COMBINE,
        time_window="auto",
        chan_window="off",
    ) -> Optional[xr.DataArray]:
        """Reduce a single partition to a lazy 2D DataArray for raster mode.

        Returns a lazy (not computed) DataArray.  The caller collects these
        across all partitions and issues a single ``dask.compute()`` (OPT-B).
        """
        _am.check_axes(y_dim, x_dim)
        if Axis.CORRELATION in (y_dim, x_dim):
            # Offered in the raster axis lists but never implemented:
            # everything below reduces ONE polarization, so there is no
            # correlation dimension left to put on an axis.  It used to
            # fail on the coordinate range instead ("ufunc 'minimum' did
            # not contain a loop..."); say what is actually wrong.
            raise NotImplementedError(
                "Correlation is not available as a raster axis yet. "
                "Choose Baseline, Time, Channel or Frequency (use the "
                "Correlation checkboxes to pick which is shown).")
        vis  = self._resolve_vis(ds)
        flag = self._flag_mask(ds)
        eit  = ds.get("EFFECTIVE_INTEGRATION_TIME")

        y_name = _axis_to_dim(y_dim, self._baseline_dim)
        x_name = _axis_to_dim(x_dim, self._baseline_dim)
        # HRS H7: the antenna matrix reduces everything but the baseline
        # (both raster dimensions set to it), then lays the baselines out
        # as a matrix (_finish_matrix below).
        matrix = _am.is_antenna_matrix(y_dim, x_dim)
        if matrix:
            mat_names = (y_name, x_name)
            y_name = x_name = self._baseline_dim

        if quantity == Axis.FLAG:
            # Padding (EFFECTIVE_INTEGRATION_TIME NaN) is excluded BEFORE
            # averaging.  Masking the reduced fraction afterwards (as before
            # 2026-09-28) re-broadcast it over (time, baseline) whenever
            # baseline was one of the reduced dims -- a TIME x FREQUENCY
            # Flag raster came back 3-D -- and let padded slots, which
            # xarray-ms marks flagged, inflate the fraction.
            f = flag.astype(float)
            if eit is not None:
                f = f.where(np.isfinite(eit))
            frac = f.mean(
                dim=[d for d in flag.dims if d not in (y_name, x_name)],
                skipna=True,
            )
            if eit is not None and all(d in frac.dims for d in eit.dims):
                frac = frac.where(np.isfinite(eit))
            if matrix:
                return _am.to_matrix(frac, ds, self._antenna_order(), *mat_names,
                                     bdim=y_name)
            return _drop_non_raster_coords(frac, y_name, x_name)

        if polarization is None:
            log.warning(
                "query_raster: polarization required for %s; "
                "defaulting to first available", quantity
            )
            polarization = str(ds.coords["polarization"].values[0])

        # Not every partition carries every polarization product -- see
        # MSv2Backend._raster_2d for the full rationale (mirrored here
        # exactly).  A partition missing the requested polarization
        # contributes nothing to this render rather than raising; other
        # partitions/selections that do carry it still render normally,
        # so no polarization becomes unreachable.
        # One product, or both parallel hands averaged (2026-10-18;
        # reader.select_polarization).
        _vf = select_polarization(vis, flag, polarization)
        if _vf is None:
            return None
        vis_pol, flag_pol = _vf

        if quantity == Axis.AMPLITUDE:
            q = xr.DataArray(
                da.absolute(vis_pol.data),
                coords={k: v for k, v in vis_pol.coords.items()},
                dims=vis_pol.dims,
                attrs=vis_pol.attrs,
            ).where(~flag_pol)
        elif quantity == Axis.PHASE:
            q = xr.DataArray(
                da.angle(vis_pol.data) * (180.0 / np.pi),
                coords={k: v for k, v in vis_pol.coords.items()},
                dims=vis_pol.dims,
                attrs=vis_pol.attrs,
            ).where(~flag_pol)
        elif quantity in STAT_QUANTITIES:
            # HRS H2 (2026-10): Phase RMS / Coherence are statistics OF
            # the reduction, not a per-sample quantity that is then
            # averaged, so there is nothing meaningful to build here.
            # A NaN placeholder of the right shape and coords keeps the
            # shared code below (reduce_dims, coord stripping) uniform;
            # reduce_phase_stat() replaces it.  With nothing to reduce
            # (one sample per cell) the placeholder is what is returned:
            # a scatter of one sample is undefined, and NaN says so.
            q = (vis_pol.real * np.nan).where(~flag_pol)
        elif quantity in DIFF_QUANTITIES:
            # HRS H2 (2026-10-07): difference from the mean of the other
            # samples in the same time window, per sample; reduced below
            # with a plain mean like Real/Imaginary.  See _raster_diff.
            q = diff_from_window_mean(vis_pol, flag_pol, quantity,
                                      time_window)
        elif quantity == Axis.REAL:
            q = vis_pol.real.where(~flag_pol)
        elif quantity == Axis.IMAGINARY:
            q = vis_pol.imag.where(~flag_pol)
        elif quantity == Axis.Z_SCORE:
            # Part 6 (2026-09): mirrors MSv2Backend._raster_2d's own
            # identical Z_SCORE branch -- see that method's own comments
            # for the full rationale (same formula as
            # compute_baseline_zscore, same per-axis-combination
            # guarantee of an unambiguous single-group reference
            # population). The one MSv4-specific difference: uses
            # self._baseline_dim, not a hardcoded "baseline_id" --
            # single-dish data has no baselines at all, and
            # self._baseline_dim already resolves to "antenna_name" for
            # it (see _axis_to_dim's own docstring just below), so the
            # Z-Score's reference population becomes "this antenna's own
            # samples" there instead, the same natural substitution
            # Axis.BASELINE itself already makes for every other purpose
            # in single-dish mode. Stays lazy, like every other branch
            # here (OPT-B computes everything together at the end) --
            # .median()/.max() on a dask-backed DataArray don't force
            # computation on their own.
            group_dim = self._baseline_dim
            real = vis_pol.real.where(~flag_pol)
            imag = vis_pol.imag.where(~flag_pol)
            if group_dim not in real.dims:
                log.warning(
                    "_raster_2d: Z_SCORE requires a %r dimension, not "
                    "present in this partition; skipping", group_dim,
                )
                return None
            per_group_dims = [d for d in real.dims if d != group_dim]
            dr = real - real.median(dim=per_group_dims, skipna=True)
            di = imag - imag.median(dim=per_group_dims, skipna=True)
            r = np.sqrt(dr ** 2 + di ** 2)
            scale = r.median(dim=per_group_dims, skipna=True)
            q = xr.where(
                scale > 0, r / scale * _scatter_render._ZSCORE_RAYLEIGH_CONST,
                np.nan,
            )
        else:
            raise NotImplementedError(
                f"Raster quantity {quantity.name} not supported. "
                f"Use AMPLITUDE, PHASE, REAL, IMAGINARY, PHASE_RMS, "
                f"COHERENCE, AMP_VDIFF, PHASE_DIFF, Z_SCORE, or FLAG."
            )

        reduce_dims = [d for d in q.dims if d not in (y_name, x_name)]
        # Nominal number of samples each output cell is reduced over
        # (product of the reduced dims' sizes, before flagging).
        # Only consumed for Z_SCORE -- see zscore_cell_cutoff().
        n_reduced = 1
        for _d in reduce_dims:
            n_reduced *= int(q.sizes[_d])
        if reduce_dims:
            if quantity == Axis.Z_SCORE:
                # Max, not mean -- see MSv2Backend._raster_2d's own
                # identical branch for the full rationale.
                q = q.max(dim=reduce_dims, skipna=True)
            elif quantity in (Axis.AMPLITUDE, Axis.PHASE):
                # HRS H1 (2026-10): Amplitude and Phase are reduced from
                # the complex visibility, not as mean(per-sample
                # quantity) -- the arithmetic mean of wrapped phases is
                # not a phase (+179 and -179 deg averaged to 0, not 180).
                # ``averaging`` picks vector (default) or scalar
                # (Amplitude = mean |V|, Phase = circular mean).  The
                # per-sample ``q`` built above is only what is shown
                # when there is nothing to reduce.  See _raster_average.
                # HRS H4 (2026-10-07): where the cell covers several
                # baselines, ``averaging`` applies within each and
                # ``baseline_combine`` says how they are then combined
                # (mean / median / max / coherent).
                q = reduce_amp_phase_baselines(
                    vis_pol, flag_pol, quantity, reduce_dims, averaging,
                    baseline_combine)
            elif quantity in STAT_QUANTITIES:
                pass        # reduced below, together with any windows
            else:
                # Mean; or, for the DIFF magnitudes with
                # baseline_combine="max", the largest baseline.
                q = reduce_plain_baselines(q, quantity, reduce_dims,
                                           baseline_combine)

        if quantity in STAT_QUANTITIES:
            # HRS H2: Phase RMS / Coherence.  Outside ``if reduce_dims``
            # because a window along a displayed axis (slice 2) gives a
            # cell something to take a statistic over even when nothing
            # is reduced -- the single-baseline Time x Channel waterfall.
            # With neither, there is one sample per cell and the NaN
            # placeholder built above is the honest answer.
            try:
                q = reduce_phase_stat(
                    vis_pol, flag_pol, quantity, reduce_dims, detrend,
                    time_window=time_window, chan_window=chan_window)
            except ValueError as exc:
                # Nothing to take a statistic over: a blank (all-NaN)
                # raster of the right shape.  The placeholder still has
                # the reduced dimensions; drop them.
                log.debug("_raster_2d: %s left blank: %s", quantity.name, exc)
                if reduce_dims:
                    q = q.isel({d: 0 for d in reduce_dims}, drop=True)

        if set(q.dims) != {y_name, x_name}:
            log.warning(
                "_raster_2d: unexpected dims %s after reduction "
                "(expected {%s, %s}); skipping partition",
                q.dims, y_name, x_name,
            )
            return None

        if matrix:
            out = _am.to_matrix(q, ds, self._antenna_order(), *mat_names, bdim=y_name)
            if out is not None and quantity == Axis.Z_SCORE:
                out.attrs = {**out.attrs, 'zscore_n_reduced': n_reduced}
            return out
        out = _drop_non_raster_coords(q, y_name, x_name).transpose(y_name, x_name)
        if quantity == Axis.Z_SCORE:
            # Part 6 (2026-09): how many samples the per-cell MAX was
            # taken over. The raster uses it to pick a cutoff that
            # holds the per-CELL false-alarm rate, not the per-sample
            # one (zscore_cell_cutoff). Rides in attrs, which the
            # remote wire format preserves.
            out.attrs = {**out.attrs, 'zscore_n_reduced': n_reduced}
        return out

    # ------------------------------------------------------------------ #
    # UV-coverage                                                          #
    # ------------------------------------------------------------------ #

    def query_uv_coverage(
        self,
        selection: SelectionSpec,
        include_conjugate: bool = True,
    ) -> pd.DataFrame:
        """Return a flat DataFrame of (u, v) points for UV-coverage plots.

        No VISIBILITY access — only UVW coordinates are read.
        NaN UVW values are dropped automatically.

        OPT-B: all per-partition UVW arrays are collected and materialised
        with a single ``dask.compute()`` when more than one partition is
        present.

        Single-dish note
        ----------------
        Single-dish data has no baselines or UVW coordinates, so UV-coverage
        is undefined.  This method returns an empty DataFrame in single-dish
        mode rather than raising an error, allowing calling code to handle the
        case gracefully (e.g. hiding the UV-coverage panel in the plotter).
        """
        self._require_open()

        if self.is_single_dish:
            log.info(
                "query_uv_coverage: returning empty result for single-dish "
                "store %s — no UVW coordinates exist for spectrum data.",
                self._path,
            )
            return pd.DataFrame({"x": [], "y": []})

        selected: list[xr.Dataset] = []
        for raw_ds in self._iter_visibility_partitions(selection):
            ds = self._apply_selection(raw_ds, selection)
            if ds.sizes.get("time", 0) > 0:
                selected.append(ds)

        if not selected:
            return pd.DataFrame({"x": [], "y": []})

        lazy_uvws = [self._resolve_uvw(ds) for ds in selected]
        if HAS_DASK and len(lazy_uvws) > 1:
            computed_uvws = list(dask.compute(*lazy_uvws))
        else:
            computed_uvws = [uvw.compute() for uvw in lazy_uvws]

        u_parts, v_parts = [], []
        for uvw in computed_uvws:
            u = uvw.sel(uvw_label="u").values.ravel()
            v = uvw.sel(uvw_label="v").values.ravel()
            finite = np.isfinite(u) & np.isfinite(v)
            if finite.any():
                u_parts.append(u[finite])
                v_parts.append(v[finite])

        if not u_parts:
            return pd.DataFrame({"x": [], "y": []})

        u_all = np.concatenate(u_parts)
        v_all = np.concatenate(v_parts)

        if include_conjugate:
            u_all = np.concatenate([u_all, -u_all])
            v_all = np.concatenate([v_all, -v_all])

        return pd.DataFrame({"x": u_all, "y": v_all})

    # ------------------------------------------------------------------ #
    # Flagging-safe threshold detection                                    #
    # ------------------------------------------------------------------ #

    def samples_per_pixel(
        self,
        y_dim: Axis,
        x_dim: Axis,
        selection: SelectionSpec,
        canvas_width: int,
        canvas_height: int,
    ) -> tuple[float, float]:
        """Return estimated (x_ratio, y_ratio) grid cells per canvas pixel.

        Uses the partition cache (OPT-A) for the iteration.
        ``Axis.BASELINE`` maps to ``"baseline_id"`` for interferometer data
        and ``"antenna_name"`` for single-dish data via ``_baseline_dim``.
        """
        self._require_open()

        x_name = _axis_to_dim(x_dim, self._baseline_dim)
        y_name = _axis_to_dim(y_dim, self._baseline_dim)

        total_x = total_y = 0
        for raw_ds in self._iter_visibility_partitions(selection):
            ds = self._apply_selection(raw_ds, selection)
            total_x = max(total_x, ds.sizes.get(x_name, 0))
            total_y = max(total_y, ds.sizes.get(y_name, 0))

        ratio_x = total_x / canvas_width  if canvas_width  > 0 else float("inf")
        ratio_y = total_y / canvas_height if canvas_height > 0 else float("inf")
        return ratio_x, ratio_y

    # ------------------------------------------------------------------ #
    # Scatter region probe (hover-probe redesign piece 3, click-to-exact) #
    # ------------------------------------------------------------------ #

    def probe_scatter_region(
        self,
        x_axis: Axis,
        yaxes: list[tuple[Axis, str]],
        selection: SelectionSpec,
        x_range: tuple[float, float],
        y_range: tuple[float, float],
        max_samples: int = 200_000,
    ) -> dict[tuple[Axis, str], dict]:
        """Exact per-sample identity spans for a scatter rectangle.

        Mirrors ``MSv2Backend.probe_scatter_region`` exactly, except this
        backend's ``_lazy_quantity`` takes ``ds`` only for the uv-plane
        axes (see ``_lazy_quantity`` above).
        See ``XArrayReader.probe_scatter_region`` for the full contract.

        Like ``probe_raster_pixel``/``identity_tables`` above, this does
        not special-case single-dish mode (``baseline_id`` is assumed) --
        a partition without that coordinate simply contributes no
        ``bl_range``/``bl_ids``, matching the pre-existing gap in those
        two methods rather than introducing a new one.
        """
        self._require_open()
        if not yaxes:
            raise ValueError("probe_scatter_region: yaxes must be non-empty")

        x0, x1 = min(x_range), max(x_range)
        y0, y1 = min(y_range), max(y_range)

        counts:      dict = {key: 0 for key in yaxes}
        too_many:    set  = set()
        t_lo:  dict = {}; t_hi:  dict = {}
        bl_lo: dict = {}; bl_hi: dict = {}
        bl_ids_seen: dict = {key: set() for key in yaxes}
        f_lo:  dict = {}; f_hi:  dict = {}

        def _update_range(lo_map, hi_map, key, lo, hi):
            if key not in lo_map:
                lo_map[key], hi_map[key] = lo, hi
            else:
                lo_map[key] = min(lo_map[key], lo)
                hi_map[key] = max(hi_map[key], hi)

        for raw_ds in self._iter_visibility_partitions(selection):
            if len(too_many) == len(yaxes):
                break

            ds = self._apply_selection(raw_ds, selection)
            if ds.sizes.get("time", 0) == 0:
                continue

            local_pols = ({str(p) for p in ds.coords["polarization"].values}
                          if "polarization" in ds.coords else set())
            local_keys = [k for k in yaxes
                          if k[1] in local_pols and k not in too_many]
            if not local_keys:
                continue

            vis  = self._resolve_vis(ds)
            flag = self._flag_mask(ds)

            for (yaxis, pol) in local_keys:
                key = (yaxis, pol)
                # stat= only for the quantities that need it: tests (and
                # any subclass) replace _lazy_quantity with functions of
                # the original signature.
                _kw = ({"stat": scatter_stat_spec(
                            x_axis, getattr(selection, "stat_time_window", "auto"),
                            getattr(selection, "stat_chan_window", "off"),
                            getattr(selection, "detrend", True))}
                       if yaxis in STAT_QUANTITIES else {})
                if yaxis in UV_PLANE_AXES:
                    _kw["ds"] = ds
                lazy_y = self._lazy_quantity(vis, flag, yaxis, pol, **_kw)
                lazy_x = self._lazy_x_axis(ds, x_axis, lazy_y)
                mask = ((lazy_x >= x0) & (lazy_x <= x1) &
                        (lazy_y >= y0) & (lazy_y <= y1))
                mask_c = mask.compute()
                n = int(mask_c.values.sum())
                if n == 0:
                    continue

                counts[key] += n
                if counts[key] > max_samples:
                    too_many.add(key)
                    continue

                if "time" in mask_c.dims:
                    other = [d for d in mask_c.dims if d != "time"]
                    t_reduced = (mask_c.any(dim=other).values if other
                                 else mask_c.values)
                    matched_t = ds.coords["time"].values[t_reduced]
                    if matched_t.size:
                        _update_range(t_lo, t_hi, key,
                                      float(matched_t.min()),
                                      float(matched_t.max()))

                if "baseline_id" in mask_c.dims and "baseline_id" in ds.coords:
                    other = [d for d in mask_c.dims if d != "baseline_id"]
                    bl_reduced = (mask_c.any(dim=other).values if other
                                  else mask_c.values)
                    matched_bl = ds.coords["baseline_id"].values[bl_reduced]
                    if matched_bl.size:
                        _update_range(bl_lo, bl_hi, key,
                                      float(matched_bl.min()),
                                      float(matched_bl.max()))
                        bl_ids_seen[key].update(int(b) for b in matched_bl)

                if "frequency" in mask_c.dims:
                    other = [d for d in mask_c.dims if d != "frequency"]
                    f_reduced = (mask_c.any(dim=other).values if other
                                 else mask_c.values)
                    matched_f = ds.coords["frequency"].values[f_reduced]
                    if matched_f.size:
                        _update_range(f_lo, f_hi, key,
                                      float(matched_f.min()),
                                      float(matched_f.max()))

        result: dict = {}
        for key in yaxes:
            if key in too_many:
                result[key] = {
                    "status":     "too_many_points",
                    "n_samples":  counts[key],
                    "t_range":    None, "bl_range": None, "bl_ids": None,
                    "freq_range": None,
                }
            elif counts[key] == 0:
                result[key] = {
                    "status":     "no_data",
                    "n_samples":  0,
                    "t_range":    None, "bl_range": None, "bl_ids": None,
                    "freq_range": None,
                }
            else:
                result[key] = {
                    "status":     "ok",
                    "n_samples":  counts[key],
                    "t_range":    (t_lo[key], t_hi[key]) if key in t_lo else None,
                    "bl_range":   (bl_lo[key], bl_hi[key]) if key in bl_lo else None,
                    "bl_ids":     (sorted(bl_ids_seen[key])
                                   if bl_ids_seen[key] else None),
                    "freq_range": (f_lo[key], f_hi[key]) if key in f_lo else None,
                }
        return result

    def identity_tables(
        self,
        selection: SelectionSpec,
        *,
        polarization: Optional[str] = None,
    ) -> IdentityTables:
        """Static per-selection identity tables. Mirrors
        ``MSv2Backend.identity_tables`` exactly -- same signature,
        same return type, same coordinate names (confirmed identical
        between the two backends via their existing
        ``probe_raster_pixel`` implementations). See ``IdentityTables``'s
        docstring in ``reader.py`` for the full rationale.
        """
        self._require_open()

        scans: dict[tuple[str, str], list] = {}
        baseline_antennas: dict[int, tuple[str, str]] = {}
        # Part 5b follow-up: baseline ids that actually have rows (see
        # IdentityTables.baselines_with_data); None = unknowable.
        with_data: Optional[set] = set()
        spw_freqs: dict = {}   # spw_id -> (frequencies ndarray, channel_width)

        for raw_ds in self._iter_visibility_partitions(selection):
            ds = self._apply_selection(raw_ds, selection)
            if ds.sizes.get("time", 0) == 0:
                continue

            if (polarization is not None and "polarization" in ds.coords
                    and not expand_polarization(
                        polarization, ds.coords["polarization"].values)):
                continue

            if ("scan_name" in ds.coords and "field_name" in ds.coords
                    and "time" in ds.coords):
                t  = ds.coords["time"].values
                sc = ds.coords["scan_name"].values.astype(str)
                fl = ds.coords["field_name"].values.astype(str)
                local = pd.DataFrame({"scan": sc, "field": fl, "t": t})
                grouped = local.groupby(["scan", "field"], sort=False)["t"] \
                                .agg(["min", "max"])
                for (s, f), row in grouped.iterrows():
                    key = (s, f)
                    lo, hi = float(row["min"]), float(row["max"])
                    if key not in scans:
                        scans[key] = [lo, hi]
                    else:
                        entry = scans[key]
                        entry[0] = min(entry[0], lo)
                        entry[1] = max(entry[1], hi)

            if ("baseline_antenna1_name" in ds.coords
                    and "baseline_id" in ds.coords):
                bl_ids = ds.coords["baseline_id"].values.astype(np.int64)
                ant1 = ds.coords["baseline_antenna1_name"].values.astype(str)
                ant2 = ds.coords["baseline_antenna2_name"].values.astype(str)
                uniq_ids, first_idx = np.unique(bl_ids, return_index=True)
                for bid, idx in zip(uniq_ids, first_idx):
                    bid_i = int(bid)
                    if bid_i not in baseline_antennas:
                        baseline_antennas[bid_i] = (
                            str(ant1[idx]), str(ant2[idx])
                        )
                if with_data is not None:
                    _ids = self._baseline_ids_with_data(ds)
                    if _ids is None:
                        with_data = None     # one unknowable partition -> no filtering
                    else:
                        with_data.update(int(b) for b in _ids)

            if "frequency" in ds.coords:
                key = self._partition_spw_id(raw_ds)
                if key is not None and key not in spw_freqs:
                    freqs = np.asarray(
                        ds.coords["frequency"].values, dtype=np.float64
                    ).copy()
                    width = self._partition_channel_width(raw_ds)
                    spw_freqs[key] = (freqs, width)

        scan_infos = tuple(
            ScanInfo(scan_name=k[0], field_name=k[1],
                     t_start=v[0], t_end=v[1])
            for k, v in scans.items()
        )
        spw_infos = tuple(
            SpwInfo(spw_id=k, frequencies=freqs, channel_width_hz=width)
            for k, (freqs, width) in spw_freqs.items()
        )
        return IdentityTables(
            scans=scan_infos,
            baseline_antennas=baseline_antennas,
            spws=spw_infos,
            baselines_with_data=(tuple(sorted(with_data))
                                 if with_data is not None else None),
            baseline_lengths=self._baseline_lengths(baseline_antennas),
        )

    # ------------------------------------------------------------------ #
    # Representation                                                        #
    # ------------------------------------------------------------------ #

    def __repr__(self) -> str:  # pragma: no cover
        status = "open" if self._datatree is not None else "closed"
        parts = [f"MSv4Backend({self._path!r}, {status}"]
        if status == "open":
            parts.append(f"{len(self._partitions)} partition(s)")
            parts.append(self._resolved_mode or "unknown mode")
        if self._data_group is not None:
            parts.append(f"data_group={self._data_group!r}")
        parts.append(f"reader={self._reader!r}")
        return ", ".join(parts) + ")"


# ======================================================================
# Module-level helpers
# ======================================================================

def _check_zarr() -> None:
    """Raise ImportError with a helpful message if zarr is absent."""
    try:
        import zarr  # noqa: F401
    except ImportError as exc:
        raise ImportError(
            "zarr is required for MSv4Backend.\n"
            "Install: pip install 'zarr>=2.10'\n"
            "See https://zarr.readthedocs.io/ for details."
        ) from exc


def _open_zarr_datatree(
    path: str,
    chunks: Optional[dict],
) -> xr.DataTree:
    """Open a Zarr DataTree, trying consolidated metadata first.

    The ``"zarr"`` reader (the default).

    Zarr stores produced by ``xarray-ms dt.to_zarr()`` write ``zarr.json``
    (Zarr V3 consolidated metadata) and those produced by xradio write
    ``.zmetadata`` (Zarr V2 consolidated metadata).  In both cases,
    ``consolidated=True`` lets xarray read a single metadata file instead
    of walking every array sub-directory, giving a 10–100× speedup on open
    for stores with many partitions.

    Falls back silently to the default open if the store does not have
    consolidated metadata or if the option is unsupported.
    """
    try:
        return xr.open_datatree(
            path,
            engine=_ZARR_ENGINE,
            chunks=chunks,
            consolidated=True,
        )
    except Exception:
        log.debug(
            "_open_zarr_datatree: consolidated open failed for %s; "
            "falling back to default open",
            path,
        )
        return xr.open_datatree(
            path,
            engine=_ZARR_ENGINE,
            chunks=chunks,
        )


def _check_xradio() -> None:
    """Raise ImportError with a helpful message if xradio (with the
    pieces its Processing Set reader needs: zarr, s3fs) is absent."""
    try:
        import zarr  # noqa: F401
        import xradio.measurement_set  # noqa: F401
    except ImportError as exc:
        raise ImportError(
            "xradio is required for MSv4Backend's \"xradio\" reader "
            f"(reader=\"xradio\" or {MSV4_READER_ENV}=xradio).\n"
            "Install: pip install 'cubevis[xradio]'  "
            "(or: pip install 'xradio[zarr]>=1.3'), or use the default "
            "\"zarr\" reader.\n"
            f"Import failed: {exc}"
        ) from exc


def _open_processing_set(
    path: str,
    chunks: Optional[dict],
) -> xr.DataTree:
    """Open an MSv4 Processing Set with ``xradio``, then apply *chunks*.

    The ``"xradio"`` reader (opt-in for now).
    ``xradio.measurement_set.open_processing_set`` is the RADPS-supported
    reader (cubevis issue #5).  It opens the store lazily with Dask arrays
    on the store's own Zarr chunks, handles local paths and ``s3://``
    URLs, and returns a DataTree with xradio's ``xr_ps`` / ``xr_ms``
    accessors available.  It opens xradio-written stores and the
    ``xarray-ms`` ``DataTree.to_zarr()`` stores the tests use alike.

    xradio takes no chunk specification, so *chunks* (the backend's
    ``chunks=``, ``{"time": 100, "baseline_id": 100}`` by default -- what
    ``MSv2Backend`` uses) is applied afterwards with ``Dataset.chunk`` on
    every node that has those dimensions.  Splitting a larger Zarr chunk
    this way reads it once and slices it, rather than once per Dask chunk.
    """
    from xradio.measurement_set import open_processing_set

    dt = open_processing_set(str(path))
    if not chunks:
        return dt

    def _rechunk(ds: xr.Dataset) -> xr.Dataset:
        mine = {d: c for d, c in chunks.items() if d in ds.dims}
        return ds.chunk(mine) if mine else ds

    return dt.map_over_datasets(_rechunk)


def _resolve_observation_mode(
    requested: str,
    partitions: list,
) -> str:
    """Resolve ``'auto'`` observation mode to ``'interferometer'`` or ``'single_dish'``.

    Detection is based on the primary dimension of the first partition:
    * ``baseline_id`` present → interferometer (VISIBILITY)
    * ``antenna_name`` present → single dish (SPECTRUM)

    If no partitions are available (empty store), defaults to
    ``'interferometer'``.  An explicit non-``'auto'`` value is returned
    unchanged.
    """
    if requested != "auto":
        return requested
    if not partitions:
        return "interferometer"
    ds = partitions[0]
    if "baseline_id" in ds.dims or "baseline_id" in ds.coords:
        return "interferometer"
    if "antenna_name" in ds.dims or "antenna_name" in ds.coords:
        return "single_dish"
    # Ambiguous — assume interferometer and warn
    log.warning(
        "_resolve_observation_mode: could not detect mode from dims %s; "
        "defaulting to 'interferometer'",
        list(ds.dims),
    )
    return "interferometer"


def _collect_visibility_partitions(dt: xr.DataTree) -> list:
    """Walk a DataTree once and return all visibility partition Datasets.

    Called once at ``open()`` to populate ``MSv4Backend._partitions``
    (OPT-A partition cache).

    Handles two structural variants:

    **xarray-ms style** (our test stores):
    Partition nodes sit directly in the DataTree and are identified by
    ``ds.attrs["type"] == "visibility"`` or by the presence of a
    VISIBILITY/SPECTRUM/DATA variable.

    **xradio-native style** (future RADPS-produced stores):
    Each partition is an ``ms_xdt`` node whose correlated data lives in
    a ``correlated_xds`` child.  The ``ms_xdt`` node itself may have
    ``attrs["type"] == "visibility"`` or its child ``correlated_xds``
    will have the actual VISIBILITY/SPECTRUM variable.  Both patterns
    are handled: if the node's own Dataset contains the data vars it is
    used directly; otherwise its ``correlated_xds`` child is checked.

    A node is a visibility partition when:
    * it has data (``node.has_data``),
    * its time dimension is non-empty, and
    * either ``attrs["type"] in ("visibility", "radiometer")``
      (canonical MSv4 marker — ``"radiometer"`` covers single-dish), or
      as a fallback for stores without the type attribute, it contains a
      VISIBILITY / SPECTRUM / DATA variable.
    """
    result: list = []
    for node in dt.subtree:
        if not node.has_data:
            continue
        ds = node.ds
        if ds.sizes.get("time", 0) == 0:
            continue
        node_type = ds.attrs.get("type", "")

        if node_type in ("visibility", "radiometer"):
            result.append(ds)
            continue

        # Fallback: check for correlated data variables by name
        _CORR_VARS = ("VISIBILITY", "SPECTRUM", "DATA")
        if node_type == "" and any(v in ds.data_vars for v in _CORR_VARS):
            result.append(ds)
            continue

        # xradio-native: check correlated_xds child node
        corr_child = None
        for child_name in getattr(node, "children", {}):
            if child_name == "correlated_xds":
                child_node = node[child_name]
                if child_node.has_data:
                    corr_child = child_node.ds
                break
        if corr_child is not None and corr_child.sizes.get("time", 0) > 0:
            if any(v in corr_child.data_vars for v in _CORR_VARS):
                result.append(corr_child)

    return result


def _get_chunk_size(ds: xr.Dataset, dim: str) -> Optional[int]:
    """Return the first chunk size along *dim* from any Dask-backed variable.

    Returns ``None`` if no Dask-backed variable with that dimension is found,
    or if ``dask`` is not installed.  Used by OPT-C to snap index bounds to
    Zarr chunk boundaries.
    """
    if not HAS_DASK:
        return None
    for var in ds.data_vars.values():
        if dim in var.dims and hasattr(var.data, "chunks"):
            idx = var.dims.index(dim)
            chunks = var.data.chunks[idx]
            if chunks:
                return int(chunks[0])
    return None


def _chunk_aligned_range(
    coord: np.ndarray,
    lo: float,
    hi: float,
    chunk_size: Optional[int],
) -> slice:
    """Return a ``slice`` covering [lo, hi] in *coord*, snapped to chunk boundaries.

    OPT-C: when ``chunk_size`` is known, the start index is snapped down to
    the nearest chunk boundary and the end index is snapped up, ensuring the
    resulting slice maps exactly onto whole Zarr chunks.  This keeps the Dask
    task graph simple (pure slice, no mask application) and avoids partial
    chunk reads.

    When ``chunk_size`` is ``None`` (unavailable), returns a plain index-range
    slice without snapping — behaviour is identical to the boolean-mask path
    but expressed as a slice for consistency.

    Parameters
    ----------
    coord :
        1D numpy array of coordinate values (already loaded; not dask-backed).
    lo, hi :
        Inclusive selection bounds in coordinate units.
    chunk_size :
        Number of elements per chunk along this dimension, or ``None``.

    Returns
    -------
    slice
        A ``slice(start, stop)`` suitable for ``ds.isel(dim=slice(...))``.
        ``stop`` is exclusive (standard Python convention).
    """
    start = int(np.searchsorted(coord, lo, side="left"))
    stop  = int(np.searchsorted(coord, hi, side="right"))

    if chunk_size is not None and chunk_size > 1:
        start = (start // chunk_size) * chunk_size
        stop  = min(
            ((stop + chunk_size - 1) // chunk_size) * chunk_size,
            len(coord),
        )
    else:
        # No snapping possible; clamp to valid range
        start = max(0, start)
        stop  = min(stop, len(coord))

    return slice(start, stop)


def _collect_string_coord(
    ds: xr.Dataset, name: str, target: set
) -> None:
    """Add unique non-empty string values of *name* from *ds* to *target*.

    Uses explicit key-in-mapping checks to avoid the xarray
    "truth value of array is ambiguous" ValueError.
    """
    if name in ds.coords:
        da = ds.coords[name]
    elif name in ds.data_vars:
        da = ds.data_vars[name]
    else:
        return
    vals = da.values if hasattr(da, "values") else da.compute().values
    target.update(str(v) for v in vals.ravel() if v)


def _drop_non_raster_coords(
    arr: xr.DataArray, y_name: str, x_name: str,
) -> xr.DataArray:
    """Strip every coordinate except the two the 2D raster actually needs.

    Mirrors ``msv2_backend._drop_non_raster_coords`` exactly — kept as a
    separate copy rather than shared, matching this project's existing
    convention of two independent (not base-classed) backend
    implementations that are allowed to diverge (§3.1c Rule 4) but are
    fixed in lockstep when the same defect is found in both, as here.
    See the msv2 copy's docstring for the full explanation; the short
    version: auxiliary display-label coordinates (e.g. antenna/baseline
    name strings riding on the baseline dimension) survive
    ``_raster_2d``'s reduction untouched, and ``query_raster()``'s
    ``xr.concat(..., join="outer")`` across partitions whose categorical-
    axis membership differs — which fields see which antennas differs in
    practice — then has to reconcile them, producing
    ``ufunc 'minimum' did not contain a loop with signature matching
    types (dtype('<U...')...)`` on a Field change/step. Confirmed as the
    root cause during I-1's manual round-trip testing, August 2026.

    Only ``y_name``/``x_name`` themselves are ever kept regardless of
    their own dtype — MSv4's ``baseline_dim`` can itself be
    ``"antenna_name"`` for single-dish data (see ``_axis_to_dim``), and
    that is an unrelated, pre-existing question this fix does not touch
    either way.
    """
    extra = [c for c in arr.coords if c not in (y_name, x_name)]
    return arr.drop_vars(extra) if extra else arr


def _axis_to_dim(axis: Axis, baseline_dim: str = "baseline_id") -> str:
    """Map an Axis enum value to its MSv4 dimension name.

    Parameters
    ----------
    axis :
        The axis to map.
    baseline_dim :
        The resolved second-dimension name — ``"baseline_id"`` for
        interferometer data or ``"antenna_name"`` for single-dish data.
        Callers should pass ``self._baseline_dim`` rather than hardcoding
        ``"baseline_id"``.  The default maintains backward compatibility for
        module-level use and tests.
    """
    _MAP = {
        Axis.TIME:        "time",
        Axis.BASELINE:    baseline_dim,   # mode-aware
        Axis.FREQUENCY:   "frequency",
        Axis.CHANNEL:     "frequency",
        Axis.CORRELATION: "polarization",
        # HRS H7: the antenna x antenna matrix (data/_antenna_matrix.py);
        # not dimensions of the data -- _raster_2d builds them.
        Axis.ANTENNA1:    "antenna1",
        Axis.ANTENNA2:    "antenna2",
    }
    dim = _MAP.get(axis)
    if dim is None:
        raise ValueError(
            f"Axis.{axis.name} does not correspond to a native MS dimension. "
            f"Supported: {[a.name for a in _MAP]}"
        )
    return dim


def _decimate_agg(
    agg: xr.DataArray,
    y_name: str,
    x_name: str,
    max_cells: int,
) -> tuple[xr.DataArray, bool]:
    """Stride a 2D agg DataArray to fit within ``max_cells`` cells."""
    n_y, n_x = agg.sizes[y_name], agg.sizes[x_name]
    total = n_y * n_x

    if total <= max_cells:
        return agg, False

    scale    = math.sqrt(total / max_cells)
    stride_y = max(1, math.ceil(scale * math.sqrt(n_y / n_x)))
    stride_x = max(1, math.ceil(scale * math.sqrt(n_x / n_y)))
    stride_y = min(stride_y, n_y // 2 or 1)
    stride_x = min(stride_x, n_x // 2 or 1)

    log.debug(
        "_decimate_agg: (%d, %d) -> stride (%d, %d) -> (~%d, ~%d)  max_cells=%d",
        n_y, n_x, stride_y, stride_x,
        math.ceil(n_y / stride_y), math.ceil(n_x / stride_x),
        max_cells,
    )

    out = agg.isel(
        {y_name: slice(None, None, stride_y),
         x_name: slice(None, None, stride_x)},
    )
    # Each kept cell stands for a stride's worth (issue #38).
    return scale_cell_widths(out, {y_name: stride_y, x_name: stride_x}), True


def _count_selected_time(ds: xr.Dataset, sel: SelectionSpec) -> int:
    total = ds.sizes.get("time", 0)
    if sel.time_range is not None and "time" in ds.coords:
        t = ds.coords["time"].values
        t0, t1 = sel.time_range
        return int(np.sum((t >= t0) & (t <= t1)))
    if sel.field_names is not None and "field_name" in ds.coords:
        field = ds.coords["field_name"].values
        return int(np.isin(field, list(sel.field_names)).sum())
    return total


def _count_selected_baselines(
    ds: xr.Dataset, sel: SelectionSpec, baseline_dim: str = "baseline_id"
) -> int:
    """Count the number of baseline_id (or antenna_name) slots after selection.

    Parameters
    ----------
    baseline_dim :
        Either ``"baseline_id"`` (interferometer) or ``"antenna_name"``
        (single dish).  Pass ``self._baseline_dim`` from the backend.
    """
    total = ds.sizes.get(baseline_dim, 0)
    if baseline_dim == "antenna_name":
        # Single dish: only antenna_names selection applies
        if sel.antenna_names is not None and "antenna_name" in ds.coords:
            ant_vals = ds.coords["antenna_name"].values
            return int(np.isin(ant_vals, list(sel.antenna_names)).sum())
        return total
    # Interferometer path
    if sel.baselines is not None:
        return min(len(sel.baselines), total)
    if sel.antenna_names is not None and "baseline_antenna1_name" in ds.coords:
        ant1 = ds.coords["baseline_antenna1_name"].values
        ant2 = ds.coords["baseline_antenna2_name"].values
        return int((np.isin(ant1, list(sel.antenna_names)) |
                    np.isin(ant2, list(sel.antenna_names))).sum())
    return total


def _count_selected_channels(ds: xr.Dataset, sel: SelectionSpec) -> int:
    total = ds.sizes.get("frequency", 0)
    if sel.channel_range is not None:
        c0, c1 = sel.channel_range
        return min(c1, total) - max(c0, 0)
    if sel.freq_range is not None and "frequency" in ds.coords:
        f = ds.coords["frequency"].values
        f0, f1 = sel.freq_range
        return int(((f >= f0) & (f <= f1)).sum())
    return total
