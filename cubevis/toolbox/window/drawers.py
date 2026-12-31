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


# ---------------------------------------------------------------------------
# The drawers and the rail as models (M0b2, 2026-12-16): moved from
# visplot's ``_build_sidebar``.  What each drawer holds, the titles and
# which drawer opens at start are the application's; the container, its
# header (title, 📌, ✕), the rail's buttons and their JavaScript are shared.
# ---------------------------------------------------------------------------

class Drawers:
    """The drawers of a cubevis window and the rail that opens them.

    One drawer shows at a time, in one container (``column``), which
    either floats over the left of the plots (unpinned: the plots keep the
    window's width and nothing redraws when a drawer opens) or, pinned,
    sits beside them.  The rail down the left edge has a button per
    drawer: a click opens that drawer, or closes it if it is the one open
    (Darrell, 2026-12-09: click to open, no hover).  ``window.__cvDrawer``
    (``DRAWER_JS``, installed with :meth:`script_args`) opens, closes and
    pins.

    Parameters
    ----------
    contents : dict
        Drawer name -> its children, in rail order.
    titles : dict
        Drawer name -> its title (on its rail button and in the header).
    start : str or None
        The drawer open at start, or None for none.
    pinned : bool
        Whether the container starts pinned.
    uid : str
        The window's id (keys and drawer calls are scoped to it).
    width, column_width : int
        A drawer's width, and the container's (with its padding).
    stylesheet
        The dark stylesheet applied to the header's widgets.
    title_color : str
        The header title's color (a section heading's).
    hover : callable, optional
        ``hover(widget, name) -> model``: how the application attaches
        help to a widget (the help row it shows).  Default: none.
    """

    def __init__(self, contents: dict, titles: dict, *, start, pinned: bool,
                 uid: str, width: int, column_width: int, stylesheet,
                 title_color: str, hover=None):
        from bokeh.layouts import column, row
        from bokeh.models import Button, CustomJS, Div, InlineStyleSheet, Toggle
        hover = hover or (lambda w, _name: w)
        self.titles = dict(titles)
        self.start = start
        self.pinned = pinned
        self.uid = uid

        def _drawer(name, kids):
            d = column(*kids, width=width, visible=(name == start),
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

        self.drawers = {name: _drawer(name, kids) for name, kids in contents.items()}

        # Header: which drawer this is, Pin, and close.
        self.title = Div(
            text=self.titles.get(start or next(iter(contents), ""), ""),
            width=width - 2 * 34 - 8, stylesheets=[stylesheet],
            styles={"font-weight": "bold", "font-size": "14px", "color": title_color},
            margin=(4, 0, 6, 0))
        self.title.tags = ["section-label", "drawer"]
        self.pin = Toggle(label="📌", active=pinned,
                          width=30, height=26, button_type="default",
                          stylesheets=[stylesheet], margin=(2, 2, 6, 2))
        self.close = Button(label="✕", width=30, height=26,
                            button_type="default", stylesheets=[stylesheet],
                            margin=(2, 0, 6, 2))
        self.pin.js_on_change("active", CustomJS(
            args={"uid": uid}, code=DRAWER_CALL_JS + "_d.pin(cb_obj.active);"))
        self.close.js_on_click(CustomJS(
            args={"uid": uid}, code=DRAWER_CALL_JS + "_d.open(null);"))
        head = row(self.title,
                   hover(self.pin, "drawer_pin"),
                   hover(self.close, "drawer_close"),
                   width=width, margin=(0, 0, 0, 0),
                   styles={"max-height": "none"})

        self.column = column(
            head,
            *self.drawers.values(),
            width       = column_width,
            visible     = start is not None,
            sizing_mode = "stretch_height",
            css_classes = ["cv-sidebar"],
            styles      = {
                "background":    "#1e1e2e",
                "padding":       "8px",
                "border-right":  "1px solid #45475a",
                "overflow-y":    "auto",
                # sizing_mode="stretch_height" above, as the window's plot
                # area has "stretch_both", so both fill the body's real
                # height and their bottoms align, each still scrolling on
                # its own (overflow-y here).
                **({} if pinned else DRAWER_FLOAT_STYLES),
            },
        )

        # ---- The rail ----------------------------------------------------
        # One button per drawer, down the left edge.  A click opens that
        # drawer, or closes it if it is the one open.
        self.rail_buttons = {}
        rail_css = InlineStyleSheet(css=RAIL_BTN_CSS)
        for name in self.drawers:
            b = Button(label=self.titles[name], width=RAIL_WIDTH - 4, height=86,
                       button_type="primary" if name == start else "default",
                       stylesheets=[rail_css], margin=(4, 2, 2, 2))
            b.js_on_click(CustomJS(args={"name": name, "uid": uid},
                                   code=DRAWER_CALL_JS + "_d.open(name);"))
            self.rail_buttons[name] = b
        self.rail = column(
            *[hover(b, f"rail_{n}") for n, b in self.rail_buttons.items()],
            width=RAIL_WIDTH, sizing_mode="stretch_height",
            css_classes=["cv-rail"],
            styles={"background": "var(--cv-bar-bg, #181825)",
                    "border-right": "1px solid var(--cv-bar-border, #45475a)"},
        )

    def script_args(self) -> dict:
        """The arguments of ``DRAWER_JS``, installed once with the page
        (``add_init_script(code=DRAWER_JS, args=...)``)."""
        return dict(sidebar=self.column, drawers=dict(self.drawers),
                    rail=dict(self.rail_buttons), title=self.title,
                    pin=self.pin, titles=dict(self.titles),
                    float_styles=dict(DRAWER_FLOAT_STYLES),
                    start=self.start or "", pinned=self.pinned,
                    uid=self.uid)
