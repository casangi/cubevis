"""panel.py -- one plot of a calibration table, drawn with Bokeh's own glyphs.

Slice C1c (``devel/notes/drs/calplot/calplot_c1_proposal.md``, section
4.2): the grid's cells are images; one plot -- a cell opened from the
grid, or a view whose ``layout`` is ``"one"`` (K's delay by antenna, the
phases of every antenna overlaid) -- is drawn with native glyphs, so
each solution can be hovered and flagged (C2b: ``PanelFigures.add_flag_tools``).

Two halves:

* :func:`panel_data` (no Bokeh): the solutions of one quantity, as what
  the browser draws -- points (with a hover text each), lines broken
  where ``grid_source`` breaks them (flagged, a scan change, no
  solution), error bars, the legend, the ranges.  No NaN: a broken line
  is several lines, so the message is plain JSON.
* :class:`PanelFigures` (Bokeh): up to two figures, one above the other
  sharing the x axis (a view's ``also``: a gain's amplitude under its
  phase), and :data:`PANEL_JS`, which fills them from that data.

x is time (ms, a datetime axis), frequency (GHz) or antenna (its place
in the selection; a few solutions of one antenna side by side, one per
window and receptor).
"""
from __future__ import annotations

import datetime
import html
from types import SimpleNamespace
from typing import Optional, Sequence

import numpy as np

from .grid_source import (FLAGGED_COLOR, PENDING_COLOR, SCAN_LINE_COLOR, CalView, _display, _varies,
                          gap_breaks, missing_times, quantity_name, read_options,
                          receptor_names, scan_changes, solution_index)

__all__ = ["panel_data", "panel_points", "PanelFigures", "PANEL_JS", "MAX_POINTS"]

#: above this many solutions one plot is refused (ragavi's lesson at
#: 30,000 points, with headroom); the grid draws them as images
MAX_POINTS = 50_000


def _utc(t: float) -> str:
    return datetime.datetime.fromtimestamp(float(t), datetime.timezone.utc).strftime(
        "%Y-%m-%d %H:%M:%S")


def panel_points(reader, view: CalView, quantity: Optional[str] = None, *, spw=None,
                 antennas: Optional[Sequence[int]] = None, show_flagged: bool = False,
                 theme: str = "dark", refant: Optional[int] = None,
                 receptor_pair: bool = False, phase: str = "wrapped",
                 time_axis: str = "clock") -> SimpleNamespace:
    """The solutions of one plot with where they are drawn: ``s`` (the
    ``CalSamples``), ``x`` and ``y`` (in the plot's units: ms, GHz, the
    antenna's place; the quantity's display units), ``shown`` (drawn:
    unflagged, or all with *show_flagged*), and what ``panel_data`` needs
    besides (colors, labels).  Arguments as ``panel_data``'s.  calplot's
    flagging (C2) picks solutions from these, so a box takes exactly
    what is drawn under it."""
    from ..gridplot.palettes import categorical_cmap
    info = reader.info()
    quantity = quantity or view.quantity
    ants = list(range(len(info.antennas))) if not antennas else [int(a) for a in antennas]
    names = [info.antennas[a] for a in ants]
    opts = read_options(info, view, quantity, refant=refant, receptor_pair=receptor_pair,
                        phase=phase)
    s = reader.read(quantity, antenna=names, spw=spw, **opts)
    # every antenna's solutions: a window's solution times are theirs, not
    # only those of the antennas shown
    every = s if len(ants) == len(info.antennas) else None

    def all_of_them():
        nonlocal every
        if every is None:
            every = reader.read(quantity, spw=spw, **opts)
        return every
    by_index = view.x == "time" and time_axis == "index"
    units, conv = _display(quantity, s.units)
    y = conv(s.y, s).astype(np.float64)
    err = None
    if view.errors and s.error is not None and len(s) and _varies(s.error[~s.flag]):
        err = np.abs(conv(s.error, s).astype(np.float64))
    # antenna numbers of the samples are into ``info.antennas``
    shown = np.ones(len(s), bool) if show_flagged else ~s.flag
    rec_names = receptor_names(s, info)
    spw_ids = [w.id for w in info.spws]

    # colors
    if view.color_by == "antenna":
        cats = names
        key = np.array([ants.index(int(a)) for a in s.antenna], dtype=np.int64)
    elif view.color_by == "spw":
        cats = [f"spw {w}" for w in spw_ids]
        key = np.array([spw_ids.index(int(w)) for w in s.spw], dtype=np.int64)
    else:
        cats = rec_names
        key = s.receptor.astype(np.int64)
    pal = categorical_cmap(theme=theme, n=2 * max(1, len(cats)))
    colors = [pal[(2 * i) % len(pal)] for i in range(len(cats))]

    # x
    if by_index:
        times = np.unique(all_of_them().time)
        x = solution_index(s.time, times)
        x_label = "Solution, in time order (scan changes marked)"
    elif view.x == "time":
        x = s.time * 1000.0
        x_label = "Time (UTC)"
    elif view.x == "frequency":
        x = s.frequency / 1e9
        x_label = "Frequency (GHz)"
    else:
        # place in the selection, a little apart per (window, receptor)
        combos = sorted({(int(w), int(r)) for w, r in zip(s.spw, s.receptor)})
        width = 0.6 / max(1, len(combos))
        off = {c: (i - (len(combos) - 1) / 2) * width for i, c in enumerate(combos)}
        x = np.array([ants.index(int(a)) + off[(int(w), int(r))]
                      for a, w, r in zip(s.antenna, s.spw, s.receptor)], dtype=np.float64)
        x_label = "Antenna"
    y_label = s.label + (f" ({units})" if units else "")
    title = quantity_name(quantity) + (f" \u2014 {names[0]}" if len(names) == 1 else "")
    times = locals().get("times")
    return SimpleNamespace(**{k: v for k, v in locals().items()
                              if k not in ("reader", "view")})


def panel_data(reader, view: CalView, quantity: Optional[str] = None, *, spw=None,
               antennas: Optional[Sequence[int]] = None, show_flagged: bool = False,
               theme: str = "dark", max_points: int = MAX_POINTS, refant: Optional[int] = None,
               receptor_pair: bool = False, phase: str = "wrapped",
               time_axis: str = "clock") -> dict:
    """What one plot of *quantity* (default the view's) shows, for the
    antennas *antennas* (indices into ``info.antennas``; default all) and
    windows *spw* (ids; default all).  A dict of plain lists:

    ``title``, ``x_kind`` ("time", "frequency", "antenna"), ``x_label``,
    ``y_label``, ``ticks`` (antenna names, for "antenna"), ``x_range``,
    ``y_range``, ``pts`` {x, y, color, marker, tip}, ``lines`` {xs, ys,
    color}, ``err`` {x0, y0, x1, y1, color}, ``legend`` [[name, color]],
    ``n`` (solutions drawn), ``note`` (why nothing is, or "").

    *refant*, *receptor_pair*, *phase*: as ``CalGridSource``'s (C1d),
    applied where they mean something (``grid_source.read_options``).
    *time_axis* "index": a time view against each solution time's place
    in the table (``x_kind`` "index"), the scan changes drawn as lines.
    """
    P = panel_points(reader, view, quantity, spw=spw, antennas=antennas,
                     show_flagged=show_flagged, theme=theme, refant=refant,
                     receptor_pair=receptor_pair, phase=phase, time_axis=time_axis)
    (info, quantity, ants, names, opts, s, all_of_them, by_index, units, y, err, shown,
     rec_names, key, colors, cats, x, x_label, y_label, title, times) = (
        P.info, P.quantity, P.ants, P.names, P.opts, P.s, P.all_of_them, P.by_index, P.units,
        P.y, P.err, P.shown, P.rec_names, P.key, P.colors, P.cats, P.x, P.x_label, P.y_label,
        P.title, P.times)

    out = dict(title=title, x_kind="index" if by_index else view.x, x_label=x_label,
               y_label=y_label,
               ticks=names if view.x == "antenna" else [], legend=[[c, colors[i]]
                                                                   for i, c in enumerate(cats)],
               pts=dict(x=[], y=[], color=[], marker=[], tip=[]),
               lines=dict(xs=[], ys=[], color=[]), err=dict(x0=[], y0=[], x1=[], y1=[], color=[]),
               n=0, note="", x_range=[0.0, 1.0], y_range=[0.0, 1.0])
    n = int(shown.sum())
    if n == 0:
        out["note"] = "all flagged" if len(s) else "no solutions"
        return out
    if n > max_points:
        out["note"] = (f"{n:,} solutions: too many for one plot (at most {max_points:,}); "
                       "select fewer antennas or windows")
        return out

    # points and their hover text
    idx = np.nonzero(shown)[0]
    pts = out["pts"]
    for k in idx:
        tip = [info.antennas[int(s.antenna[k])], rec_names[int(s.receptor[k])]
               if int(s.receptor[k]) < len(rec_names) else str(int(s.receptor[k])),
               f"spw {int(s.spw[k])}"]
        if view.x == "frequency":
            tip.append(f"{s.frequency[k] / 1e9:.6f} GHz (ch {int(s.channel[k])})")
        tip.append(_utc(s.time[k]))
        v = f"{y[k]:.5g} {units}".rstrip()
        if err is not None and np.isfinite(err[k]):
            v += f" \u00b1 {err[k]:.2g}"
        tip.append(v)
        if s.scans:
            tip.append(f"scan {s.scans[int(s.scan[k])]}")
        if s.refant is not None and s.refant[k] >= 0 and s.refant[k] != s.antenna[k]:
            tip.append(f"ref {info.antennas[int(s.refant[k])]}")
        flagged = bool(s.flag[k])
        pending = s.pending is not None and bool(s.pending[k])
        if flagged:
            tip.append("(flagged, not yet written)" if pending else "(flagged)")
        elif pending:
            tip.append("(unflagged, not yet written)")
        pts["x"].append(float(x[k]))
        pts["y"].append(float(y[k]))
        pts["color"].append((PENDING_COLOR if pending else FLAGGED_COLOR) if flagged
                            else colors[int(key[k])])
        pts["marker"].append("x" if flagged else "circle")
        pts["tip"].append(html.escape("  ".join(tip)))
    out["n"] = len(idx)

    # error bars
    if err is not None:
        e = out["err"]
        for k in idx:
            if np.isfinite(err[k]) and not s.flag[k]:
                e["x0"].append(float(x[k]))
                e["x1"].append(float(x[k]))
                e["y0"].append(float(y[k] - err[k]))
                e["y1"].append(float(y[k] + err[k]))
                e["color"].append(colors[int(key[k])])

    # lines, broken where the grid's are
    if view.lines and view.x != "antenna":
        missing = missing_times(all_of_them(), info.ragged) if view.x == "time" else {}
        if view.x == "time":
            groups = np.stack([s.antenna, s.spw, s.receptor, s.channel], 1)
        else:
            groups = np.stack([s.antenna, s.spw, s.receptor, s.time_index], 1)
        _, inv = np.unique(groups, axis=0, return_inverse=True)
        inv = inv.ravel()
        lines = out["lines"]
        for g in range(int(inv.max()) + 1):
            sel = np.nonzero(inv == g)[0]
            sel = sel[np.argsort(x[sel], kind="stable")]
            cut = s.flag[sel].copy()                                  # a line breaks at a flag
            brk = (gap_breaks(s.time[sel], missing.get((int(s.antenna[sel[0]]),
                                                        int(s.spw[sel[0]]))))
                   if view.x == "time" else None)
            run: list = []
            for j, k in enumerate(sel):
                if cut[j] or (brk is not None and brk[j]) or not np.isfinite(y[k]):
                    if len(run) > 1:
                        lines["xs"].append([float(x[i]) for i in run])
                        lines["ys"].append([float(y[i]) for i in run])
                        lines["color"].append(colors[int(key[run[0]])])
                    run = [] if cut[j] or not np.isfinite(y[k]) else [k]
                else:
                    run.append(k)
            if len(run) > 1:
                lines["xs"].append([float(x[i]) for i in run])
                lines["ys"].append([float(y[i]) for i in run])
                lines["color"].append(colors[int(key[run[0]])])

    # ranges
    xs = np.asarray(pts["x"])
    ys = np.asarray(pts["y"])
    x0, x1 = float(xs.min()), float(xs.max())
    if view.x == "antenna":
        x0, x1 = -0.5, len(ants) - 0.5
    else:
        dx = (x1 - x0) * 0.02 or (1.0 if by_index else 60_000.0 if view.x == "time" else 0.001)
        x0, x1 = x0 - dx, x1 + dx
    if quantity == "phase" and units == "deg" and "unwrap" not in opts:
        y0, y1 = -190.0, 190.0
    else:
        lo, hi = ys, ys
        if out["err"]["y0"]:
            lo = np.r_[ys, out["err"]["y0"]]
            hi = np.r_[ys, out["err"]["y1"]]
        y0, y1 = float(np.min(lo)), float(np.max(hi))
        if quantity in ("amplitude", "tsys", "snr") and y0 >= 0 and y0 < 0.25 * y1:
            y0 = 0.0
        dy = (y1 - y0) * 0.06 or max(abs(y1) * 0.05, 1.0)
        y0, y1 = (y0 - dy if y0 != 0.0 else y0), y1 + dy
    out["x_range"], out["y_range"] = [x0, x1], [y0, y1]
    if by_index:
        for b in scan_changes(all_of_them(), times):
            out["lines"]["xs"].append([b, b])
            out["lines"]["ys"].append([y0, y1])
            out["lines"]["color"].append(SCAN_LINE_COLOR)
    return out


# ---------------------------------------------------------------------- #
# The browser                                                              #
# ---------------------------------------------------------------------- #

#: fills the panel's figures from ``panel_data`` dicts.  Args: figs, srcs
#: (per figure: {pts, lines, err}), tickers {time, basic, fixed},
#: formatters {time, basic}, legend_div, title_div, note_divs.
#: Installed as ``window.__cvCalPanel[uid] = fill(list, keep)``; *keep*:
#: the axes stay as they are (zoomed in to flag, C2), only the points change.
PANEL_JS = r"""
window.__cvCalPanel = window.__cvCalPanel || {};
const esc = (t) => String(t).replace(/[&<>]/g, (c) => ({'&': '&amp;', '<': '&lt;', '>': '&gt;'}[c]));
window.__cvCalPanel[uid] = function (panels, keep) {
    panels = panels || [];
    for (let i = 0; i < figs.length; i++) {
        const f = figs[i], d = panels[i], S = srcs[i];
        f.visible = !!d;
        if (!d) continue;
        S.pts.data = {x: d.pts.x, y: d.pts.y, color: d.pts.color, marker: d.pts.marker,
                      tip: d.pts.tip};
        S.lines.data = {xs: d.lines.xs, ys: d.lines.ys, color: d.lines.color};
        S.err.data = {x0: d.err.x0, y0: d.err.y0, x1: d.err.x1, y1: d.err.y1,
                      color: d.err.color};
        const ax = f.below[0], ay = f.left[0];
        if (d.x_kind === 'time') {
            ax.ticker = tickers.time; ax.formatter = formatters.time;
            ax.major_label_overrides = new Map();
        } else if (d.x_kind === 'antenna') {
            tickers.fixed.ticks = d.ticks.map((_, k) => k);
            ax.ticker = tickers.fixed; ax.formatter = formatters.basic;
            ax.major_label_overrides = new Map(d.ticks.map((t, k) => [k, t]));
        } else {
            ax.ticker = tickers.basic; ax.formatter = formatters.basic;
            ax.major_label_overrides = new Map();
        }
        ax.axis_label = (i === figs.length - 1 || !panels[i + 1]) ? d.x_label : '';
        ay.axis_label = d.y_label;
        for (const [r, v] of [[f.x_range, d.x_range], [f.y_range, d.y_range]]) {
            if (keep) r.setv({reset_start: v[0], reset_end: v[1]});
            else r.setv({start: v[0], end: v[1], reset_start: v[0], reset_end: v[1]});
        }
        note_divs[i].text = d.note ? esc(d.note) : '';
        note_divs[i].visible = !!d.note;
    }
    const d0 = panels[0];
    title_div.text = d0 ? '<b>' + esc(d0.title) + '</b>' : '';
    legend_div.text = d0 ? d0.legend.slice(0, 40).map(([n, c]) =>
        '<span style="white-space:nowrap;margin-right:10px"><span style="color:' + c +
        ';font-size:15px">\u25cf</span> ' + esc(n) + '</span>').join(' ') +
        (d0.legend.length > 40 ? ' \u2026' : '') : '';
};
"""


#: a click on a solution while Flag or Unflag is the chosen drag tool:
#: where, in the plot's units, and its units per screen pixel (so Python
#: takes the solution drawn nearest, within a few pixels).  Args: comm,
#: msg_id, fig, panel, ft, ut (the figure's FlagTools), cb (the reply's
#: CustomJS, given ``{response}``).
_CLICK_JS = r"""
const act = fig.toolbar.active_drag;
if (act !== ft && act !== ut) return;
const g = cb_data && cb_data.geometries;
if (!g || !isFinite(g.x) || !isFinite(g.y)) return;
const w = fig.inner_width || fig.width || 1, h = fig.inner_height || fig.height || 1;
const msg = {x: g.x, y: g.y, panel: panel, flag: act === ft,
             px: (fig.x_range.end - fig.x_range.start) / w,
             py: (fig.y_range.end - fig.y_range.start) / h};
if (window.__cvSetBusy) window.__cvSetBusy(true);
comm.send(msg_id, msg, (resp) => {
    if (window.__cvSetBusy) window.__cvSetBusy(false);
    cb.execute(fig, {response: resp});
});
"""


class PanelFigures:
    """Two Bokeh figures for :data:`PANEL_JS` (the second shown when a
    view has ``also``), sharing the x range, with what fills them.

    ``layout``: a column of a header row (back button, title, legend) and
    the figures; ``figs``; ``script_args(uid)`` for ``PANEL_JS``.
    """

    def __init__(self, back_button=None, *, theme: str = "dark") -> None:
        from bokeh.layouts import column, row
        from bokeh.models import (BasicTicker, BasicTickFormatter, ColumnDataSource,
                                  DatetimeTickFormatter, DatetimeTicker, Div, FixedTicker,
                                  HoverTool, Range1d)
        from bokeh.plotting import figure
        self.tickers = {"time": DatetimeTicker(), "basic": BasicTicker(),
                        "fixed": FixedTicker(ticks=[])}
        self.formatters = {"time": DatetimeTickFormatter(
            hours="%H:%M", minutes="%H:%M", hourmin="%H:%M", seconds="%H:%M:%S",
            minsec="%H:%M:%S", days="%m-%d %H:%M"), "basic": BasicTickFormatter()}
        xr = Range1d(0, 1)
        self.figs, self.srcs, self.note_divs = [], [], []
        self.pts_renderers: list = []
        self.flag_tools: list = []
        for i in range(2):
            f = figure(x_range=xr, y_range=Range1d(0, 1), sizing_mode="stretch_both",
                       tools="pan,wheel_zoom,box_zoom,reset", active_drag="box_zoom",
                       toolbar_location="right", min_height=160, visible=(i == 0),
                       output_backend="canvas")
            f.xaxis.ticker = self.tickers["time"]
            f.xaxis.formatter = self.formatters["time"]
            src = {"pts": ColumnDataSource(dict(x=[], y=[], color=[], marker=[], tip=[])),
                   "lines": ColumnDataSource(dict(xs=[], ys=[], color=[])),
                   "err": ColumnDataSource(dict(x0=[], y0=[], x1=[], y1=[], color=[]))}
            f.multi_line("xs", "ys", source=src["lines"], line_color="color", line_width=1,
                         line_alpha=0.7)
            f.segment("x0", "y0", "x1", "y1", source=src["err"], line_color="color",
                      line_width=1, line_alpha=0.8)
            pts = f.scatter("x", "y", source=src["pts"], marker="marker", color="color",
                            size=6, line_width=1.5)
            self.pts_renderers.append(pts)
            f.add_tools(HoverTool(renderers=[pts], tooltips="@tip{safe}"))
            f.toolbar.logo = None
            self.figs.append(f)
            self.srcs.append(src)
            self.note_divs.append(Div(text="", visible=False,
                                      styles={"color": "var(--cv-muted, #a6adc8)",
                                              "padding-left": "60px"}))
        self.title_div = Div(text="", styles={"color": "var(--cv-chip-b, #cdd6f4)",
                                              "font-size": "14px", "line-height": "26px",
                                              "padding-left": "6px", "white-space": "nowrap"})
        self.legend_div = Div(text="", sizing_mode="stretch_width",
                              styles={"color": "var(--cv-chip-b, #cdd6f4)", "font-size": "12px",
                                      "line-height": "26px", "padding-left": "12px"})
        head = [back_button] if back_button is not None else []
        self.header = row(*head, self.title_div, self.legend_div, sizing_mode="stretch_width")
        self.layout = column(self.header, self.note_divs[0], self.figs[0], self.note_divs[1],
                             self.figs[1], sizing_mode="stretch_both", visible=False)

    def add_flag_tools(self, comm, box_id: str, click_id: str, response_callback) -> list:
        """Flag and Unflag (``FlagTool``) on each figure, and a click on a
        solution while one of them is chosen (C2b): a box goes to
        *box_id* with ``panel`` the figure's number; a click to
        *click_id* with the point, the axes' units per pixel, the panel
        and whether it flags.  *response_callback* (a ``CustomJS``) gets
        each reply as ``cb_data.response`` (the click's too).  Returns the
        tools."""
        from bokeh.models import CustomJS, TapTool
        from cubevis.bokeh.tools._flag_tool import FlagTool
        out = []
        for i, f in enumerate(self.figs):
            ft = FlagTool(flag=True, comm=comm, msg_id=box_id, panel=str(i),
                          response_callback=response_callback)
            ut = FlagTool(flag=False, comm=comm, msg_id=box_id, panel=str(i),
                          response_callback=response_callback)
            # active but not in the toolbar: it does nothing alone, only
            # while Flag or Unflag is chosen
            tap = TapTool(renderers=[self.pts_renderers[i]], behavior="inspect", visible=False)
            tap.callback = CustomJS(
                args=dict(comm=comm, msg_id=click_id, fig=f, panel=str(i), ft=ft, ut=ut,
                          cb=response_callback),
                code=_CLICK_JS)
            f.add_tools(ft, ut, tap)
            out += [ft, ut]
        self.flag_tools = out
        return out

    def script_args(self, uid: str) -> dict:
        return dict(uid=uid, figs=self.figs, srcs=self.srcs, tickers=self.tickers,
                    formatters=self.formatters, legend_div=self.legend_div,
                    title_div=self.title_div, note_divs=self.note_divs)
