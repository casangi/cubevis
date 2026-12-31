"""visibility_reader.py
======================
``VisibilityReader`` — the narrow read protocol consumed by
``VisibilityRaster`` and ``VisibilityScatter``.

This module defines the *only* interface that the display widgets depend on
for data access.  Decoupling display from data access at this boundary is
what makes remote execution transparent: both ``LocalVisibilityReader``
(wrapping a local ``XArrayReader`` backend) and ``RemoteReductionContext``
(dispatching over a network) satisfy the same protocol, and the widget
classes never need to know which one they are talking to.

Design principles
-----------------
* **Four methods only** — ``query_raster``, ``query_columns``,
  ``probe_scatter_region``, ``identity_tables``.  These are exactly the
  methods called by ``VisibilityRaster`` and ``VisibilityScatter``; nothing
  more is exposed through this interface.
* **No lifecycle methods** — ``open`` / ``close`` are the backend's concern,
  not the widget's.  The widget receives an already-open reader.
* **No Bokeh dependency** — pure Python / xarray / pandas.
* **No write path** — flag persistence is ``FlagDB``'s responsibility.
* **Runtime-checkable Protocol** — ``isinstance(obj, VisibilityReader)``
  works without inheriting from the class.

Implementations
---------------
``LocalVisibilityReader``
    Wraps any ``XArrayReader`` (``MSv2Backend`` or ``MSv4Backend``) for
    in-process use.  Defined in ``local_visibility_reader.py``.

``ReductionContext`` (future)
    The ``RemoteReductionContext`` subclass will also implement this protocol
    so that ``VisibilityPlotter`` can pass the same object for both the
    ``reader`` and ``context`` constructor arguments when data lives on a
    remote cluster.  See ``reduction_context.py``.

Package location
----------------
``cubevis/cubevis/toolbox/visplot/visibility_reader.py``
"""

from __future__ import annotations

from typing import Optional, Protocol, runtime_checkable, TYPE_CHECKING

import xarray as xr

if TYPE_CHECKING:
    from ..axes import Axis
    from ..selection import SelectionSpec


@runtime_checkable
class VisibilityReader(Protocol):
    """Narrow read protocol for visibility display widgets.

    Any object that implements these four methods satisfies the protocol,
    regardless of inheritance.  The widget classes (``VisibilityRaster``,
    ``VisibilityScatter``) accept a ``VisibilityReader`` and call only
    these methods.

    All method signatures are identical to the corresponding abstract
    methods on ``XArrayReader``.  ``LocalVisibilityReader`` satisfies
    this protocol by delegation; ``RemoteReductionContext`` satisfies it
    by RPC dispatch.

    Notes
    -----
    ``@runtime_checkable`` enables ``isinstance(obj, VisibilityReader)``
    checks in ``VisibilityPlotter`` factory code without requiring
    subclassing.
    """

    # ------------------------------------------------------------------ #
    # Raster query                                                         #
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
        """Return a computed 2D DataArray suitable for ``Canvas.raster()``.

        Signature is identical to ``XArrayReader.query_raster``.

        Returns
        -------
        agg : xr.DataArray
            Computed (not lazy) 2D float64 DataArray.
        x_range : tuple[float, float]
            Full extent of the x coordinate in the original unreduced data.
        y_range : tuple[float, float]
            Full extent of the y coordinate.
        is_decimated : bool
            ``True`` if a stride > 1 was applied; detail exists in the
            source data that is not in the agg.
        """
        ...

    # ------------------------------------------------------------------ #
    # Scatter / column query                                               #
    # ------------------------------------------------------------------ #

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
    ):
        """Query, bin, and shade scatter layers; return a bounded result.

        Signature is identical to ``MSv2Backend.query_columns`` /
        ``MSv4Backend.query_columns``. ``layers`` is a
        ``list[ScatterLayerSpec]`` (see ``data/reader.py``); the return
        value is a ``ScatterRenderResult``. Replaces the pre-2026-09
        ``dict[(Axis,pol), DataFrame]`` contract -- see
        ``ScatterRenderResult``'s docstring in ``data/reader.py`` for
        why (in short: that contract shipped up to ~30M raw rows over
        the wire for a remote session).

        ``probe_grid_max_cells`` (2026-09, hover-probe redesign piece 2)
        -- see ``MSv2Backend.query_columns``'s docstring.

        ``ref_scale`` (2026-09, two-level rendering) -- see
        ``MSv2Backend.query_columns``'s docstring and
        ``ScatterLayerReference`` (``data/reader.py``).
        """
        ...

    # ------------------------------------------------------------------ #
    # Hover probes                                                         #
    # ------------------------------------------------------------------ #

    def probe_scatter_region(
        self,
        x_axis: "Axis",
        yaxes: list,
        selection: "SelectionSpec",
        x_range: tuple,
        y_range: tuple,
        max_samples: int = 200_000,
    ) -> dict:
        """Exact per-sample identity spans for a scatter rectangle
        (hover-probe redesign piece 3, "click-to-exact").

        Signature is identical to ``XArrayReader.probe_scatter_region``.
        Replaces the old ``probe_raster_pixel``/``probe_scatter_pixel``
        pair, both dead code by the time of this change -- see
        ``XArrayReader``'s "Pixel hover probe" section for why.
        """
        ...

    def identity_tables(
        self,
        selection: "SelectionSpec",
        *,
        polarization: Optional[str] = None,
    ):
        """Static per-selection identity tables for local hover-probe matching.

        Signature is identical to ``XArrayReader.identity_tables``.
        Returns an ``IdentityTables`` (see ``data/reader.py``).
        """
        ...

    def values_with_rows(self, axis, selection=None):
        """Return iteration-axis values that have visibility rows."""
        ...
        