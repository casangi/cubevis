"""local_visibility_reader.py
============================
``LocalVisibilityReader`` — ``VisibilityReader`` implementation for
in-process data access.

Wraps any ``XArrayReader`` subclass (``MSv2Backend`` or ``MSv4Backend``)
and exposes the four-method ``VisibilityReader`` protocol that
``VisibilityRaster`` and ``VisibilityScatter`` depend on.

This is the concrete implementation used in all local sessions — desktop
Jupyter notebooks, CASA6 terminal sessions, and AstroVIPER environments
where the Processing Set is accessible from the same process.  For remote
cluster scenarios where the data lives on a different host, the
``RemoteReductionContext`` (future) will implement the same protocol via
RPC dispatch instead.

Relationship to ``XArrayReader``
---------------------------------
``XArrayReader`` is the abstract base class for the two backends.  Its
interface is *broader* than ``VisibilityReader``: it includes lifecycle
methods (``open``, ``close``), a ``metadata()`` method used by
``ObservationMetadata``, and ``available_axes()``.  ``LocalVisibilityReader``
wraps it and presents only the four methods that the display widgets need,
enforcing the boundary cleanly.

The backends are **not** modified.  They continue to implement
``XArrayReader`` directly and can be used independently (e.g. in tests
or scripting) without going through this wrapper.

Usage
-----
::

    from cubevis.toolbox.visplot.data.msv2_backend import MSv2Backend
    from cubevis.toolbox.visplot.local_visibility_reader import (
        LocalVisibilityReader,
    )

    backend = MSv2Backend("/data/obs.ms")
    backend.open()
    reader = LocalVisibilityReader(backend)

    # Pass reader to display widgets:
    raster = VisibilityRaster(reader, selection, ...)
    scatter = VisibilityScatter(reader, selection, ...)

Context manager
---------------
``LocalVisibilityReader`` forwards ``__enter__`` / ``__exit__`` to the
underlying backend so it can be used as a context manager even though
``VisibilityReader`` itself does not define lifecycle methods::

    with LocalVisibilityReader(MSv2Backend(path)) as reader:
        raster = VisibilityRaster(reader, ...)

Package location
----------------
``cubevis/cubevis/toolbox/visplot/local_visibility_reader.py``
"""

from __future__ import annotations

import logging
from typing import Optional, TYPE_CHECKING

import xarray as xr

from .data.reader import XArrayReader
from .visibility_reader import VisibilityReader

if TYPE_CHECKING:
    from ..axes import Axis
    from ..selection import SelectionSpec

log = logging.getLogger(__name__)


class LocalVisibilityReader:
    """``VisibilityReader`` implementation backed by a local ``XArrayReader``.

    All four protocol methods delegate directly to the wrapped backend.
    No data transformation or caching is performed here — this class is a
    pure adapter.

    Parameters
    ----------
    backend : XArrayReader
        An already-constructed (but not necessarily open) backend.
        ``MSv2Backend`` or ``MSv4Backend`` are the expected concrete types.
        The backend must be open before any query method is called; use
        the context manager form or call ``backend.open()`` explicitly.
    """

    def __init__(self, backend: XArrayReader) -> None:
        if not isinstance(backend, XArrayReader):
            raise TypeError(
                f"backend must be an XArrayReader subclass; "
                f"got {type(backend).__name__!r}"
            )
        self._backend = backend

    # ------------------------------------------------------------------ #
    # Lifecycle forwarding (convenience, not part of VisibilityReader)     #
    # ------------------------------------------------------------------ #

    def open(self) -> None:
        """Open the underlying backend.  Idempotent."""
        self._backend.open()

    def close(self) -> None:
        """Close the underlying backend."""
        self._backend.close()

    def __enter__(self) -> "LocalVisibilityReader":
        self._backend.open()
        return self

    def __exit__(self, *_: object) -> None:
        self._backend.close()

    # ------------------------------------------------------------------ #
    # VisibilityReader protocol                                            #
    # ------------------------------------------------------------------ #

    def query_raster(
        self,
        y_dim: "Axis",
        x_dim: "Axis",
        quantity: "Axis",
        selection: "SelectionSpec",
        polarization: Optional[str] = None,
        max_cells: int = 2_000_000,
    ) -> tuple[xr.DataArray, tuple[float, float], tuple[float, float], bool]:
        """Delegate to ``backend.query_raster`` (in the selection's flag view),
        through the backend's raster cache where it has one (2026-12-13)."""
        query = getattr(self._backend, "query_raster_cached", None) or self._backend.query_raster
        with self._backend.flag_view(getattr(selection, "flag_view", None)):
            return query(
                y_dim=y_dim,
                x_dim=x_dim,
                quantity=quantity,
                selection=selection,
                polarization=polarization,
                max_cells=max_cells,
            )

    def query_columns(
        self,
        xaxis: "Axis",
        layers: list,
        selection: "SelectionSpec",
        *,
        x_range: Optional[tuple] = None,
        y_range: Optional[tuple] = None,
        color_mode: str = "global",
        width: int = 800,
        height: int = 600,
        probe_grid_max_cells: int = 3072,
        ref_scale: Optional[float] = None,
        x_runs: Optional[list] = None,
    ):
        """Delegate to ``backend.query_columns``.

        ``layers`` is a ``list[ScatterLayerSpec]``; returns a
        ``ScatterRenderResult`` -- see ``data/reader.py``. ``ref_scale``
        (2026-09 two-level rendering) forwarded like every other keyword
        here.
        """
        with self._backend.flag_view(getattr(selection, "flag_view", None)):
            return self._backend.query_columns(
                xaxis, layers, selection,
                x_range=x_range, y_range=y_range, color_mode=color_mode,
                width=width, height=height,
                probe_grid_max_cells=probe_grid_max_cells,
                ref_scale=ref_scale, x_runs=x_runs,
            )

    def probe_scatter_region(
        self,
        x_axis: "Axis",
        yaxes: list,
        selection: "SelectionSpec",
        x_range: tuple,
        y_range: tuple,
        max_samples: int = 200_000,
    ) -> dict:
        """Delegate to ``backend.probe_scatter_region``."""
        with self._backend.flag_view(getattr(selection, "flag_view", None)):
            return self._backend.probe_scatter_region(
                x_axis, yaxes, selection, x_range, y_range,
                max_samples=max_samples,
            )

    def identity_tables(
        self,
        selection: "SelectionSpec",
        *,
        polarization: Optional[str] = None,
    ):
        """Delegate to ``backend.identity_tables``."""
        return self._backend.identity_tables(
            selection, polarization=polarization,
        )

    # ------------------------------------------------------------------ #
    # Pass-through for ObservationMetadata construction                    #
    # ------------------------------------------------------------------ #

    def metadata(self) -> dict:
        """Return the backend's metadata dict for ``ObservationMetadata``.

        Not part of ``VisibilityReader`` — called only by the
        ``open_ms`` / ``open_ps`` factory functions that construct
        ``ObservationMetadata``.
        """
        return self._backend.metadata()

    def available_axes(self):
        """Forward to the backend's ``available_axes`` method."""
        return self._backend.available_axes()

    def axis_info(self, axis: "Axis", selection: "SelectionSpec" = None,
                  query: str = "columns"):
        """Forward to the backend's ``axis_info`` method.

        Needed because a backend may plot a *different* axis than the one
        requested -- ``Axis.CHANNEL`` resolves to frequency whenever more
        than one spectral window is selected, since a channel index is
        unique only within a partition.  Without this forwarding the
        plot classes fall back to labelling from the bare ``Axis`` enum
        and the axis reads "Channel" with ticks in Hz.

        *query* names the path the caller will use (``"columns"`` or
        ``"raster"``); capability is per-path, so it must be forwarded
        rather than defaulted here.

        This adapter deliberately narrows ``XArrayReader`` to the display
        protocol, so every method the widgets need has to be added here
        explicitly.  When ``axis_info`` was added to the backends and not
        to this class, ``VisibilityPlot._refresh_axis_info``'s
        ``getattr(backend, "axis_info", None)`` guard silently produced
        the old behaviour -- correct-looking output, wrong label.  That
        guard now logs; see it for the reasoning.
        """
        return self._backend.axis_info(axis, selection, query)

    # ------------------------------------------------------------------ #
    # Repr                                                                 #
    # ------------------------------------------------------------------ #

    # ------------------------------------------------------------------ #
    # FlagDB v2                                                            #
    # ------------------------------------------------------------------ #

    def set_pending_flags(self, deltas, version: int = 0, apply: bool = True,
                          proposal=None) -> None:
        self._backend.set_pending_flags(deltas, version, apply, proposal)

    def evaluate_flag_request(self, request: dict) -> dict:
        return self._backend.evaluate_flag_request(request)

    def probe_flag_region(self, request: dict) -> dict:
        return self._backend.probe_flag_region(request)

    def flag_commit_capabilities(self) -> dict:
        return self._backend.flag_commit_capabilities()

    def commit_pending_flags(self, deltas, **options) -> dict:
        return self._backend.commit_pending_flags(deltas, **options)

    def restore_flag_backup(self, backup_path: str) -> dict:
        return self._backend.restore_flag_backup(backup_path)

    def list_flag_backups(self) -> list:
        return self._backend.list_flag_backups()

    def set_frame_cache_limit_mb(self, mb: float) -> None:
        self._backend.set_frame_cache_limit_mb(mb)

    def preload(self, selection, budget_mb=None) -> dict:
        """The grid's cells' rows held in memory (``XArrayReader.preload``)."""
        return self._backend.preload(selection, budget_mb)

    def drop_preload(self, key=None) -> None:
        self._backend.drop_preload(key)

    def spw_casa_ids(self) -> dict:
        return self._backend.spw_casa_ids()

    def flag_spw_table(self) -> list:
        return self._backend.flag_spw_table()

    def baselines_with_rows(self, selection=None):
        return self._backend.baselines_with_rows(selection)

    def scans_with_rows(self, selection=None):
        return self._backend.scans_with_rows(selection)

    def values_with_rows(self, axis, selection=None):
        return self._backend.values_with_rows(axis, selection)

    def axis_runs(self, selection=None, dim="time"):
        return self._backend.axis_runs(selection, dim)

    def __repr__(self) -> str:  # pragma: no cover
        return f"LocalVisibilityReader({self._backend!r})"


# ======================================================================
# Runtime assertion that LocalVisibilityReader satisfies the protocol
# ======================================================================

def _assert_protocol() -> None:  # pragma: no cover
    """Checked at import time in debug builds.

    Raises ``TypeError`` if ``LocalVisibilityReader`` does not satisfy
    ``VisibilityReader`` at the structural level.  This will catch any
    accidental signature drift before tests run.
    """
    assert isinstance(
        LocalVisibilityReader.__new__(LocalVisibilityReader),
        VisibilityReader,
    ), (
        "LocalVisibilityReader does not satisfy the VisibilityReader protocol. "
        "Check method signatures in visibility_reader.py."
    )
