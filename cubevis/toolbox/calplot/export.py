"""export.py -- calplot's pages as PNG files, with no window (slice C1e1).

``calplot(caltable, plotfile=...)`` writes what the window would show and
returns, without starting a browser (plotbandpass's ``figfile``, AIPS'
SNPLT to a file); the window's **Save PNG…** writes what it shows through
the same function (C1e2), its pattern a preference (``calplot.png``,
default ``{table}-plot/page{page}.png``).  Every picture is headed by the
table, its type and the view (C1e2: a PNG is often all a reader has).
Two kinds of page:

* a **grid** view: pages of cells, written exactly as the window's Save
  PNG writes them (``gridplot.grid_view.write_page``: the same cells, the
  same compositor), at the size the window's grid area gives each cell,
  with the status line as the footer;
* a **one-plot** view (K's delay by antenna, the antennas overlaid), or a
  cell opened in the window:
  :func:`panel_png` draws ``panel.panel_data``'s points, lines, error
  bars and legend with matplotlib, the data the browser draws with Bokeh.

What is written is named by *plotfile*, a template:

* ``{antenna}``: one antenna per page, and its name in the file name
  (plotbandpass's ``base.antX``);
* ``{spw}``: each window on pages of its own, its id in the name
  (``.spwY``);
* ``{page}``: the page number, ``01`` (or a format: ``{page:03d}``, as
  plotbandpass's ``figfileSequential``);
* ``{value}``: the first antenna on the page (visplot's name for it);
* ``{table}``: the table's file name (``tl016b.bpass``);
* ``{view}``: the view, short (``amplitude-frequency``, ``delay-antenna``,
  ``phase-time-overlaid``: :func:`view_slug`).

A folder in the pattern is made if need be (the default,
``{table}-plots/{view}-page{page}.png``, collects a table's pictures in a
folder of their own, one name per view); a relative pattern is
taken from Python's working directory.  Without ``{page}`` or ``{antenna}``,
several pages written are ``<root>-pageNN``; one is *plotfile* itself.
``exprange`` picks pages as visplot's does (``"all"``, ``"current"``: the
first, or ``"1-3,5"``); with ``{antenna}`` a page is an antenna, so
``"1-3"`` is the first three antennas shown.

Nothing here imports Bokeh.
"""
from __future__ import annotations

import datetime
import logging
import math
import os
import re
import string
from typing import Optional, Sequence, Tuple

import numpy as np

log = logging.getLogger(__name__)

__all__ = ["write_pages", "panel_png", "FIELDS"]

#: the names a plotfile template may use
FIELDS = ("page", "antenna", "spw", "value", "table", "view")

#: Save PNG's pattern before a preference says otherwise (Darrell, 2026-12-18:
#: a table's pages collected in a folder of their own; the view in the name
#: so that saving another view does not write over the first)
DEFAULT_PATTERN = "{table}-plots/{view}-page{page}.png"


def _fields(template: str) -> set:
    try:
        names = {f for _l, f, _s, _c in string.Formatter().parse(template) if f is not None}
    except ValueError as exc:
        raise ValueError(f"plotfile={template!r}: {exc}") from None
    bad = sorted(n or "{}" for n in names if n not in FIELDS)
    if bad:
        raise ValueError(f"plotfile={template!r}: no field {', '.join(bad)} "
                         f"(it may use {', '.join('{' + f + '}' for f in FIELDS)})")
    return names


def _safe(text: str) -> str:
    return re.sub(r"[^\w.+-]+", "_", str(text)) or "_"


def _pages(want, n_pages: int, what: str = "page") -> list:
    """1-based page numbers *want* names (``parse_exprange``'s value)."""
    if want == "current":
        return [1]
    if want == "all":
        return list(range(1, n_pages + 1))
    pages = [p for p in want if p <= n_pages]
    if len(pages) < len(want):
        log.warning("exprange: only %d %s(s); %s skipped", n_pages, what,
                    [p for p in want if p > n_pages])
    if not pages:
        raise ValueError(f"exprange: no {what} of {n_pages} is in {want}")
    return pages


class _Namer:
    """File names from the template, with ``_pageNN`` added where several
    pages would otherwise share one."""

    def __init__(self, plotfile: str) -> None:
        path = os.path.expanduser(str(plotfile).strip())
        if not path:
            raise ValueError("plotfile: empty")
        if not os.path.splitext(path)[1]:
            path += ".png"
        self.fields = _fields(path)
        # {page} alone is zero-padded to two, as visplot names pages
        self.template = path.replace("{page}", "{page:02d}")
        self.distinct = bool({"page", "antenna"} & self.fields)

    def __call__(self, *, page: int, n_files: int, antenna: str, spw: str,
                 table: str = "table", view: str = "view") -> str:
        path = self.template.format(page=page, antenna=_safe(antenna), spw=spw,
                                    value=_safe(antenna), table=_safe(table), view=view)
        if n_files > 1 and not self.distinct:
            root, ext = os.path.splitext(path)
            path = f"{root}-page{page:02d}{ext}"
        return path


def view_slug(name: str) -> str:
    """A view's name, short, for a file name: its words, lower case, without
    "against", "by" and "antennas" ("Phase against time, antennas overlaid"
    -> ``phase-time-overlaid``; "Delay by antenna" -> ``delay-antenna``)."""
    words = [w for w in re.findall(r"[a-z0-9]+", name.lower())
             if w not in ("against", "by", "antennas")]
    return "-".join(words) or "view"


def heading(plotter, *, spw=None, antenna: Optional[str] = None,
            page: Optional[Tuple[int, int]] = None) -> str:
    """A picture's heading: the table, its type and the view, then the one
    window or antenna it holds, then the page when there are several
    (``tl016b.bpass \u2014 B \u00b7 Amplitude against frequency \u00b7 spw 2 \u00b7 BR``)."""
    info = plotter.info
    parts = [plotter.shown.name]
    if spw is not None:
        parts.append(f"spw {spw}")
    if antenna:
        parts.append(antenna)
    if page and page[1] > 1:
        parts.append(f"page {page[0]} of {page[1]}")
    return (f"{os.path.basename(plotter._path)} \u2014 {info.caltype or 'calibration'} \u00b7 "
            + " \u00b7 ".join(parts))


def write_pages(plotter, plotfile: str, *, exprange="all", dpi: int = 100,
                size: Optional[Tuple[int, int]] = None, rows: Optional[int] = None,
                cols: Optional[int] = None, viewport=None, common: bool = True):
    """*plotter*'s view (a ``CalPlotter``) as PNG pages named by
    *plotfile*.  *size*: each grid cell's plot area in pixels (default:
    what the window's grid area gives it at the grid's shape), or the
    whole plot's for a one-plot view.  *rows*, *cols* (the most a page
    holds; default the plotter's), *viewport* (a zoom, ``(x0, x1, y0,
    y1)``; default the full extent) and *common* (the cells share their
    axes) are the window's when its Save PNG… calls.  Returns the path, or
    the list of paths when several are written."""
    from cubevis.toolbox.gridplot.grid_view import (fit_grid_shape, frame_size, parse_exprange,
                                                    write_page)
    from .cal_plotter import GRID_AREA

    name = _Namer(plotfile)
    want = parse_exprange(exprange)
    dpi = int(dpi)
    if dpi < 10:
        raise ValueError(f"dpi={dpi}: at least 10")
    src, info, view = plotter.source, plotter.info, plotter.shown
    table = os.path.basename(plotter._path)
    slug = view_slug(view.name)
    per_ant = "antenna" in name.fields
    keep_spw = src.spw
    spws = ([None] if "spw" not in name.fields
            else list(keep_spw) if keep_spw else [w.id for w in info.spws])
    out = []
    try:
        for w in spws:
            if w is not None:
                src.set(spw=[w])
            spw_text = (str(w) if w is not None else
                        "all" if src.spw is None else "_".join(str(i) for i in src.spw))
            footer = plotter.status_text()
            labels = list(src.labels())
            one_spw = w if w is not None else (src.spw[0] if src.spw and len(src.spw) == 1
                                               else None)
            if view.layout == "grid" and not plotter.drilled:
                r0, c0 = int(rows or plotter._rows), int(cols or plotter._cols)
                shape = (1, 1) if per_ant else fit_grid_shape(r0, c0, len(labels))
                per = shape[0] * shape[1]
                n_pages = max(1, math.ceil(len(labels) / per))
                cell = (tuple(size) if size else
                        frame_size(GRID_AREA, (200, 140), shape[0], shape[1], common))
                vp = (tuple(float(v) for v in viewport) if viewport is not None
                      else tuple(src.extent()) if common else None)
                pages = _pages(want, n_pages, "antenna" if per_ant else "page")
                for page in pages:
                    idx = list(range((page - 1) * per, min(len(labels), page * per)))
                    first = labels[idx[0]] if idx else "empty"
                    path = name(page=page, n_files=len(pages), antenna=first, spw=spw_text,
                                table=table, view=slug)
                    head = heading(plotter, spw=one_spw,
                                   antenna=first if per_ant and idx else None,
                                   page=None if per_ant else (page, n_pages))
                    out.append(write_page(src, idx, path, cols=shape[1], size=cell,
                                          viewport=vp, common=common, theme=plotter._theme,
                                          footer=footer, dpi=dpi, heading=head))
                    log.info("wrote %s (page %d of %d)", out[-1], page, n_pages)
            else:
                # one plot: a one-plot view, or a cell opened in the window
                ants = list(src.antennas)
                groups = [[a] for a in ants] if per_ant else [ants]
                pages = _pages(want, len(groups), "antenna" if per_ant else "page")
                for page in pages:
                    group = groups[page - 1]
                    one = info.antennas[group[0]] if len(group) == 1 else None
                    path = name(page=page, n_files=len(pages),
                                antenna=info.antennas[group[0]] if group else "empty",
                                spw=spw_text, table=table, view=slug)
                    out.append(panel_png(plotter.panels(antennas=group), path,
                                         theme=plotter._theme,
                                         size=tuple(size) if size else GRID_AREA,
                                         footer=footer, dpi=dpi,
                                         heading=heading(plotter, spw=one_spw, antenna=one)))
                    log.info("wrote %s", out[-1])
    finally:
        if spws != [None]:
            src.set(spw=keep_spw)
    return out[0] if len(out) == 1 else out


# ---------------------------------------------------------------------- #
# one plot, from panel_data                                                #
# ---------------------------------------------------------------------- #
def _x_values(d: dict, xs) -> np.ndarray:
    import matplotlib.dates as mdates
    x = np.asarray(xs, dtype=np.float64)
    if d["x_kind"] == "time":            # ms since 1970, matplotlib's date epoch
        return x / 86_400_000.0 + mdates.date2num(datetime.datetime(1970, 1, 1))
    return x


def panel_png(panels: Sequence[dict], path: str, *, theme: str = "light",
              size: Tuple[int, int] = (1100, 640), footer: Optional[str] = None,
              dpi: int = 100, heading: Optional[str] = None) -> str:
    """*panels* (``panel_data`` dicts, drawn one above the other sharing x,
    as the window's panel draws them) as a PNG at *path*, *size* pixels at
    100 dpi (*dpi* scales the whole picture), *heading* the line above
    everything.  Returns the absolute path."""
    import textwrap

    import matplotlib
    matplotlib.use("Agg", force=False)
    import matplotlib.dates as mdates
    import matplotlib.pyplot as plt
    from matplotlib.lines import Line2D

    from cubevis.toolbox.gridplot.png_export import THEMES, _plain_text
    from .grid_source import SCAN_LINE_COLOR

    th = THEMES["dark" if theme == "dark" else "light"]
    w, h = (int(size[0]), int(size[1]))
    lines_text = textwrap.wrap(_plain_text(footer or ""), max(40, int(w / 5.6)))
    foot_px = 14 * len(lines_text) + (8 if lines_text else 0)
    head_px = 26 if heading else 0
    total = h + foot_px + head_px
    fig = plt.figure(figsize=(w / 100.0, total / 100.0), dpi=100,
                     facecolor=th.figure)
    try:
        n = max(1, len(panels))
        bottom = (foot_px + 46) / total
        top = 1 - (52 + head_px) / total
        left, right = 78 / w, 1 - 20 / w
        if heading:
            fig.text(left, 1 - (head_px * 0.55) / total, _plain_text(heading),
                     color=th.text, fontsize=10.5, fontweight="bold", ha="left",
                     va="center")
        step = (top - bottom) / n
        axes = []
        for i, d in enumerate(panels):
            y1 = top - i * step
            ax = fig.add_axes([left, y1 - step + (0.035 if i < n - 1 else 0), right - left,
                               step - (0.035 if i < n - 1 else 0)],
                              sharex=axes[0] if axes else None, facecolor=th.axes)
            axes.append(ax)
            for sp in ax.spines.values():
                sp.set_edgecolor(th.spine)
            ax.tick_params(colors=th.text, labelsize=8)
            ax.grid(True, color=th.grid, linewidth=0.6, zorder=0)
            ax.set_ylabel(d.get("y_label", ""), color=th.text, fontsize=9)
            ax.set_xlim(*_x_values(d, d["x_range"]))
            ax.set_ylim(*d["y_range"])
            for xs, ys, c in zip(d["lines"]["xs"], d["lines"]["ys"], d["lines"]["color"]):
                # a scan change (time_axis "index"): vertical, two points, in
                # its gray -- a line's own color can be that gray too
                scan = c == SCAN_LINE_COLOR and len(xs) == 2 and xs[0] == xs[1]
                ax.plot(_x_values(d, xs), ys, color=c, linewidth=0.7 if scan else 1.0,
                        linestyle="--" if scan else "-", alpha=0.8, zorder=2)
            e = d["err"]
            if e["x0"]:
                ax.vlines(_x_values(d, e["x0"]), e["y0"], e["y1"], colors=e["color"],
                          linewidth=0.8, alpha=0.8, zorder=2)
            p = d["pts"]
            if p["x"]:
                px = _x_values(d, p["x"])
                mk = np.asarray(p["marker"])
                col = np.asarray(p["color"])
                for m, style in (("circle", "o"), ("x", "x")):
                    sel = mk == m
                    if sel.any():
                        ax.scatter(px[sel], np.asarray(p["y"])[sel], s=16, marker=style,
                                   c=list(col[sel]), linewidths=1.2 if m == "x" else 0,
                                   zorder=3)
            if d.get("note"):
                ax.text(0.5, 0.5, d["note"], transform=ax.transAxes, ha="center",
                        va="center", color=th.muted, fontsize=10, style="italic")
            if d["x_kind"] == "antenna":
                ax.set_xticks(range(len(d["ticks"])), d["ticks"], rotation=0)
            elif d["x_kind"] == "time":
                ax.xaxis.set_major_formatter(mdates.DateFormatter("%H:%M", tz=datetime.timezone.utc))
            if i < n - 1:
                ax.tick_params(labelbottom=False)
            if i == 0:
                ax.set_title(d.get("title", ""), color=th.text, fontsize=10.5, loc="left",
                             pad=22 if d.get("legend") else 6)
                if d.get("legend"):
                    items = list(d["legend"])
                    ncol = min(8, len(items))
                    nrow = math.ceil(len(items) / ncol)
                    # matplotlib fills a legend column by column: ordered so
                    # that it reads across, as the window's does
                    items = [items[r * ncol + c] for c in range(ncol) for r in range(nrow)
                             if r * ncol + c < len(items)]
                    handles = [Line2D([], [], marker="o", linestyle="", color=c,
                                      markersize=5) for _n, c in items]
                    leg = ax.legend(handles, [nm for nm, _c in items],
                                    loc="lower right", bbox_to_anchor=(1.0, 1.0),
                                    ncol=ncol, fontsize=8, frameon=False,
                                    handletextpad=0.2, columnspacing=1.0, borderaxespad=0.2)
                    for t in leg.get_texts():
                        t.set_color(th.text)
        if axes:
            last = panels[-1]
            axes[-1].set_xlabel(last.get("x_label", ""), color=th.text, fontsize=9)
        for k, line in enumerate(lines_text):
            fig.text(10 / w, (foot_px - 8 - 14 * k - 10) / total, line,
                     color=th.muted, fontsize=7.5, ha="left", va="bottom")
        path = os.path.abspath(path)
        os.makedirs(os.path.dirname(path) or ".", exist_ok=True)
        fig.savefig(path, dpi=100 * dpi / 100.0, facecolor=th.figure)
    finally:
        plt.close(fig)
    return path
