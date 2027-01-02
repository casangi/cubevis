"""
test_drawers.py
===============
Issue #55, first prototype (2026-12-10): visplot's sidebar becomes three
drawers (Data, View, Flag) opened by a click on a rail down the left edge
(Darrell, 2026-12-09: click, no hover), floating over the plots unless
pinned; the preset buttons move into the View drawer and a View menu on
the toolbar; the toolbar shows what is plotted, with stepping; flag reach,
reason and Undo sit in a strip under the plots; a small set of keys.

1. Layout     the drawers, the rail, the float / pin styles, the startup
              preference, where the presets and the flag strip went
2. Wiring     the toolbar's ◀ ▶, the View menu and the keys press the
              existing controls' own callbacks
3. JS         window.__cvDrawer / __cvDrawerPin and the key handler under
              node, against plain-object stand-ins

MS-dependent tests take ``MS=`` (the quick tests' tiny MS) and skip
without it.  The browser side was checked live with
devel/tools/visplot_headless (rail clicks, Esc, pin, arrow / bracket keys
stepping and plotting, the View menu, the key sheet).
"""
from __future__ import annotations

import json
import os
import shutil
import subprocess

import pytest

MS = os.environ.get("MS", "")
needs_ms = pytest.mark.skipif(not (MS and os.path.isdir(MS)), reason="needs MS=<an MSv2>")
NODE = shutil.which("node")
needs_node = pytest.mark.skipif(NODE is None, reason="node not on PATH")


@pytest.fixture(scope="module")
def plotter():
    if not (MS and os.path.isdir(MS)):
        pytest.skip("needs MS=<an MSv2>")
    from cubevis.toolbox.visplot import VisibilityPlotter
    vp = VisibilityPlotter(ms=MS)
    vp._build_layout()
    yield vp
    vp.close()


def _walk(model):
    yield model
    for name in ("children", "tabs"):
        for c in (getattr(model, name, None) or []):
            yield from _walk(c)
    child = getattr(model, "child", None)
    if child is not None:
        yield from _walk(child)


def _in(model, root):
    return any(m is model for m in _walk(root))


# --------------------------------------------------------------------------
# 1. Layout
# --------------------------------------------------------------------------

@needs_ms
class TestLayout:

    def test_three_drawers_in_the_sidebar_one_rail_button_each(self, plotter):
        vp = plotter
        # an MSv2 also has the Calibration drawer (A1b)
        calib = ["calib"] if getattr(vp, "_calib_drawer", None) is not None else []
        assert list(vp._drawers) == ["data", "view", "flag"] + calib
        for name, d in vp._drawers.items():
            assert d in vp._sidebar_col.children
            assert f"cv-drawer-{name}" in d.css_classes
        assert list(vp._rail_btns) == list(vp._drawers)
        assert [b.label for b in vp._rail_btns.values()] == (
            ["Data", "View", "Flag"] + (["Calibration"] if calib else []))
        for name, b in vp._rail_btns.items():
            cb = b.js_event_callbacks["button_click"][0]
            assert "_d.open(name)" in cb.code
            assert cb.args == {"name": name, "uid": vp._hotkey_scope_id}

    def test_starts_closed_and_floating_by_default(self, plotter):
        from cubevis.toolbox.visplot.visibility_plotter import _DRAWER_FLOAT_STYLES
        vp = plotter
        assert vp._drawer_start is None and vp._sidebar_col.visible is False
        assert not any(d.visible for d in vp._drawers.values())
        assert vp._drawer_pin.active is False
        for k, v in _DRAWER_FLOAT_STYLES.items():
            assert vp._sidebar_col.styles[k] == v

    def test_body_places_rail_drawer_plots(self, plotter):
        vp = plotter
        body = vp._body_row
        assert body.children[:3] == [vp._rail, vp._sidebar_col, vp._plot_area]
        assert body.styles.get("position") == "relative"

    def test_data_drawer_has_the_selection(self, plotter):
        vp = plotter
        d = vp._drawers["data"]
        for w in (vp._col_select, vp._field_select, vp._spw_table, vp._corr_cbg,
                  vp._scan_inp, vp._antenna_table, vp._baseline_table,
                  vp._time_inp, vp._uv_inp):
            assert _in(w, d), type(w).__name__

    def test_view_drawer_has_every_preset_grouped(self, plotter):
        from cubevis.toolbox.visplot.visibility_plotter import _PRESET_BUTTONS
        vp = plotter
        v = vp._drawers["view"]
        for name, _l, _w, _h in _PRESET_BUTTONS:
            assert _in(vp._preset_buttons[name], v), name
        assert _in(vp._pin_layout_cb, v) and _in(vp._time_labels_rbg, v)
        assert _in(vp._grid_section, v)
        # none left on the toolbar; nor the layout buttons (revision 2)
        tb = vp._toolbar_row
        assert not any(_in(b, tb) for b in vp._preset_buttons.values())
        for w in (vp._layout_rbg, vp._row_height_sel, vp._export_btn):
            assert _in(w, v) and not _in(w, tb)

    def test_theme_toggle_after_time_labels(self, plotter):
        """Light / Dark sits after Time labels, before Save my defaults...
        and Saved views (Darrell, 2027-01-02: it had landed among the
        Saved views rows)."""
        kids = list(plotter._drawers["view"].children)
        t = kids.index(plotter._theme_slot)
        assert kids[t + 1] is plotter._theme_before
        assert all(plotter._save_view_btn not in getattr(k, "children", [k])
                   for k in kids[:t])

    def test_flag_strip_has_reach_reason_undo(self, plotter):
        vp = plotter
        w = vp._flags._widgets
        for key in ("reach_bl", "ext_chan", "ext_corr", "reach_spw", "reach_scan",
                    "reach_field", "reason", "btn_undo", "btn_redo", "info"):
            assert _in(w[key], vp._flag_strip), key
            assert not _in(w[key], vp._drawers["flag"]), key
        assert _in(w["filter"], vp._drawers["flag"])

    def test_sidebar_open_preference_opens_data_pinned(self):
        if not (MS and os.path.isdir(MS)):
            pytest.skip("needs MS=<an MSv2>")
        from cubevis.toolbox.visplot import VisibilityPlotter
        vp = VisibilityPlotter(ms=MS, prefs={"app": {"sidebar_open": True}})
        try:
            vp._build_layout()
            assert vp._drawer_start == "data" and vp._drawer_pin.active
            assert vp._drawers["data"].visible and not vp._drawers["view"].visible
            assert "position" not in vp._sidebar_col.styles
        finally:
            vp.close()


# --------------------------------------------------------------------------
# 2. Wiring
# --------------------------------------------------------------------------

@needs_ms
class TestWiring:

    def test_toolbar_steppers_press_the_data_drawers(self, plotter):
        vp = plotter
        its = {"field": vp._field_iter, "spw": vp._spw_iter, "scan": vp._scan_iter,
               "antenna": vp._antenna_iter, "baseline": vp._baseline_iter}
        assert set(vp._step_btns) == set(its)
        for key, (prev, nxt) in vp._step_btns.items():
            for mine, theirs in ((prev, its[key].prev_btn), (nxt, its[key].next_btn)):
                cb = mine.js_event_callbacks["button_click"][0]
                assert cb.args["src"] is theirs
                assert mine.disabled == theirs.disabled

    def test_chips_cover_every_axis(self, plotter):
        assert list(plotter._step_chips) == ["field", "spw", "corr", "scan", "antenna", "baseline"]

    def test_view_menu_lists_every_preset_once(self, plotter):
        from cubevis.toolbox.visplot.visibility_plotter import _PRESET_BUTTONS
        vp = plotter
        items = [n for _t, ns in vp._view_groups for n in ns]
        assert sorted(items) == sorted(n for n, *_ in _PRESET_BUTTONS)
        scripts = [sc for sc, _i, _d in vp._app_context.init_scripts
                   if "__cvViewMenuFor[uid] =" in sc.code and sc.args.get("menu_btn") is vp._view_menu]
        assert len(scripts) == 1
        btns = dict(scripts[0].args["btns"])
        # Saved views (V, 2026-12-31): Save view... (and, where the plotter
        # owns its tab, Open view...) at the end of the menu only
        files = {k: btns.pop(k) for k in ("save_view", "open_view") if k in btns}
        assert btns == vp._preset_buttons
        assert files.get("save_view") is vp._save_view_btn
        assert scripts[0].args["groups"][-1] == ["Saved views", list(files)]
        assert "m.toggle()" in vp._view_menu.js_event_callbacks["button_click"][0].code
        for name, btn in vp._preset_buttons.items():
            assert any("m.chosen(name)" in cb.code and cb.args.get("name") == name
                       for cb in btn.js_event_callbacks["button_click"]), name

    def test_flag_strip_shows_while_flagging(self, plotter):
        vp = plotter
        assert vp._flag_strip.visible is False
        # its pin is on the bar (revision 3), not a tab on the rail
        assert _in(vp._flag_strip_pin, vp._flag_strip) and not _in(vp._flag_strip_pin, vp._rail)
        for pn in vp._all_panels:
            tb = pn.figure.toolbar
            assert any("__cvFlagStripFor" in cb.code
                       for cb in tb.js_property_callbacks.get("change:active_drag", [])), pn

    def test_keys_installed_with_the_controls_they_press(self, plotter):
        vp = plotter
        # (the app context can carry another plotter's scripts too)
        scripts = [s for s, _id, _d in vp._app_context.init_scripts
                   if "__cvKeys" in s.code and s.args.get("layout_rbg") is vp._layout_rbg]
        assert len(scripts) == 1
        a = scripts[0].args
        assert a["steps"]["baseline"] == [vp._baseline_iter.prev_btn, vp._baseline_iter.next_btn]
        assert a["undo"] is vp._flags._widgets["btn_undo"]
        assert a["reach_bl"] is vp._flags._widgets["reach_bl"]
        assert a["layout_rbg"] is vp._layout_rbg


# --------------------------------------------------------------------------
# 3. JavaScript under node
# --------------------------------------------------------------------------

_HARNESS = r"""
const listeners = [];
const window = {};
const document = {addEventListener: (t, f) => listeners.push([t, f]),
                  getElementById: () => null};
function key(k, extra) {
    let prevented = false;
    const e = Object.assign({key: k, ctrlKey: false, metaKey: false, altKey: false, shiftKey: false,
        repeat: false, defaultPrevented: false, composedPath: () => [{tagName: 'DIV'}],
        preventDefault: () => { prevented = true; }, stopPropagation() {}}, extra || {});
    for (const [t, f] of listeners) if (t === 'keydown') f(e);
    return prevented;
}
const pressed = [];
const btn = (name) => ({name, disabled: false, js_event_callbacks:
    {button_click: [{execute: () => pressed.push(name)}]}});
"""


def _node(script: str):
    out = subprocess.run([NODE, "-e", _HARNESS + script], capture_output=True,
                         text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout.strip().splitlines()[-1])


def _drawer_js(start="", pinned=False):
    from cubevis.toolbox.visplot.visibility_plotter import (
        _DRAWER_JS, _DRAWER_FLOAT_STYLES, _DRAWER_TITLES)
    return (f"""
const sidebar = {{visible: false, styles: {{background: '#1e1e2e'}}}};
const drawers = {{data: {{visible: false}}, view: {{visible: false}}, flag: {{visible: false}}}};
const rail = {{data: {{button_type: 'default'}}, view: {{button_type: 'default'}}, flag: {{button_type: 'default'}}}};
const title = {{text: ''}}; const pin = {{active: {json.dumps(pinned)}}};
new Function('window', 'sidebar', 'drawers', 'rail', 'title', 'pin', 'titles', 'float_styles',
             'start', 'pinned', 'uid', {json.dumps(_DRAWER_JS)})(
    window, sidebar, drawers, rail, title, pin, {json.dumps(_DRAWER_TITLES)},
    {json.dumps(_DRAWER_FLOAT_STYLES)}, {json.dumps(start)}, {json.dumps(pinned)}, 'u1');
const snap = () => ({{open: window.__cvDrawerState.open, visible: sidebar.visible,
    shown: Object.keys(drawers).filter(k => drawers[k].visible),
    primary: Object.keys(rail).filter(k => rail[k].button_type === 'primary'),
    title: title.text, position: sidebar.styles.position || null,
    background: sidebar.styles.background}});
""")


@needs_node
class TestDrawerJS:

    def test_open_switch_close(self):
        r = _node(_drawer_js() + """
const out = [];
window.__cvDrawer('data'); out.push(snap());
window.__cvDrawer('flag'); out.push(snap());
window.__cvDrawer('flag'); out.push(snap());
console.log(JSON.stringify(out));""")
        assert r[0] == {"open": "data", "visible": True, "shown": ["data"], "primary": ["data"],
                        "title": "Data", "position": "absolute", "background": "#1e1e2e"}
        assert r[1]["shown"] == ["flag"] and r[1]["primary"] == ["flag"] and r[1]["title"] == "Flag"
        assert r[2]["open"] is None and r[2]["visible"] is False and r[2]["shown"] == []

    def test_keep_does_not_toggle_and_pin_docks(self):
        r = _node(_drawer_js() + """
window.__cvDrawer('view'); window.__cvDrawer('view', {keep: true});
const a = snap();
window.__cvDrawerPin(true); const b = snap();
window.__cvDrawerPin(false); const c = snap();
console.log(JSON.stringify([a, b, c, pin.active, window.__cvDrawerFor.u1.open === window.__cvDrawer]));""")
        a, b, c, active, same = r
        assert same
        assert a["open"] == "view" and a["position"] == "absolute"
        assert b["position"] == "relative" and b["background"] == "#1e1e2e"
        assert c["position"] == "absolute" and active is False


def _keys_js(owns_window=True):
    from cubevis.toolbox.visplot.visibility_plotter import _HOTKEYS_JS, _HOTKEYS
    return (f"""
const plot_btn = btn('plot');
const layout_rbg = {{labels: ['One', 'Side by Side', 'Over / Under', 'Grid'], active: 1}};
const steps = {{baseline: [btn('bl-'), btn('bl+')], antenna: [btn('ant-'), btn('ant+')],
               spw: [btn('spw-'), btn('spw+')], field: null}};
const undo = btn('undo'), redo = btn('redo');
const flag_bar = {{active: false}};
const reach_bl = {{options: [['drawn', 'As drawn'], ['shared', 'x'], ['all', 'y']], value: 'drawn'}};
let drawerCalls = [];
window.__cvDrawerFor = {{u1: {{open: (n) => drawerCalls.push(n), state: {{open: 'data', pinned: false}}}}}};
new Function('window', 'document', 'plot_btn', 'layout_rbg', 'steps', 'undo', 'redo',
             'reach_bl', 'flag_bar', 'owns_window', 'keys', 'uid', 'setTimeout', {json.dumps(_HOTKEYS_JS)})(
    window, document, plot_btn, layout_rbg, steps, undo, redo, reach_bl, flag_bar,
    {json.dumps(owns_window)}, {json.dumps([list(k) for k in _HOTKEYS])}, 'u1', (f) => f());
""")


@needs_node
class TestKeysJS:

    def test_inner_loop_keys(self):
        r = _node(_keys_js() + """
const prevented = [key('ArrowRight'), key('ArrowLeft', {shiftKey: true}), key(']'), key('['),
                   key('{'), key('Enter'), key('u'), key('U'), key('3'), key('r'),
                   key('v'), key('Escape'), key('b')];
console.log(JSON.stringify({pressed, prevented, layout: layout_rbg.active,
                            reach: reach_bl.value, drawerCalls, bar: flag_bar.active}));""")
        assert r["pressed"] == ["bl+", "ant-", "spw+", "spw-", "plot", "undo", "redo"]
        # { has no field stepper here (one field): not handled, left alone
        assert r["prevented"] == [True, True, True, True, False, True, True, True, True,
                                  True, True, True, True]
        assert r["bar"] is True
        assert r["layout"] == 2 and r["reach"] == "shared"
        assert r["drawerCalls"] == ["view", None]

    def test_typing_and_modifiers_are_left_alone(self):
        r = _node(_keys_js() + """
const a = key('ArrowRight', {composedPath: () => [{tagName: 'INPUT'}]});
const b = key('ArrowRight', {ctrlKey: true});
const c = key('Enter', {composedPath: () => [{tagName: 'BUTTON'}]});
const d = key('ArrowRight', {composedPath: () => [{tagName: 'DIV', classList: {contains: (c) => c === 'slick-cell'}}]});
console.log(JSON.stringify({pressed, out: [a, b, c, d]}));""")
        assert r == {"pressed": [], "out": [False, False, False, False]}

    def test_in_a_notebook_only_over_visplot(self):
        r = _node(_keys_js(owns_window=False) + """
const a = key('ArrowRight');
for (const [t, f] of listeners) if (t === 'mouseover')
    f({composedPath: () => [{classList: {contains: (c) => c === 'cv-root-u1'}}]});
const b = key('ArrowRight');
console.log(JSON.stringify({pressed, out: [a, b]}));""")
        assert r == {"pressed": ["bl+"], "out": [False, True]}


def _strip_js(pin=False, tool=False, drawer=None):
    from cubevis.toolbox.visplot.visibility_plotter import _FLAG_STRIP_JS
    return (f"""
const strip = {{visible: false}}; const pin = {{active: {json.dumps(pin)}}};
const tools = [{{id: 't0'}}, {{id: 't1'}}];
const toolbars = [{{active_drag: {"tools[1]" if tool else "null"}}}, {{active_drag: null}}];
window.__cvDrawerFor = {{u1: {{state: {{open: {json.dumps(drawer)}}}}}}};
new Function('window', 'uid', 'strip', 'pin', 'tools', 'toolbars', {json.dumps(_FLAG_STRIP_JS)})(
    window, 'u1', strip, pin, tools, toolbars);
""")


@needs_node
class TestFlagStripJS:

    @pytest.mark.parametrize("pin,tool,drawer,shown", [
        (False, False, None, False), (True, False, None, True),
        (False, True, None, True), (False, False, "flag", True), (False, False, "data", False)])
    def test_shown_while_flagging_or_pinned(self, pin, tool, drawer, shown):
        r = _node(_strip_js(pin, tool, drawer) + "console.log(JSON.stringify(strip.visible));")
        assert r is shown

    def test_follows_a_tool(self):
        r = _node(_strip_js() + """
const a = strip.visible; toolbars[1].active_drag = tools[0]; window.__cvFlagStripFor.u1.update();
const b = strip.visible; toolbars[1].active_drag = {id: 'pan'}; window.__cvFlagStripFor.u1.update();
console.log(JSON.stringify([a, b, strip.visible]));""")
        assert r == [False, True, False]


@needs_node
class TestViewMenuJS:

    def test_recent_newest_first_unique_and_label(self):
        from cubevis.toolbox.visplot.visibility_plotter import _VIEW_MENU_JS
        r = _node(f"""
const menu_btn = {{id: 'm', label: 'View'}};
new Function('window', 'document', 'uid', 'btns', 'labels', 'groups', 'menu_btn',
             {json.dumps(_VIEW_MENU_JS)})(window, document, 'u1', {{}},
             {{a: 'A', b: 'B', c: 'C'}}, [['G', ['a', 'b', 'c']]], menu_btn);
const m = window.__cvViewMenuFor.u1;
m.chosen('a'); m.chosen('b'); m.chosen('a'); m.chosen('c');
console.log(JSON.stringify([m.recent(), menu_btn.label]));""")
        assert r == [["c", "a", "b"], "View: C ▾"]
