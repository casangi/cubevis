"""cal_plotter.py -- calplot's window: a calibration table as a grid of antennas.

Slice C1b (``devel/notes/drs/calplot/calplot_c1_proposal.md``, sections
4.1 and 5): the window visplot opens, built from the shared objects in
``cubevis.toolbox.window`` -- the rail with its Data and View drawers, the
toolbar's chips with ◀ ▶, the keys, the status area, Light / Dark --
around a ``GridView`` of a ``CalGridSource``: one cell per antenna, the
table type's default view first.

What is calplot's own here: the table and its selection (antennas,
spectral windows), the views of its type (``default_views``), the keys'
meanings, and the status text.

Flagging (C2b, ``flag_controls.py``): in one plot, Flag and Unflag in the
plot's toolbar take the solutions drawn in a box, or the one clicked;
the flag strip under the plots holds what a flag reaches, its reason,
Undo / Redo / Clear and the pending count; the Flag drawer the Export /
commit menu.  Nothing is written to the table until Write flags.

One plot (C1c): a view whose ``layout`` is ``"one"`` (K's delay by
antenna, phases of all antennas overlaid), and a cell tapped in the grid
(its antenna alone, with the view's ``also`` below: a gain's amplitude
under its phase), are drawn in place of the grid by ``panel.py``, with
Bokeh's glyphs.  ◀ ▶ step the antenna there; Esc (or G) goes back to the
grid and the antennas it showed.

Same protocol as visplot, iclean and ``GridApp`` (``cubevis.exe``):
``plotter(exec_context, app_id)`` returns ``(app_context, task)``;
``show()`` puts the window in a notebook cell.  The task wrapper is
``cubevis.calplot`` (``cubevis/private/casatasks/calplot.py``)::

    from cubevis.toolbox.calplot.cal_plotter import CalPlotter
    CalPlotter("tl016b.gff").show()                     # in a notebook

Selection and stepping happen in the browser; the browser sends what is
selected (``select``) and Python changes the source (``CalGridSource.set``)
and answers with the status text, after which the grid draws page 1
again.  :meth:`CalPlotter.select` is that handler, callable from Python.
"""
from __future__ import annotations

import asyncio
import html
import logging
import math
import os
from pathlib import Path
from typing import Optional
from uuid import uuid4

log = logging.getLogger(__name__)

#: the drawers, in rail order
DRAWER_TITLES = {"data": "Data", "view": "View", "flag": "Flag"}
#: a drawer's width, and its container's with the padding (visplot's)
SIDEBAR_WIDTH = 260
SIDEBAR_WIDTH_COL = 268
#: section headings, per theme (visplot's)
SECTION_DARK = "#cdd6f4"
SECTION_LIGHT = "#1e293b"
#: the room the grid has before the browser has measured it, px
GRID_AREA = (1100, 640)
#: an inline CheckboxGroup that wraps at the drawer's width (Bokeh's does not)
WRAP_CSS = """
.bk-input-group { flex-wrap: wrap !important; row-gap: 2px; column-gap: 2px; }
.bk-input-group > label { margin-right: 6px; }
"""
#: ◀ ▶ (visplot's stepper buttons)
BTN_DIMS = {"width": 24, "height": 24}

#: the key sheet: (key, what it does), in the order it lists them
KEYS = (
    ("←  →", "previous / next antenna"),
    ("[  ]", "previous / next spectral window"),
    ("↑  ↓", "previous / next quantity (the views of this table type)"),
    ("PgUp  PgDn", "previous / next page of the grid"),
    ("A", "all antennas and windows again (and back to the grid)"),
    ("click a cell", "that antenna alone, in one plot (◀ ▶ step it)"),
    ("Esc  G", "back to the grid from a cell opened (Esc: the drawer first)"),
    ("D  V  F", "open or close the Data / View / Flag drawer"),
    ("U  /  Shift+U", "undo / redo the last flag"),
    ("B", "pin / unpin the flag bar"),
    ("?", "this list"),
)

_KEY_HELPERS_JS = """
    const step = (axis, d) => {
        const p = steps[axis];
        return p ? press(p[d < 0 ? 0 : 1]) : false;
    };
    const back = () => {
        const C = (window.__cvCalplot || {})[uid];
        return C ? C.back() : false;
    };
    const page = (d) => {
        const g = window.__cvGrid && window.__cvGrid[grid_key];
        if (!g) return false;
        g.step(d); return true;
    };
"""
_KEY_CASES_JS = """
        case 'ArrowLeft':  done = step('antenna', -1); break;
        case 'ArrowRight': done = step('antenna', 1); break;
        case '[': done = step('spw', -1); break;
        case ']': done = step('spw', 1); break;
        case 'ArrowUp':   done = step('view', -1); break;
        case 'ArrowDown': done = step('view', 1); break;
        case 'PageUp':   done = page(-1); break;
        case 'PageDown': done = page(1); break;
        case 'a': case 'A': done = press(all_btn); break;
        case 'g': case 'G': done = back(); break;
        case 'Escape':
            if (dr && st.open && !st.pinned) { dr.open(null); done = true; }
            else done = back();
            break;
        case 'd': case 'D': if (dr) { dr.open('data'); done = true; } break;
        case 'v': case 'V': if (dr) { dr.open('view'); done = true; } break;
        case 'f': case 'F': if (dr) { dr.open('flag'); done = true; } break;
        case 'u': done = press(undo); break;
        case 'U': done = press(redo); break;
        case 'b': case 'B': if (flag_pin) { flag_pin.active = !flag_pin.active; done = true; } break;
"""

# What the chips say (window.toolbar.chips_js): the quantity shown, and the
# windows and antennas selected -- "all" when none or all are ticked.
_CHIP_VALUES_JS = r"""
const ticked = (cbg) => {
    const n = cbg.labels.length, idx = [...(cbg.active || [])].sort((a, b) => a - b);
    if (!idx.length || idx.length === n) return {short: 'all', full: 'all ' + n};
    if (idx.length === 1) { const v = String(cbg.labels[idx[0]]); return {short: v.split(' ')[0], full: v}; }
    return {short: idx.length + ' of ' + n, full: idx.map(i => cbg.labels[i]).join(', ')};
};
const q = view_rg.labels[view_rg.active] || '';
const vals = {view: {short: q, full: q}, spw: ticked(spw_cbg), antenna: ticked(ant_cbg)};
"""

# window.__cvCalplot[uid]: what the selection widgets, the steppers and All
# call.  Args: uid, pipe, ids, grid_key, view_rg, spw_cbg, ant_cbg, flag_cb,
# status_div, notify_div, probe (the grid's cursor readout), grid_layout (the
# grid's area, shown when the panel is not),
# panel_col, back_btn, start_panel (the first view is one plot), grid_bits
# (the grid's own controls, shown with it), phase_rb, ref_sel, pair_rb (the
# phase and receptor options), axis_rb, stat_sel, worst_cb (the time axis,
# the badges and the cells' order).
_CALPLOT_JS = r"""
window.__cvCalplot = window.__cvCalplot || {};
if (window.__cvCalplot[uid]) return;
""" + "@STEP@" + r"""
let timer = null, gen = 0;
const C = {
    mode: start_panel ? 'panel' : 'grid',   // or 'panel': one plot in place of the grid
    drill: start_drill,    // a cell was opened (Esc goes back); one antenna shown is one
    before: start_drill ? ant_cbg.labels.map((_, i) => i) : null,
                           // the antennas ticked before it was
    many: null,            // the last selection of several antennas (where Esc goes
                           // back to when one was reached by stepping or ticking)
    // what is selected, sent to Python; the grid draws page 1 again, or
    // the panel is filled
    apply() {
        clearTimeout(timer);
        timer = setTimeout(() => {
            const my = ++gen;
            if (ant_cbg.active.length !== 1) C.many = [...ant_cbg.active];
            const msg = {view: view_rg.active, spw: [...spw_cbg.active], antennas: [...ant_cbg.active],
                         show_flagged: flag_cb.active.includes(0), drill: C.drill,
                         refant: ref_sel.value === '' ? -1 : Number(ref_sel.value),
                         pair: pair_rb.active === 1,
                         phase: phase_rb.active === 1 ? 'unwrapped' : 'wrapped',
                         stat: stat_sel.value, worst: worst_cb.active.includes(0),
                         time_axis: axis_rb.active === 1 ? 'index' : 'clock'};
            window.__cvCalBusy = true;
            probe.text = '\u00a0';                  // it described the cells as they were
            window.__cvSetBusy(true);                 // one per request, released below
            pipe.send(ids.select, msg, (resp) => {
                if (my !== gen) { window.__cvSetBusy(false); return; }   // a newer one is out
                window.__cvCalBusy = false;
                if (!resp || resp.error) {
                    window.__cvSetBusy(false);
                    notify_div.text = (resp && resp.error) || 'no answer';
                    return;
                }
                notify_div.text = '';
                status_div.text = resp.status;
                const g = window.__cvGrid && window.__cvGrid[grid_key];
                const was = C.mode;
                C.mode = resp.mode;
                // one antenna shown is a cell opened, however it was reached
                // (stepped to, ticked alone): flaggable, and Esc goes back
                if (resp.drill && !C.drill) {
                    C.drill = true;
                    C.before = C.many || ant_cbg.labels.map((_, i) => i);
                } else if (resp.drill === false && C.drill) {
                    C.drill = false;
                    C.before = null;
                }
                back_btn.visible = C.drill;
                for (const m of grid_bits) m.visible = resp.mode !== 'panel';
                if (resp.mode === 'panel') {
                    grid_layout.visible = false;
                    panel_col.visible = true;
                    const fill = (window.__cvCalPanel || {})[uid];
                    if (fill) fill(resp.panels);
                } else {
                    panel_col.visible = false;
                    grid_layout.visible = true;
                    if (g) {
                        // the grid was hidden: measure its room again, then draw
                        if (was === 'panel') setTimeout(() => { g.refit(); g.reload('drawing', resp.n); }, 60);
                        else g.reload('drawing', resp.n);
                    }
                }
                // busy until the grid has drawn the page this reply asked for
                if (resp.mode !== 'panel' && g) window.__cvCalUntilDrawn(g);
                else window.__cvSetBusy(false);
                if (window.__cvStepSummary) window.__cvStepSummary();
            });
        }, 40);
    },
    // one antenna or window after the one ticked (from all: the first)
    step(cbg, d) {
        const n = cbg.labels.length, act = cbg.active || [];
        const cur = (act.length === 1) ? act[0] : null;
        const i = stepIterationIndex(cur, n, d, true);
        if (i === null) return;
        cbg.active = [i];
    },
    stepView(d) {
        const n = view_rg.labels.length;
        if (n) view_rg.active = ((view_rg.active + d) % n + n) % n;
    },
    all() {
        // both back to all, and out of an opened cell; one request
        C.drill = false;
        ant_cbg.active = ant_cbg.labels.map((_, i) => i);
        spw_cbg.active = spw_cbg.labels.map((_, i) => i);
        C.apply();
    },
    // a grid cell tapped: its antenna alone, in the panel
    drillTo(ant) {
        if (!C.drill) C.before = [...ant_cbg.active];
        C.drill = true;
        if (ant_cbg.active.length === 1 && ant_cbg.active[0] === ant) C.apply();
        else ant_cbg.active = [ant];
    },
    // back to the grid and the antennas it showed; false if no cell is open
    back() {
        if (!C.drill) return false;
        C.drill = false;
        const was = C.before || [];
        C.before = null;
        const same = was.length === ant_cbg.active.length && was.every((v, i) => v === ant_cbg.active[i]);
        if (same) C.apply();
        else ant_cbg.active = was;
        return true;
    },
};
window.__cvCalplot[uid] = C;
if (start_panel) C.apply();
// The cells to the room the window gives the grid: the grid measures it
// when the page is laid out, which may be after its first page was asked
// for at the default size.
for (const ms of [200, 800, 2000])
    setTimeout(() => {
        const g = (window.__cvGrid || {})[grid_key];
        if (g && grid_layout.visible) g.refit();          // hidden: measured when shown
    }, ms);
"""


# Save PNG… (C1e2): the pattern, which pages, and the grid as the browser
# has it (its page, shape, cell size, zoom) to CalPlotter.save_png, which
# writes where Python runs; what was written goes to the notification line.
# Args: pipe, ids, key (the grid's), row, path_input, scope, notify_div, go.
_SAVE_PNG_JS = """
const G = window.__cvGrid && window.__cvGrid[key];
const st = G ? G.state() : {};
const msg = {pattern: (path_input.value || '').trim(),
             scope: scope.active === 1 ? 'all' : 'page', page: st.page || 0,
             rows: st.rows || null, cols: st.cols || null,
             w: st.frame ? st.frame[0] : null, h: st.frame ? st.frame[1] : null,
             viewport: st.viewport || null, common: st.common !== false};
go.disabled = true;
if (notify_div) notify_div.text = 'Writing PNG\u2026';
window.__cvSetBusy(true);
pipe.send(ids.save_png, msg, (resp) => {
    window.__cvSetBusy(false);
    go.disabled = false;
    const ok = !!(resp && resp.status === 'ok');
    if (ok) row.visible = false;
    window.__cvCalSaved = resp || null;
    if (notify_div) notify_div.text = (ok ? '\u2713 ' : '\u26a0 ')
        + ((resp && resp.message) || 'Not saved: no reply');
});
"""

# Save my defaults… (C1e2): the Save to path and the PNG pattern in the
# field to CalPlotter._handle_save_prefs (Python has the theme); later saves
# go to the file just written.  Args: pipe, ids, row, path_input,
# png_input, notify_div.
_SAVE_PREFS_JS = """
row.visible = false;
window.__cvSetBusy(true);
pipe.send(ids.save_prefs, {path: (path_input.value || '').trim() || null,
                           png: (png_input.value || '').trim() || null}, (resp) => {
    window.__cvSetBusy(false);
    if (resp && resp.status === 'ok' && resp.path) path_input.value = resp.path;
    window.__cvCalPrefs = resp || null;
    if (notify_div) notify_div.text = (resp && resp.status === 'ok' ? '\u2713 ' : '\u26a0 ')
        + ((resp && resp.message) || 'Not saved: no reply');
});
"""


#: calplot's arguments that belong to its table, not carried to a calplot
#: Open… opens on another (C1e4; the view's number means another view in a
#: table of another type, antennas and windows another table's)
CAL_DATA_ARGUMENTS = frozenset(("caltable", "view", "spw", "antenna", "refant"))


# window.__cvCalUntilDrawn(g): the busy indicator taken down once grid *g*
# has drawn what it was just asked for (its page fetch follows a reply from
# Python, as GridView.reload starts it); one __cvSetBusy(false), the release
# of the request whose reply asked for the drawing.  A grid that never
# starts loading (nothing to fetch) releases at once; the watchdog of
# __cvSetBusy is the last resort.
_UNTIL_DRAWN_JS = """
window.__cvCalUntilDrawn = window.__cvCalUntilDrawn || function(g) {
    const t0 = Date.now();
    let seen = false;
    const tick = () => {
        let loading = false;
        try { loading = !!g.state().loading; } catch (e) {}
        if (loading) seen = true;
        const waited = Date.now() - t0;
        if ((!loading && (seen || waited > 300)) || waited > 120000) {
            window.__cvSetBusy(false);
            return;
        }
        setTimeout(tick, 60);
    };
    setTimeout(tick, 60);
};
"""


def _call(uid: str, code: str):
    from bokeh.models import CustomJS
    return CustomJS(args={"uid": uid},
                    code=f"const C = (window.__cvCalplot || {{}})[uid]; if (C) {code};")


def _grid_shape(n: int, pool=(6, 6)) -> tuple:
    """Rows x cols for *n* antennas: about square, wider than tall, within
    the pool (more antennas than that page)."""
    n = max(1, int(n))
    cols = min(pool[1], max(1, math.ceil(math.sqrt(n))))
    rows = min(pool[0], math.ceil(n / cols))
    return rows, cols


def _parse_list(value) -> Optional[list]:
    """A selection argument as a list: None, a comma-separated string,
    or a sequence."""
    if value is None or value == "" or value == []:
        return None
    if isinstance(value, str):
        return [v.strip() for v in value.split(",") if v.strip()]
    if isinstance(value, (int,)):
        return [value]
    return list(value)


class CalPlotter:
    """calplot's window over one calibration table.

    Parameters
    ----------
    caltable : path of a CASA calibration table, or a Zarr store of one
        (``cubevis.xarray.caltab``)
    view : which of the table type's views opens: its index, its name
        ("Delay against time") or its quantity ("delay"); default the
        type's first
    spw : the spectral windows shown: ids, as a list or "0,2"; default all
    antenna : the antennas shown: names or indices, as a list or "BR,FD";
        default all
    show_flagged : draw flagged solutions (gray crosses)
    refant : show phase-like quantities (phase, delay, rate) relative to
        this antenna (name or index), as if solved with it as the reference
    receptor_pair : show the two receptors as one: their ratio (amplitude,
        Tsys, SNR) or difference (phase, delay, ...)
    unwrap : phase unwrapped along time (or frequency) instead of in ±180°
    badge : a statistic in each cell's corner: "noise" (from one solution to
        the next), "spread" (about each line's mean), "flagged" (%), "snr"
        (median); cells far beyond the others on the worse side are
        outlined
    worst_first : order the cells by the badge's statistic, worst first
    time_axis : "clock" (default) or "index": time views against each
        solution time's place in the table, without the gaps between scans
    theme : "dark" or "light"; default the preference (``calplot.theme``),
        else dark
    gridrows, gridcols : the grid's shape; default about square for the
        table's antennas (at most 6 x 6; more antennas page)
    owns_window : the window is a browser tab of its own (the task), not a
        notebook cell: keys act wherever the pointer is
    kernel_name : a Jupyter kernel (``jupyter kernelspec list``; setup's
        kernels) to read the table on, *caltable* then being a path on its
        host (C1e3, ``remote.RemoteCalTableReader``); the window and the
        PNG files stay here.  Default: read here
    share_remote : another window's remote reader or context (anything
        with a ``connection``: calplot's or visplot's), whose kernel this
        one uses with a worker of its own (Open…, C1e4)
    prefs : the preferences (``toolbox.window.prefs``), as visplot's: None
        (the user file, then ``$CUBEVIS_PREFS``), a path, a dict, or False
        (the built-in defaults only).  calplot's group: the theme, and the
        file name pattern Save PNG… starts with (C1e2)
    """

    def __init__(self, caltable: str, *, view=None, spw=None, antenna=None,
                 show_flagged: bool = False, theme: Optional[str] = None,
                 gridrows: Optional[int] = None, gridcols: Optional[int] = None,
                 owns_window: bool = True, refant=None, receptor_pair: bool = False,
                 unwrap: bool = False, badge: Optional[str] = None, worst_first: bool = False,
                 time_axis: str = "clock", prefs=None,
                 kernel_name: Optional[str] = None, share_remote=None,
                 flag_reach=None, flag_reason: str = "") -> None:
        # what Open… gives a calplot opened from this one (C1e4,
        # open_tab.sibling_arguments; share_remote is per window)
        self._init_args = {k: v for k, v in locals().items()
                           if k not in ("self", "share_remote", "__class__")}
        from cubevis.toolbox.visplot.data_format import check_caltable
        from cubevis.toolbox.window.prefs import load_prefs
        from .grid_source import CalGridSource, default_views
        from .reader import CalTableReader

        self.kernel_name = kernel_name or None
        if self.kernel_name:
            # C1e3: the path is the kernel's host's; it is checked and opened
            # there, and its absolute form comes back
            from .remote import RemoteCalTableReader
            self.reader = RemoteCalTableReader(
                str(caltable), self.kernel_name,
                share_with=share_remote)
            self._path = self.reader.path
        else:
            self._path = os.path.abspath(os.path.expanduser(str(caltable)).rstrip("/"))
            check_caltable(caltable)
            self.reader = CalTableReader.open(self._path)
        self.info = self.reader.info()
        self.views = default_views(self.info)
        if not self.views:
            raise ValueError(f"caltable={caltable!r}: no quantity to plot")
        self._prefs = load_prefs(prefs)
        #: the prefs= file, when one was named (saving there needs no hint)
        self._prefs_named = (Path(os.path.expanduser(prefs)) if isinstance(prefs, (str, os.PathLike))
                             else None)
        theme = self._prefs.resolve("calplot", "theme", theme)
        if theme not in ("dark", "light"):
            raise ValueError(f"theme={theme!r}: dark or light")
        self._theme = theme
        #: Save PNG…'s pattern, as the window's field last had it
        self.png_pattern = self._prefs.get("calplot", "png")
        self._owns_window = bool(owns_window)
        #: the tabs this window belongs to (Open…, C1e4: open_tab.WindowGroup)
        self._window_group = None
        self._closed = False
        vi = self._view_index(view)
        #: the view shown; the grid's source keeps the last grid view
        self.shown = self.views[vi]
        self.drilled = False
        grid_view = self.shown if self.shown.layout == "grid" else None
        ref = None
        if refant is not None and refant != "":
            ref = self._antenna_indices([refant])[0]
        from .grid_source import STATS, TIME_AXES
        if badge not in (None, "") and badge not in STATS:
            raise ValueError(f"badge={badge!r}: one of {', '.join(STATS)}")
        if time_axis not in TIME_AXES:
            raise ValueError(f"time_axis={time_axis!r}: one of {', '.join(TIME_AXES)}")
        if worst_first and not badge:
            raise ValueError("worst_first=True: by which statistic? give badge= too")
        if receptor_pair and len(self.info.receptors) < 2:
            raise ValueError(f"receptor_pair=True: {os.path.basename(self._path)} has one receptor")
        self.source = CalGridSource(self.reader, grid_view,
                                    spw=self._spw_ids(spw), antennas=self._antenna_indices(antenna),
                                    show_flagged=show_flagged, theme=self._theme, refant=ref,
                                    receptor_pair=receptor_pair,
                                    phase="unwrapped" if unwrap else "wrapped",
                                    stat=badge or None, worst_first=worst_first,
                                    time_axis=time_axis)
        # one antenna asked for (antenna="KP"): the window opens on it as a cell
        self.drilled = self._lone(self.shown, self.source.antennas)
        rows, cols = _grid_shape(len(self.info.antennas))
        self._rows = int(gridrows or rows)
        self._cols = int(gridcols or cols)
        # flagging (C2b): the pending operations, what a new one reaches
        from .flag_controls import CalFlagController
        if isinstance(flag_reach, str):
            flag_reach = [r.strip() for r in flag_reach.split(",") if r.strip()]
        if flag_reach is None:          # A1a: the saved default
            flag_reach = list(self._prefs.get("calplot", "flag_reach") or ())
        self.flags = CalFlagController(self, reach=flag_reach or (), reason=flag_reason)
        self._uid = str(uuid4())
        self._built = False
        self._app_context = None
        self._result_future: Optional[asyncio.Future] = None

    # ------------------------------------------------------------------
    # arguments
    # ------------------------------------------------------------------
    def _view_index(self, view) -> int:
        if view is None or view == "":
            return 0
        if isinstance(view, int) and not isinstance(view, bool):
            if not 0 <= view < len(self.views):
                raise ValueError(f"view={view}: this table has views 0 to {len(self.views) - 1}")
            return view
        want = str(view).strip().lower()
        for i, v in enumerate(self.views):
            if want in (v.name.lower(), v.quantity.lower()):
                return i
        names = ", ".join(repr(v.name) for v in self.views)
        raise ValueError(f"view={view!r}: a {self.info.caltype} table has {names}")

    def _spw_ids(self, spw) -> Optional[list]:
        vals = _parse_list(spw)
        if vals is None:
            return None
        have = [w.id for w in self.info.spws]
        out = []
        for v in vals:
            try:
                w = int(v)
            except (TypeError, ValueError):
                raise ValueError(f"spw={spw!r}: {v!r} is not a window id") from None
            if w not in have:
                raise ValueError(f"spw={spw!r}: no window {w} (the table has {have})")
            out.append(w)
        return out

    def _antenna_indices(self, antenna) -> Optional[list]:
        vals = _parse_list(antenna)
        if vals is None:
            return None
        names = list(self.info.antennas)
        out = []
        for v in vals:
            if isinstance(v, str) and v in names:
                out.append(names.index(v))
                continue
            try:
                i = int(v)
            except (TypeError, ValueError):
                raise ValueError(f"antenna={antenna!r}: no antenna {v!r} "
                                 f"(the table has {', '.join(names)})") from None
            if not 0 <= i < len(names):
                raise ValueError(f"antenna={antenna!r}: no antenna {i} (the table has {len(names)})")
            out.append(i)
        return out

    # ------------------------------------------------------------------
    # what the browser asks
    # ------------------------------------------------------------------
    def status_text(self) -> str:
        """The status line: the table, its type, what is shown."""
        s, info = self.source, self.info
        nw = len(info.spws)
        spw = "all" if s.spw is None else ",".join(str(w) for w in s.spw)
        na = len(s.antennas)
        ants = (f"{na} antennas" if na == len(info.antennas)
                else ", ".join(info.antennas[a] for a in s.antennas) if na <= 4
                else f"{na} of {len(info.antennas)} antennas")
        parts = [f"<b>{html.escape(os.path.basename(self._path))}</b>",
                 html.escape(info.caltype or "calibration"), html.escape(self.shown.name),
                 ants, f"spw {spw} of {nw}"]
        if s.show_flagged:
            parts.append("flagged shown")
        opts = self._options_text()
        if opts:
            parts.append(opts)
        cells = self._cells_text()
        if cells:
            parts.append(html.escape(cells))
        if self.source.time_axis == "index" and self.shown.x == "time":
            parts.append("solutions in order")
        npend = len(self.flags.db) if getattr(self, "flags", None) is not None else 0
        if npend:
            parts.append(f"<b>{npend} flag operation{'s' if npend != 1 else ''} not yet "
                         "written</b>")
        if self.drilled:
            parts.append("Esc: back to the grid")
        from .help_text import status_marker
        return " \u00b7 ".join(parts) + status_marker()

    def _options(self) -> dict:
        s = self.source
        return dict(refant=s.refant, receptor_pair=s.receptor_pair, phase=s.phase)

    def _cells_text(self) -> str:
        """The badges and the cells' order, for the status line."""
        s = self.source
        if not s.stat or self.shown.layout != "grid" or self.drilled:
            return ""
        what = {"noise": "noise", "spread": "spread", "flagged": "% flagged",
                "snr": "median SNR"}[s.stat]
        note = s.stat_note()
        return (f"badges: {what}" + (", worst first" if s.worst_first else "")
                + (f" ({note})" if note else "")
                + (f", {len(s._outliers)} outlined" if s._outliers else ""))

    def _options_text(self) -> str:
        """The phase and receptor options in use, for the status line, with
        a note where one does not apply to what is shown."""
        from .grid_source import options_note, read_options
        q = self.shown.quantity
        got = read_options(self.info, self.shown, q, **self._options())
        out = []
        if "refant" in got:
            out.append(f"relative to {self.info.antennas[got['refant']]}")
        if "receptor_pair" in got:
            names = list(self.info.polarization or self.info.receptors)
            out.append(f"{names[0]}/{names[1]}")
        if "unwrap" in got:
            out.append("unwrapped")
        note = options_note(self.info, self.shown, q, **self._options())
        if note:
            out.append(f"({html.escape(note)})")
        return " \u00b7 ".join(out)

    def panels(self, antennas=None) -> list:
        """What the panel shows now (``panel_data`` dicts): the view's
        quantity, and its ``also`` when a cell was opened; for *antennas*
        (indices; default those shown)."""
        from .panel import panel_data
        v, kw = self._panel_args(antennas)
        out = [panel_data(self.reader, v, **kw)]
        if self.drilled and v.also:
            out.append(panel_data(self.reader, v, v.also, **kw))
        return out

    def _panel_args(self, antennas=None) -> tuple:
        """The view and ``panel_data``'s arguments for what the panel shows."""
        v = self.shown
        ants = list(self.source.antennas) if antennas is None else list(antennas)
        if self.drilled and len(ants) > 1 and v.color_by == "receptor":
            import dataclasses
            v = dataclasses.replace(v, color_by="antenna")      # several ticked: tell them apart
        kw = dict(spw=self.source.spw, antennas=ants,
                  show_flagged=self.source.show_flagged, theme=self._theme,
                  time_axis=self.source.time_axis, **self._options())
        return v, kw

    # ---- flagging (C2b): what flag_controls.CalFlagController asks ----------------------

    def _lone(self, view, ants) -> bool:
        """One antenna in a grid view: shown as a cell opened (one plot,
        flaggable; Esc back to the grid), not as a grid of one cell.
        *ants*: antenna positions (empty: all)."""
        n = len(ants) if ants else len(self.info.antennas)
        return view.layout == "grid" and n == 1

    def in_panel(self) -> bool:
        """One plot is shown (a cell opened, or a one-plot view)."""
        return bool(self.drilled or self.shown.layout != "grid")

    def panel_points(self, i: int = 0):
        """What plot *i* of the panel draws (``panel.panel_points``), or
        None when it is not shown."""
        from .panel import panel_points
        v, kw = self._panel_args()
        if i == 0:
            return panel_points(self.reader, v, **kw)
        if i == 1 and self.drilled and v.also:
            return panel_points(self.reader, v, v.also, **kw)
        return None

    def after_flags(self) -> dict:
        """The flags changed: what the page draws again -- the panel
        (``{"panels"}``, its axes kept) or the grid (``{"grid": n}``)."""
        self.source.reload()
        if self.in_panel():
            return {"panels": self.panels()}
        return {"grid": len(self.source.labels())}

    def flag_provenance(self) -> dict:
        """Where a flag was made, for the "Describe pending flags" page."""
        s = self.source
        out = {"view": self.shown.name,
               "antennas_shown": [self.info.antennas[a] for a in s.antennas],
               "spws_shown": None if s.spw is None else list(s.spw)}
        if s.refant is not None:
            out["relative_to"] = self.info.antennas[s.refant]
        if s.receptor_pair:
            out["receptor_pair"] = True
        if s.phase != "wrapped":
            out["phase"] = s.phase
        return out

    def select(self, msg: dict) -> dict:
        """The browser's selection, applied: ``view`` (index), ``spw`` and
        ``antennas`` (positions in the Data drawer's lists; empty: all),
        ``show_flagged``, ``drill`` (a cell was opened), ``refant`` (an
        antenna's index, -1: as solved), ``pair`` (receptor ratio or
        difference), ``phase`` ("wrapped", "unwrapped"), ``stat`` (a badge:
        "noise", "spread", "flagged", "snr", or ""), ``worst`` (worst first),
        ``time_axis`` ("clock", "index").  Returns
        ``{"status", "n", "mode", "panels"}``: the status text, the number
        of cells, ``"grid"`` or ``"panel"``, and for a panel what it shows
        (``panels()``); or ``{"error"}``."""
        try:
            vi = int(msg.get("view", self.views.index(self.shown)))
            view = self.views[min(max(0, vi), len(self.views) - 1)]
            spw_pos = [int(i) for i in (msg.get("spw") or [])]
            spw = [self.info.spws[i].id for i in spw_pos if 0 <= i < len(self.info.spws)]
            ants = [int(i) for i in (msg.get("antennas") or [])]
            self.shown = view
            self.drilled = bool(msg.get("drill")) or self._lone(view, ants)
            refant = msg.get("refant", ...)
            if refant is not ...:
                refant = int(refant)
                refant = refant if 0 <= refant < len(self.info.antennas) else None
            self.source.set(view=view if view.layout == "grid" else None, spw=spw or None,
                            antennas=sorted(ants) or None, show_flagged=msg.get("show_flagged"),
                            refant=refant, receptor_pair=msg.get("pair"),
                            phase=msg.get("phase"),
                            stat=(msg.get("stat") or None) if "stat" in msg else ...,
                            worst_first=msg.get("worst"), time_axis=msg.get("time_axis"))
            panel = self.drilled or view.layout != "grid"
            out = {"n": len(self.source.labels()), "mode": "panel" if panel else "grid",
                   "panels": self.panels() if panel else [], "drill": self.drilled}
        except Exception as exc:                                    # noqa: BLE001 -- shown
            log.exception("calplot selection failed")
            return {"error": f"{type(exc).__name__}: {exc}"}
        out["status"] = self.status_text()
        return out

    def export_png(self, plotfile: str, *, exprange="all", dpi: int = 100, size=None,
                   **window):
        """The view as PNG files, with no window (C1e1): grid pages as the
        window's Save PNG writes them, a one-plot view as one picture.
        *plotfile* is a template: ``{antenna}`` (one antenna a page),
        ``{spw}`` (each window on its own), ``{page}``, ``{value}``
        (``export.write_pages``).  *exprange*: ``"all"`` (default),
        ``"current"`` (the first page), or page numbers (``"1-3,5"``).
        *dpi* scales the labels and lines, not the plots' pixels.
        *size* and *window* (``rows``, ``cols``, ``viewport``, ``common``):
        the window's grid as it is, for Save PNG… (``export.write_pages``).
        Returns the path, or a list of paths."""
        from .export import write_pages
        return write_pages(self, plotfile, exprange=exprange, dpi=dpi, size=size, **window)

    def save_png(self, msg: dict) -> dict:
        """The window's Save PNG…: *msg* has ``pattern`` (the field),
        ``scope`` ("page": the page shown, "all": every page) and the grid's
        state as the browser has it (``page``, 0-based; ``rows``, ``cols``,
        the most a page holds; ``w``, ``h``, a cell's size; ``viewport``, a
        zoom; ``common``).  Written where Python runs, through
        ``export_png`` (so as ``plotfile=`` writes).  Returns ``{status,
        message, paths}``."""
        pattern = str(msg.get("pattern") or "").strip() or self.png_pattern
        try:
            self.png_pattern = pattern
            panel = self.drilled or self.shown.layout != "grid"
            kw = {}
            if not panel:
                page = int(msg.get("page", 0)) + 1
                kw = dict(exprange="all" if msg.get("scope") == "all" else str(page),
                          rows=msg.get("rows"), cols=msg.get("cols"),
                          common=bool(msg.get("common", True)), viewport=msg.get("viewport"))
                if msg.get("w") and msg.get("h"):
                    kw["size"] = (int(msg["w"]), int(msg["h"]))
                if "{antenna}" in pattern and msg.get("scope") != "all":
                    # this page's antennas, each in a file of its own
                    rows, cols = int(kw["rows"] or self._rows), int(kw["cols"] or self._cols)
                    from cubevis.toolbox.gridplot.grid_view import fit_grid_shape
                    r, c = fit_grid_shape(rows, cols, len(self.source.labels()))
                    first = (page - 1) * r * c
                    last = min(len(self.source.labels()), page * r * c)
                    kw["exprange"] = f"{first + 1}-{last}"
            paths = self.export_png(pattern, **kw)
        except Exception as exc:                                    # noqa: BLE001 -- shown
            log.warning("calplot: Save PNG failed", exc_info=True)
            return {"status": "error", "message": f"Not saved: {exc}", "paths": []}
        paths = [paths] if isinstance(paths, str) else list(paths)
        if len(paths) == 1:
            message = f"Saved {paths[0]}"
        else:
            folder = os.path.commonpath(paths)
            message = (f"Saved {len(paths)} files in {folder}{os.sep}: "
                       + ", ".join(os.path.relpath(p, folder) for p in paths[:4])
                       + (", …" if len(paths) > 4 else ""))
        return {"status": "ok", "message": message, "paths": paths}

    def _prefs_file_in_use(self):
        """Where saving goes without a path: the ``prefs=`` (or
        ``$CUBEVIS_PREFS``) file, else the user file; after a save, the file
        last written (visplot's rule)."""
        from cubevis.toolbox.window.prefs import user_prefs_path
        return self._prefs.save_path or self._prefs.user_path or user_prefs_path()

    def save_prefs(self, path=None, png: Optional[str] = None) -> str:
        """Save calplot's defaults as they are now, as the window's "Save my
        defaults…" does: the theme, the PNG pattern (*png*, default the
        one in use) and the Flag reaches in use.  *path*: the file, default the one in use
        (:meth:`_prefs_file_in_use`).  Only what differs from the layer
        below is written (``prefs.save_prefs``).  Returns the path; raises
        ``prefs.PrefError`` or ``OSError``."""
        from cubevis.toolbox.window.prefs import PrefError, baseline_for, save_prefs
        if path is None or str(path).strip() == "":
            path = self._prefs_file_in_use()
        path = Path(os.path.expanduser(str(path).strip()))
        if path.is_dir():
            raise PrefError(f"{path} is a directory")
        values = {"calplot": {"theme": self._theme, "png": png or self.png_pattern,
                              "flag_reach": list(self.flags.reach)}}
        save_prefs(path, values, groups=("calplot",),
                   baseline=baseline_for(path, self._prefs.user_path))
        self._prefs.save_path = path
        self._prefs.values["calplot"].update(values["calplot"])
        return str(path)

    def _saved_message(self, path) -> str:
        path = Path(path)
        msg = f"Saved calplot's theme, PNG name and Flag reaches as defaults in {path}"
        known = [p for p in (self._prefs.user_path, self._prefs_named) if p is not None]
        if not any(path.resolve() == p.resolve() for p in known):
            # only the user file is read without being named (visplot's rule)
            msg += f"; to use it, give prefs='{path}' or set CUBEVIS_PREFS"
        return msg

    async def _handle_save_png(self, msg, context=None):
        return await asyncio.to_thread(self.save_png, msg or {})

    async def _handle_save_prefs(self, msg, context=None):
        from cubevis.toolbox.window.prefs import PrefError
        msg = msg or {}
        try:
            png = str(msg.get("png") or "").strip() or None
            path = await asyncio.to_thread(self.save_prefs, msg.get("path") or None, png)
        except (PrefError, OSError) as exc:
            log.warning("calplot: saving preferences failed", exc_info=True)
            return {"status": "error", "message": f"Not saved: {exc}"}
        if png:
            self.png_pattern = png
        return {"status": "ok", "path": path, "message": self._saved_message(path)}

    def drill(self, index: int, label: str = "") -> dict:
        """A grid cell tapped: its antenna, for the browser to open alone."""
        return {"antenna": int(self.source.antennas[index]), "text": ""}

    def set_theme(self, theme: str) -> dict:
        self._theme = "light" if theme == "light" else "dark"
        self.source.set(theme=self._theme)
        if getattr(self, "view", None) is not None:
            self.view.set_theme(self._theme)
        return {"status": "ok"}

    async def _handle_select(self, msg, context=None):
        return await asyncio.to_thread(self.select, msg)

    async def _handle_theme(self, msg, context=None):
        return await asyncio.to_thread(self.set_theme, (msg or {}).get("theme", "dark"))

    # ------------------------------------------------------------------
    # the window
    # ------------------------------------------------------------------
    def _build(self) -> None:
        if self._built:
            return
        from bokeh.layouts import column, row
        from bokeh.models import (Button, CheckboxGroup, CustomJS, Div, InlineStyleSheet,
                                  RadioButtonGroup, RadioGroup, Select, TextInput, Toggle)
        from cubevis.toolbox.window.path_row import OPEN_ROW_JS
        from cubevis.bokeh import BokehInit
        from cubevis.bokeh.models import BokehAppContext
        from cubevis.bokeh.transport import CommMgr
        from cubevis.toolbox.gridplot.grid_view import GridView
        from cubevis.toolbox.window import page as wpage
        from cubevis.toolbox.window import theme as wtheme
        from cubevis.toolbox.window.drawers import DRAWER_JS, Drawers
        from cubevis.toolbox.window.iteration_step import STEP_INDEX_JS
        from cubevis.toolbox.window.keys import keys_js
        from cubevis.toolbox.window.status import StatusArea
        from cubevis.toolbox.window.toolbar import (CHIPS_LATER_JS, ICON_BTN_CSS, chips_js,
                                                    step_chips, toolbar_row)

        uid = self._uid
        info = self.info

        def _shutdown(reason, description):
            self._stop()
            BokehInit.clear_app_context(self._app_context)

        title = f"calplot: {os.path.basename(self._path)}"
        self._app_context = BokehAppContext(
            comm_mgr=CommMgr(on_shutdown=_shutdown),
            app_state={"name": "calplot", "initialized": True}, title=title)
        ac = self._app_context
        cm = ac.comm_mgr
        cm.set_connection_closed_callback(lambda *a: None)
        cm.resend_inflight_on_reconnect = True
        cm.reconnect_timeout = None
        self._pipe = cm.open(squash_queue=False, description="calplot")
        ids = {k: str(uuid4()) for k in ("select", "theme", "save_png", "save_prefs",
                                          "open_ms", "open_ms_list", "flag_box", "flag_click",
                                          "flag_action")}
        self._pipe.register(ids["flag_box"], self.flags.handle_box)
        self._pipe.register(ids["flag_click"], self.flags.handle_click)
        self._pipe.register(ids["flag_action"], self.flags.handle_action)
        self._pipe.register(ids["open_ms"], self._handle_open)
        self._pipe.register(ids["open_ms_list"], self._handle_open_list)
        self._pipe.register(ids["select"], self._handle_select)
        self._pipe.register(ids["theme"], self._handle_theme)
        self._pipe.register(ids["save_png"], self._handle_save_png)
        self._pipe.register(ids["save_prefs"], self._handle_save_prefs)

        ac.add_init_script(code=wpage.PAGE_BACKGROUND_JS, description="dark page background")
        # the busy indicator (window.__cvSetBusy, visplot's): up while a
        # request to Python is out, defined before anything can send one
        from cubevis.toolbox.window.busy import BUSY_JS
        ac.add_init_script(code=BUSY_JS + _UNTIL_DRAWN_JS, description="busy cursor")

        dark = InlineStyleSheet(css=wtheme.DARK_WIDGET_CSS)
        icon = InlineStyleSheet(css=ICON_BTN_CSS)
        section_divs = []

        def section(text, margin=(10, 0, 2, 0)):
            d = Div(text=f"<span style='color:{SECTION_DARK};font-weight:bold'>"
                         f"{html.escape(text)}</span>", width=SIDEBAR_WIDTH, margin=margin)
            d.tags = ["section-label", text]
            section_divs.append(d)
            return d

        def muted(text):
            return Div(text=text, width=SIDEBAR_WIDTH,
                       styles={"color": "var(--cv-muted, #a6adc8)", "font-size": "12px"})

        def stepper(name):
            # icon-button sizing as the toolbar's (and visplot's) steppers:
            # without it the theme's padding makes them wider than BTN_DIMS
            return (Button(label="\u25c0", stylesheets=[dark, icon], margin=(0, 2, 0, 0),
                           **BTN_DIMS),
                    Button(label="\u25b6", stylesheets=[dark, icon], margin=(0, 6, 0, 0),
                           **BTN_DIMS))

        def step_row(btns, text):
            return row(*btns, Div(text=text, width=SIDEBAR_WIDTH - 2 * BTN_DIMS["width"] - 12,
                                  styles={"color": "var(--cv-muted, #a6adc8)",
                                          "font-size": "12px", "line-height": "24px",
                                          "white-space": "nowrap", "overflow": "hidden",
                                          "text-overflow": "ellipsis"}),
                       margin=(2, 0, 4, 0))

        # ---- the status area ------------------------------------------
        area = StatusArea(self.status_text())
        self._status = area
        # help in the status area while the pointer is over a control
        # (help_text.HELP; the window's hover, M0d): every row first, since
        # showing one hides the others
        from .help_text import HELP, INDEX
        hints = {name: area.hint(spec) for name, spec in HELP.items()}
        area.all_hints = list(hints.values())

        def helped(widget, name):
            return area.hover(widget, hints[name])

        # ---- the grid -------------------------------------------------
        self.view = GridView(self.source, cm, rows=self._rows, cols=self._cols, pool=(6, 6),
                             area=GRID_AREA, theme=self._theme, app_context=ac, embedded=True,
                             idle_text="", on_drill=self.drill,
                             footer=self.status_text,
                             drill_js=CustomJS(args={"uid": uid}, code=(
                                 "const C = (window.__cvCalplot || {})[uid];\n"
                                 "if (C && cb_obj && cb_obj.antenna !== undefined) "
                                 "C.drillTo(cb_obj.antenna);")))
        gw = self.view.widgets
        # the grid's own controls: its pages (toolbar), what it drew and the
        # cursor readout -- hidden with the grid
        nav = list(gw["nav"])
        nav_row = helped(row(*nav, align="center"), "pages")
        readout = row(gw["status"], gw["probe"], margin=(2, 0, 0, 10))

        # ---- one plot (a view of one, or a cell opened) ---------------
        from .panel import PANEL_JS, PanelFigures
        back_btn = Button(label="\u25c0 Grid", width=70, height=26, visible=self.drilled,
                          stylesheets=[dark], margin=(0, 4, 0, 4))
        back_btn.js_on_click(_call(uid, "C.back()"))
        self.panel = PanelFigures(helped(back_btn, "back"), theme=self._theme)
        start_drill = self.drilled
        start_panel = self.shown.layout != "grid" or start_drill
        nav_row.visible = readout.visible = not start_panel
        self.panel.layout.visible = start_panel
        ac.add_init_script(code=PANEL_JS, args=self.panel.script_args(uid),
                           description="calplot panel")
        # The panel is the grid area's neighbour in the window's row, not
        # inside it: a second child there, even hidden, stops the grid's
        # cells being painted.  One of the two is shown at a time.
        grid_area = column(self.view.layout, sizing_mode="stretch_both",
                           styles={"overflow": "auto"}, css_classes=["cv-plot-area"],
                           visible=not start_panel)
        self.view.fit_to(grid_area)

        # ---- Data drawer ----------------------------------------------
        path_div = Div(text="", width=SIDEBAR_WIDTH,
                       styles={"word-break": "break-all"})
        facts = [f"<b>{html.escape(info.caltype or '?')}</b> table"
                 + (f" ({html.escape(info.casa_subtype)})"
                    if info.casa_subtype and info.casa_subtype != info.caltype else "")
                 + f", {len(info.antennas)} antennas, {len(info.spws)} windows"]
        rec = list(info.polarization or info.receptors or [])
        if rec:
            facts.append("receptors " + ", ".join(html.escape(str(r)) for r in rec))
        if info.reference_antenna:
            facts.append("reference antenna " + html.escape(str(info.reference_antenna)))
        if info.time_range and all(math.isfinite(t) for t in info.time_range):
            import datetime
            t0, t1 = (datetime.datetime.fromtimestamp(float(t), datetime.timezone.utc)
                      for t in info.time_range)
            facts.append(f"{t0:%Y-%m-%d %H:%M} to "
                         + (f"{t1:%H:%M}" if t1.date() == t0.date() else f"{t1:%Y-%m-%d %H:%M}")
                         + " UTC")
        facts.append(f"{info.nsolutions} solutions, {info.nflagged} flagged")
        if self.kernel_name:
            # C1e3: read elsewhere; drawn and saved here
            facts.append(f"read on {html.escape(str(getattr(self.reader, 'host', '?')))} "
                         f"(kernel {html.escape(self.kernel_name)})")
        facts_div = muted("<br>".join(facts))
        ant_cbg = CheckboxGroup(labels=list(info.antennas),
                                active=list(self.source.antennas)
                                if len(self.source.antennas) < len(info.antennas)
                                else list(range(len(info.antennas))),
                                inline=True, width=SIDEBAR_WIDTH,
                                # stylesheets[0] is the theme's (swapped by Light / Dark)
                                stylesheets=[dark, InlineStyleSheet(css=WRAP_CSS)])
        spw_labels = [f"{w.id} ({w.frequency[0] / 1e9:.3f} GHz)"
                      if w.frequency and w.frequency[0] else str(w.id) for w in info.spws]
        spw_now = self.source.spw
        spw_cbg = CheckboxGroup(labels=spw_labels,
                                active=[i for i, w in enumerate(info.spws)
                                        if spw_now is None or w.id in spw_now],
                                width=SIDEBAR_WIDTH, stylesheets=[dark])
        ant_prev, ant_next = stepper("antenna")
        spw_prev, spw_next = stepper("spw")
        all_btn = Button(label="All antennas and windows", width=SIDEBAR_WIDTH - 4,
                         stylesheets=[dark], margin=(8, 0, 4, 0))
        # Open… (C1e4): another table here, a measurement set in visplot, in
        # a new tab; only where calplot has its own tab (as visplot's Open MS…)
        open_kids = []
        if self._owns_window:
            from bokeh.events import ValueSubmit
            from bokeh.models import MultiSelect
            from cubevis.toolbox.window import open_tab
            wide = SIDEBAR_WIDTH - 4
            open_btn = Button(label="Open\u2026", width=wide, stylesheets=[dark],
                              margin=(4, 0, 4, 0))
            open_path = TextInput(value="", title="Open in a new tab",
                                  placeholder="path of a cal table or an MS",
                                  width=wide, stylesheets=[dark])
            open_dir = Div(text="", width=wide,
                           styles={"font-family": "monospace", "font-size": "11px",
                                   "word-break": "break-all", "color": "#a6adc8"})
            open_list = MultiSelect(options=[], value=[], size=10, width=wide,
                                    stylesheets=[dark])
            open_go = Button(label="Open", button_type="primary", width=80, stylesheets=[dark],
                             tags=["calplot-open"])
            open_cancel = Button(label="Cancel", width=80, stylesheets=[dark])
            open_row = column(open_path, open_dir, open_list, row(open_go, open_cancel),
                              visible=False, width=SIDEBAR_WIDTH, margin=(0, 0, 6, 0))
            open_btn.js_on_click(CustomJS(
                args={"row": open_row, "path_input": open_path},
                code=OPEN_ROW_JS + "if (row.visible && window.__cvOpenMsList && "
                                   "!window.__cvOpenMsDir) window.__cvOpenMsList(null);"))
            open_cancel.js_on_click(CustomJS(args={"row": open_row}, code="row.visible = false;"))
            go = CustomJS(args={"ctrl": self._pipe, "ids": ids, "notify_div": area.notify_div,
                                "row": open_row, "path_input": open_path, "go_btn": open_go},
                          code=open_tab.OPEN_JS)
            open_go.js_on_click(go)
            open_path.js_on_event(ValueSubmit, go)
            ac.add_init_script(code=open_tab.BROWSER_JS,
                               args={"ctrl": self._pipe, "ids": ids, "list": open_list,
                                     "dir_div": open_dir, "path_input": open_path, "go": go,
                                     "go_btn": open_go},
                               description="open browser")
            open_list.js_on_change("value", CustomJS(args={"path_input": open_path},
                                                     code=open_tab.PICK_JS))
            open_kids = [helped(open_btn, "open"), open_row]
            self._open_widgets = [open_btn, open_path, open_list, open_go, open_cancel]
        else:
            self._open_widgets = []
        data_kids = [
            section("Table", margin=(0, 0, 2, 0)),
            helped(column(path_div, facts_div, width=SIDEBAR_WIDTH), "table"),
            *open_kids,
            section("Antennas"),
            helped(column(step_row((ant_prev, ant_next), "one at a time; tick several for a grid"),
                          ant_cbg, width=SIDEBAR_WIDTH), "antennas"),
            section("Spectral windows"),
            helped(column(step_row((spw_prev, spw_next), "one at a time"), spw_cbg,
                          width=SIDEBAR_WIDTH), "spws"),
            helped(all_btn, "all"),
        ]

        # ---- View drawer ----------------------------------------------
        view_rg = RadioGroup(labels=[v.name for v in self.views],
                             active=self.views.index(self.shown),
                             width=SIDEBAR_WIDTH, stylesheets=[dark])
        view_prev, view_next = stepper("view")
        flag_cb = CheckboxGroup(labels=["Show flagged solutions (to unflag)"],
                                active=[0] if self.source.show_flagged else [],
                                width=SIDEBAR_WIDTH, stylesheets=[dark])
        # the time axis, the badges and the cells' order (C1d)
        axis_rb = RadioButtonGroup(labels=["Clock time", "Solutions in order"],
                                   active=1 if self.source.time_axis == "index" else 0,
                                   width=SIDEBAR_WIDTH - 4, stylesheets=[dark])
        stats = [("", "none"), ("noise", "noise, solution to solution"),
                 ("spread", "spread about each line's mean"), ("flagged", "% flagged")]
        if any(q.name == "snr" for q in info.quantities):
            stats.append(("snr", "median SNR"))
        stat_sel = Select(title="Badge", value=self.source.stat or "", options=stats,
                          width=SIDEBAR_WIDTH - 4, stylesheets=[dark])
        worst_cb = CheckboxGroup(labels=["Worst first (by the badge)"],
                                 active=[0] if self.source.worst_first else [],
                                 width=SIDEBAR_WIDTH, stylesheets=[dark])
        # phase and receptors (C1d)
        phase_rb = RadioButtonGroup(labels=["Wrapped \u00b1180\u00b0", "Unwrapped"],
                                    active=1 if self.source.phase == "unwrapped" else 0,
                                    width=SIDEBAR_WIDTH - 4, stylesheets=[dark])
        ref_sel = Select(title="Relative to", value="" if self.source.refant is None
                         else str(self.source.refant),
                         options=[("", "the reference it was solved with")]
                         + [(str(i), a) for i, a in enumerate(info.antennas)],
                         width=SIDEBAR_WIDTH - 4, stylesheets=[dark])
        rec = list(info.polarization or info.receptors)
        pair_rb = RadioButtonGroup(
            labels=["Each receptor", f"{rec[0]} / {rec[1]}" if len(rec) > 1 else "\u2014"],
            active=1 if self.source.receptor_pair else 0, width=SIDEBAR_WIDTH - 4,
            stylesheets=[dark], visible=len(rec) > 1)
        theme_btn = Toggle(label="\U0001f319 Dark" if self._theme == "light" else "\u2600 Light",
                           active=self._theme == "light", width=SIDEBAR_WIDTH - 4,
                           stylesheets=[dark], margin=(4, 0, 4, 0))
        # (the grid's Color control is left out: a cal table's colors are
        # receptors or windows, not a value range)
        grid_widgets = list(gw["shape"])
        for w in grid_widgets:
            w.stylesheets = [dark] + list(w.stylesheets or [])
        # Save PNG… (C1e2): a row with the file name pattern, the pages, Save;
        # written where Python runs, as visplot's Export PNG and plotfile=
        wide = SIDEBAR_WIDTH - 4
        png_btn = Button(label="Save PNG\u2026", width=wide, stylesheets=[dark])
        png_path = TextInput(value=self.png_pattern, title="File name (from where Python runs)",
                             width=wide, stylesheets=[dark])
        png_scope = RadioButtonGroup(labels=["This page", "All pages"], active=0, width=wide,
                                     stylesheets=[dark])
        png_go = Button(label="Save", button_type="primary", width=80, stylesheets=[dark],
                        tags=["calplot-save-png"])
        png_cancel = Button(label="Cancel", width=80, stylesheets=[dark])
        png_row = column(png_path, png_scope, row(png_go, png_cancel), visible=False,
                         width=SIDEBAR_WIDTH, margin=(0, 0, 6, 0))
        # Save my defaults… (C1e2): calplot's group of the preferences file
        prefs_btn = Button(label="Save my defaults\u2026", width=wide, stylesheets=[dark],
                           margin=(8, 0, 4, 0))
        prefs_path = TextInput(value=str(self._prefs_file_in_use()), title="Save to",
                               width=wide, stylesheets=[dark])
        prefs_go = Button(label="Save", button_type="primary", width=80, stylesheets=[dark],
                          tags=["calplot-save-prefs"])
        prefs_cancel = Button(label="Cancel", width=80, stylesheets=[dark])
        prefs_row = column(prefs_path, row(prefs_go, prefs_cancel), visible=False,
                           width=SIDEBAR_WIDTH, margin=(0, 0, 6, 0))
        png_btn.js_on_click(CustomJS(args={"row": png_row, "path_input": png_path},
                                     code=OPEN_ROW_JS))
        png_cancel.js_on_click(CustomJS(args={"row": png_row}, code="row.visible = false;"))
        png_go.js_on_click(CustomJS(
            args={"pipe": self._pipe, "ids": ids, "key": self.view.key, "row": png_row,
                  "path_input": png_path, "scope": png_scope, "notify_div": area.notify_div,
                  "go": png_go},
            code=_SAVE_PNG_JS))
        prefs_btn.js_on_click(CustomJS(args={"row": prefs_row, "path_input": prefs_path},
                                       code=OPEN_ROW_JS))
        prefs_cancel.js_on_click(CustomJS(args={"row": prefs_row}, code="row.visible = false;"))
        prefs_go.js_on_click(CustomJS(
            args={"pipe": self._pipe, "ids": ids, "row": prefs_row, "path_input": prefs_path,
                  "png_input": png_path, "notify_div": area.notify_div},
            code=_SAVE_PREFS_JS))
        view_kids = [
            section("Quantity", margin=(0, 0, 2, 0)),
            helped(column(step_row((view_prev, view_next),
                                   "the views of a " + html.escape(info.caltype or "") + " table"),
                          view_rg, width=SIDEBAR_WIDTH), "quantity"),
            section("Time axis"), helped(axis_rb, "time_axis"),
            section("Cells"), helped(stat_sel, "badge"), helped(worst_cb, "worst"),
            muted("a cell far beyond the others, on the worse side, is outlined"),
            section("Phase and receptors"), helped(phase_rb, "phase"), helped(ref_sel, "refant"),
            helped(pair_rb, "pair"),
            muted("relative to: phase, delay and rate; "
                  + (f"{rec[0]} / {rec[1]}: amplitude ratio, phase difference" if len(rec) > 1
                     else "one receptor")),
            section("Grid"), helped(row(*gw["shape"]), "grid"),
            section("Theme"), helped(theme_btn, "theme"),
            section("Save"), helped(png_btn, "save"), png_row,
            helped(prefs_btn, "defaults"), prefs_row,
        ]

        # ---- Flag drawer and the flag strip (C2b) ---------------------
        from .flag_controls import CAL_FLAG_PREFIX_JS, CAL_FLAG_REPLY_JS
        from cubevis.toolbox.flagging.strip import (add_strip_pin, strip_init_script,
                                                    watch_flag_tools)
        fw = self.flags.build_widgets(self._pipe, ids, uid=uid, grid_key=self.view.key,
                                      notify_div=area.notify_div, status_div=area.status_div,
                                      stylesheets=[dark], hover=helped, width=SIDEBAR_WIDTH - 4,
                                      muted=muted)
        flag_reply = CustomJS(args=self.flags.response_args,
                              code=CAL_FLAG_PREFIX_JS + "cvApplyFlagResponse(cb_data.response);")
        self.panel.add_flag_tools(self._pipe, ids["flag_box"], ids["flag_click"], flag_reply)
        toolbars = [f.toolbar for f in self.panel.figs]
        flag_strip = fw["strip"]
        flag_pin = add_strip_pin(flag_strip, uid=uid, stylesheets=[dark],
                                 hover=lambda w: helped(w, "flag_pin"))
        strip_init_script(ac, uid=uid, strip=flag_strip, pin=flag_pin,
                          tools=self.panel.flag_tools, toolbars=toolbars)
        watch_flag_tools(toolbars, uid)
        ac.add_init_script(code=CAL_FLAG_REPLY_JS,
                           args=dict(uid=uid, grid_key=self.view.key, undo=fw["undo"],
                                     redo=fw["redo"]),
                           description="calplot flag replies")
        flag_kids = [section("Flagging", margin=(0, 0, 2, 0)), *fw["drawer"][:1],
                     section("Flagged solutions"), helped(flag_cb, "flagged"),
                     section("Export / commit"), fw["drawer"][1],
                     section("Pending flags"), fw["drawer"][2]]

        drawers = Drawers({"data": data_kids, "view": view_kids, "flag": flag_kids},
                          DRAWER_TITLES,
                          start=None, pinned=False, uid=uid, width=SIDEBAR_WIDTH,
                          column_width=SIDEBAR_WIDTH_COL, stylesheet=dark,
                          title_color=SECTION_DARK)
        section_divs.append(drawers.title)
        ac.add_init_script(code=DRAWER_JS, args=drawers.script_args(), description="drawers")

        # ---- what the selection widgets do ----------------------------
        ac.add_init_script(
            code=_CALPLOT_JS.replace("@STEP@", STEP_INDEX_JS),
            args=dict(uid=uid, pipe=self._pipe, ids=ids, grid_key=self.view.key,
                      view_rg=view_rg, spw_cbg=spw_cbg, ant_cbg=ant_cbg, flag_cb=flag_cb,
                      status_div=area.status_div, notify_div=area.notify_div,
                      probe=gw["probe"], grid_layout=grid_area,
                      panel_col=self.panel.layout, back_btn=back_btn,
                      grid_bits=[nav_row, readout], phase_rb=phase_rb, ref_sel=ref_sel,
                      pair_rb=pair_rb, axis_rb=axis_rb, stat_sel=stat_sel, worst_cb=worst_cb,
                      start_panel=start_panel, start_drill=start_drill),
            description="calplot selection")
        apply = _call(uid, "C.apply()")
        later = CustomJS(code=CHIPS_LATER_JS)
        for w, prop in ((view_rg, "active"), (spw_cbg, "active"), (ant_cbg, "active"),
                        (flag_cb, "active"), (phase_rb, "active"), (ref_sel, "value"),
                        (pair_rb, "active"), (axis_rb, "active"), (stat_sel, "value"),
                        (worst_cb, "active")):
            w.js_on_change(prop, apply)
            w.js_on_change(prop, later)
        # the steppers' targets ride in their own args
        for b, cbg, d in ((ant_prev, ant_cbg, -1), (ant_next, ant_cbg, 1),
                          (spw_prev, spw_cbg, -1), (spw_next, spw_cbg, 1)):
            b.js_on_click(CustomJS(args={"uid": uid, "cbg": cbg, "d": d},
                                   code="const C = (window.__cvCalplot || {})[uid]; "
                                        "if (C) C.step(cbg, d);"))
        view_prev.js_on_click(_call(uid, "C.stepView(-1)"))
        view_next.js_on_click(_call(uid, "C.stepView(1)"))
        all_btn.js_on_click(_call(uid, "C.all()"))

        # ---- the toolbar ----------------------------------------------
        chips, chip_btns, chip_parts = step_chips(
            [("view", "Quantity", (view_prev, view_next)),
             ("spw", "SPW", (spw_prev, spw_next)),
             ("antenna", "Ant", (ant_prev, ant_next))],
            stylesheets=[dark, icon], btn_dims=BTN_DIMS)
        ac.add_init_script(code=chips_js(_CHIP_VALUES_JS),
                           args=dict(chips=dict(chips), view_rg=view_rg, spw_cbg=spw_cbg,
                                     ant_cbg=ant_cbg, uid=uid),
                           description="what is plotted (toolbar)")
        for b in nav:
            if hasattr(b, "label"):
                b.stylesheets = [dark] + list(b.stylesheets or [])
                b.width, b.height = 32, 26
        name_div = Div(text=f"<b>calplot</b> &nbsp;{html.escape(os.path.basename(self._path))}",
                       styles={"color": "var(--cv-chip-b, #cdd6f4)", "line-height": "30px",
                               "padding-left": "8px", "white-space": "nowrap"})
        # the Help button, and ? anywhere (help_text, shared with visplot)
        from cubevis.toolbox.window import help_text as wht
        base = wht.docs_base()
        help_btn = Button(label="? Help", width=70, height=26, stylesheets=[dark],
                          margin=(0, 8, 0, 8), align="center")
        help_btn.js_on_click(CustomJS(args={"base": base, "index": INDEX},
                                      code=wht.HELP_BUTTON_JS))
        ac.add_init_script(
            code=wht.KEY_HANDLER_JS,
            args={"base": base, "status_row": area.status_row,
                  "sources": list(hints.values()) + [area.notify_div, area.status_div]},
            description="help key")
        toolbar = toolbar_row([name_div], [helped(row(*chip_parts, align="center"), "chips")],
                              [nav_row, helped(help_btn, "help")])

        # ---- the keys -------------------------------------------------
        steps = {"antenna": [ant_prev, ant_next], "spw": [spw_prev, spw_next],
                 "view": [view_prev, view_next]}
        ac.add_init_script(
            code=keys_js(_KEY_CASES_JS, helpers=_KEY_HELPERS_JS, title="calplot keys"),
            args=dict(uid=uid, owns_window=self._owns_window, keys=[list(k) for k in KEYS],
                      steps=steps, grid_key=self.view.key, all_btn=all_btn,
                      undo=fw["undo"], redo=fw["redo"], flag_pin=flag_pin),
            description="calplot keys")

        # ---- Light / Dark ---------------------------------------------
        themed = ([ant_cbg, spw_cbg, view_rg, flag_cb, phase_rb, ref_sel, pair_rb, axis_rb,
                   stat_sel, worst_cb, theme_btn, all_btn, back_btn, drawers.pin,
                   drawers.close, ant_prev, ant_next, spw_prev, spw_next, view_prev, view_next,
                   png_btn, png_path, png_scope, png_go, png_cancel, prefs_btn, prefs_path,
                   prefs_go, prefs_cancel, help_btn, flag_pin] + fw["themed"] + self._open_widgets + grid_widgets + [b for b in nav if hasattr(b, "label")]
                  + [b for p in chip_btns.values() for b in p])
        hints = list(hints.values())
        status_col = area.finish(hints)
        restyle_args = dict(
            figs=list(self.panel.figs), info_divs=[], sidebar=drawers.column,
            status_div=area.status_div,
            notify_div=area.notify_div, status_col=status_col, hint_divs=hints,
            path_div=path_div, source_basename=os.path.basename(self._path), widgets=themed,
            cmap_figs=[], cmap_icons=[], gear_cols=[],
            dark_css=wtheme.DARK_WIDGET_CSS, light_css=wtheme.LIGHT_WIDGET_CSS,
            dark_tabs_css=wtheme.DARK_TABS_CSS, light_tabs_css=wtheme.LIGHT_TABS_CSS,
            section_divs=section_divs, section_dark=SECTION_DARK, section_light=SECTION_LIGHT,
            pipe=self._pipe, ids=ids, grid_key=self.view.key, grid_layout=self.view.layout,
            uid=uid)
        theme_btn.js_on_change("active", CustomJS(args=restyle_args, code=(
            "const light = cb_obj.active;\n" + wtheme.THEME_RESTYLE_JS + r"""
cb_obj.label = light ? '\U0001f319 Dark' : '\u2600 Light';
_step('grid', () => {
    const g = (window.__cvGrid || {})[grid_key]; if (g) g.restyle(!light);
    // the grid's own background (GridView's layout, dark when built dark)
    grid_layout.styles = Object.assign({}, grid_layout.styles,
                                       {'background-color': light ? '#ffffff' : '#1e1e1e'});
});
window.__cvSetBusy(true);
pipe.send(ids.theme, {theme: light ? 'light' : 'dark'}, (resp) => {
    const g = (window.__cvGrid || {})[grid_key];
    const C = (window.__cvCalplot || {})[uid];
    if (!resp || resp.status !== 'ok') { window.__cvSetBusy(false); return; }
    if (C && C.mode === 'panel') { window.__cvSetBusy(false); C.apply(); }   // busy of its own
    else if (g) { g.redraw(); window.__cvCalUntilDrawn(g); }
    else window.__cvSetBusy(false);
});
""")))
        # the page as it starts: the path, and a light start restyled once
        ac.add_init_script(code="const light = " + ("true" if self._theme == "light" else "false")
                           + ";\n" + wtheme.THEME_RESTYLE_JS,
                           args=restyle_args, description="theme at start")

        body = wpage.body_row(drawers.rail, drawers.column, grid_area, self.panel.layout)
        ac.ui = wpage.root_column(wpage.page_css_div(), toolbar, body, fw["preview_box"],
                                  flag_strip, readout, status_col, uid=uid)
        self._models = dict(toolbar=toolbar, chips=chips, ant_cbg=ant_cbg, spw_cbg=spw_cbg,
                            view_rg=view_rg, flag_cb=flag_cb, theme_btn=theme_btn,
                            drawers=drawers, all_btn=all_btn, path_div=path_div,
                            steppers=steps, grid_area=grid_area, flag_strip=flag_strip,
                            flag_pin=flag_pin, flag_widgets=fw)
        self._built = True

    # ------------------------------------------------------------------
    # the cubevis application protocol
    # ------------------------------------------------------------------
    def __call__(self, exec_context=None, task_id=None):
        from cubevis import exe
        if exec_context is None:
            raise TypeError("CalPlotter(...) needs an execution context (or use show())")
        self._build()
        return self._app_context, exe.Task(self._task_server)

    def show(self):
        """Display in a Jupyter notebook cell."""
        from bokeh.io.state import curstate
        from cubevis import exe
        from cubevis.bokeh.models import Showable
        if not curstate().notebook:
            from bokeh.io import output_notebook
            output_notebook()
        if not self._built:
            self._owns_window = False
        app_id = uuid4()
        context = exe.Context(exe.Mode.THREAD)
        app_context, task = self(context, app_id)
        holder = [None]

        def startup():
            holder[0] = context.execute(task, app_id)

        def get_future():
            if holder[0] is None:
                raise RuntimeError("calplot has not been launched yet")
            return holder[0]
        return Showable(app_context, startup, get_future, name="calplot-jpy")

    async def _task_server(self):
        import websockets
        self._result_future = asyncio.Future()
        if getattr(self, "_stop_early", False):
            self._result_future.set_result(None)
        if self._owns_window and self._window_group is None:
            # the first window of this calplot() call: the tabs Open… opens
            # (calplot's or visplot's) are served on this loop (C1e4)
            from cubevis.toolbox.window.open_tab import WindowGroup
            self._window_group = WindowGroup(self)
        cm = self._app_context.comm_mgr
        try:
            if cm.address:
                async with websockets.serve(cm.process_messages, cm.address[0], cm.address[1],
                                            ping_interval=20, ping_timeout=10, close_timeout=5):
                    await self._result_future
            else:
                await cm.process_messages()
        finally:
            self.close()
        group = self._window_group
        if group is not None and group.root is self:
            # calplot() returns once every tab is done; the others run on
            # this loop, which asyncio.run would otherwise stop under them
            await group.wait_for_others()
        return None

    @property
    def _source_path(self) -> str:
        """The table (``open_tab.WindowGroup``'s name for a window's data)."""
        return self._path

    def close(self) -> None:
        """Let the table go: with a remote kernel, its worker and (when no
        other window uses it) the kernel.  The window's end does this."""
        self._closed = True
        close = getattr(self.reader, "close", None)    # local: lets its flagging marker go
        if close is not None:
            close()

    # ------------------------------------------------------------------ #
    # Open… (C1e4)                                                       #
    # ------------------------------------------------------------------ #
    def _list_dir(self, path: Optional[str]) -> dict:
        """``open_tab.list_dir`` where the table is read: here, or in this
        window's worker on the kernel's host.  *path* None: the folder
        holding this table.  Blocks."""
        from cubevis.toolbox.window.open_tab import OPENABLE, list_dir, remote_list_code
        if not path:
            path = os.path.dirname(str(self._path).rstrip("/")) or "."
        if not self.kernel_name:
            return list_dir(path, want=OPENABLE)
        listing = self.reader.exec_code(remote_list_code(path, want=OPENABLE), timeout=120)
        if not isinstance(listing, dict) or "kind" not in listing:
            raise RuntimeError(f"the kernel did not list {path}: {listing!r}")
        return listing

    def _open_calplot(self, path: str) -> "CalPlotter":
        """Another calplot, on the calibration table *path*: this one's
        arguments but not those of its table (antennas, windows, view,
        reference antenna), the theme as it is now, and -- remotely -- this
        kernel.  Blocks."""
        from cubevis.toolbox.window.open_tab import sibling_arguments
        kw = sibling_arguments(self._init_args, path, data_arguments=CAL_DATA_ARGUMENTS,
                               path_arg="caltable")
        kw["theme"] = self._theme
        other = CalPlotter(share_remote=self.reader if self.kernel_name else None, **kw)
        other._window_group = self._window_group
        return other

    def _open_visplot(self, path: str):
        """A visplot on the measurement set *path*, opened from this calplot:
        the theme as it is now, the same preferences, and -- remotely --
        this kernel, with a worker of visplot's.  Blocks."""
        from cubevis.toolbox.visplot.visibility_plotter import VisibilityPlotter
        other = VisibilityPlotter.__new__(VisibilityPlotter)
        if self.kernel_name:
            other._share_remote = self.reader
        other._window_group = self._window_group
        # transport="websocket": a tab of its own, as the visplot task makes it
        other.__init__(vis=path, theme=self._theme, prefs=self._init_args.get("prefs"),
                       kernel_name=self.kernel_name, transport="websocket")
        return other

    async def _handle_open_list(self, msg, context=None):
        """Open…'s browser: one folder's tables, measurement sets and folders."""
        from cubevis.toolbox.window.open_tab import error_text
        if not self._owns_window:
            return {"status": "error", "message": "not offered here"}
        path = (msg or {}).get("path") or None
        loop = asyncio.get_running_loop()
        try:
            listing = await loop.run_in_executor(None, self._list_dir, path)
        except Exception as exc:                            # noqa: BLE001 -- said on the page
            log.debug("calplot: listing %r failed", path, exc_info=True)
            return {"status": "error", "message": error_text(exc, str(path))}
        if listing["kind"] != "dir" and listing.get("parent") and not listing.get("error"):
            listing = await loop.run_in_executor(None, self._list_dir, listing["parent"])
        return {"status": "ok", "listing": listing}

    async def _handle_open(self, msg, context=None):
        """Open… (C1e4): another calibration table in a calplot, or a
        measurement set in a visplot, in a new tab of this group.  The path
        is looked at where the table is read (a folder is listed instead);
        data already open in one of the group's tabs is refused, as
        visplot's Open MS… refuses it (each tab will have its own pending
        flags)."""
        from cubevis.toolbox.window.open_tab import (WindowGroup, error_text, normalize_path,
                                                     same_data, show_in_new_tab)
        if not self._owns_window:
            return {"status": "error",
                    "message": "Open\u2026 is offered only where calplot has its own tab; "
                               "in a notebook, run calplot in another cell"}
        path = normalize_path((msg or {}).get("path"))
        if not path:
            return {"status": "error",
                    "message": "Give the path of a calibration table or a measurement set"}
        loop = asyncio.get_running_loop()
        try:
            listing = await loop.run_in_executor(None, self._list_dir, path)
        except Exception as exc:                            # noqa: BLE001
            return {"status": "error", "message": error_text(exc, path)}
        kind = listing.get("kind")
        if kind == "dir":
            return {"status": "browse", "listing": listing, "message": f"{path} is a folder"}
        if kind == "missing":
            return {"status": "error", "message": f"{path!r}: no such file or directory"}
        if kind not in ("caltable", "msv2", "msv4"):
            return {"status": "error",
                    "message": f"{path!r} is not a calibration table or a measurement set"}
        if self._window_group is None:
            self._window_group = WindowGroup(self)
        for open_path in self._window_group.open_paths():
            if same_data(open_path, path):
                return {"status": "error",
                        "message": f"{os.path.basename(path)} is already open in a tab; "
                                   "use that tab"}
        t0 = loop.time()
        build = self._open_calplot if kind == "caltable" else self._open_visplot
        try:
            other = await loop.run_in_executor(None, build, path)
        except Exception as exc:                            # noqa: BLE001 -- said on the page
            log.warning("calplot: Open %r failed", path, exc_info=True)
            return {"status": "error", "message": f"Could not open {path}: {error_text(exc, path)}"}
        reply = await show_in_new_tab(self._window_group, other, path,
                                      "a new tab" if kind == "caltable"
                                      else "visplot, in a new tab")
        if reply["status"] == "ok":
            log.info("calplot: opened %s in a new tab in %.1fs", path, loop.time() - t0)
        return reply

    def _stop(self, _=None):
        if self._result_future is None:
            # before the server started (a tab stopped as soon as it was
            # opened): kept, so that the server ends as it starts
            self._stop_early = True
        elif not self._result_future.done():
            self._result_future.set_result(None)
