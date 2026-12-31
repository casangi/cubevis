"""test_window_moves.py -- M0a: visplot's shared window pieces moved to
``cubevis.toolbox.window`` without changing what visplot uses.

M0a (2026-12-16; ``devel/notes/drs/window/window_notes.md`` section 1)
moved 25 constants out of ``visibility_plotter.py`` and four modules out of
``cubevis.toolbox.visplot``.  These tests pin what keeps old code working:

1. Aliases      the old module names are the moved modules themselves,
                so imports and monkeypatches of the old name reach them
2. Constants    ``visibility_plotter`` imports each moved constant under
                its old name, as the same object
3. Independence ``cubevis.toolbox.window`` imports nothing of visplot at
                import time (it is for calplot too)

That the page is unchanged is checked by building it before and after
(``devel/tools/window/page_json.py``; byte-identical for M0a, default and
Grid layouts, on the quick tests' tiny MS).
"""
from __future__ import annotations

import importlib
import json as _json
import shutil as _shutil
import subprocess
import sys

import pytest

MOVED_MODULES = {
    "cubevis.toolbox.visplot.prefs": "cubevis.toolbox.window.prefs",
    "cubevis.toolbox.visplot.help_text": "cubevis.toolbox.window.help_text",
    "cubevis.toolbox.visplot.iteration_step": "cubevis.toolbox.window.iteration_step",
    "cubevis.toolbox.visplot.open_ms": "cubevis.toolbox.window.open_tab",
}

MOVED_CONSTANTS = {
    "theme": ["DARK_TABLE_CSS", "LIGHT_TABLE_CSS", "DARK_WIDGET_CSS",
              "LIGHT_WIDGET_CSS", "DARK_TABS_CSS", "LIGHT_TABS_CSS", "THEME_RESTYLE_JS"],
    "drawers": ["RAIL_WIDTH", "DRAWER_FLOAT_STYLES", "RAIL_BTN_CSS",
                "DRAWER_JS", "DRAWER_CALL_JS"],
    "view_menu": ["VIEW_MENU_JS"],
    "toolbar": ["CHIP_CSS", "ICON_BTN_CSS", "GEAR_ICON_SVG", "GEAR_ICON_DATA_URI"],
    "status": ["STATUS_HEIGHT", "HINT_ALERT_ROW_PX", "SHOW_HINT_JS",
               "NOTIFY_CHANGED_JS", "HIDE_HINT_JS", "STATUS_TEXT_CUE_JS"],
    "page": ["CONNECTION_STATUS_JS", "TEXT_INPUT_VIEW_GUARD_JS", "NO_AUTOFILL_PAGE_JS"],
}


@pytest.mark.parametrize("old,new", sorted(MOVED_MODULES.items()))
def test_old_module_name_is_the_moved_module(old, new):
    assert importlib.import_module(old) is importlib.import_module(new)


def test_from_import_through_the_old_name():
    from cubevis.toolbox.visplot.iteration_step import STEP_INDEX_JS
    from cubevis.toolbox.window.iteration_step import STEP_INDEX_JS as moved
    assert STEP_INDEX_JS is moved


@pytest.mark.parametrize("mod,names", sorted(MOVED_CONSTANTS.items()))
def test_visplot_has_each_moved_constant_under_its_old_name(mod, names):
    vp = importlib.import_module("cubevis.toolbox.visplot.visibility_plotter")
    m = importlib.import_module(f"cubevis.toolbox.window.{mod}")
    for name in names:
        assert getattr(vp, "_" + name) is getattr(m, name), name


def test_status_hint_heights_follow_the_constants():
    from cubevis.toolbox.window import status as S
    assert f"{S.STATUS_HEIGHT - S.HINT_ALERT_ROW_PX}" in S.SHOW_HINT_JS
    assert f"{S.STATUS_HEIGHT}" in S.NOTIFY_CHANGED_JS


def test_drawer_float_styles_follow_the_rail_width():
    from cubevis.toolbox.window import drawers as D
    assert D.DRAWER_FLOAT_STYLES["left"] == f"{D.RAIL_WIDTH}px"


def test_window_imports_no_visplot():
    code = ("import sys, cubevis.toolbox.window as w, importlib\n"
            "for m in ('theme','drawers','view_menu','toolbar','status','page',"
            "'prefs','help_text','iteration_step','open_tab'):\n"
            "    importlib.import_module('cubevis.toolbox.window.' + m)\n"
            "bad = [m for m in sys.modules if m.startswith('cubevis.toolbox.visplot')]\n"
            "print(','.join(bad))\n")
    r = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert r.returncode == 0, r.stderr
    assert r.stdout.strip() == "", f"window imported visplot: {r.stdout.strip()}"


# --------------------------------------------------------------------------
# M0b1, M0b2 (2026-12-16): the status area and the drawers as classes.
# visplot's page built through them is the same as before (page_json.py
# --canonical, and Bokeh's own ids too: default, Grid, and the Data drawer
# open and pinned in the light theme).
# --------------------------------------------------------------------------

def test_status_area_builds_the_area():
    from bokeh.models import Div
    from cubevis.toolbox.window.status import STATUS_HEIGHT, StatusArea
    area = StatusArea("status text")
    assert area.status_div.text == "status text"
    assert list(area.status_row.children) == [area.status_div, area.notify_div]
    h1 = area.hint("plain help")
    h2 = area.hint(("tracked help", "vp-scan"))
    assert isinstance(h1, Div) and not h1.visible and h1.text == "plain help"
    assert h2.text == "tracked help"
    col = area.finish([h1, h2])
    assert col is area.column and col.height == STATUS_HEIGHT
    assert list(col.children) == [area.status_row, h1, h2]
    for h in (h1, h2):
        assert h.styles["max-height"] == f"{STATUS_HEIGHT}px"
    # the message line keeps the help rows laid out when it changes
    cbs = area.notify_div.js_property_callbacks["change:text"]
    assert any(cb.args.get("all_hints") == [h1, h2] for cb in cbs)


def test_drawers_build_the_rail_and_container():
    from bokeh.models import Div, InlineStyleSheet
    from cubevis.toolbox.window.drawers import DRAWER_FLOAT_STYLES, Drawers
    css = InlineStyleSheet(css="")
    seen = []

    def hover(w, name):
        seen.append(name)
        return w

    kids = {"data": [Div(text="d")], "view": [Div(text="v")]}
    fr = Drawers(kids, {"data": "Data", "view": "View"}, start=None, pinned=False,
                 uid="u1", width=280, column_width=296, stylesheet=css,
                 title_color="#fff", hover=hover)
    assert list(fr.drawers) == ["data", "view"]
    assert not fr.column.visible and not any(d.visible for d in fr.drawers.values())
    assert fr.column.styles["left"] == DRAWER_FLOAT_STYLES["left"]     # floats unpinned
    assert [b.label for b in fr.rail_buttons.values()] == ["Data", "View"]
    assert seen == ["drawer_pin", "drawer_close", "rail_data", "rail_view"]
    args = fr.script_args()
    assert args["sidebar"] is fr.column and args["start"] == "" and args["uid"] == "u1"

    fr2 = Drawers(kids, {"data": "Data", "view": "View"}, start="view", pinned=True,
                  uid="u2", width=280, column_width=296, stylesheet=css,
                  title_color="#fff")
    assert fr2.column.visible and fr2.drawers["view"].visible
    assert not fr2.drawers["data"].visible and fr2.pin.active
    assert "left" not in fr2.column.styles                              # pinned: beside
    assert fr2.rail_buttons["view"].button_type == "primary"
    assert fr2.title.text == "View"


# --------------------------------------------------------------------------
# M0b3 (2026-12-16): the page around the drawers and plots.
# --------------------------------------------------------------------------

def test_page_frame_helpers():
    from bokeh.models import Div
    from cubevis.toolbox.window import page as P
    css = P.page_css_div()
    assert css.text == P.PAGE_CSS and css.styles["display"] == "none"
    assert "html, body { height: 100%" in P.PAGE_CSS and ".cv-light .cv-rail" in P.PAGE_CSS
    a, b = Div(), Div()
    body = P.body_row(a, b)
    assert list(body.children) == [a, b] and body.styles["position"] == "relative"
    assert body.sizing_mode == "stretch_both"
    root = P.root_column(css, body, uid="u9")
    assert list(root.children) == [css, body]
    assert root.css_classes == ["cv-root", "cv-root-u9"]
    assert "#181825" in P.PAGE_BACKGROUND_JS
    assert "__cvInstallSelectViewGuard" in P.VIEW_GUARD_JS
    assert ".cv-plot-area" in P.MORE_BELOW_JS


def test_on_document_ready_uses_the_app_context():
    from bokeh.models import CustomJS
    from cubevis.toolbox.window.page import on_document_ready

    class Ctx:
        def __init__(self):
            self.added = []

        def add_init_script(self, code, args=None, description=""):
            self.added.append((code, args, description))

    ctx, tabs = Ctx(), []
    cb = CustomJS(code="x();", args={"a": 1})
    on_document_ready(ctx, cb, description="d", tab_scripts=tabs)
    assert ctx.added == [("x();", {"a": 1}, "d")] and tabs == []


def test_on_document_ready_without_a_context_notes_tab_scripts():
    from bokeh.io import curdoc
    from bokeh.models import CustomJS
    from cubevis.toolbox.window.page import on_document_ready
    tabs = []
    cb = CustomJS(code="y();")
    on_document_ready(None, cb, description="d", tab_scripts=tabs)
    assert tabs == [cb]
    assert any(cb in cbs for cbs in curdoc().callbacks._js_event_callbacks.values())


# --------------------------------------------------------------------------
# M0b4 (2026-12-16): the keys' frame, the chips, the toolbar row, the
# theme switch's restyle
# --------------------------------------------------------------------------

def test_visplot_keys_are_the_shared_frame_around_its_cases():
    from cubevis.toolbox.window.keys import keys_js
    from cubevis.toolbox.visplot import visibility_plotter as vp
    assert vp._HOTKEYS_JS == keys_js(vp._HOTKEY_CASES_JS, helpers=vp._HOTKEY_STEP_JS,
                                     title="visplot keys")
    frame = keys_js("", title="calplot keys")
    # the frame names none of visplot's controls
    for name in ("plot_btn", "layout_rbg", "steps", "undo", "reach_bl", "flag_bar", "visplot"):
        assert name not in frame, name
    assert "calplot keys" in frame and "case 'Escape':" in frame
    assert "&lt;b&gt;" in keys_js("", title="<b>")


def test_visplot_chips_are_the_shared_frame_around_its_values():
    from cubevis.toolbox.window.toolbar import chips_js, CHIPS_LATER_JS
    from cubevis.toolbox.visplot import visibility_plotter as vp
    assert vp._STEP_SUMMARY_JS == chips_js(vp._STEP_VALUES_JS)
    assert vp._STEP_SUMMARY_LATER_JS is CHIPS_LATER_JS
    frame = chips_js("const vals = {};\n")
    for name in ("field_sel", "spw_src", "corr_cbg", "scan_inp", "ant_src", "bl_src"):
        assert name not in frame, name
    assert "const pick = " in frame and "window.__cvStepSummary();" in frame


def test_step_chips():
    from bokeh.models import Button, InlineStyleSheet
    from cubevis.toolbox.window.toolbar import step_chips
    prev, nxt = Button(label="p"), Button(label="n", disabled=True)
    css = InlineStyleSheet(css="")
    chips, btns, parts = step_chips([("spw", "SPW", (prev, nxt)), ("corr", "Corr", None)],
                                    stylesheets=[css], btn_dims={"width": 22})
    assert list(chips) == ["spw", "corr"] and list(btns) == ["spw"]
    b0, b1 = btns["spw"]
    assert parts == [chips["spw"], b0, b1, chips["corr"]]
    assert chips["corr"].tags == ["Corr"] and "cv-chip" in chips["corr"].text
    assert (b0.label, b1.label) == ("\u25c0", "\u25b6")
    assert b1.disabled is True and b0.width == 22 and b0.stylesheets == [css]
    # each runs its drawer button's own callbacks
    assert b0.js_event_callbacks["button_click"][0].args["src"] is prev


def test_toolbar_row():
    from bokeh.models import Div
    from cubevis.toolbox.window.toolbar import toolbar_row
    a, b, c = Div(), Div(), Div()
    r = toolbar_row([a, b], [], [c])
    kids = list(r.children)
    assert kids[0] is a and kids[1] is b and kids[4] is c
    assert [k.text for k in (kids[2], kids[3])] == ["&nbsp;|&nbsp;"] * 2
    assert r.styles["flex-wrap"] == "wrap"


def test_theme_restyle_moved():
    from cubevis.toolbox.window import theme
    from cubevis.toolbox.visplot import visibility_plotter as vp
    assert vp._THEME_RESTYLE_JS is theme.THEME_RESTYLE_JS
    assert "function _step(name, fn)" in theme.THEME_RESTYLE_JS


_NODE = _shutil.which("node")

_KEY_HARNESS = r"""
const listeners = [], body = [];
const window = {};
const el = () => ({style: {}, appendChild(c) { this.kid = c; }, addEventListener() {}});
const document = {addEventListener: (t, f) => listeners.push([t, f]),
                  getElementById: () => null, createElement: el,
                  body: {appendChild: (c) => body.push(c)}};
function key(k) {
    let prevented = false;
    const e = {key: k, ctrlKey: false, metaKey: false, altKey: false, shiftKey: false,
        repeat: false, defaultPrevented: false, composedPath: () => [{tagName: 'DIV'}],
        preventDefault: () => { prevented = true; }, stopPropagation() {}};
    for (const [t, f] of listeners) if (t === 'keydown') f(e);
    return prevented;
}
"""


@pytest.mark.skipif(_NODE is None, reason="node not on PATH")
def test_keys_frame_runs_another_applications_keys():
    """A second application's key table in the frame: its own case, the
    frame's Esc (closes an unpinned drawer) and ? (the sheet, titled)."""
    from cubevis.toolbox.window.keys import keys_js
    code = keys_js("""
        case 'a': if (press(ant_next)) done = true; break;
""", title="calplot keys")
    script = _KEY_HARNESS + f"""
const pressed = [];
const ant_next = {{disabled: false, js_event_callbacks:
    {{button_click: [{{execute: () => pressed.push('ant+')}}]}}}};
const calls = [];
window.__cvDrawerFor = {{c1: {{open: (n) => calls.push(n), state: {{open: 'data', pinned: false}}}}}};
new Function('window', 'document', 'ant_next', 'owns_window', 'keys', 'uid', 'setTimeout',
             {_json.dumps(code)})(window, document, ant_next, true, [['A', 'next antenna']], 'c1',
                                 (f) => f());
const out = [key('a'), key('Escape'), key('z'), key('?')];
console.log(JSON.stringify({{pressed, calls, out, sheet: body.length ? body[0].kid.innerHTML : ''}}));
"""
    r = subprocess.run([_NODE, "-e", script], capture_output=True, text=True, timeout=60)
    assert r.returncode == 0, r.stderr
    r = _json.loads(r.stdout.strip().splitlines()[-1])
    assert r["pressed"] == ["ant+"] and r["calls"] == [None]
    assert r["out"] == [True, True, False, False]
    assert "calplot keys" in r["sheet"] and "next antenna" in r["sheet"]
