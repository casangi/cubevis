"""visibility_plotter.py
========================
``VisibilityPlotter`` — astronomer-facing combined raster + scatter
visibility inspection and flagging tool.

This is a cubevis *application* class in the sense of
``cubevis-app-startup.md``: it owns a ``BokehAppContext``, a ``CommMgr``,
and an async server coroutine, and exposes a ``show()`` entry point for
Jupyter notebook use.

Astronomer-facing API
---------------------
The constructor accepts only strings, numbers, and lists — no internal
objects.  The same call works in the preview and in the full release;
no API changes are required later.

::

    from cubevis.toolbox.visplot import VisibilityPlotter

    plotter = VisibilityPlotter(
        ms          = "sis14_twhya_calibrated_flagged.ms",
        field       = "0637-752",
        spw         = "0,1,2,3",
        correlation = "XX,YY",
        datacolumn  = "data",
        layout      = "side",
        enable_flagging = True,   # False -> quick-look, no Flag/Unflag tools
    )
    plotter.show()

Preview scope
-------------
* Layout control (unified, replaces the former separate mode + layout
  toggles as of July 29 2026): One / Side by Side / Over-Under (CustomJS)
* ``enable_flagging`` (default True): adds the FlagTool / Unflag drag
  tools to both panels' toolbars, replacing box-select. Set False for a
  quick-look instance with no flagging workflow at all — only
  pan/wheel-zoom/box-zoom/reset/save remain.
* Dual container approach for Side by Side / Over-Under — both Bokeh
  row/column containers always in the document, one hidden
* Collapsible sidebar with ⟨/⟩ toggle button
* Dark-mode sidebar widget styling via InlineStyleSheet
* Shared toolbar: pan, zoom, reset applied to both figures simultaneously;
  individual figure toolbars hidden (toolbar_location=None)
* Cursor tracking, categorical legend and colorbar: each panel keeps its
  own (under its figure, per ``VisibilityPlot._build()``); which of them
  shows, and in what order, is chosen from that panel's own gear tab
  (see ``info_panel.py``).
* Session-scoped layout preference memory (ColumnDataSource JSON store)
* Sidebar: data selection (field, SPW, correlation, data column),
  raster axis controls, scatter axis controls, colormap controls
* Toolbar: Plot ▶, Reload ↺, ⟨Sidebar, display mode, layout, presets,
  pan/zoom/reset. Flag ⚑ / Unflag are per-figure drag tools (see
  ``enable_flagging`` above), not top-level buttons.
* Flag/Unflag box → FlagDB accumulation + red overlay re-render stub
* Linked x-axis Range1d when both panels share x dimension
* Status bar Div

Absent from the preview (Phase 2+):
* Writing flags to disk
* Locate, Save plot, Copy flagdata
* Averaging controls
* Calibration sidebar section

Iteration (I-1, Phase 2.5, added 2026-08-19): one "Animate: Field | SPW"
selector plus Prev/Next buttons in the toolbar, stepping through
``meta.fields`` / ``meta.spws`` with wrap-around at the ends. Antenna,
Baseline, Scan, and Time iteration (I-3) and grid-mode iteration (X-1)
remain out of scope — see ``visplot_duo_iteration_kickoff.md``.

Package location
----------------
``cubevis/cubevis/toolbox/visplot/visibility_plotter.py``
"""

from __future__ import annotations

import asyncio
import contextlib
import functools
import html as _html
import inspect
import base64
import json
import logging
import os
from dataclasses import dataclass
from typing import Callable, ClassVar, Optional
from uuid import uuid4

import websockets

from bokeh.events import MouseEnter, MouseLeave, ValueSubmit
from bokeh.layouts import column, row
from bokeh.models import (
    Button, Checkbox, CheckboxGroup, ColumnDataSource, CustomAction, CustomJS,
    DataTable, Div, HTMLTemplateFormatter, InlineStyleSheet, MultiSelect,
    RadioButtonGroup,
    Select, TabPanel, Tabs, TableColumn, TextInput, Toggle,
)

from cubevis.bokeh import BokehInit
from cubevis.bokeh.models import BokehAppContext, Showable, EvTextInput, EvHover, Tip
from bokeh.models import Tooltip
from bokeh.models.dom import HTML as BokehHTML
from cubevis.bokeh.transport import CommMgr
from cubevis.bokeh.state import _companion
from cubevis import exe

from .axes import Axis, UV_PLANE_AXES
from .selection import (
    SelectionSpec, normalize_averaging, normalize_baseline_combine,
)
from ..gridplot.raster_grid import normalize_baseline_order, normalize_time_gaps
from ..gridplot.tick_format import GAP_AXIS_JS
from .data._raster_stats import normalize_chan_window, normalize_time_window
from .data._scatter_average import normalize_avg_chan, normalize_avg_time
from . import antenna_baseline_select as _abs
from . import colormap_sync as _cms_sync
from . import help_text as _helptext
from . import iteration_subset as _itsub
from .iteration_subset import ITER_SUBSET_JS as _ITER_SUBSET_JS
from . import scan_iteration as _scanit
from .scan_iteration import SCAN_ITER_JS as _SCAN_ITER_JS
from .antenna_baseline_select import SELECTION_PAYLOAD_JS as _SELECTION_PAYLOAD_JS
from .data_format import MSV2 as _MSV2, detect_data_format, resolve_data_args
from .selection_text import (SelectionTextError, parse_scan_text, parse_field_text,
                             parse_timerange_text, parse_uvrange_text)
from .selection_text import SCAN_TEXT_JS as _SCAN_TEXT_JS
from .visibility_raster import VisibilityRaster
from .visibility_scatter import VisibilityScatter, ScatterLayer, _LAYER_CMAPS
from .data.reader import DEFAULT_CATEGORY_PRIORITY as _DEFAULT_CATEGORY_PRIORITY
from .data.reader import DEFAULT_EXCLUDED_DISPLAY as _DEFAULT_EXCLUDED_DISPLAY
from .visibility_plot import (
    _CV_SET_BUSY_JS, CURSOR_PLACEHOLDER_HTML, TITLE_FONT_SIZE,
    TITLE_FONT_SIZE_TWO_LINE,
)
from ..gridplot import palettes as _palettes
from .scaling_memory import RasterScalingUnit
from .view_state import ApplyReport, StateRegistry
from .refresh import RefreshLevel as _RefreshLevel
from .flag_db import FlagDB
from .flag_controls import FlagController
from .iteration_step import STEP_INDEX_JS
from .info_panel import (
    build_info_selectors, wire_info_display, apply_info_defaults,
)
from .reduction_context import (
    FlagDelta,
    NullReductionContext,
    ObservationMetadata,
    ReductionBackend,
    ReductionContext,
)

log = logging.getLogger(__name__)


# ---------------------------------------------------------------------------
# Constants / defaults
# ---------------------------------------------------------------------------

_PANEL_WIDTH_SIDE  = 500    # each panel in side-by-side mode
_PANEL_WIDTH_FULL  = 1020   # single-panel or over/under mode
_PANEL_HEIGHT      = 550
_PANEL_HEIGHT_OVER = 280    # each panel height in over/under mode

_SECTION_DARK      = "#cdd6f4"
_SECTION_LIGHT     = "#1e293b"

# Muted text in the color-scaling controls (the equation label).  Dark
# keeps the tone the label always had; light is a mid-dark grey that
# reads as secondary on the light sidebar.
_CMAP_TEXT_DARK    = "#a6adc8"
_CMAP_TEXT_LIGHT   = "#4c4f69"
"""Sidebar section-heading colors.

Previously hardcoded inline at construction with nothing able to change
them, so the headings stayed dark-blue on a light sidebar and read as
disabled.  Named so the restyle callback can swap them.
"""

_DARK_TABLE_CSS = """
:host { --bk-table-bg: #1e1e2e; --bk-table-fg: #cdd6f4;
        --bk-table-hdr: #313244; --bk-table-line: #45475a;
        --bk-table-sel: #313244; }
.slick-header-columns, .slick-header-column {
    background: var(--bk-table-hdr) !important;
    color: var(--bk-table-fg) !important;
    border-color: var(--bk-table-line) !important; }
.slick-viewport, .grid-canvas, .slick-row, .slick-cell {
    background: var(--bk-table-bg) !important;
    color: var(--bk-table-fg) !important;
    border-color: var(--bk-table-line) !important; }
.slick-row.odd .slick-cell { background: #181825 !important; }
.slick-row.active .slick-cell, .slick-row.selected .slick-cell {
    background: var(--bk-table-sel) !important; }
"""
"""DataTable is SlickGrid, so a generic widget stylesheet never reaches it.

Bokeh renders DataTable through SlickGrid's own DOM inside a shadow root,
and none of the `.bk-input`-style rules that theme a Select or TextInput
apply.  The table therefore stayed light-on-white in dark mode while
every other sidebar widget followed the theme.
"""

_LIGHT_TABLE_CSS = ""
"""Empty: SlickGrid's own defaults are already a light theme."""

_SIDEBAR_WIDTH     = 260
_SPW_ROW_H        = 24    # SPW table row height (px)
_SPW_HDR_H        = 28    # SPW table header height (px)
_SPW_MAX_ROWS     = 10    # rows shown before the table scrolls
_SIDEBAR_WIDTH_COL = 268    # column width including padding

# The drawers and their rail (issue #55, 2026-12-10).  _RAIL_WIDTH is the
# rail down the left edge; an unpinned drawer floats just right of it.
_RAIL_WIDTH = 30
_DRAWER_TITLES = {"data": "Data", "view": "View", "flag": "Flag"}
_DRAWER_FLOAT_STYLES = {
    "position": "absolute", "top": "0px", "left": f"{_RAIL_WIDTH}px",
    "height": "100%", "z-index": "30",
    "box-shadow": "6px 0 14px rgba(0,0,0,0.45)",
}
# Vertical labels on the rail's buttons.
_RAIL_BTN_CSS = """
.bk-btn {
    writing-mode: vertical-rl; transform: rotate(180deg);
    padding: 6px 0; font-size: 13px; font-weight: 600; letter-spacing: 0.04em;
    width: 100%; height: 100%;
}
/* The same in both themes (Darrell, 2026-12-10): pale blue tabs, the open
   drawer's tab a strong blue.  Pale enough to read as tabs on the dark
   rail, blue enough not to vanish on the light one. */
.bk-btn-default {
    background: #d6e4fb !important; color: #1e3a8a !important;
    border-color: #a5c0ec !important;
}
.bk-btn-default:hover { background: #bcd3f8 !important; }
.bk-btn-primary, .bk-btn-primary:hover {
    background: #2563eb !important; color: #ffffff !important;
    border-color: #1d4ed8 !important;
}
"""

# The View drawer's groups (issue #55, after visplot_layout_proposal.md
# §3.3): what each group of views is for.  A preset in no group goes
# under "Other".
_VIEW_GROUPS = (
    ("Survey: which antenna, baseline or time is wrong",
     ("vplot", "antmatrix", "zscore", "phaserms-time", "phaserms-uvdist")),
    ("One baseline: look closely, stepping ◀ ▶",
     ("waterfall", "phase-waterfall", "spectrum", "timeseries")),
    ("Band and interference: shared by many baselines",
     ("waterfall-all", "phaserms-freq", "radplot")),
    ("Sampling: where the array measures",
     ("uvcoverage",)),
)

# The View menu (issue #55, revision 2): a pop-up under the toolbar's View
# button, toggled by it; closes on a pick, Esc or a click elsewhere.  Recent
# views first (this session, newest first, at most _RECENT), then the groups.
# Args: uid, btns {name: preset button}, labels {name: label}, groups
# [[title, [names]]], menu_btn.  window.__cvViewMenuFor[uid]: toggle(),
# close(), chosen(name) (called by every preset button), recent().
_VIEW_MENU_JS = r"""
const RECENT = 5;
const recent = [];
let box = null;
const close = () => { if (box) { box.remove(); box = null; } };
const press = (name) => {
    close();
    const b = btns[name];
    if (b) for (const cb of (b.js_event_callbacks['button_click'] || [])) cb.execute(b);
};
const item = (name) => {
    const d = document.createElement('div');
    d.textContent = labels[name] || name;
    d.style.cssText = 'padding:3px 14px 3px 18px;cursor:pointer;white-space:nowrap';
    d.addEventListener('mouseenter', () => { d.style.background = '#45475a'; });
    d.addEventListener('mouseleave', () => { d.style.background = ''; });
    d.addEventListener('click', (e) => { e.stopPropagation(); press(name); });
    return d;
};
const head = (t) => {
    const d = document.createElement('div');
    d.textContent = t;
    d.style.cssText = 'padding:6px 10px 2px 10px;color:#a6adc8;font-size:11px;white-space:nowrap';
    return d;
};
const open = () => {
    close();
    box = document.createElement('div');
    box.className = 'cv-view-menu';
    let x = 300, y = 40;
    try {
        const v = Bokeh.index.find_one_by_id(menu_btn.id);
        if (v && v.el) { const r = v.el.getBoundingClientRect(); x = r.left; y = r.bottom + 2; }
    } catch (e) {}
    box.style.cssText = 'position:fixed;left:' + x + 'px;top:' + y + 'px;z-index:2147482400;' +
        'background:#1e1e2e;color:#cdd6f4;border:1px solid #45475a;border-radius:6px;' +
        'box-shadow:0 6px 18px rgba(0,0,0,0.45);font:13px system-ui,sans-serif;padding:2px 0 6px 0;' +
        'max-height:80vh;overflow-y:auto';
    if (recent.length) {
        box.appendChild(head('Recent'));
        for (const n of recent) box.appendChild(item(n));
    }
    for (const [t, names] of groups) {
        box.appendChild(head(t));
        for (const n of names) box.appendChild(item(n));
    }
    box.addEventListener('click', (e) => e.stopPropagation());
    document.body.appendChild(box);
};
const toggle = () => { if (box) close(); else open(); };
const chosen = (name) => {
    const i = recent.indexOf(name);
    if (i >= 0) recent.splice(i, 1);
    recent.unshift(name);
    if (recent.length > RECENT) recent.length = RECENT;
    menu_btn.label = 'View: ' + (labels[name] || name) + ' ▾';
};
window.__cvViewMenuFor = window.__cvViewMenuFor || {};
window.__cvViewMenuFor[uid] = {toggle, close, chosen, recent: () => recent.slice()};
// A click anywhere else, or Esc, closes it.  The View button's own click
// toggles it; a pointerdown on the button must not close it first.
document.addEventListener('pointerdown', (e) => {
    if (!box) return;
    const path = e.composedPath ? e.composedPath() : [e.target];
    if (path.indexOf(box) >= 0) return;
    let onBtn = false;
    try {
        const v = Bokeh.index.find_one_by_id(menu_btn.id);
        onBtn = !!(v && v.el && path.indexOf(v.el) >= 0);
    } catch (err) {}
    if (!onBtn) close();
}, true);
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && box) { close(); } }, true);
"""

# The flag strip (issue #55, revision 2): shown while flagging -- a Flag or
# Unflag tool chosen on a panel, or the Flag drawer open -- or while its
# pin is on; otherwise it is out of the way.  Args: uid, strip, pin, tools,
# toolbars (each panel figure's: a tool is chosen when it is active_drag).
# window.__cvFlagStripFor[uid].update() is called on each of those changes.
_FLAG_STRIP_JS = r"""
const update = function () {
    const dr = (window.__cvDrawerFor || {})[uid];
    const drawer = !!(dr && dr.state && dr.state.open === 'flag');
    const tool = toolbars.some(tb => tb && tools.indexOf(tb.active_drag) >= 0);
    const show = !!pin.active || drawer || tool;
    if (strip.visible !== show) strip.visible = show;
};
window.__cvFlagStripFor = window.__cvFlagStripFor || {};
window.__cvFlagStripFor[uid] = {update};
update();
"""
_FLAG_STRIP_UPDATE_JS = ("const _f = (window.__cvFlagStripFor || {})[uid]; "
                         "if (_f) setTimeout(_f.update, 0);")

_CHIP_CSS = """
.cv-chip { font-size: 12px; color: var(--cv-chip-c, #a6adc8); white-space: nowrap; cursor: pointer; }
.cv-chip b { color: var(--cv-chip-b, #cdd6f4); font-weight: 600; display: inline-block; max-width: 100px;
             overflow: hidden; text-overflow: ellipsis; vertical-align: bottom; }
.cv-chip:hover b { text-decoration: underline; }
"""

# The toolbar's chips (issue #55): the current value of each selection
# axis.  Args: chips, field_sel, spw_src, corr_cbg, scan_inp, ant_src,
# bl_src.  A chip opens the Data drawer when clicked.
_STEP_SUMMARY_JS = r"""
window.__cvStepSummary = function () {
const esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({'&':'&amp;','<':'&lt;','>':'&gt;','"':'&quot;'}[c]));
const pick = (src, col) => {
    const names = (src.data[col] || []);
    const idx = src.selected.indices || [];
    const n = names.length;
    // Mid-iteration: the current row (iteration_subset.py, the ▶ in the table).
    const cur = (src.data['iter_cur'] || []).indexOf(1);
    if (cur >= 0) {
        const v = String(names[cur]);
        return {short: '\u25b6 ' + v, full: v + ' (stepping; ticked: ' + (idx.length || 'all') + ')'};
    }
    if (!idx.length || idx.length === n) return {short: 'all', full: 'all ' + n};
    if (idx.length === 1) { const v = String(names[idx[0]]); return {short: v, full: v}; }
    const list = idx.map(i => String(names[i]));
    return {short: idx.length + ' of ' + n, full: list.join(', ')};
};
let fieldLabel = field_sel.value;
for (const o of (field_sel.options || [])) {
    if (Array.isArray(o) && String(o[0]) === String(field_sel.value)) { fieldLabel = o[1]; break; }
}
const corr = (corr_cbg.active || []).map(i => corr_cbg.labels[i]);
const scanCur = window.__cvScanCur && window.__cvScanCur.scan;
const scan = (scanCur != null) ? '\u25b6 ' + scanCur : String(scan_inp.value || '').trim();
const vals = {
    field: {short: fieldLabel || 'all', full: fieldLabel || 'all'},
    spw: pick(spw_src, 'name'),
    corr: {short: corr.length === corr_cbg.labels.length ? 'all' : (corr.join(',') || 'none'),
           full: corr.join(', ') || 'none'},
    scan: {short: scan || 'all', full: scan || 'all'},
    antenna: pick(ant_src, 'name'),
    baseline: pick(bl_src, 'name'),
};
for (const k in chips) {
    const c = chips[k]; if (!c || !vals[k]) continue;
    const name = (c.tags && c.tags[0]) || k;
    c.text = "<span class='cv-chip' title='" + esc(name + ': ' + vals[k].full + ' (click: Data drawer)') +
             "' onclick=\"(window.__cvDrawerFor || {})['" + uid + "'] && window.__cvDrawerFor['" + uid +
             "'].open('data', {keep: true})\">" +
             esc(name) + " <b>" + esc(vals[k].short) + "</b></span>";
}
};
window.__cvStepSummary();
"""
# On a change of a selection widget, or a step: refresh the chips once the
# change has settled (the steppers' own callbacks run asynchronously).
_STEP_SUMMARY_LATER_JS = (
    "setTimeout(function () { if (window.__cvStepSummary) window.__cvStepSummary(); }, 60);")

# The keys (issue #55): (key, what it does), in the order the key sheet
# lists them.  _HOTKEYS_JS acts on them; this table is only for the sheet
# (and the documentation).
_HOTKEYS = (
    ("←  →", "previous / next baseline, and plot"),
    ("Shift+←  →", "previous / next antenna, and plot"),
    ("[  ]", "previous / next spectral window, and plot"),
    ("{  }", "previous / next field, and plot"),
    ("Enter", "Plot ▶"),
    ("U  /  Shift+U", "undo / redo the last flag"),
    ("R", "flag reach: next Baselines choice"),
    ("1  2  3  4", "One / Side by Side / Over / Under / Grid"),
    ("D  V  G", "open or close the Data / View / Flag drawer"),
    ("B", "pin / unpin the flag bar"),
    ("Esc", "close the drawer (unless pinned); leave a text field"),
    ("?", "help for the control under the pointer; else this list"),
)

# Installed once per page.  Args: plot_btn, layout_rbg, steps {axis:
# [prev, next] or null}, undo, redo, reach_bl, owns_window, keys.  Keys
# are ignored while typing (inputs, selects, the tables' cells), with
# Ctrl / Cmd / Alt held, and -- in a notebook, where visplot shares the
# page -- unless the pointer is over visplot.
_HOTKEYS_JS = r"""
window.__cvKeys = window.__cvKeys || {};
if (!window.__cvKeys[uid]) {
    window.__cvKeys[uid] = true;
    let inside = owns_window;
    const isOurs = (e) => {
        const path = e.composedPath ? e.composedPath() : [e.target];
        return path.some(el => el && el.classList && el.classList.contains('cv-root-' + uid));
    };
    if (!owns_window) {
        document.addEventListener('mouseover', (e) => { inside = isOurs(e); }, true);
    }
    const typing = (e) => {
        const path = e.composedPath ? e.composedPath() : [e.target];
        for (const el of path) {
            if (!el || !el.tagName) continue;
            const t = el.tagName;
            if (t === 'INPUT' || t === 'TEXTAREA' || t === 'SELECT' || el.isContentEditable) return true;
            if (el.classList && (el.classList.contains('slick-cell') || el.classList.contains('slick-viewport'))) return true;
        }
        return false;
    };
    const press = (b) => {
        if (!b || b.disabled) return false;
        for (const cb of (b.js_event_callbacks['button_click'] || [])) cb.execute(b);
        return true;
    };
    const step = (axis, d) => {
        const p = steps[axis];
        return p ? press(p[d < 0 ? 0 : 1]) : false;
    };
    const sheetId = '__cv_key_sheet';
    const hideSheet = () => { const el = document.getElementById(sheetId); if (el) el.remove(); };
    const showSheet = () => {
        if (document.getElementById(sheetId)) { hideSheet(); return; }
        const o = document.createElement('div');
        o.id = sheetId;
        o.style.cssText = 'position:fixed;inset:0;z-index:2147482500;display:flex;align-items:center;' +
            'justify-content:center;background:rgba(17,17,27,0.55);font:13px system-ui,sans-serif';
        const box = document.createElement('div');
        box.style.cssText = 'background:#1e1e2e;color:#cdd6f4;border:1px solid #45475a;border-radius:10px;' +
            'padding:14px 20px;box-shadow:0 10px 30px rgba(0,0,0,0.45);min-width:26rem';
        let h = '<div style="font-size:15px;font-weight:600;margin-bottom:8px">visplot keys</div><table>';
        for (const [k, what] of keys)
            h += '<tr><td style="padding:2px 14px 2px 0;white-space:nowrap;font-family:monospace;color:#f9e2af">' +
                 k + '</td><td>' + what + '</td></tr>';
        h += '</table><div style="margin-top:8px;color:#a6adc8;font-size:11px">Any key or click closes this.</div>';
        box.innerHTML = h;
        o.appendChild(box);
        o.addEventListener('click', hideSheet);
        document.body.appendChild(o);
    };
    document.addEventListener('keydown', (e) => {
        if (document.getElementById(sheetId)) { hideSheet(); e.preventDefault(); return; }
        if (e.ctrlKey || e.metaKey || e.altKey) return;
        if (!inside || typing(e)) return;
        // '?' with a control's help under the pointer was handled by the
        // help key (help_text.py), which runs first and prevents default.
        if (e.key === '?') { setTimeout(() => { if (!e.defaultPrevented) showSheet(); }, 0); return; }
        if (e.defaultPrevented || e.repeat && e.key === 'Enter') return;
        let done = false;
        const dr = (window.__cvDrawerFor || {})[uid];
        const st = dr ? dr.state : {};
        switch (e.key) {
        case 'ArrowLeft':  done = step(e.shiftKey ? 'antenna' : 'baseline', -1); break;
        case 'ArrowRight': done = step(e.shiftKey ? 'antenna' : 'baseline', 1); break;
        case '[': done = step('spw', -1); break;
        case ']': done = step('spw', 1); break;
        case '{': done = step('field', -1); break;
        case '}': done = step('field', 1); break;
        case 'Enter': {
            const path = e.composedPath ? e.composedPath() : [];
            if (path.some(el => el && el.tagName === 'BUTTON')) return;   // the button's own Enter
            done = press(plot_btn); break;
        }
        case 'u': done = press(undo); break;
        case 'U': done = press(redo); break;
        case 'r': case 'R':
            if (reach_bl && reach_bl.options && reach_bl.options.length) {
                const vals = reach_bl.options.map(o => Array.isArray(o) ? o[0] : o);
                const i = vals.indexOf(reach_bl.value);
                reach_bl.value = vals[(i + 1) % vals.length];
                done = true;
            }
            break;
        case '1': case '2': case '3': case '4':
            if (layout_rbg) {
                const i = parseInt(e.key, 10) - 1;
                if (i < layout_rbg.labels.length) { layout_rbg.active = i; done = true; }
            }
            break;
        case 'd': case 'D': if (dr) { dr.open('data'); done = true; } break;
        case 'v': case 'V': if (dr) { dr.open('view'); done = true; } break;
        case 'g': case 'G': if (dr) { dr.open('flag'); done = true; } break;
        case 'b': case 'B': if (flag_bar) { flag_bar.active = !flag_bar.active; done = true; } break;
        case 'Escape':
            if (dr && st.open && !st.pinned) { dr.open(null); done = true; }
            break;
        }
        if (done) { e.preventDefault(); e.stopPropagation(); }
    }, true);
}
"""

# window.__cvDrawer(name, opts) opens drawer *name* ('data', 'view', 'flag')
# or, with null, closes the one open; a click on the open one's rail button
# closes it (unless opts.keep).  window.__cvDrawerPin(on) docks the drawer
# beside the plots or floats it over them.  Installed once per page (an
# init script); args: sidebar, drawers, rail, title, pin, titles,
# float_styles, start, pinned.
_DRAWER_JS = r"""
const st = {open: start || null, pinned: !!pinned};
const applyPin = function () {
    // Each floating style is overwritten, not deleted: Bokeh leaves a
    // style that is dropped from .styles on the element, so a pinned
    // drawer stayed absolute and covered the plots (Darrell, 2026-12-10).
    const docked = {position: 'relative', top: 'auto', left: 'auto',
                    height: 'auto', 'z-index': 'auto', 'box-shadow': 'none'};
    const s = Object.assign({}, sidebar.styles);
    for (const k in float_styles) s[k] = st.pinned ? (docked[k] || 'initial') : float_styles[k];
    sidebar.styles = s;
    // The plots' "fit" height and the more-below chips follow.
    setTimeout(function () { try { window.dispatchEvent(new Event('resize')); } catch (e) {} }, 50);
};
const open = function (name, opts) {
    opts = opts || {};
    if (name && st.open === name && !opts.keep) name = null;
    if (name && !drawers[name]) return;
    st.open = name || null;
    for (const k in drawers) drawers[k].visible = (k === st.open);
    for (const k in rail) rail[k].button_type = (k === st.open) ? 'primary' : 'default';
    if (st.open) title.text = titles[st.open] || '';
    sidebar.visible = !!st.open;
    applyPin();
    const _f = (window.__cvFlagStripFor || {})[uid];
    if (_f) _f.update();
};
const setPin = function (on) {
    st.pinned = !!on;
    if (pin.active !== st.pinned) pin.active = st.pinned;
    applyPin();
};
// Per plotter (uid): a notebook can show several visplots on one page.
// The window-wide names are the last plotter's, for a page with one.
window.__cvDrawerFor = window.__cvDrawerFor || {};
window.__cvDrawerFor[uid] = {open: open, pin: setPin, state: st};
window.__cvDrawer = open;
window.__cvDrawerPin = setPin;
window.__cvDrawerState = st;
"""
# What a rail button, the header's Pin / close, a chip and the grid's gear
# run: this plotter's drawers.  Args: uid (and name / cb_obj as used).
_DRAWER_CALL_JS = "const _d = (window.__cvDrawerFor || {})[uid]; if (_d) "
# Height of the status / help area at the bottom of the window: five lines
# of help text at 12 px.  Fixed, so showing help never moves anything.
_STATUS_HEIGHT     = 96

# Showing and hiding status-area help (2026-11-18).  Help takes the
# status row's place -- except that a warning (a notify message with ⚠,
# e.g. "Scan: '2-15' ..." from Plot or from Return in the Scan box) stays
# on its own line above the help, which then gets the rest of the area.
# Before, any hover hid the warning, so it could be seen only with the
# pointer on the edge of a control.  Args: hint, status_row, status_div,
# notify_div, and optionally all_hints (the others to hide).
_HINT_ALERT_ROW_PX = 26
_SHOW_HINT_JS = f"""
if (typeof all_hints !== 'undefined' && all_hints)
    for (const h of all_hints) {{ if (h !== hint) h.visible = false; }}
const _alert = !!(notify_div && /\u26a0/.test(notify_div.text || ''));
if (status_div) status_div.visible = !_alert;
status_row.visible = _alert;
// With the summary hidden, the warning has the row: start it at the left,
// beside the sidebar, rather than at the far right edge.
if (notify_div) notify_div.styles = Object.assign({{}}, notify_div.styles,
    {{'text-align': _alert ? 'left' : 'right'}});
hint.styles = Object.assign({{}}, hint.styles,
    {{'max-height': (_alert ? {_STATUS_HEIGHT - _HINT_ALERT_ROW_PX} : {_STATUS_HEIGHT}) + 'px'}});
hint.visible = true;
// Its \u24d8 when it has an entry (help_text.CUE_JS, installed at load).
if (window.__cvHelpCue) window.__cvHelpCue(hint);
"""
# The notify text changed (a Plot reply, Return in the Scan box) while a
# help is showing: lay the status area out again, so a new warning
# appears above the help at once and a cleared one gives the help back
# its room.  Args: all_hints, status_row, status_div; cb_obj the notify Div.
_NOTIFY_CHANGED_JS = f"""
const _shown = all_hints.find(h => h.visible);
if (!_shown) return;
const _alert = /\u26a0/.test(cb_obj.text || '');
status_div.visible = !_alert;
status_row.visible = _alert;
cb_obj.styles = Object.assign({{}}, cb_obj.styles, {{'text-align': _alert ? 'left' : 'right'}});
_shown.styles = Object.assign({{}}, _shown.styles,
    {{'max-height': (_alert ? {_STATUS_HEIGHT - _HINT_ALERT_ROW_PX} : {_STATUS_HEIGHT}) + 'px'}});
if (window.__cvHelpCue) window.__cvHelpCue(_shown);
"""
_HIDE_HINT_JS = """
hint.visible = false;
if (notify_div) notify_div.styles = Object.assign({}, notify_div.styles, {'text-align': 'right'});
if (status_div) status_div.visible = true;
status_row.visible = true;
if (window.__cvHelpCue) { window.__cvHelpCue(hint); window.__cvHelpCue(notify_div); window.__cvHelpCue(status_div); }
"""
# A status-row text changed (a Plot reply, a check in the browser, the
# flagging code): its \u24d8 if the new text carries a help marker.
_STATUS_TEXT_CUE_JS = "if (window.__cvHelpCue) window.__cvHelpCue(cb_obj);"

# Status-area help with fixed text: name -> HTML, created as
# ``self._hint_<name>`` in _build_status_bar and attached with _hover().
# " | " separates the points; keep each to what the control does and
# when one would use it.
_STATIC_HINTS = {
    "col": "<b>Data column</b> \u2014 which visibilities are plotted  | <b>DATA</b>: as observed  | <b>CORRECTED_DATA</b>: after calibration has been applied  | <b>MODEL_DATA</b>: what the calibration model predicts  | Only the columns this dataset has are listed",
    # ---- raster gear tab
    "r_axes": (
        "<b>Raster axes</b> \u2014 what runs up (Y) and across (X) the image; everything else is averaged into each cell  | <b>Baseline \u00d7 Time</b>: when and where something went wrong  | <b>Time \u00d7 Channel</b>: a waterfall  | <b>Baseline \u00d7 Channel</b>: the band on every baseline  | <b>Antenna 1 \u00d7 Antenna 2</b>: a bad antenna is a whole row and column  | Y and X must differ", "vp-r-axes"),
    "r_qty": "<b>Raster quantity</b> \u2014 what the color shows  | <b>Amplitude / Phase / Real / Imaginary</b>: the averaged visibility  | <b>Phase RMS / Coherence</b>: how steady the phase is within each cell  | <b>Amp V Diff / Phase Diff</b>: how far each sample is from the mean of the others in its time window (scan by default) \u2014 shows short-lived changes and hides everything steady  | <b>Flag</b>: fraction flagged  | <b>Z-Score</b>: how unusual for its baseline",
    "scaling": (
        "<b>Color scaling</b> \u2014 how values are spread over the colors; changes the picture, never the data  | <b>eq_hist</b>: every color used equally; shows faint structure  | <b>linear</b>: honest about size  | <b>log / sqrt</b>: in between  | Min / max (or drag on the histogram) clip the range; <b>threshold</b> highlights above a cutoff", "vp-scaling"),
    "bcombine": (
        "<b>Baselines combined</b> \u2014 what a cell shows when it covers several baselines (a raster without Baseline on an axis). Averaging applies within each baseline; this is how the baselines are combined  | <b>Mean</b>: the general picture  | <b>Median</b>: what most baselines share  | <b>Maximum</b>: a problem shows even on one baseline  | <b>Vector (coherent)</b>: a complex sum, for a calibrated point source; Vector averaging only", "vp-bcombine"),
    "s_tgaps": (
        "<b>Time gaps</b> \u2014 with X = Time, how this scatter treats stretches with no data  | <b>Shown</b>: time to scale  | <b>Closed</b>: each stretch with data to scale, side by side, every gap removed, as on a raster; the ticks read the real times  | Applied by Plot", "vp-time-gaps"),
    "tgaps": (
        "<b>Time gaps</b> \u2014 how this raster's Time axis treats stretches with no data  | <b>Shown</b>: time to scale; a field observed in short scans is mostly blank space between thin bands  | <b>Closed</b>: each stretch with data to scale, side by side, every gap removed; the ticks read the real times  | Applied by Plot", "vp-time-gaps"),
    "s_mirror": (
        "<b>Mirror points</b> \u2014 with U and V on the axes, also draw each point at (\u2212u, \u2212v): the same visibility, as imaging uses it, so the coverage is symmetric  | Off: only the measured points, as plotms and difmap show them  | A flag box on a mirror point flags the visibility it mirrors  | Applied by Plot", "vp-preset-uvcoverage"),
    "s_fgaps": (
        "<b>Frequency gaps</b> \u2014 with X = Frequency, how this scatter treats the gaps between spectral windows  | <b>Shown</b>: frequency to scale  | <b>Closed</b>: the windows side by side, every gap removed, as on a raster; the ticks read the real frequencies  | Applied by Plot", "vp-freq-gaps"),
    "fgaps": (
        "<b>Frequency gaps</b> \u2014 with Channel on an axis, how this raster treats the gaps between spectral windows. Windows that differ are drawn in frequency (Hz); one window, or windows that share their channels, are drawn as a channel index, which has no gaps  | <b>Shown</b>: frequency to scale; windows far apart are thin bands with blank space between  | <b>Closed</b>: the windows side by side, every gap removed; the ticks read the real frequencies  | Applied by Plot", "vp-freq-gaps"),
    "border": (
        "<b>Baseline order</b> \u2014 how the Baseline axis of this raster is laid out  | <b>By number</b>: the Baseline table\u2019s order; baselines to one antenna sit together  | <b>By length</b>: shortest first. Trouble that grows along the axis is about distance; trouble in scattered columns is about particular antennas", "vp-border"),
    "info": "<b>Info block</b> \u2014 which facts about this panel are listed in the block left of the plots (selection, axes, averaging, counts)  | Tick what you want to see there; it does not change the plot",
    # ---- scatter gear tab
    "s_x": "<b>Scatter X axis</b>  | <b>UV Distance</b>: baseline length; in wavelengths to compare across frequency  | <b>Time</b>: stability through the observation  | <b>Frequency / Channel</b>: the spectrum  | <b>U / V</b> (metres or wavelengths): with V or U as Y, the uv coverage, on equal scales  | For Phase RMS and Coherence, X also decides what one point is (see the window controls)",
    "s_y": "<b>Scatter Y axis</b> \u2014 the value plotted for every sample  | <b>Amplitude / Phase / Real / Imaginary</b>: one point per visibility, drawn as density  | <b>Phase RMS / Coherence</b>: one point per window (per integration, channel or scan, depending on X)  | <b>Z-Score</b>: how unusual each sample is for its baseline",
    "colorize": "<b>Layer coloring</b> \u2014 each ticked correlation is a layer with its own colors  | <b>Continuous</b>: density of points; scaling works as for the raster  | <b>Categorical</b>: color by antenna, baseline, field, scan or SPW; tick which values to show  | <b>Statistical</b>: color by Z-Score so outliers stand out  | <b>Layer</b> chooses which layer the controls below apply to",
    # ---- toolbar
    "s_avg": (
        "<b>Averaging (scatter)</b> \u2014 one point per baseline and correlation for each stretch of time and block of channels, instead of one per sample  | <b>Average over time</b>: <i>Off</i>, <i>Scan</i>, or a length  | <b>Average over channels</b>: <i>Off</i>, a number, or <i>All</i> (a time series)  | <b>Vector</b>: average the complex visibilities; <b>Scalar</b>: average the amplitudes", "vp-s-avg"),
    # ---- Flagging panel (HRS H5, 2026-10-07)
    "flag_filter": "<b>Filter</b> \u2014 which of the samples inside a drawn box are flagged  | <b>All selected</b>: every sample in the box  | The others take only the samples that meet a condition, so a generous box can be drawn round a bad stretch and only the bad samples in it go  | The condition and its settings are described under the list",
    "flag_preview": "<b>Preview each proposal</b> \u2014 show what a box would flag (how many samples, on which baselines, antennas, windows and scans) and paint those samples on the plots before anything is recorded; then accept or reject  | Worth having on while the Flag reaches settings are wider than the box",
    "flag_reach": (
        "<b>Flag reaches</b> \u2014 how far each flag (or unflag) goes beyond the box that is drawn: <b>Baselines</b>, <b>All channels</b>, <b>All selected spectral windows</b>, <b>Whole scan</b>, <b>All fields</b>, <b>All correlations</b>. The settings stay until changed; the line underneath and the box turn amber while any is wider than the box  | For one box only: <b>Shift</b> while dragging gives the full height, <b>Alt</b> (<b>Option</b>) the full width; <b>Esc</b> drops the box", "vp-flag-reach"),
    "flag_reason": "<b>Reason</b> \u2014 a few words on why, stored with every flag made from now on until the text is changed  | Shown in Describe pending flags, saved in the JSON, and written as the reason in exported flagdata commands, so flags can later be listed or undone by reason  | Leave empty for none",
    "flag_display": "<b>Pending flags on the plots</b>  | <b>Hide flagged</b>: flagged samples disappear and color scales and statistics are recomputed without them \u2014 flag, then look again  | <b>Show in color</b>: the data stay as on disk and the samples the pending flags change are painted in the chosen color, to see what has been marked",
    "flag_shown": "<b>Show flagged data</b> \u2014 also draw samples that are flagged now, on disk or pending, in the chosen color  | Needed to unflag: an Unflag box can only take what is drawn",
    "flag_undo": "<b>Undo / Redo / Clear</b> \u2014 step back through the pending flags one box at a time, forward again, or drop them all  | Nothing here touches the data on disk",
    "flag_report": "<b>Describe pending flags</b> \u2014 open a page listing every pending flag in order: what it covers, how far it reached, its filter, its reason and how many samples it changes",
    "rail_data": "<b>Data</b> \u2014 open the Data drawer: which rows are read (the MS, column, field, spectral windows, correlations, scans, antennas, baselines, time and UV range)  | Click again, press <b>Esc</b> or \u2715 to close it  | Key: <b>D</b>",
    "rail_view": "<b>View</b> \u2014 open the View drawer: the views (presets), grouped by what they are for, the Grid controls, Pin layout, Time labels and Save my defaults  | Key: <b>V</b>",
    "rail_flag": "<b>Flag</b> \u2014 open the Flag drawer: the filter, Preview, how pending and flagged data are shown, export / commit and Describe pending flags  | It also shows the flag bar under the plots (what a flag box reaches, the reason, Undo); \U0001f4cc on the bar keeps it shown  | Key: <b>G</b>",
    "drawer_pin": "<b>Pin</b> \u2014 keep the drawer beside the plots instead of over them  | Unpinned, a drawer floats over the left of the plots and the plots keep the full width; pinned, the plots move over to make room",
    "flag_strip_pin": "<b>Pin the flag bar</b> \u2014 keep this bar (what a flag box reaches, the reason, Undo / Redo, the pending count) shown  | Unpinned, it shows by itself while a Flag or Unflag tool is chosen on a plot, or the Flag drawer is open, and is hidden the rest of the time  | Key: <b>B</b>",
    "drawer_close": "<b>Close</b> the drawer (or press <b>Esc</b>, or click its name on the rail again)",
    "tb_view": "<b>View</b> \u2014 choose a view (preset): both panels set up for one way of looking at the data, then plotted  | <b>Recent</b> at the top: the views chosen last, to go back to one in a click  | The same views, with their groups, are in the View drawer",
    "tb_step": "<b>What is plotted</b> \u2014 the current field, spectral windows, correlations, scan, antennas and baselines  | <b>\u25c0 \u25b6</b> step to the previous / next one and plot, as the buttons in the Data drawer do  | Click a name to open the Data drawer  | Keys: <b>\u2190 \u2192</b> baseline, <b>Shift+\u2190 \u2192</b> antenna, <b>[ ]</b> spectral window, <b>{ }</b> field",
    "tb_plot": "<b>Plot</b> \u2014 draw both panels with everything as now set in the panel on the left  | Selections, axes, quantities and window settings take effect only when this is pressed; color scaling applies at once  | <b>Orange</b>: something has been changed since the last Plot and is not shown yet  | Pending flags are kept",
    "tb_reload": "<b>Reload</b> \u2014 read the data again and redraw  | Use after something else has changed the data on disk  | <span style=\"color:#f38ba8\"><b>Discards pending (unapplied) flags</b></span>",
    "tb_layout": "<b>Layout</b> \u2014 one panel, or both: side by side or one above the other  | Side by side suits Baseline \u00d7 Time; one above the other gives a waterfall the full width  | Each preset switches to the layout that suits it, unless <b>Pin layout</b> (in the configuration panel) is ticked",
    "grid_panel": "<b>Grid panel</b> \u2014 the plot every cell of the grid repeats, apart from Panels A and B  | Starts as a copy of the first panel the first time Grid is shown  | Changes apply when you press <b>Plot &#9654;</b>  | Tapping a cell shows it in the first panel, set up as this one",
    "grid_scaling": "<b>Grid color scaling</b> \u2014 how the cells spread their values over the colors, applied at <b>Plot &#9654;</b>  | <b>auto</b>: the quantity's own (Phase: linear \u2212180..180\u00b0; Z-Score: threshold)  | Min / max: empty is automatic  | <b>Color</b> above says which cells share one range",
    "open_ms": "<b>Open MS\u2026</b> \u2014 open another MSv2 or MSv4 in a new tab, with this one's preferences; this tab stays open  | The list shows measurement sets (\u25c6) and folders where the data are read (the kernel's computer, if remote): click a folder to enter it, an MS to pick it; double-click or Open opens it  | Each tab has its own selection and flags",
    "save_prefs_app": "<b>Save my defaults\u2026</b> \u2014 how visplot starts next time: theme, layout, Pin layout, the grid's controls, and every panel's time labels, gaps and flag display, from the panel on screen whose gear settings are open (else opened last, else first; in Grid, none)  | Opens <b>Save to</b>: your defaults file, read at startup, or another  | Only what differs from the defaults is written; an argument to visplot still wins",
    "pin_layout": "<b>Pin layout</b> \u2014 keep the panels arranged as they are now (One, Side by Side or Over / Under) when a preset is pressed  | Unticked, each preset switches to the arrangement that suits it (Spectrum and the waterfalls one above the other, the others side by side)  | Only the arrangement is kept: a preset still sets what each panel shows  | The Layout buttons in the toolbar change the arrangement either way",
    "autocorr": (
        "<b>Autocorrelations</b> \u2014 baselines from an antenna to itself  | <b>Exclude</b> (default): cross-correlations only; autocorrelations can be far larger and flatten the plots  | <b>Include</b>: both  | <b>Only</b>: autocorrelations alone: bandpass shape and interference per station  | Applied by Plot", "vp-autocorr"),
    "time_labels": "<b>Time labels</b> \u2014 how every time axis and the cursor readout give time  | <b>UTC</b>: time of day, with the date in the axis label; when the data cross midnight the ticks read day/hh:mm:ss from the first day, as in AIPS. Matches observing logs, <tt>listobs</tt> and the Time range box  | <b>Elapsed</b>: minutes and seconds from the first sample shown  | Changes the labels only; nothing is read again",
    "tb_export": "<b>Export PNG</b> \u2014 write the current view (both panels, titles, axes, color bars) to a PNG file where Python is running  | The path is reported in the status line",
    "tb_row_height": "<b>Row height</b> \u2014 the height of each row of plots, in every layout  | <i>default</i>: 550 px for One and Side by Side, 280 px for Over / Under  | <i>fit</i>: the rows share the window's height, after the readouts and color bars below each plot (never less than 250 px; the plot area scrolls instead)  | Takes effect at once, and stays when the layout changes  | <code>row_height=</code> sets it from Python (a number, \"fit\", or one height per row)",
    "tb_theme": "<b>Dark / Light</b> \u2014 switch the background  | The colormaps change with it so faint points stay visible; exported PNGs follow",
    "tb_help": "<b>Help</b> \u2014 open the documentation of the controls in a separate tab  | Whatever this area shows that has more to read carries a <b>\u24d8</b>: press <b>?</b> to open it (or click the \u24d8 of a message)",
}

# Preset definitions: (raster_y, raster_x, raster_qty, scatter_x, scatter_y, layout)
_PRESETS = {
    "vplot": (
        Axis.BASELINE, Axis.TIME,    Axis.AMPLITUDE,
        Axis.TIME,     Axis.AMPLITUDE,
        "side",
    ),
    "radplot": (
        # Raster: Amplitude vs Baseline (x=TIME is native; UVDIST is scatter-only)
        # Scatter: Amplitude vs UVDIST (the defining radplot axis)
        Axis.BASELINE, Axis.TIME,    Axis.AMPLITUDE,
        Axis.UVDIST,   Axis.AMPLITUDE,
        "side",
    ),
    "waterfall": (
        Axis.TIME,     Axis.CHANNEL, Axis.AMPLITUDE,
        Axis.TIME,     Axis.AMPLITUDE,
        "over",
    ),
    "zscore": (
        # Part 6 (2026-09): the design doc's own "bad antenna" workflow --
        # vplot's exact axis shape, with the raster's quantity swapped
        # from Amplitude to Z_SCORE so it's the one doing the spotting
        # (a per-baseline-normalized outlier signal, not a raw physical
        # quantity -- see MSv2Backend._raster_2d's own Z_SCORE branch),
        # while the scatter panel stays a plain Amplitude vs Time view to
        # confirm what's actually there once antenna iteration (I-3) and
        # the two panels' existing shared x_range/cursor_source have
        # narrowed things down -- exactly the "spot it, then confirm"
        # combination the design doc frames as the whole point of pairing
        # these two. The scatter panel is ALSO colored by Z-Score
        # (Statistical mode, Part 6): the button's JS sets each scatter
        # layer's colorize mode alongside the axis selects (see
        # _preset_js in _build_toolbar) -- that mode is staged UI state,
        # not part of this axis tuple, so it lives there rather than
        # here. Constructor-time preset="zscore" sets axes only.
        Axis.BASELINE, Axis.TIME,    Axis.Z_SCORE,
        Axis.TIME,     Axis.AMPLITUDE,
        "side",
    ),
    # HRS H2 (2026-10-07): the three phase-stability views.  In each the
    # raster shows WHERE (which baseline, when or at which channel) and
    # the scatter shows HOW MUCH, every baseline overlaid.
    "phaserms-time": (
        # Raster cell: scatter across the band in one integration.
        Axis.BASELINE, Axis.TIME,    Axis.PHASE_RMS,
        Axis.TIME,     Axis.PHASE_RMS,
        "side",
    ),
    "phaserms-freq": (
        # Raster cell: scatter in time within each scan, per channel.
        Axis.BASELINE, Axis.CHANNEL, Axis.PHASE_RMS,
        Axis.CHANNEL,  Axis.PHASE_RMS,
        "side",
    ),
    "phaserms-uvdist": (
        # Scatter: one point per baseline and scan against baseline
        # length -- does stability fall off with length?
        Axis.BASELINE, Axis.TIME,    Axis.PHASE_RMS,
        Axis.UVDIST,   Axis.PHASE_RMS,
        "side",
    ),
    # HRS H3: the waterfall in phase (cyclic colormap, see
    # VisibilityRaster._shade_cmap), for one baseline at a time.
    "phase-waterfall": (
        Axis.TIME,     Axis.CHANNEL, Axis.PHASE,
        Axis.TIME,     Axis.PHASE,
        "over",
    ),
    # HRS H4 (2026-10-07): the AIPS FTFLG view -- every selected
    # baseline in one Time x Channel image, to look for interference
    # common to many of them.  The button also sets "Baselines
    # combined" to Maximum (see _PRESET_SETS), so a few bad baselines
    # are not averaged away; constructor-time preset= sets axes only,
    # like "zscore" (pass baseline_combine="max" with it).  The scatter
    # is the same data against channel, where narrow-band interference
    # stands up from the band.
    "waterfall-all": (
        Axis.TIME,     Axis.CHANNEL, Axis.AMPLITUDE,
        Axis.CHANNEL,  Axis.AMPLITUDE,
        "over",
    ),
    # HRS H7 (2026-10-11): AIPS LISTR's antenna x antenna matrix -- one
    # cell per baseline, averaged over time and channels, mirrored so a
    # bad antenna is a whole row and column.  The scatter beside it is
    # radplot's, where the same antenna's baselines stand out by length.
    "antmatrix": (
        Axis.ANTENNA1, Axis.ANTENNA2, Axis.AMPLITUDE,
        Axis.UVDIST,   Axis.AMPLITUDE,
        "side",
    ),
    # uvcoverage (2026-12): where the array samples the uv plane, like
    # AIPS UVPLT (BPARM 6, 7), plotms u / v and difmap uvplot.  Scatter:
    # V against U in wavelengths, each window's channels averaged (one
    # point per baseline, integration and window, at the window's mean
    # frequency: _PRESET_SCATTER_AVG), flagged samples hidden as in every
    # view; the button also colors it by baseline.  Raster: vplot's, to
    # see which baselines have data when -- flags drawn there take their
    # points off the coverage at the next Plot.
    "uvcoverage": (
        Axis.BASELINE, Axis.TIME,    Axis.AMPLITUDE,
        Axis.U_LAMBDA, Axis.V_LAMBDA,
        "side",
    ),
}

# Scatter averaging a (raster + scatter) preset sets: preset ->
# ("Average over time", "Average over channels").  The button sets the
# scatter's gear controls (_PRESET_SETS); preset= in the constructor
# supplies them where scatter_avg_time / scatter_avg_chan were left at
# "off", as for _PAIR_PRESETS.
_PRESET_SCATTER_AVG = {
    "uvcoverage": ("off", "all"),
}

# Scatter coloring a preset button sets: preset -> colorize axis name, set
# Categorical on every layer of the scatter (slot B).  Constructor-time
# preset= sets axes only, as for "zscore" (the coloring is staged UI
# state with no constructor argument).
_PRESET_COLORIZE = {
    "uvcoverage": "BASELINE",
}

# HRS H6 slice 2 (2026-10-09): the commissioning line plots.  Both panels
# are scatters, one above the other with the same X: Amplitude in slot A
# (top), Phase in slot B (bottom), averaged so each baseline gives one
# readable curve -- AIPS POSSM / plotms "amp, phase vs frequency" for the
# spectrum, AIPS VPLOT / plotms "vs time, channels averaged" for the time
# series.  One baseline at a time (tick one, or step with Baseline Prev /
# Next) is how they are meant to be read.
#   preset -> (scatter X, "Average over time", "Average over channels")
_PAIR_PRESETS = {
    "spectrum":   (Axis.FREQUENCY, "scan", "off"),
    "timeseries": (Axis.TIME,      "off",  "all"),
}
def _NO_DATA_FORMATTER():
    """Antenna / Baseline table name cells: a row with no data in the
    current field / SPW selection (``has_data`` 0) is dimmed and marked
    (2026-10-10).  One instance per column: Bokeh models are not shared."""
    return HTMLTemplateFormatter(template=(
        _itsub.MARKER_TEMPLATE +
        "<% if (has_data === 0) { %><span style=\"opacity:0.45\">"
        "<%- value %> (no data)</span><% } else { %><%- value %><% } %>"))


#: "Baselines combined" choices (value, label).  "coherent" keeps its
#: value (config, constructor, presets) under the clearer label.
_BCOMBINE_OPTIONS = [("mean", "Mean"), ("median", "Median"),
                     ("max", "Maximum"), ("coherent", "Vector (coherent)")]

# Averaging changed (cb_obj, the Averaging Select): "Vector (coherent)" is
# offered only with Vector averaging; a coherent choice falls back to Mean.
_BCOMBINE_SCALAR_JS = """
const scalar = (cb_obj.value === 'scalar');
const opts = scalar ? all_opts.filter(o => o[0] !== 'coherent') : all_opts;
if (scalar && rm_sel.value === 'coherent') rm_sel.value = 'mean';
rm_sel.options = opts.map(o => [o[0], o[1]]);
"""


#: The Y axes of the two panels of a _PAIR_PRESETS view, slot A then B.
_PAIR_PRESET_Y = (Axis.AMPLITUDE, Axis.PHASE)

# Gear-tab controls a preset button sets besides the axes, so that it
# gives the same view whatever was tried before it:
# preset -> ((widget argument name, value), ...).
_PRESET_SETS = {
    "waterfall":     (("panel0_rm_sel", "mean"),),
    "waterfall-all": (("panel0_rm_sel", "max"),),
    **{name: (("panel1_sat_sel", at), ("panel1_sac_sel", ac))
       for name, (at, ac) in _PRESET_SCATTER_AVG.items()},
}

# Presets that also put the Phase RMS / Coherence controls back to their
# defaults (slope removed, automatic windows), in both gear tabs, so the
# button always gives the same view whatever was tried before it.
_PRESETS_RESET_STAT = ("phaserms-time", "phaserms-freq", "phaserms-uvdist")

# Toolbar buttons, in order: (preset name, label, button width, help).
# The help is shown in the status area while the pointer is over the
# button (see VisibilityPlotter._hover).
_PRESET_BUTTONS = (
    ("vplot", "vplot", 60,
     "<b>vplot</b> \u2014 amplitude against time, like AIPS VPLOT  | Raster: Baseline \u00d7 Time, Amplitude  | Scatter: Amplitude vs Time  | A first look at a whole observation: dropouts, bad scans, bad baselines"),
    ("radplot", "radplot", 70,
     "<b>radplot</b> \u2014 amplitude against baseline length  | Raster: Baseline \u00d7 Time, Amplitude  | Scatter: Amplitude vs UV Distance  | Flat for a point source; falls with length for a resolved one"),
    ("waterfall", "Waterfall", 78,
     "<b>Waterfall</b> \u2014 Time \u00d7 Channel amplitude, one panel above the other  | Scatter: Amplitude vs Time  | Shows interference: narrow in frequency, or short in time  | Tick one baseline (or step through them) to see it by itself; with several, the cell is the mean of their amplitudes (Baselines combined is set to Mean)"),
    ("zscore", "Z-Score", 70,
     "<b>Z-Score</b> \u2014 how unusual each sample is for its own baseline  | Raster: Baseline \u00d7 Time colored by Z-Score, to spot an outlier baseline at a glance  | Scatter: Amplitude vs Time, colored the same way, to confirm what is there"),
    ("phaserms-time", "\u03c6rms\u00b7t", 62,
     "<b>Phase RMS vs Time</b> \u2014 how steady the phase is, and when  | Raster: Baseline \u00d7 Time, phase scatter across the band in each integration  | Scatter: the same values against time, all baselines  | Low and flat is good; a rise shows when the phase became unstable. Slope and window controls are reset"),
    ("phaserms-freq", "\u03c6rms\u00b7\u03bd", 62,
     "<b>Phase RMS vs Frequency</b> \u2014 how steady the phase is across the band  | Raster: Baseline \u00d7 Channel, phase scatter in time within each scan  | Scatter: the same against channel  | Shows bad channels and band edges. Slope and window controls are reset"),
    ("phaserms-uvdist", "\u03c6rms\u00b7uv", 66,
     "<b>Phase RMS vs UV Distance</b> \u2014 does phase stability get worse on longer baselines?  | Raster: Baseline \u00d7 Time, Phase RMS  | Scatter: one point per baseline and scan against baseline length  | A rise with length is the atmosphere; one high baseline is an antenna. Slope and window controls are reset"),
    ("phase-waterfall", "\u03c6 Wfall", 68,
     "<b>Phase waterfall</b> \u2014 Time \u00d7 Channel phase in a cyclic colormap (\u2212180\u00b0 and +180\u00b0 are the same color)  | Scatter: Phase vs Time  | Stripes across frequency are a delay; stripes in time are a rate; uniform color is calibrated  | Tick one baseline, or step through them"),
    ("waterfall-all", "All-BL", 62,
     ("<b>All-baseline waterfall</b> \u2014 Time \u00d7 Channel with every selected baseline in one image, like AIPS FTFLG; each cell shows the largest amplitude (Baselines combined: Maximum)  | A quick survey for interference. A flag box here flags <b>every selected baseline</b>", "vp-preset-waterfall-all")),
    ("antmatrix", "Ant\u00d7Ant", 68,
     ("<b>Antenna \u00d7 antenna</b> \u2014 one cell per baseline, averaged over time and channels, like AIPS LISTR\u2019s matrix; mirrored, so an antenna bad on every baseline is a whole row and column  | Hover a cell for its baseline  | Scatter: Amplitude vs UV Distance, where that antenna\u2019s baselines stand apart  | Flag on Baseline \u00d7 Time once the antenna is found", "vp-preset-antmatrix")),
    ("uvcoverage", "uv cov", 64,
     ("<b>uv coverage</b> \u2014 where the array samples the uv plane, like AIPS UVPLT and difmap uvplot  | Scatter: V against U in wavelengths on equal scales, one point per baseline, integration and spectral window (its channels averaged), with its mirror at (\u2212u, \u2212v), colored by baseline  | Raster: Baseline \u00d7 Time, to see which baselines have data when  | Flagged data is not drawn; <b>Show flagged data</b> draws it  | Step through fields with Field \u25c0 \u25b6: each source has its own coverage", "vp-preset-uvcoverage")),
    ("spectrum", "Spectrum", 74,
     "<b>Spectrum</b> \u2014 amplitude above phase against frequency, each scan averaged, like AIPS POSSM  | Both panels are scatter plots, one above the other  | Read one baseline at a time: tick one, or step with Baseline \u25c0 \u25b6 (or Antenna \u25c0 \u25b6 for every baseline to one antenna)  | Shows the bandpass shape, edge channels, and a phase slope across the band (a delay)  | Average over time is set to Scan; change it in either panel's gear settings"),
    ("timeseries", "Time series", 84,
     "<b>Time series</b> \u2014 amplitude above phase against time, all channels averaged, like AIPS VPLOT  | Both panels are scatter plots, one above the other  | Read one baseline at a time: tick one, or step with Baseline \u25c0 \u25b6 (or Antenna \u25c0 \u25b6)  | Shows phase drifts and jumps, amplitude dropouts, and how steady the gains are scan to scan  | Average over channels is set to All; change it in either panel's gear settings"),
)


def _normalize_layout_kind(layout, kind):
    """Resolve the ``layout="raster"``/``"scatter"`` shortcut into
    ``(layout, kind)``.

    ``layout="raster"``/``"scatter"`` is pure syntactic sugar for
    ``layout="one", kind=<that value>`` -- introduced so a single-panel
    launch reads naturally (``visplot(..., layout="scatter")``)
    without teaching any of the many downstream comparisons against
    ``self._layout`` (the layout radio mapping, ``layout_js``, the
    export button's JS, preset JS, ...) a fourth/fifth enum value.
    Resolved once, here, before ``self._layout``/``self._kind`` are
    ever set -- everything downstream only ever sees
    ``layout in ("one", "side", "over")`` and
    ``kind in ("raster", "scatter")``. See the design discussion
    settled 2026-08-31: the shortcut, and ``kind`` generally, stay
    orthogonal to ``layout`` rather than growing its enum -- ``kind``
    picks which panel leads (the only panel, for ``"one"``; which of
    the two starts in the primary screen position, for
    ``"side"``/``"over"``).

    Parameters
    ----------
    layout : str
        The raw ``layout=`` constructor argument.
    kind : str | None
        The raw ``kind=`` constructor argument, or ``None`` if omitted.

    Returns
    -------
    (layout, kind) : tuple[str, str]
        Normalized, lower-cased values. ``kind`` defaults to
        ``"raster"`` when neither the shortcut nor an explicit
        ``kind=`` supplies one -- preserves today's exact default
        appearance (``layout="one"`` -> a raster panel).

    Raises
    ------
    ValueError
        If the shortcut and an explicit, conflicting ``kind=`` are
        both given, e.g. ``layout="scatter", kind="raster"``.
    """
    layout_norm = (layout or "").strip().lower()
    kind_norm   = kind.strip().lower() if kind else None

    if layout_norm in ("raster", "scatter"):
        if kind_norm is not None and kind_norm != layout_norm:
            raise ValueError(
                f"layout={layout!r} already implies kind={layout_norm!r}; "
                f"got conflicting kind={kind!r}"
            )
        return "one", layout_norm

    return layout_norm, (kind_norm or "raster")


def _resolve_axis_arg(value, options, role_name, default):
    """Resolve a user-supplied axis= constructor string to an Axis enum
    member.

    ``options`` is one of ``_RASTER_AXIS_OPTIONS``/``_RASTER_QTY_OPTIONS``/
    ``_SCATTER_X_OPTIONS``/``_SCATTER_Y_OPTIONS`` -- the exact same list
    that populates the corresponding GUI dropdown, so this validates
    against a single source of truth rather than a separately-maintained
    list: anything invalid here would also be unselectable in the GUI,
    and anything added to a dropdown's options becomes constructor-
    selectable for free, no separate update needed.

    Returns ``default`` unchanged if ``value`` is None (no override
    requested) -- callers pass the preset-or-hardcoded-default value
    computed so far as ``default``, so precedence is: explicit
    argument > preset > hardcoded default.
    """
    if value is None:
        return default
    name = value.strip().upper()
    valid_names = [opt[0] for opt in options]
    if name not in valid_names:
        raise ValueError(
            f"{role_name}={value!r} is not a valid axis for this role. "
            f"Valid options: {', '.join(valid_names)}"
        )
    return Axis[name]


# Both raster axes share the same dimension vocabulary. Selecting the
# same dimension for both Y and X is rejected — see the conflict guard
# wired up in _build_sidebar() (client-side) and _handle_plot()
# (server-side).
_RASTER_AXIS_OPTIONS = [("TIME",        "Time"),
                        ("BASELINE",    "Baseline"),
                        ("CHANNEL",     "Channel"),
                        # ("CORRELATION", "Correlation") removed
                        # 2026-10-11 (HRS A4): the backends never drew
                        # it ("not implemented"); add it back with an
                        # implementation if users ask for it.
                        # HRS H7 (2026-10-11): together, the antenna x
                        # antenna matrix (data/_antenna_matrix.py).
                        ("ANTENNA1",    "Antenna 1"),
                        ("ANTENNA2",    "Antenna 2")]
_RASTER_Y_OPTIONS   = _RASTER_AXIS_OPTIONS
_RASTER_X_OPTIONS   = _RASTER_AXIS_OPTIONS
_RASTER_QTY_OPTIONS = [("AMPLITUDE", "Amplitude"),
                       ("PHASE",     "Phase"),
                       ("REAL",      "Real"),
                       ("IMAGINARY", "Imaginary"),
                       # HRS H2 (2026-10): statistics over the samples
                       # each cell covers (the dimension not displayed).
                       # Raster only -- see data/_raster_stats.py.
                       ("PHASE_RMS", "Phase RMS"),
                       ("COHERENCE", "Coherence"),
                       # HRS H2 (2026-10-07): difference from the mean
                       # of the other samples in the same time window.
                       # Raster only -- see data/_raster_diff.py.
                       ("AMP_VDIFF",  "Amp V Diff"),
                       ("PHASE_DIFF", "Phase Diff"),
                       ("FLAG",      "Flag"),
                       # Part 6 (2026-09): falls through this existing
                       # dropdown with no new UI mechanism -- same
                       # treatment _SCATTER_Y_OPTIONS' own Z_SCORE entry
                       # already got in Slice 1. See MSv2Backend._raster_2d's
                       # own comments for the per-axis-combination
                       # aggregation this quantity uses (max, not mean).
                       ("Z_SCORE",   "Z-Score")]
# Phase RMS / Coherence statistic windows offered in the raster gear tab
# (HRS H2 slice 2).  Values are what goes over the wire and into
# normalize_time_window / normalize_chan_window.
_STAT_TIME_WINDOW_OPTIONS = [("auto", "Auto"), ("off", "Off"),
                             ("scan", "Scan"),
                             ("10", "10 s"), ("30", "30 s"), ("60", "1 min"),
                             ("120", "2 min"), ("300", "5 min"),
                             ("600", "10 min")]
# Refresh the Antenna / Baseline tables' "has data" flags when the Data
# selection changes without a Plot, so Prev / Next skip the right rows.
_ROWS_REFRESH_JS = r"""
if (typeof ctrl === 'undefined' || !ctrl || !ids || !ids['rows']) return;
const _spw_idx = (spw_src && spw_src.selected && spw_src.selected.indices) || [];
const spw_ids = _spw_idx.map(i => spw_src.data['ident'][i]);
ctrl.send(ids['rows'], {
    field: field_sel.value, spw_ids: spw_ids,
    scan: (window.__cvScanCur && window.__cvScanCur.scan != null) ? String(window.__cvScanCur.scan)
          : (scan_inp ? scan_inp.value : ''),
    timerange: time_inp ? time_inp.value : '',
    uvrange: uv_inp ? uv_inp.value : '',
    autocorr: autocorr_rbg ? ['exclude', 'include', 'only'][autocorr_rbg.active] : 'exclude',
}, function (resp) {
    if (!resp || resp.status !== 'ok') return;
    if (resp.bl_has_data && bl_src && bl_src.data['has_data']) {
        bl_src.data['has_data'] = resp.bl_has_data; bl_src.change.emit();
    }
    if (resp.ant_has_data && ant_src && ant_src.data['has_data']) {
        ant_src.data['has_data'] = resp.ant_has_data; ant_src.change.emit();
    }
    // The scans with data, for Scan Prev / Next (scan_iteration.py, #37).
    if ('scan_has_data' in resp) window.__cvScanHas = {names: resp.scan_has_data};
});
"""

# "Time labels" switch (HRS A0): tell Python, then install each panel's
# new state (the tick formatter reads time_labels / x_day0 from it), its
# axis labels, and the ticker spacing (base 60 for UTC: whole seconds,
# minutes, hours).  entries is in _all_panels order, as is the reply.
_TIME_LABELS_JS = r"""
const mode = cb_obj.active === 1 ? 'elapsed' : 'utc';
if (typeof ctrl === 'undefined' || !ctrl || !ids || !ids['time_labels']) return;
ctrl.send(ids['time_labels'], { mode: mode }, function (resp) {
    if (!resp || resp.status !== 'ok' || !resp.panels) return;
    const setBase = (t, utc) => {
        if (!t || t.base === undefined) return;
        if (utc) { t.base = 60; t.mantissas = [1, 2, 5, 10, 15, 20, 30]; }
        else     { t.base = 10; t.mantissas = [1, 2, 5]; }
    };
    for (let i = 0; i < entries.length && i < resp.panels.length; i++) {
        const p = resp.panels[i], e = entries[i];
        if (!p || !e) continue;
        e.state.data = p.state;
        const utc = (p.state['time_labels'] || ['elapsed'])[0] === 'utc';
        for (const a of [...(e.fig.below || []), ...(e.fig.above || [])]) {
            if (!a) continue;
            setBase(a.ticker, utc && p.state['x_is_time'][0]);
            if (p.state['x_is_time'][0]) a.axis_label = p.x_label;
        }
        for (const a of [...(e.fig.left || []), ...(e.fig.right || [])]) {
            if (!a) continue;
            setBase(a.ticker, utc && p.state['y_is_time'][0]);
            if (p.state['y_is_time'][0]) a.axis_label = p.y_label;
        }
    }
});
"""

# Follow an X-axis pan / zoom from one panel to the other on screen while
# both plot the same X (see _build_plot_area).  cb_obj is the Range that
# changed.  A re-entrancy guard keeps the copy from echoing back.
_X_SYNC_JS = r"""
if (window.__cvXSync) return;
const src = entries.find(e => e.fig.x_range === cb_obj);
if (!src || !src.layout.visible) return;
const lab = (src.state.data['x_label'] || [null])[0];
if (lab == null) return;
const a = cb_obj.start, b = cb_obj.end;
if (!(isFinite(a) && isFinite(b))) return;
window.__cvXSync = true;
try {
    for (const e of entries) {
        if (e === src || !e.layout.visible) continue;
        if ((e.state.data['x_label'] || [null])[0] !== lab) continue;
        const r = e.fig.x_range;
        if (r === cb_obj) continue;
        if (r.start !== a || r.end !== b) r.setv({start: a, end: b});
    }
} finally {
    window.__cvXSync = false;
}
"""

# Scatter averaging (HRS H6).  Values go over the wire and into
# normalize_avg_time / normalize_avg_chan.
_SCATTER_AVG_TIME_OPTIONS = [("off", "Off"), ("scan", "Scan"),
                             ("10", "10 s"), ("30", "30 s"), ("60", "1 min"),
                             ("120", "2 min"), ("300", "5 min"),
                             ("600", "10 min")]
_SCATTER_AVG_CHAN_OPTIONS = [("off", "Off"), ("2", "2 ch"), ("4", "4 ch"),
                             ("8", "8 ch"), ("16", "16 ch"), ("32", "32 ch"),
                             ("64", "64 ch"), ("128", "128 ch"),
                             ("256", "256 ch"), ("all", "All")]
_STAT_CHAN_WINDOW_OPTIONS = [("off", "Off"), ("4", "4 ch"), ("8", "8 ch"),
                             ("16", "16 ch"), ("32", "32 ch"),
                             ("64", "64 ch"), ("128", "128 ch"),
                             ("256", "256 ch")]


def _window_value(window) -> str:
    """A normalized window setting as its Select value string."""
    return window if isinstance(window, str) else f"{window:g}"


def _window_options(options, window, unit) -> list:
    """*options*, plus an entry for *window* if it is not among them (a
    constructor-supplied value such as 45 seconds), and "Custom…" last
    (``_custom_window``)."""
    value = _window_value(window)
    out = list(options)
    if not any(v == value for v, _ in options):
        out.append((value, f"{value} {unit}"))
    return out + [(_CUSTOM, "Custom\u2026")]


# "Custom…" in a statistic-window dropdown (pre-preview feedback,
# debug-0003): any value, typed.  The fixed lists cover the usual
# choices; the constructor always took any number, and now the GUI does.
# Choosing Custom… leaves the dropdown on what it was and opens a box
# under it; Enter (or leaving the box) checks the text, adds it to the
# list and selects it.  A value the check refuses is reported as a
# warning and changes nothing.  The parse matches normalize_time_window
# and normalize_chan_window (seconds > 0; whole channels >= 2), with
# units on time for convenience: 45, 45s, 2min, 1.5 h.
_CUSTOM = "custom"
_CUSTOM_WINDOW_JS = r"""
const prev = (inp.tags && inp.tags[0] && inp.tags[0].prev) || 'off';
if (cb_obj === sel) {
    if (sel.value !== 'custom') { inp.tags = [{prev: sel.value}]; return; }
    sel.value = prev;                 // stays on the last real value
    inp.visible = true;
    return;
}
const t = (inp.value || '').trim().toLowerCase();
if (!t) { inp.visible = false; return; }
let value = null, label = null, why = null;
if (unit === 's') {
    const m = /^([0-9]*\.?[0-9]+)\s*(s|sec|secs|seconds?|m|min|mins|minutes?|h|hr|hours?)?$/.exec(t);
    if (!m) why = "a number of seconds, e.g. 45, 45s, 2min or 1.5h";
    else {
        const mult = !m[2] || m[2][0] === 's' ? 1 : (m[2][0] === 'm' ? 60 : 3600);
        const sec = parseFloat(m[1]) * mult;
        if (!(sec > 0)) why = "a time window must be longer than 0 s";
        else { value = String(+sec.toPrecision(6)); label = value + ' s'; }
    }
} else {
    const m = /^([0-9]+)\s*(ch|chan|channels?)?$/.exec(t);
    if (!m) why = "a whole number of channels, e.g. 12";
    else if (parseInt(m[1]) < 2) why = "a channel window needs at least 2 channels";
    else { value = String(parseInt(m[1])); label = value + ' ch'; }
}
if (why) {
    if (notify_div) notify_div.text = '\u26a0 ' + what + ': \'' + inp.value + '\' \u2014 ' + why + marker;
    return;
}
if (notify_div && (notify_div.text || '').indexOf('\u26a0 ' + what + ':') === 0) notify_div.text = '';
if (!sel.options.some(o => (Array.isArray(o) ? o[0] : o) === value)) {
    const opts = sel.options.filter(o => (Array.isArray(o) ? o[0] : o) !== 'custom');
    opts.push([value, label]); opts.push(['custom', 'Custom\u2026']);
    sel.options = opts;
}
sel.value = value;
inp.value = '';
inp.visible = false;
"""


def _normalize_uv_mirror(value) -> bool:
    """``scatter_uv_mirror``: a bool (uvcoverage slice 2)."""
    if isinstance(value, bool):
        return value
    if isinstance(value, int) and value in (0, 1):
        return bool(value)
    raise ValueError(f"scatter_uv_mirror must be True or False, not {value!r}")


_SCATTER_X_OPTIONS  = [("UVDIST",        "UV Distance"),
                       ("UVDIST_LAMBDA", "UV Distance (wavelengths)"),
                       ("TIME",          "Time"),
                       ("FREQUENCY",     "Frequency"),
                       ("CHANNEL",       "Channel"),
                       ("U",             "U"),
                       ("V",             "V"),
                       # uvcoverage (2026-12): U / V in wavelengths, per
                       # channel (see Axis.U_LAMBDA).
                       ("U_LAMBDA",      "U (wavelengths)"),
                       ("V_LAMBDA",      "V (wavelengths)")]
_SCATTER_Y_OPTIONS  = [("AMPLITUDE", "Amplitude"),
                       ("PHASE",     "Phase"),
                       ("REAL",      "Real"),
                       ("IMAGINARY", "Imaginary"),
                       ("U",         "U"),
                       ("V",         "V"),
                       ("U_LAMBDA",  "U (wavelengths)"),
                       ("V_LAMBDA",  "V (wavelengths)"),
                       # HRS H2 slice 3 (2026-10): the statistic of the
                       # window each sample falls in, per baseline; the
                       # x axis decides the window (scatter_stat_spec).
                       ("PHASE_RMS", "Phase RMS"),
                       ("COHERENCE", "Coherence"),
                       # Part 6 Slice 1 (2026-09): falls through this
                       # existing dropdown with no new UI mechanism, per
                       # the design doc §7.6/§7.7 -- the whole point of
                       # AxisType.DERIVED axes being usable everywhere
                       # they already are.
                       ("Z_SCORE",   "Z-Score")]

# Dark-mode CSS applied to all sidebar input widgets via InlineStyleSheet.
# Overrides Bokeh's default light component styles so widgets blend with
# the #1e1e2e sidebar background.
_MORE_BELOW_JS = r"""
(function () {
  function findArea(root) {
    const hit = root.querySelector && root.querySelector('.cv-plot-area');
    if (hit) return hit;
    const all = root.querySelectorAll ? root.querySelectorAll('*') : [];
    for (const el of all) {
      if (el.shadowRoot) { const f = findArea(el.shadowRoot); if (f) return f; }
    }
    return null;
  }
  let area = null, chip = null, chipR = null;
  // "More to the right" (2026-10-14): plots wider than the window
  // (column_width) scroll sideways inside the plot area, and on a Mac the
  // scrollbar stays hidden until used, so the right-hand plot just looked
  // cut off.  Same style, pinned to the area's right edge.
  function ensureChipR() {
    if (chipR) return chipR;
    chipR = document.createElement('div');
    chipR.textContent = 'more to the right \u25B8';
    Object.assign(chipR.style, {
      position: 'fixed', zIndex: 50, padding: '2px 12px', borderRadius: '10px',
      font: '12px system-ui, sans-serif', cursor: 'pointer', display: 'none',
      background: 'rgba(137,180,250,0.92)', color: '#11111b',
      boxShadow: '0 1px 6px rgba(0,0,0,0.45)', transform: 'translateY(-50%)'});
    chipR.title = 'The plots are wider than the window: click to scroll right';
    chipR.addEventListener('click', () => {
      if (area) area.scrollTo({left: area.scrollWidth, behavior: 'smooth'});
    });
    document.body.appendChild(chipR);
    return chipR;
  }
  function ensureChip() {
    if (chip) return chip;
    chip = document.createElement('div');
    chip.textContent = '\u25BE more below \u2014 color bars / info';
    Object.assign(chip.style, {
      position: 'fixed', zIndex: 50, padding: '2px 12px', borderRadius: '10px',
      font: '12px system-ui, sans-serif', cursor: 'pointer', display: 'none',
      background: 'rgba(137,180,250,0.92)', color: '#11111b',
      boxShadow: '0 1px 6px rgba(0,0,0,0.45)', transform: 'translateX(-50%)'});
    chip.title = 'The plot area scrolls: click to show what is below';
    chip.addEventListener('click', () => {
      if (area) area.scrollTo({top: area.scrollHeight, behavior: 'smooth'});
    });
    document.body.appendChild(chip);
    return chip;
  }
  function update() {
    if (!area || !area.isConnected) {
      area = findArea(document);
      if (area) area.addEventListener('scroll', update, {passive: true});
    }
    if (!area) return;
    const c = ensureChip();
    const hidden = area.scrollHeight - area.clientHeight - area.scrollTop;
    const r = area.getBoundingClientRect();
    if (hidden > 8 && r.height > 0) {
      c.style.left = (r.left + r.width / 2) + 'px';
      c.style.top = (r.bottom - 26) + 'px';
      c.style.display = 'block';
    } else {
      c.style.display = 'none';
    }
    const cr = ensureChipR();
    const hiddenR = area.scrollWidth - area.clientWidth - area.scrollLeft;
    if (hiddenR > 8 && r.width > 0) {
      cr.style.left = '';
      cr.style.right = (window.innerWidth - (r.left + area.clientWidth) + 8) + 'px';
      cr.style.top = (r.top + Math.min(r.height, area.clientHeight) / 2) + 'px';
      cr.style.display = 'block';
    } else {
      cr.style.display = 'none';
    }
  }
  window.addEventListener('resize', update);
  setInterval(update, 700);   // content (color bars, info items) changes size
})();
"""


def _grid_sizes(sizes, nrows, ncols) -> dict:
    """``row_heights`` / ``col_widths`` for ``export_png`` from the
    on-screen ``(w, h)`` of each panel in reading order; ``{}`` when they
    are all the same or unknown (the cell size then serves)."""
    if not sizes or any(s is None for s in sizes) or len(sizes) < nrows * ncols:
        return {}
    rows = [sizes[r * ncols][1] for r in range(nrows)]
    cols = [sizes[c][0] for c in range(ncols)]
    if len(set(rows)) == 1 and len(set(cols)) == 1:
        return {}
    return {"row_heights": rows, "col_widths": cols}


_ROW_HEIGHT_JS = r"""
// The Row height menu: its value is "default", "fit", a number of pixels,
// or "rows:250,400" (one per row, from row_height=[...]).
let rh = null;
const v = String(cb_obj.value || 'default');
if (v === 'fit') rh = 'fit';
else if (v.indexOf('rows:') === 0) rh = v.slice(5).split(',').map(Number);
else if (v !== 'default') rh = Number(v);
let sp = {};
try { sp = JSON.parse(size_src.data['spec'][0]) || {}; } catch (e) {}
sp.row_height = rh;
size_src.data = {spec: [JSON.stringify(sp)]};
if (window.__cvApplySizes) window.__cvApplySizes();
"""


# The Bokeh logo (Bokeh's own 20 px toolbar logo, from bokeh.min.js) for
# the "built with Bokeh" mark at the right end of the status line.  The
# plots' toolbars no longer show it (#57: users clicked it and were taken
# off to bokeh.org); visplot still says what it is built with, out of the
# way of the controls (Darrell, 2026-12-11).
_BOKEH_LOGO_PNG = "data:image/png;base64,iVBORw0KGgoAAAANSUhEUgAAABQAAAAUCAYAAACNiR0NAAAABHNCSVQICAgIfAhkiAAAAAlwSFlzAAALEgAACxIB0t1+/AAAABx0RVh0U29mdHdhcmUAQWRvYmUgRmlyZXdvcmtzIENTNui8sowAAAOkSURBVDiNjZRtaJVlGMd/1/08zzln5zjP1LWcU9N0NkN8m2CYjpgQYQXqSs0I84OLIC0hkEKoPtiH3gmKoiJDU7QpLgoLjLIQCpEsNJ1vqUOdO7ppbuec5+V+rj4ctwzd8IIbbi6u+8f1539dt3A78eXC7QizUF7gyV1fD1Yqg4JWz84yffhm0qkFqBogB9rM8tZdtwVsPUhWhGcFJngGeWrPzHm5oaMmkfEg1usvLFyc8jLRqDOMru7AyC8saQr7GG7f5fvDeH7Ej8CM66nIF+8yngt6HWaKh7k49Soy9nXurCi1o3qUbS3zWfrYeQDTB/Qj6kX6Ybhw4B+bOYoLKCC9H3Nu/leUTZ1JdRWkkn2ldcCamzrcf47KKXdAJllSlxAOkRgyHsGC/zRday5Qld9DyoM4/q/rUoy/CXh3jzOu3bHUVZeU+DEn8FInkPBFlu3+nW3Nw0mk6vCDiWg8CeJaxEwuHS3+z5RgY+YBR6V1Z1nxSOfoaPa4LASWxxdNp+VWTk7+4vzaou8v8PN+xo+KY2xsw6une2frhw05CTYOmQvsEhjhWjn0bmXPjpE1+kplmmkP3suftwTubK9Vq22qKmrBhpY4jvd5afdRA3wGjFAgcnTK2s4hY0/GPNIb0nErGMCRxWOOX64Z8RAC4oCXdklmEvcL8o0BfkNK4lUg9HTl+oPlQxdNo3Mg4Nv175e/1LDGzZen30MEjRUtmXSfiTVu1kK8W4txyV6BMKlbgk3lMwYCiusNy9fVfvvwMxv8Ynl6vxoByANLTWplvuj/nF9m2+PDtt1eiHPBr1oIfhCChQMBw6Aw0UulqTKZdfVvfG7VcfIqLG9bcldL/+pdWTLxLUy8Qq38heUIjh4XlzZxzQm19lLFlr8vdQ97rjZVOLf8nclzckbcD4wxXMidpX30sFd37Fv/GtwwhzhxGVAprjbg0gCAEeIgwCZyTV2Z1REEW8O4py0wsjeloKoMr6iCY6dP92H6Vw/oTyICIthibxjm/DfN9lVz8IqtqKYLUXfoKVMVQVVJOElGjrnnUt9T9wbgp8AyYKaGlqingHZU/uG2NTZSVqwHQTWkx9hxjkpWDaCg6Ckj5qebgBVbT3V3NNXMSiWSDdGV3hrtzla7J+duwPOToIg42ChPQOQjspnSlp1V+Gjdged7+8UN5CRAV7a5EdFNwCjEaBR27b3W890TE7g24NAP/mMDXRWrGoFPQI9ls/MWO2dWFAar/xcOIImbbpA3zgAAAABJRU5ErkJggg=="
_BOKEH_URL = "https://bokeh.org"

_SIZES_JS = r"""
// Panel sizes (2026-10-13): row_height / column_width, see panel_sizes.py.
// Installed once at page load; the Layout buttons, the presets and the
// Row height control call window.__cvApplySizes() instead of setting
// fixed sizes, so a size the user chose survives a layout switch.
// size_src.data.spec[0] is JSON {row_height, column_width}: null (the
// layout's default), "fit", a number, or a list (one per row / column).
(function () {
  const ROW_DEFAULT = [550, 550, 280];        // by layout_rbg.active
  const FIT_MIN = __FIT_MIN__;
  // Every figure is laid out in both containers, so a model has two
  // views; the one on screen is the one with a size.
  function views(m) {
    const ix = (window.Bokeh && Bokeh.index) || null;
    if (!m || !ix) return [];
    let out = [];
    try { if (typeof ix.find_by_id === 'function') out = Array.from(ix.find_by_id(m.id)); } catch (e) {}
    if (!out.length) try { if (typeof ix.find === 'function') out = Array.from(ix.find(m)); } catch (e) {}
    if (!out.length) try { const v = ix.find_one_by_id(m.id); if (v) out = [v]; } catch (e) {}
    return out;
  }
  function rectH(m) {
    for (const v of views(m)) {
      if (!v || !v.el || !v.el.isConnected) continue;
      const r = v.el.getBoundingClientRect();
      if (r.height > 0) return r.height;
    }
    return null;
  }
  function findArea(root) {
    const hit = root.querySelector && root.querySelector('.cv-plot-area');
    if (hit) return hit;
    const all = root.querySelectorAll ? root.querySelectorAll('*') : [];
    for (const el of all) {
      if (el.shadowRoot) { const f = findArea(el.shadowRoot); if (f) return f; }
    }
    return null;
  }
  let area = null;
  function spec() {
    try { return JSON.parse(size_src.data['spec'][0]) || {}; } catch (e) { return {}; }
  }
  function per(v, i) { return Array.isArray(v) ? v[Math.min(i, v.length - 1)] : v; }
  // Figures in screen position p (0, 1): both kinds, so a later kind
  // switch finds the size already set (a hidden figure does not redraw).
  function posFigs(p) {
    const order = display_order_source.data['order'][0];
    const s = slots[order[p]];
    return [s.raster_fig, s.scatter_fig];
  }
  // "fit": the plot area's visible height, less what is not a figure
  // (each panel's readouts and color bars), shared by the rows; never
  // below FIT_MIN.  Measured per panel (its block less its figure): the
  // containers stretch with the window, so their height says nothing
  // about their contents.
  function shownPair(p) {
    const order = display_order_source.data['order'][0];
    const s = slots[order[p]];
    return s.raster_layout.visible ? [s.raster_layout, s.raster_fig]
                                   : [s.scatter_layout, s.scatter_fig];
  }
  function chromeOf(p) {
    const pr = shownPair(p);
    const lh = rectH(pr[0]), fh = rectH(pr[1]);
    return (lh == null || fh == null) ? null : Math.max(0, lh - fh);
  }
  function fitHeight(lay) {
    if (!area || !area.isConnected) area = findArea(document);
    if (!area) return null;
    const c0 = chromeOf(0);
    if (c0 == null) return null;
    let chrome = c0;
    if (lay === 1 || lay === 2) {
      const c1 = chromeOf(1);
      if (c1 == null) return null;
      chrome = (lay === 2) ? c0 + c1 : Math.max(c0, c1);
    }
    const nrows = (lay === 2) ? 2 : 1;
    const h = Math.floor((area.clientHeight - chrome - 8 * nrows) / nrows);
    // For diagnosis from the browser console.
    window.__cvFitInfo = {area: area.clientHeight, chrome: chrome, rows: nrows, height: h};
    return Math.max(FIT_MIN, h);
  }
  function setH(fig, h) { if (h && Math.abs((fig.height || 0) - h) > 3) fig.height = h; }
  function apply() {
    const lay = layout_rbg.active;            // 0 one, 1 side, 2 over, 3 grid
    if (lay === 3) return;                    // the grid sizes its own cells
    const sp = spec();
    const rh = (sp.row_height == null) ? ROW_DEFAULT[lay] : sp.row_height;
    const cw = sp.column_width;
    let fit = null;
    for (let p = 0; p < 2; p++) {
      if (lay === 0 && p === 1) break;
      let h = per(rh, (lay === 2) ? p : 0);
      if (h === 'fit') { if (fit == null) fit = fitHeight(lay); h = fit || ROW_DEFAULT[lay]; }
      const w = (cw == null || cw === 'fit') ? null : per(cw, (lay === 1) ? p : 0);
      for (const f of posFigs(p)) {
        setH(f, h);
        if (w) f.width = w;
      }
      // the panel's gear column as tall as its plot (it scrolls)
      const g = slots[display_order_source.data['order'][0][p]].gear;
      if (g && h && Math.abs((g.height || 0) - h) > 3) g.height = h;
    }
    // A fit computed before the layout settled is redone shortly.
    if (JSON.stringify(rh).indexOf('fit') >= 0) {
      clearTimeout(window.__cvFitTimer);
      window.__cvFitTimer = setTimeout(refit, 250);
    }
  }
  function refit() {
    const sp = spec();
    if (JSON.stringify(sp.row_height == null ? null : sp.row_height).indexOf('fit') < 0) return;
    apply();
  }
  window.__cvApplySizes = apply;
  window.__cvSizeSpec = spec;
  window.__cvLayoutName = function () { return ['one', 'side', 'over', 'grid'][layout_rbg.active]; };
  window.addEventListener('resize', function () {
    clearTimeout(window.__cvFitTimer);
    window.__cvFitTimer = setTimeout(refit, 200);
  });
  // Readouts and color bars change height after a Plot; follow them.
  setInterval(refit, 1000);
  setTimeout(apply, 300);
})();
"""


_DARK_WIDGET_CSS = """
:host { --bokeh-base-font: system-ui, sans-serif; }
/* Plain text in a Div that carries this sheet (notes such as "Changes
   apply when you press Plot", "None ticked = all antennas").  Without
   a rule it stays the browser default -- black on the dark sidebar
   (2026-10-06).  The light sheet sets its own. */
.bk-clearfix { color: #a6adc8; }
.bk-input {
    background:   #313244 !important;
    color:        #cdd6f4 !important;
    border-color: #45475a !important;
}
select.bk-input option {
    background: #313244;
    color:      #cdd6f4;
}
.bk-input-group label,
.bk-label,
label {
    color: #cdd6f4 !important;
}
.bk-btn {
    background: #313244 !important;
    color:      #cdd6f4 !important;
    border-color: #45475a !important;
}
.bk-btn:hover {
    background: #45475a !important;
}
/* The blanket .bk-btn rule above is !important, so it also flattened the
   selected button of every RadioButtonGroup (Raster/Scatter, colorize
   mode, ...) to the same color as its unselected neighbours -- no way to
   tell which mode was active.  More specific, so it wins. */
.bk-btn.bk-active, .bk-btn.bk-active:hover {
    background:   #89b4fa !important;
    color:        #1e1e2e !important;
    border-color: #89b4fa !important;
    font-weight:  600;
}
"""

# Light-mode counterpart -- previously existed ONLY as inline JS text
# inside the dark_btn toggle's CustomJS code (never promoted to a
# Python constant the way _DARK_WIDGET_CSS was), the exact kind of
# duplication that let _LIGHT_TABS_CSS go missing entirely for a while
# (see that constant's own history). Values match what was already
# working in the inline JS version; only the formatting changed, to
# match _DARK_WIDGET_CSS's style.
_LIGHT_WIDGET_CSS = """
:host { }
.bk-clearfix { color: #444444; }
.bk-input {
    background:   #ffffff !important;
    color:        #222222 !important;
    border-color: #aaa !important;
}
select.bk-input option {
    background: #fff;
    color:      #222;
}
.bk-input-group label,
.bk-label,
label {
    color: #222222 !important;
}
.bk-btn {
    background: #f0f0f0 !important;
    color:      #222 !important;
    border-color: #aaa !important;
}
.bk-btn.bk-active, .bk-btn.bk-active:hover {
    background:   #2563eb !important;
    color:        #ffffff !important;
    border-color: #2563eb !important;
    font-weight:  600;
}
"""

# Compact Prev/Next iteration buttons (I-1, Phase 2.5 — sidebar redesign).
# Theme-*independent* on purpose, and deliberately a SEPARATE stylesheet
# from _DARK_WIDGET_CSS/_LIGHT_WIDGET_CSS rather than folded into them.
# The restyle callback's generic widgets loop does
# `w.stylesheets[0].css = widget_css` — it overwrites index 0 wholesale
# with whichever of the two constants above applies, on every toggle.
# Sizing rules living inside that same constant would therefore need
# duplicating into both _DARK_WIDGET_CSS and _LIGHT_WIDGET_CSS to
# survive a toggle at all — this way, sizing lives once, attached at
# stylesheets[1] (see _field_prev_btn / _spw_prev_btn's construction in
# _build_sidebar()), a slot the widgets loop never touches, while
# stylesheets[0] still gets the normal dark/light color swap like every
# other themed sidebar widget. Same two-stylesheet shape as
# self._spw_table's [dark, table_css_dark] — that pairing exists for a
# different reason (SlickGrid needs its own sheet) but the mechanism is
# identical: index 0 is the generically-swapped one, index 1 is not.
_ICON_BTN_CSS = """
.bk-btn {
    padding:    0     !important;
    min-width:  22px  !important;
    min-height: 22px  !important;
    font-size:  11px  !important;
    line-height: 20px !important;
}
.bk-btn:disabled {
    opacity: 0.35     !important;
    cursor: not-allowed !important;
}
"""

# ---------------------------------------------------------------------------
# Stage 1c: gear tool icon + Tabs dark styling (added 2026-07-31)
# ---------------------------------------------------------------------------
#
# Hand-authored generic gear/cog glyph (circle hub + eight rotated tooth
# rectangles) rather than a path borrowed from any icon library, so there's
# no third-party icon licensing question. Rendered at a small fixed size —
# fine detail is unnecessary since it only needs to read as "settings" in a
# toolbar button.
_GEAR_ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
<g fill="#cdd6f4">
{teeth}
<circle cx="12" cy="12" r="7" />
</g>
<circle cx="12" cy="12" r="3" fill="#1e1e2e" />
</svg>""".format(teeth="\n".join(
    f'<rect x="10.5" y="0.5" width="3" height="5" '
    f'transform="rotate({angle} 12 12)" />'
    for angle in range(0, 360, 45)
))

_GEAR_ICON_DATA_URI = (
    "data:image/svg+xml;base64,"
    + base64.b64encode(_GEAR_ICON_SVG.encode("utf-8")).decode("ascii")
)

# "Describe this plot" toolbar action (HRS A3): a page with lines of text.
_SUMMARY_ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" width="24" height="24"
 viewBox="0 0 24 24" fill="none" stroke="#89b4fa" stroke-width="2"
 stroke-linecap="round" stroke-linejoin="round">
<path d="M6 2h9l5 5v15H6z" fill="#89b4fa" fill-opacity="0.15"/>
<path d="M15 2v5h5"/><line x1="9" y1="12" x2="17" y2="12"/>
<line x1="9" y1="15.5" x2="17" y2="15.5"/><line x1="9" y1="19" x2="14" y2="19"/>
</svg>"""
_SUMMARY_ICON_DATA_URI = (
    "data:image/svg+xml;base64,"
    + base64.b64encode(_SUMMARY_ICON_SVG.encode("utf-8")).decode("ascii")
)

# Opens the tab inside the click (pop-up blockers allow window.open only
# from the gesture itself), asks Python for the page, fills the tab.
_SUMMARY_JS = r"""
// Every figure is laid out in both the Side by Side and the Over / Under
// containers, so each toolbar tool has two views, and one click runs a
// CustomAction's callback once per view.  The second run here opened a
// second tab -- which the browser blocks, having spent the click on the
// first (seen as "Pop-ups blocked: about:blank" twice, 2026-10-11).
const now = performance.now();
if (cb_obj.__cvLastRun != null && now - cb_obj.__cvLastRun < 1000) return;
cb_obj.__cvLastRun = now;
let w = null;
try { w = window.open("", "_blank"); } catch (e) { console.warn("[visplot] window.open failed", e); }
if (w) w.document.write("<html><body style='font-family:sans-serif'>" +
                        "<p>Building plot summary…</p></body></html>");
const xr = fig.x_range, yr = fig.y_range;
ctrl.send(ids['summary'], {slot: slot_id,
                           viewport: [xr.start, xr.end, yr.start, yr.end],
                           // What is on screen now, which a Layout click
                           // or the Row height control may have changed
                           // since the last Plot (2026-10-13).
                           layout: (window.__cvLayoutName ? window.__cvLayoutName() : null),
                           sizes: window.__cvSizeSpec ? window.__cvSizeSpec() : null},
    function (resp) {
        if (!resp || resp.html == null) {
            const m = (resp && resp.message) || 'no summary';
            if (w && !w.closed) { w.document.open(); w.document.write('<p>' + m + '</p>'); w.document.close(); }
            return;
        }
        if (w && !w.closed) { w.document.open(); w.document.write(resp.html); w.document.close(); }
        else if (notify_div) { notify_div.text = "⚠ Pop-up blocked: allow pop-ups to see the plot summary."; }
    });
"""


# The app's warning red (#f38ba8): the raster axis-conflict warning and the
# colorize warning use it.  Named for its first use, the title of a panel
# whose gear tab was open (2026-07-31 to issue #50, 2026-12-07); kept as the
# one name for that red (test_colorize_by_axis_part5d_legend_status).
_EDIT_TITLE_COLOR = "#f38ba8"

# Bokeh's Tabs widget uses its own shadow-DOM CSS classes (not the
# .bk-input/.bk-btn ones _DARK_WIDGET_CSS targets), so it needs its own
# dark-theme rule set. Not yet visually verified against a live render —
# flagged for a look once this is tested against the real UI, same as
# everything else here.
_DARK_TABS_CSS = """
:host { --bokeh-base-font: system-ui, sans-serif; }
.bk-header {
    background:   #181825 !important;
    border-color: #45475a !important;
}
.bk-tab {
    color:      #a6adc8 !important;
    background: transparent !important;
}
.bk-tab.bk-active {
    color:        #cdd6f4 !important;
    border-color: #89b4fa !important;
}
.bk-tab:hover {
    color: #cdd6f4 !important;
}
"""

# Light-mode counterpart -- previously didn't exist at all, so the
# dark/light toggle had nothing to swap _gear_tabs' stylesheet to and
# the gear tab strip (e.g. "Panel A") stayed dark regardless of mode.
# Colors chosen to match the existing light widget CSS in the dark_btn
# toggle JS (#222222 text, #aaa/#ccc borders, light backgrounds) for
# consistency with the rest of the light theme.
_LIGHT_TABS_CSS = """
:host { }
.bk-header {
    background:   #f0f0f0 !important;
    border-color: #cccccc !important;
}
.bk-tab {
    color:      #555555 !important;
    background: transparent !important;
}
.bk-tab.bk-active {
    color:        #222222 !important;
    border-color: #4a90d9 !important;
}
.bk-tab:hover {
    color: #222222 !important;
}
"""


# ---------------------------------------------------------------------------
# MSSelection string parsers (preview-grade — full parser in Phase 2)
# ---------------------------------------------------------------------------

def _parse_spw_string(spw_str: str, meta: ObservationMetadata) -> list:
    """Resolve an ``spw=`` string to the identities the backend uses.

    Returns whatever ``_partition_spw_ident`` reports -- a numeric id
    where the store provides one, otherwise the spectral window *name*
    -- because that is what ``_spw_selected`` compares against.

    An earlier version kept only ``tok.isdigit()`` tokens and returned
    ints.  On an xarray-ms store, where windows are identified by name,
    that produced a list matching nothing, and SPW filtering became a
    silent no-op (see the handoff).

    Each token is matched, in order:

    1. exactly against a window's identity, stringified;
    2. exactly against its ``name``;
    3. as a case-insensitive substring of its name -- so
       ``spw='SW-01'`` picks ``ALMA_RB_07#BB_2#SW-01#FULL_RES`` without
       requiring the full ASDM name to be typed.  **Skipped for
       purely-numeric tokens**, which would otherwise match by
       coincidence (``"0"`` occurs in ``ALMA_RB_07#...``);
    4. for a purely numeric token only, against the *ordinal position*
       in ``meta.spws``.

    Step 4 is a deliberate last resort and is logged.  ``spw='0'`` is
    what a user reaching for CASA habits will type, and refusing it
    outright would be unhelpful -- but a position is **not** a CASA
    ``spw`` id, and on a store that reports names there is no way to
    recover the real one.  Saying so is better than either silently
    selecting the wrong window or silently selecting none.

    An unmatched token is logged and skipped.  Returning everything on a
    token that matched nothing would show *more* data than asked for
    without saying so.
    """
    all_ids = [s.spw_id for s in meta.spws]
    if not spw_str or spw_str.strip() == "":
        return all_ids

    result: list = []
    for tok in (t.strip() for t in spw_str.split(",")):
        if not tok:
            continue
        hit = None
        for s in meta.spws:
            if str(s.spw_id) == tok or (s.name and s.name == tok):
                hit = s.spw_id
                break
        if hit is None and not tok.isdigit():
            # Substring matching is skipped for purely-numeric tokens.
            # "0" occurs inside "ALMA_RB_07#BB_2#SW-01#FULL_RES", so a
            # bare digit would match a name by coincidence and silently
            # preempt the positional branch below -- picking a window the
            # user did not mean, with no warning, because the match
            # "succeeded".
            low = tok.lower()
            for s in meta.spws:
                if s.name and low in s.name.lower():
                    hit = s.spw_id
                    break
        if hit is None and tok.isdigit():
            pos = int(tok)
            if 0 <= pos < len(all_ids):
                hit = all_ids[pos]
                log.warning(
                    "spw=%r matched no spectral window id or name; using "
                    "position %d (%r).  This store does not expose CASA "
                    "spw numbers, so a positional match is a guess -- "
                    "name the window to be certain.", tok, pos, hit,
                )
        if hit is None:
            log.warning("spw=%r matched no spectral window; ignoring it "
                        "(available: %s)", tok,
                        ", ".join(str(s.spw_id) for s in meta.spws) or "none")
            continue
        if hit not in result:
            result.append(hit)

    return result or all_ids


def _parse_correlation_string(corr_str: str,
                               meta: ObservationMetadata) -> list[str]:
    if not corr_str or corr_str.strip() == "":
        if meta.spws:
            return list(meta.spws[0].polarizations)
        return ["XX", "YY"]
    return [c.strip().upper() for c in corr_str.split(",") if c.strip()]


_ANTENNA_AXES = ("ANTENNA1", "ANTENNA2")


def raster_axes_problem(y, x) -> Optional[str]:
    """Why raster axes *y* / *x* (``Axis`` names) cannot be drawn, or
    ``None``.  Checked in the browser (``_RASTER_AXES_RULE_JS``, the same
    rules) before Plot sends anything, and again here before any data are
    read, so a bad pair never reaches the backend or a remote kernel."""
    y = getattr(y, "name", y)
    x = getattr(x, "name", x)
    if y == x:
        return f"Raster Y and X axes must be different (both set to {y})."
    if (y in _ANTENNA_AXES) != (x in _ANTENNA_AXES):
        return ("Antenna 1 goes with Antenna 2: together they make the "
                "antenna \u00d7 antenna matrix. Pair Time, Channel or "
                "Baseline with each other.")
    return None


# The browser side of raster_axes_problem (kept word for word the same).
_RASTER_AXES_RULE_JS = """
function rasterAxesProblem(y, x) {
    if (y === x) return 'Raster Y and X axes must be different (both set to ' + y + ').';
    const a = (v) => v === 'ANTENNA1' || v === 'ANTENNA2';
    if (a(y) !== a(x)) return 'Antenna 1 goes with Antenna 2: together they make the ' +
        'antenna \u00d7 antenna matrix. Pair Time, Channel or Baseline with each other.';
    return null;
}
"""


def _normalize_raster_corr(value) -> str:
    """A raster panel's correlation choice (2026-10-18): ``"auto"`` (the
    first ticked correlation, as before), ``"parallel"`` (the mean of the
    two parallel hands, (XX+YY)/2 or (RR+LL)/2), or a product label."""
    if value is None or str(value).strip() == "" or str(value).strip().lower() == "auto":
        return "auto"
    v = str(value).strip()
    if v.lower() in ("parallel", "parallel hands", "i", "stokes i"):
        return "parallel"
    return v.upper()


def _raster_polarization(choice: str, pols) -> str:
    """The ``polarization`` a raster with correlation *choice* queries,
    given the ticked correlations *pols*."""
    from .data.reader import PARALLEL_HANDS
    if choice == "parallel":
        return PARALLEL_HANDS
    if choice and choice != "auto":
        return choice
    return pols[0]


def _data_correlations(meta) -> list:
    out = []
    for sp in getattr(meta, "spws", ()) or ():
        for p in getattr(sp, "polarizations", ()) or ():
            if str(p) not in out:
                out.append(str(p))
    return out


# --------------------------------------------------------------------------
# A notebook cell run again (notebook_state_design.md, case C)
# --------------------------------------------------------------------------

def _plain(value):
    """``value`` as JSON can hold it, for comparing two calls: numbers,
    strings, None and lists/dicts of them as they are; anything else (a
    callable, a backend object) as ``<TypeName>``, so that two calls with
    such an argument compare equal however its repr differs."""
    if value is None or isinstance(value, (bool, int, float, str)):
        return value
    if isinstance(value, (list, tuple)):
        return [_plain(v) for v in value]
    if isinstance(value, dict):
        return {str(k): _plain(v) for k, v in value.items()}
    return f"<{type(value).__name__}>"


#: the DocumentReady callbacks plotters in their own tab added to curdoc()
#: (VisibilityPlotter._on_document_ready)
_TAB_DOCUMENT_READY: list = []


def _forget_earlier_tab_scripts() -> None:
    """Take the load-time scripts an earlier plotter in its own tab added
    off ``curdoc()``.  Its page is written already (``show()``), so it keeps
    them; a later page must not run them (issue #49)."""
    if not _TAB_DOCUMENT_READY:
        return
    try:
        from bokeh.io import curdoc
        earlier = {id(cb) for cb in _TAB_DOCUMENT_READY}
        cbs = curdoc().callbacks.js_event_callbacks.get("document_ready")
        if cbs:
            cbs[:] = [cb for cb in cbs if id(cb) not in earlier]
    except Exception:                                   # noqa: BLE001
        log.debug("earlier tab scripts not removed", exc_info=True)
    _TAB_DOCUMENT_READY.clear()


def _call_signature(arguments: dict) -> dict:
    """A VisibilityPlotter call's arguments (its ``locals()`` on entry),
    comparable across kernels."""
    return {k: _plain(v) for k, v in sorted(arguments.items())
            if k not in ("self", "__class__")}


def _ms_fingerprint(path, meta) -> dict:
    """What identifies the data a saved view was of: the MS's path and its
    fields, spectral windows (with channel counts) and antennas -- not its
    modification time, which committing flags changes."""
    import os
    def names(items, attr):
        return [str(getattr(x, attr, x)) for x in (items or ())]
    return {
        "path": os.path.realpath(str(path)) if path else None,
        "fields": names(getattr(meta, "fields", ()), "name"),
        "spws": [[str(getattr(s, "spw_id", "")), int(getattr(s, "n_channels", 0) or 0)]
                 for s in (getattr(meta, "spws", ()) or ())],
        "antennas": names(getattr(meta, "antennas", ()), "name"),
    }


# The outputs the cell had when last saved: shared with iclean (2026-12-06),
# called through this name (the tests patch it here).
_saved_cell_outputs = _companion.saved_cell_outputs


def _parse_field_names(field_str: str,
                       meta: ObservationMetadata) -> Optional[list]:
    """Field names a ``field=`` string selects, or ``None`` for all.

    CASA syntax (``selection_text.parse_field_text``, 2026-10-18): names,
    FIELD_IDs, ``a~b``, ``>n`` / ``<n``, globs, ``!`` to exclude, separated
    by commas.  Ids are the real FIELD_IDs (``meta.fields[i].field_id``),
    not positions -- non-contiguous ids are common after a split, and a
    positional lookup once resolved ``field='2'`` to the wrong source.
    Raises ``SelectionTextError`` for text that matches no field (until
    2026-10-18 anything but one name or id was taken as a literal name,
    matched nothing, and the plot said "no unflagged data").
    """
    return parse_field_text(field_str,
                            [(getattr(f, "field_id", None), f.name) for f in meta.fields])


def _parse_field_string(field_str: str,
                         meta: ObservationMetadata) -> Optional[str]:
    """The one field a ``field=`` string selects, else ``None``.

    For what needs a single field (the Field ◀ ▶ position, the Field
    menu's current entry); ``None`` also for empty, several fields, or
    text that does not parse -- it never raises.
    """
    try:
        names = _parse_field_names(field_str, meta)
    except SelectionTextError:
        return None
    return names[0] if names and len(names) == 1 else None


def _parse_antenna_string(antenna_str: str,
                          meta: ObservationMetadata) -> Optional[list]:
    """Resolve an ``antenna=`` string to a list of antenna names for
    ``SelectionSpec.antenna_names`` -- ``None`` means "all antennas",
    matching every other parser's own convention here.

    Preview-grade, matching ``_parse_spw_string``/``_parse_field_string``'s
    own scope note (module docstring) -- supports what antenna ITERATION
    (this parser's actual purpose -- see ``_antenna_iteration_position``,
    which only ever needs to name a single antenna) and a same-shaped
    manual multi-antenna pick both need: a comma-separated list of
    tokens, each matched against a numeric ``antenna_id`` or an exact
    ``name`` (mirroring ``_parse_spw_string``'s combined id-or-name
    check), and a leading ``!`` on a token to exclude rather than
    include it.

    Deliberately does NOT support the ``&``-joined specific-baseline-pair
    form (e.g. ``DA41&DV01``) -- that selects an exact (ant1, ant2)
    ORDERED pair via ``SelectionSpec.baselines`` instead, a materially
    different selection from "this antenna's own baselines against
    everyone" (confirmed directly against ``MSv2Backend._apply_selection``:
    ``baselines`` matches an exact ordered pair, ``antenna_names`` matches
    ANY baseline touching a named antenna via ``isin(ant1) | isin(ant2)``
    -- the latter is what iteration needs, the former is not). Left for a
    later pass if the free-text filter itself ever needs it beyond what
    iteration requires.

    Exclusion (``!DA42``) resolves to its positive complement here (every
    OTHER antenna's name) rather than being passed through as a negative
    form, since ``SelectionSpec.antenna_names`` itself has no "exclude"
    mode -- inclusion only (see that field's own docstring). Mixing an
    inclusion and an exclusion token in the same string is not
    meaningful (whichever kind is applied second would just undo part of
    the other), so a string containing both uses only the exclusions --
    logged, matching this file's existing "ambiguous/unmatched input is
    logged, not raised" convention.

    An unmatched token is logged and skipped, the same as
    ``_parse_spw_string``; if EVERY token in the string fails to match,
    the whole string falls back to ``None`` ("all") rather than an empty,
    zero-baseline selection -- mirroring that function's own
    ``result or all_ids`` fallback for the same reason (a string that
    matched nothing should not silently plot nothing).
    """
    if not antenna_str or antenna_str.strip() == "":
        return None

    includes: list = []
    excludes: list = []
    # ';' as well as ',' (CASA separates baseline specifications with
    # ';').  A token containing '&' names a baseline, not an antenna: it
    # belongs to antenna_baseline_select.parse_baseline_string (2026-10)
    # and is skipped here without the "matched no antenna" warning.
    for tok in _abs.split_antenna_tokens(antenna_str):
        if "&" in tok:
            continue
        negate = tok.startswith("!")
        bare = tok[1:].strip() if negate else tok
        if not bare:
            continue
        hit = None
        for a in meta.antennas:
            if str(a.antenna_id) == bare or a.name == bare:
                hit = a.name
                break
        if hit is None:
            log.warning(
                "antenna=%r matched no antenna id or name; ignoring it "
                "(available: %s)", tok,
                ", ".join(a.name for a in meta.antennas) or "none",
            )
            continue
        (excludes if negate else includes).append(hit)

    if excludes:
        if includes:
            log.warning(
                "antenna=%r mixes inclusion and exclusion tokens; using "
                "only the exclusions", antenna_str,
            )
        excl_set = set(excludes)
        result = [a.name for a in meta.antennas if a.name not in excl_set]
        return result or None
    return includes or None


def _antenna_iteration_position(antenna_str: str,
                                meta: ObservationMetadata) -> Optional[tuple]:
    """1-based ``(position, count)`` of the antenna ``antenna_str``
    resolves to within ``meta.antennas``, or ``None`` when it doesn't
    name exactly one antenna.

    Mirrors ``_field_iteration_position`` exactly (see that function's
    own docstring for the general shape: a pure lookup of *where the
    current selection already is*, not a stepper). ``meta.antennas`` is
    the same stable, antenna_id-ordered tuple Prev/Next will step
    through client-side -- NOT the alphabetically-``sorted()`` name list
    used elsewhere in this file only for the hint text's display order
    (``ant_names`` in the Antenna field's tooltip); iteration order
    follows the dataset's own antenna ordering, matching how Field/SPW
    iterate ``meta.fields``/``meta.spws`` in their own natural order
    rather than a re-sorted one.

    A manual multi-antenna pick (``antenna_names`` resolving to more
    than one name) correctly reports no position here, the same way
    SPW's own multi-select does -- only a single-antenna selection
    (typically reached via Prev/Next, or a one-name manual pick) has a
    position to report at all.
    """
    names = _parse_antenna_string(antenna_str, meta)
    if names is None or len(names) != 1:
        return None
    ordered = [a.name for a in meta.antennas]
    if names[0] not in ordered:
        return None
    return ordered.index(names[0]) + 1, len(ordered)


# ---------------------------------------------------------------------------
# Iteration position helpers (I-1, Phase 2.5)
# ---------------------------------------------------------------------------
#
# Pure lookups, not stepping -- ``iteration_step.step_index`` computes
# *where Prev/Next should go next*; these compute *where the current
# selection already is*, for the status bar's "Field 3/7: 0637-752" /
# "SPW 2/4: 1" readout (visplot_duo_iteration_kickoff.md §1). Reusable
# regardless of whether the current position was reached via Prev/Next or
# a manual Select/DataTable pick -- no separate "was this an iteration
# step" state needs to be tracked anywhere.

def _field_iteration_position(field_str: str,
                              meta: ObservationMetadata) -> Optional[tuple]:
    """1-based ``(position, count)`` of the field ``field_str`` resolves
    to within ``meta.fields``, or ``None`` when nothing resolves to
    exactly one field.

    ``meta.fields`` is the same stable ordered tuple Prev/Next steps
    through client-side (see ``iteration_step.py`` and the "Animate:
    Field | SPW" toolbar controls in ``_build_toolbar``) -- excluding the
    Field ``Select``'s ``("", "All fields")`` sentinel entry, which is
    not itself a steppable position. Returns ``None`` for that sentinel
    (``field_str`` empty) and for a string that fails to resolve at all,
    both of which ``_parse_field_string`` already reports as ``None``.
    """
    name = _parse_field_string(field_str, meta)
    if name is None:
        return None
    names = [f.name for f in meta.fields]
    if name not in names:
        return None
    return names.index(name) + 1, len(names)


def _spw_iteration_position(spw_ids,
                            meta: ObservationMetadata) -> Optional[tuple]:
    """1-based ``(position, count)`` within ``meta.spws`` when *spw_ids*
    names exactly one spectral window, else ``None``.

    Unlike Field, SPW is a genuine multi-select (the sidebar's checkbox
    ``DataTable``) -- a manual multi-window pick is a normal, common
    state, not a sentinel, and correctly reports no position here (the
    existing ``self._spw_str or "all"`` fallback in ``_status_text()``
    covers it). Only Prev/Next -- which always narrows to exactly one row
    when stepping SPW, per the kickoff's §3 -- or a manual single-row
    pick produce a position.
    """
    if not spw_ids or len(spw_ids) != 1:
        return None
    ids = [s.spw_id for s in meta.spws]
    if spw_ids[0] not in ids:
        return None
    return ids.index(spw_ids[0]) + 1, len(ids)


# ---------------------------------------------------------------------------
# Backend probes and open_ms / open_ps factory functions
# ---------------------------------------------------------------------------

def _probe_casatasks(import_it: bool = True) -> bool:
    """Whether casatasks can be used here.  *import_it* false: only if it is
    loaded already (``cubevis.utils._casa``) -- importing CASA is slow and
    can raise more than ImportError (its data not set up)."""
    from cubevis.utils import _casa
    if not import_it:
        return _casa.loaded() is not None
    return _casa.usable()[0] is not None


def _probe_radps() -> bool:
    try:
        import radps  # noqa: F401
        return True
    except ImportError:
        pass
    try:
        import astroviper  # noqa: F401
        return True
    except ImportError:
        return False


def _make_casa6_context(path: str) -> ReductionContext:
    raise NotImplementedError(
        "Casa6ReductionContext is not yet implemented. "
        "Pass backend='null' to suppress this error and use display-only mode."
    )


def _make_radps_context(path: str) -> ReductionContext:
    raise NotImplementedError(
        "RadpsReductionContext is not yet implemented. "
        "Pass backend='null' to suppress this error and use display-only mode."
    )


def _make_remote_context(path: str, kernel_name, backend_kind: str,
                          remote_endpoint=None, share=None) -> ReductionContext:
    """*share*: a ``RemoteReductionContext`` whose kernel to use, with a
    worker of its own (issue #49), instead of starting a kernel."""
    if share is not None:
        from .remote_reduction_context import RemoteReductionContext
        return RemoteReductionContext(path, share.kernel_name,
                                      backend_kind=backend_kind, share_with=share)
    if not kernel_name:
        raise ValueError(
            "backend='remote' requires kernel_name= (a kernelspec name "
            "resolvable by `jupyter kernelspec list`)."
        )
    kernel_name = _resolve_kernel_name(kernel_name)
    from .remote_reduction_context import RemoteReductionContext
    return RemoteReductionContext(path, kernel_name, backend_kind=backend_kind)


def _resolve_kernel_name(kernel_name: str) -> str:
    """The Jupyter kernel to start for ``kernel_name=``
    (``cubevis.remote.resolve_kernel_name``; shared with interactive clean
    since 2026-11-09)."""
    from cubevis.remote import resolve_kernel_name
    return resolve_kernel_name(kernel_name)


def _resolve_context_msv2(path, backend, remote_endpoint):
    if backend == ReductionBackend.NULL:
        return NullReductionContext()
    # REMOTE removed -- handled earlier, in open_ms(), before any local
    # backend is constructed. See open_ms's own docstring/comment.
    if backend == ReductionBackend.CASA6:
        if not _probe_casatasks():
            raise RuntimeError("backend='casa6' requested but casatasks not importable.")
        return _make_casa6_context(path)
    if backend == ReductionBackend.RADPS:
        if not _probe_radps():
            raise RuntimeError("backend='radps' requested but RADPS not available.")
        return _make_radps_context(path)
    # AUTO: CASA only if it is loaded already (its context is not
    # implemented yet; importing it just to try costs seconds, and fails
    # loudly where its data are not set up).
    if _probe_casatasks(import_it=False):
        try:
            return _make_casa6_context(path)
        except NotImplementedError:
            log.debug("open_ms (auto): Casa6ReductionContext not implemented; trying RADPS")
    if _probe_radps():
        try:
            return _make_radps_context(path)
        except NotImplementedError:
            log.debug("open_ms (auto): RadpsReductionContext not implemented; using Null")
    return NullReductionContext()


def _resolve_context_msv4(path, backend, remote_endpoint):
    if backend == ReductionBackend.NULL:
        return NullReductionContext()
    # REMOTE removed -- handled earlier, in open_ms(), before any local
    # backend is constructed. See open_ms's own docstring/comment.
    if backend == ReductionBackend.CASA6:
        raise ValueError("backend='casa6' is not valid for MSv4/PS data.")
    if backend == ReductionBackend.RADPS:
        if not _probe_radps():
            raise RuntimeError("backend='radps' requested but RADPS not available.")
        return _make_radps_context(path)
    # AUTO
    if _probe_radps():
        try:
            return _make_radps_context(path)
        except NotImplementedError:
            log.debug("open_ps (auto): RadpsReductionContext not implemented; using Null")
    return NullReductionContext()


def open_ms(path, *, backend=ReductionBackend.AUTO, remote_endpoint=None,
            kernel_name=None, share=None):
    """Open an MSv2 measurement set; return (metadata, reader, context)."""
    backend = ReductionBackend(backend)
    if backend == ReductionBackend.REMOTE:
        context = _make_remote_context(
            path, kernel_name, "msv2", remote_endpoint=remote_endpoint, share=share,
        )
        log.debug("open_ms: fields=%d spws=%d context=%s (remote)",
                  len(context.list_fields()), len(context.list_spws()),
                  type(context).__name__)
        return context.metadata_dto(), context, context

    from .local_visibility_reader import LocalVisibilityReader
    from .data.msv2_backend import MSv2Backend
    b = MSv2Backend(path)
    b.open()
    reader = LocalVisibilityReader(b)
    meta = ObservationMetadata.from_backend_metadata(
        reader.metadata(), source_path=path
    )
    context = _resolve_context_msv2(path, backend, remote_endpoint)
    log.debug("open_ms: fields=%d spws=%d context=%s",
              len(meta.fields), len(meta.spws), type(context).__name__)
    return meta, reader, context


def open_ps(path, *, backend=ReductionBackend.AUTO, remote_endpoint=None,
            kernel_name=None, share=None):
    """Open an MSv4 / Processing Set; return (metadata, reader, context)."""
    backend = ReductionBackend(backend)
    if backend == ReductionBackend.REMOTE:
        context = _make_remote_context(
            path, kernel_name, "msv4", remote_endpoint=remote_endpoint, share=share,
        )
        log.debug("open_ps: fields=%d spws=%d context=%s (remote)",
                  len(context.list_fields()), len(context.list_spws()),
                  type(context).__name__)
        return context.metadata_dto(), context, context

    from .local_visibility_reader import LocalVisibilityReader
    from .data.msv4_backend import MSv4Backend
    b = MSv4Backend(path)
    b.open()
    reader = LocalVisibilityReader(b)
    meta = ObservationMetadata.from_backend_metadata(
        reader.metadata(), source_path=path
    )
    context = _resolve_context_msv4(path, backend, remote_endpoint)
    log.debug("open_ps: fields=%d spws=%d context=%s",
              len(meta.fields), len(meta.spws), type(context).__name__)
    return meta, reader, context

def _make_scatter_layers(
    y_axis: "Axis",
    polarizations: list[str],
    scaling_alpha: float = 50.0,
    cmaps: Optional[list] = None,
    colorize_overrides: Optional[list] = None,
    statistical_cmap: Optional[tuple] = None,
) -> list[ScatterLayer]:
    """Build one ``ScatterLayer`` per polarisation with assigned cmaps.

    ``VisibilityScatter.__init__`` assigns cmaps when ``lyr.cmap is None``,
    but ``update_axes`` with a fresh layer list does not.  This helper
    always assigns cmaps explicitly so the shade step never receives
    ``cmap=None`` regardless of which code path constructs the layers.

    *cmaps* is the theme-resolved family from ``palettes``; callers that
    have a plotter should pass ``self._scatter_ramps`` so the layers match
    the current theme.  ``None`` falls back to the module constant, which
    is the dark-theme family -- correct for the default theme and merely
    suboptimal otherwise, rather than a failure.

    *colorize_overrides* (Part 5, 2026-09): optional list, same length
    and order as *polarizations* -- entry ``i`` is either ``None``
    ("this polarization stays continuous", the pre-Part-5 default) or a
    dict ``{"coloring": "categorical", "colorize_axis": <Axis.name
    string>, "excluded_categories": [...], "category_priority":
    "rarest" | "majority", "excluded_display": "hide" | "gray"}`` (the last
    two optional, Parts 5a/5b) -- exactly what
    ``colorize_controls()``'s staged widgets carry and
    ``doPlot()``'s payload-building JS reads from them (see
    ``VisibilityPlotter._handle_plot``'s scatter branch, which builds
    this list from the panel's ``colorize`` payload field before
    calling here). A categorical override gets a fresh categorical cmap
    (``palettes.categorical_cmap()``, its own default theme -- the same
    known, deliberate styling gap ``colorize_controls()``'s checklist
    ``DataTable`` already has for this pass, not one this function
    introduces) in place of the continuous *cmaps* cycle, matching
    ``VisibilityScatter.update_colorize()``'s own cmap-swap convention.
    *statistical_cmap* (Part 6): ramp for layers built in statistical
    coloring; ``None`` uses the ordinary *cmaps* cycle. Callers with a
    plotter pass ``self._raster_ramp`` (see
    ``VisibilityScatter.set_statistical_cmap`` for why).
    Part 6 (2026-09): an entry ``{"coloring": "statistical"}`` builds a
    layer colored by per-baseline Z-Score (continuous ramp, no axis or
    categories, threshold scaling at ``_STATISTICAL_THRESHOLD_VMIN`` by
    default).
    Shorter than *polarizations*, or entirely omitted, is fine -- missing
    entries are treated as ``None`` (continuous, the original default
    behavior when no caller passes this at all).
    """
    from .axes import Axis

    cmaps = list(cmaps or _LAYER_CMAPS)
    overrides = colorize_overrides or []
    layers = []
    for i, pol in enumerate(polarizations):
        override = overrides[i] if i < len(overrides) else None
        layer_scaling_kwargs: dict = {}
        if override and override.get("coloring") == "categorical":
            coloring = "categorical"
            colorize_axis_name = override.get("colorize_axis")
            colorize_axis = Axis[colorize_axis_name] if colorize_axis_name else None
            excluded_categories = tuple(override.get("excluded_categories") or ())
            category_priority = (override.get("category_priority")
                                 or _DEFAULT_CATEGORY_PRIORITY)
            excluded_display = (override.get("excluded_display")
                                or _DEFAULT_EXCLUDED_DISPLAY)
            cmap = tuple(_palettes.categorical_cmap())
        elif override and override.get("coloring") == "statistical":
            # Part 6 (2026-09): colored by per-baseline Z-Score. Uses a
            # continuous ramp (like "continuous"), no axis/categories,
            # and defaults to threshold scaling at the same
            # literature-standard cutoff the raster's own Z_SCORE
            # default uses -- for the same reason: eq_hist would spread
            # an outlier-detection statistic across the whole color
            # range and bury the outliers it exists to show.
            coloring = "statistical"
            colorize_axis = None
            excluded_categories = ()
            category_priority = _DEFAULT_CATEGORY_PRIORITY
            excluded_display = _DEFAULT_EXCLUDED_DISPLAY
            cmap = (tuple(statistical_cmap) if statistical_cmap
                    else cmaps[i % len(cmaps)])
            layer_scaling_kwargs = {"scaling": "threshold",
                                    "scaling_vmin": _STATISTICAL_THRESHOLD_VMIN}
        else:
            coloring = "continuous"
            colorize_axis = None
            excluded_categories = ()
            category_priority = _DEFAULT_CATEGORY_PRIORITY
            excluded_display = _DEFAULT_EXCLUDED_DISPLAY
            cmap = cmaps[i % len(cmaps)]
        layers.append(ScatterLayer(
            y_axis        = y_axis,
            polarization  = pol,
            cmap          = cmap,
            scaling_alpha = scaling_alpha,
            coloring      = coloring,
            colorize_axis = colorize_axis,
            excluded_categories = excluded_categories,
            category_priority = category_priority,
            excluded_display = excluded_display,
            **layer_scaling_kwargs,
        ))
    return layers


# Part 6 (2026-09): default cutoff for a "statistical"-colored scatter
# layer -- same literature-standard Iglewicz & Hoaglin value as
# _scatter_render._DEFAULT_ZSCORE_THRESHOLD and the raster's own
# _ZSCORE_THRESHOLD_VMIN; duplicated rather than imported for the same
# reason as there (one float, not worth a cross-module dependency).
_STATISTICAL_THRESHOLD_VMIN = 3.5

# The red this file already uses for its notification-line warnings (the
# zoom-to-flag warning, the raster axis-conflict warning, ...); one name so the
# newer warnings below cannot drift from it.
_NOTIFY_WARN_COLOR = "#f38ba8"


def _colorize_warning_text(slots) -> str:
    """HTML for the notification line when a categorical layer in any ACTIVE
    scatter panel has nothing to plot because every value is unchecked, or
    ``""`` (part 5d).  One line per affected layer, prefixed with its panel.

    Only a slot whose current kind is ``"scatter"`` is consulted: the slot's
    idle scatter object may hold stale state from an earlier session and
    must not raise a warning about a panel the user is not looking at.
    """
    lines: list[str] = []
    for slot in slots:
        if getattr(slot, "kind", None) != "scatter":
            continue
        for msg in slot.scatter.empty_categorical_warnings():
            lines.append(f"\u26a0 Panel {slot.id} \u2014 {msg}")
    return "<br>".join(lines)


def _colorize_key_from_override(override) -> tuple:
    """Comparable identity of one layer's *requested* colorize state.

    ``override`` is one entry of the ``colorize`` list a Plot press sends
    (see ``_make_scatter_layers``): ``None``/anything neither categorical
    nor statistical means "continuous" (Part 6 added "statistical").  Returns ``(coloring, colorize_axis_name, excluded,
    category_priority, excluded_display)`` -- the last two are ``None`` for
    a continuous layer (they have nothing to compare; toggling those
    dropdowns while a layer is continuous must be a non-event) and default
    to the layer defaults when a categorical override omits them (a sender
    that predates Parts 5a/5b).
    Extracted from ``_handle_plot``'s change detection (Part 5a) so it can be
    tested directly; must stay in lock-step with
    ``_colorize_key_from_layer`` -- see there.
    """
    if override and override.get("coloring") == "statistical":
        # Part 6 (2026-09): carries nothing else to compare, exactly
        # like a continuous layer -- must match what
        # _colorize_key_from_layer reads off a statistical layer.
        return ("statistical", None, (), None, None)
    if not override or override.get("coloring") != "categorical":
        return ("continuous", None, (), None, None)
    return (
        "categorical",
        override.get("colorize_axis"),
        tuple(override.get("excluded_categories") or ()),
        override.get("category_priority") or _DEFAULT_CATEGORY_PRIORITY,
        override.get("excluded_display") or _DEFAULT_EXCLUDED_DISPLAY,
    )


def _colorize_key_from_layer(lyr) -> tuple:
    """The same identity, read from a live ``ScatterLayer``.

    Invariant (tested): for any override ``o``,
    ``_colorize_key_from_layer(_make_scatter_layers(..., [o])[0]) ==
    _colorize_key_from_override(o)``.  If it ever breaks, a Plot press
    that changed nothing would compare unequal to the current layers and
    trigger a full re-render every time.
    """
    return (
        lyr.coloring,
        lyr.colorize_axis.name if lyr.colorize_axis else None,
        tuple(lyr.excluded_categories),
        lyr.category_priority if lyr.coloring == "categorical" else None,
        lyr.excluded_display if lyr.coloring == "categorical" else None,
    )


# ---------------------------------------------------------------------------
# _PanelSlot — Stage 1b.5 (added 2026-07-31)
# ---------------------------------------------------------------------------

@dataclass
class _PanelSlot:
    """One configurable panel slot: a fixed identity holding both a raster
    and a scatter object, plus which of the two is currently active.

    Replaces Stage 1b's six separate named attributes
    (``self._slot_a_raster``/``_slot_a_scatter``/``_slot_b_raster``/
    ``_slot_b_scatter`` plus ``self._slot_a_kind``/``_slot_b_kind``) with a
    small record held in an ordered ``self._slots`` list, so code that needs
    "however many slots currently exist" can iterate rather than reference
    fixed attribute names. See decision 9's "Stage 1b.5" note in
    ``visplot-grid-iteration-notes.md`` for the full rationale — this is a
    pure data-structure refactor with no behavior change from Stage 1b.

    Attributes
    ----------
    id : str
        Slot identifier, e.g. ``"A"`` / ``"B"``. Mode-A-only for now — grid
        mode's per-cell identifiers are a different (row/col) shape and are
        not assumed to reuse this class; see the scope note in decision 9.
    kind : str
        ``"raster"`` or ``"scatter"`` — which of ``raster``/``scatter`` is
        currently the slot's active/visible object.
    raster : VisibilityRaster
        Always constructed, per decisions 5/9/11 (structural cost paid
        regardless of whether this slot is currently showing raster).
    scatter : VisibilityScatter
        Same as ``raster`` above, for the scatter kind.
    """

    id: str
    kind: str
    raster: "VisibilityRaster"
    scatter: "VisibilityScatter"

    @property
    def active(self):
        """Whichever of ``raster``/``scatter`` matches ``self.kind``."""
        return self.raster if self.kind == "raster" else self.scatter


def _iter_guard_js(count_var: str, axis_label: str) -> str:
    """JS snippet: if ``count_var`` <= 1, write a "nothing to iterate"
    message to ``notify_div`` and return -- shared verbatim by every
    ``doIterateX()`` function body (see ``_IterButtons`` below for why
    this can't just live inside that class).

    Backstop, not the primary guard, for every axis this is used on:
    ``_IterButtons`` already disables the buttons outright when count
    is <=1 at construction time (see its own docstring), so in normal
    use this branch is only reachable via some other path setting the
    widget's value/selection directly. Kept anyway on the same belt-
    and-suspenders principle this file already applies elsewhere (e.g.
    the raster Y/X conflict guard) -- the cost of checking is one
    comparison, and the alternative is a disabled-looking control that
    can still silently do nothing if something else does manage to
    trigger it.

    Parameters
    ----------
    count_var : str
        The JS variable/expression holding the item count, already in
        scope at the point this snippet is spliced in (e.g. ``"names.length"``
        or ``"idents.length"``).
    axis_label : str
        Singular noun for the message, e.g. ``"field"``, ``"spectral window"``
        -- pluralized with a trailing "s", which covers every axis this
        project has or has planned (I-2 Polarization, I-3 Antenna/Baseline/
        Scan/Time); revisit if a future axis's plural is irregular.
    """
    return f"""
    if ({count_var} <= 1) {{
        if (notify_div)
            notify_div.text = {count_var} === 0
                ? "<b>No {axis_label}s to iterate.</b>"
                : "<b>Only one {axis_label} in this dataset — nothing to iterate.</b>";
        return;
    }}"""


@dataclass
class _IterButtons:
    """One axis's Prev/Next button pair, plus the row it shares with
    that axis's own control -- sized, themed, tooltipped, and aligned
    uniformly across every iteration axis (I-1, Phase 2.5).

    Why this class exists
    ----------------------
    Field's and SPW's Prev/Next controls were each fixed, by hand, in
    three separate rounds of live-MS-testing feedback: oversized
    buttons and stray whitespace (Tip is its own ``LayoutDOM`` with
    independent default sizing -- unset margins on both the Button
    *and* its Tip wrapper, not the CSS, was the actual cause); light/
    dark theming (a themed sidebar Select needs its color stylesheet
    swapped on toggle the way a toolbar Button never did, since the
    toolbar itself is never restyled); horizontal misalignment between
    the two axes' button pairs (independently-chosen label widths, 194
    vs 200px, that only looked equal); and vertical crowding against
    the next sidebar section (a wrapper column's margin zeroed for one
    reason -- fixing the row's *internal* alignment -- silently zeroed
    a different thing, the gap to whatever comes *after* it, too).

    Every one of those was a Python/Bokeh-layout concern with no real
    per-axis content -- the actual stepping logic (what "current index"
    means for a ``Select`` vs. a ``DataTable``'s row selection, and
    likely something else again for a future free-text ``EvTextInput``
    axis) is genuinely different per widget type and stays out of this
    class, written directly in ``_build_toolbar()`` per axis. Folding
    that in too would trade three real, already-debugged fixes for one
    speculative one, guessed at ahead of I-2/I-3 actually needing it.

    Two-phase construction, matching this file's existing split between
    ``_build_sidebar()`` (widgets exist) and ``_build_toolbar()``
    (``self._do_plot_js``/``_plot_js_args`` exist): build the instance
    in ``_build_sidebar()`` -- buttons and the row are ready and can be
    placed immediately -- then call ``.wire()`` from ``_build_toolbar()``
    once there's a ``doPlot()`` to call into.

    Attributes
    ----------
    axis_label : str
        Singular noun used in tooltips and the disabled-state/"nothing
        to iterate" message, e.g. ``"field"``, ``"spectral window"``.
    control : UIElement
        What sits to the left of the buttons: either the axis's own
        single-line widget (Field's title-less ``Select``) or a heading
        ``Div`` beside a control that lives on its own row underneath
        (SPW's ``DataTable``). Either way, its width must already equal
        ``LABEL_WIDTH`` and its margin must already be ``(0,0,0,0)`` --
        this class positions the buttons beside it, not the control
        itself, the same division of responsibility ``_section()``
        already has from the widgets it labels.
    count : int
        Number of steppable items. ``<= 1`` disables both buttons
        outright (not just the click-time guard in ``_iter_guard_js``)
        and switches both tooltips to explain why, rather than leaving
        a control that looks enabled but silently does nothing.
    dark : InlineStyleSheet
        The sidebar's shared color stylesheet (from ``self._dark()``) --
        stylesheets[0] on both buttons, following the light/dark toggle
        exactly like every other themed sidebar widget (see
        ``_ICON_BTN_CSS``'s own comment for why sizing lives in a
        second, untouched slot instead).
    icon_btn_css : InlineStyleSheet
        ``self._icon_btn_css`` -- stylesheets[1] on both buttons.
    tt : Callable[[str], Tooltip]
        ``self._tt`` -- building each button's ``Tip`` tooltip needs the
        same ``Tooltip``-construction helper every other toolbar/sidebar
        tooltip in this file already uses.
    vertical_nudge : int
        Extra top margin (px) on both buttons, beyond the shared
        ``align="center"`` the row already applies. 0 for a ``Div``-
        backed control (SPW) -- a plain ``Div`` centers predictably
        against a ``Button`` at the same declared height. Field's
        ``Select`` needed 2: a ``<select>`` element's own intrinsic box
        metrics center a couple of pixels differently than a ``<div>``
        does even at an identical declared height, and that difference
        has to be supplied per control type -- there's no way to derive
        it structurally, only to name it once here instead of
        rediscovering it by hand for the next ``Select``-backed axis
        (Antenna/Scan/Time, I-3, all currently ``EvTextInput`` with a
        similar-enough box model to likely need the same nudge, but
        this is exactly the kind of thing worth actually checking
        against a real browser rather than assuming carries over).

    Not attributes, class-level instead, deliberately: ``BTN_DIMS`` and
    ``LABEL_WIDTH`` are shared across *all* axes, computed once here
    rather than passed in or recomputed per call site the way the first
    two rounds did (194 vs 200px was exactly that recomputation
    silently drifting) -- callers reference ``_IterButtons.LABEL_WIDTH``
    directly when sizing their own control/heading before constructing
    one of these.
    """

    axis_label:     str
    control:        "UIElement"
    count:          int
    dark:           InlineStyleSheet
    icon_btn_css:   InlineStyleSheet
    tt:             "Callable[[str], Tooltip]"
    vertical_nudge: int = 0

    BTN_DIMS: ClassVar[dict] = {"width": 24, "height": 24}
    # Two 24px buttons plus the 6px+2px gaps used between them and their
    # neighbour below -- _SIDEBAR_WIDTH minus exactly that footprint.
    # three buttons: Prev, All (✱, 2026-11-11), Next
    LABEL_WIDTH: ClassVar[int] = _SIDEBAR_WIDTH - (3 * 24 + 6 + 2 + 2)

    def __post_init__(self):
        enabled = self.count > 1
        if enabled:
            prev_tip = f"Previous {self.axis_label} (wraps at the ends)"
            next_tip = f"Next {self.axis_label} (wraps at the ends)"
            all_tip = (f"All {self.axis_label}s again, plotted at once (the "
                       f"steppers' way back; the list waits for Plot)")
        else:
            why = (f"This dataset has only {self.count} "
                   f"{self.axis_label}{'s' if self.count != 1 else ''} "
                   "— nothing to iterate")
            prev_tip = next_tip = all_tip = why

        self.prev_btn = Button(
            label="◀", button_type="default",
            stylesheets=[self.dark, self.icon_btn_css],
            disabled=not enabled,
            margin=(0, 0, 0, 0), **self.BTN_DIMS,
        )
        self.next_btn = Button(
            label="▶", button_type="default",
            stylesheets=[self.dark, self.icon_btn_css],
            disabled=not enabled,
            margin=(0, 0, 0, 0), **self.BTN_DIMS,
        )
        # ✱: back to all of this axis and plot (Darrell, 2026-11-11: the
        # steppers plot at once, so after stepping, picking "All fields" in
        # the list -- which waits for Plot -- looked as if it had not taken)
        self.all_btn = Button(
            label="✱", button_type="default",
            stylesheets=[self.dark, self.icon_btn_css],
            disabled=not enabled,
            margin=(0, 0, 0, 0), **self.BTN_DIMS,
        )
        self.row = row(
            self.control,
            Tip(self.prev_btn, tooltip=self.tt(prev_tip),
                margin=(self.vertical_nudge, 0, 0, 6), **self.BTN_DIMS),
            Tip(self.all_btn, tooltip=self.tt(all_tip),
                margin=(self.vertical_nudge, 0, 0, 2), **self.BTN_DIMS),
            Tip(self.next_btn, tooltip=self.tt(next_tip),
                margin=(self.vertical_nudge, 0, 0, 2), **self.BTN_DIMS),
            align="center", margin=(0, 0, 0, 0),
        )

    def wire(self, plot_js_args: dict, do_plot_js: str, step_js: str,
             fn_name: str, all_js: str = "") -> None:
        """Attach the Prev/Next click handlers. Call once, from
        ``_build_toolbar()``, after ``self._do_plot_js``/``_plot_js_args``
        exist -- see this class's own docstring for why construction and
        wiring are split across two methods/two builder passes at all.

        Parameters
        ----------
        plot_js_args : dict
            ``self._plot_js_args``, or that dict extended with whatever
            extra widgets *this axis's* stepping logic needs beyond the
            standard set (Field/SPW need nothing extra -- both read/
            write widgets already in ``_plot_js_args``).
        do_plot_js : str
            ``self._do_plot_js`` -- the shared ``doPlot()`` definition
            every Prev/Next reuses rather than duplicating the send
            logic again (kickoff §3).
        step_js : str
            The axis-specific ``function doIterate<Axis>(delta) {...}``
            body, e.g. built with ``STEP_INDEX_JS + "..." + _iter_guard_js(...) + "..."``.
            Not generated here -- see the class docstring for why the
            actual stepping logic per widget type stays out of this
            class and is written directly at each call site.
        fn_name : str
            The function name ``step_js`` defines, e.g.
            ``"doIterateField"`` -- called with ``-1``/``+1`` to build
            each button's full ``CustomJS`` code.
        all_js : str
            Statements that select all of this axis again (the ✱ button,
            which then plots).
        """
        self.prev_btn.js_on_click(CustomJS(
            args=plot_js_args,
            code=step_js + do_plot_js + f"{fn_name}(-1);\ndoPlot(false);",
        ))
        self.next_btn.js_on_click(CustomJS(
            args=plot_js_args,
            code=step_js + do_plot_js + f"{fn_name}(1);\ndoPlot(false);",
        ))
        if all_js:
            self.all_btn.js_on_click(CustomJS(
                args=plot_js_args, code=do_plot_js + all_js + "\ndoPlot(false);"))


# ---------------------------------------------------------------------------
# VisibilityPlotter
# ---------------------------------------------------------------------------


# ---------------------------------------------------------------------------
# Theme restyle — one JS body, two callers
# ---------------------------------------------------------------------------
#
# Extracted from the Light/Dark toggle's CustomJS so the same code can
# run at document load.  The toggle restyles on the "active" *change*
# event, and a change event does not fire at load -- so a constructor
# theme="light" built dark chrome that nothing ever restyled, while the
# palettes were resolved light.  That mismatch costs ~2.5x contrast (see
# palettes.py) and rendered the scatter nearly black.
#
# The body expects a boolean ``light`` already in scope and refers to the
# toggle nowhere, so the two callers differ only in how they obtain it:
#
#   toggle  : const light = cb_obj.active;   (+ label update after)
#   startup : const light = true;            (baked in by Python)
#
# One copy matters more than usual here: the body covers figures, info
# divs, sidebar, widgets, hint divs, path_div's regenerated HTML,
# colormap histograms, icons and the gear tab strip -- and every one of
# those was added after a *reported* light-mode gap.  A second copy would
# silently miss the next one.
# Remote sessions (Scenario A, 2026-11-10): while the busy chip is up (a
# call is waiting), ask every 2 s what the connection is doing and say it in
# the chip -- "Reconnecting to zuul06... 12 s" -- instead of "Working".
# Args: pipe (the "conn" comm), id.  One question at a time; the chip's text
# goes back to "Working" when the answer is empty.
_CONNECTION_STATUS_JS = """
if (window.__cvConnPoll == null) {
    const label = function(text) {
        const chip = document.getElementById('__cv_busy_chip');
        if (!chip) return;
        const spans = chip.getElementsByTagName('span');
        const t = spans.length ? spans[spans.length - 1] : null;
        const want = text || 'Working\u2026';
        if (t && t.textContent !== want) t.textContent = want;
    };
    window.__cvConnAsking = false;
    window.__cvConnPoll = setInterval(function() {
        if (!((window.__cvBusyN || 0) > 0)) { window.__cvConnText = ''; return; }
        label(window.__cvConnText || '');
        if (window.__cvConnAsking) return;
        window.__cvConnAsking = true;
        try {
            pipe.send(id, {}, function(msg) {
                window.__cvConnAsking = false;
                window.__cvConnText = (msg && msg.text) || '';
                label(window.__cvConnText);
            });
        } catch (e) { window.__cvConnAsking = false; }
    }, 2000);
}
"""


# Orphaned-twin guard for text inputs (2026-11-18).  Adding a gear tab
# makes Bokeh build two views of each widget in it; one is never
# rendered (see the 2026-09 tabs-orphan notes at gear_click_js, and the
# Select / RadioButtonGroup / CheckboxGroup / DataTable guards in
# __cvInstallSelectViewGuard).  TextInput had no guard.  Its view's
# connect_signals() (Bokeh 3.10, TextLikeInputView) installs
# `() => this.input_el.value = this.model.value`, and input_el is only
# made in render() -- so on the orphan, ANY write to a gear-tab text
# field's value threw "Cannot set properties of undefined (setting
# 'value')" and ended the CustomJS that wrote it.  Seen on TW Hya
# (Bokeh 3.10): dragging a colormap line moved the line and sent the new
# bound, but its min/max field never changed, and every reply that sets
# the fields (colormap_sync) threw the same way.
#
# Same remedy as the CheckboxGroup guard: wrap connect_signals() so a
# view with no input_el yet gets a detached placeholder <input> before
# the handlers exist.  render() -> _render_input() assigns the real one,
# so only the never-rendered view keeps the placeholder.  Patched on
# TextLikeInputView's prototype (found through the model registry, so no
# rendered instance is needed): TextInput, TextAreaInput, PasswordInput
# and AutocompleteInput all inherit it.
_TEXT_INPUT_VIEW_GUARD_JS = """
if (!window.__cvTextInputViewGuarded) {
    try {
        const V = Bokeh.Models.get('TextInput').prototype.default_view;
        const P = Object.getPrototypeOf(V.prototype);   // TextLikeInputView
        const orig = P.connect_signals;
        if (typeof orig === 'function') {
            P.connect_signals = function() {
                if (this.input_el == null) this.input_el = document.createElement('input');
                return orig.apply(this, arguments);
            };
            window.__cvTextInputViewGuarded = true;
        }
    } catch (e) {
        console.warn('[visplot] TextInput view guard not installed:', e);
    }
}
"""


# Once per page: any text input the pointer moves over or the keyboard
# focus reaches gets autocomplete="off" (_install_no_autofill).  The
# event's composedPath() starts at the <input> inside Bokeh's (open)
# shadow roots.
_NO_AUTOFILL_PAGE_JS = """
if (!window.__cvNoAutofillPage) {
    window.__cvNoAutofillPage = true;
    const TEXTUAL = ['', 'text', 'number', 'search'];
    const fix = (el) => {
        if (el && el.tagName === 'INPUT'
                && TEXTUAL.indexOf((el.getAttribute('type') || '').toLowerCase()) >= 0
                && el.getAttribute('autocomplete') !== 'off') {
            el.setAttribute('autocomplete', 'off');
        }
    };
    const mark = (e) => {
        try {
            // The pointer usually enters the widget's own container (a
            // DIV in its FIELDSET) rather than the <input>: look inside
            // the first few elements of the path too, where a container
            // holds only its one widget's inputs.
            const path = e.composedPath ? e.composedPath() : [e.target];
            for (const el of path.slice(0, 4)) {
                if (!el || !el.tagName) continue;
                if (el.tagName === 'INPUT') { fix(el); continue; }
                const inner = el.querySelectorAll ? el.querySelectorAll('input') : [];
                if (inner.length && inner.length <= 3) inner.forEach(fix);
            }
        } catch (_) { /* a missing nicety, never an error */ }
    };
    // pointerdown: the press that would open the browser's list (it
    // reaches the <input> itself, before focus); mouseover and focusin
    // mark earlier where they can (hover, keyboard Tab).
    document.addEventListener('pointerdown', mark, true);
    document.addEventListener('mouseover', mark, true);
    document.addEventListener('focusin', mark, true);
}
"""


_THEME_RESTYLE_JS = """
// Each block below is wrapped by _step() so that one failure cannot
// silently abort the rest.  This body has grown by accretion -- figures,
// info divs, sidebar, widgets, hint divs, path_div, colormap histograms,
// icons, gear tabs, section headings, the SPW table -- and every addition
// runs in the same try-less sequence.  A single TypeError in the middle
// (`Bokeh.InlineStyleSheet is not a constructor`, 2026-08-19) stopped the
// theme changing ANYWHERE, including the toggle's own label, which made
// a one-line mistake look like the whole feature had broken.
function _step(name, fn) {
    try { fn(); }
    catch (e) { console.error('[visplot theme] ' + name + ' failed:', e); }
}

// --- sidebar section headings ---------------------------------------
// Their color was baked into the Div's inline style at construction, so
// nothing could change it and they stayed dark-blue on a light sidebar.
_step('section headings', () => {
    if (typeof section_divs === 'undefined' || !section_divs) return;
    const _sc = light ? section_light : section_dark;
    for (const d of section_divs) {
        if (!d || !d.text) continue;
        d.text = d.text.replace(/color:#[0-9a-fA-F]{3,8}/, 'color:' + _sc);
    }
});

// --- color-scaling equation labels (2026-11-18) ----------------------
// Colored through Div.styles (not inline markup in .text, which the
// scaling dropdown rewrites): see _style_cmap_column.
_step('cmap equation labels', () => {
    if (typeof cmap_text_divs === 'undefined' || !cmap_text_divs) return;
    const _c = light ? cmap_text_light : cmap_text_dark;
    for (const d of cmap_text_divs) {
        if (!d) continue;
        d.styles = Object.assign({}, d.styles || {}, {color: _c});
    }
});

// --- SPW DataTable ---------------------------------------------------
// DataTable renders through SlickGrid inside a shadow root, so the
// generic widget CSS above never reaches it: it needs its own sheet.
// Both sheets are constructed in Python and passed in; this only swaps
// which is attached.  Building one here would need
// `Bokeh.InlineStyleSheet`, which is not a constructor -- and the
// TypeError aborted every block after this one, so the whole theme
// silently stopped changing.
_step('spw table', () => {
    if (typeof spw_table === 'undefined' || !spw_table) return;
    spw_table.stylesheets = [sidebar_css,
                             light ? table_css_light : table_css_dark];
});

// Antenna / Baseline tables (2026-10): same treatment and reasoning as
// the SPW table above, over a list.
_step('selection tables', () => {
    if (typeof selection_tables === 'undefined' || !selection_tables) return;
    for (const t of selection_tables) {
        t.stylesheets = [sidebar_css, light ? table_css_light : table_css_dark];
    }
});

// Part 5, 2026-09: colorize_controls()'s per-axis checklist tables --
// same treatment and same reasoning as the SPW table above, just over a
// list (one per layer times one per colorizable axis) instead of a
// single instance.
_step('colorize tables', () => {
    if (typeof colorize_tables === 'undefined' || !colorize_tables) return;
    for (const t of colorize_tables) {
        t.stylesheets = [sidebar_css, light ? table_css_light : table_css_dark];
    }
});

const bg_fig    = light ? 'white'   : 'black';
const bg_border = light ? '#ffffff' : '#1e1e2e';
const label_c   = light ? '#222222' : '#cdd6f4';
const grid_c    = light ? '#cccccc' : '#45475a';
const page_bg   = light ? '#ffffff' : '#181825';
const info_bg   = light ? '#ffffff' : '#1e1e2e';
const info_c    = light ? '#222222' : '#cdd6f4';
const status_c  = light ? '#155724' : '#a6e3a1';
const title_c   = light ? '#222222' : '#cdd6f4';
// Two new colors for the light-mode fixes above: hint_c stays visually
// distinct from status_c in light mode too (dark teal vs. dark green),
// matching the existing dark-mode intent ("cyan — distinct from status
// green") rather than just reusing status_c and losing that distinction.
// source_c is exactly label_c's value, reused under its own name since
// it's conceptually "make the source path readable, matching the rest
// of the sidebar's text" rather than tied to the same one label_c
// happens to serve elsewhere.
const hint_c    = light ? '#0c5460' : '#89dceb';
const source_c  = light ? '#222222' : '#a6e3a1';
// dark_css/light_css/dark_tabs_css/light_tabs_css are passed in via
// args (see the CustomJS args dict above) rather than defined here --
// single source of truth in _DARK_WIDGET_CSS/_LIGHT_WIDGET_CSS/
// _DARK_TABS_CSS/_LIGHT_TABS_CSS.
const widget_css = light ? light_css : dark_css;
const tabs_css = light ? light_tabs_css : dark_tabs_css;

_step('page background', () => {
    // Page background
    for (const el of [document.body, document.documentElement]) {
        try { el.style.background = page_bg; } catch(e) { console.error('[visplot theme] sidebar container failed:', e); }
    }
    for (const sel of ['.bk-root', '[data-root-id]', '.bk']) {
        try {
            document.querySelectorAll(sel).forEach(
                el => el.style.background = page_bg
            );
        } catch(e) { console.error('[visplot theme] sidebar container failed:', e); }
    }
});
_step('figures', () => {
    // Figures (all four panel objects — see args comment above)
    for (const fig of figs) {
        fig.background_fill_color = bg_fig;
        fig.border_fill_color     = bg_border;
        if (fig.title) fig.title.text_color = title_c;
        for (const ax of [...fig.below, ...fig.left, ...fig.right, ...fig.above]) {
            if (ax.axis_label_text_color  !== undefined) ax.axis_label_text_color  = label_c;
            if (ax.major_label_text_color !== undefined) ax.major_label_text_color = label_c;
            if (ax.axis_line_color        !== undefined) ax.axis_line_color        = label_c;
            if (ax.major_tick_line_color  !== undefined) ax.major_tick_line_color  = label_c;
            if (ax.minor_tick_line_color  !== undefined) ax.minor_tick_line_color  = label_c;
        }
        for (const g of fig.center) {
            if (g.grid_line_color !== undefined) g.grid_line_color = grid_c;
        }
    }
});
_step('info divs', () => {
    // Info divs and status bar
    function recolor_div(div, bg, fg) {
        try {
            const s = Object.assign({}, div.styles);
            s['background'] = bg;
            s['color']      = fg;
            div.styles = s;
        } catch(e) { console.error('[visplot theme] sidebar container failed:', e); }
    }
    // Page-level theme variables read by the info/legend/colorbar strips
    // (VisibilityPlot._build: background var(--cv-info-bg), color
    // var(--cv-info-fg)).  Custom properties inherit into shadow DOM.
    try {
        document.documentElement.style.setProperty('--cv-info-bg', info_bg);
        document.documentElement.style.setProperty('--cv-info-fg', info_c);
    } catch(e) { console.error('[visplot theme] theme variables failed:', e); }
    for (const info_div of info_divs) {
        recolor_div(info_div, 'var(--cv-info-bg, ' + info_bg + ')',
                    'var(--cv-info-fg, ' + info_c + ')');
    }
    recolor_div(status_div, page_bg, status_c);
    recolor_div(notify_div, page_bg, light ? '#b02a37' : '#f38ba8');
    // The status area's container (debug-0004): it showed dark below the
    // status line in light mode.
    if (typeof status_col !== 'undefined' && status_col) {
        try {
            const s = Object.assign({}, status_col.styles);
            s['background'] = page_bg;
            status_col.styles = s;
        } catch(e) { console.error('[visplot theme] status area failed:', e); }
    }

    // Config-field hint divs (added 2026-08-03, fixing a reported gap) —
    // same page_bg as status_div, distinct text color from status_c to
    // preserve the dark-mode "cyan — distinct from status green" intent.
    for (const hint_div of hint_divs) {
        recolor_div(hint_div, page_bg, hint_c);
    }
});
_step('source path', () => {
    // Source path (added 2026-08-03, fixing a reported gap) — the color was
    // baked into an inline HTML <span style=...> inside .text itself, which
    // no property-based recolor mechanism can reach; rebuilt here instead of
    // restyled. label_c already correctly tracks light/dark for the
    // "Source:" label; source_c (== label_c's value, see definition above)
    // does the same for the path itself, replacing the old permanently-green
    // value per the specific request that light mode read black, not green.
    path_div.text = "<b style='color:" + label_c + "'>Source:</b> " +
        "<span style='font-family:monospace;font-size:11px;color:" +
        source_c + "'>" + source_basename + "</span>";
});
// Colors that CSS reads through custom properties (issue #55): they
// inherit into every widget's shadow root, which a page-level class rule
// cannot reach.  The rail, the flag bar, the toolbar's chips and the View
// drawer's captions use them.
try {
    const r = document.documentElement.style;
    r.setProperty('--cv-bar-bg',     light ? '#f0f0e8' : '#181825');
    r.setProperty('--cv-bar-border', light ? '#cccccc' : '#45475a');
    r.setProperty('--cv-chip-c',     light ? '#555555' : '#a6adc8');
    r.setProperty('--cv-chip-b',     light ? '#1e3a8a' : '#cdd6f4');
    r.setProperty('--cv-muted',      light ? '#444444' : '#a6adc8');
} catch(e) { console.error('[visplot theme] custom properties failed:', e); }

// Sidebar container background
try {
    const s = Object.assign({}, sidebar.styles);
    s['background']   = light ? '#f8f8f0' : '#1e1e2e';
    s['border-right'] = light ? '1px solid #ccc' : '1px solid #45475a';
    sidebar.styles = s;
} catch(e) { console.error('[visplot theme] sidebar container failed:', e); }

// Sidebar widgets — update InlineStyleSheet CSS directly on each widget.
// This is the only reliable way since InlineStyleSheet overrides all other CSS.
try {
    for (const w of widgets) {
        if (w.stylesheets && w.stylesheets.length > 0) {
            w.stylesheets[0].css = widget_css;
        }
    }
} catch(e) { console.error('[visplot theme] sidebar widgets failed:', e); }

// Each panel's gear column (issue #50; replaced the sidebar's gear tab
// strip): its background follows the sidebar's.  Its widgets are in
// `widgets` above.
try {
    for (const g of (gear_cols || [])) {
        const s = Object.assign({}, g.styles);
        s['background']  = light ? '#f8f8f0' : '#1e1e2e';
        s['border-left'] = light ? '1px solid #ccc' : '1px solid #45475a';
        g.styles = s;
    }
} catch(e) { console.error('[visplot theme] gear columns failed:', e); }

// Colormap histogram figures (added to fix a reported light-mode gap —
// see _style_cmap_column's docstring). Deliberately dimmer than the
// main panels' stark black/white in BOTH modes — light mode reuses the
// sidebar's own light background tone (#f8f8f0) rather than pure
// white — so the plotted distribution stays legible either way, per
// the original design intent for this figure.
const cmap_bg = light ? '#f8f8f0' : '#1e1e2e';
try {
    for (const fig of cmap_figs) {
        fig.background_fill_color = cmap_bg;
        fig.border_fill_color     = cmap_bg;
        if (fig.outline_line_color !== undefined) fig.outline_line_color = grid_c;
        for (const ax of [...fig.below, ...fig.left, ...fig.right, ...fig.above]) {
            if (ax.axis_line_color        !== undefined) ax.axis_line_color        = label_c;
            if (ax.major_tick_line_color  !== undefined) ax.major_tick_line_color  = label_c;
            if (ax.minor_tick_line_color  !== undefined) ax.minor_tick_line_color  = label_c;
            if (ax.major_label_text_color !== undefined) ax.major_label_text_color = label_c;
        }
        for (const g of fig.center) {
            if (g.grid_line_color !== undefined) g.grid_line_color = grid_c;
        }
    }
} catch(e) { console.warn('colormap figure recolor failed:', e); }

// Reset button icons — BuiltinIcon.color isn't reachable via
// stylesheets at all, has to be set directly.
try {
    for (const icon of cmap_icons) {
        if (icon.color !== undefined) icon.color = label_c;
    }
} catch(e) { console.error('[visplot theme] reset icons failed:', e); }
"""



_LOCAL_FINGERPRINT = None


def local_fingerprint() -> str:
    """This computer's kernel-side fingerprint, computed once per Python
    session (~0.7 s: every kernel-side module read and tokenized).  The code
    a session has imported does not change under it; a new session computes
    it again."""
    global _LOCAL_FINGERPRINT
    if _LOCAL_FINGERPRINT is None:
        from cubevis import _fingerprint
        _LOCAL_FINGERPRINT = _fingerprint.fingerprint()
    return _LOCAL_FINGERPRINT


def kernel_code_check(remote) -> tuple:
    """``(kernel versions, warning or None)`` for a remote kernel.

    What must match is the code that runs in the kernel, not the version
    (2026-11-01): a checkout, or a release whose kernel side did not change,
    has the same code under another version.  So the kernel-side
    fingerprints decide (``remote.kernel_fingerprint()``, computed there with
    this computer's code); the versions are compared only when the kernel's
    fingerprint cannot be had (the 2026-10-12 check)."""
    from .plot_summary import software_versions, version_mismatch
    versions = warning = None
    try:
        versions = remote.software_versions()
    except Exception:
        log.debug("kernel version check failed", exc_info=True)
    try:
        import time
        from cubevis import _fingerprint
        t0 = time.perf_counter()
        there = (remote.kernel_fingerprint()
                 if hasattr(remote, "kernel_fingerprint") else None)
        t1 = time.perf_counter()
        if there:
            here = local_fingerprint()
            t2 = time.perf_counter()
            log.info("visplot: kernel-side code check took %.1fs (kernel %.1fs, here %.1fs)",
                     t2 - t0, t1 - t0, t2 - t1)
            if there == here:
                log.info("visplot: kernel-side code identical to here (%s)", here)
            else:
                _ok, why = _fingerprint.compatible(here, there)
                warning = (f"{why}; results may differ or calls fail. python -m "
                           "cubevis.setup HOST makes or chooses a matching environment")
        elif versions:
            warning = version_mismatch(software_versions(), versions)
    except Exception:
        log.debug("kernel fingerprint check failed", exc_info=True)
    return versions, warning

# "Save my defaults…" (issue 6) -------------------------------------------
#
# window.__cvSavePrefs(source, slot): what only the page knows -- the
# layout buttons, Pin layout, the grid's controls, each panel's kind and
# gaps, which panel's gear column is open -- sent to _handle_save_prefs, which
# adds what Python has (theme, time labels, flag display), chooses the
# panel (prefs.choose_panel) and writes the file.  The reply goes to the
# notification line.  Values as the controls show them, before Plot too.
# *path* (the sidebar's path field): where to write; null, the file in use.
_SAVE_PREFS_JS = """
window.__cvSavePrefs = function (source, slot, path) {
    const layouts = ['one', 'side', 'over', 'grid'];
    const order = ((order_src.data['order'] || [])[0] || [0, 1]).map(i => slot_ids[i]);
    // the panel whose gear column is open (issue #50: the first in screen
    // order when both are), not one hidden by the layout
    let open_slot = null;
    for (const id of order) {
        const p = panels[id], g = p.gear;
        const shown = (!p.rl && !p.sl) || (p.rl && p.rl.visible) || (p.sl && p.sl.visible);
        if (open_slot == null && g && g.visible && shown) open_slot = id;
    }
    const ps = {};
    for (const id of slot_ids) {
        const p = panels[id], raster = !p.kind || p.kind.active === 0;
        const tg = raster ? p.rtg : p.stg, fg = raster ? p.rfg : p.sfg;
        // pin: null -- the gear columns have no Pin (issue #50); Python
        // keeps the value in use (_handle_save_prefs)
        ps[id] = {kind: raster ? 'raster' : 'scatter',
                  time_gaps: tg ? tg.value : null, freq_gaps: fg ? fg.value : null,
                  pin: null};
    }
    const num = (w) => (w && w.value !== '' && w.value != null) ? Number(w.value) : null;
    const gui = {
        layout: layouts[layout_rbg.active] || 'side',
        pin_layout: pin_layout_cb ? pin_layout_cb.active.length > 0 : null,
        grid: {rows: num(g_rows), cols: num(g_cols),
               color: g_color ? g_color.value : null, scale: g_scale ? g_scale.value : null,
               speed: num(g_speed), loop: g_loop ? g_loop.active.includes(0) : null},
        panels: ps, order: order, open_slot: open_slot,
        last_slot: window.__cvLastGearSlot || null,
    };
    ctrl.send(ids['save_prefs'], {source: source, slot: slot, gui: gui, path: path || null},
              function (resp) {
        // later saves go to the file just written: the path field says so
        if (resp && resp.status === 'ok' && resp.path && path_input) path_input.value = resp.path;
        if (!notify_div) return;
        if (!resp) { notify_div.text = '\u26a0 Not saved: no reply'; return; }
        notify_div.text = (resp.status === 'ok' ? '\u2713 ' : '\u26a0 ') + (resp.message || '');
    });
};
"""

# "Save my defaults…": open or close the Save to row; when opening, bring it
# into view (it may be below the sidebar's fold) and focus the path field.
_SAVE_PREFS_OPEN_JS = """
row.visible = !row.visible;
if (row.visible) {
    const reveal = () => {
        const index = (typeof Bokeh !== 'undefined') ? Bokeh.index : null;
        const rv = index && index.find_one ? index.find_one(row) : null;
        if (rv && rv.el) rv.el.scrollIntoView({block: 'nearest', behavior: 'smooth'});
        const iv = index && index.find_one ? index.find_one(path_input) : null;
        const el = iv ? (iv.input_el || null) : null;
        if (el) el.focus({preventScroll: true});
    };
    // after Bokeh has laid out the row that was hidden
    requestAnimationFrame(() => requestAnimationFrame(reveal));
}
"""

# "Open MS..." (issue #49): send the path; Python checks it, builds a plotter
# for it and opens that in a new tab, and answers with what happened.  The
# row stays open on an error, so the path can be corrected.
_OPEN_MS_JS = """
const path = (path_input.value || '').trim();
if (!path) {
    if (notify_div) notify_div.text = '\u26a0 Give the path of a measurement set';
    return;
}
go_btn.disabled = true;
if (notify_div) notify_div.text = 'Opening ' + path + ' in a new tab\u2026';
if (window.__cvSetBusy) window.__cvSetBusy(true);
ctrl.send(ids['open_ms'], {path: path}, function (resp) {
    go_btn.disabled = false;
    if (window.__cvSetBusy) window.__cvSetBusy(false);
    const ok = !!(resp && resp.status === 'ok');
    if (ok) { row.visible = false; path_input.value = ''; }
    // a folder: list it instead (the browser)
    if (resp && resp.status === 'browse' && window.__cvOpenMsShow) {
        window.__cvOpenMsShow(resp.listing);
        if (notify_div) notify_div.text = '';
        return;
    }
    if (!notify_div) return;
    if (!resp) { notify_div.text = '\u26a0 Not opened: no reply'; return; }
    notify_div.text = (ok ? '\u2713 ' : '\u26a0 ') + (resp.message || '');
});
"""

# The Open MS browser (Darrell, 2026-12-09): window.__cvOpenMsList(path) asks
# Python for a folder's listing (null: where this plotter's data are) and
# window.__cvOpenMsShow(listing) puts it in the list.  An option's value is
# "<kind>|<path>": a folder (or "up") lists that folder, an MS fills the path.
_OPEN_MS_BROWSER_JS = """
const esc = (t) => String(t).replace(/&/g, '&amp;').replace(/</g, '&lt;');
window.__cvOpenMsShow = function (ls) {
    if (!ls) return;
    window.__cvOpenMsDir = ls.path;
    let head = '<b>' + esc(ls.path) + '</b>';
    if (ls.error) head += '<br>\u26a0 ' + esc(ls.error);
    else if (!ls.entries.length) head += '<br>(no measurement sets or folders)';
    if (ls.truncated) head += '<br>(the first ' + ls.entries.length + ' only)';
    dir_div.text = head;
    const opts = [];
    if (ls.parent) opts.push(['dir|' + ls.parent, '\u2191 ..']);
    for (const e of ls.entries) {
        const name = e[0], kind = e[1], path = e[2];
        if (kind === 'msv2' || kind === 'msv4')
            opts.push([kind + '|' + path, '\u25c6 ' + name + '  (' + (kind === 'msv2' ? 'MSv2' : 'MSv4') + ')']);
        else opts.push(['dir|' + path, '\U0001F4C1 ' + name + '/']);
    }
    list.value = [];
    list.options = opts;
    // a double click on an MS opens it (once the list's view exists)
    const index = (typeof Bokeh !== 'undefined') ? Bokeh.index : null;
    const lv = index && index.find_one ? index.find_one(list) : null;
    const el = lv ? (lv.input_el || null) : null;
    if (el && !el.__cvDbl) {
        el.__cvDbl = true;
        el.addEventListener('dblclick', function () {
            const v = (list.value || [])[0] || '';
            if (/^msv[24][|]/.test(v)) { path_input.value = v.slice(5); go.execute(go_btn); }
        });
    }
};
window.__cvOpenMsList = function (path) {
    dir_div.text = 'Listing\u2026';
    ctrl.send(ids['open_ms_list'], {path: path}, function (resp) {
        if (!resp || resp.status !== 'ok') {
            dir_div.text = '\u26a0 ' + esc((resp && resp.message) || 'no reply');
            return;
        }
        window.__cvOpenMsShow(resp.listing);
    });
};
"""

_OPEN_MS_PICK_JS = """
const v = (cb_obj.value || [])[0];
if (!v) return;
const i = v.indexOf('|'), kind = v.slice(0, i), path = v.slice(i + 1);
if (kind === 'msv2' || kind === 'msv4') path_input.value = path;
else if (window.__cvOpenMsList) window.__cvOpenMsList(path);
"""

# The companion output's two page-side rules (notebook_state_design.md,
# case B), shared by visplot's page (_PAGE_REATTACH_JS) and vispanel's
# (_PANEL_PAGE_JS, 2026-12-05).  Needs `doc` and `snap_key` in scope.
_COMPANION_PAGE_JS = _companion.COMPANION_PAGE_JS   # shared with iclean (2026-12-06)

# Reattach (spin-off issue 1) -------------------------------------------------
#
# A page loaded again while the plotter lives -- a notebook reloaded, a
# redisplay -- renders the document as it was first shown.  This init script
# (appended to doPlot's own script, for cvPlotResponse) puts the page back:
#
# * After every exchange with the kernel (any comm's send and its answer,
#   1.5 s after the last, when nothing is busy and the grid is not playing)
#   it sends a snapshot of the page: the widgets' values, open sections and
#   tabs, labels -- each property that differs from the page as loaded, by
#   model id -- plus the panels' zoom, a few sources' columns, the
#   iteration globals and the grid's page.  VisibilityPlotter keeps the last
#   one (_handle_snapshot).
# * When it loads it asks for it (_handle_reattach).  A first display gets
#   nothing back.  Otherwise it sets the iteration globals and the sources,
#   then the properties (twice, so that one callback setting another does
#   not win), draws the panels the kernel holds with cvPlotResponse, then
#   sets the zoom and the grid's page.  The properties' own callbacks run:
#   what they send the kernel it already has (a scaling, the theme, a flag
#   filter's setting), so the answers redraw what is there.  Only plotting
#   is held off (window.__cvRestoring, checked by doPlot): Plot commits the
#   choices staged in the sidebar, which the user had not committed.
#
# Changes made after the page's last exchange with the kernel are not in the
# snapshot (notebook_state_design.md, case A).
#
# The companion output (case B): when the kernel says there is one (show() in
# a notebook, not Colab), each snapshot also carries a picture of the plots
# (capturePng: the shown area's figures, each exported by BokehJS and drawn at
# its place), which VisibilityPlotter puts in the companion; a first display
# sends one at once.  Once the kernel answers, a style rule hides the
# companion (class cv-snap-<key>) for as long as this page lives.
_PAGE_REATTACH_JS = """
(function () {
const doc = ctrl.document;
if (!doc || doc.__cvPage) return;
const st = doc.__cvPage = {base: null, timer: null, restoring: false, png: false,
                           pending: null, committed: null};
const SNAP_ID = ids['snapshot'], REATTACH_ID = ids['reattach'];
// Models are named by their place in the document, not by id: the same call
// builds the same document in the same order, so a snapshot also fits the
// page of a cell run again (new ids, case C) -- when the structure (the
// models' types in order) is the same, which the snapshot carries.
const ORDER = Array.from(doc._all_models.values());
const INDEX = new Map(ORDER.map((m, i) => [m.id, i]));
const STRUCTURE = (function () {
    let h = 0x811c9dc5;                       // FNV-1a over the types
    const t = ORDER.map((m) => m.type).join('|');
    for (let i = 0; i < t.length; i++) { h ^= t.charCodeAt(i); h = Math.imul(h, 0x01000193) >>> 0; }
    return ORDER.length + ':' + h.toString(16);
})();
function modelAt(k) { return ORDER[+k] || null; }
function keyOf(m) { const i = m ? INDEX.get(m.id) : undefined; return i === undefined ? null : String(i); }
// The properties a snapshot holds, by model type.  Not 'disabled' (set while
// busy), nor figure sizes (the layout code sets them), nor Range1d (only the
// panels' ranges, below, not the grid's cells').
const PROPS = {
    'Select': ['value', 'visible'], 'TextInput': ['value', 'visible'],
    'NumericInput': ['value', 'visible'], 'Spinner': ['value', 'visible'],
    'MultiChoice': ['value', 'visible'], 'ColorPicker': ['color', 'visible'],
    'Checkbox': ['active', 'visible'], 'CheckboxGroup': ['active', 'visible'],
    'RadioButtonGroup': ['active', 'visible'], 'RadioGroup': ['active', 'visible'],
    'Toggle': ['active', 'label', 'visible'], 'Button': ['label', 'visible'],
    'Tabs': ['active', 'tabs', 'visible'], 'Column': ['visible'], 'Row': ['visible'],
    'Div': ['text', 'visible'], 'DataTable': ['visible'], 'Spacer': ['visible'],
    'GridPlot': ['visible'], 'Figure': ['visible'], 'Title': ['text_color'],
    'Selection': ['indices'],
};
const TEXT_MAX = 20000;
const GLOBALS = ['__cvIterCur', '__cvIterOwnTick', '__cvScanCur'];
function propsOf(m) {
    const t = m.type || '';
    if (PROPS[t]) return PROPS[t];
    if (t.endsWith('EvTextInput')) return ['value', 'visible'];
    return null;
}
function enc(m, p) {
    const v = m[p];
    if (p === 'tabs') return (v || []).map(keyOf);
    if (p === 'text' && typeof v === 'string' && v.length > TEXT_MAX) return undefined;
    if (v != null && typeof v === 'object' && !Array.isArray(v)) return undefined;
    return v;
}
function captureModels() {
    const out = {};
    ORDER.forEach(function (m, i) {
        const ps = propsOf(m);
        if (!ps) return;
        const r = {};
        for (const p of ps) {
            const v = enc(m, p);
            if (v !== undefined) r[p] = JSON.stringify(v);
        }
        out[i] = r;
    });
    return out;
}
function plain(v) {
    if (v == null) return v;
    if (ArrayBuffer.isView(v)) return Array.from(v);
    if (Array.isArray(v)) return v.map(plain);
    return v;
}
function captureSources() {
    const out = {};
    for (const [src, cols] of (snap_sources || [])) {
        if (!src) continue;
        const d = {};
        for (const c of (cols || Object.keys(src.data))) {
            if (c in src.data) {
                try { d[c] = JSON.parse(JSON.stringify(plain(src.data[c]))); } catch (e) {}
            }
        }
        const k = keyOf(src);
        if (k !== null) out[k] = d;
    }
    return out;
}
function captureRanges() {
    const out = {};
    for (const f of (snap_figs || [])) {
        for (const r of [f.x_range, f.y_range]) {
            if (r && r.reset_start !== undefined && r.start != null && r.end != null && keyOf(r) !== null)
                out[keyOf(r)] = {start: r.start, end: r.end,
                             reset_start: r.reset_start, reset_end: r.reset_end};
        }
    }
    return out;
}
function gridApi() {
    return (typeof grid_key !== 'undefined' && window.__cvGrid) ? window.__cvGrid[grid_key] : null;
}
// What differs from the page as loaded: properties, sources, globals.
function pageParts() {
    const cur = captureModels(), models = {};
    for (const [k, r] of Object.entries(cur)) {
        const b = st.base[k] || {};
        let o = null;
        for (const [p, s] of Object.entries(r))
            if (b[p] !== s) { (o = o || {})[p] = JSON.parse(s); }
        if (o) models[k] = o;
    }
    const globals = {};
    for (const k of GLOBALS)
        if (window[k] != null) globals[k] = JSON.parse(JSON.stringify(window[k]));
    return {models: models, sources: captureSources(), globals: globals};
}
// The page as each Plot sends it (doPlot: commitPending), kept once its
// answer is drawn (cvPlotResponse: commitDone): what a cell run again plots
// before it puts back the rest (case C).
st.commitPending = function () { if (!st.restoring) st.pending = pageParts(); };
st.commitDone = function () { if (st.pending) { st.committed = st.pending; st.pending = null; } };
function snapshot() {
    const parts = pageParts();
    let grid = null;
    const G = gridApi();
    if (G) {
        const s = G.state();
        grid = {page: s.page || 0, viewport: s.viewport || null};
    }
    const out = {format: 'cubevis.visplot.page', version: 2, structure: STRUCTURE,
            models: parts.models, sources: parts.sources, ranges: captureRanges(),
            globals: parts.globals, grid: grid, committed: st.committed,
            plot_btn: plot_btn ? plot_btn.button_type : null};
    if (st.png) {
        try { const png = capturePng(snap_areas); if (png) out.png = png; }
        catch (e) { console.warn('[visplot] picture of the plots failed:', e); }
    }
    return out;
}
// The picture for the companion output (case B): the plots as drawn --
// each visible figure of the shown area (the panels, or the grid's cells),
// at its place on the page, at most PNG_WIDTH wide.  Only figures: the
// colorbars and legends are in the sidebar.
""" + _companion.CAPTURE_PNG_JS + """// close() (2026-12-06): the picture a pending snapshot would carry, now
// (COMPANION_PAGE_JS calls it before parking the GUI)
function flushPicture() {
    if (st.timer) { clearTimeout(st.timer); sendSnapshot(); }
}
function sendSnapshot() {
    st.timer = null;
    if (st.restoring) return;
    const G = gridApi();
    if ((window.__cvBusyN || 0) > 0 || (G && G.state().playing)) { schedule(); return; }
    let s;
    try { s = snapshot(); } catch (e) { console.warn('[visplot] page snapshot failed:', e); return; }
    ctrl.send(SNAP_ID, s);
}
function schedule() {
    if (st.restoring) return;
    clearTimeout(st.timer);
    st.timer = setTimeout(sendSnapshot, 1500);
}
// Every exchange with the kernel schedules a snapshot: each comm's send is
// wrapped (not the connection-state poll's, which runs while busy).
for (const m of doc._all_models.values()) {
    if (!(m.type || '').endsWith('.Comm') || m === snap_skip_comm || m.__cvSnapWrapped) continue;
    const orig = m.send.bind(m);
    m.__cvSnapWrapped = true;
    m.send = function (mid, msg, cb) {
        if (mid === SNAP_ID || mid === REATTACH_ID) return orig(mid, msg, cb);
        if (!cb) { const r = orig(mid, msg); schedule(); return r; }
        return orig(mid, msg, function (resp) {
            try { return cb(resp); } finally { schedule(); }
        });
    };
}
function applyModels(models) {
    for (const [id, props] of Object.entries(models || {})) {
        const m = modelAt(id);
        if (!m) continue;
        const v = {};
        for (const [p, val] of Object.entries(props)) {
            if (p === 'tabs') v.tabs = (val || []).map(modelAt).filter((x) => x);
            else v[p] = val;
        }
        try { m.setv(v); } catch (e) { console.warn('[visplot] restoring', m.type, Object.keys(v), e); }
    }
}
function applyRanges(ranges) {
    for (const [id, r] of Object.entries(ranges || {})) {
        const m = modelAt(id);
        if (!m) continue;
        try {
            m.setv({reset_start: r.reset_start, reset_end: r.reset_end});
            m.setv({start: r.start, end: r.end});
        } catch (e) { console.warn('[visplot] restoring a range', e); }
    }
}
function finish(s) {
    setTimeout(function () {
        if (plot_btn && s.plot_btn) plot_btn.button_type = s.plot_btn;
        st.restoring = false;
        window.__cvRestoring = false;
    }, 100);
}
// Globals, then sources, then properties (twice: a callback may set another).
function applyParts(s) {
    try {
        for (const [k, v] of Object.entries(s.globals || {})) window[k] = v;
        for (const [id, d] of Object.entries(s.sources || {})) {
            const src = modelAt(id);
            if (src) src.data = Object.assign({}, src.data, d);
        }
        applyModels(s.models);
        applyModels(s.models);
    } catch (e) { console.warn('[visplot] restoring the page failed:', e); }
}
function fits(s) {
    return s && s.format === 'cubevis.visplot.page' && s.version === 2 && s.structure === STRUCTURE;
}
// Ranges, then the grid's page, then done (finish).
function afterPanels(s, hasGrid) {
    // The grid's page last: the properties' callbacks (the Layout buttons,
    // Rows / Cols) draw pages of their own, so it waits for them to finish.
    function gridPage(G, n) {
        const busy = G.state().loading || (window.__cvBusyN || 0) > 0;
        if (busy && n < 100) { setTimeout(function () { gridPage(G, n + 1); }, 200); return; }
        Promise.resolve(G.goto(s.grid.page, s.grid.viewport))
            .catch(function (e) { console.warn('[visplot] grid page', e); })
            .finally(function () { finish(s); });
    }
    let later = false;
    try {
        applyRanges(s.ranges);
        const G = gridApi();
        if (G && hasGrid && s.grid && (s.grid.page || s.grid.viewport)) {
            later = true;
            setTimeout(function () { gridPage(G, 0); }, 300);
        }
    } finally { if (!later) finish(s); }
}
// A page loaded again while its plotter lives (case A): the kernel has the
// plot, so it is drawn from the kernel's answer, not plotted.
function restore(r) {
    const s = r.snapshot;
    if (!fits(s)) return;
    st.restoring = true;
    window.__cvRestoring = true;
    st.committed = s.committed || null;       // carried on to later snapshots
    applyParts(s);
    try { cvPlotResponse(r, true, function () { afterPanels(s, !!r.grid); }, {restore: true}); }
    catch (e) { console.warn('[visplot] redrawing the panels failed:', e); afterPanels(s, !!r.grid); }
}
// A cell run again (case C): a new plotter, nothing plotted.  The page as
// the last Plot sent it is set and plotted, then the page as it last was
// (choices staged since, live changes, zoom, the grid's page) is put back.
function restoreSaved(s) {
    if (!fits(s)) {
        ctrl.send(REATTACH_ID, {restored: s && s.structure !== STRUCTURE ? 'structure' : 'format'});
        return;
    }
    st.restoring = true;
    window.__cvRestoring = true;
    st.committed = s.committed || null;
    const rest = function () {
        window.__cvRestoring = true;
        applyParts(s);
        afterPanels(s, true);
        ctrl.send(REATTACH_ID, {restored: 'ok'});
    };
    if (!s.committed) { rest(); return; }
    applyParts(s.committed);
    // plot what the last Plot sent: doPlot's own path, told when it is drawn
    window.__cvRestoring = false;
    window.__cvPlotSent = false;
    window.__cvPlayStepDone = function () { setTimeout(rest, 300); };
    try { doPlot(false); } catch (e) { console.warn('[visplot] plotting the saved view failed:', e); }
    if (!window.__cvPlotSent) { window.__cvPlayStepDone = null; rest(); }
    else window.__cvRestoring = true;
}
""" + _COMPANION_PAGE_JS + """st.base = captureModels();
ctrl.send(REATTACH_ID, {}, function (r) {
    if (!r || !['ok', 'none', 'restore'].includes(r.status)) return;   // no plotter
    hideCompanion();
    st.png = !!r.companion;
    if (r.status === 'ok' && r.snapshot) restore(r);
    else if (r.status === 'restore' && r.saved) restoreSaved(r.saved);
    else if (st.png) schedule();        // a first display: a first picture
});
})();
"""

# One panel's staged gear settings as the payload Plot sends for it
# (2026-12-05: moved out of doPlot, unchanged, for vispanel's Apply too):
# buildPanelPayload(...) from the slot's gear widgets, buildColorizeArray for
# a scatter's colorize layers, and rasterConflict -- the raster Y/X rule that
# refuses to send a raster with an impossible pair.
_PANEL_PAYLOAD_JS = """
    function buildColorizeArray(colorize_handles) {
        // Part 5 (2026-09): one entry per scatter layer -- either null
        // ("stays continuous", the default) or
        // {coloring: 'categorical', colorize_axis: <name>,
        //  excluded_categories: [...], category_priority: <name>} -- read
        // from colorize_controls()'s own staged widgets
        // (mode_group/axis_select/priority_select/checklists), the
        // same way sx_sel.value/sy_sel.value are read below. Nothing is
        // sent live when these widgets change (see
        // VisibilityScatter.colorize_controls()'s docstring for why) --
        // this is the ONE place their current values actually leave the
        // browser, exactly like every other staged control here.
        return colorize_handles.map(function(h) {
            if (h.mode_group.active === 2) {
                // Part 6 (2026-09): "Statistical" -- colored by each
                // sample's per-baseline Z-Score. Carries no axis/
                // category state at all (it reuses the ordinary
                // continuous scaling controls), so the entry is just
                // the mode itself.
                return {coloring: 'statistical'};
            }
            if (h.mode_group.active !== 1) {
                return null;  // continuous -- explicit null, not omitted,
                               // so a layer switched back from categorical
                               // is unambiguous rather than "unspecified".
            }
            const axis_name = h.axis_select.value;
            const entry = h.checklists[axis_name];
            if (!entry) {
                return null;  // defensive only -- axis_select.value should
                               // always be one of h.checklists' own keys.
            }
            // entry = [CheckboxGroup, wrapper Column] (see
            // VisibilityScatter.colorize_controls): `tags` holds the RAW
            // category values (labels are display-only), `active` the
            // checked indices.  Unchecked = excluded.
            const group = entry[0];
            const values = group.tags;
            const selected = new Set(group.active);
            const excluded = [];
            for (let i = 0; i < values.length; i++) {
                if (!selected.has(i)) {
                    excluded.push(values[i]);
                }
            }
            // Part 5a: how a pixel shared by several categories is
            // resolved ("rarest" | "majority") -- staged like the rest.
            return {coloring: 'categorical', colorize_axis: axis_name,
                    excluded_categories: excluded,
                    category_priority: h.priority_select.value,
                    // Part 5b: what unchecked values do -- "hide" | "gray".
                    excluded_display: h.display_select.value};
        });
    }

    function buildPanelPayload(kind_switch, ry_sel, rx_sel, rq_sel, sx_sel, sy_sel,
                                colorize_handles, ra_sel, rd_sel, rt_sel, rc_sel,
                                rb_sel, rm_sel, sat_sel, sac_sel, sam_sel,
                                sd_sel, st_sel, sc_sel, rk_sel, tg_sel, stg_sel,
                                fg_sel, sfg_sel, smir_cb) {
        if (kind_switch.active === 0) {
            return {kind: 'raster', y: ry_sel.value, x: rx_sel.value, qty: rq_sel.value,
                    averaging: ra_sel.value, detrend: rd_sel.value,
                    twin: rt_sel.value, cwin: rc_sel.value,
                    baseline_order: rb_sel ? rb_sel.value : null,
                    baseline_combine: rm_sel ? rm_sel.value : null,
                    raster_corr: rk_sel ? rk_sel.value : null,
                    time_gaps: tg_sel ? tg_sel.value : null,
                    freq_gaps: fg_sel ? fg_sel.value : null};
        } else {
            return {kind: 'scatter', x: sx_sel.value, y: sy_sel.value,
                     colorize: buildColorizeArray(colorize_handles),
                     detrend: sd_sel.value, twin: st_sel.value, cwin: sc_sel.value,
                     avg_time: sat_sel ? sat_sel.value : null,
                     avg_chan: sac_sel ? sac_sel.value : null,
                     averaging: sam_sel ? sam_sel.value : null,
                     time_gaps: stg_sel ? stg_sel.value : null,
                     freq_gaps: sfg_sel ? sfg_sel.value : null,
                     // uvcoverage slice 2: the mirror points, with U / V
                     uv_mirror: smir_cb ? !!smir_cb.active : null};
        }
    }
""" + _RASTER_AXES_RULE_JS + """
    function rasterConflict(kind_switch, ry_sel, rx_sel) {
        return kind_switch.active === 0 && rasterAxesProblem(ry_sel.value, rx_sel.value) !== null;
    }
"""

# One panel's part of a Plot answer (2026-12-05): cvPlotResponse calls it for
# Panels A and B (it was written out there twice), vispanel's Apply for its one
# panel.  cvApplyPanel(p, h, hide): p is resp.panels[id]; h names the panel's
# models -- {raster,scatter}_{fig,img,state,cmap_sync,cursor,layout},
# raster_colorbar, scatter_colorbar, scatter_legend, title_size_one/_two,
# cursor_placeholder, name; hide: this slot is the hidden one ("One" layout).
_APPLY_PANEL_JS = """
        // Show the kind that rendered, hide the other (both hidden when
        // this slot is the hidden one in "One" layout).  A figure that
        // replaces the other kind adopts that figure's size: layout_js
        // only ever resizes the *visible* kind's figure, so the newly
        // shown one otherwise comes up at whatever size it was built
        // with -- e.g. a scatter shown full-width in "One" layout became
        // a small raster after Scatter -> Raster.
        function cvShowKind(rLayout, sLayout, rFig, sFig, kind, hide) {
            const prev = rLayout.visible ? rFig : (sLayout.visible ? sFig : null);
            const next = (kind === 'raster') ? rFig : sFig;
            if (!hide && prev && prev !== next) {
                next.width  = prev.width;
                next.height = prev.height;
            }
            if (hide) {
                // What a slot hidden by "One" shows when Swap brings it
                // back (swap_js).
                window.__cvHiddenKind = window.__cvHiddenKind || {};
                window.__cvHiddenKind[rLayout.id] = kind;
            }
            rLayout.visible = !hide && (kind === 'raster');
            sLayout.visible = !hide && (kind === 'scatter');
        }

        // An axis drawn in whole positions (a raster's Baseline axis:
        // the state's x_cat / y_cat hold its tick texts) has labels
        // only at whole numbers, so keep its ticks there once zoomed
        // in; every other axis is left free.  Python sets the same
        // thing when the figure is built (VisibilityPlot._build); this
        // keeps it right when the axes change afterwards.
        function cvIntegerTicks(fig, state) {
            try {
                const d = state.data;
                const utcMode = (d['time_labels'] || ['elapsed'])[0] === 'utc';
                const apply = (axes, cat, isTime) => {
                    for (const a of (axes || [])) {
                        const t = a ? a.ticker : null;
                        if (!t || t.min_interval === undefined) continue;
                        const want = (cat && cat[0]) ? 1 : 0;
                        if (t.min_interval !== want) t.min_interval = want;
                        // HRS A0: a UTC time axis ticks on whole
                        // seconds / minutes / hours (base 60).
                        if (t.base !== undefined) {
                            const utc = utcMode && isTime && isTime[0];
                            const b = utc ? 60 : 10;
                            if (t.base !== b) {
                                t.base = b;
                                t.mantissas = utc ? [1, 2, 5, 10, 15, 20, 30] : [1, 2, 5];
                            }
                        }
                        // Every label when there are few (an antenna
                        // matrix, HRS H7; a small array's baselines).
                        if (t.desired_num_ticks !== undefined) {
                            const n = (cat && cat[0]) ? cat[0].length : 0;
                            const dn = (n > 0 && n <= 30) ? n : 6;
                            if (t.desired_num_ticks !== dn) t.desired_num_ticks = dn;
                        }
                    }
                };
                apply([...(fig.below || []), ...(fig.above || [])], d['x_cat'], d['x_is_time']);
                // Every x label shown and longer than 3 characters (the
                // antenna names of the matrix): upright, or they collide.
                // Same rule as visibility_plot.x_label_orientation.
                const xc = (d['x_cat'] && d['x_cat'][0]) ? d['x_cat'][0] : null;
                const up = (xc && xc.length > 0 && xc.length <= 30 &&
                            Math.max(...xc.map(s => String(s).length)) > 3);
                for (const a of [...(fig.below || []), ...(fig.above || [])]) {
                    if (!a || a.major_label_orientation === undefined) continue;
                    const o = up ? 'vertical' : 'horizontal';
                    if (a.major_label_orientation !== o) a.major_label_orientation = o;
                }
                apply([...(fig.left || []), ...(fig.right || [])], d['y_cat'], d['y_is_time']);
            } catch (e) {
                console.warn('[visplot] cvIntegerTicks failed', e);
            }
        }
// cvApplyPanel: the kind that rendered (resp.panels[id].kind) decides which
// of the slot's figure / image source / state source are updated.
// A uv plot's ranges (uvcoverage slice 2): (x0..x1, y0..y1), centred on
// (0, 0), widened on the narrower side so that one unit is as many pixels
// across as up in the frame as drawn -- Python renders for a size it was
// told, which a figure shown for the first time does not report.  null
// when the frame has no size yet (the ranges are then used as sent).
function cvEqualScale(fig, x0, x1, y0, y1) {
    try {
        const v = Bokeh.index.find_one_by_id(fig.id);
        const bb = v && v.frame ? v.frame.bbox : null;
        const w = bb ? bb.width : 0, h = bb ? bb.height : 0;
        if (!(w > 0 && h > 0) || !(x1 > x0) || !(y1 > y0)) return null;
        const u = Math.max((x1 - x0) / w, (y1 - y0) / h);
        const cx = (x0 + x1) / 2, cy = (y0 + y1) / 2;
        return [cx - u * w / 2, cx + u * w / 2, cy - u * h / 2, cy + u * h / 2];
    } catch (e) { return null; }
}
function cvApplyPanel(p, h, hide) {
        if (!p) return;
        const kind  = (p.kind === 'scatter') ? 'scatter' : 'raster';
        const R     = (kind === 'raster');
        const fig   = R ? h.raster_fig   : h.scatter_fig;
        const img   = R ? h.raster_img   : h.scatter_img;
        const state = R ? h.raster_state : h.scatter_state;

        // _state_source (full_x0/agg_n_x/...) -- without this, FlagTool
        // keeps computing its 1:1 zoom target from whatever full_x0/agg_n_x
        // were current as of the last time this ran, silently stale after
        // any axis change.
        if (p.state != null) { state.data = p.state; }

        // Color-scaling controls (colormap_sync, 2026-11-18): the
        // histogram, min/max lines and fields and the scaling dropdown
        // follow what was just drawn.  Each set of controls has its own
        // sync source; writing it runs colormap_sync.APPLY_JS.
        try {
            const srcs = R ? h.raster_cmap_sync : h.scatter_cmap_sync;
            if (Array.isArray(p.cmap)) {
                for (let i = 0; i < p.cmap.length && i < (srcs || []).length; i++) {
                    if (srcs[i] && p.cmap[i]) srcs[i].data = {state: [p.cmap[i]]};
                }
            }
        } catch (e) { console.warn('[visplot] color controls refresh failed:', e); }

        if (p.state != null) { cvIntegerTicks(fig, state); }

        try {
            if (p.image != null) {
                img.data['image'] = [p.image];
            }
            if (p.x0 == null && Array.isArray(p.image_extent) && p.image_extent.length === 4) {
                // Axes unchanged: the ranges (the zoom) stay, and the
                // picture goes where Python drew it (issue #48).
                const e = p.image_extent;
                img.data['x']  = [e[0]];
                img.data['y']  = [e[2]];
                img.data['dw'] = [e[1] - e[0]];
                img.data['dh'] = [e[3] - e[2]];
            }
            if (p.x0 != null) {
                img.data['x']  = [p.x0];
                img.data['y']  = [p.y0];
                img.data['dw'] = [p.x1 - p.x0];
                img.data['dh'] = [p.y1 - p.y0];
                // A uv plot: one scale on both axes for the frame as drawn
                // (uvcoverage slice 2); the picture keeps its place.
                const rr = (p.equal_scale ? cvEqualScale(fig, p.x0, p.x1, p.y0, p.y1) : null)
                           || [p.x0, p.x1, p.y0, p.y1];
                fig.x_range.start = rr[0]; fig.x_range.end = rr[1];
                fig.y_range.start = rr[2]; fig.y_range.end = rr[3];
                fig.x_range.reset_start = rr[0]; fig.x_range.reset_end = rr[1];
                fig.y_range.reset_start = rr[2]; fig.y_range.reset_end = rr[3];
            }
            // Single emit *after* image and x/y/dw/dh are both settled — a
            // ColumnDataSource.data mutation is a plain dict write and does
            // not itself notify the renderer (no Bokeh server here to sync
            // that automatically), so emitting between the two blocks above
            // redrew the glyph with the new image but the still-stale
            // x/y/dw/dh box from the previous axes, positioning the correct
            // pixels outside the new viewport (all black) even though
            // fig's ranges/labels/title (driven by their own property
            // setters, not this CDS) updated correctly. Always emit here —
            // panel 0's image is always sent, even when axes are
            // unchanged, to keep the hover renderer active.
            if (p.image != null) {
                img.change.emit();
            }
            if (p.x_label != null) fig.below[0].axis_label = p.x_label;
            if (p.y_label != null) fig.left[0].axis_label  = p.y_label;
            // A title going from one line to two (or back) left a strip of
            // the old one painted in a strip above the new (2026-10-11;
            // Darrell's "clipped fragment above the title"), redrawn by
            // every repaint until the panels round the plot are laid out
            // again.  Nudging the top border does that; a window 'resize'
            // event, invalidate_layout() or hiding the title for a frame
            // did not, reliably (checked pixel by pixel headlessly).
            if (p.title != null &&
                    (String(fig.title.text || '').indexOf(String.fromCharCode(10)) >= 0) !==
                    (p.title.indexOf(String.fromCharCode(10)) >= 0)) {
                const _f = fig;
                const _nudge = function() {
                    try {
                        const b = (_f.min_border_top == null) ? 5 : _f.min_border_top;
                        _f.min_border_top = b + 1;
                        requestAnimationFrame(function() { _f.min_border_top = b; });
                    } catch (e) {}
                };
                setTimeout(_nudge, 300);
                setTimeout(_nudge, 1500);
            }
            if (p.title   != null) fig.title.text           = p.title;
            // A long title arrives on two lines (visibility_plot.wrap_title);
            // show those a little smaller.  fromCharCode(10) rather than a
            // newline escape, which this Python string would turn into a
            // real line break inside the JavaScript.
            if (p.title != null)
                fig.title.text_font_size =
                    (p.title.indexOf(String.fromCharCode(10)) >= 0) ? h.title_size_two : h.title_size_one;
            // Reset this panel's cursor readout (2026-10-05).  A title in
            // the response means the panel was really re-queried (axes,
            // quantity, averaging, selection...), so whatever the readout
            // says describes the previous plot -- e.g. "Amplitude: ..."
            // left under a panel now showing Phase RMS.  Only the panel
            // that was replotted, and only the kind that rendered.  The
            // next mouse move over the plot fills it in again; the cursor
            // Div has no js_on_change hook (info_panel.wire_info_display),
            // so this triggers nothing else.
            if (p.title != null) {
                const cur0 = (kind === 'raster') ? h.raster_cursor
                                                    : h.scatter_cursor;
                if (cur0) cur0.text = h.cursor_placeholder;
            }

            // Reveal whichever of this slot's two layout objects matches
            // what actually rendered, hide the other — the visibility-
            // toggling mechanism _build_plot_area() sets up (both are
            // already children of the container; a hidden LayoutDOM
            // child takes no space, same as "One" mode's pos1 already
            // relied on before this chunk). Only touched when a panel
            // response actually arrived, so a request that only updated
            // the other slot doesn't needlessly re-toggle this one.
            {
                cvShowKind(h.raster_layout, h.scatter_layout,
                           h.raster_fig, h.scatter_fig,
                           kind, hide);
            }
            // Legend / colorbar, applied exactly like image/state above:
            // Python setting a Div's text does nothing in the browser (no
            // live Bokeh server), so the response is read back out here.
            // Only .text is written -- each Div carries a
            // js_on_change("text") hook (info_panel.wire_info_display)
            // that re-derives which of cursor/legend/colorbar is showing.
            // A raster has a colorbar only; a scatter has both.
            {
                if (kind === 'scatter') {
                    if (p.legend_html != null)
                        h.scatter_legend.text = p.legend_html;
                    if (p.colorbar_html != null)
                        h.scatter_colorbar.text = p.colorbar_html;
                } else if (p.colorbar_html != null) {
                    h.raster_colorbar.text = p.colorbar_html;
                }
            }
        } catch(e) { console.warn((h.name || 'panel') + ' update failed:', e); }

}
"""

# vispanel's page (panel mode, 2026-12-05): the companion's two rules and
# nothing else -- no snapshot or reattach: the picture is drawn by the kernel
# (VisibilityPlotter._refresh_panel_companion) and a run of the cell again
# restores what matters from its arguments.  Once the plotter answers on the
# control pipe (_handle_reattach: "none" in panel mode) the picture is hidden;
# with no plotter the dead GUI is (hideStaleGui).  Args: ctrl, ids, snap_key.
_PANEL_PAGE_JS = """
(function () {
const doc = ctrl.document;
if (!doc || doc.__cvPanelPage) return;
doc.__cvPanelPage = true;
""" + _COMPANION_PAGE_JS + """
ctrl.send(ids['reattach'], {}, function (r) {
    if (!r || !['ok', 'none', 'restore'].includes(r.status)) return;   // no plotter
    hideCompanion();
});
})();
"""

# vispanel's Apply (step 4, 2026-12-05): the gear's staged settings for its
# one panel, sent as a Plot of that panel only (no selection: the cell's
# stays), the answer drawn with cvApplyPanel.  Args: ctrl, ids, slot_id,
# kind_switch, rw / sw (the raster / scatter widgets, as visplot's gear
# builds them), h (cvApplyPanel's handles), status_div.  Prepended:
# _CV_SET_BUSY_JS, _PANEL_PAYLOAD_JS, _APPLY_PANEL_JS.
_PANEL_APPLY_JS = """
if (rasterConflict(kind_switch, rw.y_sel, rw.x_sel)) {
    status_div.text = '\u26a0 ' + rasterAxesProblem(rw.y_sel.value, rw.x_sel.value);
    return;
}
const payload = buildPanelPayload(
    kind_switch, rw.y_sel, rw.x_sel, rw.q_sel, sw.x_sel, sw.y_sel, sw.colorize_handles,
    rw.avg_sel, rw.detrend_sel, rw.twin_sel, rw.cwin_sel, rw.border_sel, rw.bcombine_sel,
    sw.avg_time_sel, sw.avg_chan_sel, sw.avg_mode_sel, sw.detrend_sel, sw.twin_sel,
    sw.cwin_sel, rw.corr_sel, rw.tgaps_sel, sw.tgaps_sel, rw.fgaps_sel, sw.fgaps_sel,
    sw.mirror_cb);
// render at the size of the figure on screen (the kind may change)
const f = h.raster_layout.visible ? h.raster_fig : h.scatter_fig;
if (f && f.inner_width > 0 && f.inner_height > 0) { payload.w = f.inner_width; payload.h = f.inner_height; }
window.__cvSetBusy(true);
const sent = cvPanelSig(kind_switch, rw, sw);
const panels = {}; panels[slot_id] = payload;
ctrl.send(ids['plot'], {panels: panels}, function (resp) {
    window.__cvSetBusy(false);
    if (!resp || resp.status === 'error') {
        status_div.text = '\u26a0 ' + ((resp && (resp.notify_text || resp.status_text || resp.message)) || 'no reply');
        return;
    }
    cvApplyPanel(resp.panels ? resp.panels[slot_id] : null, h, false);
    if (resp.status_text) status_div.text = resp.status_text;
    // drawn: what was sent is now what is shown (a change made while the
    // answer was on its way keeps Apply orange)
    apply_btn.__cvApplied = sent;
    cvPanelPending(apply_btn, kind_switch, rw, sw);
});
"""

# vispanel's Apply turns orange while what it would send differs from what
# it last sent (2026-12-06): the payload holds only the kind shown, so
# settings of the other kind count again only when it is switched to, and
# switching back undoes the mark.  apply_btn.__cvApplied is the payload last
# sent (or shown at load: _PANEL_APPLIED_INIT_JS); a change to any control
# Apply reads re-runs _PANEL_PENDING_JS.
_PANEL_SIG_JS = """
function cvPanelSig(kind_switch, rw, sw) {
    return JSON.stringify(buildPanelPayload(
        kind_switch, rw.y_sel, rw.x_sel, rw.q_sel, sw.x_sel, sw.y_sel, sw.colorize_handles,
        rw.avg_sel, rw.detrend_sel, rw.twin_sel, rw.cwin_sel, rw.border_sel, rw.bcombine_sel,
        sw.avg_time_sel, sw.avg_chan_sel, sw.avg_mode_sel, sw.detrend_sel, sw.twin_sel,
        sw.cwin_sel, rw.corr_sel, rw.tgaps_sel, sw.tgaps_sel, rw.fgaps_sel, sw.fgaps_sel,
        sw.mirror_cb));
}
function cvPanelPending(apply_btn, kind_switch, rw, sw) {
    const now = cvPanelSig(kind_switch, rw, sw);
    if (apply_btn.__cvApplied == null) apply_btn.__cvApplied = now;
    apply_btn.button_type = (now === apply_btn.__cvApplied) ? 'success' : 'warning';
}
"""
_PANEL_APPLIED_INIT_JS = """
apply_btn.__cvApplied = cvPanelSig(kind_switch, rw, sw);
apply_btn.button_type = 'success';
"""
_PANEL_PENDING_JS = """
cvPanelPending(apply_btn, kind_switch, rw, sw);
"""

# vispanel's "Save my defaults…" (step 4): the panel group only (source
# "standalone"); what only the page knows is the panel's kind and gaps.
_PANEL_SAVE_PREFS_JS = """
const raster = kind_switch.active === 0;
const tg = raster ? rw.tgaps_sel : sw.tgaps_sel, fg = raster ? rw.fgaps_sel : sw.fgaps_sel;
const ps = {}; ps[slot_id] = {kind: raster ? 'raster' : 'scatter',
                             time_gaps: tg ? tg.value : null, freq_gaps: fg ? fg.value : null,
                             pin: null};
const gui = {panels: ps, order: [slot_id], open_slot: slot_id, last_slot: slot_id};
ctrl.send(ids['save_prefs'], {source: 'standalone', slot: slot_id, gui: gui,
                              path: path_input.value || null}, function (resp) {
    if (resp && resp.status === 'ok' && resp.path) path_input.value = resp.path;
    status_div.text = !resp ? '\u26a0 Not saved: no reply'
                    : (resp.status === 'ok' ? '\u2713 ' : '\u26a0 ') + (resp.message || '');
});
"""

# Grid layout (gridplot G2) -------------------------------------------------
#
# window.__cvGridLayout(on): show the grid instead of the plot area (or the
# reverse), called by the Layout buttons and the presets.  Showing it again
# after a drill-down puts the sidebar back to the selection the grid was
# drawn with, so the next Plot in Grid iterates over that, not the one cell.
_GRID_LAYOUT_JS = """
window.__cvGridLayout = function (on) {
    if (on && grid_area.children.length === 0) grid_area.children = [grid_container];
    grid_area.visible = !!on;
    plot_area.visible = !on;
    for (const p of grid_parts) p.visible = !!on;
    // Panels A and B are not shown in Grid, nor their gear columns (issue
    // #50: they are beside the panels, in the plot area, which is hidden);
    // a column open when Grid is chosen is open again when it is left.
    if (!on) {
        // playback is the grid's: it stops when the grid is left
        for (const k in (window.__cvGrid || {})) if (window.__cvGrid[k].stop) window.__cvGrid[k].stop();
        for (const k in (window.__cvGrid || {}))
            if (window.__cvGrid[k].shown) window.__cvGrid[k].shown(false);
        // Plots in Grid draw only the grid (gridplot G3): the panels are
        // drawn now, for the selection the grid was drawn with.
        if (window.__cvPanelsStale && window.__cvDoPlot) {
            window.__cvPanelsStale = false;
            setTimeout(() => window.__cvDoPlot(false), 0);
        }
        return;
    }
    // the grid's room is known now that it is shown: cells to fit it; then
    // Python catches up with flags added or committed meanwhile (a cell
    // drilled into) and the page is drawn again if it is out of date
    setTimeout(() => {
        for (const k in (window.__cvGrid || {})) {
            window.__cvGrid[k].refit();
            if (window.__cvGridDrawn && window.__cvGrid[k].shown) window.__cvGrid[k].shown(true);
        }
    }, 50);
    // Nothing drawn in the grid yet: plot, as pressing Plot in Grid would
    // (2026-11-11: Grid alone showed empty cells until Plot was pressed).
    if (!window.__cvGridDrawn && grid_plot) {
        window.__cvGridDrawn = true;
        setTimeout(() => grid_plot.execute(grid_plot, {}), 0);
    }
    const sv = window.__cvGridSavedSel;
    if (!sv) return;
    window.__cvGridSavedSel = null;
    try {
        ant_src.selected.indices = sv.ant; bl_src.selected.indices = sv.bl;
        spw_src.selected.indices = sv.spw;
        if (field_sel) field_sel.value = sv.field;
        if (scan_inp) scan_inp.value = sv.scan;
        corr_cbg.active = sv.corr;
        if (ant_mode && sv.mode != null) ant_mode.active = sv.mode;
    } catch (e) { console.warn('grid: restoring the selection failed:', e); }
};
"""

# A grid cell tapped (GridView's drill_js; after doPlot's code): the sidebar
# set to the cell's selection -- as the Prev / Next steppers set it -- and
# the cell plotted in the full panel, One layout.  cb_obj is the drill
# response, {text, select}.
_GRID_DRILL_JS = """
const sel = cb_obj && cb_obj.select;
if (sel) {
    if (!window.__cvGridSavedSel) window.__cvGridSavedSel = {
        ant: Array.from(ant_src.selected.indices || []),
        bl: Array.from(bl_src.selected.indices || []),
        spw: Array.from(spw_src.selected.indices || []),
        field: field_sel ? field_sel.value : null,
        scan: scan_inp ? scan_inp.value : '',
        corr: Array.from(corr_cbg.active || []),
        mode: ant_mode ? ant_mode.active : null};
    if (sel.baselines) {
        const a1 = bl_src.data['ant1'] || [], a2 = bl_src.data['ant2'] || [], rows = [];
        for (const p of sel.baselines)
            for (let i = 0; i < a1.length; i++)
                if ((a1[i] === p[0] && a2[i] === p[1]) || (a1[i] === p[1] && a2[i] === p[0])) {
                    rows.push(i); break;
                }
        bl_src.selected.indices = rows;
        ant_src.selected.indices = [];
    }
    if (sel.antenna) {
        const i = (ant_src.data['name'] || []).indexOf(sel.antenna);
        ant_src.selected.indices = i >= 0 ? [i] : [];
        bl_src.selected.indices = [];
        if (ant_mode) ant_mode.active = 0;          // Either end
    }
    if (sel.spw != null) {
        const ids = (spw_src.data['ident'] || []).map(String);
        const i = ids.indexOf(String(sel.spw));
        if (i >= 0) spw_src.selected.indices = [i];
    }
    if (sel.field && field_sel) field_sel.value = sel.field;
    if (sel.scan && scan_inp) scan_inp.value = String(sel.scan);
    if (sel.correlation) {
        const i = corr_cbg.labels.indexOf(sel.correlation);
        if (i >= 0) corr_cbg.active = [i];
    }
    // The panel One shows becomes the cell (gridplot G3): the grid's panel
    // as last plotted, its color scaling sent with this Plot and shown in
    // the panel's color controls (without sending: Plot applies it).
    const _pi = (display_order_source.data['order'][0] || [0, 1])[0];
    const _pw = panel_tabs[_pi];
    if (cb_obj.panel) cvSetPanelTab(_pw, cb_obj.panel);
    const _col = cb_obj.color;
    if (_col && _col.scaling) {
        window.__cvDrillColor = {id: [panel0_id, panel1_id][_pi], color: _col};
        // Quietly (colormap_sync.quiet_set_js): a flag cleared in
        // `finally` is already clear when the asynchronous CustomJS runs.
        try { """ + _cms_sync.quiet_set_js("_pw.cm_scale", "_col.scaling") + """ } catch (e) {}
        const _fmt = v => (v == null || !isFinite(v)) ? null : String(parseFloat(Number(v).toPrecision(6)));
        for (const [k, v] of [['cm_alpha', _col.alpha], ['cm_gamma', _col.gamma],
                              ['cm_min', _col.vmin], ['cm_max', _col.vmax]]) {
            const t = _fmt(v);
            if (_pw[k] && t != null) try { _pw[k].value = t; } catch (e) {}
        }
    }
    window.__cvPanelsStale = false;               // this Plot draws them
    layout_rbg.active = 0;                        // One: the cell, full size
    doPlot(false);
}
"""


# Play with every cell on one page (2026-11-13; Darrell: narrowed to one
# plot, Play should play the baselines): GridView's ``play_outer`` hook.
# What is played is the axis being stepped (see cvPlayAxis: the one with a
# ▶, else the one with exactly one row ticked, else the most specific with
# rows to step), each step its Next and a quiet Plot (doPlot with no busy
# overlay, so Pause stays clickable).
# Without Loop, playback stops at the last one and the sidebar is put back
# as it was before that last step.  cb_obj is the grid's JS API.
_GRID_PLAY_JS = """
const LABELS = {baseline: 'baselines', antenna: 'antennas', spw: 'spectral windows',
                field: 'fields', scan: 'scans'};
function cvPlayOne(src) {
    return !!(src && src.selected && (src.selected.indices || []).length === 1);
}
function cvPlayFields() {
    return field_sel ? field_sel.options.slice(1).map(o => Array.isArray(o) ? o[0] : o)
                       .filter(v => String(v).indexOf(',') < 0) : [];
}
// Which axis Play animates (2026-11-18, with the ▶ of iteration_subset):
// Play does what Next would, again and again, so it continues the axis
// being stepped --
//   1. the axis with a ▶ (the most specific, if several have one);
//   2. else the axis with exactly one row ticked (as before the ▶);
//   3. else the most specific axis with more than one row to step
//      through: two or more ticked, or (Antenna, Baseline) none ticked,
//      which means all.
const SRC = {baseline: bl_src, antenna: ant_src, spw: spw_src};
function cvPlayCur(axis) {
    return (typeof cvIterCurrent === 'function') ? cvIterCurrent(SRC[axis], axis) : null;
}
function cvPlayTicked(src) { return (src && src.selected && src.selected.indices || []).length; }
function cvPlayRowsWithData(src) {
    const has = (src.data && src.data['has_data']) || null;
    const n = ((src.data && (src.data['name'] || src.data['ant1'])) || []).length;
    let k = 0;
    for (let i = 0; i < n; i++) if (!has || has[i] !== 0) k++;
    return k;
}
function cvPlayScanCur() {
    return (window.__cvScanCur && window.__cvScanCur.scan != null) ? window.__cvScanCur.scan : null;
}
function cvPlayAxis() {
    // Scan has a ▶ too (scan_iteration.py), between Antenna and SPW in
    // how specific it is; it is played only once a scan is current.
    for (const a of ['baseline', 'antenna']) if (cvPlayCur(a) != null) return a;
    if (cvPlayScanCur() != null) return 'scan';
    if (cvPlayCur('spw') != null) return 'spw';
    if (cvPlayOne(bl_src)) return 'baseline';
    if (cvPlayOne(ant_src)) return 'antenna';
    if ((spw_src.data['ident'] || []).length > 1 && cvPlayOne(spw_src)) return 'spw';
    const bt = cvPlayTicked(bl_src), at = cvPlayTicked(ant_src);
    if (bt >= 2 || (bt === 0 && cvPlayRowsWithData(bl_src) > 1)) return 'baseline';
    if (at >= 2 || (at === 0 && cvPlayRowsWithData(ant_src) > 1)) return 'antenna';
    if (cvPlayTicked(spw_src) >= 2) return 'spw';
    const f = cvPlayFields();
    if (f.length > 1 && f.indexOf(field_sel.value) >= 0) return 'field';
    return null;
}
// Where the axis is: its ▶ row, else its one ticked row; -1 before the
// first step.  Rows are stepped in increasing order, so a smaller
// position after a step means it wrapped past the last.
function cvPlayPos(axis) {
    if (axis === 'field') return cvPlayFields().indexOf(field_sel.value);
    if (axis === 'scan') return cvScanPos();
    const c = cvPlayCur(axis);
    if (c != null) return c;
    const t = SRC[axis].selected.indices || [];
    return t.length === 1 ? t[0] : -1;
}
function cvPlaySnapshot() {
    return {ant: Array.from(ant_src.selected.indices || []),
            bl: Array.from(bl_src.selected.indices || []),
            spw: Array.from(spw_src.selected.indices || []),
            field: field_sel ? field_sel.value : null,
            scan: cvPlayScanCur(),
            cur: Object.assign({}, window.__cvIterCur || {})};
}
// Put back the ticks and the ▶ as they were before the last step:
// without Loop, playback stops on the last row.
function cvPlayRestore(s) {
    const same = (a, b) => a.length === b.length && a.every((v, i) => v === b[i]);
    for (const [axis, src, t] of [['antenna', ant_src, s.ant], ['baseline', bl_src, s.bl],
                                  ['spw', spw_src, s.spw]]) {
        if (!same(Array.from(src.selected.indices || []), t)) {
            if (typeof cvIterSetTicks === 'function') cvIterSetTicks(src, axis, t);
            else src.selected.indices = t;
        }
        if (typeof cvIterMark === 'function') cvIterMark(src, axis, s.cur[axis] == null ? null : s.cur[axis]);
    }
    if (field_sel && s.field != null) field_sel.value = s.field;
    if (window.__cvScanCur) { window.__cvScanCur.scan = s.scan; if (typeof cvScanShow === 'function') cvScanShow(); }
    if (window.__cvPlotPending) window.__cvPlotPending(false);   // as last plotted
}
cb_obj.outer = {
    label() { const a = cvPlayAxis(); return a ? LABELS[a] : null; },
    step(loop) {
        const axis = cvPlayAxis();
        if (!axis) return Promise.resolve(false);
        const before = cvPlaySnapshot(), pos = cvPlayPos(axis);
        // Named only when used: a script without scan stepping need not
        // define doIterateScan.
        if (axis === 'scan') doIterateScan(1);
        else ({baseline: doIterateBaseline, antenna: doIterateAntenna,
               spw: doIterateSpw, field: doIterateField})[axis](1);
        const now = cvPlayPos(axis);
        if (now === pos || (now < pos && !loop)) {     // one only, or past the last
            cvPlayRestore(before);
            return Promise.resolve(false);
        }
        return new Promise((res) => {
            window.__cvQuietPlot = true; window.__cvPlayStepDone = res;
            window.__cvPlotSent = false;
            doPlot(false);
            if (!window.__cvPlotSent) {                // refused before sending
                window.__cvQuietPlot = false; window.__cvPlayStepDone = null;
                res(false);
            }
        });
    },
};
"""


def fit_grid_shape(rows: int, cols: int, n: int) -> tuple:
    """Rows x cols is the most a page holds: when all *n* cells fit on
    one page the grid shrinks to fit them (one cell, one plot; four,
    2 x 2; five, 2 x 3), as the browser's grid does (gridplot, 2026-11-12)."""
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


# Panel mode's status line (vispanel), px; its gear's width (step 4).
_PANEL_STATUS_HEIGHT = 22
_PANEL_GEAR_WIDTH = 300

# A panel's gear tool (issue #50, 2026-12-07; _build_gear_column): open or
# close the panel's gear column.  Nothing is sent to Python -- the figure
# beside it is only laid out narrower or wider, with its ranges as they
# were, so it is not drawn again.  Opening notes the panel for "Save my
# defaults…" (window.__cvLastGearSlot, prefs.choose_panel).  Args: col,
# slot_id.
_GEAR_TOGGLE_JS = """
// visplot lays every figure out in both the Side by Side and the Over /
// Under containers, so a toolbar tool has two views and one click runs this
// twice (see _SUMMARY_JS): a second run within the click would close the
// column it just opened.
const now = performance.now();
if (cb_obj.__cvLastRun != null && now - cb_obj.__cvLastRun < 1000) return;
cb_obj.__cvLastRun = now;
col.visible = !col.visible;
if (col.visible) window.__cvLastGearSlot = slot_id;
"""

# Orphaned-twin guards (2026-09; see test_checkbox_guard.py and the comments
# below): with no Bokeh server, a widget's model can get a second view that
# is never rendered yet still receives property changes; Select,
# RadioButtonGroup, DataTable, SlickGrid and CheckboxGroup each threw on
# that.  Seen when the gear tabs were added to a Tabs widget on a gear click
# (2026-09).  The gear columns that replaced the tabs (issue #50) are in the
# page from the start, but they are laid out twice (the Side by Side and the
# Over / Under containers), so the guards are kept: installed at page load
# (_build_layout) and again by doPlot.  Defines
# window.__cvInstallSelectViewGuard(); idempotent.
_VIEW_GUARD_JS = """
if (!window.__cvInstallSelectViewGuard) {
    window.__cvInstallSelectViewGuard = function() {
        // Part 4/5 (2026-09): generalized to also guard RadioButtonGroup
        // and DataTable -- see gear_click_js's identical definition
        // (kept here too for the idempotent-either-script-first reason
        // above) for the full rationale on each.
        // CheckboxGroup (2026-09): the per-axis colorize checklists and
        // the info-display "Cursor readout" checkbox are CheckboxGroups
        // inside dynamically-added gear tabs, so they get the same
        // orphaned twin.  Unlike the guards below, this one CANNOT patch
        // a prototype method that runs later: CheckboxGroupView's
        // `active` handler is an arrow function created inside
        // connect_signals() (Bokeh 3.10), and it iterates
        // `enumerate(this._inputs)` -- _inputs is only assigned in
        // render(), which the orphan never runs, so a click throws
        // "undefined is not iterable".  What CAN be patched is
        // connect_signals() itself: give every view a harmless empty
        // _inputs BEFORE that handler exists (render() replaces it on
        // the real view).  That has to happen before the tab is added,
        // so this block is synchronous, not deferred like the ones
        // below -- possible because the permanent sidebar's
        // correlation CheckboxGroup is always rendered, so an instance
        // to reach the shared prototype through always exists.
        if (!window.__cvCheckboxGroupViewGuarded) {
            try {
                const findCbg = function(v) {
                    if (v.model && v.model.type === 'CheckboxGroup') return v;
                    if (v._child_views) {
                        for (const c of v._child_views.values()) {
                            const f = findCbg(c);
                            if (f) return f;
                        }
                    }
                    return null;
                };
                const roots0 = (window.Bokeh && Bokeh.index)
                    ? (Bokeh.index.roots || Object.values(Bokeh.index)).map(function(e) { return e.model_view || e; })
                    : [];
                let cbg = null;
                for (let i = 0; i < roots0.length && !cbg; i++) cbg = findCbg(roots0[i]);
                if (cbg) {
                    const cproto = cbg.constructor.prototype;
                    const orig_connect = cproto.connect_signals;
                    cproto.connect_signals = function() {
                        if (this._inputs == null) this._inputs = [];
                        return orig_connect.apply(this, arguments);
                    };
                    window.__cvCheckboxGroupViewGuarded = true;
                }
            } catch (e) {
                console.warn('[visplot] CheckboxGroup view guard not installed:', e);
            }
        }
        if (window.__cvSelectViewGuarded && window.__cvRadioButtonGroupViewGuarded &&
            window.__cvDataTableViewGuarded && window.__cvSlickGridStyleGuarded &&
            window.__cvCheckboxGroupViewGuarded) return;
        setTimeout(function() {
            function findView(v, want_type, predicate) {
                if (v.model && v.model.type === want_type &&
                    (!predicate || predicate(v))) return v;
                if (v._child_views) {
                    for (const c of v._child_views.values()) {
                        const found = findView(c, want_type, predicate);
                        if (found) return found;
                    }
                }
                return null;
            }
            const roots = (window.Bokeh && Bokeh.index)
                ? (Bokeh.index.roots || Object.values(Bokeh.index)).map(function(e) { return e.model_view || e; })
                : [];
            if (!window.__cvSelectViewGuarded) {
                let found = null;
                for (let i = 0; i < roots.length; i++) {
                    found = findView(roots[i], 'Select');
                    if (found) break;
                }
                if (found) {
                    const proto = found.constructor.prototype;
                    const orig  = proto._update_value;
                    proto._update_value = function() {
                        if (!this.input_el) return;
                        return orig.apply(this, arguments);
                    };
                    window.__cvSelectViewGuarded = true;
                }
            }
            if (!window.__cvRadioButtonGroupViewGuarded) {
                let found = null;
                for (let i = 0; i < roots.length; i++) {
                    found = findView(roots[i], 'RadioButtonGroup');
                    if (found) break;
                }
                if (found) {
                    const proto = found.constructor.prototype;
                    const orig  = proto._update_active;
                    proto._update_active = function() {
                        if (!this._buttons) return;
                        return orig.apply(this, arguments);
                    };
                    window.__cvRadioButtonGroupViewGuarded = true;
                }
            }
            if (!window.__cvDataTableViewGuarded) {
                let found = null;
                for (let i = 0; i < roots.length; i++) {
                    found = findView(roots[i], 'DataTable');
                    if (found) break;
                }
                if (found) {
                    const proto = found.constructor.prototype;
                    const orig  = proto.updateSelection;
                    proto.updateSelection = function() {
                        if (!this.grid) return;
                        return orig.apply(this, arguments);
                    };
                    const orig_render_table = proto._render_table;
                    proto._render_table = function() {
                        if (!this.wrapper_el) return;
                        return orig_render_table.apply(this, arguments);
                    };
                    window.__cvDataTableViewGuarded = true;
                }
            }
            if (!window.__cvSlickGridStyleGuarded) {
                let found = null;
                for (let i = 0; i < roots.length; i++) {
                    found = findView(roots[i], 'DataTable', function(v) { return !!v.grid; });
                    if (found) break;
                }
                if (found) {
                    const proto = Object.getPrototypeOf(found.grid);
                    const orig  = proto.getColumnCssRules;
                    proto.getColumnCssRules = function(idx) {
                        try {
                            return orig.call(this, idx);
                        } catch (e) {
                            return {left: {style: {}}, right: {style: {}}};
                        }
                    };
                    window.__cvSlickGridStyleGuarded = true;
                }
            }
        }, 0);
    };
}
"""



def _image_extent(img_data) -> "Optional[list]":
    """``[x0, x1, y0, y1]`` of the image in a panel's image source, for a
    Plot answer (issue #48).

    An answer for a panel whose axes did not change leaves the figure's
    ranges alone, so a zoom survives Plot.  It used to leave the image's
    placement alone as well, and the picture was put wherever the
    browser had last drawn one: when that was not where Python drew
    this one, the whole raster was squeezed into the zoomed box -- it
    looked reset to the full view while the axes, and so the next zoom
    and any flagging, stayed zoomed.  With its own extent the picture
    always lands where it was drawn.  ``None`` if the source has none.
    """
    try:
        x0, y0 = float(img_data["x"][0]), float(img_data["y"][0])
        return [x0, x0 + float(img_data["dw"][0]), y0, y0 + float(img_data["dh"][0])]
    except (KeyError, IndexError, TypeError, ValueError):
        return None

class VisibilityPlotter:
    """Combined raster + scatter visibility inspection and flagging tool.

    Parameters
    ----------
    vis : str | None
        Path to the data, MSv2 measurement set or MSv4 / Processing Set:
        the format is detected (on the kernel's host when ``kernel_name``
        is given).  Exactly one of ``vis``, ``ms`` or ``ps`` must be
        supplied.
    ms : str | None
        Path to an MSv2 measurement set.
    ps : str | None
        Path to an MSv4 / Processing Set Zarr store.
    backend : str
        Reduction backend: ``"auto"``, ``"casa6"``, ``"radps"``,
        ``"remote"``, or ``"null"``.  Default ``"auto"``.
    remote_endpoint : str | None
        Required only when ``backend="remote"``.
    kernel_name : str | None
        Kernelspec name (``jupyter kernelspec list``) to run the
        MSv2/MSv4 access and Datashader rendering on, via
        ``cubevis.remote``.  Required when ``backend="remote"``; with
        ``backend="auto"`` (the default) giving it selects the remote
        backend.  ``ms``/``ps`` is then a path on the kernel's host.  The
        same string you'd pass to ``AsyncKernelManager(kernel_name=...)``
        directly — a local kernel (``"python3"``) works for testing the
        remote *path* without an actual cluster.  Construction blocks
        for the whole connect sequence: seconds against a local kernel,
        up to a couple of minutes on first connect to a real
        ``sshpyk``-provisioned cluster kernel.
    field : str
        Field name or integer index string.  Default: first field.
    spw : str
        Comma-separated SPW indices (``"0,1,2,3"``).  Default: all.
    antenna : str
        MSSelection antenna string (comma-separated names or IDs,
        ``!``-prefixed for exclusion -- see ``_parse_antenna_string``'s
        own docstring for the exact supported subset). Wired to
        ``SelectionSpec.antenna_names`` (I-3, 2026-09); Prev/Next in the
        sidebar steps through ``meta.antennas`` in the dataset's own
        order.  ``NAME&NAME`` tokens select exact baselines instead
        (``"DA44&DV19"``, several separated by ``;`` or ``,``), in
        either order; they take precedence over antenna names.  Sets
        what is initially ticked in the sidebar's Antenna and Baseline
        tables.
    scan : str
        Scans, CASA style: ``"1,3,7"``, ``"1~7"``, ``">30"``, ``"!5"``.
        The sidebar's Scan box starts with it.  Text that matches no scan
        raises ``ValueError``.  Default: all.
    timerange : str
        UTC time range, CASA style: ``"2012/11/19/07:37:00~2012/11/19/
        08:00:00"``, ``"07:37:00~08:00"`` (times of day, on the day of the
        data), ``">08:00"``, ``"<08:30"``, ``"08:00:00+00:10:00"`` (start
        and length), ``"1/00:10:00"`` (day number / time, as the time axis
        labels data that cross midnight), or one time (the integration
        around it).  One range.  The Time range box starts with it.
        Default: all.
    uvrange : str
        UV-distance ranges, CASA style: ``"0~50klambda"``, ``"100~300m"``,
        ``">200m"``, ``"<1.5km"``, several with commas; units m, km,
        lambda, klambda, Mlambda, metres if none.  Wavelengths are taken
        at each spectral window's centre frequency, and whole rows (a
        baseline at one time) are in or out.  The UV range box starts
        with it.  Default: all.
    correlation : str
        Comma-separated correlation labels (``"XX,YY"``).  Default: all.
    datacolumn : str
        Visibility column: ``"data"``, ``"corrected"``, or ``"model"``.
    averaging : str
        How raster cells combine the samples they cover: ``"vector"``
        (default; average the complex visibility, then take Amplitude /
        Phase -- Amplitude drops where samples are incoherent) or
        ``"scalar"`` (Amplitude is the mean of the amplitudes, Phase the
        circular mean).  Initial value for every raster panel, and for
        every scatter panel when it averages (``scatter_avg_time`` /
        ``scatter_avg_chan``); each panel's own "Averaging" control
        changes it independently afterwards.
    raster_corr : str
        Which correlation a raster shows: ``"auto"`` (default; the first
        of ``correlation``), ``"parallel"`` (the mean of the parallel
        hands, (XX+YY)/2 or (RR+LL)/2, valid where both are unflagged;
        a flag box on it flags both), or a product such as ``"LL"``
        (read whether ticked or not).  Initial value for every raster
        panel; each panel's "Correlation shown" control changes it.
    baseline_combine : str
        How a raster cell that covers several baselines combines them
        (only where Baseline is not a plot axis, e.g. Time x Channel
        with no single baseline ticked): ``"mean"`` (default; the mean
        of the baselines' amplitudes), ``"median"`` (the middle one:
        what most baselines share, whatever a few bad ones do),
        ``"max"`` (the largest, so interference on a few baselines is
        not diluted by the rest) or
        ``"coherent"`` (the baselines' visibilities are added before the
        amplitude is taken; for a calibrated point source).
        ``averaging`` applies to the samples within each baseline.
        Initial value for every raster panel; each panel's "Baselines
        combined" control changes it afterwards.
    baseline_order : str
        How a raster orders its Baseline axis: ``"number"`` (default; by
        baseline number, as the sidebar's Baseline table lists them) or
        ``"length"`` (shortest first, from the antenna positions; the
        ticks then read the length).  Either way the baselines with data
        are drawn side by side with no holes.  Initial value for every
        raster panel; each panel's "Baseline order" control changes it
        afterwards.
    detrend : bool
        For the Phase RMS and Coherence raster quantities: remove a
        linear phase slope (residual delay along frequency, residual
        rate along time) before the statistic is taken (default
        ``True``).  ``False`` measures the data as they are, slope
        included.  Initial value for every raster panel; each panel's
        "Phase slope" control changes it afterwards.
    stat_time_window : str or float
        Time window the Phase RMS / Coherence statistic is taken within:
        ``"auto"`` (default), ``"off"``, ``"scan"``, or a number of
        seconds.  Where Time is a plot axis every integration shows its
        window's value; where it is not, the windows are pooled into
        each cell.  ``"auto"`` is ``"off"`` in the first case and
        ``"scan"`` in the second.  Windows never span a gap between
        scans.  Initial value for every raster panel; each panel's "Time
        window" control changes it afterwards.
    stat_chan_window : str or int
        Channel window for the same statistic: ``"off"`` (default) or a
        number of channels.  Same rules as ``stat_time_window``.
    scatter_avg_time : str or float
        Scatter points averaged over time, per baseline and correlation:
        ``"off"`` (default, every sample a point), ``"scan"``, or a
        number of seconds (windows from the start of each scan, never
        across a scan boundary).  For a spectrum per scan (with X
        Frequency or Channel).  Amplitude, Phase, Real and Imaginary
        only.  Initial value for every scatter panel; each panel's "Average
        over time" control changes it afterwards.
    scatter_avg_chan : str or int
        Scatter points averaged over channels: ``"off"`` (default), a
        number of channels, or ``"all"`` (one point per spectral window).
        For a time series (with X Time).  Same rules as
        ``scatter_avg_time``.
    scatter_uv_mirror : bool
        With U and V on a scatter's axes (uv coverage), also draw each
        point's mirror at (-u, -v): the same visibility, as imaging uses
        it.  ``True`` (default) or ``False`` (only the measured points, as
        plotms and difmap draw them).  A flag box on a mirror point flags
        the visibility it mirrors.  Initial value for every scatter panel;
        each panel's "Mirror points" control changes it afterwards.
    time_gaps : str | None
        How a Time axis treats the gaps between scans and other breaks in
        the data: ``"shown"`` (default; time to scale) or ``"closed"``
        (the stretches of data side by side, every gap removed; the
        ticks still read the real times).  A raster's Time axis, or a
        scatter's with X Time.  Initial value for every panel; each
        panel's "Time gaps" control changes it afterwards.
        Preference (``None``, the default: see ``prefs``).
    freq_gaps : str | None
        The same for a frequency axis and the gaps between spectral
        windows: ``"shown"`` (default) or ``"closed"``.  A raster's
        Channel axis when the selected windows differ (it is then drawn
        in frequency), or a scatter's with X Frequency.  Initial value
        for every panel; each panel's "Frequency gaps" control changes
        it afterwards.
        Preference (``None``, the default: see ``prefs``).
    layout : str | None
        Panel layout: ``"one"`` (single panel), ``"side"`` (both
        panels, side by side), ``"over"`` (both panels, one above
        the other), or ``"grid"`` (the first panel repeated once per
        baseline, antenna, SPW, field, scan or correlation -- see
        ``iterate_by``; a raster or a scatter). Default ``"side"``.
        ``"raster"``/``"scatter"`` are
        also accepted as shorthand for ``layout="one", kind="raster"``/
        ``"scatter"`` — see ``kind`` below. Combining the shortcut with
        an explicit, conflicting ``kind=`` raises ``ValueError``.
        Preference (``None``, the default: see ``prefs``).
    row_height : int, str or list
        Height of each row of plots, in pixels: the plot with its axes,
        not the readout and color bars below it.  ``None`` (default):
        550 for One and Side by Side, 280 for Over / Under.  ``"fit"``:
        the rows share the window's height (never less than 250 px).  A
        list gives one height per row (Over / Under has two).  The GUI's
        Row height menu changes it; it stays when the layout changes.
        With ``plotfile=``, the height of each plot's data area.
    column_width : int, str or list
        Width of each column of plots, in pixels.  ``None`` or ``"fit"``
        (default): follow the window.  A number fixes the width; a list
        gives one width per column (Side by Side has two).  With
        ``plotfile=`` there is no window: the default is 1020 for One and
        Over / Under, 500 per column for Side by Side.
    kind : str | None
        Which panel kind leads: ``"raster"`` (default when omitted) or
        ``"scatter"``. For ``layout="one"`` this is the single visible
        panel's kind. For ``layout="side"``/``"over"`` both panels are
        always shown (one raster, one scatter, unchanged) — ``kind``
        only decides which one starts in the primary/first screen
        position; the other always takes the complementary kind.
    preset : str | None
        Named preset: ``"vplot"``, ``"radplot"``, ``"waterfall"``,
        ``"zscore"``, ``"phaserms-time"``, ``"phaserms-freq"``,
        ``"phaserms-uvdist"``, ``"phase-waterfall"``,
        ``"waterfall-all"``, ``"antmatrix"``, ``"uvcoverage"``,
        ``"spectrum"``, ``"timeseries"``, or ``None``.  ``"antmatrix"``
        is the antenna x antenna matrix (raster Antenna 1 x Antenna 2:
        each baseline over time and channels).  ``"uvcoverage"`` is the
        uv coverage (scatter V against U in wavelengths, one point per
        baseline, integration and spectral window); it supplies
        ``scatter_avg_chan="all"`` where that is left at ``"off"``.  ``"spectrum"`` and ``"timeseries"`` show two scatter
        panels, Amplitude over Phase, against Frequency (each scan
        averaged) or Time (all channels averaged); they set ``layout``
        to ``"over"`` and supply ``scatter_avg_time`` /
        ``scatter_avg_chan`` where those are left at ``"off"``.
    pin_layout : bool | None
        Start with "Pin layout" ticked: presets (this ``preset`` and the
        toolbar buttons) keep the current layout -- ``layout`` -- instead
        of switching to their own.  Default ``False``.
        Preference (``None``, the default: see ``prefs``).
    iterate_by : str
        What the Grid layout makes one plot of each: ``"baseline"``
        (default), ``"antenna"`` (each antenna's baselines), ``"spw"``,
        ``"field"``, ``"scan"`` or ``"correlation"`` -- within the
        selection, as plotms's ``iteraxis``.  Two axes, outer first,
        make one plot of each pair: ``"antenna,spw"`` is each antenna's
        SPWs in turn (not both baseline and antenna).  Every plot is drawn
        as the grid's own panel is (``grid_panel``).
    gridrows : int | None
        Rows of plots on a page of the Grid layout (1-8, default 3).
        Preference (``None``, the default: see ``prefs``).
    gridcols : int | None
        Columns of plots on a page of the Grid layout (1-8, default 3).
        Preference (``None``, the default: see ``prefs``).
    gridcolor : str | None
        The Grid layout's color range: ``"page"`` (default), one range
        for the plots on a page; ``"grid"``, one for every plot in the
        grid, so that pages compare (found cell by cell in the
        background; until then a page is colored by its own range);
        ``"cell"``, each plot its own.  With ``eq_hist`` the plots that
        share a range share its curve too.
        Preference (``None``, the default: see ``prefs``).
    exprange : str
        Which pages of the Grid layout ``plotfile=`` writes: ``"current"``
        (default: the first page, as plotms), ``"all"``, or page numbers
        such as ``"2"`` or ``"1-3,5"``.  Several pages are written to
        ``plotfile`` with ``_page01``, ``_page02``, ... before the
        extension, unless the name contains ``{page}``.
    panels : list[dict] | None
        Each panel's configuration, in screen order: ``[{...}, {...}]``,
        one dict per panel, so that a two-panel view can be written as
        arguments (and the plot summary can print the call that
        reproduces what is on screen).  Keys are the names of the
        per-panel arguments below -- ``kind``, ``raster_y``, ``raster_x``,
        ``raster_qty``, ``averaging``, ``raster_corr``, ``baseline_order``,
        ``baseline_combine``, ``detrend``, ``stat_time_window``,
        ``stat_chan_window``, ``scatter_x``, ``scatter_y``,
        ``scatter_avg_time``, ``scatter_avg_chan``, ``time_gaps``,
        ``freq_gaps`` -- plus, for a raster,
        ``scaling`` (``"linear"``, ``"log"``, ``"eq_hist"``, ...), ``vmin``
        and ``vmax`` (its color scale).  A key left out takes the value
        the flat argument (or ``preset``) gives that panel, so the flat
        arguments still describe the first panel; an unknown key raises.
        At most two panels for now.  ``layout`` still decides how many are
        shown.  Example (Spectrum written out)::

            panels=[dict(kind="scatter", scatter_x="FREQUENCY",
                         scatter_y="AMPLITUDE", scatter_avg_time="scan"),
                    dict(kind="scatter", scatter_x="FREQUENCY",
                         scatter_y="PHASE", scatter_avg_time="scan")],
            layout="over"
    grid_panel : dict | None
        The Grid layout's own panel: what every plot of the grid is
        drawn as, apart from the panels -- so ``layout="grid"`` can start
        with both the grid and the panels set up.  The keys of one
        ``panels`` entry; a key left out takes the first panel's value.
        Without it the grid starts as a copy of the first panel, made
        the first time Grid is shown.  In the GUI it is "Grid panel" in
        the Grid section; a tapped plot is shown in the first panel set up
        as this one.  A raster or a scatter.  Example::

            layout="grid", iterate_by="antenna",
            grid_panel=dict(raster_y="TIME", raster_x="BASELINE",
                            raster_qty="PHASE")
    autocorr : str
        Autocorrelations (baselines from an antenna to itself):
        ``"exclude"`` (default; cross-correlations only), ``"include"``
        or ``"only"``.  On VLBI data before amplitude calibration the
        autocorrelations are hundreds of times the cross-correlations and
        flatten every plot of all baselines.  A baseline named in
        ``antenna`` (``"BR&BR"``) is plotted whatever this says.  Also the
        "Autocorrelations" switch in the Data section.
    time_labels : str | None
        How time axes and the cursor readout give time: ``"utc"``
        (default; time of day, the date in the axis label, AIPS-style
        ``d/hh:mm:ss`` when the data cross a UTC midnight) or
        ``"elapsed"`` (minutes and seconds from the first sample).
        Also the "Time labels" switch in the configuration panel.
        Preference (``None``, the default: see ``prefs``).
    raster_y, raster_x : str | None
        Explicit raster Y/X axis, e.g. ``"TIME"``, ``"BASELINE"``,
        ``"CHANNEL"``, ``"ANTENNA1"`` / ``"ANTENNA2"`` (together). Takes precedence over
        ``preset``, which takes precedence over the default
        (Time vs. Channel). Validated against the same options the
        raster axis dropdowns expose in the GUI — an invalid value
        raises ``ValueError`` listing the valid options.
    raster_qty : str | None
        Explicit raster quantity (color axis), e.g. ``"AMPLITUDE"``,
        ``"PHASE"``, ``"REAL"``, ``"IMAGINARY"``, ``"FLAG"``. Same
        precedence and validation as ``raster_y``/``raster_x``.
    scatter_x, scatter_y : str | None
        Explicit scatter X/Y axis, e.g. ``"UVDIST"``, ``"TIME"``,
        ``"FREQUENCY"``, ``"CHANNEL"``, ``"UVDIST_LAMBDA"``, ``"U"``,
        ``"V"``, ``"U_LAMBDA"``, ``"V_LAMBDA"`` for X; ``"AMPLITUDE"``,
        ``"PHASE"``, ``"REAL"``, ``"IMAGINARY"``, ``"U"``, ``"V"``,
        ``"U_LAMBDA"``, ``"V_LAMBDA"`` for Y (U and V in metres, or in
        wavelengths at each channel's frequency). Same precedence and
        validation. E.g. ``scatter_x="U_LAMBDA", scatter_y="V_LAMBDA"``
        launches directly into a uv-coverage scatter plot with no
        manual axis-picker step needed (``preset="uvcoverage"`` also
        averages each window's channels).
    time_range : tuple[float, float] | list[float] | None
        ``(start, end)`` in UNIX seconds (UTC), the programmatic form of
        ``timerange``; shown in the Time range box as text.  Give one or
        the other.
    freq_range : tuple[float, float] | list[float] | None
        ``(start, end)`` in Hz.
    uvdist_range : tuple[float, float] | list[float] | None
        ``(min, max)`` UV distance in metres, the programmatic form of
        ``uvrange``; shown in the UV range box as text.  Give one or the
        other.
    compact_toolbar : bool | None
        Whether each figure's toolbar auto-hides until the mouse is over
        that plot.  Defaults to ``True``.
        Preference (``None``, the default: see ``prefs``).
    theme : str | None
        ``"dark"`` (default) or ``"light"``: the chrome and the
        palettes; also the Light/Dark switch.
        Preference (``None``, the default: see ``prefs``).
    raster_cmap : str | None
        The raster colormap, by name.  Unset (in the preferences too), it
        follows the theme; set, it stays as chosen when the theme changes.
        Preference (``None``, the default: see ``prefs``).
    scatter_cmap : str | None
        The scatter palette, by name; as ``raster_cmap``.
        Preference (``None``, the default: see ``prefs``).
    flag_filters : dict | None
        Extra flag filters, ``{name: callable | FlagFilter}``; each callable
        is ``func(ds, **params) -> bool mask`` (see ``flag_filters.py``).
        Selectable in the Flagging controls next to the built-in filters.
        Run only with local data; a remote session offers the built-ins.
    flag_preview : bool
        Review each flag proposal (counts, breakdown, highlighted samples)
        before it is added to the pending flags.  Defaults to ``False``.
    flag_display : str | None
        How pending flags are shown: ``"hide"`` (flagged points disappear,
        the default) or ``"color"`` (drawn in ``flag_color``).
        Preference (``None``, the default: see ``prefs``).
    flag_color : str | None
        Color for pending flags when ``flag_display="color"``.
        Preference (``None``, the default: see ``prefs``).
    flag_reach : str
        How far a flag box reaches beyond what is drawn, as the "Flag
        reaches" controls start: a comma-separated list of
        ``shared-antenna`` (all baselines to the antenna the drawn
        baselines share), ``antennas`` (all baselines to every antenna
        of the drawn baselines), ``all-baselines``, ``channels``,
        ``spw`` (all selected spectral windows), ``scan`` (the whole
        scan), ``fields``, ``correlations``.  Empty (the default):
        flags cover what is drawn.
    flag_reason : str
        Text stored with each flag made from now on (why it was
        flagged); shown in the report, saved in the JSON, written as
        ``reason=`` in exported flagdata commands.
    flag_show_flagged : bool | None
        Also draw data that are currently flagged (on disk or pending) in
        ``flag_flagged_color``, so an Unflag box can select them.  Off by
        default; toggled in the Flagging controls.
        Preference (``None``, the default: see ``prefs``).
    flag_flagged_color : str | None
        Color for flagged data when ``flag_show_flagged`` is on.
        Preference (``None``, the default: see ``prefs``).
    frame_cache_mb : float | None
        Budget (MiB) of the cache of scatter frames -- the decoded samples a
        scatter panel draws, flags and probes.  When a selection's frames do
        not fit, every redraw and flag operation re-reads them from the data
        (an INFO/WARNING line says so).  ``None`` (default): the
        ``CUBEVIS_VISPLOT_FRAME_CACHE_MB`` environment variable if set, else
        by the host: a tenth of memory below 12 GiB; above, half of memory,
        up to 48 GiB, where free memory can be watched (the floor below),
        else 40 %, at most half of what is free and 32 GiB; on a host with
        48 GiB or more free (a compute node) at least 40 % of what is free,
        up to 64 GiB.  A budget set
        here or in the environment is held to 85 % of memory, with a
        warning (past memory a cache can only live in swap, and a system
        whose swap fills stops); the environment variable with a value
        ending in ``!`` (``40000!``) is used as given.  The budget chosen
        is logged (INFO).  Whatever the
        budget, the cache leaves free memory alone: below
        ``CUBEVIS_VISPLOT_MEMORY_FLOOR_MB`` free (default 15 % of memory,
        at least 2 GiB, at most a quarter; ``0``: off) it gives back
        frames, least recently used first, and keeps no new ones until
        memory is free again (a WARNING line says so).  Remote sessions
        apply all this in the worker, where the frames live.  The Grid
        layout's rows held in memory count in the budget: while they are
        held, frames and rows may take it past the budget by
        ``CUBEVIS_VISPLOT_GRID_OVERFLOW`` percent (default 25), no more.
        Example: TW Hya with all fields (2 x 31 M samples, ~1.5 GiB per
        frame) needs about 3-4 GiB; on a 24 GB Mac the old 2.4 GiB default
        evicted frames and a flag box took 3.6 s instead of 0.5 s.
    prefs : str | dict | bool | None
        Where the arguments marked "Preference" take their values when
        left at ``None``, and where "Save my defaults…" saves (its *Save
        to* field starts with this file; ``None``: the user file).  Layers, lowest first: the built-in defaults
        (given with each argument), the user file
        ``~/.config/cubevis/prefs.json`` (``$XDG_CONFIG_HOME/cubevis``
        if set), then ``prefs``: a path to a JSON file of the same form
        that sets only some of them (``$CUBEVIS_PREFS`` when ``prefs`` is
        not given), or a dict of that form.  ``False`` (or
        ``CUBEVIS_PREFS=none``): built-in defaults only, for tests and
        reproducible runs.  An argument given explicitly always wins.  A
        value in a file that is not valid is logged and ignored.  The
        file::

            {"format": "cubevis.visplot.prefs", "schema": 1,
             "app":   {"theme": "light", "layout": "over"},
             "grid":  {"rows": 4},
             "panel": {"time_labels": "elapsed"}}

        ``app``: ``theme``, ``layout``, ``pin_layout``,
        ``compact_toolbar``, ``sidebar_open``; ``grid``: ``rows``
        (``gridrows``), ``cols`` (``gridcols``), ``color``
        (``gridcolor``), ``scale`` (``"common"`` / ``"per cell"``),
        ``speed`` (pages per second), ``loop``; ``panel`` (every panel's
        starting values):
        ``time_labels``, ``time_gaps``, ``freq_gaps``, ``raster_cmap``,
        ``scatter_cmap``, ``flag_display``, ``flag_color``,
        ``flag_show_flagged``, ``flag_flagged_color``, ``gear_pin``.
        See ``cubevis/toolbox/visplot/prefs.py``.
    plotfile : str | None
        Write a PNG of the plot to this path instead of opening the GUI
        (the ``visplot`` task then returns the path).  Implies
        ``headless=True``; ``theme`` and ``layout`` apply.  A plotter
        built this way can be called again with other selections to
        write more files (see ``__call__``).

    Resource lifecycle
    ------------------
    Constructing a ``VisibilityPlotter`` opens the underlying MSv2/MSv4
    backend (``open_ms``/``open_ps``), which holds real OS file
    descriptors (an ``xr.open_datatree()`` handle -- for MSv2 this is
    backed by ``arcae``/casacore table handles across the main table
    *and* every subtable, so a single open can easily account for
    dozens of descriptors).

    Call ``close()`` -- or use the instance as a context manager --
    once you are done with a plotter, especially in scripts or
    interactive sessions that construct many ``VisibilityPlotter``
    instances in a row (each unclosed instance leaks its backend's
    file descriptors for the life of the process)::

        with VisibilityPlotter(ms=path, headless=True) as vp:
            ...  # export, inspect, etc.
        # backend closed here

    In interactive GUI use, ``close()`` is also called automatically
    when the browser session ends for good (see ``_build_comm``'s
    shutdown handler) and, as a last-resort safety net, from
    ``__del__``.  Neither of those is a substitute for an explicit
    ``close()``/``with`` block: session shutdown only fires if the
    browser tab is actually closed, and ``__del__`` timing is not
    guaranteed once Bokeh/CustomJS callbacks create reference cycles
    back to ``self``.
    """

    # Panel mode (VisibilityPlotter.panel, the vispanel task, 2026-12-03):
    # True in _VisibilityPanel, which builds one panel and none of the app.
    _panel_mode = False

    def __init__(
        self,
        *,
        vis:              Optional[str] = None,
        ms:               Optional[str] = None,
        ps:               Optional[str] = None,
        backend:          str           = "auto",
        remote_endpoint:  Optional[str] = None,
        kernel_name:      Optional[str] = None,
        field:            str           = "",
        spw:              str           = "",
        antenna:          str           = "",
        scan:             str           = "",
        timerange:        str           = "",
        uvrange:          str           = "",
        correlation:      str           = "",
        datacolumn:       str           = "data",
        # Literal, not DEFAULT_AVERAGING: sync_layers copies this default
        # verbatim into the generated task layers, where that name does
        # not exist.  test_raster_averaging pins the two together.
        averaging:        str           = "vector",
        raster_corr:      str           = "auto",
        baseline_order:   str           = "number",
        # Literal for sync_layers, like averaging; test_baseline_combine
        # pins it to selection.DEFAULT_BASELINE_COMBINE.
        baseline_combine: str           = "mean",
        detrend:          bool          = True,
        stat_time_window                = "auto",
        stat_chan_window                = "off",
        scatter_avg_time                = "off",
        scatter_avg_chan                = "off",
        scatter_uv_mirror: bool         = True,
        time_gaps:        Optional[str] = None,
        freq_gaps:        Optional[str] = None,
        layout:           Optional[str] = None,
        kind:             Optional[str] = None,
        preset:           Optional[str] = None,
        pin_layout:       Optional[bool] = None,
        iterate_by:       str           = "baseline",
        gridrows:         Optional[int] = None,
        gridcols:         Optional[int] = None,
        gridcolor:        Optional[str] = None,
        exprange:         str           = "current",
        time_labels:      Optional[str] = None,
        autocorr:         str           = "exclude",
        panels:           Optional[list] = None,
        grid_panel:       Optional[dict] = None,
        raster_y:         Optional[str] = None,
        raster_x:         Optional[str] = None,
        raster_qty:       Optional[str] = None,
        scatter_x:        Optional[str] = None,
        scatter_y:        Optional[str] = None,
        time_range:       tuple[float, float] | list[float] | None = None,
        freq_range:       tuple[float, float] | list[float] | None = None,
        uvdist_range:     tuple[float, float] | list[float] | None = None,
        enable_flagging:  bool           = True,
        compact_toolbar:  Optional[bool] = None,
        row_height:       int | float | str | list | None = None,
        column_width:     int | float | str | list | None = None,
        theme:            Optional[str]  = None,
        raster_cmap:      Optional[str]  = None,
        scatter_cmap:     Optional[str]  = None,
        headless:         bool           = False,
        # Layer argument (sync_layers): the CommMgr transport.  Where the GUI
        # is shown decides it, not where Python runs: the visplot task opens a
        # browser tab, which reaches Python only over a websocket -- even from
        # a notebook kernel, where "auto" would pick Jupyter comms that the tab
        # cannot reach (2026-11-25).  show() in a notebook cell keeps "auto".
        transport:        str            = "auto",
        plotfile:         Optional[str]  = None,
        flag_filters:     Optional[dict] = None,
        flag_preview:     bool           = False,
        flag_display:     Optional[str]  = None,
        flag_color:       Optional[str]  = None,
        flag_show_flagged: Optional[bool] = None,
        flag_flagged_color: Optional[str] = None,
        flag_reach:       str            = "",
        flag_reason:      str            = "",
        frame_cache_mb:   Optional[float] = None,
        # Preferences (prefs.py, issue 6): the arguments above whose default
        # is None take a preference, else the built-in default.
        prefs:            bool | str | dict | None = None,
    ) -> None:
        """Construct the plotter.

        Split into three phases so a headless export can stop after the
        first two.  ``headless=True`` resolves configuration and opens the
        data, builds only the panels it will actually export, and returns
        without any browser chrome -- no ``CommMgr``, no control pipe, no
        figure styling, no layout.

        See ``_resolve_config``, ``_build_panels`` and ``_build_gui``.
        """
        # The call as made, before anything resolves it: a notebook cell run
        # again restores its saved view only when it is called the same way
        # (_saved_view, notebook_state_design.md case C).
        self._call_args = _call_signature(dict(locals()))
        # Every argument as given, for a plotter opened on other data from
        # this one ("Open MS...", issue #49: open_ms.sibling_arguments).
        self._init_args = {k: v for k, v in locals().items()
                           if k not in ("self", "__class__")}
        # The tab this plotter is shown in is its own (the visplot task;
        # transport='websocket'), not a notebook cell: only then can it
        # open another MS in a new tab (issue #49).  Panel mode (vispanel)
        # and headless exports never offer it.
        self._owns_window = (transport == "websocket" and not headless
                             and not plotfile and not self._panel_mode)
        # The plotters shown from one visplot() call (open_ms.WindowGroup);
        # made when this one is first served, shared with those it opens.
        self._window_group = getattr(self, "_window_group", None)
        # Preferences first (prefs.py, issue 6 of issue35_spinoffs.md): an
        # argument left at None takes the preference, else the built-in
        # default, before anything below validates or uses it.  The task
        # layers pass every argument explicitly, which is why these default
        # to None rather than to their values.
        from .prefs import load_prefs
        self._prefs = load_prefs(prefs)
        # the file named for this session (prefs= / $CUBEVIS_PREFS), if any:
        # saving there needs no "to use it, give prefs=" hint
        self._prefs_named = (self._prefs.save_path
                             if self._prefs.save_path != self._prefs.user_path else None)
        _pref = self._prefs.resolve
        theme              = _pref("app", "theme", theme)
        layout             = _pref("app", "layout", layout)
        pin_layout         = _pref("app", "pin_layout", pin_layout)
        gridrows           = _pref("grid", "rows", gridrows)
        gridcols           = _pref("grid", "cols", gridcols)
        gridcolor          = _pref("grid", "color", gridcolor)
        compact_toolbar    = _pref("app", "compact_toolbar", compact_toolbar)
        time_labels        = _pref("panel", "time_labels", time_labels)
        time_gaps          = _pref("panel", "time_gaps", time_gaps)
        freq_gaps          = _pref("panel", "freq_gaps", freq_gaps)
        raster_cmap        = _pref("panel", "raster_cmap", raster_cmap)
        scatter_cmap       = _pref("panel", "scatter_cmap", scatter_cmap)
        flag_display       = _pref("panel", "flag_display", flag_display)
        flag_color         = _pref("panel", "flag_color", flag_color)
        flag_show_flagged  = _pref("panel", "flag_show_flagged", flag_show_flagged)
        flag_flagged_color = _pref("panel", "flag_flagged_color", flag_flagged_color)

        self._frame_cache_mb = frame_cache_mb
        # plotfile= (HRS B1, 2026-10-11): write a PNG instead of opening
        # the GUI -- what the visplot task's plotfile= means.
        self._plotfile = plotfile or None
        self._headless = bool(headless) or self._plotfile is not None
        if transport not in ("auto", "websocket", "jupyter", "colab"):
            raise ValueError(
                f"transport must be 'auto', 'websocket', 'jupyter' or 'colab', not {transport!r}")
        self._transport = transport
        # The Grid layout (gridplot G2): what it iterates over, its page
        # shape, and which pages plotfile= writes.  Validated now.
        from .vis_grid_source import normalize_iterate_by
        from ..gridplot.grid_view import MAX_POOL
        self._iterate_by = normalize_iterate_by(iterate_by)
        for _n, _v, _cap in (("gridrows", gridrows, MAX_POOL[0]),
                             ("gridcols", gridcols, MAX_POOL[1])):
            if not isinstance(_v, int) or isinstance(_v, bool) or not 1 <= _v <= _cap:
                raise ValueError(f"{_n} must be an integer 1..{_cap}; got {_v!r}")
        self._grid_shape = (int(gridrows), int(gridcols))
        from .vis_grid_source import COLOR_SCOPES
        if gridcolor not in COLOR_SCOPES:
            raise ValueError(f"gridcolor must be one of {COLOR_SCOPES}; got {gridcolor!r}")
        self._grid_color = gridcolor
        self._exprange = parse_exprange(exprange)
        self._grid_on = False          # set from layout= in _resolve_config
        self._grid_source = None
        self._grid_view = None
        # Presets keep the layout instead of setting their own (2026-10-10;
        # the "Pin layout" checkbox starts from this).
        self._pin_layout = bool(pin_layout)
        # How time axes and readouts give time (HRS A0, 2026-10-11).
        if time_labels not in ("utc", "elapsed"):
            raise ValueError(
                f"time_labels must be 'utc' or 'elapsed', not {time_labels!r}")
        self._time_labels = time_labels
        if autocorr not in ("exclude", "include", "only"):
            raise ValueError("autocorr must be 'exclude', 'include' or 'only', "
                             f"not {autocorr!r}")
        self._autocorr = autocorr
        # Per-panel configuration (HRS A2, 2026-10-11); resolved in
        # _resolve_config into self._slot_cfg.
        self._panels_arg = panels
        # The Grid layout's own panel (gridplot G3, 2026-11-13): what the
        # grid repeats in every cell, apart from Panels A and B.  None: a
        # copy of Panel A, made the first time Grid is shown.
        self._grid_panel_arg = grid_panel

        # A failure once the data are open closes them (and a remote
        # kernel) here, not in __del__ at interpreter exit, where closing a
        # kernel link can block (2026-10-18; _closing_on_error).
        with self._closing_on_error():
            self._resolve_config(
                vis=vis, ms=ms, ps=ps, backend=backend, remote_endpoint=remote_endpoint,
                kernel_name=kernel_name, field=field, spw=spw, antenna=antenna, scan=scan,
                timerange=timerange, uvrange=uvrange, correlation=correlation,
                datacolumn=datacolumn, averaging=averaging, raster_corr=raster_corr,
                detrend=detrend,
                baseline_order=baseline_order,
                baseline_combine=baseline_combine,
                stat_time_window=stat_time_window,
                stat_chan_window=stat_chan_window,
                scatter_avg_time=scatter_avg_time,
                scatter_avg_chan=scatter_avg_chan,
                scatter_uv_mirror=scatter_uv_mirror,
                time_gaps=time_gaps, freq_gaps=freq_gaps,
                layout=layout, kind=kind, preset=preset,
                raster_y=raster_y, raster_x=raster_x, raster_qty=raster_qty,
                scatter_x=scatter_x, scatter_y=scatter_y,
                time_range=time_range, freq_range=freq_range,
                uvdist_range=uvdist_range, enable_flagging=enable_flagging,
                compact_toolbar=compact_toolbar,
                theme=theme, raster_cmap=raster_cmap, scatter_cmap=scatter_cmap,
                row_height=row_height, column_width=column_width,
            )

        # ------------------------------------------------------------------ #
        # FlagDB + hotkey scope                                                #
        # ------------------------------------------------------------------ #
        # FlagDB v2 (see flag_controls.py): the controller owns the FlagDB,
        # the filter registry (built-ins + flag_filters=) and the flag GUI
        # state.  ``self._flag_db`` stays as the historical alias.
        self._flags           = FlagController(
            self, filters=flag_filters, preview=flag_preview,
            display=flag_display, color=flag_color,
            show_flagged=flag_show_flagged, flagged_color=flag_flagged_color,
            reach=flag_reach, reason=flag_reason)
        self._flag_db         = self._flags.db
        # Part 6: bumped by Reload; carried to the backend in the
        # SelectionSpec so its frame cache re-reads instead of reusing.
        self._cache_generation = 0
        self._hotkey_scope_id = str(uuid4())

        if self._headless:
            # No comm layer: VisibilityPlot already treats comm_mgr=None
            # as "no browser", so the panels are simply built without one.
            self._comm_mgr = None
            with self._closing_on_error():
                self._build_panels()
            return

        if self._owns_window:
            # This page's load-time scripts only, not an earlier tab's
            # (Open MS..., issue #49; also visplot() run twice in one session).
            _forget_earlier_tab_scripts()
        self._build_comm()
        with self._closing_on_error():
            self._build_panels()
        self._style_panel_figures()
        if self._panel_mode:
            self._build_panel_view()
        else:
            self._build_gui()

    # ------------------------------------------------------------------ #
    # Resource lifecycle                                                   #
    # ------------------------------------------------------------------ #
    #
    # FD-leak fix (2026-09-01): _resolve_config() opens self._reader (an
    # MSv2Backend/MSv4Backend wrapping an xr.open_datatree() handle) but
    # historically nothing ever called .close() on it again -- not on GUI
    # shutdown, not in headless mode, not anywhere.  Every
    # VisibilityPlotter(ms=...)/VisibilityPlotter(ps=...) call leaked one
    # backend's worth of open file descriptors for the life of the
    # process; with MSv2 (arcae/casacore) this is dozens of descriptors
    # per instance (main table + every subtable), which is why it was
    # observed there first even though the same leak applies to ps=.
    #
    # close() is idempotent and defensive (getattr/try-except) because it
    # must be safe to call from __del__, from the shutdown handler, from
    # user code, and even if __init__ raised partway through and never
    # finished setting up attributes.

    def close(self) -> None:
        """Release the backend/data-source resources this plotter opened.

        Safe to call more than once and safe to call even if
        construction failed before ``self._reader`` was set.  Prefer
        calling this explicitly (or via ``with VisibilityPlotter(...) as
        vp:``) rather than relying on GUI-shutdown or ``__del__`` cleanup
        -- see "Resource lifecycle" in the class docstring.
        """
        if getattr(self, "_closed", False):
            return
        self._closed = True
        self._park_page()           # before the reader closes: vispanel draws with it
        reader = getattr(self, "_reader", None)
        if reader is not None:
            try:
                reader.close()
            except Exception:
                log.exception(
                    "VisibilityPlotter.close(): error closing data reader"
                )

    def _park_page(self) -> None:
        """close() in a notebook (2026-12-06): the page parks its GUI as when
        the session ends -- disabled, and the companion's picture in its
        place (``_companion.COMPANION_PAGE_JS``, which registers the handler
        for ``ids["closed"]`` and first sends any picture still pending).  A
        panel's picture is drawn here, before the reader closes, if a
        re-render is still waiting to be pictured.  Nothing without a
        connected page (headless, never shown, a closed tab)."""
        if getattr(self, "_headless", False):
            return
        pipe = (getattr(self, "_pipe", None) or {}).get("control")
        pid = (getattr(self, "_ids", None) or {}).get("closed")
        transport = getattr(getattr(self, "_comm_mgr", None), "_transport", None)
        if pipe is None or not pid or transport is None:
            return
        try:
            if not transport.is_connected():
                return
        except Exception:                                   # noqa: BLE001
            return
        timer = getattr(self, "_panel_companion_timer", None)
        if timer is not None and self._panel_mode:
            timer.cancel()
            self._panel_companion_timer = None
            try:
                png = self._panel_companion_png()
                if png:
                    self._update_companion(png)
            except Exception:                               # noqa: BLE001
                log.debug("vispanel: last picture at close() not drawn", exc_info=True)
        try:
            loop = asyncio.get_running_loop()
        except RuntimeError:
            return                  # no loop running here: nothing to send it on
        self._park_task = loop.create_task(pipe.send(pid, {"reason": "closed"}))

    CLOSED_TEXT = ("\u26a0 This visplot session is closed: its data is no "
                   "longer open, so nothing more can be plotted here. Run "
                   "visplot again to continue.")

    def _closed_reply(self) -> dict:
        """The one answer every data request gets after close(): each
        reply shape the page reads (Plot's status/notify, the summary's
        and export's message, the selection tools' error) carries the
        same sentence, so whichever control was used says so instead
        of a backend traceback ("MSv2Backend is not open")."""
        text = self.CLOSED_TEXT
        return {"status": "error", "message": text, "error": text,
                "status_text": text, "notify_text": text,
                "notify_color": "#f38ba8", "closed": True}

    def _while_open(self, handler):
        """Wrap a request handler that reads the data so that, once the
        plotter is closed (by close(), the ``with`` block ending, or the
        session shutting down while a window is still up), it answers
        with _closed_reply() rather than reaching the closed reader.
        Logged once, at INFO: this is a state, not an error."""
        @functools.wraps(handler)
        async def guarded(msg, context=None):
            if getattr(self, "_closed", False):
                if not getattr(self, "_closed_logged", False):
                    self._closed_logged = True
                    log.info("VisibilityPlotter: request after close(); "
                             "the window is told the session is closed")
                return self._closed_reply()
            result = handler(msg, context=context)
            if inspect.isawaitable(result):
                result = await result
            return result
        return guarded

    @contextlib.contextmanager
    def _closing_on_error(self):
        """Close what has been opened if the body raises, then re-raise."""
        try:
            yield
        except BaseException:
            try:
                self.close()
            except Exception:
                log.debug("close after a failed construction", exc_info=True)
            raise

    def __enter__(self) -> "VisibilityPlotter":
        return self

    def __exit__(self, *_exc: object) -> None:
        self.close()

    def __del__(self) -> None:
        # Last-resort safety net only -- see "Resource lifecycle" above
        # for why this is not sufficient on its own (reference cycles
        # through Bokeh/CustomJS callbacks mean CPython refcounting will
        # not collect this promptly, if at all, without an explicit
        # gc.collect() sweep). Never let teardown raise during
        # interpreter shutdown.
        try:
            # Never block here: __del__ can run on any thread, at any
            # allocation (see data/reader.py ``finalizing``).
            from .data.reader import finalizing
            with finalizing():
                self.close()
        except Exception:
            pass

    _ROW_HEIGHT_CHOICES = (200, 280, 350, 450, 550, 700, 900)

    def _row_height_value(self) -> str:
        rh = self._row_height
        if rh is None:
            return "default"
        if rh == "fit":
            return "fit"
        if isinstance(rh, list):
            return "rows:" + ",".join(str(v) for v in rh)
        return str(int(rh))

    def _row_height_options(self) -> list:
        """The Row height menu: default, Fit, the usual sizes, and the
        constructor's value when it is not one of them."""
        opts = [("default", "Height: default"), ("fit", "Height: fit")]
        opts += [(str(v), f"Height: {v} px") for v in self._ROW_HEIGHT_CHOICES]
        cur = self._row_height_value()
        if cur not in [o[0] for o in opts]:
            label = ("Height: " + cur[5:].replace(",", " / ") + " px"
                     if cur.startswith("rows:") else f"Height: {cur} px")
            opts.append((cur, label))
        return opts

    def _size_spec_json(self) -> str:
        from ..gridplot.panel_sizes import size_value
        return json.dumps({"row_height": size_value(self._row_height),
                           "column_width": size_value(self._column_width)})

    def _adopt_sizes(self, msg: dict) -> None:
        """Take ``row_height`` / ``column_width`` as the browser holds them
        (sent with Plot, Describe this plot and Export).  Anything that
        does not parse is ignored: the browser only sends what it got
        from here or from its own control."""
        sizes = msg.get("sizes") if isinstance(msg, dict) else None
        if not isinstance(sizes, dict):
            return
        from ..gridplot.panel_sizes import parse_size, SizeError
        for key, attr in (("row_height", "_row_height"),
                          ("column_width", "_column_width")):
            if key in sizes:
                try:
                    setattr(self, attr, parse_size(key, sizes[key]))
                except SizeError:
                    log.debug("ignoring browser %s=%r", key, sizes[key])

    def _set_initial_canvas(self) -> None:
        """``_plot_width`` / ``_plot_height``: the canvas each panel is
        first drawn at -- the first position's cell for the layout, from
        ``row_height`` / ``column_width`` (``panel_sizes.cell_sizes``)."""
        from ..gridplot.panel_sizes import cell_sizes
        lay = self._layout if getattr(self, "_layout", None) in ("one", "side", "over") else "side"
        self._plot_width, self._plot_height = cell_sizes(
            self._row_height, self._column_width, lay)[0]

    def _resolve_config(
        self,
        *,
        vis=None, raster_corr="auto", ms, ps, backend, remote_endpoint, kernel_name, field, spw, antenna, scan,
        timerange, uvrange, correlation, datacolumn, averaging, detrend,
        baseline_order, baseline_combine,
        stat_time_window, stat_chan_window,
        scatter_avg_time, scatter_avg_chan,
        layout, kind, preset,
        scatter_uv_mirror=True,
        time_gaps="shown", freq_gaps="shown",
        raster_y, raster_x, raster_qty, scatter_x, scatter_y,
        time_range, freq_range, uvdist_range, enable_flagging,
        compact_toolbar, theme, raster_cmap, scatter_cmap,
        row_height, column_width,
    ) -> None:
        """Phase 1: validate, store arguments, open the data, resolve axes.

        Everything here runs in every mode -- it is what a headless export
        needs and nothing more.  Opens the MS/PS, builds the initial
        ``SelectionSpec``, and resolves the preset/explicit axis choices
        into ``_raster_x/_raster_y/_raster_qty/_scatter_x/_scatter_y``.

        No Bokeh models are created and no browser state is assumed.
        """
        # ------------------------------------------------------------------ #
        # Validate                                                             #
        # ------------------------------------------------------------------ #
        # vis= (2026-10-18): the CASA name; either format.  Exactly one
        # of vis / ms / ps.  The format of a vis= path is decided where
        # the data are: here, or on the kernel's host (below, at "Open
        # data source") when a kernel runs the data access.
        _which, _path = resolve_data_args(vis, ms, ps)
        self._vis_remote = False
        if _which == "vis":
            remote = bool(kernel_name) or str(backend).lower() == "remote"
            if remote and not os.path.exists(os.path.expanduser(_path)):
                self._vis_remote = True
            elif detect_data_format(_path) == _MSV2:
                ms = _path
            else:
                ps = _path

        # ------------------------------------------------------------------ #
        # Store arguments                                                      #
        # ------------------------------------------------------------------ #
        self._ms_path       = ms
        self._ps_path       = ps
        self._source_path   = ms or ps or vis
        self._field_str     = field
        self._spw_str       = spw
        # Identities chosen in the SPW table, or None to fall back to
        # parsing _spw_str.  Set by the Plot handler.
        self._spw_ids       = None
        self._antenna_str   = antenna
        # What is ticked in the sidebar's Antenna / Baseline tables, as
        # last sent by the Plot handler (2026-10).  None = the browser
        # has sent nothing yet, so _antenna_str (the constructor's
        # antenna=) still decides -- the same split as _spw_str/_spw_ids.
        self._antenna_sel   = None
        self._baseline_sel  = None
        self._scan_str      = scan
        self._timerange_str = timerange
        self._uvrange_str   = uvrange
        self._corr_str      = correlation
        self._datacolumn    = datacolumn.upper()
        # HRS H1 (2026-10): raster cell averaging, "vector" | "scalar".
        # The INITIAL value for every raster panel; after construction
        # each panel carries its own (VisibilityRaster.averaging, set
        # from that slot's raster gear tab).  Validated here so a typo
        # fails at construction, not as a silently-defaulted plot.
        self._averaging     = normalize_averaging(averaging)
        # Which correlation each raster shows (2026-10-18): initial value
        # for every raster panel, per panel afterwards.  A product label
        # is checked against the data once they are open.
        self._raster_corr   = _normalize_raster_corr(raster_corr)
        # HRS H3/H4 (2026-10-07): order of a raster's Baseline axis,
        # "number" | "length".  Initial value; per panel afterwards.
        self._baseline_order = normalize_baseline_order(baseline_order)
        # HRS H4: how a cell combines several baselines.  Initial value;
        # per panel afterwards.
        self._baseline_combine = normalize_baseline_combine(baseline_combine)
        # HRS H2 (2026-10): Phase RMS / Coherence slope removal.  Same
        # arrangement: initial value here, per panel afterwards.
        self._detrend       = bool(detrend)
        # HRS H2 slice 2: statistic windows; initial value here, per
        # panel afterwards.  Validated now so a typo fails here.
        self._stat_time_window = normalize_time_window(stat_time_window)
        self._stat_chan_window = normalize_chan_window(stat_chan_window)
        # HRS H6: scatter averaging; initial value here, per panel after.
        self._scatter_avg_time = normalize_avg_time(scatter_avg_time)
        self._scatter_avg_chan = normalize_avg_chan(scatter_avg_chan)
        # uvcoverage slice 2: mirror points; initial value, per panel after.
        self._scatter_uv_mirror = _normalize_uv_mirror(scatter_uv_mirror)
        # #36: gaps closed on a Time / frequency axis; initial value here,
        # per panel afterwards.  Validated now so a typo fails here.
        self._time_gaps = normalize_time_gaps(time_gaps)
        self._freq_gaps = normalize_time_gaps(freq_gaps, "freq_gaps")
        # layout="raster"/"scatter" is sugar for layout="one", kind=X --
        # resolved once here, before either attribute is set, so nothing
        # downstream (the layout radio, layout_js, export/preset JS,
        # _build_panels' slot-kind assignment below) ever needs to know
        # the shortcut exists. See _normalize_layout_kind.
        self._layout, self._kind = _normalize_layout_kind(layout, kind)
        # The Grid layout (gridplot G2, 2026-11-11) is a mode over the
        # panel layouts: _layout keeps the panel arrangement a drill-down
        # returns to (One), _grid_on says the grid is what is shown.
        self._grid_on = self._layout == "grid"
        if self._grid_on:
            self._layout = "one"
        self._preset        = (preset.lower().replace("_", "-")
                               if preset else None)
        self._time_range    = time_range
        self._freq_range    = freq_range
        self._uvdist_range  = uvdist_range
        self._enable_flagging = enable_flagging
        self._compact_toolbar = compact_toolbar

        # --- theme and palettes -------------------------------------- #
        #
        # A palette is a *render-time* choice: it is applied before
        # tf.shade(), so it is baked into the pixels and cannot be
        # changed by the export's chrome theme.  See palettes.py.
        #
        # Sticky override, per role: `theme` supplies the default, and
        # once the user picks a palette by hand the theme stops driving
        # THAT role for the session while the other keeps tracking.  An
        # explicit constructor argument counts as user-set from the
        # start -- otherwise the first Light/Dark toggle would silently
        # discard it.
        # Per-panel canvas size in pixels.  This is the Datashader canvas
        # as well as the Bokeh figure size, so it sets the aggregation
        # resolution, not just the display scale -- see png_export's
        # `cell_size` note.  Defaults preserve the previous hardcoded
        # constants.
        # row_height / column_width (2026-10-13; replace plot_width /
        # plot_height, which only applied at startup and were reset by the
        # first layout click).  See panel_sizes.  _plot_width/_plot_height
        # stay as the canvas each panel is first drawn at: the first
        # position's cell for the layout (the browser then sends the real
        # size with every Plot and redraw).
        from ..gridplot.panel_sizes import parse_size, cell_sizes, SizeError
        try:
            self._row_height   = parse_size("row_height", row_height)
            self._column_width = parse_size("column_width", column_width)
        except SizeError as exc:
            raise ValueError(str(exc)) from None
        self._set_initial_canvas()

        self._requested_theme = theme if theme in ("dark", "light") else "dark"
        self._theme = self._requested_theme

        # A light-themed GUI launch applies the same restyle the toggle
        # runs, once, at document load -- see _apply_startup_theme().  The
        # chrome and the palettes must agree: light-conditioned ramps on a
        # dark ground cost ~2.5x contrast (palettes.py) and render the
        # scatter nearly black, which is exactly what happened while this
        # was unwired.
        self._raster_cmap_name  = raster_cmap or _palettes.default_for(
            "raster", self._theme)
        self._scatter_cmap_name = scatter_cmap or _palettes.default_for(
            "scatter", self._theme)
        self._raster_cmap_user_set  = raster_cmap is not None
        self._scatter_cmap_user_set = scatter_cmap is not None

        if self._layout not in ("one", "side", "over"):
            raise ValueError(f"layout must be 'one', 'side', or 'over'; got {layout!r}")
        if self._kind not in ("raster", "scatter"):
            raise ValueError(f"kind must be 'raster' or 'scatter'; got {kind!r}")

        # ------------------------------------------------------------------ #
        # Open data source                                                     #
        # ------------------------------------------------------------------ #
        # kernel_name= means "run the data access on that kernel".  With
        # backend="auto" it used to be silently ignored -- the MS was opened
        # locally and a path that exists only on the kernel's host failed
        # with a local FileNotFoundError (2026-09-29, zuul06).
        if kernel_name and ReductionBackend(backend) == ReductionBackend.AUTO:
            log.info("kernel_name=%r given with backend='auto': using the remote "
                     "backend", kernel_name)
            backend = ReductionBackend.REMOTE
        elif kernel_name and ReductionBackend(backend) != ReductionBackend.REMOTE:
            log.warning("kernel_name=%r is ignored with backend=%r (only "
                        "backend='remote' uses a kernel)", kernel_name, backend)
        # "Open MS..." (issue #49): a plotter opened from a remote one uses
        # that one's kernel, with a worker of its own (open_ms.py).
        _share = getattr(self, "_share_remote", None)
        if self._vis_remote:
            if ReductionBackend(backend) != ReductionBackend.REMOTE:
                raise ValueError(f"vis={vis!r}: no such file or directory")
            ctx = _make_remote_context(vis, kernel_name, "auto",
                                       remote_endpoint=remote_endpoint,
                                       share=_share)
            if ctx.backend_kind == _MSV2:
                self._ms_path = vis
            else:
                self._ps_path = vis
            self._meta, self._reader, self._context = ctx.metadata_dto(), ctx, ctx
        elif ms is not None:
            self._meta, self._reader, self._context = open_ms(
                ms, backend=backend, remote_endpoint=remote_endpoint,
                kernel_name=kernel_name, share=_share
            )
        else:
            self._meta, self._reader, self._context = open_ps(
                ps, backend=backend, remote_endpoint=remote_endpoint,
                kernel_name=kernel_name, share=_share
            )

        # Version check (2026-10-12): a kernel running another cubevis
        # gave confusing failures before (October: a float64 cast present
        # locally, missing in the kernel).  Said in the log, the status
        # line and the plot summary.
        self._kernel_versions = None
        self._version_warning = None
        _remote = next((o for o in (self._context, self._reader)
                        if type(o).__name__ == "RemoteReductionContext"), None)
        if _remote is not None:
            self._kernel_versions, self._version_warning = kernel_code_check(_remote)
            if self._version_warning:
                log.warning("visplot: %s", self._version_warning)

        fc = getattr(self, "_frame_cache_mb", None)
        if fc is not None and hasattr(self._reader, "set_frame_cache_limit_mb"):
            self._reader.set_frame_cache_limit_mb(fc)
        # Scan / Time range / UV range text (HRS A1, 2026-10-11): parsed
        # against the data now, so bad text fails here, at construction,
        # with a message that says what is accepted.
        if self._timerange_str and self._time_range is not None:
            raise ValueError("give timerange= (text) or time_range= "
                             "(UNIX seconds), not both")
        _avail = _data_correlations(self._meta)
        for _i, _c in enumerate([self._raster_corr] + [
                _normalize_raster_corr((d or {}).get("raster_corr"))
                for d in (list(getattr(self, "_panels_arg", None) or [])
                          + [getattr(self, "_grid_panel_arg", None)])
                if isinstance(d, dict)]):
            if _c not in ("auto", "parallel") and _avail and _c not in _avail:
                raise ValueError(
                    f"raster_corr={_c!r}: the data have {', '.join(_avail)} "
                    "(or 'auto', 'parallel')")
        try:
            _parse_field_names(self._field_str, self._meta)
            self._scan_sel, _tr, self._uv_range = self._parse_selection_texts(
                self._scan_str, self._timerange_str, self._uvrange_str)
        except SelectionTextError as exc:
            raise ValueError(str(exc)) from None
        if self._uvdist_range is not None:
            if (self._uvrange_str or "").strip():
                raise ValueError("give uvrange= (text) or uvdist_range= "
                                 "(metres), not both")
            lo, hi = (float(x) for x in self._uvdist_range)
            self._uvrange_str = f"{lo:g}~{hi:g}m"
            self._uv_range = [[lo, hi, "m"]]
        if self._timerange_str:
            self._time_range = _tr
        elif self._time_range is not None:
            # time_range= (UNIX seconds) shown in the box as text, so the
            # box -- which every Plot reads -- keeps it.
            from .selection_text import format_timerange
            self._time_range = (float(self._time_range[0]),
                                float(self._time_range[1]))
            self._timerange_str = format_timerange(self._time_range)
        self._selection = self._build_selection()
        # Group 3 piece 3, Chunk 2 bug fix (added 2026-08-02): per-slot,
        # not a single shared attribute. Was self._last_raster_selection
        # (one value for the whole app) — correct only as long as at most
        # one slot could ever be raster, which Chunk 2 finally allows to
        # not be true. With two slots both raster, processing slot A
        # first (in _handle_plot()'s per-slot loop) would set this shared
        # tracker to match self._selection; by the time slot B's own
        # axes-changed check ran in the *same call*, the "did selection
        # change" comparison read as false — even though slot B's raster
        # object had never had its range data sent to the client at
        # all — so no x0/x1/y0/y1/title got sent for it, and the browser
        # crashed trying to set a Bokeh Range1d.start to null. Keyed by
        # slot.id so each slot's own render history is tracked
        # independently. Starts empty — self._slots doesn't exist yet at
        # this point in __init__ — and an absent key is exactly the
        # right default anyway: .get(slot.id) returning None compares as
        # "changed" against any real selection, correctly forcing a first
        # render.
        self._last_raster_selection_by_slot: dict = {}

        # Recompute-cost fix (added 2026-08-02): scatter previously had no
        # change-detection at all — it re-rendered unconditionally on
        # every single _handle_plot() call, regardless of whether its
        # axes/selection actually changed (a pre-existing asymmetry,
        # documented but not fixed when Chunk 1 first touched this code).
        # Two scatter panels can now exist simultaneously, doubling the
        # wasted recompute on every Plot press — directly the kind of
        # cost this whole rework started from concern about. Mirrors
        # self._last_raster_selection_by_slot exactly: per-slot, starts
        # empty for the same __init__-ordering reason (self._slots
        # doesn't exist yet here), populated below once it does.
        self._last_scatter_selection_by_slot: dict = {}

        # ------------------------------------------------------------------ #
        # Preset / explicit axes                                               #
        # ------------------------------------------------------------------ #
        # NOTE: uses _resolved_* local names throughout, not raster_y/
        # raster_x/etc. directly -- those names now belong to the
        # incoming raster_y=/raster_x=/etc. constructor parameters
        # (added so a test or script can launch straight into a given
        # axis configuration, e.g. scatter_x='U', scatter_y='V', without
        # a manual GUI step -- see visplot-testing-handoff/reference
        # test 01 for the motivating case). Reusing those names for the
        # resolved Axis values would silently clobber the incoming
        # arguments before they're ever read.
        _resolved_raster_y   = Axis.TIME
        _resolved_raster_x   = Axis.CHANNEL
        _resolved_raster_qty = Axis.AMPLITUDE
        _resolved_scatter_x  = Axis.UVDIST
        _resolved_scatter_y  = Axis.AMPLITUDE

        if self._preset and self._preset in _PRESETS:
            ry, rx, rq, sx, sy, pl = _PRESETS[self._preset]
            _resolved_raster_y, _resolved_raster_x, _resolved_raster_qty = ry, rx, rq
            _resolved_scatter_x, _resolved_scatter_y                    = sx, sy
            if not getattr(self, "_pin_layout", False):
                self._layout                                            = pl

        # HRS H6 slice 2: both panels scatter (see _PAIR_PRESETS).  Slot
        # A leads, so kind is "scatter"; _build_panels makes slot B a
        # scatter too, of Phase.  The preset's averaging applies only
        # where the argument was left at its default ("off").
        self._pair_preset = self._preset in _PAIR_PRESETS
        if self._pair_preset:
            sx, at, ac = _PAIR_PRESETS[self._preset]
            _resolved_scatter_x = sx
            _resolved_scatter_y = _PAIR_PRESET_Y[0]
            self._kind = "scatter"
            if not getattr(self, "_pin_layout", False):
                self._layout = "over"
            if self._scatter_avg_time == "off":
                self._scatter_avg_time = normalize_avg_time(at)
            if self._scatter_avg_chan == "off":
                self._scatter_avg_chan = normalize_avg_chan(ac)
        # uvcoverage (2026-12): a raster + scatter preset's scatter
        # averaging, where the arguments were left at "off".
        if self._preset in _PRESET_SCATTER_AVG:
            at, ac = _PRESET_SCATTER_AVG[self._preset]
            if self._scatter_avg_time == "off":
                self._scatter_avg_time = normalize_avg_time(at)
            if self._scatter_avg_chan == "off":
                self._scatter_avg_chan = normalize_avg_chan(ac)
        # A preset may have changed the layout, and with it the sizes.
        self._set_initial_canvas()

        # Explicit raster_y=/raster_x=/etc. arguments take precedence
        # over preset (which takes precedence over the hardcoded
        # default above). Validated against the same per-role OPTIONS
        # lists that drive the GUI dropdowns -- _RASTER_AXIS_OPTIONS/
        # _RASTER_QTY_OPTIONS/_SCATTER_X_OPTIONS/_SCATTER_Y_OPTIONS are
        # the single source of truth for "what's valid here" either
        # way, so this can never accept something the GUI itself
        # wouldn't, and anything added to the GUI's options becomes
        # usable here for free.
        _resolved_raster_y   = _resolve_axis_arg(raster_y,   _RASTER_AXIS_OPTIONS, "raster_y",   _resolved_raster_y)
        _resolved_raster_x   = _resolve_axis_arg(raster_x,   _RASTER_AXIS_OPTIONS, "raster_x",   _resolved_raster_x)
        _resolved_raster_qty = _resolve_axis_arg(raster_qty, _RASTER_QTY_OPTIONS,  "raster_qty", _resolved_raster_qty)
        _resolved_scatter_x  = _resolve_axis_arg(scatter_x,  _SCATTER_X_OPTIONS,   "scatter_x",  _resolved_scatter_x)
        _resolved_scatter_y  = _resolve_axis_arg(scatter_y,  _SCATTER_Y_OPTIONS,   "scatter_y",  _resolved_scatter_y)

        self._raster_y   = _resolved_raster_y
        self._raster_x   = _resolved_raster_x
        self._raster_qty = _resolved_raster_qty
        self._scatter_x  = _resolved_scatter_x
        self._scatter_y  = _resolved_scatter_y

        # Per-panel configuration (HRS A2): what each slot is built from.
        # Defaults come from the flat arguments and the preset, exactly as
        # before; panels=[...] overrides them per slot.
        cfgs = self._resolve_slot_configs(getattr(self, "_panels_arg", None))
        self._slot_cfg, self._grid_cfg = cfgs[:2], cfgs[2]
        self._kind = self._slot_cfg[0]["kind"]

    # Keys a panels=[...] dict may hold (HRS A2).  Raster-only color
    # scale keys have no flat argument.
    _PANEL_KEYS = ("kind", "raster_y", "raster_x", "raster_qty", "averaging",
                   "raster_corr",
                   "baseline_order", "baseline_combine", "detrend",
                   "stat_time_window", "stat_chan_window", "scatter_x",
                   "scatter_y", "scatter_avg_time", "scatter_avg_chan",
                   "scatter_uv_mirror", "time_gaps", "freq_gaps",
                   "scaling", "vmin", "vmax")
    MAX_PANELS = 2

    def _resolve_slot_configs(self, panels) -> list:
        """One fully resolved settings dict per slot (A, B), and a third
        for the Grid layout's own panel (G: Panel A's, then
        ``grid_panel=``).

        Starts from what the flat arguments and ``preset`` give each slot
        -- slot A: the flat values; slot B: the complementary kind, or
        for a Spectrum / Time series preset a second scatter of Phase --
        then applies ``panels[i]`` on top.  Validates every value the way
        the flat arguments are validated, so a typo fails here.
        """
        pair = getattr(self, "_pair_preset", False)
        common = dict(
            raster_y=self._raster_y, raster_x=self._raster_x,
            raster_qty=self._raster_qty, averaging=self._averaging,
            raster_corr=getattr(self, "_raster_corr", "auto"),
            baseline_order=self._baseline_order,
            baseline_combine=self._baseline_combine,
            detrend=self._detrend,
            stat_time_window=self._stat_time_window,
            stat_chan_window=self._stat_chan_window,
            scatter_x=self._scatter_x, scatter_y=self._scatter_y,
            scatter_avg_time=self._scatter_avg_time,
            scatter_avg_chan=self._scatter_avg_chan,
            scatter_uv_mirror=getattr(self, "_scatter_uv_mirror", True),
            time_gaps=getattr(self, "_time_gaps", "shown"),
            freq_gaps=getattr(self, "_freq_gaps", "shown"),
            scaling=None, vmin=None, vmax=None,
            # Whether the scatter was given its own Phase RMS settings
            # (else it follows the plotter's, as before A2).
            scatter_stat_own=False,
        )
        a = dict(common, kind=self._kind)
        b = dict(common, kind=("scatter" if (self._kind == "raster" or pair)
                               else "raster"))
        if pair:
            b["scatter_y"] = _PAIR_PRESET_Y[1]
        cfgs = [a, b]
        if panels is None:
            panels = []      # still validated below
        if isinstance(panels, dict) or not isinstance(panels, (list, tuple)):
            raise ValueError("panels must be a list of dicts, one per panel")
        if len(panels) > self.MAX_PANELS:
            raise ValueError(f"panels: at most {self.MAX_PANELS} panels for now "
                             f"(got {len(panels)})")
        for i, d in enumerate(panels):
            if d is None:
                continue
            self._apply_panel_dict(cfgs[i], d, f"panels[{i}]")
        for i, c in enumerate(cfgs):
            problem = (raster_axes_problem(c["raster_y"], c["raster_x"])
                       if c.get("kind") == "raster" else None)
            if problem:
                raise ValueError(f"panel {'AB'[i]}: {problem}")
        # The grid's own panel (gridplot G3): Panel A's settings, then
        # grid_panel={...} on top -- the same keys as one panels= entry.
        g = dict(cfgs[0])
        grid_panel = getattr(self, "_grid_panel_arg", None)
        if grid_panel is not None:
            if not isinstance(grid_panel, dict):
                raise ValueError("grid_panel must be a dict (the keys of one "
                                 "panels= entry)")
            self._apply_panel_dict(g, grid_panel, "grid_panel")
            problem = (raster_axes_problem(g["raster_y"], g["raster_x"])
                       if g.get("kind") == "raster" else None)
            if problem:
                raise ValueError(f"grid_panel: {problem}")
        cfgs.append(g)
        return cfgs

    def _apply_panel_dict(self, c: dict, d: dict, tag: str) -> None:
        """Validate one ``panels=`` entry (or ``grid_panel=``) *d* and
        apply it to the resolved settings *c*."""
        if not isinstance(d, dict):
            raise ValueError(f"{tag} must be a dict, not {type(d).__name__}")
        bad = sorted(set(d) - set(self._PANEL_KEYS))
        if bad:
            raise ValueError(
                f"{tag}: unknown key(s) {', '.join(bad)}; "
                f"allowed: {', '.join(self._PANEL_KEYS)}")
        if "kind" in d:
            if d["kind"] not in ("raster", "scatter"):
                raise ValueError(f"{tag}: kind must be 'raster' or 'scatter'")
            c["kind"] = d["kind"]
        for k, opts in (("raster_y", _RASTER_AXIS_OPTIONS),
                        ("raster_x", _RASTER_AXIS_OPTIONS),
                        ("raster_qty", _RASTER_QTY_OPTIONS),
                        ("scatter_x", _SCATTER_X_OPTIONS),
                        ("scatter_y", _SCATTER_Y_OPTIONS)):
            if k in d:
                v = d[k]
                c[k] = (v if isinstance(v, Axis)
                        else _resolve_axis_arg(v, opts, f"{tag}.{k}", c[k]))
        norm = {"averaging": normalize_averaging,
                "raster_corr": _normalize_raster_corr,
                "baseline_order": normalize_baseline_order,
                "baseline_combine": normalize_baseline_combine,
                "stat_time_window": normalize_time_window,
                "stat_chan_window": normalize_chan_window,
                "scatter_avg_time": normalize_avg_time,
                "scatter_avg_chan": normalize_avg_chan,
                "scatter_uv_mirror": _normalize_uv_mirror,
                "time_gaps": normalize_time_gaps,
                "freq_gaps": lambda v: normalize_time_gaps(v, "freq_gaps")}
        for k, f in norm.items():
            if k in d:
                try:
                    c[k] = f(d[k])
                except ValueError as exc:
                    raise ValueError(f"{tag}.{k}: {exc}") from None
        if "detrend" in d:
            c["detrend"] = bool(d["detrend"])
        if any(k in d for k in ("detrend", "stat_time_window", "stat_chan_window")):
            c["scatter_stat_own"] = True
        if "scaling" in d:
            from ..gridplot import colormap_scaling as _cms
            if d["scaling"] not in _cms.ALL_SCALINGS:
                raise ValueError(f"{tag}.scaling must be one of "
                                 f"{', '.join(_cms.ALL_SCALINGS)}")
            c["scaling"] = d["scaling"]
        for k in ("vmin", "vmax"):
            if k in d and d[k] is not None:
                c[k] = float(d[k])
        if c["raster_y"] == c["raster_x"]:
            raise ValueError(f"{tag}: raster_y and raster_x must differ")

    def _build_comm(self) -> None:
        """Phase 2a (GUI only): comm layer and reconnection handlers.

        Creates the ``BokehAppContext``/``CommMgr``, opens the control
        pipe, and registers the plot/done handlers.  Skipped entirely
        when headless -- there is no browser to talk to, and
        ``VisibilityPlot`` accepts ``comm_mgr=None``.
        """
        # ------------------------------------------------------------------ #
        # Communication infrastructure                                         #
        # ------------------------------------------------------------------ #

        def _shutdown_handler(reason, description):
            self._stop()
            BokehInit.clear_app_context(self._app_context)
            self.close()

        def _connection_closed_handler(reason, description):
            #
            # A connection ended but the session is still alive -- the laptop
            # slept, the network blipped, or the browser tab was reloaded.
            #
            # Do NOT call self._stop() here. It resolves _result_future, which
            # exits the `async with websockets.serve( ... )` block in
            # _task_server() and closes the listening socket that the frontend
            # is about to reconnect to.
            #
            log.debug(
                "VisibilityPlotter: connection lost (%s); awaiting reconnection",
                description,
            )

        def _reconnect_handler(generation):
            log.debug(
                "VisibilityPlotter: frontend reconnected (generation=%d)", generation
            )

        self._app_context = BokehAppContext(
            comm_mgr  = CommMgr(on_shutdown=_shutdown_handler,
                                transport_type=self._transport),
            app_state = {
                "name":        "VisibilityPlotter",
                "initialized": True,
                "source_path": self._source_path,
                "layout":      self._layout,
            },
            title = f"VisibilityPlotter — {os.path.basename(self._source_path)}",
        )
        self._comm_mgr = self._app_context.comm_mgr

        # ------------------------------------------------------------------ #
        # Reconnection behaviour                                              #
        # ------------------------------------------------------------------ #
        # These fire for transient disconnects and are distinct from
        # on_shutdown, which ends the session for good.
        self._comm_mgr.set_connection_closed_callback(_connection_closed_handler)
        self._comm_mgr.set_reconnect_callback(_reconnect_handler)

        # Requests that were in flight when a connection dropped are replayed
        # once the frontend returns. All p2j traffic here is idempotent GUI
        # state (raster/scatter payloads, widget values), so redelivery is
        # safe. Set to False if that ever stops being true.
        self._comm_mgr.resend_inflight_on_reconnect = True

        # Wait indefinitely for the frontend to come back. Set to a number of
        # seconds to have the session shut itself down after an outage of that
        # length -- useful if a closed browser tab should not leave the Python
        # side running forever.
        self._comm_mgr.reconnect_timeout = None

        self._result_future = None
        # The page as it last talked to the kernel (_handle_snapshot): put
        # back when the page is loaded again while this plotter lives.
        self._page_snapshot = None
        # The companion output (case B): shown with the GUI by show() in a
        # notebook (not Colab: its kernel cannot update an output later), and
        # kept current with the page's picture of its plots (_handle_snapshot).
        self._companion_key = "visplot-" + uuid4().hex[:12]
        self._companion_on = False
        self._companion_png = None
        self._companion_saved = None
        # A notebook cell run again: the view its companion saved, to put
        # back when the page first asks (_find_saved_view, case C)
        self._saved_view = None

        self._pipe = {"control": None}
        self._pipe["control"] = self._comm_mgr.open(
            squash_queue=True,
            description="visibility plotter control",
        )

        # Message IDs — must be created before registering handlers
        self._ids = {
            "plot": str(uuid4()),
            "done": str(uuid4()),
            "theme": str(uuid4()),
            "export": str(uuid4()),
            "time_labels": str(uuid4()),
            "summary": str(uuid4()),
            "rows": str(uuid4()),
            "save_prefs": str(uuid4()),
            "snapshot": str(uuid4()),
            # close(): the page parks its GUI (2026-12-06, _park_page)
            "closed": str(uuid4()),
            "reattach": str(uuid4()),
            # "Open MS..." (issue #49): another MS in a new tab
            "open_ms": str(uuid4()),
            "open_ms_list": str(uuid4()),
        }
        # Handlers that read the data answer with one clear message once
        # the plotter is closed (_while_open); Done and the theme do not
        # touch the data and keep working.
        guard = self._while_open
        self._pipe["control"].register(self._ids["plot"], guard(self._handle_plot_timed))
        self._pipe["control"].register(self._ids["done"], self._handle_done)
        self._pipe["control"].register(self._ids["theme"], self._handle_theme)
        self._pipe["control"].register(self._ids["export"], guard(self._handle_export))
        self._pipe["control"].register(self._ids["time_labels"],
                                       guard(self._handle_time_labels))
        self._pipe["control"].register(self._ids["summary"],
                                       guard(self._handle_summary))
        self._pipe["control"].register(self._ids["rows"],
                                       guard(self._handle_rows))
        # "Save my defaults…" (issue 6): reads no data, so not guarded
        self._pipe["control"].register(self._ids["save_prefs"], self._handle_save_prefs)
        # A reloaded page comes back as it was (spin-off issue 1): the page
        # sends what it shows after each exchange (no data read), and asks
        # for it, with the panels as drawn now, when it loads (reads data).
        self._pipe["control"].register(self._ids["snapshot"], self._handle_snapshot)
        self._pipe["control"].register(self._ids["reattach"], guard(self._handle_reattach))
        # reads none of this plotter's data: not guarded
        self._pipe["control"].register(self._ids["open_ms"], self._handle_open_ms)
        self._pipe["control"].register(self._ids["open_ms_list"], self._handle_open_ms_list)

        # FlagDB v2 controls (filter/config, undo/redo/clear, review,
        # export) on their own pipe WITHOUT queue squashing: a squashing
        # queue could drop an Undo pressed twice in a row.
        self._pipe["flag"] = self._comm_mgr.open(
            squash_queue=False,
            description="visibility plotter flag controls",
        )
        self._ids["flag"] = str(uuid4())
        self._pipe["flag"].register(self._ids["flag"], guard(self._flags.handle_action))

        # Remote sessions (Scenario A, 2026-11-10): while a call waits, the
        # page asks what the connection is doing and shows it in the busy
        # chip ("Reconnecting to zuul06 ... 12 s") instead of a silent
        # "Working".  Its own pipe: the control pipe has a request in
        # flight (the Plot that is waiting), and would queue this behind it.
        if getattr(self._reader, "connection", None) is not None:
            self._pipe["conn"] = self._comm_mgr.open(
                squash_queue=True, description="remote connection state")
            self._ids["conn"] = str(uuid4())
            self._pipe["conn"].register(self._ids["conn"], self._handle_conn_state)

    def _build_panels(self) -> None:
        """Phase 2b: cursor/order sources, panel objects, slot bookkeeping.

        Runs in every mode.  The two ``ColumnDataSource``s live here
        rather than with the comm layer because the panels need them and
        they are plain data models -- no browser required.

        Panels are constructed with ``headless=self._headless``, which
        makes each one build its Datashader substrate (``_render``,
        ``_state_source``) and skip its figure and tools.

        Palettes are resolved here rather than left to the plot classes'
        module constants: the ramp depends on the theme, and only the
        plotter knows it.  ``palettes.condition()`` also trims each ramp
        away from the theme background so the sparse end does not vanish
        into it -- see ``palettes.py``.

        "Render only what is needed" needs no special casing here: the
        existing ``defer_initial_render=(_slot_X_kind != "...")`` already
        means the inactive kind of each slot never queries the backend.
        Combined with ``headless``, an inactive panel builds neither a
        figure nor an aggregation, so all four objects still exist -- and
        ``_all_panels`` keeps its fixed length and positional meaning --
        while only the two exported panels cost anything.
        """
        raster_ramp        = _palettes.raster_cmap(self._raster_cmap_name,
                                                   self._theme)
        scatter_ramps      = _palettes.scatter_cmaps(self._scatter_cmap_name,
                                                     self._theme)
        # Kept so paths that rebuild layers later -- update_axes, the
        # polarisation checkboxes -- produce layers in the same palette
        # as the ones built here.
        self._raster_ramp  = raster_ramp
        self._scatter_ramps = scatter_ramps

        # ------------------------------------------------------------------ #
        # Construct display widgets                                            #
        # ------------------------------------------------------------------ #
        pols = self._selection.correlation or ["XX"]
        first_pol = pols[0]

        # Shared cursor ColumnDataSource for linked cursor across figures.
        # Created before widgets and passed via cursor_source= so the hover
        # CustomJS has the reference at _build() time.
        import math
        self._cursor_source = ColumnDataSource(
            data={"x": [math.nan], "y": [math.nan], "fig": [""]}
        )

        # Shared display-order tracker (added 2026-08-03, swap feature).
        # order[0] is a list of self._slots indices, in current screen-
        # position order — starts [0, 1], matching self._slot_display_order
        # (which stays fixed; this is the *live*, client-side-mutable
        # counterpart used by the actual swap trigger and by layout_js's
        # "One" mode sizing, which needs to know which slot is currently
        # primary). A ColumnDataSource, not a plain list, for the same
        # reason orig_source is one: needs to be read and written by
        # multiple independently-serialized CustomJS callbacks (both
        # slots' swap buttons, layout_js) sharing one live reference.
        # Deliberately a reorderable *list*, not a boolean — duo mode only
        # ever needs a 2-element swap today, but this is the same
        # structure a future N-panel "move to" scheme reuses directly,
        # rather than something to redesign later.
        self._display_order_source = ColumnDataSource(data={"order": [[0, 1]]})
        # row_height / column_width as the browser holds them (2026-10-13):
        # the Row height control writes here, _SIZES_JS reads it, and Plot,
        # Describe this plot and Export send it back (no Bokeh server).
        self._size_source = ColumnDataSource(data={"spec": [self._size_spec_json()]})

        # Use stretch_width so figures fill available space responsively.
        # Fixed pixel widths are not set — Bokeh's CSS flexbox handles sizing.
        #
        # ---- Stage 1b: each slot pre-builds BOTH kinds ---------------------
        # Slot A defaults to raster, slot B defaults to scatter — preserves
        # today's exact default appearance and behavior. Only each slot's
        # default-active kind is actually rendered at construction (decision
        # 11); the inactive kind is a real, comm-registered Bokeh object
        # (structural cost paid regardless, per decision 9) that stays an
        # empty shell until first activated via _activate_slot_kind() below.
        # Nothing calls that method yet — gear/Tabs (a later stage) is what
        # will eventually wire a UI trigger to it — so for now this is
        # inert, testable infrastructure, not a behavior change.
        #
        # ---- Stage 1b.5: object construction order/kwargs are unchanged
        # from Stage 1b (still slot A raster, slot A scatter, slot B
        # scatter, slot B raster) — only the storage after construction
        # changes, from four named attributes to two _PanelSlot records in
        # self._slots. See decision 9's "Stage 1b.5" note in
        # visplot-grid-iteration-notes.md.
        #
        # kind= constructor parameter (added 2026-08-31): slot A's
        # *starting* kind is now the resolved self._kind instead of a
        # hardcoded "raster"; slot B always takes the complementary
        # kind, so duo mode's one-raster-one-scatter pairing is
        # unchanged either way -- kind="scatter" with layout="side"/
        # "over" just starts the scatter panel in the primary/first
        # screen position instead of the raster one. For layout="one"
        # (including the layout="raster"/"scatter" shortcut) this is
        # what picks which single panel is shown. Every other mechanism
        # that already keyed off slot.kind -- kind_switch's initial
        # .active, each panel's config-section .visible, defer_initial_
        # render below -- needed no changes, since none of them assumed
        # "A is raster" specifically, only "A's kind is whatever
        # _slot_a_kind says".
        # HRS H6 slice 2: a Spectrum / Time series preset has two scatters
        # (one expression each: test_layout_kind_shortcut lifts them).
        # HRS A2 (2026-10-11): each slot is built from its own resolved
        # settings (_resolve_slot_configs: flat arguments and preset, then
        # panels=[...]).
        _ca, _cb = self._slot_cfg
        _slot_a_kind = _ca["kind"]
        _slot_b_kind = _cb["kind"]

        from .remote_reduction_context import RemoteReductionContext, DEFAULT_REMOTE_MAX_CELLS
        _raster_max_cells = (
            DEFAULT_REMOTE_MAX_CELLS if isinstance(self._context, RemoteReductionContext)
            else 2_000_000
        )

        def _raster(c, wh, skip=False, grid=False):
            r = VisibilityRaster(
                backend       = self._reader,
                selection     = self._selection,
                y_dim         = c["raster_y"],
                x_dim         = c["raster_x"],
                quantity      = c["raster_qty"],
                averaging     = c["averaging"],
                baseline_order = c["baseline_order"],
                baseline_combine = c["baseline_combine"],
                time_gaps     = c.get("time_gaps", "shown"),
                freq_gaps     = c.get("freq_gaps", "shown"),
                detrend       = c["detrend"],
                stat_time_window = c["stat_time_window"],
                stat_chan_window = c["stat_chan_window"],
                polarization  = _raster_polarization(c.get("raster_corr", "auto"), pols),
                width         = wh[0],
                height        = wh[1],
                comm_mgr      = None if grid else self._comm_mgr,
                cursor_source = None if grid else self._cursor_source,
                enable_flagging = self._enable_flagging and not grid,
                compact_toolbar = self._compact_toolbar,
                defer_initial_render = (c["kind"] != "raster") or skip or grid,
                headless             = self._headless or grid,
                cmap                 = raster_ramp,
                max_cells            = _raster_max_cells,
                # Given to the constructor, which draws the panel: set
                # afterwards they missed the first draw (2026-12-14).
                time_labels          = self._time_labels,
                # A grid cell is labelled by its own value.
                title_context_fn     = None if grid else self._title_context,
                **({"scaling": c["scaling"]} if c["scaling"] else {}),
            )
            if c["vmin"] is not None or c["vmax"] is not None:
                r.update_scaling(vmin=c["vmin"], vmax=c["vmax"])
            # The panel's correlation choice ("auto", "parallel" or a
            # product), kept with it for the gear tab and Plot.
            r._corr_choice = c.get("raster_corr", "auto")
            return r

        # One scatter layer per polarisation -- multi-layer compositing
        # naturally boosts density and visibility vs a single layer.
        def _scatter(c, wh, skip=False, grid=False):
            sc = VisibilityScatter(
                backend       = self._reader,
                selection     = self._selection,
                x_axis        = c["scatter_x"],
                layers        = _make_scatter_layers(
                    c["scatter_y"], pols, cmaps=scatter_ramps),
                width         = wh[0],
                height        = wh[1],
                comm_mgr      = None if grid else self._comm_mgr,
                cursor_source = None if grid else self._cursor_source,
                enable_flagging = self._enable_flagging and not grid,
                compact_toolbar = self._compact_toolbar,
                defer_initial_render = (c["kind"] != "scatter") or skip or grid,
                headless             = self._headless or grid,
                layer_cmaps          = scatter_ramps,
                avg_time             = c["scatter_avg_time"],
                avg_chan             = c["scatter_avg_chan"],
                uv_mirror            = c.get("scatter_uv_mirror", True),
                # As for the raster: before the first draw (2026-12-14).
                time_labels          = self._time_labels,
                title_context_fn     = None if grid else self._title_context,
                time_gaps            = c.get("time_gaps", "shown"),
                freq_gaps            = c.get("freq_gaps", "shown"),
                averaging            = c["averaging"],
                # Its own Phase RMS / Coherence settings when panels=[...]
                # gave them; else None, following the plotter's.
                **({"detrend": c["detrend"],
                    "stat_time_window": c["stat_time_window"],
                    "stat_chan_window": c["stat_chan_window"]}
                   if c.get("scatter_stat_own") else {}),
            )
            return sc

        # Construction order as before: A raster, A scatter, B scatter,
        # B raster.
        # Each slot drawn at its own cell (row_height / column_width,
        # 2026-10-13); "one" has a single cell, which slot B shares.
        from ..gridplot.panel_sizes import cell_sizes
        _cells = cell_sizes(self._row_height, self._column_width, self._layout)
        _wh_a, _wh_b = _cells[0], _cells[min(1, len(_cells) - 1)]
        # A headless One-panel export draws only slot A, so slot B is not
        # rendered at all (2026-10-18: it read the whole selection for a
        # panel nobody sees -- on TW Hya, all of the memory of a raster
        # export went to slot B's scatter).
        _skip_b = self._headless and (self._layout == "one" or self._grid_on)
        # A headless Grid export draws from the grid's own panel (gridplot
        # G3): Panel A is not drawn either, only marked stale below, so a
        # later export of the panels still brings it up to date.
        _skip_a = self._headless and self._grid_on
        _slot_a_raster  = _raster(_ca, _wh_a, skip=_skip_a)
        _slot_a_scatter = _scatter(_ca, _wh_a, skip=_skip_a)
        _slot_b_scatter = _scatter(_cb, _wh_b, skip=_skip_b)
        _slot_b_raster  = _raster(_cb, _wh_b, skip=_skip_b)

        # Stage 1b.5: ordered slot records — self._slots[0] is "A",
        # self._slots[1] is "B". Order matches today's A/B layout
        # convention; nothing currently depends on list order beyond that.
        self._slots: list[_PanelSlot] = [
            _PanelSlot(id="A", kind=_slot_a_kind,
                       raster=_slot_a_raster, scatter=_slot_a_scatter),
            _PanelSlot(id="B", kind=_slot_b_kind,
                       raster=_slot_b_raster, scatter=_slot_b_scatter),
        ]

        # Now that self._slots exists, populate the per-slot selection
        # trackers declared earlier (had to start empty — self._slots
        # didn't exist yet at that point in __init__). Populating them
        # here with the initial selection, for every slot, avoids an
        # unnecessary first re-render if the user presses Plot without
        # having changed anything — for raster this matches what
        # self._last_raster_selection = self._selection used to do at
        # construction, just keyed per slot now instead of shared; for
        # scatter this is new (it previously had no change-detection to
        # preserve the behavior of), but the same reasoning applies.
        for _slot in self._slots:
            self._last_raster_selection_by_slot[_slot.id]  = self._selection
            self._last_scatter_selection_by_slot[_slot.id] = self._selection

        # The Grid layout's own panel (gridplot G3, 2026-11-13): slot "G",
        # outside self._slots (A / B, Swap, the layouts never see it).
        # Both kinds headless and comm-free: it holds the configuration
        # the grid repeats, and is never drawn itself -- the cells are
        # VisGridSource's clones of it, and the grid's extent comes from
        # the source's own union panel.  Built from grid_panel= (or Panel
        # A's settings); without grid_panel= the browser's first Grid
        # Plot replaces it with a copy of Panel A as it is then
        # (_grid_tmpl_pending, _handle_plot).
        _cg = self._grid_cfg
        self._grid_slot = _PanelSlot(
            id="G", kind=_cg["kind"],
            raster=_raster(_cg, _wh_a, grid=True),
            scatter=_scatter(_cg, _wh_a, grid=True))
        self._grid_tmpl_pending = (getattr(self, "_grid_panel_arg", None) is None
                                   and not self._grid_on and not self._headless)
        if _skip_a:
            self.__dict__.setdefault("_stale_after_selection", set()).update(
                id(sl.active) for sl in self._slots)

        # Screen-position order, added 2026-07-31 alongside the Group 1/2
        # slot-indexed rework: self._slot_display_order[0] is whichever
        # self._slots index is currently drawn first/left/top,
        # [1] is second/right/bottom. Kept separate from slot *identity*
        # (self._slots' own order, self._panel_title_state/_tabpanels keyed
        # by slot.id) on purpose — a future zero-recompute "swap Panel A
        # and Panel B's screen positions" action (discussed, not yet
        # built) only needs to reverse this list; it doesn't touch slot
        # identity, kind, or any rendered content, since both panels'
        # RGBA data is already cached on their respective slot regardless
        # of where either is currently drawn. Currently always [0, 1];
        # nothing reorders it yet.
        self._slot_display_order: list[int] = [0, 1]

        # All four panel objects (both kinds, both slots) — added 2026-07-31
        # as part of the Group 1/2 rework. Previously several setup steps
        # below only touched self._raster/self._scatter (whichever two
        # objects happen to be kind-active right now, i.e. today always
        # slot A's raster + slot B's scatter) and silently left the other
        # two panel objects (slot A's scatter, slot B's raster — both
        # already constructed per decision 9/11, just not yet displayed)
        # without this setup applied at all. That was a latent bug, not
        # just an inconsistency: once a future Kind selector activates one
        # of those two, it would appear with Bokeh's raw default
        # sizing/toolbar/theme and *no* select-callback wired for
        # box-flagging, rather than picking up the same setup every other
        # panel already has. Fixed by applying setup uniformly to all four
        # here, at construction time, regardless of which is currently
        # displayed.
        # Stamp the resolved theme onto each panel.  PanelSpec.theme is
        # read from here (VisibilityPlot._theme_hint), and it is what
        # export_png defaults its chrome to -- so without this every
        # panel reports the class default "dark" and a light-themed
        # headless export draws light-conditioned ramps on a dark
        # ground.  The docstring claimed the plotter set this; it did
        # not, and nothing failed loudly when it was missing.
        for _p in [obj for slot in self._slots
                   for obj in (slot.raster, slot.scatter)]:
            _p._theme = self._theme

        self._all_panels = [obj for slot in self._slots
                            for obj in (slot.raster, slot.scatter)]
        # Time labels are not stamped here: the constructors take them
        # (time_labels=, above), because a panel of the kind on screen is
        # drawn inside its constructor -- stamped here, the attribute was
        # right but the first draw was in UTC (2026-12-14).
        # The grid's panel follows the theme too (its clones copy it, and
        # the time labels), but is not one of the four.
        for _p in (self._grid_slot.raster, self._grid_slot.scatter):
            _p._theme = self._theme
        self._flags.init_panels()

        # Part 6 (2026-09): scatter layers in "statistical" coloring use
        # the RASTER's ramp (opaque, deep blue -> yellow) rather than the
        # density-oriented scatter ramps -- see
        # VisibilityScatter.set_statistical_cmap. Stored only (no
        # re-render): nothing has been drawn yet at this point.
        for _p in self._all_panels:
            if hasattr(_p, "set_statistical_cmap"):
                _p.set_statistical_cmap(self._raster_ramp)

        # Save/restore framework (view_state.py; design in VIEW_STATE_DESIGN.md).
        # Each independently restorable piece of the GUI registers a "state
        # unit" here; more pieces (axes/layout, selection, scatter layers,
        # palettes, zoom, pending flags) are added the same way. Internal API
        # only: nothing in the GUI calls capture/apply yet.
        self._view_state = StateRegistry()
        for _slot in self._slots:
            self._view_state.register(RasterScalingUnit(
                _slot.raster, f"panel.{_slot.id}.raster.scaling"))

    def capture_view_state(self, keys=None, *, prefix=None, scopes=None,
                           exclude_scopes=None) -> dict:
        """Capture registered GUI state units into one JSON-serializable
        envelope (see ``view_state.StateRegistry.capture`` for the selection
        arguments: pick units by key, key prefix such as ``"panel.A"``, or
        scope; ``exclude_scopes={"data"}`` is "without data").  Read-only and
        safe to call at any time."""
        return self._view_state.capture(keys, prefix=prefix, scopes=scopes,
                                        exclude_scopes=exclude_scopes)

    def apply_view_state(self, envelope: dict, keys=None, *, prefix=None,
                         scopes=None, exclude_scopes=None) -> ApplyReport:
        """Restore units from an envelope; returns an ``ApplyReport``.

        CAUTION -- not yet GUI-ready: this is synchronous and does not take the
        panels' ``_render_lock`` or run in a worker thread, and units that
        re-render do so on the calling thread. The GUI path must run it like
        ``_handle_plot`` runs ``update_axes`` (``async with panel._render_lock``
        + ``asyncio.to_thread``). See VIEW_STATE_DESIGN.md."""
        return self._view_state.apply(envelope, keys, prefix=prefix, scopes=scopes,
                                      exclude_scopes=exclude_scopes)

    def _style_panel_figures(self) -> None:
        """Phase 2c (GUI only): sizing mode and theme on each panel figure.

        Dereferences ``panel.figure``, which is ``None`` for a headless
        panel -- so this is gated rather than merely relocated.
        """
        # Use stretch_width so figures expand to fill available space when
        # the sidebar is collapsed or layout changes. Both .figure and
        # .layout (the wrapper column around the figure) need this — the
        # latter is applied here too (2026-07-31) rather than only in
        # _build_plot_area(), so it's already correct on all four panels,
        # not just whichever two are positioned on screen at any moment.
        for _panel in self._all_panels:
            _panel.figure.sizing_mode = "stretch_width"
            _panel.layout.sizing_mode = "stretch_width"
        # column_width in pixels (2026-10-13): those figures keep that
        # width instead of following the window ("fit" / None: stretch).
        if self._column_width not in (None, "fit"):
            for _slot in self._slots:
                for _panel in (_slot.raster, _slot.scatter):
                    _panel.figure.sizing_mode = "fixed"

        # Toolbar sits on the right of each figure, providing all standard
        # tools (pan, wheel zoom, box zoom, reset, save, etc.) with correct
        # visual feedback. With compact_toolbar=True (default) it auto-hides
        # until the mouse is over that plot (bokeh.models.Toolbar.autohide) —
        # position and hide-behavior are independent Bokeh settings, not in
        # tension with each other. Tool synchronisation (below) is a
        # separate, position-based concern — see _pos0/_pos1.
        for _panel in self._all_panels:
            _panel.figure.toolbar_location = "right"

        # Apply dark mode styling at construction time so figures match the
        # dark sidebar/status bar without the user needing to press the
        # button — for all four, so an initially-inactive panel doesn't
        # appear in Bokeh's raw default theme the moment it's later shown.
        for _panel in self._all_panels:
            fig = _panel.figure
            fig.background_fill_color = "black"
            fig.border_fill_color     = "#1e1e2e"
            if fig.title:
                fig.title.text_color  = "#cdd6f4"
            _lc = "#cdd6f4"
            _gc = "#45475a"
            for ax in (*fig.below, *fig.left, *fig.right, *fig.above):
                if hasattr(ax, "axis_label_text_color"):
                    ax.axis_label_text_color      = _lc
                    ax.major_label_text_color     = _lc
                    ax.axis_line_color            = _lc
                    ax.major_tick_line_color      = _lc
                    ax.minor_tick_line_color      = _lc
            for g in fig.center:
                if hasattr(g, "grid_line_color"):
                    g.grid_line_color = _gc

    def set_theme(self, theme: str) -> None:
        """Adopt *theme* and re-shade; never re-queries.

        A theme change is a ``SHADE`` (``refresh.py``): it selects
        different palettes, and a palette alters no rows, no aggregation
        and no extent.  The cached ``agg`` and layer DataFrames are
        enough.

        This replaces an earlier design that flipped the chrome, marked
        the plot stale and asked the user to press Plot.  That assumed
        the intermediate state was merely suboptimal -- it is not.  A
        theme change inverts the ramp/background relationship and costs
        about 2.5x contrast (``palettes.py``), so the plot is
        *unreadable* until re-shaded, and asking someone to press a
        button to make an illegible plot legible is not a state to leave
        them in.

        Sticky override still holds: a role the user has set by hand
        keeps its palette and is not re-resolved.
        """
        from .refresh import RefreshLevel

        theme = theme if theme in ("dark", "light") else "dark"
        if theme == self._theme:
            return
        self._theme = theme

        changed = False
        if not self._raster_cmap_user_set:
            self._raster_cmap_name = _palettes.default_for("raster", theme)
            changed = True
        if not self._scatter_cmap_user_set:
            self._scatter_cmap_name = _palettes.default_for("scatter", theme)
            changed = True
        # Even a user-set *name* resolves to different colors per theme,
        # because condition() trims against the background -- so the
        # ramps are recomputed either way.
        self._raster_ramp = _palettes.raster_cmap(self._raster_cmap_name,
                                                  theme)
        self._scatter_ramps = _palettes.scatter_cmaps(
            self._scatter_cmap_name, theme)

        for panel in self._all_panels:
            panel._theme = theme          # keeps PanelSpec.theme honest
            try:
                if hasattr(panel, "set_layer_cmaps"):
                    panel.set_layer_cmaps(self._scatter_ramps,
                                            statistical_cmap=self._raster_ramp)
                elif hasattr(panel, "set_cmap"):
                    panel.set_cmap(self._raster_ramp)
            except Exception as exc:
                log.warning("theme re-shade failed for %s: %s",
                            type(panel).__name__, exc)
        log.debug("set_theme(%r): %s re-shade of %d panels (defaults %s)",
                  theme, RefreshLevel.SHADE.name, len(self._all_panels),
                  "re-resolved" if changed else "kept (user-set)")
        # The grid's own panel (never drawn): its palette, which the cells
        # it makes from now on copy.
        gs = getattr(self, "_grid_slot", None)
        if gs is not None:
            gs.raster._theme = gs.scatter._theme = theme
            gs.raster._cmap = self._raster_ramp
            try:
                gs.scatter.set_layer_cmaps(self._scatter_ramps,
                                           statistical_cmap=self._raster_ramp)
            except Exception:                                # noqa: BLE001
                log.debug("grid panel scatter re-color failed", exc_info=True)
        # The Grid layout's cells copy the template's palette: re-color the
        # ones kept (no re-query) -- gridplot G2
        if getattr(self, "_grid_source", None) is not None:
            self._grid_source.set_theme(theme, self._raster_ramp)
        if getattr(self, "_grid_view", None) is not None:
            self._grid_view.set_theme(theme)

    def _connection_text(self) -> str:
        '''What the busy chip says about a remote session's connection:
        empty while it is fine (the chip says "Working").'''
        conn = getattr(self._reader, "connection", None)
        if conn is None:
            return ""
        state = getattr(conn, "state", "connected")
        detail = getattr(conn, "state_detail", {}) or {}
        host = detail.get("host") or getattr(conn, "kernel_name", "the kernel")
        if state == "reconnecting":
            secs = int(detail.get("seconds") or 0)
            return (f"Reconnecting to {host}\u2026 {secs} s" if secs
                    else f"Reconnecting to {host}\u2026")
        if state == "lost":
            return f"No connection to {host}; the next action tries again"
        return ""

    async def _handle_conn_state(self, msg, context=None):
        '''The page's question while a call waits (``_install_connection_status``).'''
        return {"text": self._connection_text()}

    def _install_page_reattach(self) -> None:
        '''The page's snapshot and reattach (``_PAGE_REATTACH_JS``): an init
        script, after every other, with doPlot's own script for
        ``cvPlotResponse``.  The sources a snapshot carries: the screen
        order and the tables' current
        iteration row (``iter_cur``, iteration_subset.py).'''
        figs = []
        for sl in self._slots:
            figs += [sl.raster.figure, sl.scatter.figure]
        sources = [[self._display_order_source, None]]
        sources += [[src, ["iter_cur"]] for src in (self._spw_source, self._antenna_source,
                                                     self._baseline_source)]
        args = dict(self._plot_js_args, snap_figs=figs, snap_sources=sources,
                    snap_skip_comm=self._pipe.get("conn"),
                    snap_areas=[self._plot_area, self._grid_area],
                    snap_key=self._companion_key)
        self._app_context.add_init_script(
            code=self._do_plot_js + _PAGE_REATTACH_JS, args=args,
            description="page reattach")

    def _on_document_ready(self, cb) -> None:
        """Run *cb* once the page has loaded (``DocumentReady`` on
        ``curdoc()``, which the page written by ``show()`` carries).
        ``curdoc()`` is the process's: what a plotter in its own tab adds
        there is noted, and dropped by the next such plotter
        (``_forget_earlier_tab_scripts``) -- else a second tab got the
        first one's scripts too, with the first one's pipes (issue #49)."""
        # The app context's init scripts, when there is one (2026-12-11):
        # the page a tab gets is saved from the app context, not from
        # curdoc(), so DocumentReady callbacks on curdoc() never ran there
        # -- theme='light' opened dark, and ? (help), the remote
        # connection status, the no-autofill and text-input guards were
        # all missing.  Init scripts run as the page loads, in a tab and
        # in a notebook alike, and belong to this plotter alone.
        ctx = getattr(self, "_app_context", None)
        if ctx is not None and hasattr(ctx, "add_init_script"):
            ctx.add_init_script(code=cb.code, args=dict(cb.args),
                                description="visplot: on page load")
            return
        from bokeh.events import DocumentReady
        from bokeh.io import curdoc
        curdoc().js_on_event(DocumentReady, cb)
        if getattr(self, "_owns_window", False):
            _TAB_DOCUMENT_READY.append(cb)

    def _install_connection_status(self) -> None:
        '''For a remote session: every 2 s while the busy chip is up, ask
        ``_handle_conn_state`` and put its answer in the chip.  Nothing for
        a local session (no ``conn`` pipe).'''
        if "conn" not in getattr(self, "_pipe", {}):
            return
        try:
            from bokeh.models import CustomJS
            cb = CustomJS(args={"pipe": self._pipe["conn"], "id": self._ids["conn"]},
                          code=_CONNECTION_STATUS_JS)
            self._on_document_ready(cb)
        except Exception as exc:                      # noqa: BLE001 -- a missing nicety
            log.debug("connection status in the busy chip not installed: %s", exc)

    def _help_sources(self) -> list:
        """What **?** reads, in order (help_text.py): every status-area
        help Div (one shows at a time), then the status row's warning and
        status text."""
        return self._hint_divs() + [self._notify_div, self._status_div]

    def _help_button(self, theme_btn):
        """The toolbar's Help button, and the page-wide ? key
        (help_text.py), installed once at page load.  Both open the
        documentation copy for this cubevis (``help_text.docs_base``)."""
        base = _helptext.docs_base()
        btn = Button(label="? Help", button_type="default", width=70)
        btn.js_on_click(CustomJS(args={"base": base}, code=_helptext.HELP_BUTTON_JS))
        try:
            args = {"base": base, "sources": self._help_sources(),
                    "status_row": self._status_row}
            self._on_document_ready(CustomJS(args=args, code=_helptext.KEY_HANDLER_JS))
        except Exception as exc:                      # noqa: BLE001
            log.debug("help key not installed: %s", exc)
        return btn

    def _install_text_input_view_guard(self) -> None:
        """Guard text-input views that Bokeh builds but never renders
        (``_TEXT_INPUT_VIEW_GUARD_JS``), once per page, at load -- before
        any gear tab is added, which is when such views are made.
        Non-fatal if unavailable."""
        try:
            from bokeh.models import CustomJS
            self._on_document_ready(CustomJS(code=_TEXT_INPUT_VIEW_GUARD_JS))
        except Exception as exc:                      # noqa: BLE001
            log.debug("text input view guard not installed: %s", exc)

    def _install_no_autofill(self) -> None:
        """Stop the browser offering its form history ("80", "90", ...) in
        every text field of the page (pre-preview feedback, 2026-11-18).

        Bokeh's ``TextInput`` has no property for the ``<input>``'s
        ``autocomplete`` attribute, and the inputs live in shadow roots
        built when each widget is first shown (gear tabs add theirs
        later), so per-widget wiring at construction cannot reach them
        all; ``antenna_baseline_select.NO_AUTOFILL_JS`` did it for the
        three selection text boxes only.  This installs, once per page,
        two capturing listeners (``_NO_AUTOFILL_PAGE_JS``) that mark any
        text input the pointer or the keyboard focus reaches, before the
        browser decides to show its list.  Non-fatal if unavailable."""
        try:
            from bokeh.models import CustomJS
            self._on_document_ready(CustomJS(code=_NO_AUTOFILL_PAGE_JS))
        except Exception as exc:                      # noqa: BLE001 -- a missing nicety
            log.debug("page-wide autocomplete=off not installed: %s", exc)

    def _apply_startup_theme(self, layout) -> None:
        """Run the theme restyle once at document load, if starting light.

        The Light/Dark toggle restyles on its ``"active"`` change event,
        which cannot fire at load, so a ``theme="light"`` launch would
        otherwise build dark chrome and never restyle it.  This attaches
        the *same* ``_THEME_RESTYLE_JS`` body to the document-ready
        event with ``light`` baked in, so there is still only one copy of
        the styling code.

        Dark needs no startup pass: it is what the widgets are
        constructed with.

        Failure here is non-fatal and logged.  A document-ready hook is
        the one part of this that depends on how the surrounding app
        context emits its Document, so if it is unavailable the plot
        still renders -- in dark chrome, with a warning, which is the
        old behaviour rather than a broken one.
        """
        if self._theme != "light":
            return
        try:
            from bokeh.models import CustomJS

            cb = CustomJS(args=dict(self._theme_restyle_args),
                          code="const light = true;\n" + _THEME_RESTYLE_JS)
            self._on_document_ready(cb)
        except Exception as exc:
            log.warning(
                "could not apply theme='light' at startup (%s); the GUI "
                "will open in dark chrome -- use the Light/Dark toggle. "
                "Palettes were resolved for light, so contrast will be "
                "poor until you do.", exc,
            )

    def _build_panel_view(self) -> None:
        """Phase 3 in panel mode (``panel()``, the vispanel task, 2026-12-03):
        slot A's active panel and nothing around it.

        The panel's own ``layout`` is the figure and its info column (cursor
        readout, legend, colorbar); pan/zoom re-render and hover go over the
        panel's own comm handlers, so none of ``_build_gui`` is needed -- no
        sidebar, toolbar, gear, status bar, flag callbacks or page
        snapshot.  The colorbar is filled once here (``colorbar_html`` is
        on demand: a raster's costs a histogram of the aggregation).  The
        control pipe's handlers (``_build_comm``) stay registered; nothing
        on this page sends to them.
        """
        panel = self._panel_view_panel()
        slot = self._slots[0]
        try:
            panel._update_colorbar()            # fills the info column's Div
        except Exception:                                   # noqa: BLE001
            log.debug("panel view: colorbar failed", exc_info=True)
        # Both kinds' layouts, the one not shown hidden: the gear's
        # Raster / Scatter switch changes kind at Apply (cvShowKind,
        # step 4, 2026-12-05).
        slot.raster.layout.visible = (slot.kind == "raster")
        slot.scatter.layout.visible = (slot.kind == "scatter")
        if self._theme == "dark":
            # a browser tab's page around the panel (a notebook keeps its own)
            self._app_context.add_init_script(
                code="document.body.style.background = '#181825';"
                     "document.documentElement.style.background = '#181825';",
                description="dark page background",
            )
        # One status line under the panel: the file and what was read
        # (the app's status bar; the figure's title names the axes).
        self._status_div = Div(
            text=self._status_text(), sizing_mode="stretch_width",
            height=_PANEL_STATUS_HEIGHT,
            styles={"font-size": "11px", "padding": "2px 8px",
                    "color": "var(--cv-info-fg, #cdd6f4)" if self._theme == "dark" else "#444",
                    "white-space": "nowrap", "overflow": "hidden",
                    "text-overflow": "ellipsis"},
        )
        gear_col = self._build_panel_gear()
        plots = column(slot.raster.layout, slot.scatter.layout, sizing_mode="stretch_width")
        self._app_context.ui = column(
            row(plots, gear_col, sizing_mode="stretch_width"),
            row(self._status_div, sizing_mode="stretch_width",
                # the status text is light in the dark theme: not on a light page
                styles={"background": "#1e1e2e"} if self._theme == "dark" else {}),
            sizing_mode="stretch_width")
        # the companion's page rules (hide the picture while live, the dead
        # GUI when no plotter answers); harmless where there is no companion
        self._app_context.add_init_script(
            code=_PANEL_PAGE_JS,
            args=dict(ctrl=self._pipe["control"], ids=self._ids,
                      snap_key=self._companion_key),
            description="panel page")

    def _build_gear_column(self, slot, dark, *, header, plot_btn, extra=(), tail=(),
                           height=None):
        """A panel's gear column (issue #50, 2026-12-07): the panel's
        configuration beside its plot, opened and closed by the gear tool
        in the panel's toolbar.  One builder for visplot
        (one column per slot, beside that slot's panel; it replaced the
        sidebar's gear tabs) and vispanel (its one panel), so the two
        cannot drift apart.

        Holds *plot_btn*, the Raster / Scatter switch and *extra* on one
        top row; the
        staged-changes note; each kind's settings (axes, quantity,
        averaging, gaps, RMS windows, colorize, color scaling, info
        display -- ``_build_raster_config_panel`` /
        ``_build_scatter_config_panel``); then *tail*.  It stays open after
        a Plot until the gear closes it (Darrell, 2026-12-07: like
        vispanel; Pin, the panel's name and its close button dropped).
        *header* names the panel in the gear tool's tooltip.  Opening or closing it never sends anything to Python:
        the figure beside it is laid out narrower or wider, its ranges
        unchanged, so nothing is drawn again.

        Returns ``(column, rw, sw, kind_switch)``: *rw* / *sw* the raster
        / scatter widget dicts, *kind_switch* the slot's pending kind."""
        if not hasattr(self, "_icon_btn_css"):          # _build_sidebar makes it in the app
            self._icon_btn_css = InlineStyleSheet(css=_ICON_BTN_CSS)
        raster_panel, rw = self._build_raster_config_panel(slot, dark)
        scatter_panel, sw = self._build_scatter_config_panel(slot, dark)
        for kind, w in (("raster", rw), ("scatter", sw)):
            # Wired directly to this panel's own cursor / legend /
            # colorbar Divs (info_panel.py).  A raster has no legend.
            obj = getattr(slot, kind)
            divs = {"cursor": obj._info_div, "colorbar": obj._colorbar_content}
            if kind == "scatter":
                divs["legend"] = obj._legend_content
            wire_info_display(divs, w["info_selectors"])
            # Cheap before a first render: colorbar_html() returns "" then.
            obj._update_colorbar()
            apply_info_defaults(divs, w["info_selectors"])

        # The slot's pending kind: switching only shows the other kind's
        # settings; Plot reads .active and changes the panel.
        kind_switch = RadioButtonGroup(labels=["Raster", "Scatter"],
                                       active=(0 if slot.kind == "raster" else 1),
                                       width=120, stylesheets=[dark])
        raster_panel.visible = (slot.kind == "raster")
        scatter_panel.visible = (slot.kind == "scatter")
        kind_switch.js_on_change("active", CustomJS(
            args=dict(raster_panel=raster_panel, scatter_panel=scatter_panel),
            code="raster_panel.visible = (cb_obj.active === 0);"
                 "scatter_panel.visible = (cb_obj.active === 1);"))

        # Raster/Scatter and the settings below are staged: nothing
        # changes on screen until Plot is pressed.  Nothing said so, and a
        # stakeholder clicking Raster concluded the control was broken.
        note = Div(text="<i>Changes apply when you press "
                        "<b>Plot &#9654;</b></i>",
                   stylesheets=[dark], margin=(2, 0, 4, 5))
        inner = _PANEL_GEAR_WIDTH - 16
        col = column(
            # One top row, no panel name and no close button (Darrell,
            # 2026-12-07): Plot, then the Raster / Scatter switch, then any
            # extras (visplot's Swap, which vispanel does not have).  The
            # gear opens and closes the column.
            row(plot_btn,
                Tip(kind_switch, tooltip=self._tt("Switch this panel between raster and "
                                                 "scatter (applied by Plot)")),
                *extra, styles={"align-items": "center"}, width=inner),
            note, raster_panel, scatter_panel, *tail,
            width=_PANEL_GEAR_WIDTH, height=height, visible=False,
            css_classes=["cv-gear"],
            styles={"overflow-y": "auto", "overflow-x": "hidden", "padding": "4px 6px",
                    "background": "#1e1e2e" if self._theme == "dark" else "#f5f5f5",
                    "border-left": "1px solid #45475a"},
            stylesheets=[dark])
        # Every part keeps its own height and the column scrolls, as the
        # app's sidebar (2026-10-08): Bokeh caps each child of a column at
        # max-height: 100%, so with the column's fixed height the parts
        # were squeezed and drawn over each other.
        for child in col.children:
            child.styles = {**dict(child.styles or {}), "max-height": "none"}
        # for the Light / Dark toggle (_THEME_RESTYLE_JS: stylesheets[0])
        self._gear_theme_widgets = list(getattr(self, "_gear_theme_widgets", [])) + [
            kind_switch, note,
            *[w for w in extra if getattr(w, "stylesheets", None)]]
        # The gear is a toolbar tool, one per kind's figure; either opens
        # and closes the same column.  The panel opened last is the one
        # "Save my defaults…" prefers when none is open (prefs.choose_panel).
        from bokeh.models import CustomAction
        for kind_panel in (slot.raster, slot.scatter):
            kind_panel.figure.add_tools(CustomAction(
                icon=_GEAR_ICON_DATA_URI,
                description=f"Configure {header}: axes, quantity, scaling, averaging",
                callback=CustomJS(args=dict(col=col, slot_id=slot.id), code=_GEAR_TOGGLE_JS)))
        # Keep this panel's plot toolbar shown while its gear column is
        # open (Darrell, 2026-12-08): with compact_toolbar the toolbar
        # auto-hides as soon as the mouse leaves the plot -- e.g. into the
        # column -- which hid the gear that closes it.  Closing the column
        # restores auto-hide.  On "visible" so every way of opening it
        # (the gear, Plot's cvOpenGear, a restored page) is covered.
        col.js_on_change("visible", CustomJS(
            args=dict(col=col, compact=bool(self._compact_toolbar),
                      toolbars=[slot.raster.figure.toolbar, slot.scatter.figure.toolbar]),
            code="for (const t of toolbars) t.autohide = compact && !col.visible;"))
        return col, rw, sw, kind_switch

    def _build_panel_gear(self):
        """Panel mode's gear (step 4, 2026-12-05; the shared
        ``_build_gear_column`` since 2026-12-07) with **Plot ▶**, which
        sends ``{panels: {A: ...}}`` to ``_handle_plot`` (the cell's
        selection stays: the message names none) and draws the answer
        with ``cvApplyPanel``, and **Save my defaults…**, which saves the
        panel group only (source ``"standalone"``, prefs.assemble_save).
        Returns the gear column; it starts hidden."""
        slot = self._slots[0]
        dark = self._dark()
        # no dark sheet: it would hide button_type's green / orange
        # Called Plot ▶ as visplot's (2026-12-07; was "Apply"): the same
        # button in both, sending the same payload (_PANEL_PAYLOAD_JS).
        apply_btn = Button(label="Plot \u25b6", button_type="success", width=72)
        save_btn = Button(label="Save my defaults\u2026", width=150, stylesheets=[dark])
        path_input = TextInput(value=str(self._prefs_file_in_use()), title="Save to",
                               sizing_mode="stretch_width", stylesheets=[dark])
        save_go = Button(label="Save", width=60, stylesheets=[dark])
        save_row = column(path_input, save_go, visible=False, sizing_mode="stretch_width")
        fig_h = int(getattr(self._panel_view_panel().figure, "height", None) or 500)
        gear_col, rw, sw, kind_switch = self._build_gear_column(
            slot, dark, header="Panel", plot_btn=apply_btn,
            tail=(save_btn, save_row), height=fig_h)
        self._panel_axis_widgets = {slot.id: {"raster": rw, "scatter": sw}}
        self._panel_kind_switch = {slot.id: kind_switch}

        # the widgets the page reads (the dicts also hold Python-only objects)
        rw = {k: rw[k] for k in ("y_sel", "x_sel", "q_sel", "avg_sel", "detrend_sel",
                                 "twin_sel", "cwin_sel", "border_sel", "bcombine_sel",
                                 "corr_sel", "tgaps_sel", "fgaps_sel")}
        sw = {k: sw[k] for k in ("x_sel", "y_sel", "colorize_handles", "avg_time_sel",
                                 "avg_chan_sel", "avg_mode_sel", "detrend_sel", "twin_sel",
                                 "cwin_sel", "tgaps_sel", "fgaps_sel", "mirror_cb")}
        handles = dict(
            name="panel", raster_fig=slot.raster.figure, scatter_fig=slot.scatter.figure,
            raster_img=slot.raster._image_source, scatter_img=slot.scatter._image_source,
            raster_state=slot.raster._state_source, scatter_state=slot.scatter._state_source,
            raster_cmap_sync=[m for m in getattr(slot.raster, "_cmap_sync", None) or [] if m is not None],
            scatter_cmap_sync=list(getattr(slot.scatter, "_cmap_sync", None) or []),
            raster_cursor=slot.raster._info_div, scatter_cursor=slot.scatter._info_div,
            raster_layout=slot.raster.layout, scatter_layout=slot.scatter.layout,
            raster_colorbar=slot.raster._colorbar_content,
            scatter_colorbar=slot.scatter._colorbar_content,
            scatter_legend=slot.scatter._legend_content,
            title_size_one=TITLE_FONT_SIZE, title_size_two=TITLE_FONT_SIZE_TWO_LINE,
            cursor_placeholder=CURSOR_PLACEHOLDER_HTML)
        apply_btn.js_on_event("button_click", CustomJS(
            args=dict(ctrl=self._pipe["control"], ids=self._ids, slot_id=slot.id,
                      apply_btn=apply_btn,
                      kind_switch=kind_switch, rw=rw, sw=sw, h=handles,
                      status_div=self._status_div),
            code=(_CV_SET_BUSY_JS + _PANEL_PAYLOAD_JS + _PANEL_SIG_JS + _APPLY_PANEL_JS
                  + _PANEL_APPLY_JS)))
        self._attach_panel_pending(apply_btn, kind_switch, rw, sw)

        save_btn.js_on_event("button_click", CustomJS(
            args=dict(row=save_row, path_input=path_input), code=_SAVE_PREFS_OPEN_JS))
        save_go.js_on_event("button_click", CustomJS(
            args=dict(ctrl=self._pipe["control"], ids=self._ids, slot_id=slot.id,
                      kind_switch=kind_switch, rw=rw, sw=sw, path_input=path_input,
                      status_div=self._status_div),
            code=_PANEL_SAVE_PREFS_JS))
        return gear_col

    def _attach_panel_pending(self, apply_btn, kind_switch, rw, sw) -> None:
        """Apply orange while unapplied (2026-12-06; Plot ▶'s rule,
        ``_attach_plot_pending``, except that undoing a change, or
        switching back to the kind applied, turns it green again: the
        mark compares what Apply would send with what it last sent).
        Hooks every control Apply reads -- the ``rw`` / ``sw`` widgets,
        the colorize handles inside them, and the kind switch."""
        from bokeh.models import (CheckboxGroup, MultiChoice, RadioButtonGroup,
                                  RadioGroup, Select, TextInput)
        args = dict(apply_btn=apply_btn, kind_switch=kind_switch, rw=rw, sw=sw)
        mark = CustomJS(args=args, code=_PANEL_PAYLOAD_JS + _PANEL_SIG_JS + _PANEL_PENDING_JS)
        seen = set()

        def hook(w):
            if w is None or id(w) in seen:
                return
            seen.add(id(w))
            if isinstance(w, dict):
                for v in w.values():
                    hook(v)
            elif isinstance(w, (list, tuple)):
                for v in w:
                    hook(v)
            elif isinstance(w, (Select, TextInput, MultiChoice)):
                w.js_on_change("value", mark)
            elif isinstance(w, (CheckboxGroup, RadioButtonGroup, RadioGroup)):
                w.js_on_change("active", mark)
        hook(rw)
        hook(sw)
        hook(kind_switch)
        self._app_context.add_init_script(
            code=_PANEL_PAYLOAD_JS + _PANEL_SIG_JS + _PANEL_APPLIED_INIT_JS, args=args,
            description="vispanel: what Apply last sent is what the page shows")

    def _panel_view_height(self) -> int:
        """Panel mode's notebook box: the figure's height and its info
        column's items as built (cursor readout; legend and colorbar when
        shown), with the column's gaps (``info_panel.ITEM_HEIGHTS``)."""
        from .info_panel import ITEM_HEIGHTS
        panel = self._panel_view_panel()
        fig = getattr(panel, "figure", None)
        h = (int(getattr(fig, "height", None) or 500) + ITEM_HEIGHTS["cursor"]
             + _PANEL_STATUS_HEIGHT)
        for name, div in (("legend", getattr(panel, "_legend_content", None)),
                          ("colorbar", getattr(panel, "_colorbar_content", None))):
            if div is not None and div.visible:
                h += ITEM_HEIGHTS[name]
        return h + 24

    def _panel_view_panel(self):
        """The one panel object panel mode shows: slot A's, of its kind."""
        slot = self._slots[0]
        return slot.raster if slot.kind == "raster" else slot.scatter

    def _build_gui(self) -> None:
        """Phase 3 (GUI only): toolbar sync, flag callbacks, layout."""
        # ------------------------------------------------------------------ #
        # Synchronise Bokeh toolbars between the two *currently displayed*  #
        # figures. js_on_change on the toolbar model property fires when    #
        # the user activates a tool via the Bokeh UI.                      #
        #                                                                    #
        # Position-based (self._pos0/self._pos1), not all-four: syncing pan #
        # tool state only makes sense between the two figures a user can    #
        # actually see/interact with side by side right now — the other    #
        # two panel objects have no visible toolbar to sync in the first    #
        # place. Uses self._slot_display_order indirectly via _pos0/_pos1,  #
        # so this keeps tracking "whatever's currently adjacent on screen"  #
        # if a future swap changes which slot is drawn where. (Kind         #
        # switching, if/when built, would need this re-wired per switch —   #
        # out of scope here, same as the rest of Group 3.)                  #
        # ------------------------------------------------------------------ #
        _sync_drag_code = """
const t = cb_obj.active_drag;
if (!t) { other.active_drag = null; return; }
for (const dt of other.tools) {
    if (dt.type === t.type) { other.active_drag = dt; return; }
}
"""
        _sync_scroll_code = """
const t = cb_obj.active_scroll;
if (!t) { other.active_scroll = null; return; }
for (const dt of other.tools) {
    if (dt.type === t.type) { other.active_scroll = dt; return; }
}
"""
        pos0_tb = self._pos0.figure.toolbar
        pos1_tb = self._pos1.figure.toolbar

        pos0_tb.js_on_change("active_drag",
            CustomJS(args={"other": pos1_tb}, code=_sync_drag_code))
        pos1_tb.js_on_change("active_drag",
            CustomJS(args={"other": pos0_tb}, code=_sync_drag_code))
        pos0_tb.js_on_change("active_scroll",
            CustomJS(args={"other": pos1_tb}, code=_sync_scroll_code))
        pos1_tb.js_on_change("active_scroll",
            CustomJS(args={"other": pos0_tb}, code=_sync_scroll_code))

        # ------------------------------------------------------------------ #
        # Wire flag/unflag callbacks on all four panel objects (not just    #
        # the two currently kind-active ones — same all-four reasoning as   #
        # above). Registering this is harmless even when                    #
        # enable_flagging=False — with no FlagTool present on a figure's    #
        # toolbar, nothing in the browser ever sends _msg_select for it, so #
        # these closures simply never fire. Dispatch is by each object's    #
        # own actual kind (two objects get the raster callback, two get     #
        # the scatter callback) — kind-based, not slot- or position-based,  #
        # since _handle_box_select's raster/scatter interpretation is       #
        # inherently a kind concern. Note: _handle_box_select() itself      #
        # still reads self._raster_x/self._scatter_x (today's single        #
        # global axis state) to interpret coordinates — correct today only  #
        # because only the two currently-displayed figures can actually    #
        # fire a select event from the browser; becomes Group 3's problem   #
        # once per-slot axis state exists.                                  #
        # ------------------------------------------------------------------ #
        # FlagDB v2: each figure's callback carries the panel OBJECT that
        # fired, so the box is interpreted with that panel's own axes,
        # correlation and visible layers (not the global _raster_x/... shims).
        def _make_select(obj, kind):
            async def _select(msg, context=None, self=self):
                return await self._handle_box_select(msg, panel=kind, obj=obj)
            return _select

        for slot in self._slots:
            slot.raster.register_select_callback(_make_select(slot.raster, "raster"))
            slot.scatter.register_select_callback(_make_select(slot.scatter, "scatter"))

        # ------------------------------------------------------------------ #
        # Build layout                                                         #
        # ------------------------------------------------------------------ #
        inner_layout = self._build_layout()
        self._app_context.ui = inner_layout

        # Last, so every model the restyle touches already exists.
        self._apply_startup_theme(inner_layout)
        self._install_connection_status()
        self._install_no_autofill()
        self._install_text_input_view_guard()
        self._install_page_reattach()

    # ====================================================================== #
    # Stage 1b.5 — slot lookup + Stage 1b compatibility properties           #
    # (properties are still TEMPORARY, see docstrings)                      #
    # ====================================================================== #

    def _slot_by_id(self, slot_id: str) -> "_PanelSlot":
        """Look up a ``_PanelSlot`` by its id (``"A"`` / ``"B"``).

        Small helper introduced with the Stage 1b.5 refactor — centralizes
        the id→record lookup so callers don't index ``self._slots``
        positionally. Raises ``ValueError`` on an unknown id, same
        validation ``_activate_slot_kind()`` did directly before this
        refactor.
        """
        for slot in self._slots:
            if slot.id == slot_id:
                return slot
        raise ValueError(f"slot must be one of "
                          f"{[s.id for s in self._slots]!r}; got {slot_id!r}")

    @property
    def _pos0(self):
        """Whichever panel object is currently drawn first/left/top.

        Added 2026-07-31 (Group 1 rework) as the *position*-indexed
        counterpart to the *kind*-indexed ``self._raster``/``self._scatter``
        below — deliberately separate properties, not aliases, because
        kind and screen position are independent axes now that
        ``self._slot_display_order`` exists. Layout/display code (which
        figure is drawn where, toolbar sync between whatever's currently
        adjacent on screen, cursor-span sync) should read this; code that
        cares about "the raster config" specifically regardless of where
        it's drawn (``doPlot``'s JS args, ``_handle_plot()``) should keep
        using ``self._raster``/``self._scatter`` — that split hasn't been
        touched by this rework and still depends on Group 3 (per-slot axis
        controls, not yet designed).
        """
        return self._slots[self._slot_display_order[0]].active

    @property
    def _pos1(self):
        """Whichever panel object is currently drawn second/right/bottom.

        See ``self._pos0`` above for the position-vs-kind distinction.
        """
        return self._slots[self._slot_display_order[1]].active

    @property
    def _raster(self) -> "VisibilityRaster":
        """Whichever slot currently holds the raster kind.

        Temporary compatibility shim, unchanged in behavior from Stage 1b —
        only its storage moved (Stage 1b.5: sourced from ``self._slots``
        instead of named ``self._slot_a_raster``/``self._slot_b_raster``
        attributes). Correct as long as at most one slot is raster at a
        time — true for the entire session today, since nothing calls
        ``_activate_slot_kind()`` yet (gear/Tabs, a later stage, is what
        will eventually wire a UI trigger to it) — so slot A stays raster /
        slot B stays scatter throughout. This property exists so the ~60
        existing references elsewhere in this class (hover probes, flag
        tools, crosshair sync, ``doPlot``'s JS args, etc.) keep working
        completely unchanged during Stage 1b/1b.5.

        It does **not** solve the deeper problem: once kind-switching is
        actually wired up, both slots could independently hold the same
        kind (two rasters, two scatters) or neither could — "the raster
        panel" stops being well-defined. At that point every one of those
        ~60 references needs to become properly slot-indexed instead of
        kind-indexed; this shim only buys time until that stage, it isn't
        the fix for it. Falls back to the first slot's (deferred,
        unrendered) raster object if no slot is currently raster.
        """
        for slot in self._slots:
            if slot.kind == "raster":
                return slot.raster
        return self._slots[0].raster

    @property
    def _scatter(self) -> "VisibilityScatter":
        """Whichever slot currently holds the scatter kind.

        Same temporary-shim caveats as ``self._raster`` above — see that
        docstring. Falls back to the last slot's (deferred, unrendered)
        scatter object if no slot is currently scatter — matches Stage 1b's
        original fallback-to-slot-B behavior, since slot B is
        ``self._slots[-1]`` in today's two-slot ordering.
        """
        for slot in self._slots:
            if slot.kind == "scatter":
                return slot.scatter
        return self._slots[-1].scatter

    async def _activate_slot_kind(self, slot: str, kind: str) -> None:
        """Switch which kind (raster/scatter) is active for a slot.

        Real, testable Python-level infrastructure — not yet wired to any
        UI trigger. Updates the slot's active-kind state and, if the
        target object has never been rendered (``defer_initial_render``
        left it as an empty shell — see decision 11), performs its first
        real render now, reusing the same ``update_axes()`` mechanism
        already used for axis changes rather than a new one.

        Parameters
        ----------
        slot : ``"A"`` | ``"B"``
        kind : ``"raster"`` | ``"scatter"``

        Notes
        -----
        Deliberately does **not** attempt to keep ``self._raster``/
        ``self._scatter`` well-defined in every resulting state (e.g. after
        switching slot B to raster while slot A is already raster, both
        slots are raster and ``self._scatter`` falls back to the last
        slot's scatter object, which is what a caller would see even though
        that's not really "the" scatter panel in any deep sense). That
        ambiguity is real but out of scope for Stage 1b/1b.5 — nothing
        calls this method from the browser yet, so it's only reachable from
        direct Python/test code until gear/Tabs and the Stage 1c
        slot-indexing rework land.

        Stage 1b.5 change: mutates the looked-up ``_PanelSlot.kind`` field
        (via ``self._slot_by_id()``) instead of ``setattr`` on a
        ``f"_slot_{slot.lower()}_kind"`` attribute name — same effect,
        sourced from the new record instead of a named attribute.

        Async (2026-09): its only caller, ``_handle_plot()``, is itself
        async and already needs ``await`` here for the same reason it
        wraps its own direct ``update_axes()`` calls in
        ``asyncio.to_thread`` — this method's own first-render call
        below is exactly that same kind of potentially-slow, real-backend
        call, made through a different path.
        """
        panel_slot = self._slot_by_id(slot)  # raises ValueError on bad id
        if kind not in ("raster", "scatter"):
            raise ValueError(f"kind must be 'raster' or 'scatter'; got {kind!r}")

        panel_slot.kind = kind

        panel = panel_slot.raster if kind == "raster" else panel_slot.scatter
        if kind == "raster":
            never_rendered = panel.agg is None
        else:
            # POST-2026-09: _layer_dfs is permanently [None] * n now (see
            # ScatterRenderResult's docstring in data/reader.py) -- kept
            # only so VisibilityScatter._handle_probe's own guards
            # degrade gracefully, never populated with real data. Using
            # it here always evaluated True, forcing an unconditional
            # re-render on every _activate_slot_kind() call regardless
            # of whether the panel had already rendered. _layer_images
            # is the field that actually reflects render state now --
            # same check VisibilityScatter.update_axes()/_reshade() use
            # internally.
            never_rendered = all(img is None for img in panel._layer_images)

        if never_rendered:
            # Force-activate via the same mechanism update_axes() already
            # uses for real axis changes (decision 11's self._agg-is-None /
            # all-layer-dfs-None guard). async + to_thread + this panel's
            # own _render_lock -- same reasoning as _handle_plot's own
            # update_axes() calls just above in this file.
            async with panel._render_lock:
                if kind == "raster":
                    await asyncio.to_thread(
                        panel.update_axes,
                        y_dim=panel._y_dim, x_dim=panel._x_dim,
                        quantity=panel._quantity, polarization=panel._polarization,
                    )
                else:
                    await asyncio.to_thread(panel.update_axes, x_dim=panel._x_dim)

    # ====================================================================== #
    # Public entry point                                                       #
    # ====================================================================== #

    @classmethod
    def panel(
        cls,
        *,
        vis:              Optional[str] = None,
        ms:               Optional[str] = None,
        ps:               Optional[str] = None,
        backend:          str           = "auto",
        remote_endpoint:  Optional[str] = None,
        kernel_name:      Optional[str] = None,
        field:            str           = "",
        spw:              str           = "",
        antenna:          str           = "",
        scan:             str           = "",
        timerange:        str           = "",
        uvrange:          str           = "",
        correlation:      str           = "",
        datacolumn:       str           = "data",
        autocorr:         str           = "exclude",
        kind:             Optional[str] = None,
        preset:           Optional[str] = None,
        raster_y:         Optional[str] = None,
        raster_x:         Optional[str] = None,
        raster_qty:       Optional[str] = None,
        raster_corr:      str           = "auto",
        scatter_x:        Optional[str] = None,
        scatter_y:        Optional[str] = None,
        averaging:        str           = "vector",
        baseline_order:   str           = "number",
        baseline_combine: str           = "mean",
        detrend:          bool          = True,
        stat_time_window                = "auto",
        stat_chan_window                = "off",
        scatter_avg_time                = "off",
        scatter_avg_chan                = "off",
        scatter_uv_mirror: bool         = True,
        time_gaps:        Optional[str] = None,
        freq_gaps:        Optional[str] = None,
        time_labels:      Optional[str] = None,
        time_range:       tuple[float, float] | list[float] | None = None,
        freq_range:       tuple[float, float] | list[float] | None = None,
        uvdist_range:     tuple[float, float] | list[float] | None = None,
        height:           int | None    = None,
        theme:            Optional[str] = None,
        raster_cmap:      Optional[str] = None,
        scatter_cmap:     Optional[str] = None,
        headless:         bool          = False,
        transport:        str           = "auto",
        plotfile:         Optional[str] = None,
        frame_cache_mb:   Optional[float] = None,
        prefs:            str | dict | bool | None = None,
    ) -> "VisibilityPlotter":
        """One raster or scatter plot panel of visibility data.

        The panel of ``visplot`` on its own: a figure with its colorbar and
        a status line, panning, zooming and hover, and the panel's settings
        (axes, quantity, scaling, averaging).  Which data is read
        (``field``, ``spw``, ``antenna``, ...) is given here; to read other
        data, call it again (in a notebook, run the cell again).  No
        sidebar, iteration, grid, or flagging: that is ``visplot``.

        ``kind`` picks a raster or a scatter panel; a ``preset`` with one
        panel (``"vplot"``, ``"waterfall"``, ...) gives its axes.
        ``height`` is the panel's height in pixels (its width is the
        cell's, or the browser tab's).  ``plotfile`` writes a PNG with no
        GUI.  The other arguments are ``visplot``'s.

        Used by the ``vispanel`` task layers (``sync_layers``: this method
        is their ``entry``).  Returns a ``VisibilityPlotter`` in panel mode.
        """
        if preset in _PAIR_PRESETS:
            raise ValueError(
                f"preset={preset!r} shows two panels (use "
                f"visplot(preset={preset!r}) for them); one-panel presets: "
                + ", ".join(sorted(_PRESETS)))
        if height is not None and (isinstance(height, bool) or not isinstance(height, int)
                                   or height <= 0):
            raise ValueError(f"height must be a positive number of pixels, not {height!r}")
        return _VisibilityPanel(
            vis=vis, ms=ms, ps=ps, backend=backend,
            remote_endpoint=remote_endpoint, kernel_name=kernel_name,
            field=field, spw=spw, antenna=antenna, scan=scan,
            timerange=timerange, uvrange=uvrange, correlation=correlation,
            datacolumn=datacolumn, autocorr=autocorr,
            kind=kind, preset=preset,
            raster_y=raster_y, raster_x=raster_x, raster_qty=raster_qty,
            raster_corr=raster_corr, scatter_x=scatter_x, scatter_y=scatter_y,
            averaging=averaging, baseline_order=baseline_order,
            baseline_combine=baseline_combine, detrend=detrend,
            stat_time_window=stat_time_window, stat_chan_window=stat_chan_window,
            scatter_avg_time=scatter_avg_time, scatter_avg_chan=scatter_avg_chan,
            scatter_uv_mirror=scatter_uv_mirror,
            time_gaps=time_gaps, freq_gaps=freq_gaps, time_labels=time_labels,
            time_range=time_range, freq_range=freq_range, uvdist_range=uvdist_range,
            row_height=height, theme=theme,
            raster_cmap=raster_cmap, scatter_cmap=scatter_cmap,
            headless=headless, transport=transport, plotfile=plotfile,
            frame_cache_mb=frame_cache_mb, prefs=prefs,
            # one panel, no flagging (flagging is visplot's, 2026-12-03)
            layout="one", pin_layout=True, enable_flagging=False,
        )

    def show(self, redisplay: bool = False) -> "Showable":
        """Display the plotter in a Jupyter notebook cell.

        ``redisplay=True``: show the session this plotter is already running
        again, in this cell -- for a page reloaded when the notebook had not
        been saved since the first ``show()``, which leaves no GUI on the page
        while the session runs on in the kernel (``Showable.show``)."""
        from bokeh.io.state import curstate
        if redisplay:
            showable = getattr(self, "_showable", None)
            if showable is None:
                raise RuntimeError("show(redisplay=True): nothing shown yet; use show()")
            showable.show(redisplay=True)
            return None
        if not curstate().notebook:
            from bokeh.io import output_notebook
            output_notebook()

        app_id  = uuid4()
        context = exe.Context(exe.Mode.THREAD)
        app_context, task = self(context, app_id)

        future_holder = [None]

        def startup():
            future_holder[0] = context.execute(task, app_id)

        def get_future():
            if future_holder[0] is None:
                raise RuntimeError("VisibilityPlotter has not been launched yet")
            return future_holder[0]

        # The cell's width: the toolbar wraps and the panels follow
        # (a fixed 1200 px was cut off on the right, 2026-12-02).  Panel
        # mode: as high as the panel (figure and its info column).
        _nb_height = {}
        if self._panel_mode:
            _nb_height = {"notebook_height": self._panel_view_height()}
        self._showable = Showable(
            app_context, startup, get_future,
            notebook_sizing="stretch_width",
            name="visibility-panel-jpy" if self._panel_mode else "visibility-plotter-jpy",
            **_nb_height,
        )
        from cubevis.utils import is_colab
        # The companion: picture and state saved with the notebook.  Panel
        # mode draws its picture in the kernel (_panel_companion_png,
        # 2026-12-05) and restores nothing on a re-run (its arguments are
        # its state), so it looks for no saved view.
        self._companion_on = not is_colab()
        if self._companion_on:
            self._saved_view = None if self._panel_mode else self._find_saved_view()
            self._showable.set_companion(self._companion_for_show)
        return self._showable

    # ====================================================================== #
    # cubevis application protocol                                             #
    # ====================================================================== #

    def __call__(self, exec_context=None, task_id=None, *,
                 plotfile=None, nrows=None, ncols=None,
                 theme=None, dpi=100, layout=None, exprange=None, **selection):
        """Do the thing — display in a GUI, or write a PNG.

        The two modes are disjoint, so one verb serves both: a plotter
        built with ``headless=True`` has no GUI to launch, and one built
        without it has no reason to be called for output.

        **GUI mode** (``headless=False``) — unchanged::

            app_context, task = plotter(exec_context, app_id)

        **Headless mode** (``headless=True``) — writes a PNG and returns
        its absolute path::

            path = plotter(plotfile="amp_vs_uvdist.png")

        Iteration is repeated invocation.  The plotter holds the opened
        MS, so each call reuses the open handle rather than reopening --
        for a 43-antenna sweep that is one open instead of 43::

            for spw in (0, 1, 2, 3):
                plotter(plotfile=f"amp_spw{spw}.png", spw=[spw])

        Parameters
        ----------
        plotfile:
            Output path.  Defaults to a timestamped name derived from the
            MS, in the working directory.
        nrows, ncols:
            Grid shape.  Defaults follow ``layout``/the constructor's
            layout: ``"one"`` is 1x1, ``"side"`` 1x2, ``"over"`` 2x1.
        theme:
            ``"dark"`` or ``"light"``.  Sets **both** the palettes and
            the chrome, re-shading from cache if it differs from the
            constructor's -- so the two cannot diverge.  ``None``
            (default) keeps the constructor's theme.

            The constructor's ``theme`` *is* honoured in headless mode:
            it chooses the colormaps, which are applied at shade time.
            This parameter overrides it per call.
        dpi:
            Scales the chrome; the data area stays at the panel's canvas
            size.  See ``png_export``.
        layout:
            Override the constructor's layout for this call only
            (``"grid"`` writes Grid layout pages).
        exprange:
            Grid layout: which pages to write, for this call only (see the
            constructor's ``exprange``).  The return is then a list of
            paths when several pages are written.
        **selection:
            Any ``SelectionSpec`` field (``spw``, ``field_names``,
            ``scan``, ``time_range``, ``freq_range``, ``correlation``,
            ``antenna_names``, ``baselines``, ``channel_range``,
            ``data_column``).  Applied for this call and every subsequent
            one, so a loop that narrows once stays narrowed -- pass the
            field again to widen it back.
        """
        if not self._headless:
            if exec_context is None:
                raise TypeError(
                    "VisibilityPlotter(...) in GUI mode requires an "
                    "execution context; pass headless=True to write a PNG "
                    "instead"
                )
            self._open_channels()
            return self._app_context, exe.Task(self._task_server)

        return self._export_png(
            plotfile=plotfile, nrows=nrows, ncols=ncols,
            theme=theme, dpi=dpi, layout=layout, selection=selection,
            exprange=exprange,
        )

    def _export_png(self, *, plotfile=None, nrows=None, ncols=None,
                    theme=None, dpi=100, layout=None, selection=None, exprange=None,
                    viewports=None, announce=True):
        """Render the current configuration to a PNG; return its path.

        Re-queries only when *selection* actually changes something --
        a QUERY-level refresh in the ``refresh.py`` sense.  Calling this
        repeatedly with no selection change re-uses the cached
        aggregations and costs only the shade.
        """
        from ..gridplot.png_export import export_png

        lay = (layout or ("grid" if self._grid_on else self._layout)).lower()
        if lay == "grid":
            return self._export_grid_png(plotfile=plotfile, nrows=nrows, ncols=ncols,
                                         theme=theme, dpi=dpi, selection=selection,
                                         exprange=exprange)
        if nrows is None or ncols is None:
            nrows, ncols = {"one": (1, 1), "side": (1, 2),
                            "over": (2, 1)}.get(lay, (1, 2))
        n_panels = nrows * ncols
        panels = [self._pos0, self._pos1][:n_panels]

        if selection:
            # Only what this file shows is queried again (gridplot G0,
            # 2026-11-10: re-rendering all four panel objects made a
            # One-panel waterfall loop ~8x slower); the rest are brought up
            # to date when a later call shows them.
            self._apply_selection_overrides(selection, panels=panels)
        stale = getattr(self, "_stale_after_selection", None) or set()
        for panel in panels:
            if id(panel) in stale:
                stale.discard(id(panel))
                try:
                    panel.apply_refresh(_RefreshLevel.QUERY)
                except Exception as exc:
                    log.warning("re-render failed for %s: %s", type(panel).__name__, exc)

        if theme is not None and theme != self._theme:
            # One `theme` means one thing.  The constructor's `theme`
            # selects *palettes* -- baked into the pixels before
            # png_export ever sees them -- while export_png's selects
            # *chrome*.  Passing them separately is how you get
            # dark-conditioned ramps on a white ground: legible, but
            # fading toward the wrong background at the sparse end.
            #
            # So a call-time theme re-resolves the palettes too.  This is
            # a SHADE (refresh.py): no re-query, just a re-composite from
            # the cached aggregations.
            self.set_theme(theme)

        # viewports: one (x0, x1, y0, y1) or None per panel (vispanel's
        # export(): the view the browser last drew); None: full extent.
        vps = list(viewports or ()) + [None] * len(panels)
        rendered = [p.render_result(vp) for p, vp in zip(panels, vps)]

        path = (str(plotfile or "").strip()
                or (getattr(self, "_plotfile", None) or "")
                or self._default_plotfile())
        # row_height / column_width (2026-10-13): each row and column at
        # its own size.  The panels were drawn at these cells for the
        # constructor's layout, so the image stays 1:1; a layout= given
        # here only for this call scales the image into its cells.
        from ..gridplot.panel_sizes import cell_sizes, GRID
        sizes = {}
        if (nrows, ncols) == GRID.get(lay):
            cells = cell_sizes(self._row_height, self._column_width, lay)
            sizes = dict(row_heights=[cells[r * ncols][1] for r in range(nrows)],
                         col_widths=[cells[c][0] for c in range(ncols)])
        out = export_png(
            rendered, path,
            nrows=nrows, ncols=ncols,
            footer=self._status_text(),
            theme=theme, dpi=dpi, **sizes,
        )
        if announce:                     # the companion's pictures are not announced
            log.info("wrote %s", out)
        return out

    #: a grid cell's plot area for plotfile=, px, when row_height /
    #: column_width do not give one
    GRID_CELL = (300, 200)

    # ------------------------------------------------------------------ #
    # The Grid layout's own panel (gridplot G3, 2026-11-13)                 #
    # ------------------------------------------------------------------ #
    def grid_panel_settings(self) -> dict:
        """The ``grid_panel=`` dict that reproduces the panel the grid
        repeats: the keys of one ``panels=`` entry, with the color
        scaling and range only where they are not the quantity's
        default."""
        from .plot_summary import _slot_settings
        from .scaling_memory import default_scaling_settings
        d = _slot_settings(self, self._grid_slot)
        if d.get("kind") == "raster":
            r = self._grid_slot.raster
            dflt = default_scaling_settings(r._quantity)
            if d.get("scaling") == dflt.scaling:
                d.pop("scaling", None)
            for k in ("vmin", "vmax"):
                if k in d and d[k] == getattr(dflt, k):
                    d.pop(k)
        return d

    def set_grid_panel(self, settings: dict) -> None:
        """Make the panel the grid repeats *settings* (the keys of one
        ``panels=`` entry) on top of Panel A's defaults -- the color
        scaling and range are the quantity's defaults unless given.
        Validated as ``grid_panel=`` is; nothing is drawn (the grid draws
        its cells from it at the next Plot)."""
        base = dict(self._grid_cfg, scaling=None, vmin=None, vmax=None)
        c = dict(base)
        self._apply_panel_dict(c, dict(settings), "grid panel")
        if c.get("kind") == "raster":
            problem = raster_axes_problem(c["raster_y"], c["raster_x"])
            if problem:
                raise ValueError(f"grid panel: {problem}")
        self._grid_cfg = c
        self._configure_grid_slot(c)
        self._grid_tmpl_pending = False

    def _configure_grid_slot(self, c: dict) -> None:
        """Set slot G's two (never drawn) panels from the resolved
        settings *c*, without a query: VisGridSource copies them into
        each cell."""
        from .axes import AxisInfo
        from .scaling_memory import default_scaling_settings
        gs = self._grid_slot
        gs.kind = c["kind"]
        pols = self._selection.correlation or ["XX"]
        r = gs.raster
        r._y_dim, r._x_dim = c["raster_y"], c["raster_x"]
        r._y_info, r._x_info = AxisInfo.direct(r._y_dim), AxisInfo.direct(r._x_dim)
        r._quantity = c["raster_qty"]
        r._scaling_owner = r._quantity
        r._averaging = c["averaging"]
        r._baseline_order = c["baseline_order"]
        r._baseline_combine = c["baseline_combine"]
        r._detrend = bool(c["detrend"])
        r._stat_time_window = c["stat_time_window"]
        r._stat_chan_window = c["stat_chan_window"]
        r._corr_choice = c.get("raster_corr", "auto")
        r._polarization = _raster_polarization(r._corr_choice, pols)
        r._selection = self._selection
        st = default_scaling_settings(r._quantity,
                                      getattr(r, "_scaling_alpha_default", r._scaling_alpha),
                                      getattr(r, "_scaling_gamma_default", r._scaling_gamma))
        r._load_scaling_settings(st)
        if c.get("scaling"):
            r._scaling = c["scaling"]
        if c.get("vmin") is not None:
            r._scaling_vmin, r._zscore_vmin_auto = float(c["vmin"]), False
        if c.get("vmax") is not None:
            r._scaling_vmax = float(c["vmax"])
        sc = gs.scatter
        sc._x_dim = c["scatter_x"]
        sc._layers = sc._with_default_cmaps(_make_scatter_layers(
            c["scatter_y"], pols, cmaps=self._scatter_ramps))
        sc._avg_time, sc._avg_chan = c["scatter_avg_time"], c["scatter_avg_chan"]
        sc._uv_mirror = c.get("scatter_uv_mirror", True)
        sc._averaging = c["averaging"]
        if c.get("scatter_stat_own"):
            sc._detrend = bool(c["detrend"])
            sc._stat_time_window = c["stat_time_window"]
            sc._stat_chan_window = c["stat_chan_window"]
        sc._selection = self._selection

    def _grid_panel_from(self, slot) -> dict:
        """*slot*'s settings as a ``grid_panel=`` dict -- both kinds, so
        the grid's tab has both to show (the copy of Panel A)."""
        from .plot_summary import _slot_settings
        from .scaling_memory import default_scaling_settings
        kind = slot.kind
        try:
            slot.kind = "raster"
            d = _slot_settings(self, slot)
            slot.kind = "scatter"
            d.update({k: v for k, v in _slot_settings(self, slot).items()
                      if k not in ("kind", "averaging")})
        finally:
            slot.kind = kind
        d["kind"] = kind
        r = slot.raster
        if r._quantity is not None:
            dflt = default_scaling_settings(r._quantity)
            if d.get("scaling") == dflt.scaling:
                d.pop("scaling", None)
            for k in ("vmin", "vmax"):
                if k in d and d[k] == getattr(dflt, k):
                    d.pop(k)
        return d

    @staticmethod
    def _apply_drill_color(panel, col: dict) -> None:
        """Give a raster the grid panel's color scaling (a drill-down):
        scaling, alpha, gamma, and the range -- ``None`` is automatic."""
        from .scaling_memory import ScalingSettings
        cur = panel._current_scaling_settings()
        def num(v, dflt):
            try:
                return dflt if v is None else float(v)
            except (TypeError, ValueError):
                return dflt
        panel._load_scaling_settings(ScalingSettings(
            scaling=col.get("scaling") or cur.scaling,
            alpha=num(col.get("alpha"), cur.alpha),
            gamma=num(col.get("gamma"), cur.gamma),
            vmin=num(col.get("vmin"), None), vmax=num(col.get("vmax"), None)))
        panel._reshade_image()

    def _grid_tab_values(self) -> dict:
        """What the grid's tab shows for slot G's settings (the copy of
        Panel A is made in Python, so the browser is told)."""
        c = self._grid_cfg
        return {
            "kind": c["kind"],
            "ry": c["raster_y"].name, "rx": c["raster_x"].name,
            "rq": c["raster_qty"].name, "rk": c.get("raster_corr", "auto"),
            "ra": c["averaging"], "rb": c["baseline_order"],
            "rm": c["baseline_combine"],
            "rd": "remove" if c["detrend"] else "keep",
            "rt": _window_value(c["stat_time_window"]),
            "rc": _window_value(c["stat_chan_window"]),
            "sx": c["scatter_x"].name, "sy": c["scatter_y"].name,
            "sat": _window_value(c["scatter_avg_time"]),
            "sac": _window_value(c["scatter_avg_chan"]),
            "sam": c["averaging"],
            "scaling": c.get("scaling") or "auto",
            "vmin": "" if c.get("vmin") is None else f"{c['vmin']:.6g}",
            "vmax": "" if c.get("vmax") is None else f"{c['vmax']:.6g}",
        }

    def _grid_cell_size(self) -> tuple:
        w, h = self.GRID_CELL
        if isinstance(self._column_width, int) and not isinstance(self._column_width, bool):
            w = self._column_width
        if isinstance(self._row_height, int) and not isinstance(self._row_height, bool):
            h = self._row_height
        return int(w), int(h)

    def _grid(self):
        """The grid's source, configured from the grid's own panel (slot
        G, gridplot G3) and the selection as they are now."""
        from .vis_grid_source import VisGridSource
        if self._grid_source is None:
            self._grid_source = VisGridSource(self, self._iterate_by)
        gs = self._grid_slot
        gs.raster._selection = gs.scatter._selection = self._selection
        return self._grid_source.configure(template=gs.active, iterate_by=self._iterate_by)

    def _export_grid_png(self, *, plotfile=None, nrows=None, ncols=None, theme=None,
                         dpi=100, selection=None, exprange=None):
        """The Grid layout's pages as PNG files (gridplot G2): the pages
        ``exprange`` names, each a ``png_export`` page of the first panel
        once per baseline / antenna / ... (``iterate_by``).  Returns the
        path, or the list of paths when several pages are written."""
        import math
        import re
        from ..gridplot.png_export import export_png
        if selection:
            # nothing is drawn for the grid but its cells: the panels are
            # marked stale (gridplot G3: the grid has its own panel)
            self._apply_selection_overrides(selection, panels=[])
        if theme is not None and theme != self._theme:
            self.set_theme(theme)
        src = self._grid()
        rows = int(nrows or self._grid_shape[0])
        cols = int(ncols or self._grid_shape[1])
        labels = src.labels()
        rows, cols = fit_grid_shape(rows, cols, len(labels))   # as the browser shows it
        per = rows * cols
        n_pages = max(1, math.ceil(len(labels) / per))
        want = parse_exprange(exprange) if exprange is not None else self._exprange
        if want == "current":
            pages = [1]
        elif want == "all":
            pages = list(range(1, n_pages + 1))
        else:
            pages = [p for p in want if p <= n_pages]
            if len(pages) < len(want):
                log.warning("exprange: only %d page(s) at %d x %d; pages %s skipped",
                            n_pages, rows, cols, [p for p in want if p > n_pages])
            if not pages:
                raise ValueError(f"exprange: no page of {n_pages} is in {want}")
        base = (str(plotfile or "").strip() or (getattr(self, "_plotfile", None) or "")
                or self._default_plotfile())
        root, ext = os.path.splitext(base)
        ext = ext or ".png"
        vp = src.extent()
        size = self._grid_cell_size()
        footer = self._status_text()
        color = self._grid_color
        if color == "grid":
            src.wait_for_grid_range()
        out = []
        for page in pages:
            idx = list(range((page - 1) * per, min(len(labels), page * per)))
            rendered = src.render(idx, vp, size, color=color) if idx else []
            first = re.sub(r"[^\w.+-]+", "_", labels[idx[0]]) if idx else "empty"
            if "{page}" in base or "{value}" in base:
                path = base.replace("{page}", f"{page:02d}").replace("{value}", first)
            elif len(pages) > 1:
                path = f"{root}_page{page:02d}{ext}"
            else:
                path = base
            used_rows = max(1, math.ceil(max(1, len(rendered)) / cols))
            # a cell with axes of its own (an axes override) labels them
            own = any(getattr(rp, "own_scale", False) for rp in rendered)
            out.append(export_png(rendered, path, nrows=used_rows, ncols=cols,
                                  footer=footer, theme=self._theme, dpi=dpi,
                                  axes="each" if own else "outer"))
            log.info("wrote %s (grid page %d of %d)", out[-1], page, n_pages)
        return out[0] if len(out) == 1 else out

    def _apply_selection_overrides(self, overrides: dict, panels=None) -> None:
        """Update ``_selection`` in place and re-render the panels -- all of
        them, or only *panels*, the others then recorded as stale
        (``_stale_after_selection``) for ``_export_png`` to bring up to date
        when it next shows them.

        A ``QUERY``-level change (``refresh.py``): new rows are needed,
        so this is the one part of a headless export that touches the
        backend.  Unknown field names raise rather than being ignored --
        a silently dropped ``spw=[2]`` would write a file that looks
        right and contains the wrong data, which is the worst outcome
        available here.
        """
        from dataclasses import fields as _fields
        valid = {f.name for f in _fields(self._selection)}
        unknown = set(overrides) - valid
        if unknown:
            raise TypeError(
                f"unknown selection field(s): {sorted(unknown)}; "
                f"valid fields are {sorted(valid)}"
            )
        for key, value in overrides.items():
            setattr(self._selection, key, value)
        targets = list(self._all_panels) if panels is None else list(panels)
        stale = self.__dict__.setdefault("_stale_after_selection", set())
        if panels is not None:
            stale.update(id(p) for p in self._all_panels if p not in targets)
        for panel in targets:
            stale.discard(id(panel))
            try:
                panel.apply_refresh(_RefreshLevel.QUERY)
            except Exception as exc:
                log.warning("re-render failed for %s: %s",
                            type(panel).__name__, exc)

    async def _task_server(self):
        self._result_future = asyncio.Future()
        if self._owns_window and self._window_group is None:
            # The first plotter of this visplot() call ("Open MS...",
            # issue #49): the tabs it opens are served on this loop.
            from .open_ms import WindowGroup
            self._window_group = WindowGroup(self)
        try:
            await self._serve()
        finally:
            group = self._window_group
            if group is not None and group.root is not self:
                # A tab opened by Open MS: its data close with its tab
                # (the first plotter's are closed by the visplot task).
                self.close()
        if group is not None and group.root is self:
            # visplot() returns once every tab is done; the others run on
            # this loop, which asyncio.run would otherwise stop under them.
            await group.wait_for_others()
        return self.result()

    async def _serve(self):
        if self._comm_mgr.address:
            #
            # The serve() context manager must outlive any individual
            # connection. process_messages() is the *per-connection* handler
            # and returns every time a socket drops; keeping the listener open
            # across those returns is what makes reconnection possible. Only
            # _stop() -- via _shutdown_handler -- may resolve _result_future.
            #
            # The keepalive parameters let the server notice a dead peer in
            # ~30s instead of waiting out TCP timeouts. The frontend runs its
            # own application-level __ping__/__pong__ heartbeat, because
            # browsers cannot send WebSocket ping frames from JavaScript.
            #
            async with websockets.serve(
                self._comm_mgr.process_messages,
                self._comm_mgr.address[0],
                self._comm_mgr.address[1],
                ping_interval = 20,
                ping_timeout  = 10,
                close_timeout = 5,
            ):
                await self._result_future
        else:
            await self._comm_mgr.process_messages()

    def _stop(self, _=None):
        if self._result_future is not None and not self._result_future.done():
            self._result_future.set_result(None)

    def result(self):
        if self._result_future is None or not self._result_future.done():
            return None
        return self._result_future.result()

    def _open_channels(self):
        # Channels opened eagerly in __init__; this is a no-op guard.
        pass

    # ====================================================================== #
    # j2p handlers                                                             #
    # ====================================================================== #

    async def _handle_export(self, msg, context=None):
        """Export the current view to a PNG.

        The browser supplies what only it knows.  With no Bokeh server, a
        pan or zoom performed in the browser never reaches Python -- the
        figures' ``x_range``/``y_range`` are ``CustomJS``-mutated model
        properties, and those do not propagate back -- so a viewport
        obtained from ``self._pos0._x_range`` would be the *unzoomed*
        extent.  The same applies to the layout radio and the panel
        order.  Everything else (axes, selection, scaling, palettes,
        cached aggregations) Python already holds and must NOT be taken
        from the message.

        Re-shades from cache at the supplied viewport; never re-queries,
        so this is fast and shows exactly what is on screen rather than a
        fresh query that might differ.
        """
        import os
        from ..gridplot.png_export import export_png

        panels_msg = msg.get("panels") or []
        if msg.get("layout") in ("one", "side", "over"):
            self._layout = msg["layout"]
        self._adopt_sizes(msg)
        nrows = int(msg.get("nrows", 1) or 1)
        ncols = int(msg.get("ncols", len(panels_msg) or 1) or 1)
        path  = str(msg.get("path") or "").strip() or self._default_plotfile()

        rendered = []
        cell_size = None
        sizes_seen = []          # (w, h) per panel, in display order
        for entry in panels_msg:
            try:
                idx = int(entry.get("panel"))
                panel = self._all_panels[idx]
            except (TypeError, ValueError, IndexError):
                rendered.append(None)
                continue
            vp = entry.get("viewport")
            viewport = (tuple(float(v) for v in vp)
                        if vp and len(vp) == 4 else None)
            sz = entry.get("size")
            wh = None
            if sz and len(sz) == 2:
                try:
                    w, h = int(sz[0]), int(sz[1])
                    if w > 0 and h > 0:
                        wh = (w, h)
                except (TypeError, ValueError):
                    pass
            sizes_seen.append(wh)
            if cell_size is None and wh is not None:
                cell_size = wh
            try:
                rendered.append(panel.render_result(viewport))
            except Exception as exc:
                log.warning("render_result failed for panel %s: %s", idx, exc)
                rendered.append(None)

        if not any(r is not None for r in rendered):
            return {"status": "error", "message": "nothing to export"}

        try:
            # cell_size comes from the browser so the exported aspect
            # matches what is on screen.  It is NOT the canvas the image
            # was shaded at -- the layout resizes are client-side only --
            # so matplotlib scales the image into the box.  That trades
            # 1:1 pixels (tier 1, section 1) for matching the GUI, which
            # is the right trade for an export whose whole purpose is to
            # reproduce the view.  (The browser also sends each panel's
            # size, and redraws a panel when its size changes, so in
            # practice the image is at that size already.)
            out = export_png(
                rendered, path,
                nrows=nrows, ncols=ncols,
                footer=self._status_text(),
                theme=self._theme,
                cell_size=cell_size,
                # Rows / columns of different sizes (row_height lists,
                # 2026-10-13): each as on screen.
                **_grid_sizes(sizes_seen, nrows, ncols),
            )
        except Exception as exc:
            log.warning("export_png failed: %s", exc)
            return {"status": "error", "message": str(exc)}

        log.info("exported %s", out)
        return {"status": "ok", "path": out,
                "name": os.path.basename(out)}

    def _default_plotfile(self) -> str:
        """Where an export lands when the user names no file.

        Server-side, beside the process's working directory.  There is no
        Bokeh server and therefore no save dialog, and in
        JupyterLab-over-SSH the Python process is on a different machine
        from the browser -- so the file cannot be written "where the user
        is".  The resolved absolute path is returned to the client and
        shown, which is the honest substitute.
        """
        import os
        import time
        stem = os.path.basename(str(self._source_path or "visplot")).rstrip("/")
        for ext in (".ms", ".zarr", ".ps"):
            if stem.endswith(ext):
                stem = stem[: -len(ext)]
        return os.path.abspath(
            f"{stem}_{time.strftime('%Y%m%d-%H%M%S')}.png")

    def set_time_labels(self, mode: str) -> None:
        """Label time axes and readouts ``"utc"`` or ``"elapsed"`` on
        every panel.  A label change only: nothing is re-read."""
        if mode not in ("utc", "elapsed"):
            raise ValueError(
                f"time_labels must be 'utc' or 'elapsed', not {mode!r}")
        self._time_labels = mode
        for panel in self._all_panels:
            panel.set_time_labels(mode)
        gs = getattr(self, "_grid_slot", None)
        if gs is not None:
            gs.raster._time_labels = gs.scatter._time_labels = mode

    def describe(self, slot: str = "A", viewport=None, html: bool = False):
        """What panel *slot* shows and how it was made, and the
        ``visplot(...)`` call that reproduces the view (HRS A3).

        Returns the description as a dict (``plot_summary.describe``), or
        with ``html=True`` the self-contained page the "Describe this
        plot" toolbar button opens.  Works headless too.
        """
        from .plot_summary import describe as _describe, summary_html
        d = _describe(self, slot, viewport)
        return summary_html(d) if html else d

    def reproducing_call(self) -> str:
        """The ``visplot(...)`` call that reproduces both panels as last
        drawn (``plot_summary.reproducing_call``)."""
        from .plot_summary import reproducing_call
        return reproducing_call(self)

    async def _handle_rows(self, msg, context=None):
        """Which Antenna / Baseline rows have data in the selection now
        in the Data section -- before Plot is pressed.

        Stepping (Antenna / Baseline Prev / Next) skips rows without data,
        and those flags used to come only with a Plot reply, so after the
        field (or SPW, scan, time or UV range) was changed without
        plotting, the first step used the previous selection's
        (known issue since 2026-10-10; fixed 2026-10-11).  Read-only: the
        plotter's selection is not changed.  Text that does not parse
        answers nothing (Plot reports it)."""
        import dataclasses as _dc
        try:
            field_names = _parse_field_names(str(msg.get("field", self._field_str)),
                                             self._meta)
            scan_sel, tr, uv = self._parse_selection_texts(
                msg.get("scan", self._scan_str), msg.get("timerange", self._timerange_str),
                msg.get("uvrange", self._uvrange_str))
        except Exception:
            return {"status": "ignored"}
        spw = msg.get("spw_ids")
        ac = msg.get("autocorr")
        sel = _dc.replace(
            self._selection,
            field_names=field_names,
            spw=list(spw) if spw else self._selection.spw,
            scan=scan_sel, time_range=tr, uv_range=uv,
            autocorr=ac if ac in ("exclude", "include", "only") else self._selection.autocorr)
        bl_has, ant_has = await asyncio.to_thread(self._rows_with_data, sel)
        scan_has = await asyncio.to_thread(self._scans_with_data, sel)
        return {"status": "ok", "bl_has_data": bl_has, "ant_has_data": ant_has,
                "scan_has_data": scan_has}

    async def _handle_summary(self, msg, context=None):
        """The "Describe this plot" toolbar button: the page for one panel,
        built here and returned for the browser to put in the tab it
        opened."""
        try:
            vp = msg.get("viewport")
            if msg.get("layout") in ("one", "side", "over"):
                self._layout = msg["layout"]
            self._adopt_sizes(msg)
            html = await asyncio.to_thread(
                self.describe, str(msg.get("slot", "A")), vp, True)
            return {"status": "ok", "html": html}
        except Exception as exc:
            log.warning("plot summary failed", exc_info=True)
            return {"status": "error", "message": f"Plot summary failed: {exc}"}

    async def _handle_time_labels(self, msg, context=None):
        """The "Time labels" switch: adopt the mode and return, for each
        panel in ``_all_panels`` order, its new state and axis labels,
        for the browser to install (no Bokeh server, so they must be
        returned, as the theme and Plot handlers do)."""
        try:
            self.set_time_labels(str(msg.get("mode", "utc")))
        except Exception as exc:
            return {"status": "error", "message": str(exc)}
        out = []
        for panel in self._all_panels:
            try:
                spec = panel._panel_spec()
                out.append({"state":   spec.to_state_data(),
                            "x_label": spec.axis_label("x"),
                            "y_label": spec.axis_label("y")})
            except Exception:
                log.debug("time labels: panel state failed", exc_info=True)
                out.append(None)
        return {"status": "ok", "mode": self._time_labels, "panels": out}

    # ------------------------------------------------------------------ #
    # Reattach: a page loaded again while this plotter lives             #
    # ------------------------------------------------------------------ #
    #
    # A reloaded notebook page (or a redisplay) renders the Bokeh document
    # as it was first shown: widgets as built, panels with their first
    # images.  The kernel keeps the plot, but not what the page showed
    # around it (staged choices, open sections and tabs, zoom, iteration
    # position), so the page sends that here after each exchange with the
    # kernel -- _PAGE_REATTACH_JS takes it from the page's own models,
    # as what changed since the page was built, keyed by model id -- and
    # asks for it back when it loads.  The kernel does not read it: it is
    # only meaningful to a page rendering this same document, where the
    # model ids are the same.  Edits made after the page's last exchange
    # are lost, as anything the kernel never received is
    # (notebook_state_design.md, case A).

    _PAGE_SNAPSHOT_FORMAT = "cubevis.visplot.page"

    async def _handle_snapshot(self, msg, context=None):
        """Keep the page's latest snapshot (``_PAGE_REATTACH_JS``).  When the
        page sent a picture of its plots (``png``, base64, only while there
        is a companion output) it goes to the companion instead."""
        if not isinstance(msg, dict) or msg.get("format") != self._PAGE_SNAPSHOT_FORMAT:
            return {"status": "ignored"}
        png = msg.pop("png", None)
        changed = msg != self._page_snapshot
        self._page_snapshot = msg
        # the companion follows the picture, and the page's state with it
        if self._companion_on and (changed or (png and png != self._companion_png)):
            self._update_companion(png or self._companion_png)
        return {"status": "ok"}

    # ------------------------------------------------------------------ #
    # The companion output (notebook_state_design.md, case B)            #
    # ------------------------------------------------------------------ #
    #
    # show() puts a second output just before the GUI (Showable.set_companion,
    # display_id = self._companion_key): a picture of the plots as last seen,
    # with the state it belongs to.  It is updated from the page's snapshots,
    # so a saved notebook holds the last view; opened later without this
    # plotter (no kernel, a new one, untrusted, GitHub, nbviewer) the picture
    # is what shows.  While the GUI runs, its page hides it
    # (_PAGE_REATTACH_JS, by the class named after the key).

    COMPANION_MIME = _companion.COMPANION_MIME
    _COMPANION_PNG_MAX = _companion.COMPANION_PNG_MAX

    def _companion_state(self) -> dict:
        """The companion's state JSON: what it is a picture of.  (The state
        a later run restores from -- case C -- goes here too.)"""
        return {"app": "vispanel" if self._panel_mode else "visplot",
                "version": 1, "key": self._companion_key,
                "ms": str(self._ms_path) if self._ms_path is not None else None,
                "saved": self._companion_saved,
                # what a run of this cell again checks and restores (case C)
                "call": self._call_args,
                "data": _ms_fingerprint(self._ms_path, self._meta),
                "page": self._page_snapshot}

    def _companion_bundle(self) -> dict:
        """The companion output's mime bundle (``_companion.companion_bundle``:
        the state JSON, and once there is one the picture)."""
        return _companion.companion_bundle(
            self._companion_key, "vispanel" if self._panel_mode else "visplot",
            self._ms_path if self._ms_path is not None else "",
            self._companion_state(), self._companion_png, self._companion_saved)

    def _update_companion(self, png: str) -> None:
        """A new picture: replace the companion output's contents
        (``update_display``: what JupyterLab saves next)."""
        if not _companion.png_acceptable(png):
            return
        self._companion_png = png
        self._companion_saved = _companion.stamp()
        _companion.update_companion(self._companion_bundle(), self._companion_key)

    def _companion_for_show(self):
        """``Showable.set_companion``'s callable: the companion as ``show()``
        displays it.  Panel mode draws its first picture now (the view as
        built) and follows the panel's later re-renders."""
        if self._panel_mode and not self._companion_png:
            png = self._panel_companion_png()
            if png:
                import datetime
                self._companion_png = png
                self._companion_saved = datetime.datetime.now().strftime("%Y-%m-%d %H:%M")
            slot = self._slots[0]                 # either kind (Apply can switch)
            slot.raster._on_rerendered = slot.scatter._on_rerendered = self._panel_rerendered
        return self._companion_bundle(), self._companion_key

    # ------------------------------------------------------------------ #
    # Panel mode's companion picture (vispanel, 2026-12-05)              #
    # ------------------------------------------------------------------ #
    #
    # visplot's picture is taken in the page (BokehJS exports, sent with its
    # snapshots).  A panel's comes from the kernel: the panel's own PNG
    # export (matplotlib, as export()), at the view the browser last asked
    # for (_last_viewport).  Drawn at show(), then again once the panel has
    # been still for _PANEL_COMPANION_IDLE_S after a pan/zoom re-render --
    # on the event loop, so no re-render starts while it draws; it waits
    # for one already running in its worker thread.

    _PANEL_COMPANION_IDLE_S = 2.0
    _PANEL_COMPANION_DPI = 80

    def _panel_companion_png(self) -> Optional[str]:
        """The panel as last drawn, as base64 PNG, or None (logged)."""
        import base64
        import os
        import tempfile
        panel = self._panel_view_panel()
        fd, path = tempfile.mkstemp(suffix=".png", prefix="vispanel-")
        os.close(fd)
        # export_png logs each file it writes at INFO; in a notebook that is
        # a line in the cell's output at every picture -- not for these
        import logging
        quiet = logging.getLogger("cubevis.toolbox.gridplot.png_export")
        level = quiet.level
        quiet.setLevel(logging.WARNING)
        try:
            self._export_png(plotfile=path, dpi=self._PANEL_COMPANION_DPI,
                             viewports=[getattr(panel, "_last_viewport", None)],
                             announce=False)
            with open(path, "rb") as fh:
                return base64.b64encode(fh.read()).decode("ascii")
        except Exception:                                   # noqa: BLE001
            log.warning("vispanel: the companion picture was not drawn", exc_info=True)
            return None
        finally:
            quiet.setLevel(level)
            try:
                os.unlink(path)
            except OSError:
                pass

    def _panel_rerendered(self) -> None:
        """The panel's ``_on_rerendered``: draw the picture again once it has
        been still for a moment (each re-render restarts the wait)."""
        if not self._companion_on:
            return
        handle = getattr(self, "_panel_companion_timer", None)
        if handle is not None:
            handle.cancel()
        loop = asyncio.get_running_loop()
        self._panel_companion_timer = loop.call_later(
            self._PANEL_COMPANION_IDLE_S, self._refresh_panel_companion)

    def _refresh_panel_companion(self) -> None:
        self._panel_companion_timer = None
        panel = self._panel_view_panel()
        if getattr(panel, "_rerenders_in_flight", 0):
            # one is still drawing in its worker thread: wait for it
            self._panel_rerendered()
            return
        png = self._panel_companion_png()
        if png:
            self._update_companion(png)

    # visplots shown so far by each running request (cell), to match the
    # Nth one with the Nth companion its cell saved
    _SHOWN_BY_REQUEST: dict = {}

    def _find_saved_view(self) -> Optional[dict]:
        """A cell run again (case C): the page snapshot its saved notebook
        holds for this visplot -- the Nth visplot companion of this cell
        for the Nth visplot this run shows -- when the call and the data are
        the same; ``None`` otherwise (saying why when there was one).  The
        saved picture is shown meanwhile."""
        outputs = _saved_cell_outputs()
        if not outputs:
            return None
        try:
            from IPython import get_ipython
            req = get_ipython().kernel.get_parent()["header"]["msg_id"]
        except Exception:
            req = None
        shown = self._SHOWN_BY_REQUEST
        if req not in shown:
            shown.clear()                       # one request at a time
            shown[req] = 0
        nth = shown[req]
        shown[req] += 1
        saved = [o for o in outputs
                 if (o.get("data", {}).get(self.COMPANION_MIME) or {}).get("app") == "visplot"]
        if nth >= len(saved):
            return None
        data = saved[nth]["data"]
        state = data[self.COMPANION_MIME]
        page = state.get("page")
        if not page or state.get("version") != 1:
            return None
        if state.get("call") != self._call_args:
            log.info("visplot: the saved view was not restored: the call has changed")
            return None
        if state.get("data") != _ms_fingerprint(self._ms_path, self._meta):
            log.info("visplot: the saved view was not restored: the MS has changed")
            return None
        # its picture shows until this page sends one
        png = data.get("image/png")
        if isinstance(png, str):
            self._companion_png = png
            self._companion_saved = state.get("saved")
        return page

    async def _handle_reattach(self, msg, context=None):
        """A page has loaded: the snapshot it last sent, and the panels as
        they are drawn now, in the shape of a Plot answer (``panels``,
        ``status_text``, the tables' ``*_has_data``, ``grid``) so that the
        page draws them with the Plot answer's own code.  Nothing is
        queried: each panel's current image is the one it last drew.
        ``{"status": "none"}`` when no page has sent a snapshot yet (a
        first display)."""
        if isinstance(msg, dict) and msg.get("restored"):
            # the page's word on a saved view it was given (case C)
            how = msg.get("restored")
            if how != "ok":
                log.info("visplot: the saved view was not restored: %s",
                         {"structure": "it was saved by a different visplot version"}.get(how, how))
            return {"status": "ok"}
        snap = self._page_snapshot
        if not snap:
            saved, self._saved_view = self._saved_view, None
            if saved is not None:
                return {"status": "restore", "saved": saved, "companion": self._companion_on}
            return {"status": "none", "companion": self._companion_on}
        try:
            panels = {}
            for slot in self._slots:
                entry = await self._reattach_panel(slot)
                if entry is not None:
                    panels[slot.id] = entry
            resp = {"status": "ok", "snapshot": snap, "panels": panels,
                    "status_text": self._status_text(), "companion": self._companion_on}
            bl_has, ant_has = await asyncio.to_thread(self._rows_with_data)
            resp["bl_has_data"], resp["ant_has_data"] = bl_has, ant_has
            resp["scan_has_data"] = await asyncio.to_thread(self._scans_with_data)
            if self._grid_on and self._grid_source is not None:
                labels = await asyncio.to_thread(self._grid_source.labels)
                resp["grid"] = {"n_cells": len(labels), "iterate_by": self._iterate_by}
                resp["panels_stale"] = True
            return resp
        except Exception as exc:
            log.warning("reattach failed", exc_info=True)
            return {"status": "error", "message": f"reattach failed: {exc}"}

    async def _reattach_panel(self, slot) -> Optional[dict]:
        """One slot's entry of the reattach answer: its shown kind's image
        as last drawn, with the extent it covers, labels, title, state and
        color controls (the keys of a Plot answer's ``panels[id]``).
        ``None`` when it has drawn nothing."""
        panel = slot.active
        async with panel._render_lock:
            d = panel._image_source.data
            images = list(d.get("image") or [])
            if not images or images[0] is None:
                return None
            try:
                x0, y0 = float(d["x"][0]), float(d["y"][0])
                x1, y1 = x0 + float(d["dw"][0]), y0 + float(d["dh"][0])
            except (KeyError, IndexError, TypeError, ValueError):
                return None
            spec = panel._panel_spec()
            entry = {
                "kind":    slot.kind,
                "image":   images[0],
                "x0": x0, "x1": x1, "y0": y0, "y1": y1,
                "x_label": spec.axis_label("x"),
                "y_label": spec.axis_label("y"),
                "title":   panel._effective_title(),
                "state":   panel._state_data(),
            }
            entry["cmap"] = self._cmap_states(panel)
            entry["colorbar_html"] = await asyncio.to_thread(panel._update_colorbar)
            if slot.kind == "scatter":
                entry["legend_html"] = panel._legend_content.text
        return entry

    async def _handle_save_prefs(self, msg, context=None):
        """"Save my defaults…" (issue 6): *msg* has ``source``
        (``"app"`` or ``"panel"``), ``slot`` (the gear tab's panel), ``gui``
        (what only the page knows) and ``path`` (the *Save to* field; empty
        or missing: the file in use, ``_prefs_file_in_use``).  Says what was
        written and where, or why not."""
        from .prefs import PrefError
        gui = msg.get("gui") or {}
        # The gear columns have no Pin (issue #50, 2026-12-07; vispanel's
        # never had one): a page sends pin null, and the value in use is kept.
        for p in (gui.get("panels") or {}).values():
            if isinstance(p, dict) and p.get("pin") is None:
                p["pin"] = self._prefs.get("panel", "gear_pin")
        try:
            plan, path = self._save_prefs_now(str(msg.get("source", "app")), msg.get("slot"),
                                              gui, msg.get("path") or None)
        except (PrefError, OSError) as exc:
            log.warning("visplot: saving preferences failed", exc_info=True)
            return {"status": "error", "message": f"Not saved: {exc}"}
        return {"status": "ok", "path": str(path), "message": self._saved_message(plan, path)}

    def save_prefs(self, path=None, panel=None) -> str:
        """Save the settings now in use as defaults, as the GUI's "Save my
        defaults" does (issue 6, ``prefs.py``) -- for notebooks and scripts.

        *path*: the file to write; None, the file in use, as the GUI's
        *Save to* field starts: the ``prefs=`` (or ``$CUBEVIS_PREFS``)
        file, else ``~/.config/cubevis/prefs.json``; after a save, the file
        last written.  A file other than the user file is not read next
        time unless named (``prefs=`` or ``$CUBEVIS_PREFS``).  *panel*:
        ``"A"`` / ``"B"`` (by slot) for the
        panel settings, else the first panel on screen; in Grid none.

        Only what differs from the layer below the file is written
        (``prefs.save_prefs``).  Python has the settings as last applied
        (by Plot) and the flag display, theme and time labels as they are
        now; the grid's Scale, Pages/s and Loop and the gear tabs' Pin are
        known only to the page, so the values this session started with
        are used for them -- the GUI's buttons save what the page shows.

        Returns the path written; raises ``prefs.PrefError`` or ``OSError``.
        """
        gui = self._gui_from_kernel()
        plan, written = self._save_prefs_now("panel" if panel else "app", panel, gui, path)
        log.info("visplot: %s", self._saved_message(plan, written))
        return str(written)

    def _prefs_file_in_use(self):
        """The file saving goes to without a path: the ``prefs=`` /
        ``$CUBEVIS_PREFS`` file, else the user file (also with
        ``prefs=False`` or a dict); after a save, the file last written."""
        from .prefs import user_prefs_path
        return self._prefs.save_path or self._prefs.user_path or user_prefs_path()

    def _gui_from_kernel(self) -> dict:
        """What ``prefs.assemble_save`` takes from the page, as Python has
        it (``save_prefs``)."""
        order = [self._slots[i].id for i in getattr(self, "_slot_display_order", [0, 1])
                 if i < len(self._slots)]
        panels = {}
        for sl in self._slots:
            obj = sl.raster if sl.kind == "raster" else sl.scatter
            panels[sl.id] = {"kind": sl.kind,
                             "time_gaps": getattr(obj, "time_gaps", None),
                             "freq_gaps": getattr(obj, "freq_gaps", None),
                             "pin": self._prefs.get("panel", "gear_pin")}
        rows, cols = self._grid_shape
        return {"layout": self._layout, "pin_layout": self._pin_layout,
                "grid": {"rows": rows, "cols": cols, "color": self._grid_color,
                         "scale": self._prefs.get("grid", "scale"),
                         "speed": self._prefs.get("grid", "speed"),
                         "loop": self._prefs.get("grid", "loop")},
                "panels": panels, "order": order, "open_slot": None, "last_slot": None}

    def _save_prefs_now(self, source, slot, gui, path=None):
        """Assemble and write (``prefs.assemble_save``, ``prefs.save_prefs``
        with the layer below as baseline).  *path* None or empty: the file
        in use.  Returns ``(plan, path written)``."""
        from pathlib import Path
        from .prefs import assemble_save, save_prefs, baseline_for, PrefError
        flags = getattr(self, "_flags", None)
        kernel = {"theme": self._theme, "time_labels": self._time_labels}
        if flags is not None:
            kernel.update(flag_display=flags.display, flag_color=flags.color,
                          flag_show_flagged=flags.show_flagged,
                          flag_flagged_color=flags.flagged_color)
        else:
            kernel.update({k: self._prefs.get("panel", k) for k in (
                "flag_display", "flag_color", "flag_show_flagged", "flag_flagged_color")})
        if path is None or str(path).strip() == "":
            path = self._prefs_file_in_use()          # agreed 2026-11-30
        path = Path(os.path.expanduser(str(path).strip()))
        if path.is_dir():
            raise PrefError(f"{path} is a directory")
        plan = assemble_save(source, slot, gui, kernel)
        save_prefs(path, plan["values"], groups=plan["groups"],
                   baseline=baseline_for(path, self._prefs.user_path))
        self._prefs.save_path = path                 # later saves go here too
        for g, vals in plan["values"].items():      # this session's view of them
            self._prefs.values[g].update(vals)
        if plan["skipped"]:
            log.info("visplot: preferences not saved: %s", "; ".join(plan["skipped"]))
        return plan, path

    def _saved_message(self, plan, path) -> str:
        if "app" not in plan["groups"]:             # vispanel's gear: the panel group only
            what = "the panel's settings"
        else:
            what = ("the app's, the grid's and Panel %s's settings" % plan["panel"]
                    if plan["panel"] else "the app's and the grid's settings (no panel on screen)")
        msg = f"Saved {what} as defaults in {path}"
        known = [p for p in (self._prefs.user_path, self._prefs_named) if p is not None]
        if not any(path.resolve() == p.resolve() for p in known):
            # only the user file is read without being named (no hidden functionality)
            msg += f"; to use it, give prefs='{path}' or set CUBEVIS_PREFS"
        return msg

    async def _handle_theme(self, msg, context=None):
        """Adopt a theme change from the Light/Dark toggle and re-shade.

        The toggle restyles the chrome in JavaScript and tells Python
        here, because the *palettes* live on the Python side and a theme
        change makes the old ones illegible -- light ramps on a dark
        ground lose ~2.5x contrast (``palettes.py``), which is what the
        chrome-only toggle produced before this existed.

        This is a ``SHADE`` (``refresh.py``): no rows, aggregation or
        extent change, so it re-composites from cache and never touches
        the backend.  That is why it can run on a button click at all.
        """
        theme = str(msg.get("theme", "dark"))
        try:
            self.set_theme(theme)
        except Exception as exc:
            log.warning("set_theme(%r) failed: %s", theme, exc)
            return {"status": "error", "message": str(exc)}

        # The re-shaded images must be RETURNED, not just assigned.
        # There is no Bokeh server, so a Python-side
        # ``ColumnDataSource.data = ...`` never reaches the browser --
        # every other image-updating handler already works this way (see
        # VisibilityScatter._image_response and _handle_set_color_mode).
        # Without this the re-shade happened correctly and invisibly:
        # the raster appeared to update only because its own scaling
        # path pushes over the comm.
        return {
            "status": "ok",
            "theme":  self._theme,
            "images": self._panel_image_payloads(),
        }

    def _panel_image_payloads(self) -> list:
        """Current image + extent for each panel, for a j2p response.

        Ordered by ``_theme_img_panels`` -- the same index list the
        toolbar used when it captured the image sources -- so the JS
        side can zip the two together.  A panel whose source is missing
        contributes ``None`` and is skipped client-side rather than
        shifting everything after it.
        """
        out = []
        for i in getattr(self, "_theme_img_panels", []):
            panel = self._all_panels[i]
            src = getattr(panel, "_image_source", None)
            if src is None or not src.data.get("image"):
                out.append(None)
                continue
            d = src.data
            out.append({
                "image": d["image"][0],
                "x0": d["x"][0], "x1": d["x"][0] + d["dw"][0],
                "y0": d["y"][0], "y1": d["y"][0] + d["dh"][0],
            })
        return out

    def _timed_phase(self, name, fn, *args, **kwargs):
        """Call *fn*, adding its time (and the backend's phases inside it)
        to the current Plot's breakdown, for the timing line."""
        import time as _t
        from .data import reader as _rd
        _rd.phases_start()
        t0 = _t.perf_counter()
        try:
            return fn(*args, **kwargs)
        finally:
            parts = _rd.phases_take()
            phases = getattr(self, "_plot_phases", None)
            if phases is not None:
                phases.append((name, _t.perf_counter() - t0, parts))

    async def _handle_plot_timed(self, msg, context=None):
        """``_handle_plot`` with one ``visplot timing:`` line (2026-12-13):
        the whole of a Plot, preset or step in Python, so a benchmark can
        tell its time apart from the redraws that follow in the browser."""
        import time as _t
        t0 = _t.perf_counter()
        self._plot_phases = []
        try:
            return await self._handle_plot(msg, context)
        finally:
            m = msg if isinstance(msg, dict) else {}
            total = _t.perf_counter() - t0
            parts = []
            for name, secs, inner in self._plot_phases:
                if secs < 0.05:
                    continue
                sub = {}
                for n, v in inner:              # several layers: one figure per kind
                    sub[n] = sub.get(n, 0.0) + v
                detail = ", ".join(f"{n} {v:.2f}" for n, v in sub.items() if v >= 0.05)
                parts.append(f"{name} {secs:.2f}" + (f" [{detail}]" if detail else ""))
            rest = total - sum(secs for _n, secs, _i in self._plot_phases)
            if parts:
                parts.append(f"other {rest:.2f}")
            self._plot_phases = None
            log.info("visplot timing: %s handled in %.2f s%s",
                     "Reload" if m.get("reload") else "Plot (or a preset or step)",
                     total, (": " + "; ".join(parts)) if parts else "")

    async def _handle_plot(self, msg, context=None):
        """Plot ▶ (and Reload, presets, steppers).  In the Grid layout
        the grid's own panel (slot G, gridplot G3) takes the request's
        ``panels["G"]``, the selection is updated, and the grid's source
        is configured from them; Panels A and B are not drawn (they are
        drawn when shown again: the response says ``panels_stale``).  The
        browser draws page 1 on the response's ``grid``.

        The first Plot in Grid without ``grid_panel=`` makes the grid's
        panel a copy of the panel shown first (Panel A, unless swapped),
        as it is then, and sends the grid's tab its values
        (``grid_template``)."""
        from .vis_grid_source import GridTemplateError, normalize_iterate_by
        grid = msg.get("layout") == "grid"
        if "layout" in msg:
            self._grid_on = grid
        if not grid:
            resp = await self._handle_plot_panels(msg, context)
            if getattr(self, "_panel_mode", False):
                # vispanel's Apply (2026-12-05): a new plot is not a
                # re-render, so start the companion's idle wait here
                self._panel_rerendered()
            return resp

        msg = dict(msg)
        msg["layout"] = self._layout
        gmsg = (msg.get("panels") or {}).get(self._grid_slot.id)
        msg["panels"] = {}                     # A and B are not drawn in Grid
        try:
            r, c = (int(v) for v in msg.get("grid_shape") or ())
            if 1 <= r <= 8 and 1 <= c <= 8:
                self._grid_shape = (r, c)          # for plotfile= and the summary
        except (TypeError, ValueError):
            pass
        if msg.get("grid_color") in ("cell", "page", "grid"):
            self._grid_color = msg["grid_color"]

        def _error(text, **extra):
            text = f"⚠ {text}"
            self._notify(text)
            return dict({"status": "error", "status_text": text,
                         "notify_text": text, "notify_color": "#f38ba8"}, **extra)

        if msg.get("iterate_by"):
            try:
                self._iterate_by = normalize_iterate_by(msg["iterate_by"])
            except ValueError as exc:
                return _error(exc)
        resp = await self._handle_plot_panels(msg, context)
        if not isinstance(resp, dict) or resp.get("status") != "ok":
            return resp
        copied = False
        try:
            if self._grid_tmpl_pending:
                try:
                    src_slot = self._slot_by_id(msg.get("grid_slot"))
                except ValueError:
                    src_slot = self._slots[self._slot_display_order[0]]
                self.set_grid_panel(self._grid_panel_from(src_slot))
                copied = True
            elif gmsg:
                self.set_grid_panel(self._grid_panel_from_msg(gmsg))
            else:
                self._configure_grid_slot(self._grid_cfg)    # the new selection
        except ValueError as exc:
            return _error(f"Grid panel: {exc}", failed_slot=self._grid_slot.id)
        try:
            from .vis_grid_source import VisGridSource
            if self._grid_source is None:
                self._grid_source = VisGridSource(self, self._iterate_by)
            src = await asyncio.to_thread(self._grid)
        except GridTemplateError as exc:
            return dict(_error(exc), failed_slot=self._grid_slot.id,
                        **({"grid_template": self._grid_tab_values()} if copied else {}))
        resp["grid"] = {"n_cells": len(src.labels()), "iterate_by": self._iterate_by}
        resp["panels_stale"] = True
        if copied:
            resp["grid_template"] = self._grid_tab_values()
        resp["status_text"] = self._status_text()
        return resp

    def _grid_panel_from_msg(self, m: dict) -> dict:
        """The grid's tab as Plot sends it -- ``{kind, raster: {...},
        scatter: {...}, color: {...}}`` -- as a ``grid_panel=`` dict.
        Both kinds' choices are kept (the tab shows both); the shared
        keys (averaging, slope, windows) come from the kind shown.
        Staged color: ``scaling`` "auto" and empty min / max are the
        quantity's defaults."""
        kind = m.get("kind") or "raster"
        ra, sc = m.get("raster") or {}, m.get("scatter") or {}
        d = {"kind": kind}
        for key, k in (("raster_y", "y"), ("raster_x", "x"), ("raster_qty", "qty"),
                       ("baseline_order", "baseline_order"),
                       ("baseline_combine", "baseline_combine"),
                       ("raster_corr", "raster_corr")):
            if ra.get(k):
                d[key] = ra[k]
        for key, k in (("scatter_x", "x"), ("scatter_y", "y"),
                       ("scatter_avg_time", "avg_time"), ("scatter_avg_chan", "avg_chan")):
            if sc.get(k):
                d[key] = sc[k]
        own = ra if kind == "raster" else sc
        for key, k in (("averaging", "averaging"), ("stat_time_window", "twin"),
                       ("stat_chan_window", "cwin")):
            if own.get(k):
                d[key] = own[k]
        if own.get("detrend") in ("remove", "keep"):
            d["detrend"] = own["detrend"] == "remove"
        col = m.get("color") or {}
        if col.get("scaling") not in (None, "", "auto"):
            d["scaling"] = col["scaling"]
        for k in ("vmin", "vmax"):
            v = col.get(k)
            if v not in (None, ""):
                try:
                    d[k] = float(v)
                except (TypeError, ValueError):
                    raise ValueError(f"{k} must be a number, not {v!r}") from None
        return d

    async def _handle_plot_panels(self, msg, context=None):
        # Validation-error auto-switch-to-tab (added 2026-08-03) — the
        # last piece of decision 9's originally-settled gear/Tabs design
        # never built. Every error return below now includes
        # "failed_slot": slot.id, tagging which slot actually caused the
        # failure so doPlot()'s response handler can switch focus to that
        # tab rather than just showing an error message somewhere the
        # user isn't necessarily looking. Checked before building this:
        # every current error path already runs inside a `for slot in
        # self._slots:` loop (the kind-mismatch guard, the per-slot
        # raster Y/X conflict check below, and both kind's `except
        # Exception` catches around update_axes()) — so `slot.id` was
        # already in scope at every site; no new plumbing needed, just
        # adding the field to responses that already existed.
        #
        # Found immediately during live testing (2026-08-03): the raster
        # Y/X conflict check below is normally never reached at all —
        # doPlot()'s own client-side guard already refuses to send a
        # conflicting request before ctrl.send() is even called (see that
        # guard's comment for the reasoning), calling switchToTab()
        # directly there instead. The check here remains a genuine
        # "server-side backstop" (its own existing description, still
        # accurate) for any caller that might reach _handle_plot() without
        # going through that client guard — failed_slot still gets tagged
        # correctly if that ever happens, it just isn't the path this
        # specific error takes in normal use.
        #
        # One category this can't help with regardless: a malformed
        # *global* selection value (field/spw/scan/antenna/time/UV range,
        # parsed by self._build_selection() below) isn't tied to any
        # single panel in the first place, so there's no tab to usefully
        # switch to — orthogonal to this feature, not a gap in it.
        #
        # Reload ↺ (as opposed to Plot ▶ or a preset) starts over — the
        # pending FlagDB is preview-scope, in-memory, never written
        # anywhere, so "reload" discarding it is the correct behaviour
        # rather than something to preserve across a fresh render.
        did_reload = bool(msg.get("reload", False))
        if did_reload:
            self._flags.reset()
            # Part 6: Reload means "read the data again".  The backend now
            # keeps what it reads (so pan/zoom/recolor are fast), which makes
            # this the one explicit way to get fresh data -- PlotMS's own
            # Reload has the same meaning.  Bumping the generation makes every
            # cached frame stale (see SelectionSpec.cache_generation), and
            # ``did_reload`` is folded into ``axes_changed`` below so the
            # panels really re-render (before this, Reload only cleared the
            # pending flags and never re-rendered anything by itself).
            self._cache_generation += 1
            log.debug("_handle_plot: reload requested — FlagDB cleared, "
                      "cache generation -> %d", self._cache_generation)

        if "field"       in msg: self._field_str   = msg["field"]
        if msg.get("layout") in ("one", "side", "over"):
            self._layout = msg["layout"]
        self._adopt_sizes(msg)
        if "antenna_names" in msg or "baselines" in msg:
            # Ticked rows of the Antenna / Baseline tables, as lists --
            # no text round trip, like spw_ids just below.  Validated
            # against the data in _build_selection (see
            # antenna_baseline_select.resolve_antenna_baseline_selection).
            self._antenna_sel  = list(msg.get("antenna_names") or [])
            self._baseline_sel = list(msg.get("baselines") or [])
            # Status-bar wording only: how many antennas were ticked
            # when the baselines came from the "Both ends" rule.
            try:
                self._both_ends_antennas = int(msg.get("both_ends_antennas") or 0)
            except (TypeError, ValueError):
                self._both_ends_antennas = 0
        elif "antenna" in msg:
            # Legacy string form (older clients, programmatic callers).
            self._antenna_str  = msg["antenna"]
            self._antenna_sel  = None
            self._baseline_sel = None
            self._both_ends_antennas = 0
        if "spw_ids" in msg:
            # Identities straight from the table, no text round trip.
            # `_spw_str` is left alone so the constructor's spw= remains
            # the record of what was *asked for*, while these are what
            # was *chosen*; _build_selection prefers the latter.
            self._spw_ids = list(msg["spw_ids"])
        elif "spw" in msg:
            # Legacy string form (constructor, older clients).
            self._spw_str = msg["spw"]
            self._spw_ids = None
        if "correlation" in msg: self._corr_str     = msg["correlation"]
        if "datacolumn"  in msg: self._datacolumn   = msg["datacolumn"].upper()
        if msg.get("autocorr") in ("exclude", "include", "only"):
            self._autocorr = msg["autocorr"]
        # Scan / Time range / UV range boxes (HRS A1, 2026-10-11).  Bad
        # text stops the Plot with a message; nothing is half-applied.
        if any(k in msg for k in ("scan", "timerange", "uvrange")):
            scan_t = msg.get("scan", self._scan_str)
            time_t = msg.get("timerange", self._timerange_str)
            uv_t   = msg.get("uvrange", self._uvrange_str)
            try:
                scan_sel, tr, uv = self._parse_selection_texts(scan_t, time_t, uv_t)
            except SelectionTextError as exc:
                # The marker gives it a ⓘ and lets ? open the box's entry (help_text.py).
                text = _helptext.with_selection_label(f"⚠ {exc}")
                self._notify(text)
                return {"status": "error", "status_text": text,
                        "notify_text": text, "notify_color": "#f38ba8"}
            self._scan_str, self._timerange_str, self._uvrange_str = scan_t, time_t, uv_t
            self._scan_sel, self._uv_range = scan_sel, uv
            # The box is authoritative: empty means all times.
            self._time_range = tr

        # Group 3 piece 3 / Chunk 1 (added 2026-07-31): request is now
        # per-slot (msg["panels"][slot.id] = {"kind": ..., ...}) instead
        # of flat raster_y/raster_x/scatter_x/scatter_y globals — see
        # decision 9's "Group 3 piece 3, Chunk 1" note in
        # visplot-grid-iteration-notes.md for the full design record.
        panels_msg = msg.get("panels", {})

        # ---- Chunk 2: perform an actual kind-switch when requested ----
        # Was Chunk 1's reject-on-mismatch guard; relaxed here to the
        # real behavior — the actual point of this whole rework (two
        # rasters or two scatters open at once). _activate_slot_kind()
        # (built back in Stage 1b, never had a caller until now) handles
        # the slot.kind flip and, if the target has genuinely never been
        # rendered, a first render using its own stored axis defaults.
        # This chunk's own axes-changed check further below then applies
        # THIS request's actual y/x/qty on top — meaning a slot being
        # activated for the first time *and* given different axes than
        # its stored defaults in the same request renders twice (once
        # here with stale defaults, once below with the real values).
        # Known, narrow, first-activation-only inefficiency — accepted
        # rather than complicating _activate_slot_kind()'s contract to
        # avoid a render that only ever happens once per panel's
        # lifetime; a repeated switch back to an already-rendered kind
        # correctly reuses the cached render with no recompute at all,
        # via the same axes-changed check.
        # Each panel renders at its figure's current size (2026-10-09; see
        # VisibilityPlot.set_pixel_size), set before anything renders.
        for slot in self._slots:
            panel_msg = panels_msg.get(slot.id) or {}
            _kind = panel_msg.get("kind") or slot.kind
            if _kind in ("raster", "scatter"):
                getattr(slot, _kind).set_pixel_size(panel_msg.get("w"),
                                                    panel_msg.get("h"))

        switched_kind_this_round = set()
        for slot in self._slots:
            panel_msg = panels_msg.get(slot.id)
            if panel_msg is None:
                continue
            requested_kind = panel_msg.get("kind")
            if requested_kind is not None and requested_kind != slot.kind:
                if requested_kind not in ("raster", "scatter"):
                    text = f"⚠ Panel {slot.id}: unknown kind {requested_kind!r}."
                    self._notify(text)
                    return {"status": "error", "status_text": text,
                            "notify_text": text, "notify_color": "#f38ba8",
                            "failed_slot": slot.id}
                await self._activate_slot_kind(slot.id, requested_kind)
                switched_kind_this_round.add(slot.id)

        # ---- Per-slot raster Y/X conflict, server-side backstop -------
        # Same reasoning as the old single global check (still true: the
        # browser already refuses to send this — doPlot's own guard, plus
        # each raster panel's own live conflict_div from Group 3 piece 1
        # — but this handler is the single entry point for Plot ▶,
        # Reload ↺, every preset, and any future programmatic caller, so
        # it's checked again here rather than trusted from the client).
        # Now per-slot rather than global, since each slot has its own
        # independent raster Y/X pair.
        for slot in self._slots:
            panel_msg = panels_msg.get(slot.id)
            if panel_msg is None or panel_msg.get("kind") != "raster":
                continue
            problem = raster_axes_problem(panel_msg.get("y"), panel_msg.get("x"))
            if problem:
                text = f"⚠ Panel {slot.id}: {problem}" + _helptext.marker("vp-r-axes")
                self._notify(text)
                return {"status": "error", "status_text": text,
                        "notify_text": text, "notify_color": "#f38ba8",
                        "failed_slot": slot.id}

        self._selection = self._build_selection()
        pols      = self._selection.correlation or ["XX"]
        first_pol = pols[0]

        # Selection now applied to all four panel objects (Group 2
        # pattern), not just the two currently kind-active ones. A panel
        # object that's activated later (Chunk 2, via
        # _activate_slot_kind()) needs to already have current selection
        # rather than whatever was current when it was last constructed
        # or active — same "structural cost paid regardless of
        # visibility" reasoning as everywhere else in this class.
        for panel in self._all_panels:
            panel._selection = self._selection

        panels_response = {}
        for slot in self._slots:
            panel_msg = panels_msg.get(slot.id)
            if panel_msg is None:
                continue
            kind  = panel_msg["kind"]
            # The Chunk 2 loop above already activated this slot's kind
            # if it wasn't already active, so slot.active is
            # unambiguously the correct (and only) object to update here
            # — no fallback ambiguity, unlike the self._raster/
            # self._scatter compatibility properties elsewhere in this
            # class.
            panel = slot.active

            if kind == "raster":
                try:
                    y   = Axis[panel_msg["y"]]
                    x   = Axis[panel_msg["x"]]
                    qty = Axis[panel_msg["qty"]]
                except KeyError as exc:
                    log.warning("_handle_plot: unknown Axis %r for panel %s",
                                exc, slot.id)
                    continue
                # Averaging for THIS slot's raster (HRS H1).  Absent
                # (older client, preset payload) or unrecognised: keep
                # what the panel already has rather than fail the plot.
                try:
                    avg = (normalize_averaging(panel_msg["averaging"])
                           if panel_msg.get("averaging") else panel.averaging)
                except ValueError:
                    log.warning("_handle_plot: unknown averaging %r for "
                                "panel %s", panel_msg.get("averaging"), slot.id)
                    avg = panel.averaging
                # Order of this slot's Baseline axis (HRS H3/H4).
                # Absent or unrecognised: keep what the panel has.
                try:
                    border = (normalize_baseline_order(panel_msg["baseline_order"])
                              if panel_msg.get("baseline_order")
                              else panel.baseline_order)
                except ValueError:
                    log.warning("_handle_plot: unknown baseline order %r for "
                                "panel %s", panel_msg.get("baseline_order"), slot.id)
                    border = panel.baseline_order
                # How this slot combines several baselines in a cell
                # (HRS H4).  Absent or unrecognised: keep what it has.
                try:
                    bcomb = (normalize_baseline_combine(panel_msg["baseline_combine"])
                             if panel_msg.get("baseline_combine")
                             else panel.baseline_combine)
                except ValueError:
                    log.warning("_handle_plot: unknown baseline_combine %r for "
                                "panel %s", panel_msg.get("baseline_combine"), slot.id)
                    bcomb = panel.baseline_combine
                # Time gaps shown or closed (debug-0003); absent (the grid,
                # a preset) or unrecognised: keep what the panel has.
                try:
                    tgaps = (normalize_time_gaps(panel_msg["time_gaps"])
                             if panel_msg.get("time_gaps") else panel.time_gaps)
                except ValueError:
                    tgaps = panel.time_gaps
                # Frequency gaps the same (#36 part 3).
                try:
                    fgaps = (normalize_time_gaps(panel_msg["freq_gaps"])
                             if panel_msg.get("freq_gaps") else panel.freq_gaps)
                except ValueError:
                    fgaps = panel.freq_gaps
                # Slope removal for this slot's Phase RMS / Coherence
                # (HRS H2).  Sent as "remove" | "keep"; absent = unchanged.
                det = panel_msg.get("detrend")
                det = (panel.detrend if det not in ("remove", "keep")
                       else det == "remove")
                # Which correlation this raster shows (2026-10-18).
                # Absent (older client, preset payload): keep the panel's.
                rk = (_normalize_raster_corr(panel_msg["raster_corr"])
                      if panel_msg.get("raster_corr")
                      else getattr(panel, "_corr_choice", "auto"))
                rpol = _raster_polarization(rk, pols)
                # Statistic windows for this slot (HRS H2 slice 2).
                # Absent or unparseable: keep what the panel has.
                try:
                    twin = (normalize_time_window(panel_msg["twin"])
                            if panel_msg.get("twin") else panel.stat_time_window)
                    cwin = (normalize_chan_window(panel_msg["cwin"])
                            if panel_msg.get("cwin") else panel.stat_chan_window)
                except ValueError as exc:
                    log.warning("_handle_plot: %s (panel %s)", exc, slot.id)
                    twin, cwin = panel.stat_time_window, panel.stat_chan_window

                # Force re-render when this slot's raster axes or
                # selection content actually changed — not just because a
                # new SelectionSpec object was created (which always
                # happens above) — OR when this slot's kind was switched
                # this round (checked explicitly, not just inferred from
                # the comparisons below).
                #
                # Bug fixed 2026-08-02 (found during testing): this used
                # to compare against self._last_raster_selection, a
                # single attribute shared across the whole app — correct
                # only as long as at most one slot could ever be raster.
                # With two slots both raster in the same _handle_plot()
                # call, processing slot A first would set that shared
                # tracker to match self._selection; slot B's own check,
                # running later in the same call, then read "selection
                # unchanged" as true even though slot B's raster object
                # had never had its range data sent to the client at
                # all — so x0/x1/y0/y1/title/state all came back null,
                # and the browser crashed trying to set a Bokeh
                # Range1d.start to null. Now keyed per slot
                # (self._last_raster_selection_by_slot), so slot B's
                # check is independent of whatever slot A just did in the
                # same call. The explicit switched_kind_this_round check
                # is a second, direct guarantee for the same underlying
                # case — belt and suspenders, not relying solely on the
                # selection comparison correctly inferring "this is
                # actually a first render" on its own.
                axes_changed = (
                    did_reload or
                    slot.id in switched_kind_this_round or
                    y   != panel._y_dim    or
                    x   != panel._x_dim    or
                    qty != panel._quantity or
                    # Every field that decides which rows are read (HRS A1:
                    # was a list of six; scan, time and UV range were missed).
                    self._rows_selection_changed(self._last_raster_selection_by_slot.get(slot.id)) or
                    # HRS H1 (2026-10): averaging changes what a raster
                    # cell holds, so it must re-query.  Per panel: this
                    # slot's requested mode against the mode its raster
                    # last rendered with.
                    avg != panel.averaging or
                    border != panel.baseline_order or
                    tgaps != panel.time_gaps or
                    fgaps != panel.freq_gaps or
                    bcomb != panel.baseline_combine or
                    det != panel.detrend or
                    twin != panel.stat_time_window or
                    cwin != panel.stat_chan_window or
                    rpol != panel._polarization
                    # (Antenna and Baseline table changes: covered by
                    # _rows_selection_changed above.)
                )
                try:
                    if axes_changed:
                        panel._y_dim    = None
                        panel._x_dim    = None
                        panel._quantity = None
                        # Async + to_thread + this panel's own
                        # _render_lock (2026-09, same treatment as
                        # visibility_raster.py's own handlers): doPlot's
                        # comm is a DIFFERENT comm_id from this panel's
                        # own self._comm/self._flag_comm, so the
                        # per-comm_id send-side throttle doesn't stop
                        # this from running concurrently with, say, a
                        # scaling change on the same panel arriving via
                        # its own comm -- the lock is what keeps that
                        # safe now that both can yield here instead of
                        # each fully blocking the one shared event loop.
                        async with panel._render_lock:
                            await asyncio.to_thread(
                                self._timed_phase, f"{slot.id} raster",
                                panel.update_axes,
                                y_dim        = y,
                                x_dim        = x,
                                quantity     = qty,
                                polarization = rpol,
                                averaging    = avg,
                                baseline_order = border,
                                baseline_combine = bcomb,
                                detrend      = det,
                                stat_time_window = twin,
                                stat_chan_window = cwin,
                                time_gaps    = tgaps,
                                freq_gaps    = fgaps,
                            )
                        self._last_raster_selection_by_slot[slot.id] = self._selection
                    panel._corr_choice = rk
                    # A drill-down from the grid (gridplot G3) brings the
                    # grid panel's color scaling with it.
                    col = panel_msg.get("color")
                    if isinstance(col, dict) and col.get("scaling"):
                        async with panel._render_lock:
                            await asyncio.to_thread(
                                self._apply_drill_color, panel, col)
                except Exception as exc:
                    log.error("_handle_plot: panel %s raster update_axes "
                              "failed: %s", slot.id, exc, exc_info=True)
                    text = f"⚠ Panel {slot.id} raster error: {exc}"
                    self._notify(text)
                    return {"status": "error", "status_text": text,
                            "notify_text": text, "notify_color": "#f38ba8",
                            "failed_slot": slot.id}

                img_data = panel._image_source.data
                x0, x1 = panel._x_range
                y0, y1 = panel._y_range
                # Colorbar for the permanent info block.  Off the event
                # loop: a raster's mapping is a histogram of the whole
                # aggregation.  Always sent (like `image`), so the bar
                # is right even on a press where the axes did not change
                # but the data column or scaling did.
                raster_colorbar_html = await asyncio.to_thread(
                    self._timed_phase, f"{slot.id} raster colorbar", panel._update_colorbar)
                panels_response[slot.id] = {
                    "kind":  "raster",
                    "colorbar_html": raster_colorbar_html,
                    # Always sent (even when axes unchanged) to keep the
                    # hover tool renderer active — same reasoning as the
                    # original raster_image field.
                    "image": img_data["image"][0],
                    # Where that image was drawn (issue #48): see
                    # _image_extent.
                    "image_extent": _image_extent(img_data),
                    "x0":      float(x0)              if axes_changed else None,
                    "x1":      float(x1)              if axes_changed else None,
                    "y0":      float(y0)              if axes_changed else None,
                    "y1":      float(y1)              if axes_changed else None,
                    # panel.*, not _axis_label(x): a bare Axis has no
                    # selection context, so it cannot know that CHANNEL
                    # resolved to frequency, and no range, so it cannot
                    # carry the SI prefix.  It produced "Frequency [Hz]"
                    # under ticks the browser was already scaling to GHz.
                    # _effective_title() and _state_data() beside this
                    # already read the panel; the labels must too.
                    "x_label": panel._panel_spec().axis_label("x")
                               if axes_changed else None,
                    "y_label": panel._panel_spec().axis_label("y")
                               if axes_changed else None,
                    "title":   panel._effective_title() if axes_changed else None,
                    "state":   panel._state_data()      if axes_changed else None,
                    # The color-scaling controls follow the picture
                    # (colormap_sync, 2026-11-18): always sent, since the
                    # histogram changes with the data, not only the axes.
                    "cmap":    self._cmap_states(panel),
                }

            else:  # kind == "scatter"
                try:
                    x = Axis[panel_msg["x"]]
                    y = Axis[panel_msg["y"]]
                except KeyError as exc:
                    log.warning("_handle_plot: unknown Axis %r for panel %s",
                                exc, slot.id)
                    continue

                # Part 5 (2026-09): staged colorize-by-axis state, one
                # entry per polarization in `pols`' own order -- see
                # colorize_controls()'s docstring for why this is staged
                # (read here, at Plot-press time) rather than live.
                # Missing/absent means "every polarization stays
                # continuous", matching _make_scatter_layers()'s own
                # default when colorize_overrides is omitted entirely --
                # this key not existing at all (e.g. a Reload call that
                # predates Part 5's payload, or a caller with nothing to
                # say about colorize) behaves identically to explicitly
                # sending all-None entries.
                colorize_overrides = panel_msg.get("colorize")

                # Recompute-cost fix (added 2026-08-02): scatter used to
                # re-render unconditionally every call — see the note by
                # self._last_scatter_selection_by_slot's declaration in
                # __init__ for why this mattered enough to fix now, not
                # just flag. Mirrors raster's axes_changed check exactly:
                # scatter doesn't have a single _y_dim attribute the way
                # raster does (its Y axis lives inside each layer), so
                # the comparison reads it off the first existing layer —
                # _make_scatter_layers() always builds one layer per
                # polarization sharing the same y_axis, so any layer's
                # y_axis is representative. never_rendered mirrors
                # _activate_slot_kind()'s own check for the same reason:
                # a never-rendered panel's stored dims could otherwise
                # coincidentally match the request and wrongly skip its
                # first real render.
                #
                # POST-2026-09: checks _layer_images, not _layer_dfs --
                # the latter is now permanently [None] * n regardless of
                # render state (see ScatterRenderResult's docstring in
                # data/reader.py), which made this always evaluate True,
                # silently defeating the whole recompute-cost fix this
                # comment describes: every Plot press re-rendered scatter
                # unconditionally again, exactly the cost this was
                # written to avoid. _layer_images is the field that
                # actually reflects render state now.
                current_y_axis = panel._layers[0].y_axis if panel._layers else None
                current_pols   = [lyr.polarization for lyr in panel._layers]

                # Part 5 (2026-09): colorize-by-axis is staged too, so a
                # Plot press where ONLY colorize/exclusion changed (x/y/
                # pols/selection all identical) must still count as a
                # real change -- otherwise this whole branch would be
                # skipped below and the newly staged colorize state
                # would silently never take effect. Only meaningful (and
                # only compared) when the layer count itself hasn't
                # changed -- pols != current_pols already forces
                # axes_changed True on its own, via a fresh
                # _make_scatter_layers() call below that reads
                # colorize_overrides directly, so no separate comparison
                # is needed in that case.
                # Part 5a: draw priority is part of the staged colorize
                # state, so a Plot press where ONLY the priority changed
                # must count as a real change too -- otherwise it would
                # be silently dropped exactly like an unnoticed
                # exclusion would have been.  A continuous layer carries
                # no priority (None), so toggling the dropdown while a
                # layer is continuous is correctly a non-event.
                # (The two key helpers are module-level, above, so this
                # comparison is directly testable.)
                current_colorize = [
                    _colorize_key_from_layer(lyr) for lyr in panel._layers
                ]
                requested_colorize = [
                    _colorize_key_from_override(
                        colorize_overrides[i]
                        if colorize_overrides and i < len(colorize_overrides) else None
                    )
                    for i in range(len(pols))
                ]
                colorize_changed = (
                    current_pols == pols and requested_colorize != current_colorize
                )
                # This scatter's Phase RMS / Coherence settings (HRS H2
                # slice 4).  Absent or unparseable: keep what it has.
                s_det = panel_msg.get("detrend")
                s_det = (panel._detrend if s_det not in ("remove", "keep")
                         else s_det == "remove")
                try:
                    s_twin = (normalize_time_window(panel_msg["twin"])
                              if panel_msg.get("twin") else panel._stat_time_window)
                    s_cwin = (normalize_chan_window(panel_msg["cwin"])
                              if panel_msg.get("cwin") else panel._stat_chan_window)
                except ValueError as exc:
                    log.warning("_handle_plot: %s (panel %s)", exc, slot.id)
                    s_twin, s_cwin = panel._stat_time_window, panel._stat_chan_window
                # This scatter's averaging (HRS H6).  Absent: keep.
                try:
                    s_at = (normalize_avg_time(panel_msg["avg_time"])
                            if panel_msg.get("avg_time") else panel._avg_time)
                    s_ac = (normalize_avg_chan(panel_msg["avg_chan"])
                            if panel_msg.get("avg_chan") else panel._avg_chan)
                    s_am = (normalize_averaging(panel_msg["averaging"])
                            if panel_msg.get("averaging") else panel._averaging)
                except ValueError as exc:
                    log.warning("_handle_plot: %s (panel %s)", exc, slot.id)
                    s_at, s_ac, s_am = panel._avg_time, panel._avg_chan, panel._averaging
                # Time gaps with X = Time (#36).  Absent: keep.
                try:
                    s_tg = (normalize_time_gaps(panel_msg["time_gaps"])
                            if panel_msg.get("time_gaps") else panel.time_gaps)
                except ValueError:
                    s_tg = panel.time_gaps
                # And with X = Frequency (#36 part 3).
                try:
                    s_fg = (normalize_time_gaps(panel_msg["freq_gaps"])
                            if panel_msg.get("freq_gaps") else panel.freq_gaps)
                except ValueError:
                    s_fg = panel.freq_gaps
                # Mirror points with U / V (uvcoverage slice 2).  Absent: keep.
                s_um = (bool(panel_msg["uv_mirror"])
                        if panel_msg.get("uv_mirror") is not None else panel.uv_mirror)

                never_rendered = (not panel._layers or
                                  all(img is None for img in panel._layer_images))
                s_eff = panel._with_stat_settings(self._selection)

                def _differs(requested, current):
                    return requested is not None and requested != current
                axes_changed = (
                    did_reload or
                    slot.id in switched_kind_this_round or
                    never_rendered or
                    x    != panel._x_dim or
                    y    != current_y_axis or
                    pols != current_pols or
                    colorize_changed or
                    # Every field that decides which rows are read (HRS A1:
                    # was a list of six; scan, time and UV range were missed).
                    self._rows_selection_changed(self._last_scatter_selection_by_slot.get(slot.id)) or
                    # This scatter's own Phase RMS / Coherence settings
                    # (2026-10): a change re-renders, like the raster's.
                    # Against what the panel draws with: its own setting,
                    # or the selection's where it has none of its own
                    # (_with_stat_settings).  Against its own attributes,
                    # None at start-up, the first Plot always differed and
                    # re-read the data and reset the zoom (issue #48).
                    _differs(s_det,  s_eff.detrend) or
                    _differs(s_twin, s_eff.stat_time_window) or
                    _differs(s_cwin, s_eff.stat_chan_window) or
                    _differs(s_at,   s_eff.avg_time) or
                    _differs(s_ac,   s_eff.avg_chan) or
                    _differs(s_am,   s_eff.averaging) or
                    s_tg != panel.time_gaps or
                    s_fg != panel.freq_gaps or
                    s_um != panel.uv_mirror
                )
                try:
                    if axes_changed:
                        layers = _make_scatter_layers(
                            y, pols, cmaps=self._scatter_ramps,
                            colorize_overrides=colorize_overrides,
                            statistical_cmap=self._raster_ramp)
                        log.debug("_handle_plot: panel %s scatter update_axes "
                                  "x=%s layers=%s", slot.id, x,
                                  [(l.y_axis, l.polarization) for l in layers])
                        panel._x_dim = None
                        # Async + to_thread + this panel's own
                        # _render_lock -- same reasoning as the raster
                        # branch above.
                        async with panel._render_lock:
                            await asyncio.to_thread(
                                self._timed_phase, f"{slot.id} scatter",
                                panel.update_axes, x_dim=x, layers=layers,
                                detrend=s_det, stat_time_window=s_twin,
                                stat_chan_window=s_cwin, avg_time=s_at,
                                avg_chan=s_ac, averaging=s_am, time_gaps=s_tg,
                                freq_gaps=s_fg, uv_mirror=s_um)
                        # POST-2026-09: _layer_aggs is permanently
                        # [None] * n now (vestigial -- see
                        # ScatterRenderResult's docstring in
                        # data/reader.py), so this used to always log
                        # "False" for every layer regardless of whether
                        # the render actually succeeded. _layer_images
                        # is the field that reflects real render state.
                        log.debug("_handle_plot: panel %s scatter _layer_images "
                                  "after render: %s", slot.id,
                                  [img is not None for img in panel._layer_images])
                        self._last_scatter_selection_by_slot[slot.id] = self._selection
                except Exception as exc:
                    log.error("_handle_plot: panel %s scatter update_axes "
                              "failed: %s", slot.id, exc, exc_info=True)
                    # Too large for the memory guard: the ⓘ (and ?) explain
                    # the limit (help_text.marker).
                    mark = (_helptext.marker("vp-memory-guard")
                            if type(exc).__name__ == "SelectionTooLargeError" else "")
                    text = f"⚠ Panel {slot.id} scatter error: {exc}{mark}"
                    self._notify(text)
                    return {"status": "error", "status_text": text,
                            "notify_text": text, "notify_color": "#f38ba8",
                            "failed_slot": slot.id}

                img_data = panel._image_source.data
                panels_response[slot.id] = {
                    "kind":    "scatter",
                    # Always sent (even when axes unchanged) to keep the
                    # hover tool renderer active — same reasoning as
                    # raster's image field above. Reading from
                    # panel._image_source.data is correct even when
                    # axes_changed is False: nothing changed means
                    # whatever was rendered last time is still current.
                    "image":   img_data["image"][0],
                    "image_extent": _image_extent(img_data),
                    "x0":      float(img_data["x"][0])                                if axes_changed else None,
                    "x1":      float(img_data["x"][0]) + float(img_data["dw"][0])      if axes_changed else None,
                    "y0":      float(img_data["y"][0])                                if axes_changed else None,
                    "y1":      float(img_data["y"][0]) + float(img_data["dh"][0])      if axes_changed else None,
                    # A uv plot (uvcoverage slice 2): the page widens the
                    # narrower range so both axes have one scale for the
                    # frame as drawn (Python does not know its size).
                    "equal_scale": bool(axes_changed and panel.uv_plot),
                    # See the raster branch: labels come from the panel
                    # so they carry the resolved axis and its SI prefix.
                    "x_label": panel._panel_spec().axis_label("x")
                               if axes_changed else None,
                    "y_label": panel._panel_spec().axis_label("y")
                               if axes_changed else None,
                    "title":   panel._effective_title()    if axes_changed else None,
                    "state":   panel._state_data()         if axes_changed else None,
                    # Permanent per-panel legend and colorbar (Part 5,
                    # 2026-09; info block redesign, 2026-09).  Always
                    # sent, same reasoning as `image` above: this app
                    # has no live Bokeh server, so Python setting
                    # panel._legend_content.text does nothing in the
                    # browser on its own -- it has to be read back out
                    # here and applied client-side by doPlot()'s own
                    # response handler.  Sent even when axes_changed is
                    # False so the key stays correct if the panel was
                    # already categorical from an earlier press.
                    #
                    # No legend_visible any more: visibility is derived
                    # client-side from "does the Div have text" plus
                    # the gear tab's selectors (info_panel.py).
                    "legend_html":   panel._legend_content.text,
                    "colorbar_html": self._timed_phase(f"{slot.id} scatter colorbar",
                                                       panel._update_colorbar),
                    # One entry per layer (colormap_sync): see the raster
                    # branch.
                    "cmap":          self._cmap_states(panel),
                }

        # Part 5d: a categorical layer whose every value is unchecked draws
        # nothing; say so in the red notification line (applied client-side
        # from this response -- see doPlot()'s handler -- exactly like the
        # other warnings) instead of leaving an unexplained empty canvas.
        warn_text = _colorize_warning_text(self._slots)
        if warn_text:
            self._notify(warn_text, color=_NOTIFY_WARN_COLOR)
            bl_has, ant_has = self._rows_with_data()
            return {
                "status":       "ok",
                "status_text":  self._status_text(),
                "notify_text":  warn_text,
                "notify_color": _NOTIFY_WARN_COLOR,
                "panels":       panels_response,
                "bl_has_data":  bl_has,
                "ant_has_data": ant_has,
                "scan_has_data": self._scans_with_data(),
            }
        self._notify("")   # clear any previous warning
        bl_has, ant_has = self._rows_with_data()
        return {
            "status":      "ok",
            "status_text": self._status_text(),
            "notify_text": "",
            "panels":      panels_response,
            "bl_has_data":  bl_has,
            "ant_has_data": ant_has,
            "scan_has_data": self._scans_with_data(),
        }

    async def _handle_done(self, msg, context=None):
        self._stop()
        return {"result": "stopped"}

    # ------------------------------------------------------------------ #
    # "Open MS..." (issue #49)                                             #
    # ------------------------------------------------------------------ #

    def _open_sibling(self, path: str) -> "VisibilityPlotter":
        """A plotter for *path* with this one's arguments but not its data
        selection (``open_ms.sibling_arguments``); a remote one uses this
        one's kernel.  Blocks: opening the data (and, remotely, starting a
        worker) is done here."""
        from .open_ms import sibling_arguments
        kw = sibling_arguments(self._init_args, path)
        cls = type(self)
        other = cls.__new__(cls)
        remote = next((o for o in (self._context, self._reader)
                       if type(o).__name__ == "RemoteReductionContext"), None)
        if remote is not None:
            other._share_remote = remote
        other._window_group = self._window_group
        other.__init__(**kw)
        return other

    def _remote_context(self):
        """The ``RemoteReductionContext`` of a remote session, else None."""
        return next((o for o in (getattr(self, "_context", None), getattr(self, "_reader", None))
                     if type(o).__name__ == "RemoteReductionContext"), None)

    def _list_dir(self, path: Optional[str]) -> dict:
        """``open_ms.list_dir`` where the data are read: here, or in this
        plotter's worker on the kernel's host.  *path* None: the folder
        holding this plotter's data.  Blocks."""
        from .open_ms import list_dir, remote_list_code
        if not path:
            src = str(self._source_path or "")
            path = os.path.dirname(src.rstrip("/")) or "."
        remote = self._remote_context()
        if remote is None:
            return list_dir(path)
        listing = remote.exec_code(remote_list_code(path), timeout=120)
        if not isinstance(listing, dict) or "kind" not in listing:
            raise RuntimeError(f"the kernel did not list {path}: {listing!r}")
        return listing

    async def _handle_open_ms_list(self, msg, context=None):
        """The Open MS browser: one folder's measurement sets and folders."""
        if not self._owns_window:
            return {"status": "error", "message": "not offered here"}
        from .open_ms import error_text
        path = (msg or {}).get("path") or None
        try:
            listing = await asyncio.get_running_loop().run_in_executor(
                None, self._list_dir, path)
        except Exception as exc:                            # noqa: BLE001 -- said on the page
            log.debug("visplot: listing %r failed", path, exc_info=True)
            return {"status": "error", "message": error_text(exc, str(path))}
        if listing["kind"] != "dir" and listing.get("parent") and not listing.get("error"):
            # an MS or a missing folder given: show the folder it is in
            listing = await asyncio.get_running_loop().run_in_executor(
                None, self._list_dir, listing["parent"])
        return {"status": "ok", "listing": listing}

    async def _handle_open_ms(self, msg, context=None):
        """Open another MS in a new plotter, shown in a new tab (issue #49).

        The path is checked first where the data are read (here, or on the
        kernel's host for a remote session, where the new worker opening it
        is the check), and an MS already open in one of this session's tabs
        is refused: two sets of pending flags for one MS would each be
        committed without the other.  Building the plotter runs off the
        event loop, so this tab (and the others) keep answering meanwhile.
        """
        from .open_ms import error_text, normalize_path, same_data, WindowGroup
        if not self._owns_window:
            return {"status": "error",
                    "message": "Open MS\u2026 is offered only where visplot has its own "
                               "tab; in a notebook, run visplot in another cell"}
        path = normalize_path((msg or {}).get("path"))
        if not path:
            return {"status": "error",
                    "message": "Give the path of a measurement set (MSv2) or a "
                               "Processing Set (MSv4)"}
        # What the path is, where the data are read (here, or on the
        # kernel's host): a folder is listed instead (the browser).
        loop = asyncio.get_running_loop()
        try:
            listing = await loop.run_in_executor(None, self._list_dir, path)
        except Exception as exc:                            # noqa: BLE001
            return {"status": "error", "message": error_text(exc, path)}
        kind = listing.get("kind")
        if kind == "dir":
            return {"status": "browse", "listing": listing,
                    "message": f"{path} is a folder"}
        if kind == "missing":
            return {"status": "error", "message": f"{path!r}: no such file or directory"}
        if kind not in ("msv2", "msv4"):
            return {"status": "error",
                    "message": f"{path!r} is a file; a measurement set is a directory "
                               "(MSv2: a casacore table; MSv4: a Zarr store)"}
        if self._window_group is None:
            self._window_group = WindowGroup(self)
        for open_path in self._window_group.open_paths():
            if same_data(open_path, path):
                return {"status": "error",
                        "message": f"{os.path.basename(path)} is already open in a visplot "
                                   "tab; use that tab (two tabs on one MS would each "
                                   "commit their own pending flags)"}
        t0 = loop.time()
        try:
            other = await loop.run_in_executor(None, self._open_sibling, path)
        except Exception as exc:                            # noqa: BLE001 -- said on the page
            log.warning("visplot: Open MS %r failed", path, exc_info=True)
            text = error_text(exc, path)
            return {"status": "error", "message": f"Could not open {path}: {text}"}
        try:
            app_context, _task = other(exe.Context(exe.Mode.SYNC), uuid4())
            # writes the page and opens the browser on it (webbrowser):
            # off the loop too, a browser start can take a moment
            await loop.run_in_executor(None, app_context.show)
        except Exception as exc:                            # noqa: BLE001
            log.warning("visplot: showing %r failed", path, exc_info=True)
            other.close()
            return {"status": "error", "message": f"Could not show {path}: {exc}"}
        self._window_group.start(other)
        log.info("visplot: opened %s in a new tab in %.1fs", path, loop.time() - t0)
        return {"status": "ok",
                "message": f"Opened {os.path.basename(path)} in a new tab"}

    async def _handle_box_select(self, msg: dict, panel: str,
                                 obj=None) -> Optional[dict]:
        """Flag / Unflag box from a FlagTool (FlagDB v2).

        The box is resolved in data space by the backend
        (``evaluate_flag_request``) against *obj*'s axes, correlation and
        visible layers, narrowed by the selected filter, then reviewed
        (preview) or accepted into the FlagDB.  There is no zoom gate: the
        box addresses exactly the samples it covers at any zoom (see
        ``flag_engine``), and filters are how to address only some of them.
        The response is applied client-side (no Bokeh server) by the
        FlagTool's ``response_callback``.
        """
        if obj is None:
            obj = self._raster if panel == "raster" else self._scatter
        # NOTE: no ``async with obj._render_lock`` here.  This handler is
        # dispatched on the panel's flag Comm, which the CommMgr already runs
        # under that same (non-reentrant) asyncio lock -- taking it again
        # deadlocked the flag request forever (2026-09-28).
        return await self._flags.handle_box(msg, panel, obj)

    # ------------------------------------------------------------------ #
    # FlagDB v2 public API                                                 #
    # ------------------------------------------------------------------ #

    @property
    def flag_db(self) -> FlagDB:
        """The pending (uncommitted) flags, in application order."""
        return self._flags.db

    @property
    def flags(self) -> FlagController:
        """The flag controller (filters, preview, display, export)."""
        return self._flags

    def remote_call_stats(self, reset: bool = False) -> Optional[dict]:
        """Per-method timing of a remote (``kernel_name=``) session: client
        round trip, worker compute and their difference (the kernel
        execution overhead); ``None`` for local data.  See
        ``RemoteReductionContext.call_stats``."""
        fn = getattr(self._reader, "call_stats", None)
        return fn(reset=reset) if callable(fn) else None

    def export_flags(self, path: Optional[str] = None, fmt: str = "jsonl") -> str:
        """Write the pending flags as JSON Lines; returns the path.  (The
        ``flagdata`` command export was removed: see ``flag_export``.)"""
        return self._flags.export(path, fmt)

    # ====================================================================== #
    # SelectionSpec construction                                               #
    # ====================================================================== #

    # SelectionSpec fields that decide which rows a panel reads.
    _ROW_FIELDS = ("field_names", "spw", "correlation", "data_column",
                   "antenna_names", "baselines", "scan", "time_range",
                   "uv_range", "autocorr", "freq_range", "channel_range")

    def _rows_selection_changed(self, last) -> bool:
        """Whether the current selection reads different rows from *last*
        (a panel's previous selection; ``None``: never rendered)."""
        if last is None:
            return True
        return any(getattr(self._selection, f, None) != getattr(last, f, None)
                   for f in self._ROW_FIELDS)

    def _integration_half(self) -> float:
        """Half an integration (s), for a single time typed in the Time
        range box; 0.5 s when the data do not say.  From the metadata
        (so also with a remote kernel, 2026-10-12), else the local data."""
        it = float(getattr(self._meta, "integration_time", 0.0) or 0.0)
        if it > 0:
            return 0.5 * it
        try:
            for ds in self._reader._iter_visibility_partitions(None):
                it = ds.coords["time"].attrs.get("integration_time")
                v = it.get("data") if isinstance(it, dict) else it
                if v:
                    return 0.5 * float(v)
                break
        except Exception:
            pass
        return 0.5

    def _parse_selection_texts(self, scan_text, time_text, uv_text):
        """``(scan names, (t0, t1), uv ranges)`` from the three boxes'
        text, each ``None`` when its box is empty.  Raises
        ``SelectionTextError`` (a ``ValueError``) with a message for the
        user.  See ``selection_text``."""
        meta = self._meta
        # ScanInfo.name is the scan number; scan_id is only its position.
        scans = [str(getattr(sc, "name", "") or getattr(sc, "scan_id", ""))
                 for sc in (getattr(meta, "scans", ()) or ())]
        obs = tuple(getattr(meta, "time_range", (0.0, 0.0)))
        scan_sel = parse_scan_text(scan_text, scans)
        tr = (parse_timerange_text(time_text, obs, self._integration_half())
              if (time_text or "").strip() else None)
        uv = parse_uvrange_text(uv_text)
        return scan_sel, tr, uv

    def _build_selection(self) -> SelectionSpec:
        field_names = _parse_field_names(self._field_str, self._meta)
        # Explicit identities from the SPW table win over the string
        # form: they are already the values _spw_selected compares
        # against, and re-deriving them from text could only lose
        # information.
        chosen = getattr(self, "_spw_ids", None)
        spw_ids = (list(chosen) if chosen is not None
                   else _parse_spw_string(self._spw_str, self._meta))
        corrs      = _parse_correlation_string(self._corr_str, self._meta)
        # Antenna / baseline selection (I-3 2026-09; tables 2026-10).
        # antenna_names = "these antennas against everyone"; baselines =
        # exactly these pairs, and takes precedence.  One function owns
        # the rule -- see antenna_baseline_select's module docstring.
        antenna_names, baselines = self._antenna_baseline_selection()
        return SelectionSpec(
            field_names = field_names,
            spw         = spw_ids or None,
            correlation = corrs or None,
            data_column = self._datacolumn,
            time_range  = self._time_range,
            scan        = getattr(self, "_scan_sel", None),
            uv_range    = getattr(self, "_uv_range", None),
            autocorr    = getattr(self, "_autocorr", "exclude"),
            freq_range  = self._freq_range,
            antenna_names = antenna_names,
            baselines   = baselines,
            # Phase RMS / Coherence settings (2026-10).  Raster panels
            # overwrite these with their own, per panel, at query time;
            # scatter panels have no controls of their own yet and use
            # these -- the constructor's values.
            detrend     = getattr(self, "_detrend", True),
            stat_time_window = getattr(self, "_stat_time_window", "auto"),
            stat_chan_window = getattr(self, "_stat_chan_window", "off"),
            cache_generation = getattr(self, "_cache_generation", 0),
        ) if not hasattr(self, "_flags") else self._flags.stamp_selection(SelectionSpec(
            field_names = field_names,
            spw         = spw_ids or None,
            correlation = corrs or None,
            data_column = self._datacolumn,
            time_range  = self._time_range,
            scan        = getattr(self, "_scan_sel", None),
            uv_range    = getattr(self, "_uv_range", None),
            autocorr    = getattr(self, "_autocorr", "exclude"),
            freq_range  = self._freq_range,
            antenna_names = antenna_names,
            baselines   = baselines,
            # Phase RMS / Coherence settings (2026-10).  Raster panels
            # overwrite these with their own, per panel, at query time;
            # scatter panels have no controls of their own yet and use
            # these -- the constructor's values.
            detrend     = getattr(self, "_detrend", True),
            stat_time_window = getattr(self, "_stat_time_window", "auto"),
            stat_chan_window = getattr(self, "_stat_chan_window", "off"),
            cache_generation = getattr(self, "_cache_generation", 0),
        ))

    def _hint_divs(self) -> list:
        """Every status-area help Div (the ``_hint_*`` attributes)."""
        return [v for k, v in vars(self).items()
                if k.startswith("_hint_") and isinstance(v, Div)]

    def _attach_plot_pending(self, plot_btn, js_args: dict) -> None:
        """Plot ▶ turns orange when a control Plot reads has changed since
        the last successful Plot, and green again when it answers
        (2026-10-18; the layout proposal expected "a change that did not
        appear until I pressed Plot" to be the first thing testers trip
        over).  The controls are exactly those doPlot() reads: the values
        of its arguments that are inputs (selects, text boxes, checkbox
        and radio groups) and the selections of its table sources."""
        from bokeh.models import (CheckboxGroup, ColumnDataSource, RadioButtonGroup,
                                  RadioGroup, Select, TextInput, MultiChoice)
        mark = CustomJS(args={"plot_btn": plot_btn}, code="""
if (!window.__cvPlotPending) {
    window.__cvPlotPending = function(on) {
        const b = window.__cvPlotBtn;
        if (b) b.button_type = on ? 'warning' : 'success';
    };
}
window.__cvPlotBtn = plot_btn;
window.__cvPlotPending(true);
""")
        # Not data or panel settings: the layout buttons act at once, and
        # the gear columns are containers, not controls.
        skip = {"status_div", "notify_div", "plot_btn", "reload_btn", "sidebar",
                "toggle_btn", "layout_rbg", "panel_a_gear", "panel_b_gear"}
        seen = set()
        # The grid's tab (gridplot G3) is staged like a gear tab.
        items = list(js_args.items()) + [
            (f"grid_tmpl.{k}", v) for k, v in (js_args.get("grid_tmpl") or {}).items()]
        for name, w in items:
            if name in skip or w is None or isinstance(w, (dict, list)) or id(w) in seen:
                continue
            seen.add(id(w))
            if isinstance(w, (Select, TextInput)):
                w.js_on_change("value", mark)
            elif isinstance(w, (CheckboxGroup, RadioButtonGroup, RadioGroup)):
                w.js_on_change("active", mark)
            elif isinstance(w, MultiChoice):
                w.js_on_change("value", mark)
            elif (isinstance(w, ColumnDataSource) and name.endswith("_src")
                  and "img" not in name):
                w.selected.js_on_change("indices", mark)
        self._plot_pending_js = mark

    def _custom_window(self, sel, name: str, unit: str, what: str, label: str):
        """*sel* (a statistic-window Select, with "Custom…" among its
        options) wrapped for help, with the box that Custom… opens under
        it: ``_CUSTOM_WINDOW_JS``.  Returns what goes in the layout."""
        inp = TextInput(placeholder=("seconds, e.g. 45, 2min" if unit == "s"
                                     else "channels, e.g. 12"),
                        visible=False, width=sel.width, stylesheets=list(sel.stylesheets or []),
                        tags=[{"prev": sel.value}])
        js = CustomJS(args={"sel": sel, "inp": inp, "unit": unit, "what": what,
                            "notify_div": getattr(self, "_notify_div", None),
                            "marker": _helptext.marker(label)},
                      code=_CUSTOM_WINDOW_JS)
        sel.js_on_change("value", js)
        inp.js_on_change("value", js)
        inp.js_on_event(ValueSubmit, js)
        # No sizing_mode="fixed": that needs a height as well (Bokeh W-1005,
        # FIXED_SIZING_MODE, test_info_block_integration), and this column's
        # height changes as the box shows and hides.  width= alone keeps the
        # width fixed (width_policy "auto" with a width).  2026-11-23.
        return column(self._hover(sel, name), inp, width=sel.width)

    def _hover(self, widget, name: str):
        """Wrap *widget* so the status-area help ``self._hint_<name>``
        shows while the pointer is over it; returns what to put in the
        layout in the widget's place.

        The wrapper is an ``EvHover`` (cubevis.bokeh.models), which
        reports the pointer entering and leaving it -- something stock
        Bokeh widgets do not do, which is why, before 2026-10-06, only
        the ``EvTextInput`` boxes showed help and the wiring on the
        Field dropdown and the SPW table never fired.  A Bokeh input
        widget's title is part of the widget, so wrapping a ``Select``
        covers its title and its dropdown; for a control whose title is
        a separate Div, wrap the column that holds both.

        Showing one hint hides the others, so help is never doubled up
        when the pointer moves straight from one control to the next.
        If the hint or the status row does not exist, the widget is
        returned unwrapped: missing help must never break the GUI (a
        test checks the expected ones are present).
        """
        hint = getattr(self, f"_hint_{name}", None)
        row = getattr(self, "_status_row", None)
        if hint is None or row is None:
            return widget
        kw = {}
        if getattr(widget, "width", None) is not None:
            kw["width"] = widget.width
        wrap = EvHover(child=widget, **kw)
        args = {"hint": hint, "status_row": row, "all_hints": self._hint_divs(),
                "status_div": getattr(self, "_status_div", None),
                "notify_div": getattr(self, "_notify_div", None)}
        # A warning stays visible above the help (_SHOW_HINT_JS).
        wrap.js_on_event(MouseEnter, CustomJS(args=args, code=_SHOW_HINT_JS))
        wrap.js_on_event(MouseLeave, CustomJS(args=args, code=_HIDE_HINT_JS))
        return wrap

    def _tick_text_input(self, placeholder: str, dark):
        """A one-line "tick from text" box for a selection table.

        Only the widget; ``_wire_tick_text_inputs`` attaches the
        behaviour once the status bar's notify Div exists.  The box
        never holds a selection: on Enter its text is turned into ticks
        and it is cleared (``antenna_baseline_select``, "Text entry").
        """
        inp = EvTextInput(
            value       = "",
            placeholder = placeholder,
            width       = _SIDEBAR_WIDTH,
            margin      = (2, 0, 2, 0),
            stylesheets = [dark],
        )
        # Best effort: stop the browser offering its own history of
        # things typed into other pages' text fields (unrelated numbers
        # dropping down when the box is clicked).  See
        # antenna_baseline_select.NO_AUTOFILL_JS for why this is "best
        # effort" and harmless if it finds nothing.
        inp.js_on_event(MouseEnter, CustomJS(
            code=_abs.NO_AUTOFILL_JS + "cvNoAutofill(cb_obj.origin);"))
        return inp

    def _wire_tick_text_inputs(self) -> None:
        """Attach "tick from text" to the SPW / Antenna / Baseline boxes.

        Each box's value change (Enter, or leaving the box) runs
        ``cvApplySelectionText`` against its own table.  The row names
        are passed as plain lists in the CustomJS args rather than read
        from the table's source, so the interpreter sees exactly what
        its Python twin is tested with.
        """
        meta = self._meta
        notify = getattr(self, "_notify_div", None)
        specs = [
            (self._spw_text, self._spw_source, _abs.spw_keys(meta), None,
             "SPW", None, None),
            (self._antenna_text, self._antenna_source, _abs.antenna_keys(meta),
             None, "Antenna", self._antenna_mode, self._baseline_source),
            (self._baseline_text, self._baseline_source,
             _abs.baseline_keys(meta), _abs.baseline_pairs(meta),
             "Baseline", None, None),
        ]
        for inp, src, keys, pairs, label, mode, clear in specs:
            args = {"src": src, "keys": keys, "label": label}
            # Optional models are left out rather than passed as null;
            # the code below checks for them with typeof.
            if pairs is not None: args["pairs"] = pairs
            if notify is not None: args["notify"] = notify
            if mode is not None: args["mode_switch"] = mode
            if clear is not None: args["clear_src"] = clear
            inp.js_on_change("value", CustomJS(args=args, code=(
                _abs.APPLY_SELECTION_TEXT_JS + """
cvApplySelectionText(
    cb_obj, src, keys,
    (typeof pairs === 'undefined') ? null : pairs,
    label,
    (typeof notify === 'undefined') ? null : notify,
    (typeof mode_switch === 'undefined') ? null : mode_switch,
    (typeof clear_src === 'undefined') ? null : clear_src);
""")))

    def _antenna_initial_state(self) -> dict:
        """``antenna_baseline_select.initial_state`` for the current
        ``antenna=`` string, computed once per string (it logs a warning
        for each part that matches nothing, and is asked for on every
        selection build until the browser's first Plot)."""
        cached = getattr(self, "_ab_init_cache", None)
        if cached is None or cached[0] != self._antenna_str:
            cached = (self._antenna_str,
                      _abs.initial_state(self._antenna_str, self._meta))
            self._ab_init_cache = cached
        return cached[1]

    def _rows_with_data(self, selection=None) -> tuple:
        """``(baseline_flags, antenna_flags)``: 1 / 0 per row of the
        Baseline and Antenna tables (``meta.baselines`` / ``meta.antennas``
        order) for "has rows in this field / scan / SPW / time range".
        Baseline and Antenna Prev / Next step over the 1s only, and the
        tables grey out the 0s (2026-10-10: stepping from the top of TW
        Hya 3c279 showed ~50 empty plots first).  ``(None, None)`` when the
        reader cannot tell; nothing is then narrowed."""
        try:
            pairs = self._reader.baselines_with_rows(
                selection if selection is not None else self._selection)
        except Exception:
            log.debug("baselines_with_rows failed", exc_info=True)
            pairs = None
        if pairs is None:
            return None, None
        have = {tuple(p) for p in pairs}
        bls = list(getattr(self._meta, "baselines", ()) or ())
        ants = {a for p in have for a in p}
        return ([1 if b.pair in have else 0 for b in bls],
                [1 if a.name in ants else 0 for a in self._meta.antennas])

    def _scans_with_data(self, selection=None) -> Optional[list]:
        """The names of the scans with rows in the current field / SPW /
        time range / UV range / autocorrelation choice
        (``reader.scans_with_rows``): Scan Prev / Next step over these only
        (issue #37).  ``None`` when the reader cannot tell; nothing is
        then narrowed."""
        try:
            out = self._reader.scans_with_rows(
                selection if selection is not None else self._selection)
        except Exception:
            log.debug("scans_with_rows failed", exc_info=True)
            return None
        return None if out is None else [str(n) for n in out]

    def _antenna_baseline_selection(self) -> tuple:
        """``(antenna_names, baselines)`` for the current selection.

        What is ticked in the sidebar's Antenna / Baseline tables as of
        the last Plot, or -- before the browser has sent anything --
        what the constructor's ``antenna=`` string names.  The rule
        itself lives in ``antenna_baseline_select``.
        """
        init = self._antenna_initial_state()
        return _abs.resolve_antenna_baseline_selection(
            init["antenna_names"], init["baselines"],
            getattr(self, "_antenna_sel", None),
            getattr(self, "_baseline_sel", None),
            self._meta,
        )

    def _notify(self, text: str, color: str = "#f38ba8") -> None:
        """Show a transient notification in the status bar.

        Parameters
        ----------
        text : str
            HTML message to display.  Empty string clears the notification.
        color : str
            CSS color for the text.  Default is red (#f38ba8) for errors
            and warnings.  Use ``#a6e3a1`` (green) for success messages.
        """
        if hasattr(self, "_notify_div") and self._notify_div is not None:
            self._notify_div.styles = dict(
                self._notify_div.styles,
                color=color,
            )
            self._notify_div.text = text

    # ====================================================================== #
    # Status bar                                                               #
    # ====================================================================== #

    def _title_context(self) -> str:
        """What the selection is narrowed to, for the panel titles
        (VisibilityPlot._titled): the field, the SPW, the scan and the
        antenna or baseline, each only when the selection holds exactly one of it
        and the data has more than one -- "1642+689, SPW 1, DA41&DV01".
        The same rule as the status line's positions ("Field 3/4"),
        which by design cannot tell a step of Prev / Next from a single
        pick (``_field_iteration_position``): either way, the plot shows
        one of several, and its PNG should say which.  Empty when
        nothing is narrowed to one."""
        meta = getattr(self, "_meta", None)
        if meta is None:
            return ""
        parts = []
        pos = _field_iteration_position(self._field_str, meta)
        if pos and pos[1] > 1:
            parts.append(str(_parse_field_string(self._field_str, meta)))
        chosen = getattr(self, "_spw_ids", None)
        spw_ids = (list(chosen) if chosen is not None
                   else _parse_spw_string(self._spw_str, meta))
        pos = _spw_iteration_position(spw_ids, meta)
        if pos and pos[1] > 1:
            name = next((s.name for s in meta.spws if s.spw_id == spw_ids[0]), None)
            # The status line's label; a name of "none" (common in old
            # VLA data) says nothing, so the number instead.
            parts.append("SPW " + (name if name and name.lower() != "none"
                                   else str(spw_ids[0])))
        # One scan, of several: what Scan's Prev / Next plot (or one typed).
        scan = str(getattr(self, "_scan_str", "") or "").strip()
        if scan.isdigit() and len(getattr(self, "_scan_tab", {}).get("nos", ())) > 1:
            parts.append(f"scan {int(scan)}")
        try:
            ants, bls = self._antenna_baseline_selection()
        except Exception:                                   # noqa: BLE001
            ants, bls = None, None
        if bls and _abs.baseline_position(bls, meta):
            parts.append(f"{bls[0][0]}&{bls[0][1]}")
        elif not bls and _abs.antenna_position(ants, meta):
            parts.append(f"antenna {ants[0]}")
        return ", ".join(parts)

    def _status_text(self) -> str:
        fname        = os.path.basename(self._source_path)
        layout_label = {"one": "One panel", "side": "Side by Side",
                        "over": "Over / Under"}.get(self._layout, self._layout)
        if getattr(self, "_grid_on", False):
            layout_label = "Grid by " + ", then ".join(self._iterate_by.split(","))

        # I-1 (Phase 2.5): once a single field/SPW is selected -- via
        # Prev/Next or a manual pick, the two are indistinguishable here
        # by design (see _field_iteration_position's docstring) -- show
        # its position, e.g. "Field 3/7: 0637-752". Falls back to the
        # pre-I-1 "Field: <str or 'all'>" display otherwise (unset, or,
        # for SPW, a genuine multi-selection).
        field_pos = _field_iteration_position(self._field_str, self._meta)
        if field_pos:
            pos, n_fields = field_pos
            field_name = _parse_field_string(self._field_str, self._meta)
            field = f"Field {pos}/{n_fields}: {field_name}"
        else:
            field = f"Field: {self._field_str or 'all'}"

        chosen  = getattr(self, "_spw_ids", None)
        spw_ids = (list(chosen) if chosen is not None
                   else _parse_spw_string(self._spw_str, self._meta))
        spw_pos = _spw_iteration_position(spw_ids, self._meta)
        if spw_pos:
            pos, n_spws = spw_pos
            spw_label = next(
                (s.name or str(s.spw_id) for s in self._meta.spws
                 if s.spw_id == spw_ids[0]), str(spw_ids[0]))
            spw = f"SPW {pos}/{n_spws}: {spw_label}"
        else:
            spw = f"SPW: {self._spw_str or 'all'}"

        # Antenna (I-3, 2026-09): same "position once resolved to one
        # item, else the raw string" shape as Field/SPW above -- see
        # _antenna_iteration_position's own docstring for why a manual
        # multi-antenna pick correctly reports no position here, the
        # same way SPW's own multi-select does.
        # 2026-10: from the resolved selection (the tables, or the
        # constructor string before the first Plot), and a baseline
        # readout when baselines are ticked -- "Baseline 67/325:
        # DA44&DV19".
        _both = getattr(self, "_both_ends_antennas", None)
        if _both is None and getattr(self, "_antenna_sel", None) is None:
            # Before the first Plot: what the constructor string ticked.
            _init = self._antenna_initial_state()
            _both = (len(_init["antenna_rows"])
                     if _init["both"] and not _init["baseline_rows"] else 0)
        antenna = _abs.selection_status(
            *self._antenna_baseline_selection(), self._meta,
            both_ends_antennas=_both)

        col = self._datacolumn
        count = self._flag_db.pending_count
        flag_note = (f"  |  <b>Flag count:</b> {count}"
                     if count > 0 else "")
        # Scan / Time range / UV range in force (HRS A1): shown, so a
        # narrowed plot is never mistaken for the whole observation.
        narrowed = ""
        if getattr(self, "_autocorr", "exclude") != "exclude":
            narrowed += ("  |  Autocorrelations: included"
                         if self._autocorr == "include" else "  |  Autocorrelations only")
        for label, text in (("Scan", self._scan_str),
                            ("Time", self._timerange_str),
                            ("UV", self._uvrange_str)):
            if (text or "").strip():
                narrowed += f"  |  {label}: {_html.escape(text.strip())}"
        vw = getattr(self, "_version_warning", None)
        vw_note = (f"<br><span style='color:#f9e2af'>⚠ {_html.escape(vw)}</span>"
                   if vw else "")
        # A panel left empty at start-up because its selection is too
        # large to plot (memory guard, 2026-10-18); gone after a Plot
        # that draws it.
        for slot in getattr(self, "_slots", ()) or ():
            err = getattr(getattr(slot, "scatter", None), "_render_error", None)
            if err and slot.kind == "scatter":
                vw_note += (f"<br><span style='color:#f38ba8'>⚠ Panel {slot.id}: "
                            f"{_html.escape(err)}</span>"
                            + _helptext.marker("vp-memory-guard"))
        # Panel mode (vispanel, 2026-12-03): no layout to name; one line.
        head = (f"<b>{fname}</b>  |  " if self._panel_mode
                else f"<b>{fname}</b>  |  Layout: {layout_label}<br>")
        return (
            head +
            f"{field}  |  {spw}  |  {antenna}{narrowed}  |  Col: {col}{flag_note}"
            f"{vw_note}"
        )

    def _update_status_bar(self) -> None:
        if hasattr(self, "_status_div") and self._status_div is not None:
            self._status_div.text = self._status_text()

    # ====================================================================== #
    # Layout construction                                                      #
    # ====================================================================== #

    #: labels of the Grid layout's "Iterate by" menu
    _GRID_ITERATE_LABELS = {"baseline": "Baseline", "antenna": "Antenna", "spw": "SPW",
                            "field": "Field", "scan": "Scan", "correlation": "Correlation"}
    #: the area a grid page fills in the GUI, px
    GRID_AREA = (_PANEL_WIDTH_FULL, 640)

    def _build_grid(self) -> None:
        """The Grid layout (gridplot G2): a ``GridView`` of a
        ``VisGridSource``, its "Iterate by" menu, and the container the
        Layout buttons show.  Built with the rest of the GUI (no Bokeh
        server: every model exists before the page does); drawn on the
        first Plot in Grid, or at once when the plotter starts in it."""
        from bokeh.models import CustomJS, Select
        from ..gridplot.grid_view import GridView, MAX_POOL
        from .vis_grid_source import GridTemplateError, ITERATE_BY, VisGridSource
        if self._grid_source is None:
            self._grid_source = VisGridSource(self, self._iterate_by)
        autoload = False
        if self._grid_on:
            try:
                self._grid()
                autoload = True
            except GridTemplateError as exc:
                self._notify(f"⚠ {exc}")
        from .vis_grid_source import iterate_axes
        axes = iterate_axes(self._iterate_by)
        self._grid_iter_sel = Select(
            title="Iterate by", value=axes[0], width=110,
            options=[(k, self._GRID_ITERATE_LABELS[k]) for k in ITERATE_BY])
        # compound iteration (gridplot G3 item 4, 2026-11-14): "Antenna,
        # then SPW" -- each antenna's SPWs in turn
        self._grid_then_sel = Select(
            title="then", value=axes[1] if len(axes) > 1 else "", width=110,
            options=[("", "—")] + [(k, self._GRID_ITERATE_LABELS[k]) for k in ITERATE_BY])
        # filled in by _wire_grid, once doPlot exists
        self._grid_drill_js = CustomJS(code="")
        # Back to Grid (or away from it) by the Layout buttons: the status
        # line from Python (_grid_shown); filled in by _wire_grid
        self._grid_shown_js = CustomJS(code="")
        # Play with every cell on one page steps the sidebar's stepper
        # (2026-11-13); filled in by _wire_grid, once the steppers exist
        self._grid_play_js = CustomJS(code="")
        rows, cols = self._grid_shape
        pool = (min(MAX_POOL[0], max(6, rows)), min(MAX_POOL[1], max(6, cols)))
        # The grid's gear (gridplot G3, 2026-11-13): as each panel's gear
        # opens its tab, this opens the grid's panel in the sidebar.  Its
        # callback's arguments are filled in by _place_grid_controls, once
        # the tab exists.
        from bokeh.models import CustomAction
        self._grid_gear_js = CustomJS(code="")
        self._grid_gear = CustomAction(icon=_GEAR_ICON_DATA_URI,
                                       description="Configure the grid's panel",
                                       callback=self._grid_gear_js)
        self._grid_view = GridView(
            self._grid_source, self._comm_mgr, rows=rows, cols=cols, pool=pool,
            area=self.GRID_AREA, theme=self._theme, on_drill=self._grid_drill,
            drill_js=self._grid_drill_js, play_outer=self._grid_play_js, autoload=autoload,
            on_shown=self._grid_shown, shown_js=self._grid_shown_js,
            app_context=self._app_context, embedded=True, color=self._grid_color,
            # the grid preferences that exist only in the GUI (issue 6)
            scale=self._prefs.get("grid", "scale"), speed=self._prefs.get("grid", "speed"),
            loop=self._prefs.get("grid", "loop"),
            extra_tools=[self._grid_gear],
            idle_text="Press <b>Plot &#9654;</b> to draw the grid")
        self._place_grid_controls()
        self._grid_container = column(self._grid_view.layout)
        # Empty until Grid is first shown (window.__cvGridLayout attaches the
        # grid): the browser builds a view for every cell of a layout even
        # when it is hidden -- 1.4 s more at every page load for a 6 x 6
        # pool (2026-11-11) -- and the models are in the document anyway,
        # through __cvGridLayout's arguments.
        self._grid_area = column(*([self._grid_container] if self._grid_on else []),
                                 sizing_mode="stretch_both", styles={"overflow": "auto"},
                                 visible=self._grid_on)
        # cells sized to the room the window gives the grid (a 1 x 1 page
        # fills it), GRID_AREA until the browser has measured it
        self._grid_view.fit_to(self._grid_area)

    def _place_grid_controls(self) -> None:
        """The grid's controls where visplot's own are (Darrell, 2026-11-11:
        the grid's control row took the plots' room): what is drawn -- Iterate
        by, Rows, Cols, Scale, Color, Pages/s, Loop -- in a Grid section at the top
        of the sidebar; paging and Play in the toolbar; the "drawn in" line
        and the cursor readout above the status bar.  Each is shown only in
        Grid (``window.__cvGridLayout``)."""
        from bokeh.models import Div
        w = self._grid_view.widgets
        sel_rows, sel_cols, sel_scale = w["shape"]
        b_play, sel_speed, cb_loop = w["play"]
        self._grid_iter_sel.width = 125
        self._grid_then_sel.width = 110
        sel_scale.width = 110
        sel_rows.width = sel_cols.width = 62
        sel_speed.width = 76
        sel_color = w["color"]
        sel_color.width = 100
        side = [self._grid_iter_sel, self._grid_then_sel, sel_scale, sel_rows, sel_cols,
                sel_color, sel_speed, cb_loop]
        for x in side:
            # visplot's widget sheet first: the theme restyle swaps sheet 0
            x.stylesheets = [self._dark()] + list(x.stylesheets)
        self._grid_sidebar_widgets = side
        head = Div(text=f"<span style='color:{_SECTION_DARK};font-weight:bold'>Grid</span>",
                   width=_SIDEBAR_WIDTH)
        head.tags = ["section-label", "Grid"]
        self._section_divs.append(head)
        # The grid's own panel (gridplot G3): a tab of its own, opened by
        # its button (there is no panel figure in Grid to carry a gear).
        from bokeh.models import Button, CustomJS
        dark = self._dark()
        self._grid_tab, self._grid_tab_widgets = self._build_grid_panel_tab(dark)
        self._grid_tab_btn = Button(label="\u2699 Grid panel \u25b8", width=_SIDEBAR_WIDTH,
                                    button_type="default", stylesheets=[dark])
        self._grid_tab_btn.js_on_click(CustomJS(
            args={"tab": self._grid_tab, "btn": self._grid_tab_btn},
            code="""
tab.visible = !tab.visible;
btn.label = '\u2699 Grid panel ' + (tab.visible ? '\u25be' : '\u25b8');
"""))
        # The toolbar's gear: the sidebar shown, the tab open, and the
        # sidebar scrolled to it (the Grid section is at the top, but the
        # sidebar may have been scrolled down to the selection).
        # Issue #55: the Grid section is in the View drawer.
        self._grid_gear_js.args = {"tab": self._grid_tab, "btn": self._grid_tab_btn,
                                   "uid": self._hotkey_scope_id}
        self._grid_gear_js.code = _DRAWER_CALL_JS + """_d.open('view', {keep: true});
tab.visible = true;
btn.label = '\u2699 Grid panel \u25be';
setTimeout(function () {
    const v = Bokeh.index.find_one_by_id(btn.id);
    if (v && v.el) v.el.scrollIntoView({block: 'start', behavior: 'smooth'});
}, 60);
"""
        side += [self._grid_tab_btn] + [w for w in self._grid_tab_widgets.values()
                                        if w not in side]
        self._grid_section = column(
            head, row(self._grid_iter_sel, self._grid_then_sel),
            row(sel_rows, sel_cols, sel_scale), row(sel_color, sel_speed, cb_loop),
            self._hover(self._grid_tab_btn, "grid_panel"),
            self._grid_tab, visible=self._grid_on, width=_SIDEBAR_WIDTH,
            margin=(0, 0, 10, 0), styles={"max-height": "none"})   # as the other sections
        view = self._drawers["view"]
        view.children = [self._grid_section] + list(view.children)
        self._grid_nav = row(*w["nav"], b_play, visible=self._grid_on)
        w["status"].width = 160
        w["probe"].width = 1100
        self._grid_readout = row(w["status"], w["probe"], visible=self._grid_on,
                                 margin=(2, 0, 0, 10))

    def _panel_tab_widgets(self, slot) -> dict:
        """*slot*'s gear-tab widgets under the grid tab's keys (gridplot G3:
        a drill-down sets them with ``cvSetPanelTab``), with its raster's
        color controls (``cm_*``) for the copied color scaling."""
        r = self._panel_axis_widgets[slot.id]["raster"]
        sc = self._panel_axis_widgets[slot.id]["scatter"]
        w = {"kind": self._panel_kind_switch[slot.id],
             "ry": r["y_sel"], "rx": r["x_sel"], "rq": r["q_sel"], "rk": r["corr_sel"],
             "ra": r["avg_sel"], "rm": r["bcombine_sel"], "rb": r["border_sel"],
             "rd": r["detrend_sel"], "rt": r["twin_sel"], "rc": r["cwin_sel"],
             "sx": sc["x_sel"], "sy": sc["y_sel"], "sat": sc["avg_time_sel"],
             "sac": sc["avg_chan_sel"], "sam": sc["avg_mode_sel"],
             "sd": sc["detrend_sel"], "st": sc["twin_sel"], "sc": sc["cwin_sel"]}
        w.update({k: v for k, v in r.get("cmap_parts", {}).items() if v is not None})
        return w

    def _build_grid_panel_tab(self, dark):
        """The grid's own panel tab (gridplot G3, 2026-11-13): the pickers
        of a panel's gear tab, for slot G, with a staged color scaling
        (applied at Plot, like the axes: the grid's panel is never drawn,
        so the panels' live color controls have nothing to act on).
        Returns ``(column, widgets)``; ``widgets`` is what doPlot reads
        (``grid_tmpl``) and the drill-down copies from."""
        from bokeh.models import Div, RadioButtonGroup, Select, TextInput, CustomJS
        from ..gridplot import colormap_scaling as _cms
        gs = self._grid_slot
        rp = self._raster_pickers(gs, dark)
        sp = self._scatter_pickers(gs, dark)
        c = self._grid_cfg
        kind = RadioButtonGroup(labels=["Raster", "Scatter"],
                                active=0 if gs.kind == "raster" else 1,
                                width=120, stylesheets=[dark])
        scale = Select(title="Color scaling", value=c.get("scaling") or "auto",
                       options=["auto"] + list(_cms.ALL_SCALINGS),
                       width=_SIDEBAR_WIDTH, stylesheets=[dark])
        vmin = TextInput(title="min", width=110, stylesheets=[dark],
                         value="" if c.get("vmin") is None else f"{c['vmin']:.6g}",
                         placeholder="auto")
        vmax = TextInput(title="max", width=110, stylesheets=[dark],
                         value="" if c.get("vmax") is None else f"{c['vmax']:.6g}",
                         placeholder="auto")
        # Another quantity: its own color scaling (Phase's fixed range,
        # Z-Score's threshold), as a panel's per-quantity memory gives it.
        rp["rq_sel"].js_on_change("value", CustomJS(
            args={"scale": scale, "vmin": vmin, "vmax": vmax},
            code="scale.value = 'auto'; vmin.value = ''; vmax.value = '';"))
        raster = column(
            self._hover(column(rp["ry_sel"], rp["rx_sel"], width=_SIDEBAR_WIDTH), "r_axes"),
            self._hover(rp["rq_sel"], "r_qty"),
            rp["rk_box"], rp["ra_box"], rp["rm_box"], rp["rb_box"], rp["rd_box"],
            rp["rt_box"], rp["rc_box"], rp["conflict_div"],
            self._hover(column(scale, row(vmin, vmax), width=_SIDEBAR_WIDTH), "grid_scaling"),
            visible=gs.kind == "raster", width=_SIDEBAR_WIDTH)
        scatter = column(
            Div(text="<i>Each cell is shaded by its own density: Color (page / grid) "
                     "applies to rasters.</i>",
                width=_SIDEBAR_WIDTH - 10, stylesheets=[dark], margin=(0, 0, 4, 5)),
            self._hover(sp["sx_sel"], "s_x"), self._hover(sp["sy_sel"], "s_y"),
            sp["savg_box"], sp["sd_box"], sp["st_box"], sp["sc_box"],
            visible=gs.kind == "scatter", width=_SIDEBAR_WIDTH)
        kind.js_on_change("active", CustomJS(
            args={"raster": raster, "scatter": scatter},
            code="raster.visible = (cb_obj.active === 0); scatter.visible = (cb_obj.active === 1);"))
        note = Div(text="<i>What every plot of the grid repeats.  Changes apply when "
                        "you press <b>Plot &#9654;</b></i>",
                   width=_SIDEBAR_WIDTH - 10, stylesheets=[dark], margin=(2, 0, 4, 5))
        body = column(note, kind, raster, scatter, width=_SIDEBAR_WIDTH, visible=False,
                      margin=(0, 0, 0, 0))
        widgets = {"kind": kind, "ry": rp["ry_sel"], "rx": rp["rx_sel"], "rq": rp["rq_sel"],
                   "rk": rp["rk_sel"], "ra": rp["ra_sel"], "rm": rp["rm_sel"],
                   "rb": rp["rb_sel"], "rd": rp["rd_sel"], "rt": rp["rt_sel"],
                   "rc": rp["rc_sel"], "sx": sp["sx_sel"], "sy": sp["sy_sel"],
                   "sat": sp["sat_sel"], "sac": sp["sac_sel"], "sam": sp["sam_sel"],
                   "sd": sp["sd_sel"], "st": sp["st_sel"], "sc": sp["sc_sel"],
                   "scaling": scale, "vmin": vmin, "vmax": vmax}
        for k, w in widgets.items():
            w.tags = ["grid-tab", k]
        return body, widgets

    def _wire_save_prefs(self) -> None:
        """The "Save my defaults…" button (issue 6): one page function,
        ``window.__cvSavePrefs(source, slot)``, gathers what only the page
        knows and sends it to ``_handle_save_prefs``.  The gear tools also
        note which panel's gear column was opened last
        (``__cvLastGearSlot``), which the app-level button prefers when no
        column is open."""
        from bokeh.models import CustomJS
        slot_ids = [sl.id for sl in self._slots]
        panels = {}
        for sl in self._slots:
            r = self._panel_axis_widgets[sl.id]["raster"]
            sc = self._panel_axis_widgets[sl.id]["scatter"]
            panels[sl.id] = {"kind": self._panel_kind_switch[sl.id],
                             "rtg": r.get("tgaps_sel"), "rfg": r.get("fgaps_sel"),
                             "stg": sc.get("tgaps_sel"), "sfg": sc.get("fgaps_sel"),
                             "gear": self._panel_gear_cols[sl.id],
                             "rl": sl.raster.layout, "sl": sl.scatter.layout}
        gw = getattr(self._grid_view, "widgets", None) or {}
        rows, cols, scale = (gw.get("shape") or [None, None, None])[:3]
        _play, speed, loop = (gw.get("play") or [None, None, None])[:3]
        self._app_context.add_init_script(
            code=_SAVE_PREFS_JS,
            args={"ctrl": self._pipe["control"], "ids": self._ids,
                  "notify_div": self._notify_div, "layout_rbg": self._layout_rbg,
                  "pin_layout_cb": self._pin_layout_cb,
                  "order_src": self._display_order_source, "slot_ids": slot_ids,
                  "panels": panels, "g_rows": rows, "g_cols": cols, "g_scale": scale,
                  "g_color": gw.get("color"), "g_speed": speed, "g_loop": loop,
                  "path_input": self._save_prefs_path},
            description="save preferences")
        # The panel whose gear was opened last (window.__cvLastGearSlot) is
        # noted by the gear tool itself (_GEAR_TOGGLE_JS).
        # the sidebar's button opens the path row; its Save saves there.
        # Opened at the bottom of the sidebar the row would be out of sight
        # (2026-11-30): once laid out, it is scrolled into view and the path
        # field takes the focus.
        self._save_prefs_btn.js_on_click(CustomJS(
            args={"row": self._save_prefs_row, "path_input": self._save_prefs_path},
            code=_SAVE_PREFS_OPEN_JS))
        self._save_prefs_cancel.js_on_click(CustomJS(
            args={"row": self._save_prefs_row}, code="row.visible = false;"))
        self._save_prefs_go.js_on_click(CustomJS(
            args={"row": self._save_prefs_row, "path_input": self._save_prefs_path},
            code="row.visible = false;"
                 "if (window.__cvSavePrefs) window.__cvSavePrefs('app', null, path_input.value);"))

    def _wire_open_ms(self) -> None:
        """The "Open MS…" button and its path row (issue #49); nothing where
        this plotter does not own its tab (``_owns_window``)."""
        if self._open_ms_btn is None:
            return
        from bokeh.models import CustomJS
        self._open_ms_btn.js_on_click(CustomJS(
            args={"row": self._open_ms_row, "path_input": self._open_ms_path},
            code=_SAVE_PREFS_OPEN_JS
                 + "if (row.visible && window.__cvOpenMsList && !window.__cvOpenMsDir)"
                   " window.__cvOpenMsList(null);"))
        self._open_ms_cancel.js_on_click(CustomJS(
            args={"row": self._open_ms_row}, code="row.visible = false;"))
        go = CustomJS(
            args={"ctrl": self._pipe["control"], "ids": self._ids,
                  "notify_div": self._notify_div, "row": self._open_ms_row,
                  "path_input": self._open_ms_path, "go_btn": self._open_ms_go},
            code=_OPEN_MS_JS)
        self._open_ms_go.js_on_click(go)
        # Enter in the path field opens it, as the button does
        self._open_ms_path.js_on_event(ValueSubmit, go)
        self._app_context.add_init_script(
            code=_OPEN_MS_BROWSER_JS,
            args={"ctrl": self._pipe["control"], "ids": self._ids,
                  "list": self._open_ms_list, "dir_div": self._open_ms_dir_div,
                  "path_input": self._open_ms_path, "go": go, "go_btn": self._open_ms_go},
            description="open MS browser")
        self._open_ms_list.js_on_change("value", CustomJS(
            args={"path_input": self._open_ms_path}, code=_OPEN_MS_PICK_JS))

    def _wire_grid(self) -> None:
        """Connect the grid to doPlot (after ``_build_toolbar``): a
        drill-down sets the sidebar to the cell's selection and plots it in
        One; changing "Iterate by" in Grid plots again."""
        from bokeh.models import CustomJS
        args = dict(self._plot_js_args)
        self._grid_drill_js.args = args
        self._grid_drill_js.code = self._do_plot_js + _GRID_DRILL_JS
        if getattr(self, "_status_div", None) is not None:
            self._grid_shown_js.args = {"status_div": self._status_div}
            self._grid_shown_js.code = (
                "if (cb_obj && cb_obj.status_text) status_div.text = cb_obj.status_text;")
        self._grid_play_js.args = args
        self._grid_play_js.code = ("".join(self._iterate_js.values()) + self._do_plot_js
                                   + _GRID_PLAY_JS)
        replot = CustomJS(
            args=args, code=self._do_plot_js + "if (layout_rbg.active === 3) doPlot(false);")
        self._grid_iter_sel.js_on_change("value", replot)
        self._grid_then_sel.js_on_change("value", replot)
        self._grid_restore_args = {k: args[k] for k in (
            "ant_src", "bl_src", "spw_src", "field_sel", "scan_inp", "corr_cbg", "ant_mode")}
        self._grid_restore_args["grid_plot"] = CustomJS(
            args=args, code=self._do_plot_js + "doPlot(false);")

    def _grid_shown(self, on: bool) -> dict:
        """The Layout buttons showed the grid (*on*) or left it, without a
        Plot: what the status line says follows (2026-11-17; it said "One
        panel" after Back to Grid until the next Plot).  ``GridView.shown``
        has brought the cells up to the flags already."""
        self._grid_on = bool(on)
        try:
            text = self._status_text()
        except Exception:                                   # noqa: BLE001
            log.debug("grid: status text failed", exc_info=True)
            return {}
        return {"status_text": text}

    def _grid_drill(self, index: int, label: str) -> dict:
        """A grid cell tapped: what the browser selects to show it in a
        full panel (``_GRID_DRILL_JS``)."""
        try:
            target = self._grid_source.drill_target(index)
        except (IndexError, KeyError):
            return {"text": ""}
        # The cell's configuration goes to the panel shown in One (gridplot
        # G3): the grid's panel as last plotted -- not its tab, which may
        # hold edits not yet plotted -- and its color scaling, which the
        # browser sends back with that panel's Plot.
        r = self._grid_slot.raster
        color = {"scaling": r._scaling, "alpha": r._scaling_alpha,
                  "gamma": r._scaling_gamma, "vmin": r._scaling_vmin,
                  "vmax": r._scaling_vmax}
        return {"text": f"{label}: shown in the full panel (One), set up as the "
                        f"grid's panel.  Grid returns to the grid and its selection.",
                "select": target, "panel": self._grid_tab_values(), "color": color}

    def _build_layout(self):
        """Build the full layout.

        Build order is significant — each step creates attributes referenced
        by later steps:

        1. ``_pref_source``       — needed by toolbar layout_js and plot area
        2. ``_build_status_bar``  — creates ``_status_div`` (toolbar plot_js)
        3. ``_build_sidebar``     — creates all ``_*_select`` / ``_corr_cbg``
        4. ``_build_toolbar``     — references all of the above
        5. ``_build_plot_area``   — references ``_pref_source``; returns
                                    (side_container, over_container)
        """
        self._pref_source = ColumnDataSource(data={"prefs": ["{}"]})

        # Inject page-level dark background and tool sync via add_init_script.
        # This runs at app init time in JS before anything else renders.
        self._app_context.add_init_script(
            code="""
document.body.style.background            = '#181825';
document.documentElement.style.background = '#181825';
""",
            description="dark page background",
        )

        # CSS injection for light-mode sidebar widget overrides.
        # When document.body gets class "cv-light", these rules activate.
        #
        # html/body height:100% (2026-09): needed for the root column's
        # own sizing_mode="stretch_both" (see _build_layout()'s return
        # statement) to have a definite ancestor height to stretch
        # against in the first place -- verified present in the exact
        # combination confirmed working in a real headless-browser test
        # (see that comment for the full story of what was tried before
        # this and why it was a real regression, not just imperfect).
        _css_div = Div(
            text="""<style>
html, body { height: 100%; margin: 0; }
.cv-light .cv-sidebar { background: #f8f8f0 !important; border-right: 1px solid #ccc !important; }
.cv-light .cv-rail, .cv-light .cv-flag-strip { background: #f0f0e8 !important; border-color: #ccc !important; }
.cv-light .cv-flag-strip .bk-input { background: #ffffff !important; color: #222222 !important; }
.cv-light .cv-flag-strip label { color: #222222 !important; }
.cv-light .cv-sidebar .bk-input { background: #ffffff !important; color: #222222 !important; border-color: #aaa !important; }
.cv-light .cv-sidebar select.bk-input option { background: #fff; color: #222; }
.cv-light .cv-sidebar .bk-input-group label,
.cv-light .cv-sidebar .bk-label,
.cv-light .cv-sidebar label { color: #222222 !important; }
.cv-light .cv-sidebar .bk-btn { background: #f0f0f0 !important; color: #222 !important; border-color: #aaa !important; }
.cv-light .cv-sidebar .bk-btn.bk-active { background: #2563eb !important; color: #fff !important; border-color: #2563eb !important; }
</style>""",
            width=0, height=0,
            styles={"display": "none"},
        )

        status_bar               = self._build_status_bar()
        self._flag_preview_box   = self._flags.build_preview_box(
            self._pipe["flag"], self._ids["flag"])

        # FlagTool/Unflag instances are built earlier (during __init__, via
        # each panel's own VisibilityPlot._build() -> _add_flag_tools()),
        # before _notify_div/_status_div exist — so wire them here, now
        # that both divs are available. None when enable_flagging=False.
        # All four panel objects (self._all_panels, Group 2 rework
        # 2026-07-31) — previously only the two kind-active ones, leaving
        # an initially-inactive panel's flag/unflag tools unwired until
        # some other code path happened to fix them up.
        for panel in self._all_panels:
            for tool in (getattr(panel, "_flag_tool", None),
                         getattr(panel, "_unflag_tool", None)):
                if tool is not None:
                    tool.notify_div = self._notify_div
                    tool.status_div = self._status_div
        # The Flagging panel outlines the drag box in amber while "Flag
        # reaches" goes beyond it; it needs every tool to tell them.
        self._flags.flag_tools = [
            t for panel in self._all_panels
            for t in (getattr(panel, "_flag_tool", None), getattr(panel, "_unflag_tool", None))
            if t is not None]

        sidebar_col, toggle_btn  = self._build_sidebar()
        # FlagDB v2: one CustomJS applies every flag response (texts,
        # preview dialog, panel refresh) -- built after the sidebar so the
        # Flag section's info line exists.
        _flag_resp_cb = self._flags.response_callback()
        for panel in self._all_panels:
            for tool in (getattr(panel, "_flag_tool", None),
                         getattr(panel, "_unflag_tool", None)):
                if tool is not None:
                    tool.response_callback = _flag_resp_cb
        self._sidebar_toggle_btn = None           # issue #55: the rail (self._rail) instead
        self._build_grid()
        toolbar                  = self._build_toolbar(toggle_btn)
        self._wire_grid()
        self._wire_save_prefs()
        self._wire_open_ms()
        side_container, over_container = self._build_plot_area()

        # Both containers always in the document; only one visible.
        # "one" reuses side_container (see _build_plot_area and layout_js,
        # which both treat side_container as covering "one" and "side"
        # alike) — this must match, or single-panel layout starts with
        # neither container visible and renders a blank plot area.
        side_container.visible = (self._layout in ("one", "side"))
        over_container.visible = (self._layout == "over")

        # sizing_mode="stretch_both" (2026-09, third attempt at this,
        # this time verified in an actual headless browser before
        # shipping -- see below): plot_area and the root/body structure
        # around it fill the browser window and reclaim space correctly
        # on resize, using Bokeh's OWN native layout mechanism rather
        # than fighting it.
        #
        # The previous attempt (an add_init_script block finding these
        # elements by CSS class and setting their height/flex directly)
        # was a real, reported regression, not just an imperfect fix:
        # a single page-level scrollbar, the status bar invisible at
        # startup, and a gear tab's content pushing the status bar
        # further down. Built a headless-browser test harness (Playwright
        # driving a cached Chrome-for-Testing binary, Bokeh rendered with
        # INLINE resources) specifically to find out why, rather than
        # guess a third time blind. Confirmed directly: Bokeh's own
        # layout engine recomputes and REASSERTS its own inline
        # `style.height` on these elements continuously (on load, on
        # resize, on any DOM change such as a tab's content becoming
        # visible) -- so a one-time external override, however it's
        # applied, is silently overwritten the next time Bokeh's own
        # layout pass runs. That happens on both of the two triggers
        # reported (window resize, gear tab opening), which is why the
        # regression showed up on exactly those two actions.
        #
        # sizing_mode="stretch_both" instead asks BOKEH ITSELF to
        # compute and maintain the right value, continuously, as part of
        # its own reactive layout system -- there is nothing external
        # left for it to silently undo. Verified in the same harness
        # across three window sizes (900px, resized to 1400px, resized
        # to 500px) and a simulated gear-tab-content-growth (20 extra
        # rows appearing in a sidebar column): the status bar tracked the
        # true bottom of the window every time, with zero page-level
        # scroll and no effect on the status bar's position from the
        # content change. sidebar_col (see _build_sidebar()) matches with
        # its own sizing_mode="stretch_height" for the same reason.
        plot_area = column(
            side_container, over_container,
            sizing_mode="stretch_both",
            styles={"overflow-y": "auto"},
            css_classes=["cv-plot-area"],
            visible=not self._grid_on,
        )
        # The Grid layout (gridplot G2) takes the plot area's place in the
        # body rather than sitting inside it: nested in the plot area's
        # stretch columns, Bokeh 3.10 never lays out the grid's cells (their
        # frames stay 0 x 0 -- found 2026-11-11), while beside it they are
        # laid out as in a page of their own.  window.__cvGridLayout swaps
        # the two.
        self._plot_area = plot_area
        self._grid_area.visible = self._grid_on
        # window.__cvGridLayout(on), called by the Layout buttons and the
        # presets.
        self._app_context.add_init_script(
            code=_GRID_LAYOUT_JS,
            args=dict(self._grid_restore_args, grid_area=self._grid_area,
                      grid_container=self._grid_container, plot_area=plot_area,
                      grid_parts=[self._grid_section, self._grid_nav, self._grid_readout]),
            description="grid layout",
        )
        # "More below" cue (2026-09-28): when the plots plus their info /
        # colorbar strips are taller than the window, the plot area
        # scrolls -- but nothing said so, and at startup it looked as if
        # there were no colorbars at all.  A small chip pinned to the
        # bottom of the plot area appears only while content is hidden
        # below; clicking it scrolls to the end.  Pure page script, outside
        # Bokeh's layout (Bokeh reasserts its own inline sizes, so the
        # chip is position:fixed and follows the area's bounding box).
        self._app_context.add_init_script(
            code=_MORE_BELOW_JS,
            description="plot-area overflow cue",
        )
        # Define the busy-cursor helper at page load.  It used to exist only
        # once some CustomJS carrying _CV_SET_BUSY_JS had run (a pan/zoom, a
        # Plot, a Flagging control), so a FIRST flag box -- whose FlagTool
        # calls window.__cvSetBusy only if it exists -- showed no busy
        # cursor until Python had already answered (2026-09-30).
        self._app_context.add_init_script(
            code=_CV_SET_BUSY_JS,
            description="busy cursor helper",
        )
        # The orphaned-twin view guards (_VIEW_GUARD_JS) from the start:
        # the gear columns (issue #50) are in the page from load.
        self._app_context.add_init_script(
            code=_VIEW_GUARD_JS + "window.__cvInstallSelectViewGuard();",
            description="view guards",
        )
        # Issue #55: the rail, then the drawer container (floating over
        # the plots unless pinned: position:absolute inside this row, so
        # the row is the box it is placed in), then the plots.
        self._app_context.add_init_script(
            code=_DRAWER_JS,
            args=dict(sidebar=self._sidebar_col, drawers=dict(self._drawers),
                      rail=dict(self._rail_btns), title=self._drawer_title,
                      pin=self._drawer_pin, titles=dict(_DRAWER_TITLES),
                      float_styles=dict(_DRAWER_FLOAT_STYLES),
                      start=self._drawer_start or "", pinned=self._drawer_pinned,
                      uid=self._hotkey_scope_id),
            description="drawers",
        )
        body = row(
            self._rail, sidebar_col, plot_area, self._grid_area,
            sizing_mode="stretch_both",
            styles={"position": "relative"},
        )
        self._body_row = body
        self._toolbar_row = toolbar
        if self._flag_strip is not None:
            self._app_context.add_init_script(
                code=_FLAG_STRIP_JS,
                args=dict(uid=self._hotkey_scope_id, strip=self._flag_strip,
                          pin=self._flag_strip_pin, tools=list(self._flags.flag_tools),
                          toolbars=[pn.figure.toolbar for pn in self._all_panels]),
                description="flag strip")
        return column(_css_div, toolbar, body, self._grid_readout,
                      *([self._flag_strip] if self._flag_strip is not None else []),
                      status_bar, self._flag_preview_box,
                      sizing_mode="stretch_both",
                      css_classes=["cv-root", f"cv-root-{self._hotkey_scope_id}"])

    @staticmethod
    def _cmap_states(panel) -> list:
        """*panel*'s color-scaling control states for a Plot response
        (``colormap_sync``): a list, one per set of controls -- one for a
        raster, one per layer for a scatter.  Never raises: a failure
        here must not cost the plot, only the controls' refresh."""
        try:
            if hasattr(panel, "colormap_states"):
                return panel.colormap_states()
            return [panel.colormap_state()]
        except Exception:                                   # noqa: BLE001
            log.debug("colormap state failed", exc_info=True)
            return []

    def _style_cmap_column(self, cmap_col, dark_stylesheet) -> tuple:
        """Apply dark styling to every themeable element in a colormap column.

        ``colormap_controls()`` returns a Bokeh ``column`` whose children
        are ``Select``, ``TextInput``, ``Button`` (the histogram reset
        button), ``Div``, a histogram ``figure``, and ``row``/``column``
        containers. This method walks the tree and applies dark styling
        to each, returning three flat lists so the dark/light JS
        callback can keep them in sync when the user toggles later:

        - ``styled`` — ``Select``/``TextInput``/``Button`` widgets,
          updated the same way as the rest of the sidebar (swapping
          ``stylesheets[0].css``, the shared mechanism the toggle JS's
          `widgets` loop already handles).
        - ``styled_figs`` — the colormap histogram ``figure``, updated
          via its own dedicated toggle-JS block (NOT the same one the
          main panel figures use — the histogram intentionally uses a
          dimmer, not stark black/white, background so the plotted
          distribution stays legible; see colormap_controls' own
          comments).
        - ``styled_icons`` — the reset button's ``BuiltinIcon``, whose
          ``color`` doesn't live on the ``Button`` itself and so isn't
          reachable via `stylesheets` at all.
        - ``styled_tables`` (Part 5, 2026-09) — ``colorize_controls()``'s
          per-axis checklist ``DataTable``s. Kept separate from
          ``styled``, not folded into that generic list, for the exact
          reason the SPW table's own theming already isn't generic:
          "DataTable renders through SlickGrid inside a shadow root, so
          the generic widget CSS above never reaches it: it needs its
          own sheet" (see the JS toggle's own '--- SPW DataTable ---'
          comment). The caller applies the same
          ``[sidebar_css, table_css_dark/light]`` swap to these that the
          SPW table already gets — see ``_theme_restyle_args``'s
          ``colorize_tables`` and the toggle JS's own
          ``_step('colorize tables', ...)`` block.

        Button was previously not handled here at all (a real gap,
        found via live light-mode testing) — its dark colors were
        instead hardcoded once at construction time in
        ``colormap_controls()`` itself, with no way to ever change them
        again. Fixed here by PREPENDING ``dark_stylesheet`` to whatever
        stylesheets the widget already has (rather than replacing them,
        as done for Select/TextInput) — the reset button also carries
        its own small stylesheet for icon padding that must survive
        this. Prepending specifically (not appending) matters: the
        toggle JS's widget loop unconditionally does
        ``w.stylesheets[0].css = widget_css``, so the shared,
        toggle-managed stylesheet has to stay at index 0 or the toggle
        would silently clobber the padding rule instead of actually
        updating the theme.
        """
        from bokeh.models import (Select, TextInput, Div, Button, Plot,
                                    RadioButtonGroup, CheckboxGroup, DataTable)

        styled = []
        styled_figs = []
        styled_icons = []
        styled_tables = []

        def _walk(node):
            if isinstance(node, (Select, TextInput)):
                node.stylesheets = [dark_stylesheet]
                styled.append(node)
            elif isinstance(node, DataTable):
                # Part 5: colorize_controls()'s per-axis checklists.
                # Initial styling only -- self._table_css_dark is
                # already an attribute by the time this runs (set
                # earlier in _build_sidebar, well before the per-slot
                # loop that reaches this method); the dark/light TOGGLE
                # later swaps this same pairing via styled_tables, not
                # by mutating this stylesheet's .css the way the widget
                # loop does for Select/TextInput/RadioButtonGroup/
                # Button -- DataTable needs a whole different sheet
                # swapped in, matching the SPW table's own convention
                # exactly (see this method's docstring).
                node.stylesheets = [dark_stylesheet, self._table_css_dark]
                styled_tables.append(node)
            elif isinstance(node, (RadioButtonGroup, CheckboxGroup)):
                # Part 4: colorize_controls()'s Continuous/Categorical
                # switch -- same treatment as Select/TextInput above (a
                # shared, toggle-managed stylesheet at index 0), so the
                # dark/light toggle JS's existing `widgets` loop picks
                # it up with no separate wiring.
                node.stylesheets = [dark_stylesheet]
                styled.append(node)
            elif isinstance(node, Button):
                node.stylesheets = [dark_stylesheet] + list(node.stylesheets)
                styled.append(node)
                if getattr(node, "icon", None) is not None:
                    styled_icons.append(node.icon)
            elif isinstance(node, Plot):
                # The histogram figure inside colormap_controls()'s
                # returned column -- distinct from the four main panel
                # figures (self._all_panels), which already have their
                # own recoloring via the `figs` arg below.
                styled_figs.append(node)
            elif isinstance(node, Div):
                # Style equation label Div text color. Guarded against
                # any markup that already carries its own styling --
                # originally just colormap_controls()' plain-text
                # equation label ("<span" from a previous pass through
                # this same method); extended for colorize_controls()'s
                # section header and legend ("<div"/"<i" -- see
                # VisibilityScatter._legend_html), which must not be
                # re-wrapped in an outer span each time this method
                # runs (styling is reapplied on every dark/light toggle
                # and every rebuild, not just once at construction).
                #
                # 2026-11-18 (pre-preview feedback): plain-text Divs (the
                # equation label) are colored through the Div's own
                # ``styles`` rather than an inline <span> in ``.text``.
                # The scaling dropdown's CustomJS rewrites
                # ``equation.text`` with the bare equation string on every
                # change, which dropped the span -- and its color -- so
                # the label fell back to the page's default black on the
                # dark sidebar.  ``styles`` sits on the host element and
                # survives any ``.text`` assignment; the theme restyle
                # updates it (``cmap_text_divs``).
                if node.text and not node.text.startswith(("<span", "<div", "<i")):
                    node.styles = {**dict(node.styles or {}),
                                   "color": _CMAP_TEXT_DARK,
                                   "font-size": "11px"}
                    if not hasattr(self, "_cmap_text_divs"):
                        self._cmap_text_divs = []
                    if node not in self._cmap_text_divs:
                        self._cmap_text_divs.append(node)
            # Walk children of layout containers
            children = getattr(node, "children", None)
            if children:
                for child in children:
                    _walk(child)

        _walk(cmap_col)
        return styled, styled_figs, styled_icons, styled_tables

    # ---------------------------------------------------------------------- #
    # Sidebar                                                                  #
    # ---------------------------------------------------------------------- #

    def _dark(self):
        """Return an InlineStyleSheet applying the dark widget theme."""
        return InlineStyleSheet(css=_DARK_WIDGET_CSS)

    def _tt(self, html: str, position: str = "bottom") -> Tooltip:
        """Build a Tooltip for wrapping a widget with Tip(widget, tooltip=...).

        Promoted from a nested function local to ``_build_toolbar()``
        (added 2026-08-03) so ``_build_sidebar()``'s per-tab widgets
        (Raster/Scatter switch, Cancel, Swap) can use the exact same
        tooltip convention already established for the top toolbar,
        rather than a second, separately-defined helper doing the same
        thing.
        """
        return Tooltip(content=BokehHTML(html), position=position)

    # ---------------------------------------------------------------------- #
    # Group 3 piece 1 (added 2026-07-31): per-slot config panels            #
    # ---------------------------------------------------------------------- #
    #
    # One raster panel and one scatter panel per slot — mirrors decision
    # 11's own "structural cost paid regardless of visibility" precedent
    # for the plot objects themselves, one layer up. Deliberately two
    # separate builder methods, not one parameterized by kind: raster and
    # scatter genuinely have different fields (raster's min/max via
    # colormap_controls() vs. scatter's lack of them is the concrete
    # example that settled this), so a shared builder would need kind
    # branching internally anyway — clearer to just have two.
    #
    # Both are called in a loop over self._slots (not written as two
    # hardcoded per-slot calls) specifically so a third slot, whenever
    # that's supported, is a non-event here — build for N, ship for 2.

    def _raster_pickers(self, slot: "_PanelSlot", dark) -> dict:
        """A slot's raster axis and plot-time pickers (no color controls):
        shared by the panels' gear tabs and the grid's own tab."""
        ry_sel = Select(
            title="Raster Y axis", value=(slot.raster._y_dim or self._raster_y).name,
            options=[(k, v) for k, v in _RASTER_Y_OPTIONS],
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        rx_sel = Select(
            title="Raster X axis", value=(slot.raster._x_dim or self._raster_x).name,
            options=[(k, v) for k, v in _RASTER_X_OPTIONS],
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        rq_sel = Select(
            title="Raster quantity", value=(slot.raster._quantity or self._raster_qty).name,
            options=[(k, v) for k, v in _RASTER_QTY_OPTIONS],
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        # Averaging (HRS H1, 2026-10): how this slot's raster cells
        # combine the samples they cover.  Per slot, like the three
        # pickers above, and like them a plain picker read at Plot-press
        # time (buildPanelPayload) -- so one panel can show vector and
        # the other scalar amplitude of the same data, which is itself a
        # coherence check.  Only Amplitude and Phase depend on it.
        ra_sel = Select(
            title="Averaging", value=slot.raster.averaging,
            options=[("vector", "Vector"), ("scalar", "Scalar")],
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        # Baseline order (HRS H3/H4, 2026-10-07): how this slot's raster
        # lays out a Baseline axis.  Per slot, read at Plot-press time.
        rb_sel = Select(
            title="Baseline order", value=slot.raster.baseline_order,
            options=[("number", "By number"), ("length", "By length")],
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        # Baselines combined (HRS H4, 2026-10-07): what a cell does
        # with several baselines when Baseline is not a plot axis.  Per
        # slot, read at Plot-press time.
        #
        # "Vector (coherent)" (2026-11-18, pre-preview feedback): named
        # for what it is -- the samples of every baseline averaged
        # together by the Averaging rule.  That is a coherent sum only
        # with Vector averaging; with Scalar it is a plain mean of
        # amplitudes, so the choice is withdrawn while Averaging is
        # Scalar (_BCOMBINE_SCALAR_JS).  The data layer still accepts
        # the combination from Python (test_baseline_combine pins what
        # it computes); only the GUI stops offering it.
        _rm_opts = list(_BCOMBINE_OPTIONS)
        if slot.raster.averaging == "scalar" and slot.raster.baseline_combine != "coherent":
            _rm_opts = [o for o in _rm_opts if o[0] != "coherent"]
        rm_sel = Select(
            title="Baselines combined", value=slot.raster.baseline_combine,
            options=_rm_opts,
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        ra_sel.js_on_change("value", CustomJS(
            args={"rm_sel": rm_sel, "all_opts": [list(o) for o in _BCOMBINE_OPTIONS]},
            code=_BCOMBINE_SCALAR_JS))
        # Slope removal (HRS H2, 2026-10) for Phase RMS / Coherence:
        # take out the residual delay / rate before measuring scatter,
        # or leave it in to see it.  Same arrangement as ra_sel: per
        # slot, read at Plot-press time.  Other quantities ignore it.
        rd_sel = Select(
            title="Phase slope (RMS / Coherence)",
            value="remove" if slot.raster.detrend else "keep",
            options=[("remove", "Remove"), ("keep", "Keep")],
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        # Statistic windows (HRS H2 slice 2, 2026-10) for Phase RMS /
        # Coherence: what each cell's scatter is taken within.  Same
        # arrangement again: per slot, read at Plot-press time.  A fixed
        # list rather than free text so nothing needs validating in the
        # browser; the constructor takes any number of seconds /
        # channels, and such a value is added to the list so the Select
        # can show it.
        rt_sel = Select(
            title="Time window (RMS / Coherence / Diff)",
            value=_window_value(slot.raster.stat_time_window),
            options=_window_options(_STAT_TIME_WINDOW_OPTIONS,
                                    slot.raster.stat_time_window, "s"),
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        rc_sel = Select(
            title="Channel window (RMS / Coherence)",
            value=_window_value(slot.raster.stat_chan_window),
            options=_window_options(_STAT_CHAN_WINDOW_OPTIONS,
                                    slot.raster.stat_chan_window, "ch"),
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        # Which correlation this raster shows (2026-10-18): the first
        # ticked one (as before), the parallel hands averaged, or any
        # product of the data.  Per slot, read at Plot-press time.
        _corrs = _data_correlations(self._meta)
        from .data.reader import parallel_label as _parallel_label
        _rk_opts = [("auto", "First ticked"),
                    ("parallel", f"Parallel hands {_parallel_label(_corrs)}")]
        _rk_opts += [(c, c) for c in _corrs]
        _rk_val = getattr(slot.raster, "_corr_choice", "auto")
        if _rk_val not in [v for v, _ in _rk_opts]:
            _rk_opts.append((_rk_val, _rk_val))
        rk_sel = Select(
            title="Correlation shown", value=_rk_val, options=_rk_opts,
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        # Help in the status area while the pointer is over a control
        # (2026-10-06), the same mechanism the sidebar's inputs use.
        # The wrapped forms go in the layout; the Selects themselves
        # stay in the widgets dict below (they are what the Plot code
        # reads and the theme restyles).
        rk_box = self._hover(rk_sel, "rcorr")
        ra_box = self._hover(ra_sel, "averaging")
        rb_box = self._hover(rb_sel, "border")
        rm_box = self._hover(rm_sel, "bcombine")
        rd_box = self._hover(rd_sel, "detrend")
        rt_box = self._custom_window(rt_sel, "twin", "s", "Time window", "vp-twin")
        rc_box = self._custom_window(rc_sel, "cwin", "ch", "Channel window", "vp-cwin")

        # Per-slot Y/X conflict indicator — an inline Div scoped to this
        # panel, not the shared self._notify_div the old single global
        # raster section used. A shared message can't say which tab it's
        # about now that both tabs can be open with independent raster
        # configs at once (flagged explicitly when this design was
        # discussed, not an oversight).
        conflict_div = Div(
            text="", width=_SIDEBAR_WIDTH,
            styles={"color": "#f38ba8", "font-size": "12px"},
        )
        # Both axis rules, shown as soon as a choice breaks one (the
        # antenna pairing added 2026-10-18: it used to reach the backend,
        # remote kernel included, and come back as a traceback).
        conflict_js = CustomJS(
            args={"ry_sel": ry_sel, "rx_sel": rx_sel,
                  "conflict_div": conflict_div},
            code=_RASTER_AXES_RULE_JS + """
const m = rasterAxesProblem(ry_sel.value, rx_sel.value);
conflict_div.text = m ? '⚠ ' + m : '';
""",
        )
        ry_sel.js_on_change("value", conflict_js)
        rx_sel.js_on_change("value", conflict_js)

        return dict(ry_sel=ry_sel, rx_sel=rx_sel, rq_sel=rq_sel, ra_sel=ra_sel, rb_sel=rb_sel, rm_sel=rm_sel, rd_sel=rd_sel, rt_sel=rt_sel, rc_sel=rc_sel, rk_sel=rk_sel, rk_box=rk_box, ra_box=ra_box, rb_box=rb_box, rm_box=rm_box, rd_box=rd_box, rt_box=rt_box, rc_box=rc_box, conflict_div=conflict_div)

    def _build_raster_config_panel(self, slot: "_PanelSlot", dark) -> tuple:
        """Build one slot's raster config panel: Y/X/quantity + colormap.

        Wired to ``slot.raster`` — that slot's own, already-constructed
        ``VisibilityRaster`` object — via ``colormap_controls()``, so
        scaling/min/max controls are genuinely independent per slot, not
        shared. The Y/X/quantity ``Select`` widgets are plain pickers with
        no live wiring of their own; they're read at Plot-press time by
        ``_handle_plot()``'s rewrite (piece 3, not yet built), same as the
        old global controls were.

        Returns
        -------
        panel : Bokeh column
        widgets : dict
            ``y_sel``, ``x_sel``, ``q_sel``, ``conflict_div``,
            ``cmap_widgets``, ``cmap_figs``, ``cmap_icons`` — stored by
            the caller in ``self._panel_axis_widgets[slot.id]["raster"]``.
        """
        _pk = self._raster_pickers(slot, dark)
        (ry_sel, rx_sel, rq_sel, ra_sel, rb_sel, rm_sel, rd_sel, rt_sel, rc_sel, rk_sel, rk_box, ra_box, rb_box, rm_box, rd_box, rt_box, rc_box, conflict_div) = (
            _pk["ry_sel"], _pk["rx_sel"], _pk["rq_sel"], _pk["ra_sel"], _pk["rb_sel"], _pk["rm_sel"], _pk["rd_sel"], _pk["rt_sel"], _pk["rc_sel"], _pk["rk_sel"], _pk["rk_box"], _pk["ra_box"], _pk["rb_box"], _pk["rm_box"], _pk["rd_box"], _pk["rt_box"], _pk["rc_box"], _pk["conflict_div"])

        raster_cmap  = slot.raster.colormap_controls()
        # Its color controls by name (gridplot G3: a drill-down shows the
        # grid panel's color scaling in them): see colormap_controls()'s
        # layout -- scaling, equation, (alpha, gamma), histogram, (reset,
        # min, max).
        try:
            _cmk = raster_cmap.children
            cmap_parts = {"cm_scale": _cmk[0], "cm_alpha": _cmk[2].children[0],
                          "cm_gamma": _cmk[2].children[1],
                          "cm_min": _cmk[4].children[1], "cm_max": _cmk[4].children[2]}
        except (AttributeError, IndexError):
            cmap_parts = {}
        cmap_widgets, cmap_figs, cmap_icons, _no_tables = self._style_cmap_column(raster_cmap, dark)

        # What the permanent info block (left panel) shows for this
        # slot's raster: chosen here, applied client-side.  Built with
        # everything else at construction -- there is no second chance
        # without a Bokeh server.  Its widgets join cmap_widgets so the
        # dark/light toggle reaches them like every other tab widget.
        info_sel = build_info_selectors("raster", width=_SIDEBAR_WIDTH,
                                        stylesheets=[dark],
                                        icon_stylesheets=[dark, self._icon_btn_css])
        cmap_widgets = list(cmap_widgets) + info_sel.widgets()

        # Time gaps (pre-preview feedback, debug-0003): a Time axis drawn to
        # scale, or with its gaps closed (raster_grid.TimeAxis).  Per panel,
        # read at Plot; a panel's own control, not the grid tab's.
        tg_sel = Select(
            title="Time gaps", value=getattr(slot.raster, "time_gaps", "shown"),
            options=[("shown", "Shown (time to scale)"), ("closed", "Closed")],
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        tg_box = self._hover(tg_sel, "tgaps")
        # Frequency gaps (#36 part 3): the gaps between spectral windows
        # on a Frequency axis; shown while X or Y is Channel (drawn in Hz
        # when the windows differ, data.reader.to_channel_index).
        fg_sel = Select(
            title="Frequency gaps", value=getattr(slot.raster, "freq_gaps", "shown"),
            options=[("shown", "Shown (frequency to scale)"), ("closed", "Closed")],
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        fg_box = self._hover(fg_sel, "fgaps")
        _fq = ("FREQUENCY", "CHANNEL")
        fg_box.visible = (rx_sel.value in _fq or ry_sel.value in _fq)
        _fg_js = CustomJS(
            args={"box": fg_box, "rx": rx_sel, "ry": ry_sel},
            code="const f = ['FREQUENCY', 'CHANNEL'];"
                 "box.visible = f.includes(rx.value) || f.includes(ry.value);")
        rx_sel.js_on_change("value", _fg_js)
        ry_sel.js_on_change("value", _fg_js)

        panel = column(
            Div(text="<span style='color:#89b4fa;font-weight:bold'>"
                     "── Raster ──</span>", width=_SIDEBAR_WIDTH),
            self._hover(column(ry_sel, rx_sel, width=_SIDEBAR_WIDTH),
                        "r_axes"),
            self._hover(rq_sel, "r_qty"),
            rk_box, ra_box, rm_box, rb_box, tg_box, fg_box, rd_box, rt_box, rc_box,
            conflict_div,
            self._hover(raster_cmap, "scaling"),
            self._hover(info_sel.column, "info"),
        )
        widgets = {
            "y_sel": ry_sel, "x_sel": rx_sel, "q_sel": rq_sel,
            "avg_sel": ra_sel, "detrend_sel": rd_sel,
            "twin_sel": rt_sel, "cwin_sel": rc_sel,
            "border_sel": rb_sel, "bcombine_sel": rm_sel, "tgaps_sel": tg_sel,
            "fgaps_sel": fg_sel,
            "corr_sel": rk_sel,
            "info_selectors": info_sel,
            "conflict_div": conflict_div, "cmap_widgets": cmap_widgets,
            "cmap_parts": cmap_parts,
            "cmap_figs": cmap_figs, "cmap_icons": cmap_icons,
            # Always empty for raster -- no colorize-by-axis checklist
            # exists here -- but present so the generic "flatten
            # cmap_tables across both kinds" loop below never needs a
            # kind-specific branch for this key.
            "cmap_tables": [],
        }
        return panel, widgets

    def _scatter_pickers(self, slot: "_PanelSlot", dark) -> dict:
        """A slot's scatter axis and plot-time pickers (no color or
        colorize controls): shared by the gear tabs and the grid's tab."""
        sx_sel = Select(
            title="Scatter X axis", value=(slot.scatter._x_dim or self._scatter_x).name,
            options=[(k, v) for k, v in _SCATTER_X_OPTIONS],
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        # The panel's own Y (two scatters can differ: Spectrum / Time
        # series presets, HRS H6 slice 2).
        _sy0 = (slot.scatter.layers[0].y_axis.name
                if slot.scatter.layers else self._scatter_y.name)
        sy_sel = Select(
            title="Scatter Y axis", value=_sy0,
            options=[(k, v) for k, v in _SCATTER_Y_OPTIONS],
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        # Phase RMS / Coherence settings for THIS scatter (HRS H2 slice
        # 4, 2026-10): the same three controls the raster gear tab has,
        # same arrangement -- per slot, read at Plot-press time.  A
        # scatter that has not been given its own value shows the
        # plotter's (the constructor's), which is what it is using.
        _sc = slot.scatter
        _s_det = self._detrend if _sc._detrend is None else _sc._detrend
        _s_tw  = (self._stat_time_window if _sc._stat_time_window is None
                  else _sc._stat_time_window)
        _s_cw  = (self._stat_chan_window if _sc._stat_chan_window is None
                  else _sc._stat_chan_window)
        sd_sel = Select(
            title="Phase slope (RMS / Coherence)",
            value="remove" if _s_det else "keep",
            options=[("remove", "Remove"), ("keep", "Keep")],
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        st_sel = Select(
            title="Time window (RMS / Coherence)",
            value=_window_value(_s_tw),
            options=_window_options(_STAT_TIME_WINDOW_OPTIONS, _s_tw, "s"),
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        sc_sel = Select(
            title="Channel window (RMS / Coherence)",
            value=_window_value(_s_cw),
            options=_window_options(_STAT_CHAN_WINDOW_OPTIONS, _s_cw, "ch"),
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        sd_box = self._hover(sd_sel, "detrend")
        st_box = self._custom_window(st_sel, "s_twin", "s", "Time window", "vp-twin")
        sc_box = self._custom_window(sc_sel, "s_cwin", "ch", "Channel window", "vp-cwin")
        # Averaging of THIS scatter (HRS H6, 2026-10-09): over time, over
        # channels, vector or scalar.  Same per-slot arrangement.
        _s_at = self._scatter_avg_time if _sc._avg_time is None else _sc._avg_time
        _s_ac = self._scatter_avg_chan if _sc._avg_chan is None else _sc._avg_chan
        _s_am = self._averaging if _sc._averaging is None else _sc._averaging
        sat_sel = Select(
            title="Average over time",
            value=_window_value(_s_at),
            options=_window_options(_SCATTER_AVG_TIME_OPTIONS, _s_at, "s"),
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        sac_sel = Select(
            title="Average over channels",
            value=_window_value(_s_ac),
            options=_window_options(_SCATTER_AVG_CHAN_OPTIONS, _s_ac, "ch"),
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        sam_sel = Select(
            title="Averaging",
            value=_s_am,
            options=[("vector", "Vector"), ("scalar", "Scalar")],
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        savg_box = self._hover(column(sat_sel, sac_sel, sam_sel, width=_SIDEBAR_WIDTH), "s_avg")

        return dict(sx_sel=sx_sel, sy_sel=sy_sel, sd_sel=sd_sel, st_sel=st_sel, sc_sel=sc_sel, sd_box=sd_box, st_box=st_box, sc_box=sc_box, sat_sel=sat_sel, sac_sel=sac_sel, sam_sel=sam_sel, savg_box=savg_box)

    def _build_scatter_config_panel(self, slot: "_PanelSlot", dark) -> tuple:
        """Build one slot's scatter config panel: X/Y + per-layer controls.

        Same reasoning as ``_build_raster_config_panel`` above — see that
        docstring. No Y/X conflict check here: scatter's X and Y axes
        aren't drawn from the same shared vocabulary the way raster's are,
        so the same-value conflict this class checks for raster doesn't
        apply.

        Part 4 (colorize-by-axis UI wiring): every layer's scaling AND
        colorize controls are built up front — ``build for N, ship for
        2`` applied one level down, same precedent already established
        for the two per-slot config panels themselves (see this
        method's own history). A ``layer_select`` picks which single
        layer's combined column is visible; switching it is purely
        client-side (a ``CustomJS`` toggling ``.visible`` on each
        pre-built column, mirroring the Raster/Scatter ``kind_switch``
        pattern below), never a comm round trip — the controls
        themselves already send their own backend messages the moment
        the user touches them, independent of which one happens to be
        on screen.

        Mutual exclusivity (design doc Sec 4.3) between a layer's
        scaling controls and its colorize controls is wired here, not
        inside ``colorize_controls()``: that method manages its own
        axis-picker/checklist visibility, but has no reference to the
        sibling ``colormap_controls()`` column it needs to hide. Found
        by class (``RadioButtonGroup``) among ``_style_cmap_column``'s
        already-flattened widget list — ``colorize_controls()`` does
        return a handles dict now (Part 5, 2026-09: ``doPlot()`` needs
        direct references to its ``mode_group``/``axis_select``/
        ``checklists`` to read their staged values from), but this
        mutual-exclusivity lookup predates that and stays as it was —
        a ``RadioButtonGroup`` only ever appears in this tree as that
        method's own mode switch, so the by-class lookup is no less
        precise than threading the same reference through a second
        path would be.

        Returns
        -------
        panel : Bokeh column
        widgets : dict
            ``x_sel``, ``y_sel``, ``layer_select`` (``None`` for a
            single-layer scatter), ``layer_columns``, ``cmap_widgets``,
            ``cmap_figs``, ``cmap_icons`` — the last three flattened
            across every layer, not just the visible one, so the dark/
            light toggle recolors all of them regardless of which is
            currently shown. Also ``colorize_handles`` (Part 5, 2026-09)
            — one entry per layer, each ``colorize_controls()``'s own
            returned handles dict, for ``doPlot()``'s payload-building
            JS to read staged colorize state from. Stored by the caller
            in ``self._panel_axis_widgets[slot.id]["scatter"]``.
        """
        _pk = self._scatter_pickers(slot, dark)
        (sx_sel, sy_sel, sd_sel, st_sel, sc_sel, sd_box, st_box, sc_box, sat_sel, sac_sel, sam_sel, savg_box) = (
            _pk["sx_sel"], _pk["sy_sel"], _pk["sd_sel"], _pk["st_sel"], _pk["sc_sel"], _pk["sd_box"], _pk["st_box"], _pk["sc_box"], _pk["sat_sel"], _pk["sac_sel"], _pk["sam_sel"], _pk["savg_box"])

        layers = slot.scatter.layers
        cmap_widgets: list = []
        cmap_figs:    list = []
        cmap_icons:   list = []
        cmap_tables:  list = []
        layer_columns: list = []
        colorize_handles: list = []
        for i, lyr in enumerate(layers):
            scatter_cmap = slot.scatter.colormap_controls(layer_index=i)
            colorize_col, colorize_handles_i = slot.scatter.colorize_controls(layer_index=i)
            colorize_handles.append(colorize_handles_i)
            combined = column(scatter_cmap, colorize_col, width=_SIDEBAR_WIDTH)
            widgets_i, figs_i, icons_i, tables_i = self._style_cmap_column(combined, dark)
            cmap_widgets += widgets_i
            cmap_figs    += figs_i
            cmap_icons   += icons_i
            cmap_tables  += tables_i

            mode_groups = [w for w in widgets_i if isinstance(w, RadioButtonGroup)]
            if mode_groups:
                mode_groups[0].js_on_change("active", CustomJS(
                    args={"scatter_cmap": scatter_cmap},
                    code="scatter_cmap.visible = (cb_obj.active !== 1);",
                ))
            scatter_cmap.visible = (lyr.coloring != "categorical")

            combined.visible = (i == 0)
            layer_columns.append(combined)

        layer_select = None
        extra_children: list = list(layer_columns)
        if len(layers) > 1:
            layer_select = Select(
                title="Layer", value="0",
                options=[(str(i), lyr.label) for i, lyr in enumerate(layers)],
                width=_SIDEBAR_WIDTH, stylesheets=[dark],
            )
            layer_select.js_on_change("value", CustomJS(
                args={"cols": layer_columns},
                code="""
const idx = parseInt(cb_obj.value, 10);
for (let i = 0; i < cols.length; i++) {
    cols[i].visible = (i === idx);
}
""",
            ))
            extra_children = [layer_select] + layer_columns

        # See the raster panel's identical block.
        info_sel = build_info_selectors("scatter", width=_SIDEBAR_WIDTH,
                                        stylesheets=[dark],
                                        icon_stylesheets=[dark, self._icon_btn_css])
        cmap_widgets += info_sel.widgets()

        # Time gaps (#36): with X = Time, shown or closed, as on a raster.
        stg_sel = Select(
            title="Time gaps", value=getattr(slot.scatter, "time_gaps", "shown"),
            options=[("shown", "Shown"), ("closed", "Closed")],
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        stg_box = self._hover(stg_sel, "s_tgaps")
        stg_box.visible = (sx_sel.value == "TIME")
        sx_sel.js_on_change("value", CustomJS(
            args={"box": stg_box},
            code="box.visible = (cb_obj.value === 'TIME');"))
        # Frequency gaps (#36 part 3): with X = Frequency.
        sfg_sel = Select(
            title="Frequency gaps", value=getattr(slot.scatter, "freq_gaps", "shown"),
            options=[("shown", "Shown"), ("closed", "Closed")],
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        sfg_box = self._hover(sfg_sel, "s_fgaps")
        sfg_box.visible = (sx_sel.value == "FREQUENCY")
        sx_sel.js_on_change("value", CustomJS(
            args={"box": sfg_box},
            code="box.visible = (cb_obj.value === 'FREQUENCY');"))
        # Mirror points (uvcoverage slice 2): with U and V on both axes.
        smir_cb = Checkbox(label="Mirror points (\u2212u, \u2212v)",
                           active=bool(slot.scatter.uv_mirror),
                           stylesheets=[dark], width=_SIDEBAR_WIDTH)
        smir_box = self._hover(smir_cb, "s_mirror")
        _uvs = sorted(a.name for a in UV_PLANE_AXES)
        smir_box.visible = (sx_sel.value in _uvs and sy_sel.value in _uvs)
        _smir_js = CustomJS(
            args={"box": smir_box, "sx": sx_sel, "sy": sy_sel, "uv": _uvs},
            code="box.visible = uv.includes(sx.value) && uv.includes(sy.value);")
        sx_sel.js_on_change("value", _smir_js)
        sy_sel.js_on_change("value", _smir_js)

        panel = column(
            Div(text="<span style='color:#89b4fa;font-weight:bold'>"
                     "── Scatter ──</span>", width=_SIDEBAR_WIDTH),
            self._hover(sx_sel, "s_x"), stg_box, sfg_box, self._hover(sy_sel, "s_y"),
            smir_box, savg_box,
            sd_box, st_box, sc_box,
            self._hover(column(*extra_children, width=_SIDEBAR_WIDTH),
                        "colorize"),
            self._hover(info_sel.column, "info"),
        )
        widgets = {
            "x_sel": sx_sel, "y_sel": sy_sel,
            "detrend_sel": sd_sel, "twin_sel": st_sel, "cwin_sel": sc_sel,
            "avg_time_sel": sat_sel, "avg_chan_sel": sac_sel, "avg_mode_sel": sam_sel,
            "tgaps_sel": stg_sel, "fgaps_sel": sfg_sel, "mirror_cb": smir_cb,
            "mirror_box": smir_box,
            "info_selectors": info_sel,
            "layer_select": layer_select, "layer_columns": layer_columns,
            "cmap_widgets": cmap_widgets,
            "cmap_figs": cmap_figs, "cmap_icons": cmap_icons,
            # Part 5, 2026-09: colorize_controls()'s per-axis checklist
            # DataTables, flattened across every layer -- kept separate
            # from cmap_widgets (see _style_cmap_column's docstring for
            # why DataTable can't use the same generic stylesheet-swap
            # the rest of that list gets).
            "cmap_tables": cmap_tables,
            # One entry per layer, same order as `layers`/`layer_columns`
            # -- each is colorize_controls()'s own returned handles dict
            # ({"mode_group", "axis_select", "priority_select",
            # "checklists"}). doPlot()'s
            # payload-building JS (Part 5) reads these to stage each
            # layer's colorize state into the same per-panel payload it
            # already builds from x_sel/y_sel -- see colorize_controls()'s
            # own docstring for why this is staged, not live.
            "colorize_handles": colorize_handles,
        }
        return panel, widgets

    def _build_sidebar(self):
        """Build sidebar column + collapse toggle button.

        Returns
        -------
        sidebar_col : Bokeh column
            The full sidebar, collapsible via ``visible`` toggle.
        toggle_btn : Button
            The ⟨ / ⟩ toggle button — placed in the toolbar row by
            ``_build_toolbar`` so it is always visible.
        """
        meta = self._meta
        dark = self._dark()
        # Shared by every Prev/Next icon button (Field and SPW) — see
        # _ICON_BTN_CSS's own comment for why this is a second,
        # untouched stylesheet slot rather than folded into `dark`.
        self._icon_btn_css = InlineStyleSheet(css=_ICON_BTN_CSS)

        # ---- Source path -------------------------------------------------- #
        path_div = Div(
            text=(
                f"<b style='color:#cdd6f4'>Source:</b> "
                f"<span style='font-family:monospace;font-size:11px;"
                f"color:#a6e3a1'>"
                f"{os.path.basename(self._source_path)}</span>"
            ),
            width=_SIDEBAR_WIDTH,
        )
        self._path_div = path_div

        # Section headings are collected so the theme restyle can reach
        # them.  They previously hardcoded color:#cdd6f4 inline at
        # construction with nothing to ever change it -- the same defect
        # the restyle body's own comments describe -- so they stayed
        # dark-blue on a light sidebar and read as disabled.
        self._section_divs = []

        def _section(text, width=_SIDEBAR_WIDTH, margin=None):
            kwargs = dict(text=f"<span style='color:{_SECTION_DARK};"
                               f"font-weight:bold'>{text}</span>",
                          width=width)
            if margin is not None:
                kwargs["margin"] = margin
            d = Div(**kwargs)
            d.tags = ["section-label", text]
            self._section_divs.append(d)
            return d

        # ---- Data column -------------------------------------------------- #
        col_options = list(meta.data_columns) or ["DATA"]
        self._col_select = Select(
            title       = "Data column",
            value       = self._datacolumn if self._datacolumn in col_options
                          else col_options[0],
            options     = col_options,
            width       = _SIDEBAR_WIDTH,
            stylesheets = [dark],
        )

        # ---- Field --------------------------------------------------------- #
        # Include an "All fields" sentinel so the widget can represent the
        # initial state (field_names=None) without auto-selecting a specific field.
        #
        # No title= on the Select itself, unlike every other Select in
        # this sidebar (col_select, the per-slot axis pickers, …) —
        # field_select uses an external _section("Field") label instead,
        # matching SPW's own heading-above-control shape. This isn't
        # just cosmetic: a Select's title renders as extra height
        # *inside* the widget, above its input, which the row below
        # measures as part of field_select's total height. The first
        # cut tried compensating for that with row(align="end") and
        # got the buttons wrong anyway — bottom-aligning against a
        # child whose true "control" (the input) doesn't sit at that
        # measured bottom edge either, just closer to it than the top.
        # Removing the title from the widget entirely removes the
        # mismatch instead of trying to compensate for it.
        field_options = [("", "All fields")] + [(f.name, f.name) for f in meta.fields]
        current_field = _parse_field_string(self._field_str, meta) or ""
        # Several fields from field= (2026-10-18): one extra entry holding
        # them, value comma-joined (Field ◀ ▶ skips it: see
        # _iterate_js, which steps only through values without a comma).
        try:
            _many = _parse_field_names(self._field_str, meta) or []
        except SelectionTextError:
            _many = []
        if len(_many) > 1:
            current_field = ",".join(_many)
            field_options.append((current_field, f"{len(_many)} fields: " + ", ".join(_many)))
        self._field_select = Select(
            value       = current_field if current_field in [v for v, _ in field_options]
                          else "",
            options     = field_options,
            width       = _IterButtons.LABEL_WIDTH,
            margin      = (0, 0, 0, 0),
            stylesheets = [dark],
        )
        # Prev/Next live beside the widget they step, not in the toolbar
        # (I-1 originally shipped a single toolbar "Animate: <axis>"
        # selector; reworked here per live-MS testing feedback — see
        # the implementation plan's Phase 2.5 design note). Built by
        # _IterButtons -- see that class's docstring for the three
        # rounds of sizing/theming/alignment/spacing feedback it exists
        # to not repeat -- and wired in _build_toolbar() once
        # self._do_plot_js/_plot_js_args exist (same split every other
        # sidebar control the toolbar's shared doPlot() reaches into
        # already uses). vertical_nudge=2: empirical, a <select>'s own
        # box metrics center a couple of pixels differently than the
        # plain <div> SPW's heading uses (its own row needs none) --
        # see _IterButtons' vertical_nudge docstring for the caveat
        # about whether this transfers to a future EvTextInput-backed
        # axis unchanged.
        self._field_iter = _IterButtons(
            axis_label="field", control=self._field_select,
            count=len(meta.fields), dark=dark,
            icon_btn_css=self._icon_btn_css, tt=self._tt,
            vertical_nudge=2,
        )
        self._field_prev_btn = self._field_iter.prev_btn
        self._field_next_btn = self._field_iter.next_btn
        field_col = column(
            _section("Field"),
            self._field_iter.row,
            width=_SIDEBAR_WIDTH,
            # Bottom margin only, not all-around: zeroing every margin
            # inside the row (the select, the buttons, the row itself --
            # all handled by _IterButtons) fixed the horizontal button-
            # alignment defect; this is a different margin, on the
            # *column wrapping* that row, governing space to the *next*
            # sidebar section (SPW) -- left at 0 the first time this was
            # written, which crowded SPW directly against Field with no
            # gap at all. 10px matches the ~10px gap every other
            # adjacent pair of sidebar sections gets for free from
            # Bokeh's default (5,5,5,5) margin on ordinary un-wrapped
            # widgets like self._col_select.
            margin=(0, 0, 10, 0),
        )

        # ---- SPW ----------------------------------------------------------- #
        # ---- Spectral windows ---------------------------------------- #
        #
        # A DataTable rather than a MultiSelect: an ASDM-imported MS can
        # carry 30 windows with non-contiguous ids, and the id alone does
        # not say which is the science window.  The frequency span and
        # channel count do -- a 1-channel window at 7 GHz is a WVR at a
        # glance.  DataTable also gives scrolling and checkbox selection
        # natively, where a CheckboxGroup would need both hand-built.
        #
        # The identity is carried in the source as-is, NOT stringified.
        # It may be an int or a spectral-window name (see
        # _partition_spw_ident), and the old MultiSelect path stringified
        # it into a comma-joined value only for _parse_spw_string to take
        # it apart again -- a round trip through text that a name
        # containing a comma would have broken.
        # Both stylesheets are built HERE, in Python, and the restyle
        # callback only swaps which one is attached.  Constructing one in
        # JS needs `Bokeh.InlineStyleSheet`, which is not a constructor in
        # that namespace -- and the resulting TypeError aborted the rest
        # of the restyle body, so a single bad line stopped the theme
        # changing anywhere at all.
        self._table_css_dark  = InlineStyleSheet(css=_DARK_TABLE_CSS)
        self._table_css_light = InlineStyleSheet(css=_LIGHT_TABLE_CSS)
        self._sidebar_css     = dark

        spws = list(meta.spws)
        preselected = _parse_spw_string(self._spw_str, meta)
        self._spw_source = ColumnDataSource(data=dict(
            ident   = [s.spw_id for s in spws],
            # Numeric id shown with the name: window names are not
            # unique (EVLA repeats Subband:0..7 per baseband), so the
            # name alone can't tell two rows apart.
            name    = [(f"{s.spw_id}: {s.name}"
                        if s.name and isinstance(s.spw_id, int)
                        else (s.name or str(s.spw_id))) for s in spws],
            freq    = [f"{(s.centre_freq_hz - s.bandwidth_hz / 2) / 1e9:.2f}"
                       f"–{(s.centre_freq_hz + s.bandwidth_hz / 2) / 1e9:.2f}"
                       if s.bandwidth_hz else "" for s in spws],
            nchan   = [str(s.n_channels) if s.n_channels else "" for s in spws],
        ))
        self._spw_source.selected.indices = [
            i for i, s in enumerate(spws) if s.spw_id in preselected
        ]
        self._spw_table = DataTable(
            source          = self._spw_source,
            columns         = [
                TableColumn(field="name",  title="Spectral window", width=180,
                            # ▶ on the SPW being iterated (iteration_subset.py)
                            formatter=HTMLTemplateFormatter(template=(
                                _itsub.MARKER_TEMPLATE + "<%- value %>"))),
                TableColumn(field="freq",  title="GHz",             width=96),
                TableColumn(field="nchan", title="Ch",              width=44),
            ],
            selectable      = "checkbox",
            index_position  = None,
            width           = _SIDEBAR_WIDTH,
            # Explicit row height + a ~10-row cap.  The old cap
            # (min(n*26+30, 170) with Bokeh's default 25px rows) showed
            # only ~5-6 rows, and the dark-theme scrollbar is easy to
            # miss, so a 16-SPW MS looked like it listed only half its
            # windows (stakeholder report) even though all 16 were in
            # the source and plotted.  See _spw_overflow_note below.
            row_height      = _SPW_ROW_H,
            height          = (min(max(len(spws), 1), _SPW_MAX_ROWS) * _SPW_ROW_H
                               + _SPW_HDR_H),
            stylesheets     = [dark, self._table_css_dark],
            sizing_mode     = "fixed",
        )
        # Shown only when the table is actually clipped, so the user is
        # never left to infer "this is the whole list" from a table that
        # silently scrolls.
        self._spw_overflow_note = Div(
            text=(f"<i>{len(spws)} spectral windows &mdash; "
                  f"scroll the list to see all</i>"),
            visible=len(spws) > _SPW_MAX_ROWS,
            stylesheets=[dark],
            margin=(0, 0, 0, 5),
        )
        # No All/None buttons: DataTable's checkbox column puts a
        # select-all toggle in the header row, which does both jobs.  The
        # separate buttons duplicated it and were the one sidebar control
        # the theme restyle still did not reach -- removing them is a
        # better answer than styling a redundant widget.
        #
        # The distinction the buttons were meant to carry survives
        # regardless: "none selected" is a real state, not a synonym for
        # "all", because Plot refuses an empty selection (see the doPlot
        # guard).  Unchecking everything is a transient step on the way to
        # checking two, so the empty case is only reachable by pressing
        # Plot deliberately.
        #
        # Prev/Next: built by _IterButtons, same as Field's -- see that
        # class's docstring. axis_label="spectral window", not "SPW",
        # since it's what the disabled-state tooltip reads out in full
        # ("This dataset has only 1 spectral window — nothing to
        # iterate"); the heading itself stays the short "SPW" via
        # _section() below, unrelated to axis_label. No vertical_nudge:
        # a plain Div centers predictably against a Button at an
        # identical declared height, unlike a <select> (see Field's
        # vertical_nudge=2 and _IterButtons' docstring on why) --
        # this row was in fact the reference point used to diagnose
        # that Field's own row needed one at all.
        spw_heading = _section("SPW", width=_IterButtons.LABEL_WIDTH,
                               margin=(0, 0, 0, 0))
        self._spw_iter = _IterButtons(
            axis_label="spectral window", control=spw_heading,
            count=len(meta.spws), dark=dark,
            icon_btn_css=self._icon_btn_css, tt=self._tt,
        )
        self._spw_prev_btn = self._spw_iter.prev_btn
        self._spw_next_btn = self._spw_iter.next_btn
        self._spw_text = self._tick_text_input("id, name, a~b, !id", dark)
        self._spw_select = column(
            # Heading row and table inside ONE hover region (2026-10-06):
            # with only the table wrapped, the help did not show over
            # the "SPW" label and its buttons.  The text box below stays
            # outside -- it has its own hint.
            self._hover(column(self._spw_iter.row, self._spw_table,
                               width=_SIDEBAR_WIDTH, margin=(0, 0, 0, 0)),
                        "spw"),
            self._spw_text,
            self._spw_overflow_note,
            width=_SIDEBAR_WIDTH,
            # Same 10px-bottom-only fix as field_col, same reason: this
            # wrapper's all-zero margin fixed the row's internal
            # horizontal alignment but also zeroed the gap to whatever
            # sidebar section comes next (Correlation) — restored here
            # rather than left crowded the same way Field/SPW was.
            margin=(0, 0, 10, 0),
        )

        # ---- Correlations -------------------------------------------------- #
        all_corrs = (list(meta.spws[0].polarizations)
                     if meta.spws else ["XX", "YY"])
        sel_corrs = _parse_correlation_string(self._corr_str, meta)
        # Autocorrelations (2026-10-11): cross only by default.
        self._autocorr_rbg = RadioButtonGroup(
            labels=["Exclude", "Include", "Only"],
            active=["exclude", "include", "only"].index(self._autocorr),
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        self._corr_cbg = CheckboxGroup(
            labels      = all_corrs,
            active      = [i for i, c in enumerate(all_corrs) if c in sel_corrs],
            width       = _SIDEBAR_WIDTH,
            stylesheets = [dark],
        )
        corr_label = _section("Correlation")

        # ---- Stub inputs for unwired selections ---------------------------- #
        # ---- Context-sensitive hint text from MS metadata ------------------- #
        import datetime
        def _mjd_to_iso(t_s: float) -> str:
            # The backends' times are UNIX seconds (xarray-ms / MSv4,
            # scale UTC), not MJD seconds: counted from 1858 they read
            # as 1901 (fixed 2026-10-11, HRS A0).
            try:
                dt = datetime.datetime(1970, 1, 1) + datetime.timedelta(seconds=t_s)
                return dt.strftime("%Y/%m/%d/%H:%M:%S")
            except Exception:
                return str(t_s)

        # The scan NUMBERS (ScanInfo.name); scan_id is only a position,
        # and listing it here offered 0, 1, 2 ... (fixed 2026-10-11).
        def _scan_no(sc):
            try:
                return int(str(sc.name))
            except (TypeError, ValueError):
                return sc.scan_id
        scan_ids = sorted({_scan_no(s) for s in meta.scans})
        ant_names = sorted({a.name for a in meta.antennas})
        t0, t1 = meta.time_range

        field_names_str  = ", ".join(f.name for f in meta.fields)
        spw_ids_str      = ", ".join(str(s.spw_id) for s in meta.spws)
        corr_str         = ", ".join(meta.spws[0].polarizations) if meta.spws else "XX, YY"

        scan_hint    = (
            f"<b>Scan</b> \u2014 scan numbers, applied by Plot  "
            f"| Scans: {', '.join(str(s) for s in scan_ids[:8])}"
            + (f" \u2026 {scan_ids[-1]} ({len(scan_ids)} total)" if len(scan_ids) > 8 else "")
            + "  | e.g. <tt>1,3,7</tt>  or  <tt>1~7</tt>  or  <tt>&gt;30</tt>  "
              "or  <tt>!5</tt> (all but 5)  | Empty: all scans  "
              "| \u25c0 \u25b6 step through the scans the box selects (of the field shown), "
              "one plot each; typing in the box or Plot ends it"
        )
        ant_hint     = (
            f"<b>Antenna / Baseline</b> — tick rows to select  "
            f"| {len(ant_names)} antennas, {len(meta.baselines)} baselines  "
            "| Antennas ticked: their baselines to every other antenna  "
            "| Baselines ticked: exactly those (overrides antennas)  "
            "| Nothing ticked: all  "
            "| ◀ ▶ step one at a time; Baseline ◀ ▶ stays within the "
            "ticked antennas  "
            "| Text box: type e.g. <tt>DA41,DA43~DA46</tt>, <tt>!DA42</tt> "
            "or <tt>DA41&amp;DV01</tt> and press Enter to set the ticks"
        )
        _day = _mjd_to_iso(t0)[:10]
        time_hint    = (
            f"<b>Time range</b> \u2014 UTC, applied by Plot  "
            f"| Data: {_mjd_to_iso(t0)} \u2013 {_mjd_to_iso(t1)}  "
            f"| e.g. <tt>{_mjd_to_iso(t0)[11:]}~{_mjd_to_iso(t1)[11:]}</tt> "
            f"(times of day, the day of the data)  "
            f"or  <tt>{_day}/{_mjd_to_iso(t0)[11:]}~{_day}/{_mjd_to_iso(t1)[11:]}</tt>  "
            "| <tt>&gt;08:00</tt>  <tt>&lt;08:30</tt>  <tt>08:00:00+00:10:00</tt> (start and length)  "
            "<tt>1/00:10:00</tt> (day/time, as the time axis labels data that cross midnight)  "
            "| One time alone: the integration around it  | Empty: all times"
        )
        uvrange_hint = (
            "<b>UV range</b> \u2014 baseline length (projected), applied by Plot  "
            "| e.g. <tt>0~50klambda</tt>  <tt>100~300m</tt>  <tt>&gt;200m</tt>  "
            "<tt>&lt;1.5km</tt>; several with commas  "
            "| Units: m, km, lambda, klambda, Mlambda (kl, Ml); metres if none  "
            "| Wavelengths at each spectral window's centre frequency  "
            "| Whole rows (a baseline at one time) are in or out  | Empty: all"
        )
        field_hint   = (
            f"<b>Field</b> — name or index  "
            f"| Fields: {field_names_str}  "
            "| e.g. <tt>TW Hya</tt>  or  <tt>0,2</tt>  or leave blank for all"
        )
        spw_hint     = (
            f"<b>SPW</b> — spectral window index (multi-select)  "
            f"| SPWs: {spw_ids_str}  "
            "| Select one or more; leave all unselected for all SPWs"
        )
        corr_hint    = (
            f"<b>Correlation</b> — tick to include  "
            f"| Available: {corr_str}  "
            "| Untick to exclude a polarisation from the display"
        )

        # Populate the pre-built hint divs (created in _build_status_bar)
        self._hint_field.text   = field_hint
        self._hint_spw.text     = spw_hint
        self._hint_corr.text    = corr_hint
        self._hint_scan.text    = scan_hint
        self._hint_antenna.text = ant_hint
        self._hint_time.text    = time_hint
        self._hint_uvrange.text = uvrange_hint
        _a0 = ant_names[0] if ant_names else "NAME"
        _a1 = ant_names[-1] if len(ant_names) > 1 else _a0
        _tick_tail = ("  | Enter replaces the ticks and clears the box; "
                      "if any part matches nothing, nothing changes  "
                      "| then press Plot")
        self._hint_spw_text.text = (
            "<b>SPW from text</b> — id or name as the table shows it  "
            "| e.g. <tt>0,2</tt>  or  <tt>0~3</tt>  or  <tt>!1</tt> (all but 1)"
            + _tick_tail)
        self._hint_antenna_text.text = (
            "<b>Antennas from text</b> — name or number  "
            f"| e.g. <tt>{_a0}</tt>  or  <tt>{_a0}~{_a1}</tt>  or  <tt>0,3,5</tt>  "
            f"or  <tt>!{_a0}</tt> (all but; sets Both ends)"
            + _tick_tail)
        self._hint_baseline_text.text = (
            "<b>Baselines from text</b> — two antennas joined by &amp;, or the "
            "baseline's # "
            f"| e.g. <tt>{_a0}&amp;{_a1}</tt>  or  <tt>12</tt>  or  <tt>10~20</tt>  "
            "or  <tt>!3</tt> (all but 3)"
            + _tick_tail)

        def _focus_blur(widget, hint_div):
            """Wire MouseEnter→show hint (full width), MouseLeave→show
            status+notify row. Hints need the full status-bar width (some
            run long, e.g. the antenna-selection syntax hint), so both
            halves of the status row hide together rather than just
            _status_div — otherwise the red flag-notification half would
            keep showing alongside a hint, cramping it."""
            # A warning stays visible above the help (_SHOW_HINT_JS).
            args = {"hint": hint_div, "status_row": self._status_row,
                    "status_div": self._status_div, "notify_div": self._notify_div}
            show = CustomJS(args=args, code=_SHOW_HINT_JS)
            hide = CustomJS(args=args, code=_HIDE_HINT_JS)
            widget.js_on_event(MouseEnter, show)
            widget.js_on_event(MouseLeave, hide)

        def _stub_input(title, placeholder, hint_div):
            inp = EvTextInput(
                title       = title,
                value       = placeholder,
                width       = _SIDEBAR_WIDTH,
                stylesheets = [dark],
            )
            _focus_blur(inp, hint_div)
            return inp

        scan_inp    = _stub_input("",           self._scan_str,      self._hint_scan)
        # Scan iteration (pre-preview feedback #24, debug-0003): Prev / ✱ /
        # Next beside the heading, the box under it, and while a scan is
        # current a readout under that (scan_iteration.py).
        # Each scan's field comes from the reader's identity tables (the
        # metadata's scan list has no field); coordinates only, no data.
        try:
            _scans = self._reader.identity_tables(SelectionSpec()).scans
        except Exception:                                   # noqa: BLE001
            log.debug("scan fields unavailable", exc_info=True)
            _scans = meta.scans
        self._scan_tab = _scanit.scan_table(_scans)
        # The scans with data, for stepping (issue #37); refreshed with
        # the Antenna / Baseline tables' flags (_ROWS_REFRESH_JS, Plot).
        self._scan_tab["has"] = self._scans_with_data()
        scan_heading = _section("Scan", width=_IterButtons.LABEL_WIDTH, margin=(0, 0, 0, 0))
        self._scan_iter = _IterButtons(
            axis_label="scan", control=scan_heading,
            count=len(self._scan_tab["nos"]), dark=dark,
            icon_btn_css=self._icon_btn_css, tt=self._tt,
        )
        self._scan_note = Div(text="", visible=False, stylesheets=[dark],
                              margin=(0, 0, 0, 5), styles={"color": "#f9e2af"})
        # Checked when Return is pressed (2026-11-18), not only at Plot:
        # an error shows at once in the notify area (where it stays while
        # help is showing), and clears once the text is valid.
        # Also whenever the value changes -- leaving the box (a click
        # elsewhere, a scroll, Esc: help_text.LEAVE_FIELD_JS) commits it,
        # and is checked the same way.
        from .selection_text import SCAN_TEXT_JS
        _scan_check = CustomJS(
            args={"notify_div": self._notify_div, "scan_marker": _helptext.marker("vp-scan"),
                  "scan_note": self._scan_note,
                  "scans": [int(x) for x in scan_ids
                                                              if str(x).lstrip("-").isdigit()]},
            code=SCAN_TEXT_JS + """
// Typing in the box (or a grid drill-down writing it) ends scan stepping:
// the box is what the next Plot plots (scan_iteration.py).
if (window.__cvScanCur && window.__cvScanCur.scan != null) {
    window.__cvScanCur.scan = null;
    if (scan_note) { scan_note.text = ''; scan_note.visible = false; }
}
const r = cvParseScanText(cb_obj.value, scans);
if (!r.ok) {
    notify_div.text = '\u26a0 ' + r.error + scan_marker;
    notify_div.styles = Object.assign({}, notify_div.styles, {color: '#f38ba8'});
} else if ((notify_div.text || '').indexOf('\u26a0 Scan:') === 0) {
    notify_div.text = '';
}
""")
        scan_inp.js_on_event(ValueSubmit, _scan_check)
        scan_inp.js_on_change("value", _scan_check)
        time_inp    = _stub_input("Time range", self._timerange_str, self._hint_time)
        uv_inp      = _stub_input("UV range",   self._uvrange_str,   self._hint_uvrange)
        # Read by doPlot() (HRS A1): their text goes with every Plot.
        self._scan_inp, self._time_inp, self._uv_inp = scan_inp, time_inp, uv_inp

        # ---- Antenna and Baseline tables (2026-10, HRS H3) ---------------- #
        #
        # Two scrolling checkbox tables, built exactly like the SPW table
        # above (same DataTable options, same two stylesheets, same
        # heading-Div-plus-_IterButtons row), replacing the free-text
        # antenna box.  Why tables: a baseline could not be selected at
        # all before (the text box only took antenna names, selecting
        # every baseline of each), and the SPFLG-style per-baseline
        # waterfall needs exactly that; and a list to tick from needs no
        # syntax.  The constructor's antenna= string still works -- it
        # decides what is ticked initially.
        #
        # The selection rule (nothing ticked = all; ticked antennas =
        # their baselines against everyone; ticked baselines = exactly
        # those, overriding the antennas) and the table contents live in
        # antenna_baseline_select.py, which is testable without Bokeh.
        _ant_data = _abs.antenna_table_data(meta)
        _bl_has0, _ant_has0 = self._rows_with_data()
        _ant_data["has_data"] = (_ant_has0 if _ant_has0 is not None
                                 else [1] * len(_ant_data["name"]))
        _ab_init  = self._antenna_initial_state()
        self._antenna_source = ColumnDataSource(data=_ant_data)
        self._antenna_source.selected.indices = list(_ab_init["antenna_rows"])
        self._antenna_table = DataTable(
            source          = self._antenna_source,
            columns         = [
                TableColumn(field="name",  title="Antenna", width=180,
                            formatter=_NO_DATA_FORMATTER()),
                TableColumn(field="ident", title="#",       width=44),
            ],
            selectable      = "checkbox",
            index_position  = None,
            width           = _SIDEBAR_WIDTH,
            row_height      = _SPW_ROW_H,
            height          = (min(max(len(_ant_data["name"]), 1),
                                   _abs.ANTENNA_MAX_ROWS) * _SPW_ROW_H
                               + _SPW_HDR_H),
            stylesheets     = [dark, self._table_css_dark],
            sizing_mode     = "fixed",
        )
        antenna_heading = _section("Antenna", width=_IterButtons.LABEL_WIDTH,
                                   margin=(0, 0, 0, 0))
        self._antenna_iter = _IterButtons(
            axis_label="antenna", control=antenna_heading,
            count=len(meta.antennas), dark=dark,
            icon_btn_css=self._icon_btn_css, tt=self._tt,
        )
        self._antenna_prev_btn = self._antenna_iter.prev_btn
        self._antenna_next_btn = self._antenna_iter.next_btn
        # Always-visible reminder of the one rule that differs from the
        # SPW table (where an empty selection is refused).
        self._antenna_note = Div(
            text="<i>None ticked = all antennas</i>",
            stylesheets=[dark],
            margin=(0, 0, 0, 5),
        )
        # Which baselines the ticked antennas select (see the module
        # docstring of antenna_baseline_select for why this has to be a
        # choice): 0 = a ticked antenna at either end, 1 = at both ends.
        self._antenna_mode = RadioButtonGroup(
            labels=["Either end", "Both ends"],
            active=1 if _ab_init["both"] else 0,
            width=_SIDEBAR_WIDTH,
            stylesheets=[dark],
        )
        self._antenna_text = self._tick_text_input(
            "name, number, a~b, !name", dark)
        _focus_blur(self._antenna_text, self._hint_antenna_text)
        antenna_col = column(
            self._hover(column(self._antenna_iter.row, self._antenna_table,
                               width=_SIDEBAR_WIDTH, margin=(0, 0, 0, 0)),
                        "antenna"),
            self._antenna_text,
            self._hover(self._antenna_mode, "ant_mode"),
            self._antenna_note,
            width=_SIDEBAR_WIDTH,
            margin=(0, 0, 10, 0),
        )

        _bl_data = _abs.baseline_table_data(meta)
        _bl_has, _ant_has = self._rows_with_data()
        _bl_data["has_data"] = (_bl_has if _bl_has is not None
                                else [1] * len(_bl_data["name"]))
        self._baseline_source = ColumnDataSource(data=_bl_data)
        self._baseline_source.selected.indices = list(_ab_init["baseline_rows"])
        self._baseline_table = DataTable(
            source          = self._baseline_source,
            columns         = [
                # "#" is the number the Baseline axis of a raster (and
                # the cursor readout) shows for the row, so a baseline
                # spotted on a plot can be found here.
                TableColumn(field="name",  title="Baseline", width=180,
                            formatter=_NO_DATA_FORMATTER()),
                TableColumn(field="ident", title="#",        width=44),
            ],
            selectable      = "checkbox",
            index_position  = None,
            width           = _SIDEBAR_WIDTH,
            row_height      = _SPW_ROW_H,
            height          = (min(max(len(_bl_data["name"]), 1),
                                   _abs.BASELINE_MAX_ROWS) * _SPW_ROW_H
                               + _SPW_HDR_H),
            stylesheets     = [dark, self._table_css_dark],
            sizing_mode     = "fixed",
        )
        baseline_heading = _section("Baseline", width=_IterButtons.LABEL_WIDTH,
                                    margin=(0, 0, 0, 0))
        self._baseline_iter = _IterButtons(
            axis_label="baseline", control=baseline_heading,
            count=len(_bl_data["name"]), dark=dark,
            icon_btn_css=self._icon_btn_css, tt=self._tt,
        )
        self._baseline_prev_btn = self._baseline_iter.prev_btn
        self._baseline_next_btn = self._baseline_iter.next_btn
        self._baseline_note = Div(
            text=(f"<i>{len(_bl_data['name'])} baselines. None ticked = "
                  f"as the antennas say. Ticked baselines override the "
                  f"antennas.</i>"),
            stylesheets=[dark],
            margin=(0, 0, 0, 5),
            width=_SIDEBAR_WIDTH - 10,
        )
        self._baseline_text = self._tick_text_input(
            "A&B, number, a~b, !number", dark)
        _focus_blur(self._baseline_text, self._hint_baseline_text)
        baseline_col = column(
            self._hover(column(self._baseline_iter.row, self._baseline_table,
                               width=_SIDEBAR_WIDTH, margin=(0, 0, 0, 0)),
                        "antenna"),
            self._baseline_text,
            self._baseline_note,
            width=_SIDEBAR_WIDTH,
            margin=(0, 0, 10, 0),
            # Single-dish data have no baselines: nothing to list.
            visible=len(_bl_data["name"]) > 0,
        )

        # Wire focus/blur on the already-created select/checkbox widgets too
        # Field, SPW table and Correlation: wrapped with _hover() where
        # they are placed in the layout (2026-10-06).  _focus_blur on
        # them never fired -- stock widgets emit no MouseEnter.
        # The table, not the column wrapper: _focus_blur attaches
        # MouseEnter/MouseLeave, which a layout container does not
        # emit, and the hint would silently never appear.
        _focus_blur(self._spw_text,     self._hint_spw_text)

        # ---- Global raster/scatter axis sections removed (Group 3 piece
        # 2, added 2026-07-31). This sidebar section used to build
        # self._ry_select/_rx_select/_rq_select/_sx_select/_sy_select,
        # the old raster Y/X conflict check, and
        # self._raster_axis_section/_scatter_axis_section — all now dead
        # code since Chunk 1 (Group 3 piece 3) moved doPlot()/
        # _handle_plot() onto the per-slot config panels built in Group 3
        # piece 1 (_build_raster_config_panel()/_build_scatter_config_panel(),
        # called per slot further below). Confirmed dead via live test
        # before removal, not assumed: the global controls stopped having
        # any effect once Chunk 1 landed, while the gear-driven per-slot
        # panels correctly drove Plot ▶.

        # The panels' configuration (the gear) is no longer in the sidebar:
        # since issue #50 (2026-12-07) each panel's gear column sits beside
        # its plot, as in vispanel (_build_gear_column, built further below).

        # ---- Assemble sidebar column --------------------------------------- #
        # css_classes enables light-mode switching via a CSS class toggle
        # in the dark/light JS callback.
        #
        # No cursor/legend/colorbar here (see info_panel.py's module
        # docstring for why that was tried and reverted): each panel
        # keeps its own, under its own figure.
        # Pin layout (2026-10-10): presets keep the panels' arrangement.
        self._pin_layout_cb = CheckboxGroup(
            labels=["Pin layout"], active=[0] if self._pin_layout else [],
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        # Time labels (HRS A0, 2026-10-11): UTC or elapsed, on every
        # panel at once; a label change only, so it acts on the click.
        _tl_title = _section("Time labels")
        self._time_labels_rbg = RadioButtonGroup(
            labels=["UTC", "Elapsed"],
            active=0 if self._time_labels == "utc" else 1,
            width=_SIDEBAR_WIDTH, stylesheets=[dark],
        )
        self._time_labels_rbg.js_on_change("active", CustomJS(
            args={"ctrl": self._pipe["control"], "ids": self._ids,
                  "entries": [{"fig": pn.figure, "state": pn._state_source}
                              for pn in self._all_panels]},
            code=_TIME_LABELS_JS))
        _time_labels_col = column(_tl_title, self._time_labels_rbg,
                                  width=_SIDEBAR_WIDTH, margin=(0, 0, 0, 0))
        # "Save my defaults" (issue 6): the app's, the grid's and a panel's
        # settings as they are now, for the next visplot (_wire_save_prefs).
        self._save_prefs_btn = Button(label="Save my defaults\u2026", button_type="default",
                                      width=_SIDEBAR_WIDTH, stylesheets=[dark],
                                      margin=(8, 0, 4, 0))
        # Where to save (agreed 2026-11-30): opened by the button, with the
        # file this session's preferences came from filled in -- the prefs=
        # (or $CUBEVIS_PREFS) file, else the user file -- so the user changes
        # the preferences they named, and sees where they are; once the user
        # saves elsewhere the field keeps that path.  Python writes it, on
        # the machine where the GUI is built (no browser download).
        self._save_prefs_path = TextInput(
            value=str(self._prefs_file_in_use()),
            title="Save to", width=_SIDEBAR_WIDTH, stylesheets=[dark])
        self._save_prefs_go = Button(label="Save", button_type="primary", width=80,
                                     stylesheets=[dark])
        self._save_prefs_cancel = Button(label="Cancel", button_type="default", width=80,
                                         stylesheets=[dark])
        self._save_prefs_row = column(
            self._save_prefs_path,
            row(self._save_prefs_go, self._save_prefs_cancel),
            visible=False, width=_SIDEBAR_WIDTH, margin=(0, 0, 6, 0))
        # "Open MS..." (issue #49): another MS in a new tab, beside the
        # Source it would be an alternative to.  Only where this plotter
        # owns its tab (the visplot task); in a notebook cell
        # (visplot.notebook) the next MS is opened in another cell.  Same
        # shape as "Save my defaults…": the button opens a path row.
        self._open_ms_btn = self._open_ms_path = self._open_ms_go = None
        self._open_ms_row = None
        _source_rows = [path_div]
        if self._owns_window:
            self._open_ms_btn = Button(label="Open MS\u2026", button_type="default",
                                       width=_SIDEBAR_WIDTH, stylesheets=[dark],
                                       margin=(2, 0, 4, 0))
            self._open_ms_path = TextInput(
                value="", title="Open in a new tab",
                placeholder="path of an MS or Processing Set",
                width=_SIDEBAR_WIDTH, stylesheets=[dark])
            # The browser (Darrell, 2026-12-09): the folder's measurement
            # sets and sub-folders, listed where the data are read (here,
            # or on the kernel's host).  A folder opens on a click; an MS
            # fills the path (a double click opens it).
            self._open_ms_dir_div = Div(
                text="", width=_SIDEBAR_WIDTH,
                styles={"font-family": "monospace", "font-size": "11px",
                        "word-break": "break-all", "color": "#a6adc8"})
            self._open_ms_list = MultiSelect(
                options=[], value=[], size=12, width=_SIDEBAR_WIDTH,
                stylesheets=[dark])
            self._open_ms_go = Button(label="Open", button_type="primary", width=80,
                                      stylesheets=[dark])
            self._open_ms_cancel = Button(label="Cancel", button_type="default", width=80,
                                          stylesheets=[dark])
            self._open_ms_row = column(
                self._open_ms_path,
                self._open_ms_dir_div, self._open_ms_list,
                row(self._open_ms_go, self._open_ms_cancel),
                visible=False, width=_SIDEBAR_WIDTH, margin=(0, 0, 6, 0))
            _source_rows += [self._hover(self._open_ms_btn, "open_ms"), self._open_ms_row]
        # ---- Drawers (issue #55, 2026-12-10) ------------------------------
        #
        # The one long sidebar is now three drawers, in workflow order:
        # Data (what is read), View (how it is shown) and Flag, opened by
        # a click on the rail down the left edge (_build_rail; Darrell,
        # 2026-12-09: click to open, no hover).  One drawer shows at a
        # time, in the same container (self._sidebar_col), which either
        # floats over the left of the plots (unpinned, the default: the
        # plots keep the window's whole width and nothing redraws when a
        # drawer opens) or, pinned, sits beside them as the sidebar did.
        # window.__cvDrawer (_DRAWER_JS) opens, closes and pins.
        data_kids = [
            *_source_rows,
            self._hover(self._col_select, "col"),
            self._hover(field_col, "field"), self._spw_select,
            self._hover(column(corr_label, self._corr_cbg,
                               width=_SIDEBAR_WIDTH, margin=(0, 0, 0, 0)),
                        "corr"),
            self._hover(column(_section("Autocorrelations"), self._autocorr_rbg,
                               width=_SIDEBAR_WIDTH, margin=(0, 0, 0, 0)),
                        "autocorr"),
            self._hover(column(self._scan_iter.row, scan_inp, self._scan_note,
                               width=_SIDEBAR_WIDTH, margin=(0, 0, 10, 0)), "scan"),
            antenna_col, baseline_col, time_inp, uv_inp,
        ]
        # The views (the presets, grouped) are filled in by _build_toolbar,
        # where their buttons are made; the Grid section goes first when
        # _build_grid adds it.
        self._views_col = column(width=_SIDEBAR_WIDTH, margin=(0, 0, 6, 0))
        view_kids = [
            self._views_col,
            _section("Panels"),
            self._hover(self._pin_layout_cb, "pin_layout"),
            self._hover(_time_labels_col, "time_labels"),
            self._hover(self._save_prefs_btn, "save_prefs_app"),
            self._save_prefs_row,
        ]
        flag_kids = ([self._flags.build_widgets(self._pipe["flag"], self._ids["flag"],
                                                section=None,
                                                width=_SIDEBAR_WIDTH,
                                                stylesheet=self._dark,
                                                hover=self._hover, strip=True)]
                     if self._enable_flagging else [])
        # What a flag box reaches, the reason and Undo: under the plots
        # (_build_layout), seen while flagging whether or not the Flag
        # drawer is open.
        self._flag_strip = self._flags.strip if self._enable_flagging else None
        # Revision 2 (Darrell, 2026-12-10): the strip shows only while
        # flagging (a Flag / Unflag tool chosen, or the Flag drawer open) or
        # while pinned with its 📌 (_FLAG_STRIP_JS), recovering the room
        # under the plots the rest of the time.
        self._flag_strip_pin = None
        if self._flag_strip is not None:
            # Its pin is on the bar itself, as the drawer's is on the drawer
            # (Darrell, 2026-12-10: one Flag tab, a pin for each part; a
            # "Flag bar" tab at the bottom of the rail sat oddly above the
            # bar it opened).  To bring the bar back when it is hidden:
            # the Flag tab (the drawer open shows it), a Flag tool, or B.
            self._flag_strip_pin = Toggle(label="\U0001f4cc", active=False, width=30, height=26,
                                          button_type="default", stylesheets=[dark],
                                          margin=(16, 6, 0, 6))
            self._flag_strip_pin.js_on_change("active", CustomJS(
                args={"uid": self._hotkey_scope_id}, code=_FLAG_STRIP_UPDATE_JS))
            self._flag_strip.children = ([column(self._hover(self._flag_strip_pin, "flag_strip_pin"),
                                                 width=44, min_width=44)]
                                         + list(self._flag_strip.children))
            self._flag_strip.visible = False
            # A Flag / Unflag tool chosen: each figure's toolbar's active_drag
            # (a js_on_change on the FlagTool's own "active" breaks the page:
            # "n.connect is not a function" in BokehJS 3.10).
            for pn in self._all_panels:
                pn.figure.toolbar.js_on_change("active_drag", CustomJS(
                    args={"uid": self._hotkey_scope_id}, code=_FLAG_STRIP_UPDATE_JS))

        # Whether a drawer is open at startup: the app preference
        # sidebar_open (issue 6) opens the Data drawer, pinned, so the
        # window starts as the sidebar used to.
        _start_open = bool(self._prefs.get("app", "sidebar_open"))
        self._drawer_start = "data" if _start_open else None
        self._drawer_pinned = _start_open

        def _drawer(name, kids):
            d = column(*kids, width=_SIDEBAR_WIDTH, visible=(name == self._drawer_start),
                       css_classes=[f"cv-drawer-{name}"], margin=(0, 0, 0, 0))
            # Every section keeps its own height (2026-10-08).  Bokeh's
            # layout stylesheet caps each child of a column at
            # ``max-height: 100%``; in a drawer that scrolls, a section
            # taller than the window (the Flagging panel) was cut to the
            # window's height and the next section drawn over the rest of
            # it.  The drawer scrolls instead.
            for child in kids:
                child.styles = {**dict(child.styles or {}), "max-height": "none"}
            d.styles = {"max-height": "none"}
            return d

        self._drawers = {"data": _drawer("data", data_kids),
                         "view": _drawer("view", view_kids)}
        if flag_kids:
            self._drawers["flag"] = _drawer("flag", flag_kids)

        # Header: which drawer this is, Pin, and close.
        self._drawer_title = Div(
            text=_DRAWER_TITLES.get(self._drawer_start or "data", ""),
            width=_SIDEBAR_WIDTH - 2 * 34 - 8, stylesheets=[dark],
            styles={"font-weight": "bold", "font-size": "14px", "color": _SECTION_DARK},
            margin=(4, 0, 6, 0))
        self._drawer_title.tags = ["section-label", "drawer"]
        self._section_divs.append(self._drawer_title)
        self._drawer_pin = Toggle(label="📌", active=self._drawer_pinned,
                                  width=30, height=26, button_type="default",
                                  stylesheets=[dark], margin=(2, 2, 6, 2))
        self._drawer_close = Button(label="✕", width=30, height=26,
                                    button_type="default", stylesheets=[dark],
                                    margin=(2, 0, 6, 2))
        _uid = self._hotkey_scope_id
        self._drawer_pin.js_on_change("active", CustomJS(
            args={"uid": _uid}, code=_DRAWER_CALL_JS + "_d.pin(cb_obj.active);"))
        self._drawer_close.js_on_click(CustomJS(
            args={"uid": _uid}, code=_DRAWER_CALL_JS + "_d.open(null);"))
        _drawer_head = row(self._drawer_title,
                           self._hover(self._drawer_pin, "drawer_pin"),
                           self._hover(self._drawer_close, "drawer_close"),
                           width=_SIDEBAR_WIDTH, margin=(0, 0, 0, 0),
                           styles={"max-height": "none"})

        self._sidebar_col = column(
            _drawer_head,
            *self._drawers.values(),
            width       = _SIDEBAR_WIDTH_COL,
            visible     = self._drawer_start is not None,
            sizing_mode = "stretch_height",
            css_classes = ["cv-sidebar"],
            styles      = {
                "background":    "#1e1e2e",
                "padding":       "8px",
                "border-right":  "1px solid #45475a",
                "overflow-y":    "auto",
                # sizing_mode="stretch_height" above (2026-09, third
                # attempt at this, verified in an actual headless
                # browser this time -- see _build_layout()'s matching
                # comment on plot_area/body/root for the full story).
                # Matches plot_area's own sizing_mode="stretch_both" so
                # both fill body's real height and their bottoms align,
                # each still scrolling independently via its own
                # overflow-y here.
                **({} if self._drawer_pinned else _DRAWER_FLOAT_STYLES),
            },
        )

        # ---- The rail (issue #55) -------------------------------------------
        # One button per drawer, down the left edge; replaces the toolbar's
        # sidebar toggle.  A click opens that drawer, or closes it if it is
        # the one open.
        self._rail_btns = {}
        rail_css = InlineStyleSheet(css=_RAIL_BTN_CSS)
        for name in self._drawers:
            b = Button(label=_DRAWER_TITLES[name], width=_RAIL_WIDTH - 4, height=86,
                       button_type="primary" if name == self._drawer_start else "default",
                       stylesheets=[rail_css], margin=(4, 2, 2, 2))
            b.js_on_click(CustomJS(args={"name": name, "uid": _uid},
                                   code=_DRAWER_CALL_JS + "_d.open(name);"))
            self._rail_btns[name] = b
        self._rail = column(
            *[self._hover(b, f"rail_{n}") for n, b in self._rail_btns.items()],
            width=_RAIL_WIDTH, sizing_mode="stretch_height",
            css_classes=["cv-rail"],
            styles={"background": "var(--cv-bar-bg, #181825)",
                    "border-right": "1px solid var(--cv-bar-border, #45475a)"},
        )
        toggle_btn = self._rail
        self._sidebar_toggle_js = None

        # ---- Each panel's gear column (issue #50, 2026-12-07) ---------------
        #
        # Was a tab per panel in a Tabs widget at the bottom of this
        # sidebar ("Panel A" / "Panel B"), added on a gear click, with the
        # panel's title turned red while it was open and Pin to keep it
        # open after Plot.  Now each panel's configuration is a column
        # beside its own plot (_build_gear_column, shared with vispanel),
        # which the gear opens and closes and which stays open until it is
        # closed (Darrell, 2026-12-07: no Pin, no red title -- the column
        # beside the panel says which panel it configures).  Its Plot ▶
        # is the toolbar's: the same CustomJS (attached in _build_toolbar,
        # where it is made) and the same look (mirrored there).  The
        # columns are laid out beside the panels in _build_plot_area.
        #
        # self._panel_axis_widgets[slot.id][kind] -> that slot's widget
        # dicts, read by doPlot; self._panel_kind_switch[slot.id] -> its
        # Raster / Scatter switch (the pending kind, read at Plot).
        self._panel_axis_widgets = {}
        self._panel_kind_switch  = {}
        self._panel_gear_cols    = {}
        self._gear_plot_btns     = []
        # Swap buttons -- one per gear column (added 2026-08-03).  Both do
        # the identical thing; side_container / over_container are patched
        # into their CustomJS after _build_plot_area.
        self._swap_btns = []
        self._swap_js_objects = []

        # Swap -- added 2026-08-03; since issue #50 it reorders the two
        # panels' boxes (plot + gear column) rather than their four layouts.
        # Zero-recompute: reorders self._display_order_source (the live
        # tracker) and rebuilds the containers' children from the two
        # already-rendered boxes -- no comm round-trip, no re-render.
        swap_js = """
const order   = display_order_source.data['order'][0].slice();
const swapped = [order[1], order[0]];
display_order_source.data = {order: [swapped]};

const new_children = (swapped[0] === 0) ? [slot0_box, slot1_box] : [slot1_box, slot0_box];

// Whole-array reassignment, not in-place mutation — same pattern
// already proven correct for tabs.tabs (Bokeh List-valued properties
// need reassignment, not .push()/.splice(), to notify the renderer).
side_container.children = new_children;
over_container.children = new_children;

// "One" shows only the panel in the first position, so Swap there shows
// the other panel instead (it used to reorder the boxes behind the one
// on screen and change nothing visible).  The panel coming in shows the
// kind it last drew (window.__cvHiddenKind: cvShowKind and layout_js
// record it when they hide a slot), at the size of the one going out,
// with its gear column open.
if (layout_rbg && layout_rbg.active === 0) {
    const slots = [slot0, slot1];
    const out = slots[order[0]], inc = slots[swapped[0]];
    const outRaster = out.raster_layout.visible;
    const outFig = outRaster ? out.raster_fig : out.scatter_fig;
    window.__cvHiddenKind = window.__cvHiddenKind || {};
    if (outRaster || out.scatter_layout.visible)
        window.__cvHiddenKind[out.raster_layout.id] = outRaster ? 'raster' : 'scatter';
    const kind = window.__cvHiddenKind[inc.raster_layout.id] || inc.kind;
    const incFig = (kind === 'raster') ? inc.raster_fig : inc.scatter_fig;
    incFig.width = outFig.width;
    incFig.height = outFig.height;
    out.raster_layout.visible = false;
    out.scatter_layout.visible = false;
    inc.raster_layout.visible = (kind === 'raster');
    inc.scatter_layout.visible = (kind === 'scatter');
    // Swap was pressed in the gear column of the panel going out: the
    // panel coming in shows its own, open, whatever its state before.
    if (inc.gear) inc.gear.visible = true;
}
// Sizes belong to screen positions (row_height lists, 2026-10-13).
if (window.__cvApplySizes) { window.__cvApplySizes(); }
"""

        for slot in self._slots:
            swap_btn = Button(label="Swap", button_type="default", width=60,
                              stylesheets=[dark])
            swap_js_obj = CustomJS(
                args={
                    "display_order_source": self._display_order_source,
                    "slot0_box": None,        # patched in after _build_plot_area
                    "slot1_box": None,
                    "side_container": None,
                    "over_container": None,
                    "layout_rbg": None,       # patched in after _build_plot_area
                    "slot0": None,
                    "slot1": None,
                },
                code=swap_js,
            )
            swap_btn.js_on_click(swap_js_obj)
            self._swap_btns.append(swap_btn)
            self._swap_js_objects.append(swap_js_obj)
            # no dark sheet: it would hide button_type's green / orange
            gear_plot = Button(label="Plot \u25b6", button_type="success", width=72)
            self._gear_plot_btns.append(gear_plot)
            gear_col, raster_widgets, scatter_widgets, kind_switch = self._build_gear_column(
                slot, dark, header=f"Panel {slot.id}", plot_btn=gear_plot,
                extra=(Tip(swap_btn, tooltip=self._tt(
                    "Swap this panel's screen position with the other panel "
                    "\u2014 instant, no replot")),),
                height=int(slot.active.figure.height or _PANEL_HEIGHT))
            self._panel_axis_widgets[slot.id] = {
                "raster": raster_widgets, "scatter": scatter_widgets,
            }
            self._panel_kind_switch[slot.id] = kind_switch
            self._panel_gear_cols[slot.id] = gear_col
            self._gear_theme_widgets.append(swap_btn)

            for kind_panel in (slot.raster, slot.scatter):
                # "Describe this plot" (HRS A3): beside the gear.
                kind_panel.figure.add_tools(CustomAction(
                    icon=_SUMMARY_ICON_DATA_URI,
                    description=f"Describe Panel {slot.id}: settings, "
                                "versions and the call that reproduces it",
                    callback=CustomJS(
                        args={"ctrl": self._pipe["control"], "ids": self._ids,
                              "slot_id": slot.id, "fig": kind_panel.figure,
                              "notify_div": getattr(self, "_notify_div", None)},
                        code=_SUMMARY_JS),
                ))

        return self._sidebar_col, toggle_btn

    # ---------------------------------------------------------------------- #
    # Toolbar                                                                  #
    # ---------------------------------------------------------------------- #

    def _build_toolbar(self, sidebar_toggle_btn):
        """Build the toolbar row.

        Parameters
        ----------
        sidebar_toggle_btn : Button
            The ⟨/⟩ collapse button returned by ``_build_sidebar``.
        """
        ctrl        = self._pipe["control"]
        ids         = self._ids
        # raster_fig/scatter_fig locals removed (Group 3 piece 3, Chunk 2,
        # 2026-07-31) — their only use was the fixed r_fig/s_fig args in
        # _plot_js_args, replaced by per-slot, per-kind fig args since
        # either slot can now show either kind.

        # Group 3 piece 3, Chunk 2 follow-on fix (added 2026-08-02): the
        # slot currently in each screen position, used below by layout_js
        # and preset_js to reference both kinds' fig/layout objects
        # rather than the single fixed self._pos0.figure/.layout — those
        # are captured once at construction and go stale the instant a
        # kind switch actually happens (same root cause as the four bugs
        # fixed the same day in doPlot()'s response handler).
        _pos0_slot = self._slots[self._slot_display_order[0]]
        _pos1_slot = self._slots[self._slot_display_order[1]]

        side_w   = _PANEL_WIDTH_SIDE
        full_w   = _PANEL_WIDTH_FULL
        panel_h  = _PANEL_HEIGHT
        over_h   = _PANEL_HEIGHT_OVER

        # Constructed here (was further down, in the Layout section) so it
        # can be passed to doPlot(): after a Plot the response handler
        # must know whether the layout is "One", or it un-hides the
        # hidden slot's panel and a single-panel view turns into two
        # (stakeholder report, 2026-10).
        layout_rbg = RadioButtonGroup(
            labels = ["One", "Side", "Over", "Grid"],   # issue #55: short, to fit the View drawer
            active = (3 if self._grid_on
                      else {"one": 0, "side": 1, "over": 2}.get(self._layout, 1)),
            width  = 280,   # issue #55: 380 -> 280, room for the chips
        )
        self._layout_rbg = layout_rbg

        # Row height (2026-10-13): the height of each row of plots, for
        # every layout; applied at once (the panels redraw at the new
        # size), kept when the layout changes.  "Layout default" is 550 px
        # (One, Side by Side) or 280 px (Over / Under); "Fit" shares the
        # window.  row_height= sets it at startup; a value the menu does
        # not list (or a list, one height per row) is added to it.
        self._row_height_sel = Select(
            options=self._row_height_options(), value=self._row_height_value(),
            width=130, stylesheets=[self._dark()])
        self._row_height_sel.js_on_change("value", CustomJS(
            args={"size_src": self._size_source},
            code=_ROW_HEIGHT_JS))

        # ---- Plot ▶ and Reload ↺ ----------------------------------------- #
        plot_btn   = Button(label="Plot ▶",   button_type="success", width=80)
        reload_btn = Button(label="Reload ↺", button_type="default", width=80)

        # Shared plot-send logic used by Plot ▶, Reload ↺, and all presets.
        # SELECTION_PAYLOAD_JS defines cvAntennaBaselineSelection(), which
        # doPlot() calls to read the Antenna / Baseline tables (2026-10).
        # A plain function declaration, so it is harmless if this string
        # ends up concatenated into one CustomJS more than once.
        # (A bare module-level name rather than _abs.SELECTION_PAYLOAD_JS:
        # test_checkbox_guard.py reads this expression from the source
        # and resolves names, not attribute lookups.)
        _do_plot_js = (_CV_SET_BUSY_JS + _VIEW_GUARD_JS + _SELECTION_PAYLOAD_JS
                       + _ITER_SUBSET_JS + _SCAN_TEXT_JS + _SCAN_ITER_JS
                       + _APPLY_PANEL_JS) + """
// A panel's gear column opened (issue #50, 2026-12-07): by a raster's
// impossible Y / X pair refused before sending, or a Plot that failed on
// one panel (resp.failed_slot), so the reason is in front of the user.
// The columns replaced the sidebar's gear tabs and switchToTab().
function cvOpenGear(col) {
    if (col == null) return;
    col.visible = true;
}

// Busy state (2026-09, revised).  Everything that has to change together
// while a Plot request is outstanding lives in this one function, so the
// send, the response callback and the safety timeout below cannot drift
// apart the way three hand-copied blocks did.
//
// WHY AN OVERLAY, not `document.body.style.cursor = 'progress'` (what
// this replaced).  `cursor` is inherited, but almost everything
// interactive here declares its own: Bokeh's buttons, selects and tabs
// (pointer), the Tip buttons, and above all the plot canvas, whose
// crosshair/pan cursor Bokeh sets itself.  A declared cursor beats an
// inherited one, so the busy cursor only ever showed over the bare
// patches of panel between controls.  A document-level
// `* { cursor: progress !important }` rule does not fix that either:
// Bokeh 3 renders every widget inside its own shadow root, which
// document stylesheets do not reach (and per-root stylesheets would
// have to out-specify rules such as `.bk-btn:disabled { cursor:
// not-allowed !important }`).  The cursor the browser shows is the one
// belonging to the topmost element under the pointer, so an element that
// is topmost everywhere is the only thing that guarantees it.
//
// SIDE EFFECT, deliberate: while the overlay is up the mouse cannot
// reach anything beneath it.  Plot/Reload are disabled anyway, and the
// plot under the pointer is about to be replaced.  Tip tooltips close
// by themselves (their mouseleave fires when the overlay appears).
//
// It covers the Bokeh roots' own bounding box rather than the whole
// viewport, so in a notebook -- where document.body is the JupyterLab
// shell, not this app -- the rest of the page stays usable.  If no root
// can be measured it falls back to the viewport.
//
// The safety timer is stored globally and cancelled by every call, so a
// timer left over from an earlier press can never cut a later press's
// busy state short (the previous, unstored setTimeout could).  It gives
// up only when no request is still awaiting a reply that can arrive (see
// the watchdog in _CV_SET_BUSY_JS, visibility_plot.py), so a long render
// keeps the busy state to the end (2026-10-09; previously a fixed 30 s).
function cvSetBusy(on) {
    // The overlay/cursor logic itself now lives in the shared,
    // idempotent window.__cvSetBusy (see visibility_plot.py's
    // _CV_SET_BUSY_JS, prepended to this whole script -- search this
    // file for that name), so _add_rerender_trigger()'s OWN independent
    // pan/zoom CustomJS can show the identical busy indicator during a
    // re-render round trip, not just a Plot press. This wrapper keeps
    // doPlot()'s own extra step -- disabling Plot/Reload specifically --
    // since only THIS press needs that (a pan/zoom re-render leaves them
    // enabled; the overlay alone already blocks clicking through to them
    // while it's up).
    plot_btn.disabled   = !!on;
    reload_btn.disabled = !!on;
    window.__cvSetBusy(on);
}

// A panel's tab (or the grid's) set to *vals* (gridplot G3): the copy of
// Panel A into the grid's tab, and of the grid's panel into the panel a
// drill-down shows.  Keys as VisibilityPlotter._grid_tab_values; a Select
// whose view does not exist yet throws on a value change (see the presets),
// so each is set on its own.
function cvSetPanelTab(w, vals) {
    if (!w || !vals) return;
    if (w.kind && vals.kind) {
        try { w.kind.active = (vals.kind === 'raster') ? 0 : 1; } catch (e) {}
    }
    for (const k of ['ry', 'rx', 'rq', 'rk', 'ra', 'rm', 'rb', 'rd', 'rt', 'rc',
                     'sx', 'sy', 'sat', 'sac', 'sam', 'sd', 'st', 'sc']) {
        if (!w[k] || vals[k] == null) continue;
        try {
            const opts = (w[k].options || []).map(o => Array.isArray(o) ? String(o[0]) : String(o));
            if (opts.length && opts.indexOf(String(vals[k])) < 0) continue;
            w[k].value = String(vals[k]);
        } catch (e) {}
    }
    // after the quantity: its change resets the grid tab's color to auto
    for (const k of ['scaling', 'vmin', 'vmax']) {
        if (!w[k] || vals[k] == null) continue;
        try { w[k].value = String(vals[k]); } catch (e) {}
    }
}

function doPlot(reload) {
    // A page putting back what it showed before a reload (_PAGE_REATTACH_JS)
    // sets widgets whose callbacks may plot (Iterate by in Grid, a preset):
    // nothing is plotted while it does -- the kernel already holds the plot.
    if (window.__cvRestoring) return;
    // Group 3 piece 3 / Chunk 1 (added 2026-07-31): request/response are
    // now per-slot (panels: {id: {...}}) instead of flat raster_y/
    // raster_x/scatter_x/scatter_y globals. See decision 9's "Group 3
    // piece 3, Chunk 1" note in visplot-grid-iteration-notes.md for the
    // full design record. panel0/panel1 below correspond to self._slots[0]
    // (still always raster in this chunk) and self._slots[1] (still
    // always scatter) — kind is still read from each slot's own switch
    // and sent honestly, but _handle_plot() rejects an actual mismatch
    // rather than this chunk attempting to render one (that's Chunk 2).
""" + _PANEL_PAYLOAD_JS + """

    // Refuse to send rather than let the server round-trip reject it —
    // same enforcement point as before (Plot ▶, Reload ↺, every preset
    // all funnel through here). Each raster panel's own live conflict_div
    // (Group 3 piece 1) already shows the warning as soon as the conflict
    // appears — but only where it's visible, i.e. on that panel's own
    // tab. Reported gap (found 2026-08-03): if the *other* tab is the
    // one currently open, pressing Plot here used to silently do
    // nothing — correctly refusing to send, but with no visible sign of
    // why, and no way to discover it without guessing which tab to check.
    // This never went through _handle_plot() at all (the request is
    // refused right here, before ctrl.send()), so the server-side
    // failed_slot/switchToTab mechanism below never got a chance to run
    // for this specific error — same underlying UX problem as that
    // feature was built for, just reached via a different, client-only
    // path. Fixed by calling the same switchToTab() helper here too
    // (cvOpenGear since issue #50: the panel's gear column opens).
    // Grid (gridplot G3): only the grid's own panel is sent -- its tab
    // is what Plot reads; Panels A and B are drawn when shown again.
    const _inGrid = (layout_rbg.active === 3) && (typeof grid_tmpl !== 'undefined') && !!grid_tmpl;
    window.__cvDoPlot = doPlot;
    if (_inGrid && rasterConflict(grid_tmpl.kind, grid_tmpl.ry, grid_tmpl.rx)) {
        if (grid_tab) grid_tab.visible = true;
        if (notify_div) notify_div.text = '<b>Grid panel:</b> ' + rasterAxesProblem(grid_tmpl.ry.value, grid_tmpl.rx.value);
        return;
    }
    if (!_inGrid && rasterConflict(panel0_kind_switch, panel0_ry_sel, panel0_rx_sel)) {
        cvOpenGear(panel_a_gear);
        return;
    }
    if (!_inGrid && rasterConflict(panel1_kind_switch, panel1_ry_sel, panel1_rx_sel)) {
        cvOpenGear(panel_b_gear);
        return;
    }

    const corr = corr_cbg.labels.filter((_, i) => corr_cbg.active.includes(i));
    const panels = {};
    if (_inGrid) {
        const g = grid_tmpl;
        panels[grid_id] = {
            kind: g.kind.active === 0 ? 'raster' : 'scatter',
            raster: {y: g.ry.value, x: g.rx.value, qty: g.rq.value, raster_corr: g.rk.value,
                     averaging: g.ra.value, baseline_combine: g.rm.value,
                     baseline_order: g.rb.value, detrend: g.rd.value,
                     twin: g.rt.value, cwin: g.rc.value},
            scatter: {x: g.sx.value, y: g.sy.value, avg_time: g.sat.value,
                      avg_chan: g.sac.value, averaging: g.sam.value,
                      detrend: g.sd.value, twin: g.st.value, cwin: g.sc.value},
            color: {scaling: g.scaling.value, vmin: g.vmin.value, vmax: g.vmax.value}};
    } else {
    panels[panel0_id] = buildPanelPayload(
        panel0_kind_switch, panel0_ry_sel, panel0_rx_sel, panel0_rq_sel,
        panel0_sx_sel, panel0_sy_sel, panel0_colorize_handles, panel0_ra_sel,
        panel0_rd_sel, panel0_rt_sel, panel0_rc_sel, panel0_rb_sel, panel0_rm_sel,
        panel0_sat_sel, panel0_sac_sel, panel0_sam_sel,
        panel0_sd_sel, panel0_st_sel, panel0_sc_sel, panel0_rk_sel,
        (typeof panel0_tg_sel !== 'undefined') ? panel0_tg_sel : null,
        (typeof panel0_stg_sel !== 'undefined') ? panel0_stg_sel : null,
        (typeof panel0_fg_sel !== 'undefined') ? panel0_fg_sel : null,
        (typeof panel0_sfg_sel !== 'undefined') ? panel0_sfg_sel : null,
        (typeof panel0_smir_cb !== 'undefined') ? panel0_smir_cb : null);
    panels[panel1_id] = buildPanelPayload(
        panel1_kind_switch, panel1_ry_sel, panel1_rx_sel, panel1_rq_sel,
        panel1_sx_sel, panel1_sy_sel, panel1_colorize_handles, panel1_ra_sel,
        panel1_rd_sel, panel1_rt_sel, panel1_rc_sel, panel1_rb_sel, panel1_rm_sel,
        panel1_sat_sel, panel1_sac_sel, panel1_sam_sel,
        panel1_sd_sel, panel1_st_sel, panel1_sc_sel, panel1_rk_sel,
        (typeof panel1_tg_sel !== 'undefined') ? panel1_tg_sel : null,
        (typeof panel1_stg_sel !== 'undefined') ? panel1_stg_sel : null,
        (typeof panel1_fg_sel !== 'undefined') ? panel1_fg_sel : null,
        (typeof panel1_sfg_sel !== 'undefined') ? panel1_sfg_sel : null,
        (typeof panel1_smir_cb !== 'undefined') ? panel1_smir_cb : null);

    // Each panel renders at its figure's current size (2026-10-09).
    [[panels[panel0_id], panel0_raster_fig, panel0_scatter_fig],
     [panels[panel1_id], panel1_raster_fig, panel1_scatter_fig]].forEach(function(e) {
        // The plot frame, which the image fills; its size as it will be
        // once this Plot's layout change (if any) has been laid out is not
        // known yet, so a redraw follows a resize (visibility_plot.py).
        // A figure never laid out (hidden since the page loaded) has no
        // inner size: reading it throws (UnsetValueError).  Then, for a
        // panel switching kind (a preset, the kind switch), the figure it
        // replaces fills the same place, so its frame is the best measure
        // -- a uv plot's equal scales are set for it (uvcoverage slice 2).
        const size = function (g) {
            try {
                return (g && g.inner_width > 0 && g.inner_height > 0)
                    ? [g.inner_width, g.inner_height] : null;
            } catch (err) { return null; }
        };
        const wh = size(e[0].kind === 'raster' ? e[1] : e[2])
                   || size(e[0].kind === 'raster' ? e[2] : e[1]);
        if (wh) { e[0].w = wh[0]; e[0].h = wh[1]; }
    });
    // A drill-down from the grid (gridplot G3) brings the grid panel's
    // color scaling to the panel it is shown in.
    const _dc = window.__cvDrillColor;
    if (_dc && panels[_dc.id] && panels[_dc.id].kind === 'raster') panels[_dc.id].color = _dc.color;
    window.__cvDrillColor = null;
    }

    console.log('[visplot doPlot] sending panels:', JSON.parse(JSON.stringify(panels)));

    // Identities as a LIST, in the source's own types.  Joining them
    // into a string only for Python to split it again is a round trip a
    // spectral-window name containing a comma would break -- and the
    // identity is deliberately opaque (int or name), so text is the
    // wrong carrier for it.
    // The SPW being iterated, when there is one, else the ticks
    // (iteration_subset.py).
    const _spw_idx = cvIterEffective(spw_src, 'spw');
    const spw_ids = _spw_idx.map(i => spw_src.data['ident'][i]);
    if (spw_src.data['ident'].length && spw_ids.length === 0) {
        // Empty is a real state, not a synonym for "all" -- which is
        // what makes the All and None buttons distinct.  Refusing here
        // costs nothing because Plot is an explicit commit: unchecking
        // everything is a transient step on the way to checking two.
        if (notify_div)
            notify_div.text = "<b>Select at least one spectral window.</b>";
        return;
    }

    // Busy feedback (2026-09): a categorical render in particular can
    // take long enough that, with no indication anything is happening,
    // the user has reasonable cause to wonder whether the click
    // registered at all. Set right before the actual send -- not
    // earlier, so a validation failure above (an empty SPW selection)
    // never leaves the UI stuck "busy" for a request that was never
    // sent -- and cleared unconditionally at the very start of the
    // response callback below, before even checking whether resp
    // itself is present, since a malformed/null response still means
    // the request finished and control should come back to the user.
    // cvSetBusy() (defined above) also owns the give-up timer for a
    // response that never arrives.
    // Ticked rows of the Antenna / Baseline tables (2026-10) -- see
    // antenna_baseline_select.SELECTION_PAYLOAD_JS.  Empty lists mean
    // "nothing ticked", which the server reads as "all": no guard here,
    // unlike the SPW table above.
    // The Antenna / Baseline rows being iterated, when there are any
    // (iteration_subset.py), else the ticks.
    const [_ant_eff, _bl_eff] = cvIterAntBl(ant_src, bl_src);
    const _ab = cvAntennaBaselineSelection(_ant_eff, _bl_eff,
                                           ant_mode && ant_mode.active === 1);
    if (_ab.none) {
        // "Both ends" with antennas that share no baseline (typically a
        // single antenna): nothing to plot.  Refused here, like an
        // empty SPW selection, rather than sent as an empty request.
        if (notify_div)
            notify_div.text = "<b>No baseline has a ticked antenna at both ends.</b>"
                            + " Tick more antennas, or switch to Either end.";
        return;
    }

    // A playback step (Play with every cell on one page, 2026-11-13): no
    // busy overlay, so Pause stays clickable; the step's caller is told
    // when the page is drawn (or the Plot failed).
    const _quiet = !!window.__cvQuietPlot, _done = window.__cvPlayStepDone || null;
    window.__cvQuietPlot = false; window.__cvPlayStepDone = null; window.__cvPlotSent = true;
    if (!_quiet) cvSetBusy(true);
    // the page as this Plot sends it, for a notebook cell run again (case C)
    try { const P = ctrl.document && ctrl.document.__cvPage; if (P) P.commitPending(); } catch (e) {}

    ctrl.send(ids['plot'], {
        field:       field_sel.value,
        antenna_names: _ab.antenna_names,
        baselines:   _ab.baselines,
        both_ends_antennas: _ab.both_ends_antennas,
        spw_ids:     spw_ids,
        correlation: corr.join(','),
        datacolumn:  col_sel.value,
        // Scan / Time range / UV range text (HRS A1); parsed in Python.
        // While a scan is being stepped through, that scan
        // (scan_iteration.cvScanPlotText); else the box's text.
        scan:        cvScanPlotText(),
        timerange:   time_inp  ? time_inp.value  : '',
        uvrange:     uv_inp    ? uv_inp.value    : '',
        autocorr:    autocorr_rbg ? ['exclude', 'include', 'only'][autocorr_rbg.active] : 'exclude',
        panels:      panels,
        reload:      !!reload,
        // The layout as shown (2026-10-10): presets and the Layout buttons
        // change it in the browser only, and the status line (and the
        // PNG export) read Python's copy, which stayed at the start value.
        layout:      ['one', 'side', 'over', 'grid'][layout_rbg.active],
        // Grid layout (gridplot G2): what it iterates over, and the panel
        // it repeats -- the one shown first.
        // with "then" (compound, G3 item 4): "antenna,spw"
        iterate_by:  (typeof grid_iter_sel !== 'undefined' && grid_iter_sel)
                     ? grid_iter_sel.value + ((typeof grid_then_sel !== 'undefined' && grid_then_sel
                                               && grid_then_sel.value && grid_then_sel.value !== grid_iter_sel.value)
                                              ? ',' + grid_then_sel.value : '')
                     : null,
        grid_slot:   [panel0_id, panel1_id][(display_order_source.data['order'][0] || [0, 1])[0]],
        grid_shape:  (typeof grid_key !== 'undefined' && window.__cvGrid && window.__cvGrid[grid_key])
                     ? [window.__cvGrid[grid_key].state().rows, window.__cvGrid[grid_key].state().cols] : null,
        grid_color: (typeof grid_key !== 'undefined' && window.__cvGrid && window.__cvGrid[grid_key])
                     ? window.__cvGrid[grid_key].state().color : null,
        // Row height / column width as shown (2026-10-13), for the
        // reproducing call and the status line.
        sizes:       window.__cvSizeSpec ? window.__cvSizeSpec() : null,
    }, function(resp) { cvPlotResponse(resp, _quiet, _done); });
}

// What a Plot answer does to the page, as a function of its own so that a
// reloaded page can draw the kernel's current panels the same way
// (_PAGE_REATTACH_JS, spin-off issue 1).  _quiet: no busy cursor.  _done:
// called once the answer is painted (with whether a grid page was drawn).
// opts.restore: putting a page back -- the gear tabs and the Plot button's
// state are the page's own (restored from its snapshot), not a Plot's.
function cvPlotResponse(resp, _quiet, _done, opts) {
        const _restoring = !!(opts && opts.restore);
        // Release the busy state only after this response's own updates
        // have been PAINTED (two animation frames after this callback),
        // and bridge the pan/zoom re-render debounce: the new ranges and
        // axes applied below make each panel request its viewport image
        // ~300 ms later, and that request is what actually draws the new
        // plot (2026-09-30: after Z-Score the cursor went idle, then the
        // plot changed a noticeable moment later).
        // In Grid the response only configures the grid; the page is drawn
        // by the grid's own request after it, so the busy state is
        // released when that page is painted (2026-11-12: stepping the
        // antennas, the cursor went idle before the grid changed).
        const _gridApi = (resp && resp.grid && typeof grid_key !== 'undefined'
                          && window.__cvGrid && window.__cvGrid[grid_key]) || null;
        const _release = function() {
            requestAnimationFrame(function() {
                requestAnimationFrame(function() {
                    if (!_quiet) cvSetBusy(false);
                    if (_done) _done(!!_gridApi);
                });
            });
        };
        // (reference counted: doPlot's own hold is released once, by
        // _release; the 450 ms bridge is a hold and release of its own)
        if (!_gridApi) {
            if (!_quiet) {
                window.__cvSetBusy(true);
                setTimeout(function() { window.__cvSetBusy(false); }, 450);
            }
            _release();
        }
        if (!resp) return;
        // Which table rows have data in this field / SPW selection: the
        // Prev / Next stepping skips the others, the tables dim them.
        try {
            if (resp.bl_has_data && bl_src && bl_src.data['has_data']) {
                bl_src.data['has_data'] = resp.bl_has_data; bl_src.change.emit();
            }
            if (resp.ant_has_data && ant_src && ant_src.data['has_data']) {
                ant_src.data['has_data'] = resp.ant_has_data; ant_src.change.emit();
            }
            // The scans with data, for Scan Prev / Next (#37).
            if ('scan_has_data' in resp) {
                window.__cvScanHas = {names: resp.scan_has_data};
                if (typeof cvScanShow === 'function') cvScanShow();
            }
        } catch (e) { console.warn('has_data update failed:', e); }
        console.log('[visplot doPlot] received status:', resp.status,
                     'panels:', resp.panels ? JSON.parse(JSON.stringify(resp.panels)) : resp.panels);
        if (resp.status_text && status_div)
            status_div.text = resp.status_text;
        // No Bokeh server — resp.notify_text must be applied explicitly
        // the same way FlagTool's own comm.send() callback does, or a
        // Python-side self._notify("") clear never reaches the browser.
        if (resp.notify_text != null && notify_div) {
            notify_div.text = resp.notify_text;
            if (resp.notify_color != null) {
                notify_div.styles = {...notify_div.styles, color: resp.notify_color};
            }
        }

        const p0 = resp.panels ? resp.panels[panel0_id] : null;
        const p1 = resp.panels ? resp.panels[panel1_id] : null;

        // "One" layout: only the slot in the primary screen position is
        // shown (layout_js's rule).  doPlot() still sends BOTH slots, so
        // the hidden one is rendered and answered too -- but its layouts
        // must stay hidden.  Before this check the handler set
        // `.visible = (kind === ...)` unconditionally, which un-hid the
        // hidden slot and turned a one-panel view into two.
        const _order   = display_order_source.data['order'][0];
        const _one     = (layout_rbg.active === 0);
        // Grid (gridplot G2): the panels stay hidden; the grid draws
        // page 1 again from the source Python has just configured.
        const _grid    = (layout_rbg.active === 3);
        const hide0    = _grid || (_one && (_order[0] !== 0));
        const hide1    = _grid || (_one && (_order[0] !== 1));
        if (resp.grid) window.__cvGridDrawn = true;
        // The grid's panel copied from Panel A (gridplot G3): its tab shows it.
        if (resp.grid_template && typeof grid_tmpl !== 'undefined' && grid_tmpl)
            cvSetPanelTab(grid_tmpl, resp.grid_template);
        // Panels A / B were not drawn for this (Grid) Plot: drawn when shown.
        if (resp.status === 'ok') window.__cvPanelsStale = !!resp.panels_stale;
        if (_gridApi) {
            let _drawn;
            try { _drawn = _gridApi.reload('drawing ' + resp.grid.n_cells + ' plots', resp.grid.n_cells); }
            catch (e) { console.warn('grid reload failed:', e); }
            Promise.resolve(_drawn).catch(function(e) { console.warn('grid page failed:', e); })
                .finally(_release);
        }

        // Group 3 piece 3, Chunk 2 (added 2026-07-31): each slot's kind at
        // runtime, from resp.panels[id].kind (what _handle_plot() says
        // actually rendered this round) -- either slot can show either
        // kind.  cvApplyPanel picks the figure / image / state of that
        // kind itself (2026-12-05).

        // Each panel's part of the answer: cvApplyPanel (_APPLY_PANEL_JS,
        // 2026-12-05), shared with vispanel's Apply.  It was written out
        // here twice, once per panel.
        cvApplyPanel(p0, {
            name: 'panel 0',
            raster_fig: panel0_raster_fig, scatter_fig: panel0_scatter_fig,
            raster_img: panel0_raster_img_src, scatter_img: panel0_scatter_img_src,
            raster_state: panel0_raster_state, scatter_state: panel0_scatter_state,
            raster_cmap_sync: panel0_raster_cmap_sync, scatter_cmap_sync: panel0_scatter_cmap_sync,
            raster_cursor: panel0_raster_cursor, scatter_cursor: panel0_scatter_cursor,
            raster_layout: panel0_raster_layout, scatter_layout: panel0_scatter_layout,
            raster_colorbar: panel0_raster_colorbar_content,
            scatter_colorbar: panel0_scatter_colorbar_content,
            scatter_legend: panel0_scatter_legend_content,
            title_size_one: title_size_one, title_size_two: title_size_two,
            cursor_placeholder: cursor_placeholder}, hide0);
        cvApplyPanel(p1, {
            name: 'panel 1',
            raster_fig: panel1_raster_fig, scatter_fig: panel1_scatter_fig,
            raster_img: panel1_raster_img_src, scatter_img: panel1_scatter_img_src,
            raster_state: panel1_raster_state, scatter_state: panel1_scatter_state,
            raster_cmap_sync: panel1_raster_cmap_sync, scatter_cmap_sync: panel1_scatter_cmap_sync,
            raster_cursor: panel1_raster_cursor, scatter_cursor: panel1_scatter_cursor,
            raster_layout: panel1_raster_layout, scatter_layout: panel1_scatter_layout,
            raster_colorbar: panel1_raster_colorbar_content,
            scatter_colorbar: panel1_scatter_colorbar_content,
            scatter_legend: panel1_scatter_legend_content,
            title_size_one: title_size_one, title_size_two: title_size_two,
            cursor_placeholder: cursor_placeholder}, hide1);

        // The gear columns (issue #50, 2026-12-07) stay as they are after
        // a Plot -- open until closed, like vispanel's -- so a success
        // only marks the page drawn.  (The sidebar's gear tabs they
        // replaced closed here unless pinned, and put back the panel
        // title a gear click had turned red.)
        if (resp.status === 'ok' && !_restoring) {
            try { const P = ctrl.document && ctrl.document.__cvPage; if (P) P.commitDone(); } catch (e) {}
            // Everything set is now drawn: Plot back to green (2026-10-18).
            // After this handler, so values it sets do not count.
            setTimeout(function() { if (typeof window !== 'undefined' && window.__cvPlotPending) window.__cvPlotPending(false); }, 0);
        } else if (resp.status === 'error' && resp.failed_slot != null) {
            // Validation-error auto-switch-to-tab (added 2026-08-03) —
            // decision 9's originally-settled design, last piece built.
            // resp.failed_slot (tagged by every _handle_plot() error
            // path — the kind-mismatch guard, the raster Y/X conflict
            // check, and both kinds' exception handlers) tells us which
            // slot actually caused the failure; that panel's gear column
            // opens (cvOpenGear, issue #50; was switchToTab() on the
            // sidebar's gear tabs), the others stay as they are.
            //
            // In practice this branch only fires for errors that
            // actually reach _handle_plot() — the raster Y/X conflict is
            // caught earlier, client-side, before any request is even
            // sent (see doPlot()'s own guard above, which calls
            // cvOpenGear() directly for that case) — but the
            // kind-mismatch guard and both kinds' exception handlers
            // still route through here.
            cvOpenGear((resp.failed_slot === panel0_id) ? panel_a_gear
                       : (resp.failed_slot === panel1_id) ? panel_b_gear
                       : null);
        }
}
"""
        _rows_cb = CustomJS(
            args={"ctrl": ctrl, "ids": ids, "field_sel": self._field_select,
                  "spw_src": self._spw_source, "scan_inp": self._scan_inp,
                  "time_inp": self._time_inp, "uv_inp": self._uv_inp,
                  "autocorr_rbg": self._autocorr_rbg,
                  "ant_src": self._antenna_source, "bl_src": self._baseline_source},
            code=_ROWS_REFRESH_JS)
        self._field_select.js_on_change("value", _rows_cb)
        self._spw_source.selected.js_on_change("indices", _rows_cb)
        self._autocorr_rbg.js_on_change("active", _rows_cb)
        for _w in (self._scan_inp, self._time_inp, self._uv_inp):
            _w.js_on_change("value", _rows_cb)
        _plot_js_args = {
            "ctrl":       ctrl,
            "ids":        ids,
            "layout_rbg":           layout_rbg,
            # Grid layout (gridplot G2)
            "grid_iter_sel":        self._grid_iter_sel,
            "grid_then_sel":        self._grid_then_sel,
            "grid_key":             self._grid_view.key,
            # The grid's own panel (gridplot G3): its tab's widgets, which
            # doPlot reads in Grid, and each panel's, which a drill-down
            # sets (screen-position independent: by slot index).
            "grid_id":              self._grid_slot.id,
            "grid_tmpl":            self._grid_tab_widgets,
            "grid_tab":             self._grid_tab,
            "panel_tabs":           [self._panel_tab_widgets(sl) for sl in self._slots],
            "display_order_source": self._display_order_source,
            "field_sel":  self._field_select,
            # Scan / Time range / UV range boxes (HRS A1).
            "scan_inp":   self._scan_inp,
            # Scan stepping (scan_iteration.py)
            "scan_note":  self._scan_note,
            "scan_tab":   self._scan_tab,
            "scan_marker": _helptext.marker("vp-scan"),
            "time_inp":   self._time_inp,
            "uv_inp":     self._uv_inp,
            # Antenna / Baseline tables' sources (2026-10): read by
            # doPlot() and stepped by their Prev/Next buttons.
            "ant_src":    self._antenna_source,
            "bl_src":     self._baseline_source,
            "ant_mode":   self._antenna_mode,
            "spw_src":    self._spw_source,
            "corr_cbg":   self._corr_cbg,
            "autocorr_rbg": self._autocorr_rbg,
            "col_sel":    self._col_select,
            "status_div": self._status_div,
            "notify_div": self._notify_div,
            # Busy feedback (2026-09, reported: a categorical render can
            # take long enough that the user has no indication anything
            # is happening between pressing Plot and the panels
            # updating). Both buttons -- not just whichever was
            # clicked -- since doPlot() is shared between them and a
            # request from either should block a second one starting
            # from the other while the first is still in flight.
            "plot_btn":   plot_btn,
            "reload_btn": reload_btn,
            "sidebar":    self._sidebar_col,
            "toggle_btn": sidebar_toggle_btn,
            # Each slot's gear column (issue #50), opened by cvOpenGear when
            # that panel's settings stop a Plot.
            "panel_a_gear":  self._panel_gear_cols[self._slots[0].id],
            "panel_b_gear":  self._panel_gear_cols[self._slots[1].id],
            # Group 3 piece 3 / Chunk 1 (added 2026-07-31): per-slot
            # request-building args, replacing the old flat ry_sel/
            # rx_sel/rq_sel/sx_sel/sy_sel/raster_axis_conflict_msg args
            # (removed above — no longer read by doPlot()). panel0/panel1
            # map to self._slots[0]/self._slots[1] — same positional
            # convention as panel_a_gear/panel_b_gear above, just named for
            # request-building rather than display-state. Each includes
            # both kinds' widgets (not just the currently-active one)
            # since the switch could be on either — doPlot() reads
            # whichever the switch currently shows.
            "panel0_id":          self._slots[0].id,
            "panel0_kind_switch": self._panel_kind_switch[self._slots[0].id],
            "panel0_ry_sel": self._panel_axis_widgets[self._slots[0].id]["raster"]["y_sel"],
            "panel0_rx_sel": self._panel_axis_widgets[self._slots[0].id]["raster"]["x_sel"],
            "panel0_rq_sel": self._panel_axis_widgets[self._slots[0].id]["raster"]["q_sel"],
            "panel0_ra_sel": self._panel_axis_widgets[self._slots[0].id]["raster"]["avg_sel"],
            "panel0_rd_sel": self._panel_axis_widgets[self._slots[0].id]["raster"]["detrend_sel"],
            "panel0_rt_sel": self._panel_axis_widgets[self._slots[0].id]["raster"]["twin_sel"],
            "panel0_rc_sel": self._panel_axis_widgets[self._slots[0].id]["raster"]["cwin_sel"],
            "panel0_rb_sel": self._panel_axis_widgets[self._slots[0].id]["raster"]["border_sel"],
            "panel0_rm_sel": self._panel_axis_widgets[self._slots[0].id]["raster"]["bcombine_sel"],
            "panel0_rk_sel": self._panel_axis_widgets[self._slots[0].id]["raster"]["corr_sel"],
            "panel0_tg_sel": self._panel_axis_widgets[self._slots[0].id]["raster"]["tgaps_sel"],
            "panel0_stg_sel": self._panel_axis_widgets[self._slots[0].id]["scatter"]["tgaps_sel"],
            "panel0_smir_cb": self._panel_axis_widgets[self._slots[0].id]["scatter"]["mirror_cb"],
            "panel0_fg_sel": self._panel_axis_widgets[self._slots[0].id]["raster"]["fgaps_sel"],
            "panel0_sfg_sel": self._panel_axis_widgets[self._slots[0].id]["scatter"]["fgaps_sel"],
            "panel0_sx_sel": self._panel_axis_widgets[self._slots[0].id]["scatter"]["x_sel"],
            "panel0_sy_sel": self._panel_axis_widgets[self._slots[0].id]["scatter"]["y_sel"],
            "panel0_sd_sel": self._panel_axis_widgets[self._slots[0].id]["scatter"]["detrend_sel"],
            "panel0_st_sel": self._panel_axis_widgets[self._slots[0].id]["scatter"]["twin_sel"],
            "panel0_sc_sel": self._panel_axis_widgets[self._slots[0].id]["scatter"]["cwin_sel"],
            "panel0_sat_sel": self._panel_axis_widgets[self._slots[0].id]["scatter"]["avg_time_sel"],
            "panel0_sac_sel": self._panel_axis_widgets[self._slots[0].id]["scatter"]["avg_chan_sel"],
            "panel0_sam_sel": self._panel_axis_widgets[self._slots[0].id]["scatter"]["avg_mode_sel"],
            # Part 5 (2026-09): one entry per scatter layer, in the
            # same order as _make_scatter_layers()/pols -- see
            # colorize_controls()'s own returned handles dict. doPlot()
            # reads these to stage each layer's colorize-by-axis state
            # into the panel payload, the same way it already reads
            # sx_sel/sy_sel.
            "panel0_colorize_handles": self._panel_axis_widgets[self._slots[0].id]["scatter"]["colorize_handles"],
            "panel1_id":          self._slots[1].id,
            "panel1_kind_switch": self._panel_kind_switch[self._slots[1].id],
            "panel1_ry_sel": self._panel_axis_widgets[self._slots[1].id]["raster"]["y_sel"],
            "panel1_rx_sel": self._panel_axis_widgets[self._slots[1].id]["raster"]["x_sel"],
            "panel1_rq_sel": self._panel_axis_widgets[self._slots[1].id]["raster"]["q_sel"],
            "panel1_ra_sel": self._panel_axis_widgets[self._slots[1].id]["raster"]["avg_sel"],
            "panel1_rd_sel": self._panel_axis_widgets[self._slots[1].id]["raster"]["detrend_sel"],
            "panel1_rt_sel": self._panel_axis_widgets[self._slots[1].id]["raster"]["twin_sel"],
            "panel1_rc_sel": self._panel_axis_widgets[self._slots[1].id]["raster"]["cwin_sel"],
            "panel1_rb_sel": self._panel_axis_widgets[self._slots[1].id]["raster"]["border_sel"],
            "panel1_rm_sel": self._panel_axis_widgets[self._slots[1].id]["raster"]["bcombine_sel"],
            "panel1_rk_sel": self._panel_axis_widgets[self._slots[1].id]["raster"]["corr_sel"],
            "panel1_tg_sel": self._panel_axis_widgets[self._slots[1].id]["raster"]["tgaps_sel"],
            "panel1_stg_sel": self._panel_axis_widgets[self._slots[1].id]["scatter"]["tgaps_sel"],
            "panel1_smir_cb": self._panel_axis_widgets[self._slots[1].id]["scatter"]["mirror_cb"],
            "panel1_fg_sel": self._panel_axis_widgets[self._slots[1].id]["raster"]["fgaps_sel"],
            "panel1_sfg_sel": self._panel_axis_widgets[self._slots[1].id]["scatter"]["fgaps_sel"],
            "panel1_sx_sel": self._panel_axis_widgets[self._slots[1].id]["scatter"]["x_sel"],
            "panel1_sy_sel": self._panel_axis_widgets[self._slots[1].id]["scatter"]["y_sel"],
            "panel1_sd_sel": self._panel_axis_widgets[self._slots[1].id]["scatter"]["detrend_sel"],
            "panel1_st_sel": self._panel_axis_widgets[self._slots[1].id]["scatter"]["twin_sel"],
            "panel1_sc_sel": self._panel_axis_widgets[self._slots[1].id]["scatter"]["cwin_sel"],
            "panel1_sat_sel": self._panel_axis_widgets[self._slots[1].id]["scatter"]["avg_time_sel"],
            "panel1_sac_sel": self._panel_axis_widgets[self._slots[1].id]["scatter"]["avg_chan_sel"],
            "panel1_sam_sel": self._panel_axis_widgets[self._slots[1].id]["scatter"]["avg_mode_sel"],
            "panel1_colorize_handles": self._panel_axis_widgets[self._slots[1].id]["scatter"]["colorize_handles"],
            # Group 3 piece 3, Chunk 2 (added 2026-07-31): both kinds'
            # figure/image-source/state-source/layout per slot, replacing
            # the fixed r_fig/s_fig/r_img_src/s_img_src/r_state/s_state
            # args above — those assumed slot 0 is always raster and slot
            # 1 always scatter, which Chunk 2 finally allows to not be
            # true. doPlot()'s response handler picks the right one per
            # slot at runtime from resp.panels[id].kind (what actually
            # rendered), not from a construction-time-fixed binding.
            "panel0_raster_fig":      self._slots[0].raster.figure,
            "panel0_raster_img_src":  self._slots[0].raster._image_source,
            "panel0_raster_state":    self._slots[0].raster._state_source,
            "panel0_raster_layout":   self._slots[0].raster.layout,
            "panel0_scatter_fig":     self._slots[0].scatter.figure,
            "panel0_scatter_img_src": self._slots[0].scatter._image_source,
            "panel0_scatter_state":   self._slots[0].scatter._state_source,
            "panel0_scatter_layout":  self._slots[0].scatter.layout,
            # Info block Divs (info_panel.py) that doPlot()'s response
            # writes text into.  None of these get a comm.send of their
            # own; the response applies to them here, same pattern as
            # image_source above.  Visibility is derived by each block's
            # own js_on_change hooks.
            # Cursor readouts: reset when their panel is replotted (see
            # the response handler).  Still written by the hover callback
            # otherwise.
            "panel0_raster_cursor":   self._slots[0].raster._info_div,
            "panel0_scatter_cursor":  self._slots[0].scatter._info_div,
            "panel1_raster_cursor":   self._slots[1].raster._info_div,
            "panel1_scatter_cursor":  self._slots[1].scatter._info_div,
            "cursor_placeholder":     CURSOR_PLACEHOLDER_HTML,
            "title_size_one":         TITLE_FONT_SIZE,
            "title_size_two":         TITLE_FONT_SIZE_TWO_LINE,
            "panel0_scatter_legend_content":   self._slots[0].scatter._legend_content,
            "panel0_scatter_colorbar_content": self._slots[0].scatter._colorbar_content,
            "panel0_raster_colorbar_content":  self._slots[0].raster._colorbar_content,
            "panel1_scatter_legend_content":   self._slots[1].scatter._legend_content,
            "panel1_scatter_colorbar_content": self._slots[1].scatter._colorbar_content,
            "panel1_raster_colorbar_content":  self._slots[1].raster._colorbar_content,
            "panel1_raster_fig":      self._slots[1].raster.figure,
            "panel1_raster_img_src":  self._slots[1].raster._image_source,
            "panel1_raster_state":    self._slots[1].raster._state_source,
            "panel1_raster_layout":   self._slots[1].raster.layout,
            "panel1_scatter_fig":     self._slots[1].scatter.figure,
            "panel1_scatter_img_src": self._slots[1].scatter._image_source,
            "panel1_scatter_state":   self._slots[1].scatter._state_source,
            "panel1_scatter_layout":  self._slots[1].scatter.layout,
            # Color-scaling control sync sources (colormap_sync,
            # 2026-11-18): one per set of controls, filled from each
            # panel's resp.panels[id].cmap.
            "panel0_raster_cmap_sync":  [m for m in getattr(self._slots[0].raster, "_cmap_sync", None) or [] if m is not None],
            "panel0_scatter_cmap_sync": list(getattr(self._slots[0].scatter, "_cmap_sync", None) or []),
            "panel1_raster_cmap_sync":  [m for m in getattr(self._slots[1].raster, "_cmap_sync", None) or [] if m is not None],
            "panel1_scatter_cmap_sync": list(getattr(self._slots[1].scatter, "_cmap_sync", None) or []),
        }

        # Plot ▶ plots what is ticked: any iteration ends
        # (iteration_subset.py).  Reload keeps it.
        plot_js = CustomJS(
            args=_plot_js_args,
            code=_do_plot_js + "cvIterClearAll(spw_src, ant_src, bl_src); cvScanEnd(); doPlot(false);",
        )
        # A change of the ticks -- a click, the text box, ✱, a grid
        # drill-down -- ends that axis's iteration.
        for _src, _axis in ((self._spw_source, "spw"), (self._antenna_source, "antenna"),
                            (self._baseline_source, "baseline")):
            _src.selected.js_on_change("indices", CustomJS(
                args={"src": _src, "axis": _axis}, code=_itsub.END_ON_TICK_CHANGE_JS))
        reload_js = CustomJS(
            args=_plot_js_args,
            code=_do_plot_js + "doPlot(true);",
        )
        plot_btn.js_on_click(plot_js)
        reload_btn.js_on_click(reload_js)
        # Each gear column's Plot ▶ (issue #50) IS the toolbar's: the same
        # CustomJS -- one doPlot, the same payload (every panel, the
        # sidebar's selection), so the two cannot behave differently --
        # and the same look: green / orange (pending) and disabled while a
        # Plot is out follow the toolbar's button.
        for _gp in self._gear_plot_btns:
            _gp.js_on_click(plot_js)
        if self._gear_plot_btns:
            _mirror = CustomJS(
                args={"src": plot_btn, "dst": list(self._gear_plot_btns)},
                code="for (const b of dst) { b.button_type = src.button_type; "
                     "b.disabled = src.disabled; }")
            plot_btn.js_on_change("button_type", _mirror)
            plot_btn.js_on_change("disabled", _mirror)

        # Store for use in _preset_js callbacks
        self._do_plot_js   = _do_plot_js
        self._plot_js_args = _plot_js_args
        self._attach_plot_pending(plot_btn, _plot_js_args)

        # ---- Iteration: Prev/Next, wired to the sidebar's own Field/SPW
        # controls (I-1, Phase 2.5) ------------------------------------- #
        #
        # Placed here, after self._do_plot_js/_plot_js_args exist, for the
        # same reason _preset_js below is: Prev/Next reuse doPlot() itself
        # rather than duplicating the send logic a fourth time (kickoff
        # §3). The mechanism: mutate field_sel.value (Field) or
        # spw_src.selected.indices (SPW) to the stepped value, then call
        # the exact same doPlot(false) Plot ▶ uses. doPlot() always reads
        # field_sel.value and spw_src.selected.indices at send time
        # regardless of which one changed, so the *other*, unmutated axis
        # is resent unchanged -- the "omit the non-animated axis's key"
        # behaviour the kickoff describes falls out of reusing doPlot()
        # as-is, with no new "hold fixed" flag or partial-message shape
        # needed on either side (kickoff §3's "don't invent a parallel
        # one").
        #
        # Wraps at the ends (does not clamp) -- the design choice the
        # kickoff asked to be made and stated explicitly (§1). Index
        # arithmetic lives in iteration_step.py, shared with Python via a
        # golden-table parity test (test_iteration_step.py) rather than
        # written inline here a second time -- see that module's
        # docstring for why a Python copy exists even though only the JS
        # copy is on this feature's critical path.
        #
        # Two revisions since I-1's first cut, both from live-MS testing
        # feedback, documented in the implementation plan's Phase 2.5
        # section:
        #
        # 1. A single toolbar "Animate: <axis>" selector (first a
        #    RadioButtonGroup, briefly a Select) chose which of
        #    field_sel/spw_src Prev/Next acted on. Dropped entirely: the
        #    buttons now live beside field_row / the SPW section heading
        #    in the *sidebar* (self._field_prev_btn/_next_btn,
        #    self._spw_prev_btn/_next_btn -- constructed in
        #    _build_sidebar(), wired here once self._do_plot_js exists,
        #    the same split every other sidebar-reaching toolbar control
        #    already uses). Which widget a press acts on is no longer a
        #    mode to track or display anywhere -- it's simply whichever
        #    pair was clicked -- and the toolbar's iteration footprint is
        #    now zero rather than growing with every future axis (I-2
        #    Polarization, I-3 Antenna/Baseline/Scan/Time each just need
        #    their own pair beside their own sidebar control, exactly
        #    this shape, with no toolbar change at all). This also
        #    resolves the toolbar-width concern the Select revision only
        #    partially addressed.
        # 2. Per-axis Prev/Next are now disabled at construction (see
        #    _build_sidebar()) when that axis has ≤1 item, rather than
        #    only guarded at click time -- a real single-SPW MS (I-1's
        #    live testing) made "visibly disabled" clearly better than
        #    "silently does nothing when clicked".
        #
        # Consistency across panels (raised in live-MS testing): Field/
        # SPW are not per-panel state. _handle_plot() builds exactly one
        # SelectionSpec per request (self._selection = self._build_
        # selection(), ~L2514) and assigns the *same object* to every
        # panel (self._all_panels) before either panel re-renders — so a
        # Prev/Next press is structurally guaranteed to move both panels
        # together, raster and scatter alike, regardless of which kind
        # is active in which slot. There is no code path where one panel
        # could see a field/SPW change and the other not.
        _iterate_field_js = STEP_INDEX_JS + """
function doIterateField(delta) {
    // options[0] is the ("", "All fields") sentinel -- not itself a
    // steppable position, same exclusion _field_iteration_position()
    // applies on the Python side (status-bar readout) and meta.fields
    // applies for the count iteration_step.step_index() receives.
    const names = field_sel.options.slice(1).map(o => o[0]).filter(v => v.indexOf(",") < 0);""" + \
    _iter_guard_js("names.length", "field") + """
    const cur = names.indexOf(field_sel.value);
    const idx = stepIterationIndex(cur === -1 ? null : cur, names.length, delta, true);
    if (idx === null) return;
    field_sel.value = names[idx];
}
"""
        _iterate_spw_js = STEP_INDEX_JS + _itsub.ITER_SUBSET_JS + """
function doIterateSpw(delta) {
    // SPW is a DataTable (row-selection), not a dropdown -- see
    // _parse_spw_string's docstring for why (non-contiguous ids / bare
    // names). spw_src.data['ident'] is the full ordered meta.spws list,
    // already on the client with nothing further to fetch. Stepping
    // always narrows to exactly one selected row -- the same mechanism
    // a manual single-SPW pick already uses correctly (kickoff §3) --
    // even if multiple rows happen to be checked when Prev/Next is
    // pressed; the lowest checked index is used as the "current"
    // reference point in that case.
    const idents = spw_src.data['ident'] || [];""" + \
    _iter_guard_js("idents.length", "spectral window") + """
    // The ▶ steps: through the ticked SPWs when two or more are ticked,
    // else through all, the tick moving with it (iteration_subset.py).
    if (cvIterSubsetStep(spw_src, 'spw', idents.map((_, i) => i), delta)) return;
    const sel = spw_src.selected.indices || [];
    const cur = sel.length ? Math.min.apply(null, sel) : null;
    const idx = stepIterationIndex(cur, idents.length, delta, true);
    if (idx === null) return;
    spw_src.selected.indices = [idx];
}
"""
        # Antenna and Baseline (tables, 2026-10).  Both are DataTables
        # now, so -- like SPW -- the full ordered list is already on the
        # client in the table's own source and stepping is a change of
        # selected.indices.  The function bodies live in
        # antenna_baseline_select.py so that tests run the shipped
        # strings under node rather than a transcription; they read
        # ant_src / bl_src from _plot_js_args.  (Before the tables, the
        # antenna axis was a free-text box and its name list had to be
        # embedded here as a JSON literal.)
        _iterate_antenna_js = STEP_INDEX_JS + _itsub.ITER_SUBSET_JS + _abs.iterate_antenna_js(
            _iter_guard_js("names.length", "antenna"))
        _iterate_baseline_js = STEP_INDEX_JS + _itsub.ITER_SUBSET_JS + _abs.iterate_baseline_js(
            _iter_guard_js("cand.length", "baseline"))
        # kept for the grid's Play (gridplot, 2026-11-13: with every cell on
        # one page, Play steps these; _wire_grid)
        _iterate_scan_js = STEP_INDEX_JS + _SCAN_TEXT_JS + _scanit.SCAN_ITER_JS
        self._iterate_js = {"field": _iterate_field_js, "spw": _iterate_spw_js,
                            "antenna": _iterate_antenna_js,
                            "baseline": _iterate_baseline_js,
                            "scan": _iterate_scan_js}
        # .wire() (see _IterButtons) assembles each button's CustomJS
        # from these bodies + self._do_plot_js exactly the way the
        # hand-written js_on_click() calls this replaced did -- the
        # only thing that moved is who writes the boilerplate.
        # ✱ (2026-11-11): all of the axis again, plotted at once.  SPW's
        # "all" is every row ticked (as at the start); Antenna's and
        # Baseline's is nothing ticked (the tables' own rule).
        _all_ab = "ant_src.selected.indices = []; bl_src.selected.indices = [];"
        self._field_iter.wire(self._plot_js_args, self._do_plot_js,
                              _iterate_field_js, "doIterateField",
                              all_js="field_sel.value = '';")
        self._spw_iter.wire(self._plot_js_args, self._do_plot_js,
                            _iterate_spw_js, "doIterateSpw",
                            all_js="spw_src.selected.indices = "
                                   "(spw_src.data['ident'] || []).map((_, i) => i);")
        self._antenna_iter.wire(self._plot_js_args, self._do_plot_js,
                                _iterate_antenna_js, "doIterateAntenna", all_js=_all_ab)
        self._baseline_iter.wire(self._plot_js_args, self._do_plot_js,
                                 _iterate_baseline_js, "doIterateBaseline", all_js=_all_ab)
        # ✱ for Scan: back to all of the box's scans (the stepping ends).
        self._scan_iter.wire(self._plot_js_args, self._do_plot_js,
                             _iterate_scan_js, "doIterateScan", all_js="cvScanEnd();")
        self._wire_tick_text_inputs()

        # Rule 3 (§3.1c of the plan): superseded by the sidebar move.
        # I-1's toolbar-resident controls (RadioButtonGroup, then
        # Select) correctly concluded no _THEME_RESTYLE_JS entry was
        # needed, because the *toolbar* area is never restyled either
        # way — Button/RadioButtonGroup there rely on Bokeh's own
        # button_type coloring and that was already fine in both
        # themes. That precedent stopped applying the moment these four
        # buttons moved into the *sidebar*: unthemed default Buttons
        # sitting directly beside themed Select/DataTable widgets is
        # exactly the light/dark mismatch reported from a real screen
        # (buttons staying pale in dark mode). Fixed at construction —
        # see field_prev_btn/field_next_btn/spw_prev_btn/spw_next_btn
        # above, each `stylesheets=[dark, self._icon_btn_css]` — and
        # all four are in self._theme_restyle_args["widgets"] below, so
        # stylesheets[0] (color) follows the toggle exactly like every
        # other themed sidebar widget; stylesheets[1] (_ICON_BTN_CSS,
        # sizing only) is deliberately never touched by that loop — see
        # _ICON_BTN_CSS's own comment for why.


        # ---- Layout (unified — replaces the former separate mode +
        # layout toggles as of July 29 2026) -------------------------------- #
        # "One" reuses side_container (pos0_layout visible, pos1_layout
        # hidden within it) rather than a third container — a hidden
        # LayoutDOM child in a Bokeh row/column is removed from the render
        # flow, so no extra widget is needed for the single-panel case.
        # (layout_rbg itself is constructed above, next to Plot/Reload:
        # doPlot()'s response handler needs to read it, and Plot's args
        # dict is built before this point.)

        # --- Export PNG ------------------------------------------------ #
        export_btn = Button(label="Export PNG", button_type="default",
                            width=104)
        export_btn.js_on_click(CustomJS(
            args={
                "ctrl": ctrl,
                "ids":  ids,
                "slot0_raster_fig":     self._slots[0].raster.figure,
                "slot0_raster_layout":  self._slots[0].raster.layout,
                "slot0_scatter_fig":    self._slots[0].scatter.figure,
                "slot0_scatter_layout": self._slots[0].scatter.layout,
                "slot1_raster_fig":     self._slots[1].raster.figure,
                "slot1_raster_layout":  self._slots[1].raster.layout,
                "slot1_scatter_fig":    self._slots[1].scatter.figure,
                "slot1_scatter_layout": self._slots[1].scatter.layout,
                "display_order_source": self._display_order_source,
                "layout_rbg":  layout_rbg,
                "notify_div":  self._notify_div,
                "grid_key":    self._grid_view.key if self._grid_view else "",
                # Index of each (slot, kind) panel in _all_panels, so the
                # message can name panels the way the handler indexes them.
                "panel_index": {
                    "0raster":  self._all_panels.index(self._slots[0].raster),
                    "0scatter": self._all_panels.index(self._slots[0].scatter),
                    "1raster":  self._all_panels.index(self._slots[1].raster),
                    "1scatter": self._all_panels.index(self._slots[1].scatter),
                },
            },
            code="""
// Grid (gridplot G2): the page as the grid's Save PNG writes it.
if (layout_rbg.active === 3) {
    if (window.__cvGrid && window.__cvGrid[grid_key]) window.__cvGrid[grid_key].save();
    return;
}
// Collect the state only the browser has.  With no Bokeh server the
// figures' ranges, the layout radio and the panel order are all
// CustomJS-mutated and never reach Python, so an export driven purely
// from Python-side state would render the *unzoomed* full extent in the
// default layout.  Everything else -- axes, selection, scaling,
// palettes, cached aggregations -- Python already holds and is
// deliberately not sent.
const order = (display_order_source.data['order'] || [[0, 1]])[0];
const kinds = [
    slot0_raster_layout.visible ? 'raster' : 'scatter',
    slot1_raster_layout.visible ? 'raster' : 'scatter',
];
const figs = [
    kinds[0] === 'raster' ? slot0_raster_fig : slot0_scatter_fig,
    kinds[1] === 'raster' ? slot1_raster_fig : slot1_scatter_fig,
];
const shown = [
    slot0_raster_layout.visible || slot0_scatter_layout.visible,
    slot1_raster_layout.visible || slot1_scatter_layout.visible,
];

// Display order, so the exported grid matches what the user sees after
// a Swap rather than slot order.
const panels = [];
for (let k = 0; k < order.length; k++) {
    const slot = order[k];
    if (!shown[slot]) continue;               // "One" mode hides a slot
    const f = figs[slot];
    panels.push({
        panel: panel_index[String(slot) + kinds[slot]],
        viewport: [f.x_range.start, f.x_range.end,
                   f.y_range.start, f.y_range.end],
        // On-screen size.  The layout JS resizes the figures for One /
        // Side / Over-Under (full_w, side_w, panel_h, over_h) and those
        // assignments never reach Python, so without this the export
        // uses the construction-time canvas and a wide One-mode panel
        // comes out square.
        size: [f.inner_width || f.width, f.inner_height || f.height],
    });
}
if (panels.length === 0) { return; }

// Translate the layout vocabulary here, so no layout string crosses the
// wire -- the compositor takes only (nrows, ncols).
const active = layout_rbg.active;
let nrows = 1, ncols = panels.length;
if (panels.length > 1 && active === 2) { nrows = 2; ncols = 1; }

notify_div.text = "<i>Exporting…</i>";
ctrl.send(ids['export'], {panels: panels, nrows: nrows, ncols: ncols,
                          layout: ['one', 'side', 'over'][active],
                          sizes: window.__cvSizeSpec ? window.__cvSizeSpec() : null},
    function(resp) {
        if (!resp) { notify_div.text = ""; return; }
        if (resp.status !== 'ok') {
            notify_div.text = "<b>Export failed:</b> " +
                              (resp.message || 'unknown error');
            return;
        }
        // Report the absolute server-side path: there is no save dialog
        // without a Bokeh server, and in JupyterLab-over-SSH the file
        // lands on a different machine from the browser.
        notify_div.text = "Wrote <code>" + resp.path + "</code>";
    });
"""))
        self._export_btn = export_btn


        layout_js = CustomJS(
            args={
                # Swap follow-on fix (added 2026-08-03): all four
                # slot-kind fig/layout objects plus the live display-order
                # tracker, replacing the construction-time-fixed
                # _pos0_slot/_pos1_slot-derived args (correct only until
                # the swap feature — added the same day — could actually
                # move either slot into either position at runtime).
                # Mirrors the kind-resolution fix from 2026-08-02 exactly
                # (determine at click time, don't assume from
                # construction) — this closes the equivalent gap for
                # *position* instead of *kind*, the "One" mode sizing
                # issue flagged when the swap was first discussed.
                "slot0_raster_fig":     self._slots[0].raster.figure,
                "slot0_raster_layout":  self._slots[0].raster.layout,
                "slot0_scatter_fig":    self._slots[0].scatter.figure,
                "slot0_scatter_layout": self._slots[0].scatter.layout,
                "slot1_raster_fig":     self._slots[1].raster.figure,
                "slot1_raster_layout":  self._slots[1].raster.layout,
                "slot1_scatter_fig":    self._slots[1].scatter.figure,
                "slot1_scatter_layout": self._slots[1].scatter.layout,
                "display_order_source": self._display_order_source,
                "side_container": None,    # patched in after _build_plot_area
                "over_container": None,    # patched in after _build_plot_area
                "side_w":         side_w,
                "full_w":         full_w,
                "panel_h":        panel_h,
                "over_h":         over_h,
                "pref_src":       self._pref_source,
                # Group 3 piece 3 / Chunk 1 (added 2026-07-31): points at
                # the per-slot widgets now (panel0 = slot A = raster,
                # panel1 = slot B = scatter — same fixed assumption
                # presets use) rather than the old global ry_sel/rx_sel/
                # sx_sel/sy_sel, which piece 2 (2026-07-31) removed
                # entirely — nothing wrote to them anymore as of Chunk 1,
                # so reading them here would have silently built
                # preference keys from stale, frozen values.
                "ry_sel": self._panel_axis_widgets[self._slots[0].id]["raster"]["y_sel"],
                "rx_sel": self._panel_axis_widgets[self._slots[0].id]["raster"]["x_sel"],
                "sx_sel": self._panel_axis_widgets[self._slots[1].id]["scatter"]["x_sel"],
                "sy_sel": self._panel_axis_widgets[self._slots[1].id]["scatter"]["y_sel"],
            },
            code="""
const val  = cb_obj.active;   // 0=one, 1=side, 2=over, 3=grid
const one  = (val === 0);
const over = (val === 2);
// Grid (gridplot G2): the grid instead of the panels.  Its page is what
// the last Plot in Grid drew; Plot draws it again.
if (window.__cvGridLayout) window.__cvGridLayout(val === 3);
if (val === 3) return;

// Which SLOT is currently in the primary/first screen position — read
// from the live swap tracker, not assumed from construction-time slot
// indices, since a swap (added 2026-08-03) can have moved either slot
// into either position since the page loaded. This is the "One" mode
// sizing gap flagged when the swap feature was first discussed, closed
// here as part of the same change that introduces the swap itself.
const order = display_order_source.data['order'][0];
const pos0_is_slot0 = (order[0] === 0);

const pos0_raster_fig     = pos0_is_slot0 ? slot0_raster_fig     : slot1_raster_fig;
const pos0_raster_layout  = pos0_is_slot0 ? slot0_raster_layout  : slot1_raster_layout;
const pos0_scatter_fig    = pos0_is_slot0 ? slot0_scatter_fig    : slot1_scatter_fig;
const pos0_scatter_layout = pos0_is_slot0 ? slot0_scatter_layout : slot1_scatter_layout;
const pos1_raster_fig     = pos0_is_slot0 ? slot1_raster_fig     : slot0_raster_fig;
const pos1_raster_layout  = pos0_is_slot0 ? slot1_raster_layout  : slot0_raster_layout;
const pos1_scatter_fig    = pos0_is_slot0 ? slot1_scatter_fig    : slot0_scatter_fig;
const pos1_scatter_layout = pos0_is_slot0 ? slot1_scatter_layout : slot0_scatter_layout;

// Which kind is CURRENTLY showing at each (now correctly resolved)
// position — same "check .visible" pattern already used by Cancel and
// doPlot()'s response handler, unchanged from the 2026-08-02 fix.
const pos0_fig    = pos0_raster_layout.visible ? pos0_raster_fig    : pos0_scatter_fig;
const pos0_layout = pos0_raster_layout.visible ? pos0_raster_layout : pos0_scatter_layout;
// A slot "One" hid shows neither: the kind it showed was recorded then.
const pos1_hidden = !pos1_raster_layout.visible && !pos1_scatter_layout.visible;
const pos1_raster = pos1_hidden
    ? ((window.__cvHiddenKind || {})[pos1_raster_layout.id] || 'scatter') === 'raster'
    : pos1_raster_layout.visible;
const pos1_fig    = pos1_raster ? pos1_raster_fig    : pos1_scatter_fig;
const pos1_layout = pos1_raster ? pos1_raster_layout : pos1_scatter_layout;

// "one" always shows whatever's in the primary/first screen position,
// not "the raster panel" specifically (positional, not kind-based).
pos0_layout.visible  = true;
if (one && (pos1_raster_layout.visible || pos1_scatter_layout.visible)) {
    // What the hidden slot shows when Swap brings it back (swap_js).
    window.__cvHiddenKind = window.__cvHiddenKind || {};
    window.__cvHiddenKind[pos1_raster_layout.id] = pos1_raster_layout.visible ? 'raster' : 'scatter';
}
pos1_layout.visible  = !one;

side_container.visible = !over;   // covers both "one" and "side"
over_container.visible =  over;

// row_height / column_width (2026-10-13): window.__cvApplySizes (_SIZES_JS)
// keeps the sizes the user chose; the fixed sizes are the fallback.
if (window.__cvApplySizes) { window.__cvApplySizes(); } else {
    if (one) {
        pos0_fig.width  = full_w;
        pos0_fig.height = panel_h;
    } else if (over) {
        pos0_fig.width   = full_w;
        pos1_fig.width  = full_w;
        pos0_fig.height  = over_h;
        pos1_fig.height = over_h;
    } else {
        pos0_fig.width   = side_w;
        pos1_fig.width  = side_w;
        pos0_fig.height  = panel_h;
        pos1_fig.height = panel_h;
    }
}

// Persist preference (side vs. over) — unchanged from before, "one"
// doesn't participate since there's nothing to arrange with one panel.
if (!one && val !== 3) {
    const key   = [ry_sel.value, rx_sel.value, 'AMPLITUDE',
                   sx_sel.value, sy_sel.value].join(':');
    const prefs = JSON.parse(pref_src.data['prefs'][0]);
    prefs[key]  = over ? 'over' : 'side';
    pref_src.data = {prefs: [JSON.stringify(prefs)]};
}
""",
        )
        layout_rbg.js_on_change("active", layout_js)

        # Store layout_js so _build_plot_area can patch container refs
        self._layout_js = layout_js

        # ---- Preset buttons ----------------------------------------------- #
        # One button per _PRESET_BUTTONS entry (2026-10-07: a table, now
        # that there are eight).  Narrow, so the row still fits.
        preset_btns = {
            name: Button(label=label, button_type="default", width=width)
            for name, label, width, _help in _PRESET_BUTTONS
        }

        def _preset_js(preset_name: str) -> CustomJS:
            ry, rx, rq, sx, sy, pl = _PRESETS[preset_name]
            # Presets always show both panels (never "one") — index 1=side,
            # 2=over on the unified layout_rbg (0 is reserved for "one").
            active_layout = 1 if pl == "side" else 2
            args = {
                **self._plot_js_args,
                "layout_rbg":      layout_rbg,
                "active_layout":   active_layout,
                "pin_cb":          self._pin_layout_cb,
                # Group 3 piece 3, Chunk 2 follow-on fix (added
                # 2026-08-02): presets always force pos0=raster/
                # pos1=scatter (their own fixed assumption, unchanged —
                # see the kind_switch.active lines below), so unlike
                # layout_js above they can reference the target fig/
                # layout directly rather than needing to check which is
                # currently showing. But the *other* kind (whichever was
                # actually showing before this preset ran) also needs
                # explicit args now, to hide it — the old code only set
                # the target layout's .visible = true without touching
                # the other one, so if the user had switched a slot away
                # from the preset's assumed kind, both could briefly
                # appear stacked until doPlot()'s async response settled
                # things a moment later. Fixed to set the complete
                # correct end-state synchronously instead.
                "pos0_raster_fig":     _pos0_slot.raster.figure,
                "pos0_raster_layout":  _pos0_slot.raster.layout,
                "pos0_scatter_layout": _pos0_slot.scatter.layout,
                "pos1_scatter_fig":    _pos1_slot.scatter.figure,
                "pos1_scatter_layout": _pos1_slot.scatter.layout,
                "pos1_raster_layout":  _pos1_slot.raster.layout,
                "side_container":  None,
                "over_container":  None,
                "side_w":          side_w,
                "full_w":          full_w,
                "panel_h":         panel_h,
                "over_h":          over_h,
            }

            # Part 6 (2026-09): the scatter's colorize mode (Continuous /
            # Categorical / Statistical) is staged in each layer's
            # mode_group and read by doPlot() below, so a preset sets it
            # the same way it sets the axis selects. "zscore" puts every
            # scatter layer in Statistical (colored by per-baseline
            # Z-Score, threshold-scaled by default -- see
            # _make_scatter_layers); every OTHER preset reverts a layer
            # that is still Statistical back to Continuous, so the mode
            # can't leak from the zscore preset into vplot/radplot/
            # waterfall. A layer in Categorical is left exactly as it
            # is for every preset, unchanged from before. Guarded like
            # the axis-select sync: a failure here must never abort the
            # preset's own doPlot().
            if preset_name == "zscore":
                colorize_mode_js = """
try {
    panel1_colorize_handles.forEach(function(h) { h.mode_group.active = 2; });
} catch(e) { console.warn('preset colorize-mode sync failed:', e); }
"""
            elif preset_name in _PRESET_COLORIZE:
                # uvcoverage (2026-12): Categorical by the preset's axis on
                # every layer.  One statement per try, as for the axis
                # selects: a widget of a never-opened gear tab throws on
                # a change, and must not stop the rest.
                colorize_mode_js = f"""
try {{
    panel1_colorize_handles.forEach(function(h) {{
        try {{ h.mode_group.active = 1; }} catch(e) {{}}
        try {{ h.axis_select.value = '{_PRESET_COLORIZE[preset_name]}'; }} catch(e) {{}}
    }});
}} catch(e) {{ console.warn('preset colorize-mode sync failed:', e); }}
"""
            else:
                colorize_mode_js = """
try {
    panel1_colorize_handles.forEach(function(h) {
        if (h.mode_group.active === 2) { h.mode_group.active = 0; }
    });
} catch(e) { console.warn('preset colorize-mode sync failed:', e); }
"""

            # The phase-rms presets also reset the slope / window controls
            # of both gear tabs (see _PRESETS_RESET_STAT).  One statement
            # per try: a Select whose tab was never opened throws on a
            # value change (see the axis selects below) and must not
            # stop the others being set.
            stat_reset_js = ""
            if preset_name in _PRESETS_RESET_STAT:
                stat_reset_js = "".join(
                    f"try {{ {w}.value = '{v}'; }} catch(e) {{}}\n"
                    for w, v in (("panel0_rd_sel", "remove"),
                                 ("panel0_rt_sel", "auto"),
                                 ("panel0_rc_sel", "off"),
                                 ("panel1_sd_sel", "remove"),
                                 ("panel1_st_sel", "auto"),
                                 ("panel1_sc_sel", "off")))
            stat_reset_js += "".join(
                f"try {{ {w}.value = '{v}'; }} catch(e) {{}}\n"
                for w, v in _PRESET_SETS.get(preset_name, ()))

            # In Grid (gridplot G3) the preset sets the grid's own panel --
            # its raster -- and nothing else: Panels A and B keep theirs.
            grid_sets = [("ry", ry.name), ("rx", rx.name), ("rq", rq.name)]
            if preset_name in _PRESETS_RESET_STAT:
                grid_sets += [("rd", "remove"), ("rt", "auto"), ("rc", "off")]
            grid_sets += [(w[len("panel0_"):-len("_sel")], v)
                          for w, v in _PRESET_SETS.get(preset_name, ())
                          if w.startswith("panel0_r")]
            grid_js = "".join(f"try {{ grid_tmpl.{k}.value = '{v}'; }} catch(e) {{}}\n"
                              for k, v in grid_sets)
            return CustomJS(
                args=args,
                code=self._do_plot_js + f"""
if (layout_rbg.active === 3 && grid_tmpl) {{
    try {{ grid_tmpl.kind.active = 0; }} catch(e) {{}}
{grid_js}    doPlot();
    return;
}}
""" + colorize_mode_js + f"""
// The preset's own layout, unless "Pin layout" is ticked (2026-10-10).
const lay = (pin_cb && pin_cb.active.length > 0) ? layout_rbg.active : active_layout;
layout_rbg.active      = lay;

// Presets' fixed target: pos0 = raster, pos1 = scatter. Set the complete
// end-state for both positions synchronously (both the target kind
// visible AND the other kind hidden), rather than only setting the
// target visible and leaving whatever was previously showing untouched
// until doPlot()'s async response settles it a moment later.
pos0_raster_layout.visible  = true;
pos0_scatter_layout.visible = false;
pos1_scatter_layout.visible = (lay !== 0);
pos1_raster_layout.visible  = false;

// Group 3 piece 3 / Chunk 1 (added 2026-07-31): presets set the
// per-slot widgets directly now (panel0 = slot A = raster, panel1 =
// slot B = scatter — presets' existing fixed assumption, unchanged).
// Also force each slot's kind switch to match, in case the user had
// switched either away before clicking a preset — otherwise doPlot()
// would read a stale switch position and send the wrong kind (or the
// wrong, untouched widgets) for what the preset actually intends.
// Setting .active here fires the same js_on_change listener a real
// click would, so each tab's visible config panel updates too.
panel0_kind_switch.active = 0;
panel1_kind_switch.active = 1;

// Wrapped (2026-09): a preset can set one of these Selects' .value
// before its containing gear tab has ever been opened -- gear tabs are
// hidden by default (see the Tabs construction above), and Bokeh only
// creates a hidden tab's child widget views lazily, on first reveal.
// SelectView._update_value() runs synchronously off this property
// change regardless of whether its view exists yet; when it doesn't,
// `this.input_el` is undefined and _update_value() throws
// (confirmed in a live debugger session: `vplot`/`waterfall` both set
// panel1_sx_sel.value = 'TIME', and neither preset ever opens panel1's
// scatter gear tab first). The model's own .value is still set
// correctly either way -- Bokeh initializes a widget's view from its
// model's current property values when that view is finally created,
// so opening the tab later still shows the right selection -- this
// try/catch only stops that view-sync attempt from throwing uncaught
// and aborting the rest of this preset's script (the layout-visibility
// toggle a few lines down would otherwise never run).
try {{
    panel0_ry_sel.value = '{ry.name}';
    panel0_rx_sel.value = '{rx.name}';
    panel0_rq_sel.value = '{rq.name}';
    panel1_sx_sel.value = '{sx.name}';
    panel1_sy_sel.value = '{sy.name}';
}} catch(e) {{ console.warn('preset axis-select sync failed:', e); }}
{stat_reset_js}

const over = (lay === 2);
side_container.visible = !over;
over_container.visible =  over;
if (window.__cvGridLayout) window.__cvGridLayout(lay === 3);
// row_height / column_width (2026-10-13): window.__cvApplySizes (_SIZES_JS)
// keeps the sizes the user chose; the fixed sizes are the fallback.
if (window.__cvApplySizes) {{ window.__cvApplySizes(); }} else {{
    if (lay === 0) {{
        pos0_raster_fig.width   = full_w;  pos0_raster_fig.height  = panel_h;
    }} else if (over) {{
        pos0_raster_fig.width   = full_w;  pos1_scatter_fig.width  = full_w;
        pos0_raster_fig.height  = over_h;  pos1_scatter_fig.height = over_h;
    }} else {{
        pos0_raster_fig.width   = side_w;  pos1_scatter_fig.width  = side_w;
        pos0_raster_fig.height  = panel_h; pos1_scatter_fig.height = panel_h;
    }}
}}

doPlot();
""",
            )

        def _pair_preset_js(preset_name: str) -> CustomJS:
            # HRS H6 slice 2: both positions scatter, Over / Under, the
            # same X; Amplitude on top (slot A), Phase below (slot B); the
            # preset's averaging in both gear tabs.  The selection is left
            # as it is: the views are read one baseline at a time, with
            # the Baseline / Antenna Prev / Next buttons.
            sx, at, ac = _PAIR_PRESETS[preset_name]
            y0, y1 = _PAIR_PRESET_Y
            args = {
                **self._plot_js_args,
                "layout_rbg":          layout_rbg,
                "pin_cb":              self._pin_layout_cb,
                "side_w":              side_w,
                "panel_h":             panel_h,
                "pos0_raster_layout":  _pos0_slot.raster.layout,
                "pos0_scatter_layout": _pos0_slot.scatter.layout,
                "pos0_scatter_fig":    _pos0_slot.scatter.figure,
                "pos1_raster_layout":  _pos1_slot.raster.layout,
                "pos1_scatter_layout": _pos1_slot.scatter.layout,
                "pos1_scatter_fig":    _pos1_slot.scatter.figure,
                "side_container":  None,
                "over_container":  None,
                "full_w":          full_w,
                "over_h":          over_h,
            }
            # One statement per try, as in _preset_js: a Select in a gear
            # tab that was never opened throws on a value change.
            sets = "".join(
                f"try {{ {w}.value = '{v}'; }} catch(e) {{}}\n"
                for w, v in (("panel0_sx_sel", sx.name), ("panel0_sy_sel", y0.name),
                             ("panel1_sx_sel", sx.name), ("panel1_sy_sel", y1.name),
                             ("panel0_sat_sel", at), ("panel0_sac_sel", ac),
                             ("panel1_sat_sel", at), ("panel1_sac_sel", ac)))
            return CustomJS(
                args=args,
                code=self._do_plot_js + f"""
// In Grid (gridplot G3) the preset sets the grid's own panel: a scatter,
// one scatter cell per baseline, antenna, ... (G3 item 3).
if (layout_rbg.active === 3 && grid_tmpl) {{
    try {{ grid_tmpl.kind.active = 1; }} catch(e) {{}}
    try {{ grid_tmpl.sx.value = '{sx.name}'; }} catch(e) {{}}
    try {{ grid_tmpl.sy.value = '{y0.name}'; }} catch(e) {{}}
    try {{ grid_tmpl.sat.value = '{at}'; }} catch(e) {{}}
    try {{ grid_tmpl.sac.value = '{ac}'; }} catch(e) {{}}
    doPlot();
    return;
}}
// A Statistical (Z-Score) coloring left by the Z-Score preset goes back
// to Continuous, as for every other preset; Categorical is left alone.
try {{
    panel0_colorize_handles.concat(panel1_colorize_handles).forEach(function(h) {{
        if (h.mode_group.active === 2) {{ h.mode_group.active = 0; }}
    }});
}} catch(e) {{ console.warn('preset colorize-mode sync failed:', e); }}
// Over / Under, unless "Pin layout" is ticked (2026-10-10).
const lay = (pin_cb && pin_cb.active.length > 0) ? layout_rbg.active : 2;
layout_rbg.active = lay;
pos0_raster_layout.visible  = false;
pos0_scatter_layout.visible = true;
pos1_raster_layout.visible  = false;
pos1_scatter_layout.visible = (lay !== 0);
panel0_kind_switch.active = 1;
panel1_kind_switch.active = 1;
{sets}
side_container.visible = (lay !== 2);
over_container.visible = (lay === 2);
if (window.__cvGridLayout) window.__cvGridLayout(lay === 3);
// row_height / column_width (2026-10-13): window.__cvApplySizes (_SIZES_JS)
// keeps the sizes the user chose; the fixed sizes are the fallback.
if (window.__cvApplySizes) {{ window.__cvApplySizes(); }} else {{
    if (lay === 0) {{
        pos0_scatter_fig.width  = full_w;  pos0_scatter_fig.height = panel_h;
    }} else if (lay === 2) {{
        pos0_scatter_fig.width  = full_w;  pos1_scatter_fig.width  = full_w;
        pos0_scatter_fig.height = over_h;  pos1_scatter_fig.height = over_h;
    }} else {{
        pos0_scatter_fig.width  = side_w;  pos1_scatter_fig.width  = side_w;
        pos0_scatter_fig.height = panel_h; pos1_scatter_fig.height = panel_h;
    }}
}}
doPlot();
""",
            )

        self._preset_js_objects = []
        self._preset_buttons = preset_btns
        for name, btn in preset_btns.items():
            js = (_pair_preset_js(name) if name in _PAIR_PRESETS
                  else _preset_js(name))
            self._preset_js_objects.append(js)
            btn.js_on_click(js)
        # Issue #55: the presets go to the View drawer (and the View menu);
        # the toolbar shows what is plotted.  Built here, before the theme
        # toggle, so its restyle list below includes their widgets.
        self._build_views(preset_btns)
        step_strip = self._build_step_strip()
        self._theme_slot = column(margin=(6, 0, 4, 0), styles={"max-height": "none"})
        self._layout_slot = column(margin=(4, 0, 8, 0), styles={"max-height": "none"})
        _vk = list(self._drawers["view"].children)
        _vk = _vk[:-2] + [self._theme_slot] + _vk[-2:]
        _i = _vk.index(self._views_col) + 1
        self._drawers["view"].children = _vk[:_i] + [self._layout_slot] + _vk[_i:]

        # ---- Dark / Light mode toggle ------------------------------------- #
        # The toggle's initial state must follow the constructor's
        # ``theme``.  It did not, and the result was the worst possible
        # combination: ``theme="light"`` selected light-conditioned
        # palettes while the chrome stayed dark, so the scatter's
        # light-ramp sparse end sat against a dark ground -- the exact
        # mismatch that costs ~2.5x contrast (see palettes.py), and the
        # panel rendered nearly black.
        #
        # The label is inverted by design: it names the mode the button
        # switches *to*, matching the CustomJS below, so in light mode it
        # reads "Dark".
        _light = (self._theme == "light")   # effective, not requested
        dark_btn = Toggle(
            label       = "🌙 Dark" if _light else "☀ Light",
            active      = _light,       # False = currently dark
            button_type = "default",
            width       = 78,
        )
        # The toolbar's plain buttons follow the theme like the drawers'
        # (Darrell, 2026-12-10: Reload, View and Help stayed white on the
        # dark page).  Plot ▶ keeps its green: it is the one to press.
        self._tb_help_btn = self._help_button(dark_btn)
        # Made here, before the theme's list of headings is handed over.
        _lay_head = Div(text="<b>Layout</b>", width=_SIDEBAR_WIDTH,
                        styles={"color": _SECTION_DARK, "font-size": "13px"},
                        tags=["section-label", "Layout"])
        self._section_divs.append(_lay_head)
        for _b in (reload_btn, self._view_menu, self._tb_help_btn):
            _b.stylesheets = [self._dark()] + list(_b.stylesheets or [])
        # Group 3 piece 2 (added 2026-07-31): flattened list of every
        # per-slot, per-kind axis widget + colormap widget, replacing the
        # old self._ry_select/_rx_select/_rq_select/_sx_select/_sy_select
        # + self._raster_cmap_widgets/_scatter_cmap_widgets references
        # (removed along with the global sections they belonged to).
        # Built explicitly rather than assumed covered by the shared
        # `dark` InlineStyleSheet instance these widgets were constructed
        # with — the toggle's JS mutates each listed widget's own
        # stylesheets[0].css directly, so anything not listed here
        # wouldn't get re-themed regardless of what object it shares.
        _all_axis_widgets = []
        _all_cmap_figs = []
        _all_cmap_icons = []
        _all_cmap_tables = []
        for slot in self._slots:
            for kind in ("raster", "scatter"):
                w = self._panel_axis_widgets[slot.id][kind]
                if kind == "raster":
                    _all_axis_widgets += [w["y_sel"], w["x_sel"], w["q_sel"],
                                          w["avg_sel"], w["detrend_sel"],
                                          w["twin_sel"], w["cwin_sel"],
                                          w["border_sel"],
                                          w["bcombine_sel"]]
                else:
                    _all_axis_widgets += [w["x_sel"], w["y_sel"],
                                          w["detrend_sel"], w["twin_sel"],
                                          w["cwin_sel"]]
                _all_axis_widgets += w["cmap_widgets"]
                _all_cmap_figs     += w["cmap_figs"]
                _all_cmap_icons    += w["cmap_icons"]
                _all_cmap_tables   += w["cmap_tables"]
        _all_axis_widgets.append(self._row_height_sel)   # toolbar, 2026-10-13

        # Panels that have an image source, and the sources themselves.
        # Both the toolbar args and _panel_image_payloads() iterate this
        # same index list, which is what keeps the two sides aligned.
        self._theme_img_panels = [
            i for i, pnl in enumerate(self._all_panels)
            if getattr(pnl, "_image_source", None) is not None
        ]
        _theme_img_srcs = [self._all_panels[i]._image_source
                           for i in self._theme_img_panels]

        # Captured so _apply_startup_theme() can hand the same models to
        # the same JS body -- one arg set, one code path.
        self._theme_restyle_args = {
                # All four panel figures/info-divs, not just the two
                # kind-active ones (Group 2 rework, 2026-07-31) — a
                # currently-inactive panel should already be in the
                # correct theme by the time it's shown, not caught in
                # Bokeh's raw default because the toggle never reached it.
                "figs":         [p.figure    for p in self._all_panels],
                # Cursor readout, categorical legend and color bar of every
                # panel: all three sit in the same info block and share its
                # background (the legend and color bar were missing here,
                # so they stayed dark in light mode).  The color bar's
                # text uses ``inherit``, so recoloring the Div is enough.
                "info_divs":    ([p._info_div for p in self._all_panels]
                                 + [p._legend_content for p in self._all_panels]
                                 + [p._colorbar_content for p in self._all_panels]),
                "sidebar":      self._sidebar_col,
                "status_div":   self._status_div,
                "notify_div":   self._notify_div,
                # The status area's own container: its fixed dark
                # background showed below the status line in light
                # mode (debug-0004).
                "status_col":   self._status_col,
                # Two light-mode gaps fixed 2026-08-03, found during
                # testing — neither was ever covered by any part of the
                # existing dark/light mechanism (the config-field hint
                # divs use plain .styles with a hardcoded dark-only
                # color, not stylesheets, so the generic `widgets` loop
                # below never reaches them; path_div's color is baked
                # into an inline HTML <span style=...> inside .text
                # itself, which no property-based recolor mechanism can
                # reach at all — it has to be regenerated, not restyled).
                "hint_divs":    self._hint_divs(),
                "path_div":         self._path_div,
                "source_basename":  os.path.basename(self._source_path),
                # _spw_table, not _spw_select: the latter is now a column
                # wrapping the label, the All/None row and the table, and
                # the restyle walks widgets rather than containers.
                "widgets":      [self._col_select, self._field_select,
                                 self._spw_table, self._corr_cbg,
                                 self._field_prev_btn, self._field_next_btn,
                                 self._spw_prev_btn, self._spw_next_btn,
                                 self._antenna_table, self._baseline_table,
                                 self._antenna_note, self._baseline_note,
                                 self._antenna_mode, self._antenna_text,
                                 self._baseline_text, self._spw_text,
                                 self._antenna_prev_btn, self._antenna_next_btn,
                                 self._baseline_prev_btn, self._baseline_next_btn]
                                + [it.all_btn for it in (self._field_iter, self._spw_iter,
                                                         self._antenna_iter,
                                                         self._baseline_iter)]
                                + list(getattr(self, "_grid_sidebar_widgets", []))
                                + _all_axis_widgets
                                + list(getattr(self, "_gear_theme_widgets", []))
                                # issue #55: the drawers' header, the views, the steppers
                                + [self._drawer_pin, self._drawer_close, layout_rbg, export_btn]
                                # the toolbar's plain buttons (Darrell, 2026-12-10:
                                # they stayed white in dark mode)
                                + [reload_btn, self._view_menu, self._tb_help_btn]
                                + ([self._flag_strip_pin] if getattr(self, "_flag_strip_pin", None) else [])
                                + list(self._view_buttons)
                                + [b for p in self._step_btns.values() for b in p]
                                + self._flags.themed_widgets(),
                # Colormap histogram figures + reset-button icons (added
                # to fix a reported light-mode gap: these previously had
                # dark colors hardcoded once at construction time in
                # colormap_controls() with nothing to ever change them).
                # Kept separate from `figs`/`widgets` above rather than
                # merged in, since the histogram deliberately uses a
                # dimmer background than the main panels' stark
                # black/white (so the plotted distribution stays
                # legible — see colormap_controls' own comments), and
                # icon color isn't reachable via `stylesheets` at all.
                "cmap_figs":    _all_cmap_figs,
                "cmap_icons":   _all_cmap_icons,
                # Each panel's gear column (issue #50): its background.
                "gear_cols":    list(self._panel_gear_cols.values()),
                # CSS content passed in from the Python-side constants
                # rather than duplicated as inline JS template literals
                # (which is what this replaced) -- single source of
                # truth, so a change to e.g. _DARK_WIDGET_CSS can't
                # silently drift out of sync with what the toggle
                # actually applies, and a new theme constant can't go
                # missing the way _LIGHT_TABS_CSS did before it existed.
                "dark_css":       _DARK_WIDGET_CSS,
                "light_css":      _LIGHT_WIDGET_CSS,
                "dark_tabs_css":  _DARK_TABS_CSS,
                # Section headings and the SPW table: both were styled
                # once at construction with no way to change them, so
                # they did not follow the theme (headings read as
                # disabled on light; the table stayed light-on-white on
                # dark).
                "section_divs":   self._section_divs,
                # Equation labels in the color-scaling controls
                # (2026-11-18): colored through Div.styles, see
                # _style_cmap_column.
                "cmap_text_divs":  list(getattr(self, "_cmap_text_divs", [])),
                "cmap_text_dark":  _CMAP_TEXT_DARK,
                "cmap_text_light": _CMAP_TEXT_LIGHT,
                "section_dark":   _SECTION_DARK,
                "section_light":  _SECTION_LIGHT,
                "spw_table":       self._spw_table,
                # Antenna / Baseline tables (2026-10): the same
                # [sidebar_css, table_css_dark/light] swap, in their own
                # _step('selection tables', ...) block.
                "selection_tables": [self._antenna_table, self._baseline_table],
                "sidebar_css":     self._sidebar_css,
                "table_css_dark":  self._table_css_dark,
                "table_css_light": self._table_css_light,
                # Part 5, 2026-09: colorize_controls()'s per-axis
                # checklist DataTables, flattened across every panel and
                # layer -- same [sidebar_css, table_css_dark/light] swap
                # as spw_table above, applied to each in its own
                # _step('colorize tables', ...) block (a list, unlike
                # spw_table's single instance).
                "colorize_tables": _all_cmap_tables,
                "light_tabs_css": _LIGHT_TABS_CSS,
                # For the p2j theme message appended to the restyle body.
                "ctrl":           ctrl,
                "ids":            ids,
                # Image sources, so the theme response can be applied.
                # Captured with their indices so _panel_image_payloads()
                # returns a list in exactly this order.
                "theme_img_srcs": _theme_img_srcs,
        }

        # Issue #55: Light / Dark is in the View drawer (Panels), not on
        # the toolbar, to leave the toolbar room for what is plotted.
        self._theme_slot.children = [self._hover(dark_btn, "tb_theme")]
        # Revision 2 (Darrell, 2026-12-10): the layout buttons, Row height
        # and Export PNG too -- set now and then, and the views set the
        # layout themselves; keys 1-4 still switch it.  The toolbar keeps
        # what is used all the time: Plot, Reload, what is plotted, View.
        layout_rbg.width = _SIDEBAR_WIDTH
        layout_rbg.stylesheets = [self._dark()] + list(layout_rbg.stylesheets or [])
        self._row_height_sel.width = _SIDEBAR_WIDTH
        export_btn.width = _SIDEBAR_WIDTH
        export_btn.stylesheets = [self._dark()] + list(export_btn.stylesheets or [])
        self._layout_slot.children = [
            _lay_head,
            self._hover(layout_rbg, "tb_layout"),
            self._hover(self._row_height_sel, "tb_row_height"),
            self._hover(export_btn, "tb_export")]
        self._export_btn = export_btn
        dark_btn.js_on_change("active", CustomJS(
            args=dict(self._theme_restyle_args),
            code="""
const light     = cb_obj.active;
""" + _THEME_RESTYLE_JS + """
cb_obj.label = light ? '\U0001f319 Dark' : '\u2600 Light';

// The Grid layout (gridplot G2): its chrome now, its cells once Python has
// the new palettes (the response below).
_step('grid', () => { for (const k in (window.__cvGrid || {})) window.__cvGrid[k].restyle(!light); });

// Tell Python, so the palettes follow.  The chrome above is JS-only;
// the ramps are resolved server-side and conditioned against the
// background, so without this the plot keeps ramps trimmed for the
// *previous* theme and the scatter becomes nearly unreadable.
// A SHADE-level refresh (refresh.py) -- no re-query, so this is fast
// enough to run on the click rather than deferring to Plot.
if (typeof ctrl !== 'undefined' && ctrl && ids && ids['theme']) {
    ctrl.send(ids['theme'], { theme: light ? 'light' : 'dark' },
        function(resp) {
            // Apply the re-shaded images.  Assigning image_source.data
            // in Python does nothing here -- no Bokeh server -- so the
            // handler returns them and the client installs them, the
            // same contract every other image-updating handler uses.
            if (resp && resp.status === 'ok')
                for (const k in (window.__cvGrid || {})) window.__cvGrid[k].redraw();
            if (!resp || resp.status !== 'ok' || !resp.images) return;
            if (typeof theme_img_srcs === 'undefined') return;
            var n = Math.min(resp.images.length, theme_img_srcs.length);
            for (var i = 0; i < n; i++) {
                var im = resp.images[i], src = theme_img_srcs[i];
                if (!im || !src) continue;      // deferred/blank panel
                src.data = {
                    image: [im.image],
                    x:     [im.x0],
                    y:     [im.y0],
                    dw:    [im.x1 - im.x0],
                    dh:    [im.y1 - im.y0],
                };
                src.change.emit();
            }
        });
}
""",
        ))

        # ---- Flag ⚑ / Unflag toolbar buttons removed -----------------------
        # Flagging now lives directly on each figure's own toolbar via the
        # FlagTool / FlagTool(flag=False) drag tools added in
        # VisibilityPlot._add_flag_tools() (see visibility_plot.py), rather
        # than as top-level stub buttons here. Pending-flag count is still
        # surfaced in the status bar via _update_status_bar()/_status_text().
        # When enable_flagging=False no such tools exist on either figure
        # and there is nothing here to disable/hide — this row simply has
        # no flagging-related controls in that case.
        # ---- Separators --------------------------------------------------- #
        def _sep():
            return Div(text="&nbsp;|&nbsp;", width=14,
                       styles={"line-height": "32px", "color": "#45475a"})

        # Help for every toolbar control goes to the status area, like
        # the sidebar's (2026-10-07; these were Bokeh tooltips, a second
        # kind of help in one application).
        # Issue #55: the presets are listed, grouped, in the View drawer,
        # and chosen from the View menu here; the toolbar has what is
        # plotted, with stepping, instead.
        self._install_hotkeys(plot_btn, layout_rbg)
        # Plot ▶ ends any iteration (iteration_subset.py): the chips follow.
        plot_btn.js_on_click(CustomJS(code=_STEP_SUMMARY_LATER_JS))
        return row(
            self._hover(plot_btn,   "tb_plot"),
            self._hover(reload_btn, "tb_reload"),
            _sep(),
            self._hover(step_strip, "tb_step"),
            _sep(),
            self._hover(self._view_menu, "tb_view"),
            _sep(),
            self._hover(self._tb_help_btn, "tb_help"),
            self._grid_nav,
            # A window too narrow for the whole row (a laptop, with the
            # Spectrum / Time series presets added, 2026-10-09) wraps it
            # onto a second line instead of cutting off its end.  The
            # padding keeps the last button of a line inside the window:
            # its own border sat 1-2 px past the edge, which gave the
            # whole page a horizontal scrollbar (2026-10-14).
            styles={"flex-wrap": "wrap", "padding-right": "6px",
                    "box-sizing": "border-box"},
        )

    # ---------------------------------------------------------------------- #
    # Views and the stepping strip (issue #55)                                #
    # ---------------------------------------------------------------------- #

    def _build_views(self, preset_btns: dict) -> None:
        """The presets as a grouped list in the View drawer, and the View
        menu on the toolbar that presses them.

        The buttons are the toolbar's former preset buttons, unchanged
        (their CustomJS, their status-area help); only where they sit
        moved.  The menu runs the chosen button's own callbacks, so a
        view behaves the same from either place, and both name the view
        last chosen.
        """
        from bokeh.models import Dropdown
        labels = {name: label for name, label, _w, _h in _PRESET_BUTTONS}
        grouped, seen = [], set()
        for title, names in _VIEW_GROUPS:
            names = [n for n in names if n in preset_btns]
            seen.update(names)
            if names:
                grouped.append((title, names))
        rest = [n for n in preset_btns if n not in seen]
        if rest:
            grouped.append(("Other", rest))

        # Revision 2 (Darrell, 2026-12-10): Bokeh's Dropdown did not close
        # on a second click.  Our own pop-up (_VIEW_MENU_JS) does, and it
        # starts with the views chosen recently, so one click gets back to
        # the view you were in before.
        self._view_menu = Button(label="View \u25be", width=150, button_type="default")
        self._view_menu.js_on_click(CustomJS(
            args={"uid": self._hotkey_scope_id},
            code="const m = (window.__cvViewMenuFor || {})[uid]; if (m) m.toggle();"))
        self._view_groups = grouped
        self._app_context.add_init_script(
            code=_VIEW_MENU_JS,
            args={"uid": self._hotkey_scope_id, "btns": dict(preset_btns),
                  "labels": labels, "groups": [[t, list(ns)] for t, ns in grouped],
                  "menu_btn": self._view_menu},
            description="View menu")
        dark = self._dark()
        kids = [Div(text="<b>Views</b>", stylesheets=[dark], width=_SIDEBAR_WIDTH,
                    styles={"color": _SECTION_DARK, "font-size": "13px"},
                    tags=["section-label", "Views"])]
        self._section_divs.append(kids[0])
        per_row = 3
        bw = (_SIDEBAR_WIDTH - 4 * per_row) // per_row
        for title, names in grouped:
            head = Div(text=title, width=_SIDEBAR_WIDTH,
                       styles={"color": "var(--cv-muted, #a6adc8)", "font-size": "11px"},
                       margin=(6, 0, 2, 5))
            kids.append(head)
            btns = []
            for name in names:
                btn = preset_btns[name]
                btn.width = bw
                btn.stylesheets = [dark] + list(btn.stylesheets or [])
                # The menu names the view last chosen, from either place,
                # and lists it under Recent.
                btn.js_on_click(CustomJS(
                    args={"uid": self._hotkey_scope_id, "name": name},
                    code="const m = (window.__cvViewMenuFor || {})[uid]; if (m) m.chosen(name);"))
                btns.append(self._hover(btn, f"preset_{name}"))
            for i in range(0, len(btns), per_row):
                kids.append(row(*btns[i:i + per_row], margin=(0, 0, 0, 0)))
        self._view_buttons = [preset_btns[n] for _t, ns in grouped for n in ns]
        self._views_col.children = kids

    def _install_hotkeys(self, plot_btn, layout_rbg) -> None:
        """The keyboard (issue #55): a small fixed set for the inner loop
        -- step, plot, undo, reach, layout, drawers -- after the AIPS
        habit of the same few keys meaning the same thing everywhere
        (visplot_issue55_layout_research.md §4).  ``?`` with nothing
        under the pointer shows the list (_HOTKEYS_JS).

        Every key presses an existing control's own callbacks, so a key
        does exactly what its button does.
        """
        def pair(it):
            return [it.prev_btn, it.next_btn] if it is not None else None
        w = getattr(self._flags, "_widgets", {}) if self._enable_flagging else {}
        args = dict(
            plot_btn=plot_btn, layout_rbg=layout_rbg,
            steps={"baseline": pair(self._baseline_iter),
                   "antenna": pair(self._antenna_iter),
                   "spw": pair(self._spw_iter),
                   "field": pair(self._field_iter)},
            undo=w.get("btn_undo"), redo=w.get("btn_redo"),
            reach_bl=w.get("reach_bl"), flag_bar=getattr(self, "_flag_strip_pin", None),
            owns_window=bool(self._owns_window),
            keys=[list(k) for k in _HOTKEYS],
            uid=self._hotkey_scope_id,
        )
        self._app_context.add_init_script(code=_HOTKEYS_JS, args=args,
                                          description="visplot keys")

    def _build_step_strip(self):
        """What is plotted, on the toolbar: one chip per selection axis
        (Field, SPW, Correlation, Scan, Antenna, Baseline) giving its
        current value, with ◀ ▶ for the axes the Data drawer steps.

        ◀ ▶ run the Data drawer's own Prev / Next buttons' callbacks
        (_IterButtons), so stepping from here is exactly stepping there.
        A chip's name opens the Data drawer.  The chips follow the
        selection widgets (_STEP_SUMMARY_JS on each one's change).
        """
        dark = self._dark()
        icon = self._icon_btn_css
        axes = (("field", "Field", self._field_iter),
                ("spw", "SPW", self._spw_iter),
                ("corr", "Corr", None),
                ("scan", "Scan", self._scan_iter),
                ("antenna", "Ant", self._antenna_iter),
                ("baseline", "BL", self._baseline_iter))
        self._step_chips = {}
        self._step_btns = {}
        parts = []
        for key, name, it in axes:
            chip = Div(text=f"<span class='cv-chip'>{name}</span>",
                       stylesheets=[InlineStyleSheet(css=_CHIP_CSS)],
                       margin=(0, 2, 0, 6), align="center")
            chip.tags = [name]
            self._step_chips[key] = chip
            parts.append(chip)
            if it is None:
                continue
            pair = []
            for delta, lab, src in ((-1, "◀", it.prev_btn), (1, "▶", it.next_btn)):
                b = Button(label=lab, button_type="default", disabled=src.disabled,
                           stylesheets=[dark, icon], margin=(0, 0, 0, 1),
                           **_IterButtons.BTN_DIMS)
                b.js_on_click(CustomJS(args={"src": src}, code="""
for (const cb of (src.js_event_callbacks['button_click'] || [])) cb.execute(src);
"""))
                pair.append(b)
            self._step_btns[key] = tuple(pair)
            parts += pair
        args = dict(chips=dict(self._step_chips),
                    field_sel=self._field_select, spw_src=self._spw_source,
                    corr_cbg=self._corr_cbg, scan_inp=self._scan_inp,
                    ant_src=self._antenna_source, bl_src=self._baseline_source,
                    uid=self._hotkey_scope_id)
        upd = CustomJS(code=_STEP_SUMMARY_LATER_JS)
        self._field_select.js_on_change("value", upd)
        self._corr_cbg.js_on_change("active", upd)
        self._scan_inp.js_on_change("value", upd)
        for src in (self._spw_source, self._antenna_source, self._baseline_source):
            src.selected.js_on_change("indices", upd)
            src.js_on_change("data", upd)
        for it in (self._field_iter, self._spw_iter, self._scan_iter,
                   self._antenna_iter, self._baseline_iter):
            for b in (it.prev_btn, it.next_btn, it.all_btn):
                b.js_on_click(upd)
        self._app_context.add_init_script(code=_STEP_SUMMARY_JS, args=args,
                                          description="what is plotted (toolbar)")
        return row(*parts, margin=(3, 0, 0, 0), align="center")

    # ---------------------------------------------------------------------- #
    # Plot area                                                                #
    # ---------------------------------------------------------------------- #

    def _build_plot_area(self):
        """Build both layout containers with linked cursor spans."""
        # Pan / zoom along X follows from one panel to the other while
        # both show the same X quantity (2026-10-09).  This used to be a
        # shared Range model, set here when the constructor's raster and
        # scatter X axes were equal -- and kept after either axis was
        # changed with Plot: setting the scatter's X to Time then set the
        # raster's Channel axis to time values, and the raster went
        # blank.  Now the link is checked on every change: only between
        # the panels on screen, only while their X axes carry the same
        # label (quantity and units).
        _x_sync = CustomJS(
            args={"entries": [{"fig": pn.figure, "state": pn._state_source,
                               "layout": pn.layout} for pn in self._all_panels]},
            code=_X_SYNC_JS)
        for pn in self._all_panels:
            pn.figure.x_range.js_on_change("start", _x_sync)
            pn.figure.x_range.js_on_change("end", _x_sync)

        # Group 3 piece 3, Chunk 2 (added 2026-07-31): both layout
        # objects (raster and scatter) for BOTH slots are now children of
        # side_container/over_container from construction, not just
        # whichever is currently active — visibility toggling (below)
        # selects which one is shown per slot, the same mechanism this
        # method already used for "One" mode's pos1_layout (a hidden
        # LayoutDOM child in a Bokeh row/column takes no space — proven
        # working before this chunk, not new machinery). This replaces
        # needing to reassign which object occupies a container position
        # when a slot's kind actually changes (doPlot()'s response
        # handler, not this method, does that toggling at runtime) —
        # simpler than swapping container.children entries, since the
        # "different object each time" case tabs.tabs needed doesn't
        # apply here: exactly two pre-built alternatives per slot, not an
        # open-ended list.
        #
        # Positional (Group 1 rework, 2026-07-31, still applies): WHICH
        # SLOT'S pair is in the primary/first position vs the
        # secondary/second is a screen-position concept
        # (self._slot_display_order), independent of which kind either
        # slot currently shows. self._pos0/self._pos1 still resolve
        # correctly through a kind change (they read slot.active, which
        # follows slot.kind) — used below only to decide "One" mode's
        # sizing target, not container membership anymore.
        pos0_slot = self._slots[self._slot_display_order[0]]
        pos1_slot = self._slots[self._slot_display_order[1]]

        # Stage 1a fixed roles, now positional rather than kind-based:
        # position 0 is always shown; position 1 only when layout != "one".
        # Previously this initial state was never set in Python at all —
        # mode="raster"/"scatter" only took visual effect after a user
        # interaction fired the (now-removed) mode_js listener, never on
        # first page load. Closed here as part of the same edit rather
        # than left for a separate pass, since it's the same code this
        # rewrite already has to touch.
        pos0_slot.raster.layout.visible  = (pos0_slot.kind == "raster")
        pos0_slot.scatter.layout.visible = (pos0_slot.kind == "scatter")
        pos1_slot.raster.layout.visible  = (
            self._layout != "one" and pos1_slot.kind == "raster")
        pos1_slot.scatter.layout.visible = (
            self._layout != "one" and pos1_slot.kind == "scatter")
        # Startup sizes (2026-10-13): row_height / column_width for the
        # layout, set on both kinds of each position as the layout buttons
        # do (panel_sizes).  "fit" starts at the layout's default height;
        # the browser fits it once the page is laid out (_SIZES_JS).
        from ..gridplot.panel_sizes import row_heights, column_widths, ROW_HEIGHT_DEFAULT
        _hs = [h if isinstance(h, int) else ROW_HEIGHT_DEFAULT[self._layout]
               for h in row_heights(self._row_height, self._layout)]
        _ws = column_widths(self._column_width, self._layout)
        for _pos, _slot in enumerate([pos0_slot, pos1_slot]):
            _h = _hs[min(_pos, len(_hs) - 1)] if self._layout == "over" else _hs[0]
            _w = _ws[min(_pos, len(_ws) - 1)] if self._layout == "side" else _ws[0]
            for _panel in (_slot.raster, _slot.scatter):
                _panel.figure.height = _h
                if _w is not None:
                    _panel.figure.width = _w
            self._panel_gear_cols[_slot.id].height = _h     # as _SIZES_JS

        # ---- Linked cursor Spans ----------------------------------------- #
        # Generalized to N panels (added 2026-07-31, closing the KNOWN GAP
        # flagged in Chunk 2 above). Previously kind-indexed
        # (self._raster/self._scatter, exactly 2 fixed roles) — degraded
        # once Chunk 2 allowed two rasters or two scatters at once, since
        # "the raster's span" stopped identifying a single panel.
        #
        # Revised design, confirmed in conversation: tracking is no
        # longer "raster syncs with scatter" but "any panel whose cursor
        # moved syncs with every *other* panel that shares at least one
        # matching axis dimension" — X-vs-X, X-vs-Y, Y-vs-X, and Y-vs-Y
        # are all independently checked, so a panel with two matching
        # dimensions correctly gets both its vertical and horizontal span
        # set, not just the first match found.
        #
        # Same "structural cost paid regardless of visibility" pattern as
        # decision 11/Group 2 (flag tools, register_select_callback, dark
        # styling — already applied to all four panel objects, not just
        # the two currently active): every panel gets its own span pair
        # unconditionally at construction, so a kind switch never needs
        # to create anything new at runtime, only decide whether to move
        # something that already exists.
        from bokeh.models import Span

        def _make_span(dim, color="#f38ba8"):
            return Span(location=float("nan"), dimension=dim,
                        line_color=color, line_width=1,
                        line_alpha=0.85, line_dash="dashed")

        # One descriptor per panel object (self._all_panels — all four,
        # not just the two currently active), built once here rather than
        # in __init__, since spans need a figure to attach to via
        # add_layout() and that's already guaranteed to exist by this
        # point regardless of construction order.
        _cursor_panels = []
        for panel in self._all_panels:
            vspan = _make_span("height")   # vertical span (tracks X)
            hspan = _make_span("width")    # horizontal span (tracks Y)
            panel.figure.add_layout(vspan)
            panel.figure.add_layout(hspan)
            _cursor_panels.append({
                "id": panel.vr_id, "fig": panel.figure,
                "vspan": vspan, "hspan": hspan,
                # x_runs / y_runs: an axis with its gaps closed
                # (PanelSpec, raster_grid.GapAxis.state(), #36).
                "state": panel._state_source,
            })

        cursor_src = self._cursor_source

        self._cursor_source.js_on_change("data", CustomJS(
            args={
                "cursor_src": cursor_src,
                "panels":     _cursor_panels,
            },
            code=GAP_AXIS_JS + """
const x      = cursor_src.data['x'][0];
const y      = cursor_src.data['y'][0];
const fig_id = cursor_src.data['fig'] ? cursor_src.data['fig'][0] : '';

// Reset every panel's spans first — same as before, just looped instead
// of four hardcoded lines.
for (const p of panels) {
    p.vspan.location = NaN;
    p.hspan.location = NaN;
}

// An axis with its gaps closed (debug-0003; runs-based since #36) is in
// closed coordinates, with "(gaps closed)" in its label: a cursor there
// is converted to the real value for the other panels, and a real value
// to the closed coordinate on a closed axis.  GapAxis.state() --
// [starts, lo, hi] -- per axis, or null; cvGapReal / cvGapPos are
// tick_format.GAP_AXIS_JS, which the tick labels use too.
const cells = (p, ax) => {
    const d = p.state && p.state.data;
    const c = d && d[ax + '_runs'];
    return (c && c[0]) || null;
};
const toReal = (c, v) => {
    if (!c) return v;
    const r = cvGapReal(c, v);
    return r === null ? NaN : r;      // a blank: no time
};
const toPos = (c, t) => {
    if (!c) return t;
    const u = cvGapPos(c, t);
    return u === null ? NaN : u;      // in a closed gap: not shown
};
const norm = (l) => (l || '').replace(' (gaps closed)', '');

if (x != null && !isNaN(x)) {
    let source = null;
    for (const p of panels) {
        if (p.id === fig_id) { source = p; break; }
    }

    if (source) {
        const sx_label = norm(source.fig.below.length ? source.fig.below[0].axis_label : '');
        const sy_label = norm(source.fig.left.length  ? source.fig.left[0].axis_label  : '');
        const rx = toReal(cells(source, 'x'), x);
        const ry = (y != null && !isNaN(y)) ? toReal(cells(source, 'y'), y) : NaN;

        for (const p of panels) {
            if (p === source) {
                // Always show on the panel the cursor is actually in —
                // same as the old "always show vertical span on raster
                // at x" rule, generalized to whichever panel fired.
                p.vspan.location = x;
                if (y != null && !isNaN(y)) p.hspan.location = y;
                continue;
            }

            const p_x_label = norm(p.fig.below.length ? p.fig.below[0].axis_label : '');
            const p_y_label = norm(p.fig.left.length  ? p.fig.left[0].axis_label  : '');
            const pxc = cells(p, 'x'), pyc = cells(p, 'y');

            // This panel's vertical span (its X axis): match against the
            // source's X first, else the source's Y — independent of the
            // horizontal-span check below, so both can fire on the same
            // panel if it happens to match on both axes.  Values go
            // through real time when either axis has its gaps closed.
            if (sx_label && sx_label === p_x_label) {
                p.vspan.location = toPos(pxc, rx);
            } else if (sy_label && sy_label === p_x_label && !isNaN(ry)) {
                p.vspan.location = toPos(pxc, ry);
            }

            // This panel's horizontal span (its Y axis): same two-way
            // check against the source's X and Y.
            if (sx_label && sx_label === p_y_label) {
                p.hspan.location = toPos(pyc, rx);
            } else if (sy_label && sy_label === p_y_label && !isNaN(ry)) {
                p.hspan.location = toPos(pyc, ry);
            }
        }
    }
}
""",
        ))

        # All four layout objects as children — see the Chunk 2 comment at
        # the top of this method for why (visibility toggling, not
        # container.children reassignment, selects which is shown).
        #
        # Each slot's two layouts are in a box with its gear column beside
        # them (issue #50, 2026-12-07): the box is what the containers hold
        # and Swap reorders.  The box shows while either of its layouts
        # does ("One" hides the second slot's layouts, Grid the whole plot
        # area), so an open gear column never shows without its panel.
        self._slot_boxes = {}
        for sl in self._slots:
            plots = column(sl.raster.layout, sl.scatter.layout, sizing_mode="stretch_width")
            box = row(plots, self._panel_gear_cols[sl.id], sizing_mode="stretch_width",
                      visible=(sl.raster.layout.visible or sl.scatter.layout.visible))
            follow = CustomJS(args={"box": box, "rl": sl.raster.layout, "sl": sl.scatter.layout},
                              code="box.visible = rl.visible || sl.visible;")
            sl.raster.layout.js_on_change("visible", follow)
            sl.scatter.layout.js_on_change("visible", follow)
            self._slot_boxes[sl.id] = box
        side_container = row(
            self._slot_boxes[pos0_slot.id], self._slot_boxes[pos1_slot.id],
            sizing_mode = "stretch_width",
            visible     = (self._layout in ("one", "side")),
        )
        over_container = column(
            self._slot_boxes[pos0_slot.id], self._slot_boxes[pos1_slot.id],
            sizing_mode = "stretch_width",
            visible     = (self._layout == "over"),
        )

        self._layout_js.args["side_container"] = side_container
        self._layout_js.args["over_container"] = over_container
        for pjs in self._preset_js_objects:
            pjs.args["side_container"] = side_container
            pjs.args["over_container"] = over_container
        for sjs in self._swap_js_objects:
            sjs.args["side_container"] = side_container
            sjs.args["over_container"] = over_container
            sjs.args["slot0_box"] = self._slot_boxes[self._slots[0].id]
            sjs.args["slot1_box"] = self._slot_boxes[self._slots[1].id]
            sjs.args["layout_rbg"] = self._layout_rbg
            for k, sl in enumerate(self._slots[:2]):
                sjs.args[f"slot{k}"] = {
                    "raster_layout": sl.raster.layout, "scatter_layout": sl.scatter.layout,
                    "raster_fig": sl.raster.figure, "scatter_fig": sl.scatter.figure,
                    "kind": sl.kind, "gear": self._panel_gear_cols[sl.id]}

        # Panel sizes (2026-10-13): window.__cvApplySizes, see _SIZES_JS.
        from ..gridplot.panel_sizes import FIT_MIN_HEIGHT
        self._app_context.add_init_script(
            code=_SIZES_JS.replace("__FIT_MIN__", str(int(FIT_MIN_HEIGHT))),
            args={
                "size_src": self._size_source,
                "slots": [{"raster_fig": sl.raster.figure,
                           "raster_layout": sl.raster.layout,
                           "scatter_fig": sl.scatter.figure,
                           "scatter_layout": sl.scatter.layout,
                           "gear": self._panel_gear_cols[sl.id]}
                          for sl in self._slots],
                "display_order_source": self._display_order_source,
                "layout_rbg": self._layout_rbg,
                "side_container": side_container,
                "over_container": over_container,
            },
            description="panel sizes",
        )

        return side_container, over_container

    # ---------------------------------------------------------------------- #
    # Status bar                                                               #
    # ---------------------------------------------------------------------- #

    def _build_status_bar(self):
        _hint_style = {
            "font-size":   "12px",
            "font-family": "monospace",
            "padding":     "4px 10px",
            "background":  "#181825",
            "color":       "#89dceb",     # cyan — distinct from status green
            "border-top":  "1px solid #45475a",
        }
        _status_style = {
            "font-size":   "12px",
            "font-family": "monospace",
            "padding":     "4px 10px",
            "background":  "#181825",
            "color":       "#a6e3a1",
            "border-top":  "1px solid #45475a",
        }

        # cv_status_row: ? reads these only while the status row shows
        # (help_text.OPEN_HELP_JS); a message may carry a help marker.
        self._status_div = Div(
            text        = self._status_text(),
            sizing_mode = "stretch_width",
            visible     = True,
            tags        = [{"cv_status_row": True}],
            styles      = _status_style,
        )
        self._notify_div = Div(
            text        = "",
            sizing_mode = "stretch_width",
            tags        = [{"cv_status_row": True}],
            styles      = {
                "font-size":    "12px",
                "font-family":  "monospace",
                "padding":      "4px 10px",
                "background":   "#181825",
                "color":        "#f38ba8",
                "min-height":   "18px",
                "text-align":   "right",
                "border-top":   "1px solid #45475a",
                "border-left":  "1px solid #45475a",
            },
        )
        # Shared status-bar line: dataset/config summary (green) on the
        # left half, flagging feedback (red, via _notify()) on the right
        # half. Both halves hide together during a sidebar-field hint
        # (see _focus_blur in _build_sidebar), which needs the full row
        # width for itself.
        # "Built with Bokeh": the logo, with what it means on hover and a
        # link to bokeh.org (a new tab, so the session is not left).
        import bokeh as _bokeh
        from .plot_summary import cubevis_version as _cv_version
        # cubevis's version too: what a tester quotes in a report.
        _tip = (f"visplot (cubevis {_cv_version()}) is built with Bokeh {_bokeh.__version__}, "
                f"an open source Python library for interactive plots in the "
                f"browser.  Click for more at bokeh.org (opens a new tab).")
        self._bokeh_mark = Div(
            text=(f"<a href='{_BOKEH_URL}' target='_blank' rel='noopener noreferrer' "
                  f"title='{_tip}' style='display:inline-flex;align-items:center;"
                  f"gap:4px;text-decoration:none;color:var(--cv-muted, #a6adc8);"
                  f"font:11px system-ui, sans-serif;opacity:0.8'>"
                  f"<img src='{_BOKEH_LOGO_PNG}' width='16' height='16' alt='Bokeh'>"
                  f"Bokeh</a>"),
            width=70, styles={"padding": "4px 8px 0 6px"},
            css_classes=["cv-bokeh-mark"])
        self._status_row = row(
            self._status_div, self._notify_div, self._bokeh_mark,
            sizing_mode="stretch_width",
        )

        # Pre-built hint divs — one per sidebar widget that benefits from help.
        # All start hidden; focus/blur JS toggles visibility.
        def _hint(spec):
            # A plain string, or (tracking, label) -- help_text.py.  The
            # label (the documentation entry ? opens) rides in the Div's
            # tags, where the key handler finds the one showing.
            tracking, label = _helptext.split_spec(spec)
            return Div(text=tracking, sizing_mode="stretch_width",
                       visible=False, styles=_hint_style,
                       tags=_helptext.help_tag(label))

        self._hint_field    = _hint("")   # filled in _build_sidebar with MS data
        self._hint_spw      = _hint("")
        self._hint_corr     = _hint("")
        self._hint_scan     = _hint(("", "vp-scan"))
        self._hint_antenna  = _hint(("", "vp-antenna"))
        self._hint_time     = _hint(("", "vp-time"))
        self._hint_uvrange  = _hint(("", "vp-uvrange"))
        # The "tick from text" boxes under the SPW / Antenna / Baseline
        # tables (2026-10): what may be typed, shown while the pointer
        # is over the box, like Time range's and UV range's.
        self._hint_spw_text      = _hint("")
        self._hint_antenna_text  = _hint(("", "vp-antenna"))
        self._hint_baseline_text = _hint(("", "vp-antenna"))
        # Controls in the gear tabs and the antenna switch (2026-10-06):
        # what each one does and when to use it.  Fixed text, so filled
        # here; attached to the controls by _hover().
        self._hint_rcorr      = _hint((
            "<b>Correlation shown</b> \u2014 a raster shows one correlation at a time  | <b>First ticked</b>: the first one ticked in the Data section  | <b>Parallel hands</b>: (XX+YY)/2 or (RR+LL)/2, the Stokes I-like view; a flag box here flags both hands  | A product: that one, even if the Data section leaves it unticked (the ticks decide what the scatters read)", "vp-rcorr"))
        self._hint_averaging  = _hint((
            "<b>Averaging</b> \u2014 how a raster cell combines the samples it covers (Amplitude and Phase only)  | <b>Vector</b>: average the complex visibilities; amplitude drops where samples do not line up. The default in AIPS and plotms  | <b>Scalar</b>: average the amplitudes; no loss from decorrelation  | Vector next to Scalar shows where coherence is lost", "vp-averaging"))
        self._hint_detrend    = _hint("<b>Phase slope</b> \u2014 for Phase RMS and Coherence  | <b>Remove</b>: take out a linear phase slope (a delay across frequency, a rate in time) before measuring the scatter, wherever the data clearly show one. Use for data that are not yet fringe-fitted  | <b>Keep</b>: measure the data as they are; a delay or rate then shows up as large scatter and low coherence  | On noise-dominated or already calibrated data the two give the same picture")
        self._hint_twin       = _hint((
            "<b>Time window</b> \u2014 the stretch of time each Phase RMS / Coherence value is measured within  | <b>Auto</b>: one integration where Time is a plot axis, else one scan  | <b>Off</b>: no windows  | <b>Scan</b> or a length; never across a gap  | Longer windows are steadier but blur changes in time  | <b>Custom\u2026</b>: type any length", "vp-twin"))
        self._hint_cwin       = _hint(("<b>Channel window</b> \u2014 how many channels each Phase RMS / Coherence value is measured within  | <b>Off</b>: the whole band where frequency is not a plot axis, single channels where it is  | A number: blocks of that many channels; <b>Custom\u2026</b> for any  | Needed, with a time window or alone, to see these quantities on a Time \u00d7 Channel waterfall", "vp-cwin"))
        self._hint_ant_mode   = _hint("<b>Which baselines the ticked antennas select</b>  | <b>Either end</b>: every baseline with a ticked antenna at one end \u2014 one antenna against all the others  | <b>Both ends</b>: only baselines between ticked antennas \u2014 tick all and untick one to exclude it, or tick a few for a sub-array  | Ticked baselines override both")
        self._hint_s_twin     = _hint(("<b>Time window (scatter)</b> \u2014 the stretch of time each Phase RMS / Coherence point is measured within  | <b>Auto</b>: one integration when X is Time, otherwise one scan  | <b>Off</b>: single integrations when X is Time, otherwise the whole selected time range  | <b>Scan</b> or a length (<b>Custom\u2026</b> for any): as given  | Short windows of noisy data give scattered, low-reading values", "vp-twin"))
        self._hint_s_cwin     = _hint(("<b>Channel window (scatter)</b> \u2014 how many channels each Phase RMS / Coherence point is measured within  | <b>Off</b>: single channels when X is Frequency or Channel, otherwise the whole band  | A number: blocks of that many channels (<b>Custom\u2026</b> for any)", "vp-cwin"))

        # Fixed-text help for the gear tabs and the toolbar.
        for name, text in _STATIC_HINTS.items():
            setattr(self, f"_hint_{name}", _hint(text))
        # Flagging panel (2026-10-07): one per filter, from the filter's
        # own description and parameter help, and the export choices,
        # which depend on what this data set can be written with.
        if self._enable_flagging:
            for name, text in self._flags.filter_hints().items():
                setattr(self, f"_hint_{name}", _hint(text))
            self._hint_flag_export = _hint(self._flags.export_hint())
        # ...and one per preset button.  Every hint is created HERE,
        # before any control is wrapped by _hover(): each wrapper is
        # given the full list of hints to hide when it shows its own.
        for name, _label, _width, text in _PRESET_BUTTONS:
            setattr(self, f"_hint_preset_{name}", _hint(text))

        # A fixed height (2026-10-09).  The help shown on hover is longer
        # than the status lines it replaces, and a growing status area
        # shrank the sidebar and the plots above it: hovering a control
        # near the bottom of the sidebar pushed that control out from
        # under the pointer, the help vanished, everything moved back --
        # the bottom of the sidebar could not be reached.  Now nothing
        # above moves; a help text longer than the area scrolls inside it.
        for d in self._hint_divs():
            d.styles = {**dict(d.styles or {}), "max-height": f"{_STATUS_HEIGHT}px",
                        "overflow-y": "auto"}
        self._notify_div.js_on_change("text", CustomJS(
            args={"all_hints": self._hint_divs(), "status_row": self._status_row,
                  "status_div": self._status_div},
            code=_NOTIFY_CHANGED_JS))
        for d in (self._notify_div, self._status_div):
            d.js_on_change("text", CustomJS(code=_STATUS_TEXT_CUE_JS))
        self._status_col = column(
            self._status_row,
            *self._hint_divs(),
            sizing_mode="stretch_width",
            height=_STATUS_HEIGHT,
            styles={"overflow": "hidden", "background": "#181825"},
        )
        return self._status_col


class _VisibilityPanel(VisibilityPlotter):
    """A ``VisibilityPlotter`` in panel mode (``VisibilityPlotter.panel``,
    the ``vispanel`` task): one panel and none of the app around it.  A
    subclass rather than an ``__init__`` argument, so ``visplot``'s
    signature -- and the layers generated from it -- stay as they are."""
    _panel_mode = True

    def export(self, plotfile: Optional[str] = None, *, theme: Optional[str] = None,
               dpi: int = 100) -> str:
        """Write the panel as a PNG (matplotlib; no browser needed) and
        return its path.

        What is drawn is the panel as last rendered: after pan/zoom in the
        browser, the view it was re-rendered at.  ``plotfile`` defaults to
        a name made from the data and the panel; ``theme`` (``"dark"`` /
        ``"light"``) re-shades without reading the data again.
        """
        panel = self._panel_view_panel()
        return self._export_png(plotfile=plotfile, theme=theme, dpi=dpi,
                                viewports=[getattr(panel, "_last_viewport", None)])

