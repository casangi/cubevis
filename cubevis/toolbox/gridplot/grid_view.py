"""grid_view.py -- many small plots of one kind, with one set of tools.

The grid view of ``devel/docs/gridplot/grid_and_calplot_plan.md`` (stage
G1b; sections 3, 9.1-9.3; prototype in ``devel/tools/gridplot_proto``):
a page of cells, each one value of an iteration axis -- a baseline, an
antenna, an SPW -- drawn by a ``GridSource`` as a ``RenderedPanel``.

Built once (cubevis has no Bokeh server: every model exists before the page
is shown), changed in the browser:

* **a pool of cells**, ``pool`` rows x cols (default 6 x 6), each a figure
  with one ``image_rgba`` glyph, sized by its *frame* so every cell has the
  same plot area whichever axes it shows.  Rows x cols change in the
  browser by giving the grid new children -- never by hiding cells, which
  costs a re-layout per cell (prototype: 8 s for 55 cells);
* **one toolbar** over every cell of the pool: the tools are identical in
  every cell (Bokeh merges them into one button each) and each callback
  finds its cell from the event's figure (``origin.tags[0]``, the slot);
* **axes**: at a common scale the X axis runs across the top of the top
  row and the Y axis down the left of the first column, each axis *name*
  once (plan 1.3, decided 2026-11-11); per cell, every cell has its own;
* **common or per-cell scale**: every cell has its own ranges; at a common
  scale a zoom in one is copied to all, and the whole page is drawn again
  at the new viewport in one request;
* **paging** (first / previous / next / last), **playback** (pages on a
  timer, prefetched: a 1 x 1 grid is the tapedeck), **probe** (the line
  under the grid says what the cursor is over), **crosshair** (one, in
  every cell), **tap** to drill down (``on_drill``), **Save PNG** of the
  page (``png_export``: the same picture as a file).

The Python side holds no browser state: every request says which page,
rows, cols, scale and viewport it is for.  The source may change what it
shows (an application's Plot button): ``reload`` in the browser
(``window.__cvGrid[view.key].reload()``) starts again from page 1 with the
source's labels as they are then.

Tick labels are the panels' own (``tick_format.TICK_FORMATTER_JS``): each
cell carries the axis state its ``PanelSpec`` gives (time axes in UTC,
SI-prefixed units, the names along a Baseline axis).
"""
from __future__ import annotations

import asyncio
import base64
import logging
import math
import os
import tempfile
from typing import Callable, Optional, Sequence, Tuple
from uuid import uuid4

import numpy as np

from .grid_source import GridSource

log = logging.getLogger(__name__)

#: the plan's interactive cap (9.3); the pool may not be larger
MAX_POOL = (8, 8)
#: smallest cell plot area, px (the plan's legibility floor, 9.3)
MIN_FRAME = (120, 90)

#: the Scale control: axes common to the cells, or each cell its own
SCALES = ("common", "per cell")
#: the Pages/s control's choices (as the Select shows them)
SPEEDS = ("0.5", "1", "2", "4", "8")


def _speed_option(speed) -> str:
    """*speed* (pages per second) as one of :data:`SPEEDS`; "1" if it is
    not one of them."""
    try:
        f = float(speed)
    except (TypeError, ValueError):
        return "1"
    for opt in SPEEDS:
        if float(opt) == f:
            return opt
    return "1"

#: the PanelSpec.to_state_data keys the tick formatter reads
_AXIS_KEYS = ("x_is_time", "y_is_time", "x_t0", "y_t0", "x_scale", "y_scale", "x_cat",
              "y_cat", "time_labels", "x_day0", "y_day0", "x_runs", "y_runs")
_AXIS_DEFAULT = {"x_is_time": [0], "y_is_time": [0], "x_t0": [0.0], "y_t0": [0.0],
                 "x_scale": [1.0], "y_scale": [1.0], "x_cat": [None], "y_cat": [None],
                 "time_labels": ["utc"], "x_day0": [None], "y_day0": [None],
                 "x_runs": [None], "y_runs": [None]}


def fit_grid_shape(rows: int, cols: int, n: int) -> tuple:
    """Rows x cols is the most a page holds: when all *n* cells fit on
    one page the grid shrinks to fit them (one cell, one plot; four,
    2 x 2; five, 2 x 3), as the browser's grid does (gridplot, 2026-11-12; ``fitShape``).
    Moved here from ``visibility_plotter`` (calplot C1e)."""
    rows, cols = int(rows), int(cols)
    if 0 < n < rows * cols:
        rows = -(-n // min(cols, n))        # fewest rows, then fewest columns
        cols = -(-n // rows)
    return rows, cols


def parse_exprange(value) -> object:
    """``exprange=`` (gridplot G2): ``"current"`` (the first page),
    ``"all"``, or 1-based page numbers (``"2"``, ``"1-3,5"``) as a sorted
    list.  Raises ``ValueError`` on anything else."""
    v = str(value if value is not None else "current").strip().lower()
    if v in ("", "current", "first"):
        return "current"
    if v == "all":
        return "all"
    pages = set()
    for part in v.replace(" ", "").split(","):
        if not part:
            continue
        lo, _, hi = part.partition("-")
        try:
            a, b = int(lo), int(hi) if hi else int(lo)
        except ValueError:
            raise ValueError(f"exprange must be 'current', 'all' or page numbers "
                             f"such as '1-3,5'; got {value!r}") from None
        if a < 1 or b < a:
            raise ValueError(f"exprange: bad page range {part!r} in {value!r}")
        pages.update(range(a, b + 1))
    if not pages:
        raise ValueError(f"exprange: no pages in {value!r}")
    return sorted(pages)


def frame_size(area: Optional[Tuple[int, int]], cell: Tuple[int, int], rows: int,
               cols: int, common: bool = True) -> Tuple[int, int]:
    """Each cell's plot area at *rows* x *cols*: *cell*, or the share of
    *area* (the browser's ``frameFor`` computes the same).  A function of
    its own so that a page can be written with no window (calplot's
    ``plotfile=``, C1e) at the size the window draws it."""
    if not area:
        return int(cell[0]), int(cell[1])
    aw, ah = area
    w = (aw - 36 - (36 if common else cols * 46) - cols * 8) // max(1, cols)
    h = (ah - (24 if common else rows * 24) - rows * 26) // max(1, rows)
    return max(MIN_FRAME[0], int(w)), max(MIN_FRAME[1], int(h))


def write_page(source: GridSource, indices: Sequence[int], path: str, *, cols: int,
               size: Tuple[int, int], viewport=None, common: bool = True,
               theme: str = "light", render_kw: Optional[dict] = None,
               footer: Optional[str] = None, dpi: int = 100,
               heading: Optional[str] = None) -> str:
    """One page of *source*'s cells, *indices*, as a PNG at *path*
    (``png_export.export_png``): what Save PNG writes, and what a headless
    export writes with the same arguments (C1e).  Used rows only: a partly
    filled last page is not padded with empty rows; the empty cells of its
    last row stay framed.  *heading*: a line above it all (``export_png``)."""
    from .png_export import export_png
    rendered = list(source.render(indices, viewport, tuple(size), **(render_kw or {})))
    used_rows = max(1, math.ceil(len(rendered) / max(1, cols)))
    own = any(getattr(rp, "own_scale", False) for rp in rendered)
    # the cells' size is their images'; a page with none (every cell empty
    # or all flagged) is drawn at the size asked, not export_png's default
    drawn = any(rp is not None and rp.image is not None for rp in rendered)
    return export_png(rendered, path, nrows=used_rows, ncols=cols, theme=theme,
                      footer=footer, dpi=dpi, cell_size=None if drawn else tuple(size),
                      heading=heading,
                      axes="outer" if common and not own else "each")


def _axis_state(spec) -> Optional[dict]:
    """The tick formatter's keys from a cell's spec (``None`` if it has
    no usable spec)."""
    try:
        d = spec.to_state_data()
    except Exception:                                   # noqa: BLE001
        return None
    return {k: d[k] for k in _AXIS_KEYS if k in d}


class GridView:
    """A grid of cells from *source*, with its controls, as one layout.

    Parameters
    ----------
    source : GridSource
    comm_mgr : cubevis CommMgr of the application showing this view
    rows, cols : the first page's shape (at most *pool*)
    pool : the most rows and cols the page can have (default 6 x 6; at most
        8 x 8).  Every cell of the pool is built up front (about 55 ms a
        cell), so a larger pool costs start-up time
    cell : (width, height) of each cell's plot area, px -- when *area* is
        not given, every page shape uses it
    area : (width, height), px, the cells of a page share: cells are sized
        to fill it at every rows x cols (at least ``MIN_FRAME``, keeping
        *cell*'s aspect ratio), as plotms fills its window
    theme : "light" or "dark"
    on_drill : ``fn(index, label) -> str or dict or None``, called when a
        cell is tapped.  A string is shown in the status line; a dict is
        handed to *drill_js* (its ``"text"`` is shown).  An application
        opens the cell in a full panel here
    play_outer : a ``CustomJS`` run once in the browser with the grid's
        JS API as ``cb_obj``; it may set ``cb_obj.outer = {label(), step(loop)}``
        to give Play something to play when every cell fits on one page:
        ``label()`` names it (``null``: nothing), ``step(loop)`` moves on
        one and returns a promise of whether it did (``false`` ends
        playback).  visplot steps its sidebar's stepper with it.
    drill_js : a ``CustomJS`` run in the browser with the drill response as
        ``cb_obj`` (an application switches to its panel view there)
    autoload : draw page 1 when the page loads (else on the first
        ``reload``)
    extra_controls : widgets placed at the start of the control row (an
        application's "Iterate by")
    extra_tools : tools added to every cell, so the grid's one toolbar
        has one button for each -- an application's own actions (visplot's
        gear, which opens the grid's panel).  Arguments must be the same
        for every cell: the cell is never theirs to know.
    idle_text : the status line before the first page (no autoload)
    embedded : the layout is the grid alone; the application places the
        controls (``widgets``) where its own controls are -- visplot puts
        the shape in its sidebar, paging in its toolbar, the readout over
        its status bar
    footer : what Save PNG writes under the cells (the application's status
        line, say), asked for at each save; default none
    app_context : the application's ``BokehAppContext``: the view's script
        is one of its init scripts (else it runs on ``curdoc()``'s
        DocumentReady, which a page saved from the app context may not
        have)
    """

    def __init__(self, source: GridSource, comm_mgr, *, rows: int = 3, cols: int = 3,
                 pool: Tuple[int, int] = (6, 6), cell: Tuple[int, int] = (200, 140),
                 area: Optional[Tuple[int, int]] = None,
                 theme: str = "light",
                 on_drill: Optional[Callable[[int, str], object]] = None,
                 drill_js=None, play_outer=None, autoload: bool = True,
                 on_shown: Optional[Callable[[bool], object]] = None, shown_js=None,
                 extra_controls: Sequence = (), extra_tools: Sequence = (),
                 app_context=None,
                 idle_text: str = "", embedded: bool = False,
                 color: Optional[str] = None, scale: str = "common",
                 speed: float = 1, loop: bool = True,
                 footer: Optional[Callable[[], str]] = None) -> None:
        pr, pc = int(pool[0]), int(pool[1])
        if not (1 <= pr <= MAX_POOL[0] and 1 <= pc <= MAX_POOL[1]):
            raise ValueError(f"pool must be within 1 x 1 .. {MAX_POOL[0]} x {MAX_POOL[1]}")
        if cell[0] < MIN_FRAME[0] or cell[1] < MIN_FRAME[1]:
            raise ValueError(f"cell must be at least {MIN_FRAME[0]} x {MIN_FRAME[1]} px")
        self._source = source
        self._pool = (pr, pc)
        self._rows, self._cols = min(max(1, int(rows)), pr), min(max(1, int(cols)), pc)
        self._cell = (int(cell[0]), int(cell[1]))
        self._area = (int(area[0]), int(area[1])) if area else None
        self._theme = theme
        self._on_drill = on_drill
        self._drill_js = drill_js
        self._play_outer = play_outer
        self._on_shown = on_shown
        self._shown_js = shown_js
        self._autoload = bool(autoload)
        self._extra = list(extra_controls)
        self._extra_tools = list(extra_tools)
        self._app_context = app_context
        self._idle_text = idle_text
        self._embedded = bool(embedded)
        # the color scopes the source offers (render(color=...)): none, a
        # source whose cells each color themselves
        self._colors = tuple(getattr(source, "COLOR_SCOPES", ()))
        self._color = color if color in self._colors else (
            "page" if "page" in self._colors else None)
        # Where the controls start (visplot's grid preferences, issue 6):
        # axes shared or per cell, playback speed and looping.  Values off
        # the controls' lists fall back to their defaults.
        self._scale = scale if scale in SCALES else "common"
        self._speed = _speed_option(speed)
        self._loop = bool(loop)
        self._footer = footer
        self._labels = list(source.labels())
        self._comm_mgr = comm_mgr
        self._pipe = comm_mgr.open(squash_queue=False, description="grid view")
        # The probe on its own, squashed: a moving cursor makes many, only
        # the last matters, and a page request must not wait behind them.
        self._probe_pipe = comm_mgr.open(squash_queue=True, description="grid view probe")
        self._ids = {k: str(uuid4()) for k in ("page", "probe", "drill", "save", "shown")}
        #: this view's namespace in the browser: ``window.__cvGrid[key]``
        self.key = self._ids["page"]
        self._pipe.register(self._ids["page"], self._handle_page)
        self._pipe.register(self._ids["drill"], self._handle_drill)
        self._pipe.register(self._ids["save"], self._handle_save)
        self._pipe.register(self._ids["shown"], self._handle_shown)
        self._probe_pipe.register(self._ids["probe"], self._handle_probe)
        self.layout = self._build()

    # ------------------------------------------------------------------
    # paging arithmetic (shared by the handlers and tests)
    # ------------------------------------------------------------------
    @property
    def n_cells(self) -> int:
        return len(self._labels)

    def n_pages(self, rows: int, cols: int) -> int:
        return max(1, math.ceil(self.n_cells / max(1, rows * cols)))

    def page_indices(self, page: int, rows: int, cols: int) -> list:
        per = max(1, rows * cols)
        page = min(max(0, int(page)), self.n_pages(rows, cols) - 1)
        return list(range(page * per, min(self.n_cells, (page + 1) * per)))

    # ------------------------------------------------------------------
    # j2p handlers
    # ------------------------------------------------------------------
    async def _handle_page(self, msg, context=None):
        try:
            return await asyncio.to_thread(self.page, msg)
        except Exception as exc:                      # noqa: BLE001 -- shown, not raised
            log.warning("grid view: page failed: %s", exc, exc_info=True)
            return {"error": str(exc)}

    def page(self, msg: dict) -> dict:
        """The cells a request asks for, drawn.

        *msg*: ``page``, ``rows``, ``cols``; ``common`` (bool, default
        True); ``viewport`` ([x0, x1, y0, y1] or null: the full extent);
        ``w``, ``h`` (each cell's plot area, px); optionally ``indices``
        (cells to draw again, e.g. one zoomed at a per-cell scale) -- else
        the page's."""
        self._labels = list(self._source.labels())
        rows = min(max(1, int(msg.get("rows", self._rows))), self._pool[0])
        cols = min(max(1, int(msg.get("cols", self._cols))), self._pool[1])
        n_pages = self.n_pages(rows, cols)
        page = min(max(0, int(msg.get("page", 0))), n_pages - 1)
        per = rows * cols
        indices = msg.get("indices")
        if indices is None:
            indices = self.page_indices(page, rows, cols)
        else:
            indices = [int(i) for i in indices if 0 <= int(i) < self.n_cells]
        common = bool(msg.get("common", True))
        vp = msg.get("viewport")
        if vp is not None:
            vp = tuple(float(v) for v in vp)
        elif common:
            vp = tuple(float(v) for v in self._source.extent())
        w = max(MIN_FRAME[0] // 2, int(msg.get("w") or self._cell[0]))
        h = max(MIN_FRAME[1] // 2, int(msg.get("h") or self._cell[1]))
        color, ckw = self._color_kw(msg, page, rows, cols)
        rendered = self._source.render(indices, vp, (w, h), **ckw) if indices else []
        cells = []
        for i, rp in zip(indices, rendered):
            spec = rp.spec
            x0, x1, y0, y1 = rp.viewport or (spec.x_range + spec.y_range)
            cell = {"index": i, "slot": i - page * per, "title": spec.title or self._label(i),
                    "x0": float(x0), "x1": float(x1), "y0": float(y0), "y1": float(y1),
                    "note": spec.note or ""}
            if getattr(rp, "own_scale", False):
                cell["own"] = True              # its own axes: its own scale
            if getattr(rp, "badge", ""):
                cell["badge"] = str(rp.badge)   # a statistic, in the cell's corner
            if getattr(rp, "outline", None):
                cell["outline"] = str(rp.outline)
            if rp.image is not None:
                cell["image"] = np.ascontiguousarray(rp.image, dtype=np.uint32)
            if spec.status == "ok":
                axes = _axis_state(spec)
                if axes:
                    cell["axes"] = axes
            cells.append(cell)
        xn, yn = self._source.axis_names()
        ext = [float(v) for v in self._source.extent()]
        return {"page": page, "n_pages": n_pages, "n_cells": self.n_cells, "rows": rows,
                "cols": cols, "cells": cells, "x_name": xn, "y_name": yn, "extent": ext,
                "partial": msg.get("indices") is not None,
                "color": self._color_state(color), "version": self._version()}

    def _color_kw(self, msg: dict, page: int, rows: int, cols: int):
        """The color scope a request asks for, and ``render``'s keywords
        for it (none for a source without scopes)."""
        if not self._colors:
            return None, {}
        color = msg.get("color") or self._color
        if color not in self._colors:
            color = self._color
        return color, {"color": color,
                        "page_indices": self.page_indices(page, rows, cols)}

    def _color_state(self, color) -> dict:
        fn = getattr(self._source, "color_state", None)
        return fn(color) if (fn and color) else {"pending": False, "note": ""}

    def _version(self) -> int:
        """The source's version (0 for a source without one): pages the
        browser holds of another version are out of date."""
        return int(getattr(self._source, "version", 0) or 0)

    async def _handle_shown(self, msg, context=None):
        try:
            return await asyncio.to_thread(self.shown, bool((msg or {}).get("on", True)))
        except Exception as exc:                      # noqa: BLE001 -- shown, not raised
            log.warning("grid view: shown failed: %s", exc, exc_info=True)
            return {"error": str(exc)}

    def shown(self, on: bool) -> dict:
        """The application showed the grid again (*on*) or left it: the
        source catches up with what changed meanwhile (``sync``: flags
        added or committed while a cell was drilled into), and the reply
        carries the version, so the browser draws its page again if it is
        out of date, plus what the application's ``on_shown`` returns
        (visplot: its status line)."""
        out = {}
        if on:
            sync = getattr(self._source, "sync", None)
            if callable(sync):
                sync()
        if self._on_shown is not None:
            extra = self._on_shown(on)
            if isinstance(extra, dict):
                out.update(extra)
        out["version"] = self._version()
        return out

    async def _handle_probe(self, msg, context=None):
        try:
            return {"text": self._source.probe(int(msg["index"]), float(msg["x"]),
                                               float(msg["y"]))}
        except Exception as exc:                      # noqa: BLE001 -- shown, not raised
            return {"text": f"({exc})"}

    async def _handle_drill(self, msg, context=None):
        i = int(msg.get("index", -1))
        if not (0 <= i < self.n_cells):
            return {"text": ""}
        if self._on_drill is None:
            return {"text": f"{self._labels[i]} (cell {i + 1} of {self.n_cells})"}
        try:
            r = self._on_drill(i, self._labels[i])
            if isinstance(r, dict):
                return dict(r, text=r.get("text") or "")
            return {"text": r or ""}
        except Exception as exc:                      # noqa: BLE001
            log.warning("grid view: drill-down for %s failed: %s", self._labels[i], exc)
            return {"text": f"opening {self._labels[i]} failed: {exc}"}

    async def _handle_save(self, msg, context=None):
        try:
            return await asyncio.to_thread(self.save, msg)
        except Exception as exc:                      # noqa: BLE001
            log.warning("grid view: save failed: %s", exc, exc_info=True)
            return {"error": str(exc)}

    def save(self, msg: dict, path: Optional[str] = None) -> dict:
        """The page as a PNG (``png_export.export_png``): ``{name, png}``,
        *png* base64 for the browser to download; or written to *path*."""
        self._labels = list(self._source.labels())
        rows = min(max(1, int(msg.get("rows", self._rows))), self._pool[0])
        cols = min(max(1, int(msg.get("cols", self._cols))), self._pool[1])
        page = min(max(0, int(msg.get("page", 0))), self.n_pages(rows, cols) - 1)
        indices = self.page_indices(page, rows, cols)
        common = bool(msg.get("common", True))
        vp = msg.get("viewport")
        vp = tuple(float(v) for v in vp) if vp is not None else (
            tuple(self._source.extent()) if common else None)
        w = int(msg.get("w") or self._cell[0])
        h = int(msg.get("h") or self._cell[1])
        color, ckw = self._color_kw(msg, page, rows, cols)
        if color == "grid" and hasattr(self._source, "wait_for_grid_range"):
            self._source.wait_for_grid_range()      # the file is colored as asked
        name = f"grid_page{page + 1:02d}_of{self.n_pages(rows, cols):02d}.png"
        out = path or os.path.join(tempfile.mkdtemp(prefix="cubevis-grid-"), name)
        write_page(self._source, indices, out, cols=cols, size=(w, h), viewport=vp,
                   common=common, theme=self._theme, render_kw=ckw,
                   footer=self._footer() if self._footer else None)
        if path is not None:
            return {"name": name, "path": out}
        with open(out, "rb") as f:
            data = base64.b64encode(f.read()).decode()
        return {"name": name, "png": data}

    def frame_for(self, rows: int, cols: int, common: bool = True) -> Tuple[int, int]:
        """Each cell's plot area at *rows* x *cols*: *cell*, or the share of
        *area* (what the browser's ``frameFor`` computes too)."""
        return frame_size(self._area, self._cell, rows, cols, common)

    def fit_to(self, model) -> None:
        """Size the cells to fill *model* (a layout of the application's
        page, e.g. the area the grid is shown in) as it is in the browser,
        at every rows x cols and window size; ``area`` is then only the
        size used before the browser has measured it.  Call before the page
        is shown."""
        self._init_cb.args = dict(self._init_cb.args, fit_to=model)

    def set_theme(self, theme: str) -> None:
        """The theme Save PNG draws its chrome in (the browser restyles the
        cells: ``restyle``)."""
        self._theme = "dark" if theme == "dark" else "light"

    def _label(self, i: int) -> str:
        return self._labels[i] if 0 <= i < self.n_cells else ""

    # ------------------------------------------------------------------
    # the layout
    # ------------------------------------------------------------------
    def _build(self):
        from bokeh.events import DocumentReady
        from bokeh.io import curdoc
        from bokeh.layouts import group_tools
        from bokeh.models import (BoxZoomTool, Button, CheckboxGroup, ColumnDataSource, Label,
                                  CrosshairTool, CustomJS, CustomJSTickFormatter, Div,
                                  GridPlot, HoverTool, InlineStyleSheet, PanTool, Range1d,
                                  ResetTool, Select, Span, TapTool, Toolbar, WheelZoomTool)
        from .tick_format import TICK_FORMATTER_JS
        from bokeh.layouts import column, row
        from bokeh.plotting import figure

        dark = self._theme == "dark"
        fg = "#d8d8d8" if dark else "#333333"
        bg = "#1e1e1e" if dark else "#ffffff"
        pr, pc = self._pool
        fw, fh = self.frame_for(self._rows, self._cols, True)
        x0, x1, y0, y1 = (float(v) for v in self._source.extent())
        xn, yn = self._source.axis_names()

        crosshair = CrosshairTool(overlay=[
            Span(dimension="width", line_color="#ff7f0e", line_width=1, line_dash="dashed"),
            Span(dimension="height", line_color="#ff7f0e", line_width=1, line_dash="dashed")])
        figs, sources, states, badges = [], [], [], []
        for slot in range(pr * pc):
            f = figure(frame_width=fw, frame_height=fh, x_axis_location="above",
                       x_range=Range1d(x0, x1), y_range=Range1d(y0, y1),
                       tools="", toolbar_location=None, tags=[slot],
                       min_border_left=4, min_border_right=4, min_border_top=2,
                       min_border_bottom=4, background_fill_color=bg, border_fill_color=bg,
                       outline_line_color="#888888")
            # a title from the start (a no-break space): a figure built with
            # none has no room for one when the page's labels arrive
            f.title.text = "\u00a0"
            f.title.align = "center"
            f.title.text_color = fg
            f.title.text_font_size = "11px"
            for ax in (f.xaxis, f.yaxis):
                ax.major_label_text_color = fg
                ax.axis_line_color = fg
                ax.major_tick_line_color = fg
                ax.minor_tick_line_color = fg
                ax.major_label_text_font_size = "9px"
            f.grid.visible = False
            # the panels' own tick labels, from this cell's axis state
            st = ColumnDataSource(dict(_AXIS_DEFAULT))
            for axes, k in ((f.xaxis, "x"), (f.yaxis, "y")):
                axes.formatter = CustomJSTickFormatter(
                    args={"state": st, "axis_key": f"{k}_is_time", "t0_key": f"{k}_t0",
                          "scale_key": f"{k}_scale", "cat_key": f"{k}_cat",
                          "day_key": f"{k}_day0", "runs_key": f"{k}_runs"},
                    code=TICK_FORMATTER_JS)
            states.append(st)
            src = ColumnDataSource({"image": [np.zeros((1, 1), np.uint32)], "x": [x0], "y": [y0],
                                    "dw": [x1 - x0], "dh": [y1 - y0]})
            f.image_rgba(image="image", x="x", y="y", dw="dw", dh="dh", source=src)
            f.add_tools(PanTool(), WheelZoomTool(), BoxZoomTool(), ResetTool(), TapTool(),
                        HoverTool(tooltips=None), crosshair, *self._extra_tools)
            # a statistic in the top right corner (a source's RenderedPanel.badge);
            # screen units are the frame's, from its bottom left
            badge = Label(x=fw - 4, y=fh - 3, x_units="screen", y_units="screen", text="",
                          text_align="right", text_baseline="top", text_font_size="10px",
                          text_color=fg, background_fill_color=bg, background_fill_alpha=0.7)
            f.add_layout(badge)
            badges.append(badge)
            figs.append(f)
            sources.append(src)

        # One toolbar over the whole pool: Bokeh merges equal tools into one
        # button (a ToolProxy) -- built here over every cell, because the
        # grid itself only ever holds the page's rows x cols.
        toolbar = Toolbar(tools=group_tools([t for f in figs for t in f.tools]),
                          autohide=False)
        toolbar.logo = None
        kids = [(figs[r * pc + c], r, c) for r in range(self._rows) for c in range(self._cols)]
        # toolbar at the right: the X axis name sits right over the top axis
        grid = GridPlot(children=kids, toolbar=toolbar, toolbar_location="right")

        b_first = Button(label="⏮", width=40)
        b_prev = Button(label="◀", width=40)
        page_div = Div(text="", width=150, styles={"color": fg, "text-align": "center",
                                                    "padding-top": "6px"})
        b_next = Button(label="▶", width=40)
        b_last = Button(label="⏭", width=40)
        sel_rows = Select(title="Rows", value=str(self._rows),
                          options=[str(i) for i in range(1, pr + 1)], width=60)
        sel_cols = Select(title="Cols", value=str(self._cols),
                          options=[str(i) for i in range(1, pc + 1)], width=60)
        sel_scale = Select(title="Scale", value=self._scale, options=list(SCALES),
                           width=100)
        _names = {"cell": "per cell", "page": "this page", "grid": "whole grid"}
        sel_color = Select(title="Color", value=self._color or "cell",
                            options=[(c, _names.get(c, c)) for c in self._colors] or
                            [("cell", "per cell")], width=100,
                            visible=bool(self._colors),
                            description="One color range for each cell, for the cells "
                                        "on this page, or for every cell in the grid "
                                        "(found in the background)")
        b_play = Button(label="Play", width=70, button_type="success")
        sel_speed = Select(title="Pages/s", value=self._speed, options=list(SPEEDS),
                           width=70)
        cb_loop = CheckboxGroup(labels=["Loop"], active=[0] if self._loop else [])
        b_save = Button(label="Save PNG", width=90)
        # the controls' titles in the theme's text color (restyle changes it)
        label_css = InlineStyleSheet(css=_LABEL_CSS % fg)
        for w in (sel_rows, sel_cols, sel_scale, sel_color, sel_speed, cb_loop, *self._extra):
            w.stylesheets = list(w.stylesheets) + [label_css]
        status = Div(text="", width=170, styles={"color": fg})
        # The cursor readout above the grid, two lines high whatever it says:
        # below it, it moved with the grid's height and (when Bokeh had not
        # caught up with a reshape) was drawn over the cells (2026-11-11).
        probe = Div(text="\u00a0", width=1000, height=34, styles={
            "color": fg, "font-family": "monospace", "font-size": "11px",
            "overflow": "hidden", "line-height": "16px"})
        x_name = Div(text=xn, width=self._cols * fw, styles={"color": fg, "text-align": "center",
                                                      "font-weight": "bold"})
        y_name = Div(text=yn, width=22, height=self._rows * fh, styles={
            "color": fg, "writing-mode": "vertical-rl", "transform": "rotate(180deg)",
            "text-align": "center", "font-weight": "bold"})

        args = dict(pipe=self._pipe, probe_pipe=self._probe_pipe, ids=self._ids, figs=figs,
                    sources=sources, states=states, badges=badges, grid=grid, page_div=page_div,
                    status=status, probe=probe, sel_rows=sel_rows, sel_cols=sel_cols,
                    sel_scale=sel_scale, sel_color=sel_color, b_play=b_play, sel_speed=sel_speed, cb_loop=cb_loop,
                    x_name=x_name, y_name=y_name, pool=[pr, pc], frame=[fw, fh],
                    cell=list(self._cell), area=list(self._area) if self._area else None,
                    min_frame=list(MIN_FRAME), autoload=self._autoload, label_css=label_css,
                    label_tpl=_LABEL_CSS, idle_text=self._idle_text,
                    drill_js=self._drill_js, play_outer=self._play_outer,
                    shown_js=self._shown_js, key=self._ids["page"])
        args["fit_to"] = None
        if self._app_context is not None:
            self._app_context.add_init_script(code=_GRID_JS, args=args, description="grid view")
            self._init_cb = self._app_context.init_scripts[-1][0]
        else:
            self._init_cb = CustomJS(args=args, code=_GRID_JS)
            curdoc().js_on_event(DocumentReady, self._init_cb)

        def call(fn, extra=""):
            return CustomJS(args={"key": self._ids["page"]},
                            code=f"const g = window.__cvGrid && window.__cvGrid[key]; "
                                 f"if (g) g.{fn}({extra});")
        b_first.js_on_click(call("go", "0"))
        b_prev.js_on_click(call("step", "-1"))
        b_next.js_on_click(call("step", "1"))
        b_last.js_on_click(call("go", "Infinity"))
        sel_rows.js_on_change("value", call("reshape"))
        sel_cols.js_on_change("value", call("reshape"))
        sel_scale.js_on_change("value", call("rescale"))
        sel_color.js_on_change("value", call("recolor"))
        sel_speed.js_on_change("value", call("respeed"))
        b_play.js_on_click(call("togglePlay"))
        b_save.js_on_click(call("save"))
        on_move = call("onMove", "cb_obj")
        on_tap = call("onTap", "cb_obj")
        on_ranges = call("onRanges", "cb_obj")
        on_reset = call("onReset", "cb_obj")
        for f in figs:
            f.js_on_event("mousemove", on_move)
            f.js_on_event("tap", on_tap)
            f.js_on_event("rangesupdate", on_ranges)
            f.js_on_event("reset", on_reset)

        #: the controls, for an application that places them itself
        #: (``embedded``): ``nav`` (paging), ``play`` (Play, Pages/s, Loop),
        #: ``shape`` (Rows, Cols, Scale), ``color``, ``status``, ``probe``, ``save``
        self.widgets = dict(nav=[b_first, b_prev, page_div, b_next, b_last],
                            play=[b_play, sel_speed, cb_loop],
                            shape=[sel_rows, sel_cols, sel_scale], color=sel_color,
                            status=status, probe=probe, save=b_save)
        plot = row(y_name, column(x_name, grid))
        if self._embedded:
            self._models = dict(args)
            return column(plot, styles={"background-color": bg} if dark else {})
        controls = row(*self._extra, b_first, b_prev, page_div, b_next, b_last, sel_rows,
                       sel_cols, sel_scale, sel_color, b_play, sel_speed, cb_loop, b_save)
        self._models = dict(args, controls=controls)
        return column(controls, row(status, probe), plot,
                      styles={"background-color": bg} if dark else {})


#: the grid's control titles ("Rows", "Cols", ...): their color, per theme
_LABEL_CSS = ".bk-input-group label, label, .bk-clearfix { color: %s !important; }"

# One namespace per view (window.__cvGrid[key]); everything the buttons and
# the cells' events call.  Args: see GridView._build.
_GRID_JS = r"""
window.__cvGrid = window.__cvGrid || {};
if (window.__cvGrid[key]) return;
// rows x cols as chosen (want*) and as shown (rows, cols): when every
// cell fits on one page the grid shrinks to fit them -- one cell is one
// plot the size of the grid, four are 2 x 2, five 2 x 3 (2026-11-12)
const S = {page: 0, nPages: 1, nCells: 0, rows: +sel_rows.value, cols: +sel_cols.value,
           wantRows: +sel_rows.value, wantCols: +sel_cols.value,
           common: sel_scale.value === 'common', color: sel_color.value,
           viewport: null, playing: null, colorTimer: null, outerPlay: false, outerBusy: false,
           cache: new Map(), cacheKey: '', loading: false, syncing: false, zoomTimer: null,
           extent: null, gen: 0, frame: [frame[0], frame[1]], xEach: false, yEach: false, own: new Set(),
           settle: null, version: null};
const PR = pool[0], PC = pool[1];
const AXIS0 = Object.assign({}, states[0].data);
// a 1 x 1 image as Python sent it (a 2-D array, which image_rgba needs):
// what a blank cell shows
const BLANK = sources[0].data.image[0];

function send(p, id, msg) {
    return new Promise((res) => p.send(id, msg, (r) => res(r)));
}
function shape() { return {rows: S.rows, cols: S.cols, common: S.common, color: S.color,
                           viewport: S.viewport, w: S.frame[0], h: S.frame[1]}; }
function keyOf() { return JSON.stringify([S.rows, S.cols, S.common, S.color, S.viewport, S.frame]); }
// each cell's plot area: *cell*, or the page's share of *area* (as
// GridView.frame_for computes it)
// The area the cells share: *fit_to*'s room below and right of the grid's
// top-left corner as the browser lays it out, else *area*.
function areaNow() {
    if (!fit_to || !window.Bokeh) return area;
    try {
        const box = Bokeh.index.find_one_by_id(fit_to.id);
        const gv = Bokeh.index.find_one_by_id(grid.id);
        if (!box || !gv) return area;
        const b = box.el.getBoundingClientRect(), g = gv.el.getBoundingClientRect();
        const w = Math.floor(b.right - g.left - 12), h = Math.floor(b.bottom - g.top - 12);
        if (w < 200 || h < 150) return area;          // hidden, or not laid out yet
        return [w, h];
    } catch (e) { return area; }
}
function frameFor(rows, cols, common) {
    const area = areaNow();
    if (!area) return [cell[0], cell[1]];
    const yAll = !common || S.yEach, xAll = !common || S.xEach;
    const w = Math.floor((area[0] - 36 - (yAll ? cols * 46 : 36) - cols * 8) / Math.max(1, cols));
    const h = Math.floor((area[1] - (xAll ? rows * 24 : 24) - rows * 26) / Math.max(1, rows));
    return [Math.max(min_frame[0], w), Math.max(min_frame[1], h)];
}
// the panels' tick rules (VisibilityPlotter's cvIntegerTicks): ticks at
// whole positions on an axis of names, base 60 on a UTC time axis, every
// name when there are few, long names along x written upright
function setTicks(f, d) {
    const utcMode = (d['time_labels'] || ['elapsed'])[0] === 'utc';
    const fix = (axes, cat, isTime) => {
        for (const a of (axes || [])) {
            const t = a && a.ticker;
            if (!t || t.min_interval === undefined) continue;
            const names = (cat && cat[0]) ? cat[0] : null;
            const want = names ? 1 : 0;
            if (t.min_interval !== want) t.min_interval = want;
            if (t.base !== undefined) {
                const utc = utcMode && isTime && isTime[0];
                const b = utc ? 60 : 10;
                if (t.base !== b) { t.base = b; t.mantissas = utc ? [1, 2, 5, 10, 15, 20, 30] : [1, 2, 5]; }
            }
            if (t.desired_num_ticks !== undefined) {
                const n = names ? names.length : 0;
                const dn = (n > 0 && n <= 12) ? n : 5;
                if (t.desired_num_ticks !== dn) t.desired_num_ticks = dn;
            }
        }
    };
    const xs = [...(f.below || []), ...(f.above || [])].filter(a => a.type && a.type.includes('Axis'));
    const ys = [...(f.left || []), ...(f.right || [])].filter(a => a.type && a.type.includes('Axis'));
    fix(xs, d['x_cat'], d['x_is_time']);
    fix(ys, d['y_cat'], d['y_is_time']);
    const xc = (d['x_cat'] && d['x_cat'][0]) ? d['x_cat'][0] : null;
    const up = (xc && xc.length > 0 && xc.length <= 12 && Math.max(...xc.map(s => String(s).length)) > 3);
    for (const a of xs) {
        const o = up ? 'vertical' : 'horizontal';
        if (a.major_label_orientation !== o) a.major_label_orientation = o;
    }
}
function fetchPage(page) {
    const k = keyOf();
    if (S.cacheKey !== k) { S.cache.clear(); S.cacheKey = k; }
    if (S.cache.has(page)) return S.cache.get(page);
    const pr = send(pipe, ids.page, Object.assign({page: page}, shape()));
    S.cache.set(page, pr);
    return pr;
}
function setAxes() {
    // common scale: X across the top of the top row, Y down the left of
    // the first column; per cell: every cell its own
    for (let r = 0; r < S.rows; r++)
        for (let c = 0; c < S.cols; c++) {
            const f = figs[r * PC + c];
            const xa = f.above.find(a => a.type && a.type.includes('Axis'));
            const ya = f.left.find(a => a.type && a.type.includes('Axis'));
            // an axis whose cells name their positions differently (a
            // Baseline axis in a grid by antenna) has its labels on every cell
            if (xa) xa.visible = !S.common || r === 0 || S.xEach;
            if (ya) ya.visible = !S.common || c === 0 || S.yEach;
        }
    x_name.width = S.cols * S.frame[0];
    y_name.height = S.rows * S.frame[1];
}
function fitShape(n) {
    // the shape to show for n cells; true if it changed
    let r = S.wantRows, c = S.wantCols;
    if (n > 0 && n < r * c) { r = Math.ceil(n / Math.min(c, n)); c = Math.ceil(n / r); }
    const changed = (r !== S.rows || c !== S.cols);
    S.rows = r; S.cols = c;
    return changed;
}
function regrid() {
    S.frame = frameFor(S.rows, S.cols, S.common);
    const kids = [];
    for (let r = 0; r < S.rows; r++)
        for (let c = 0; c < S.cols; c++) kids.push([figs[r * PC + c], r, c]);
    // A figure not in the grid now is sized silently: sizing it out loud
    // runs Bokeh's grid layout for it, which throws while its view is
    // detached (taken out earlier) or not built yet (just put back) --
    // 2026-11-12, a 1 x 1 grid going back to 3 x 3.  Its view reads the
    // size when the grid lays it out.
    const inGrid = new Set((grid.children || []).map(k => k[0]));
    for (const [f] of kids) {
        const w = S.frame[0], h = S.frame[1];
        if (f.frame_width === w && f.frame_height === h) continue;
        if (inGrid.has(f)) { f.frame_width = w; f.frame_height = h; }
        else f.setv({frame_width: w, frame_height: h}, {silent: true});
    }
    const prev = grid.children || [];
    const same = prev.length === kids.length
        && prev.every((k, n) => k[0] === kids[n][0] && k[1] === kids[n][1] && k[2] === kids[n][2]);
    if (!same) {
        grid.children = kids;
        // Bokeh builds the new children's views asynchronously; a layout
        // pass before that (any text or size change) throws, so the grid
        // waits two frames before its next change (see show())
        S.settle = new Promise(res => requestAnimationFrame(() => requestAnimationFrame(res)));
    }
    if (!same) { S.settle.then(() => setAxes()); return; }
    setAxes();
}
function blank(f, src) {
    src.data = {image: [BLANK], x: [0], y: [0], dw: [1], dh: [1]};
    f.title.text = '\u00a0';
    const k = figs.indexOf(f);
    if (k >= 0) badges[k].text = '';
    f.outline_line_color = OUTLINE; f.outline_line_width = 1;
}
// a cell's badge (a statistic, top right) and outline (an outlier), if any
const OUTLINE = '#888888';
function mark(k, c) {
    const f = figs[k], b = badges[k];
    b.text = c.badge || '';
    b.setv({x: f.frame_width - 4, y: f.frame_height - 3, text_color: f.title.text_color,
            background_fill_color: f.background_fill_color});
    f.outline_line_color = c.outline || OUTLINE;
    f.outline_line_width = c.outline ? 2.5 : 1;
}
function apply(resp, page) {
    if (!resp || resp.cells == null) return;
    S.nPages = resp.n_pages; S.nCells = resp.n_cells; S.extent = resp.extent;
    if (!resp.partial) S.page = resp.page;
    x_name.text = resp.x_name; y_name.text = resp.y_name;
    const per = S.rows * S.cols, filled = new Set();
    S.syncing = true;
    try {
        for (const c of resp.cells) {
            const slot = c.index - S.page * per;
            if (slot < 0 || slot >= per) continue;
            const r = Math.floor(slot / S.cols), col = slot % S.cols;
            const f = figs[r * PC + col], src = sources[r * PC + col];
            filled.add(r * PC + col);
            f.title.text = c.title;
            mark(r * PC + col, c);
            if (c.axes) { states[r * PC + col].data = c.axes; setTicks(f, c.axes); }
            if (c.image != null)
                src.data = {image: [c.image], x: [c.x0], y: [c.y0], dw: [c.x1 - c.x0], dh: [c.y1 - c.y0]};
            else { src.data = {image: [BLANK], x: [c.x0], y: [c.y0], dw: [1], dh: [1]};
                   f.title.text = c.title + (c.note ? ' (' + c.note + ')' : ''); }
            if (c.own) S.own.add(r * PC + col); else S.own.delete(r * PC + col);
            if (!resp.partial || !S.common || c.own) {
                f.x_range.setv({start: c.x0, end: c.x1});
                f.y_range.setv({start: c.y0, end: c.y1});
            }
        }
        if (!resp.partial)
            for (let r = 0; r < S.rows; r++)
                for (let c = 0; c < S.cols; c++) {
                    const k = r * PC + c;
                    if (!filled.has(k)) { blank(figs[k], sources[k]); S.own.delete(k); }
                }
        // do the page's cells name their positions alike (png_export's
        // _same_ticks)?  If not, that axis is labelled on every cell
        if (!resp.partial) {
            const cats = (ax) => new Set(resp.cells.filter(c => c.axes)
                .map(c => JSON.stringify(c.axes[ax + '_cat'] ? c.axes[ax + '_cat'][0] : null)));
            // a cell with axes of its own (an axes override) labels them,
            // and then every cell does
            const own = resp.cells.some(c => c.own);
            const xEach = own || cats('x').size > 1, yEach = own || cats('y').size > 1;
            if (xEach !== S.xEach || yEach !== S.yEach) {
                S.xEach = xEach; S.yEach = yEach;
                regrid();
            }
        }
    } finally { S.syncing = false; }
    page_div.text = `page ${S.page + 1} of ${S.nPages}<br><small>${S.nCells} cells</small>`;
}
async function show(page, why) {
    page = Math.max(0, Math.min(page, S.nPages - 1));
    const gen = ++S.gen;
    if (S.settle) { await S.settle; if (gen !== S.gen) return; }
    status.text = (why || 'drawing') + '…';
    const t0 = performance.now();
    S.loading = true;
    let resp;
    try { resp = await fetchPage(page); } finally { if (gen === S.gen) S.loading = false; }
    if (gen !== S.gen) return;          // superseded
    if (resp && resp.error) {
        S.cache.clear();
        status.text = '<span style="color:#e06c75">' + resp.error + '</span>';
        return;
    }
    if (resp && !resp.partial && resp.n_cells != null && fitShape(resp.n_cells)) {
        // the cell count was not known when this page was asked for (no
        // hint from the application): shown again at the fitted shape
        S.nCells = resp.n_cells;
        S.cache.clear(); regrid();
        return show(0, why);
    }
    if (resp && resp.version != null && resp.version !== S.version) {
        // the source changed under the pages held (new flags, a commit):
        // only this one, just drawn, is current
        const mine = S.cache.get(page);
        S.cache.clear();
        if (mine && !resp.partial) S.cache.set(page, mine);
        S.version = resp.version;
    }
    apply(resp, page);
    status.text = `drawn in ${(performance.now() - t0).toFixed(0)} ms`;
    const col = resp.color || {};
    if (col.pending) {
        // the whole grid's range is still being found: this page was
        // colored by its own range; ask again until it is known
        S.cache.clear();
        status.text += '<br><span style="opacity:0.7">' + col.note + '</span>';
        clearTimeout(S.colorTimer);
        S.colorTimer = setTimeout(() => {
            if (gen === S.gen && S.color === 'grid' && !S.loading) show(S.page, 'coloring');
        }, 1500);
    }
    if (S.playing) prefetch();
}
function prefetch() {
    // playback: the next two pages on their way while this one shows
    for (let k = 1; k <= 2; k++) {
        let p = S.page + k;
        if (p >= S.nPages) { if (cb_loop.active.includes(0)) p -= S.nPages; else break; }
        fetchPage(p);
    }
}
const G = {
    go(page) { if (page === Infinity) page = S.nPages - 1; show(page); },
    step(d) {
        // playback does not overtake itself: a tick while a page is still
        // on its way is skipped (the next pages are prefetched meanwhile)
        if (S.playing && S.loading) return;
        let p = S.page + d;
        if (p < 0 || p >= S.nPages) {
            if (S.playing && cb_loop.active.includes(0)) p = (p + S.nPages) % S.nPages;
            else { if (S.playing) G.togglePlay(); return; }
        }
        show(p);
    },
    goto(page, viewport) {
        // a page put back after a reload (visplot's _PAGE_REATTACH_JS):
        // that page, zoomed as it was; resolves once it is drawn
        const p = Math.max(0, Math.min(+page || 0, Math.max(0, S.nPages - 1)));
        if (Array.isArray(viewport) && viewport.length === 4) S.viewport = viewport;
        if (p === S.page && !S.viewport) return Promise.resolve(null);
        S.cache.clear(); S.cacheKey = '';
        return show(p, 'restoring');
    },
    reshape() {
        const first = S.page * S.rows * S.cols;          // keep the first cell in view
        S.wantRows = +sel_rows.value; S.wantCols = +sel_cols.value;
        fitShape(S.nCells);
        regrid();
        S.nPages = Math.max(1, Math.ceil(S.nCells / (S.rows * S.cols)));
        show(Math.floor(first / (S.rows * S.cols)), 'reshaping');
    },
    recolor() { S.color = sel_color.value; clearTimeout(S.colorTimer); show(S.page, 'coloring'); },
    rescale() { S.common = sel_scale.value === 'common'; S.viewport = null; regrid(); show(S.page, 'rescaling'); },
    restyle(dark) {
        // the application's Light / Dark toggle: the chrome now (the cells'
        // pixels follow with redraw, once Python has the new palettes)
        const fg = dark ? '#d8d8d8' : '#333333', bg = dark ? '#1e1e1e' : '#ffffff';
        for (const f of figs) {
            f.background_fill_color = bg; f.border_fill_color = bg;
            f.title.text_color = fg;
            for (const a of [...f.above, ...f.left])
                if (a.type && a.type.includes('Axis'))
                    a.setv({major_label_text_color: fg, axis_line_color: fg,
                            major_tick_line_color: fg, minor_tick_line_color: fg});
        }
        for (const d of [page_div, status, probe, x_name, y_name])
            d.styles = Object.assign({}, d.styles, {color: fg});
        label_css.css = label_tpl.replace('%s', fg);
        for (const b of badges) b.setv({text_color: fg, background_fill_color: bg});
    },
    redraw() {
        // the same page again, drawn anew (new palettes)
        S.cache.clear(); S.cacheKey = '';
        if (S.nCells > 0) show(S.page, 'redrawing');
    },
    refit() {
        // the window or the grid's area changed size: cells to fit, the
        // page drawn again at that size
        const before = JSON.stringify(S.frame);
        regrid();
        if (JSON.stringify(S.frame) !== before && S.nCells > 0) show(S.page, 'resizing');
    },
    shown(on) {
        // the application showed the grid again (or left it): Python
        // catches up with what changed meanwhile -- flags added in a cell
        // drilled into, a commit -- and the page is drawn again if what is
        // on screen is out of date.  Not while the connection is still
        // opening (a message then drops the session; see connected()).
        if (!connected()) return Promise.resolve(null);
        return send(pipe, ids.shown, {on: !!on}).then((resp) => {
            if (!resp || resp.error) return resp;
            if (shown_js) {
                try { shown_js.execute(resp, {on: !!on}); }
                catch (e) { console.warn('grid shown callback failed:', e); }
            }
            if (on && resp.version != null && S.version != null && resp.version !== S.version
                    && S.nCells > 0) {
                S.cache.clear(); S.cacheKey = '';
                return show(S.page, 'flags changed: redrawing');
            }
            return resp;
        });
    },
    reload(why, nCells) {
        // the source changed (the application's Plot): page 1, full extent;
        // nCells, when the application knows it, sizes the grid at once.
        // A Plot stops playback -- unless it is playback's own step.
        clearTimeout(S.zoomTimer);
        if (S.playing && !S.outerBusy) G.togglePlay();
        S.cache.clear(); S.cacheKey = ''; S.viewport = null; S.page = 0; S.nPages = 1;
        S.gen++;
        if (nCells != null) S.nCells = +nCells;
        fitShape(S.nCells);
        regrid();
        return show(0, why || 'drawing');   // resolves once page 1 is drawn
    },
    togglePlay() {
        if (S.playing) {
            clearInterval(S.playing); S.playing = null; b_play.label = 'Play';
            if (S.outerPlay) { S.outerPlay = false; status.text = 'stopped'; }
            return;
        }
        // Every cell on one page (2026-11-13): nothing to page through, so
        // Play plays what the application offers (visplot: its sidebar's
        // stepper -- the next baseline, antenna, SPW or field, drawn as a
        // Plot).  A tick while a step is still on its way is skipped.
        const outer = (S.nPages <= 1 && G.outer) ? G.outer.label() : null;
        if (S.nPages <= 1 && !outer) {
            status.text = 'one page: nothing to play';
            return;
        }
        b_play.label = 'Pause';
        if (outer) {
            S.outerPlay = true;
            status.text = 'playing ' + outer;
            S.playing = setInterval(G.outerTick, 1000 / (+sel_speed.value));
            return;
        }
        S.playing = setInterval(() => G.step(1), 1000 / (+sel_speed.value));
        prefetch();
    },
    outerTick() {
        if (!S.playing || S.outerBusy || S.loading) return;
        S.outerBusy = true;
        const done = (ok) => {
            S.outerBusy = false;
            if (!ok && S.playing) G.togglePlay();
        };
        Promise.resolve(G.outer.step(cb_loop.active.includes(0)))
            .then(done, (e) => { console.warn('grid playback step failed:', e); done(false); });
    },
    stop() { if (S.playing) G.togglePlay(); },
    respeed() { if (S.playing) { G.togglePlay(); G.togglePlay(); } },
    async save() {
        status.text = 'writing PNG…';
        const r = await send(pipe, ids.save, Object.assign({page: S.page}, shape()));
        if (!r || !r.png) { status.text = 'PNG failed' + (r && r.error ? ': ' + r.error : ''); return; }
        const a = document.createElement('a');
        a.href = 'data:image/png;base64,' + r.png; a.download = r.name;
        document.body.appendChild(a); a.click(); a.remove();
        status.text = 'saved ' + r.name;
        window.__cvGridSaved = r.name;
    },
    onMove(ev) {
        const slot = ev.origin.tags[0], r = Math.floor(slot / PC), c = slot % PC;
        const index = S.page * S.rows * S.cols + r * S.cols + c;
        if (index >= S.nCells) { probe.text = ' '; return; }
        window.__cvGridProbe = {index: index, x: ev.x, y: ev.y};
        probe_pipe.send(ids.probe, {index: index, x: ev.x, y: ev.y},
                        (resp) => { probe.text = (resp && resp.text) || ' '; });
    },
    onTap(ev) {
        const slot = ev.origin.tags[0], r = Math.floor(slot / PC), c = slot % PC;
        const index = S.page * S.rows * S.cols + r * S.cols + c;
        if (index >= S.nCells) return;
        window.__cvGridTapped = (window.__cvGridTapped || []).concat([index]);
        pipe.send(ids.drill, {index: index}, (resp) => {
            if (resp && resp.text) status.text = resp.text;
            if (resp && drill_js) {
                try { drill_js.execute(resp, {index: index}); }
                catch (e) { console.warn('grid drill-down failed:', e); }
            }
        });
    },
    onRanges(ev) {
        if (S.syncing) return;
        const f = ev.origin, slot = f.tags[0];
        const vp = [f.x_range.start, f.x_range.end, f.y_range.start, f.y_range.end];
        // a cell with its own axes zooms alone; the others leave it be
        const alone = !S.common || S.own.has(slot);
        if (!alone) {
            S.syncing = true;
            try {
                for (let r = 0; r < S.rows; r++)
                    for (let c = 0; c < S.cols; c++) {
                        const g = figs[r * PC + c];
                        if (g === f || S.own.has(r * PC + c)) continue;
                        g.x_range.setv({start: vp[0], end: vp[1]});
                        g.y_range.setv({start: vp[2], end: vp[3]});
                    }
            } finally { S.syncing = false; }
        }
        clearTimeout(S.zoomTimer);
        S.zoomTimer = setTimeout(async () => {
            if (!alone) { S.viewport = vp; show(S.page, 'zooming'); return; }
            const r = Math.floor(slot / PC), c = slot % PC;
            const index = S.page * S.rows * S.cols + r * S.cols + c;
            const resp = await send(pipe, ids.page, Object.assign(
                {page: S.page, indices: [index]}, shape(), {viewport: vp}));
            apply(resp, S.page);
        }, 300);
    },
    onReset(ev) {
        clearTimeout(S.zoomTimer);
        S.viewport = null;
        show(S.page, 'resetting');
    },
    state() { return Object.assign({}, S, {cache: S.cache.size, rows: S.wantRows, cols: S.wantCols,
                                         shownRows: S.rows, shownCols: S.cols}); },
};
window.__cvGrid[key] = G;
// the application's playback beyond the pages (play_outer, 2026-11-13)
if (play_outer) {
    try { play_outer.execute(G, {}); }
    catch (e) { console.warn('grid play_outer failed:', e); }
}
regrid();
if (fit_to) window.addEventListener('resize', () => {
    clearTimeout(S.fitTimer);
    S.fitTimer = setTimeout(() => G.refit(), 250);
});
// The first page waits for the connection to Python: a message sent while
// the websocket is still opening makes cubevis reconnect, which drops the
// opening connection (and the session with it; seen 2026-11-11 when visplot
// starts in Grid).
function connected() {
    try { const m = pipe._mgr; return !m || (m.transport ? m.transport.isConnected() : false); }
    catch (e) { return true; }
}
if (autoload) {
    status.text = 'connecting…';
    (function first(n) {
        if (connected() || n >= 600) show(0, 'drawing');
        else setTimeout(() => first(n + 1), 100);
    })(0);
} else status.text = idle_text || '';
"""
