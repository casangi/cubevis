"""The rail down the left edge and the drawers it opens.

Moved from ``cubevis/toolbox/visplot/visibility_plotter.py`` (M0a,
2026-12-16; ``devel/notes/drs/calplot/calplot_c1_proposal.md`` section
10), unchanged but for the names, which lose their leading underscore.
visplot imports each under its old name.
"""


# The drawers and their rail (issue #55, 2026-12-10).  RAIL_WIDTH is the
# rail down the left edge; an unpinned drawer floats just right of it.
RAIL_WIDTH = 30


DRAWER_FLOAT_STYLES = {
    "position": "absolute", "top": "0px", "left": f"{RAIL_WIDTH}px",
    "height": "100%", "z-index": "30",
    "box-shadow": "6px 0 14px rgba(0,0,0,0.45)",
}


# Vertical labels on the rail's buttons.
RAIL_BTN_CSS = """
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


# window.__cvDrawer(name, opts) opens drawer *name* ('data', 'view', 'flag')
# or, with null, closes the one open; a click on the open one's rail button
# closes it (unless opts.keep).  window.__cvDrawerPin(on) docks the drawer
# beside the plots or floats it over them.  Installed once per page (an
# init script); args: sidebar, drawers, rail, title, pin, titles,
# float_styles, start, pinned.
DRAWER_JS = r"""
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
DRAWER_CALL_JS = "const _d = (window.__cvDrawerFor || {})[uid]; if (_d) "
