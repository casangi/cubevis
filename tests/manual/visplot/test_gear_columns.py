"""
test_gear_columns.py
====================
Issue #50 (2026-12-07): each panel's configuration ("the gear") is a column
beside its plot, as in vispanel, instead of a tab at the bottom of visplot's
sidebar.  Replaces test_gear_tab_pin.py (the tabs' Pin went with them:
Darrell, 2026-12-07 -- a column stays open until it is closed).

1. Layout    one gear column per slot, in a box with that slot's two
             layouts (what the containers hold and Swap reorders); no Tabs
             in the sidebar; the box follows its layouts' visibility
2. Plot      the column's Plot ▶ runs the toolbar's CustomJS (one doPlot)
             and mirrors its green / orange / disabled
3. Gear      the toolbar gear toggles its column and sends nothing; it
             runs once per click although visplot's figures have two views
4. vispanel  built by the same builder

MS-dependent tests take ``MS=`` (any MSv2, e.g. the quick tests' tiny one:
``python tests/ci/make_tiny_ms.py /tmp/ci.ms``) and skip without it.  The
browser side was checked live with devel/tools/visplot_headless (gear
opened and closed with real clicks: no message to Python; Plot from a
column; One / Over / Side by Side; Swap).
"""
from __future__ import annotations

import inspect
import os

import pytest

MS = os.environ.get("MS", "")
needs_ms = pytest.mark.skipif(not (MS and os.path.isdir(MS)), reason="needs MS=<an MSv2>")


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


@needs_ms
class TestLayout:

    def test_no_tabs_in_the_sidebar(self, plotter):
        from bokeh.models import Tabs
        assert not [m for m in _walk(plotter._sidebar_col) if isinstance(m, Tabs)]
        assert not hasattr(plotter, "_gear_tabs")

    def test_one_column_per_slot_beside_its_layouts(self, plotter):
        for sl in plotter._slots:
            col = plotter._panel_gear_cols[sl.id]
            box = plotter._slot_boxes[sl.id]
            assert col.visible is False and "cv-gear" in col.css_classes
            assert box.children[1] is col
            assert list(box.children[0].children) == [sl.raster.layout, sl.scatter.layout]
            # the column holds the slot's own Raster / Scatter switch
            assert plotter._panel_kind_switch[sl.id] in list(_walk(col))
            # and follows the layouts ("One" hides a slot's layouts)
            for lay in (sl.raster.layout, sl.scatter.layout):
                cbs = lay.js_property_callbacks.get("change:visible", [])
                assert any("box.visible = rl.visible || sl.visible" in cb.code for cb in cbs)

    def test_containers_hold_the_boxes(self, plotter):
        boxes = set(id(b) for b in plotter._slot_boxes.values())
        for cjs in plotter._swap_js_objects:
            for name in ("side_container", "over_container"):
                assert set(id(c) for c in cjs.args[name].children) == boxes
            assert cjs.args["slot0_box"] is plotter._slot_boxes[plotter._slots[0].id]
            assert "slot0_box" in cjs.code and "slot0_raster_layout" not in cjs.code


@needs_ms
class TestPlot:

    def test_gear_plot_is_the_toolbar_plot(self, plotter):
        gear = plotter._gear_plot_btns
        assert len(gear) == len(plotter._slots)
        cbs = [b.js_event_callbacks["button_click"] for b in gear]
        assert all(len(c) == 1 for c in cbs)
        # one CustomJS object for every Plot ▶: the toolbar's
        assert len({id(c[0]) for c in cbs}) == 1
        assert "doPlot(false);" in cbs[0][0].code
        toolbar = cbs[0][0].args["plot_btn"]
        assert toolbar not in gear and cbs[0][0] in toolbar.js_event_callbacks["button_click"]

    def test_gear_plot_mirrors_the_toolbar(self, plotter):
        toolbar = plotter._gear_plot_btns[0].js_event_callbacks["button_click"][0].args["plot_btn"]
        for attr in ("button_type", "disabled"):
            cbs = toolbar.js_property_callbacks.get(f"change:{attr}", [])
            assert any(set(cb.args.get("dst") or []) == set(plotter._gear_plot_btns)
                       for cb in cbs), attr

    def test_doplot_opens_the_column_not_a_tab(self, plotter):
        code = plotter._do_plot_js
        assert "function switchToTab" not in code
        assert "function cvOpenGear(col)" in code
        assert "cvOpenGear(panel_a_gear)" in code and "cvOpenGear(panel_b_gear)" in code
        args = plotter._plot_js_args
        assert args["panel_a_gear"] is plotter._panel_gear_cols[plotter._slots[0].id]
        assert "gear_tabs" not in args and "panel_a_pin" not in args


class TestGearTool:

    def test_toggle_sends_nothing_and_runs_once_per_click(self):
        from cubevis.toolbox.visplot import visibility_plotter as V
        js = V._GEAR_TOGGLE_JS
        assert "col.visible = !col.visible" in js
        assert "send" not in js                       # no message: no replot
        assert "__cvLastRun" in js                    # two views, one toggle
        assert "__cvLastGearSlot = slot_id" in js

    def test_toggle_under_node(self, tmp_path):
        import json
        import shutil
        import subprocess
        from cubevis.toolbox.visplot import visibility_plotter as V
        node = shutil.which("node")
        if not node:
            pytest.skip("needs node")
        f = tmp_path / "t.js"
        f.write_text(
            "globalThis.window = {}; let t = 0;\n"
            "globalThis.performance = {now: () => t};\n"
            "const run = new Function('cb_obj', 'col', 'slot_id', " + json.dumps(V._GEAR_TOGGLE_JS) + ");\n"
            "const col = {visible: false}, tool = {};\n"
            "run(tool, col, 'A'); t += 600; run(tool, col, 'A');   // one click, two views\n"
            "const after_one = col.visible;\n"
            "t += 2000; run(tool, col, 'A');                       // a second click\n"
            "console.log(JSON.stringify([after_one, col.visible, window.__cvLastGearSlot]));\n")
        r = subprocess.run([node, str(f)], capture_output=True, text=True)
        assert r.returncode == 0, r.stderr
        assert json.loads(r.stdout) == [True, False, "A"]


@needs_ms
def test_vispanel_uses_the_same_builder(monkeypatch):
    from cubevis.toolbox.visplot import VisibilityPlotter
    calls = []
    orig = VisibilityPlotter._build_gear_column

    def spy(self, *a, **k):
        calls.append(k.get("header"))
        return orig(self, *a, **k)

    monkeypatch.setattr(VisibilityPlotter, "_build_gear_column", spy)
    p = VisibilityPlotter.panel(ms=MS)
    try:
        assert calls == ["Panel"]
    finally:
        p.close()
    vp = VisibilityPlotter(ms=MS)
    try:
        if len(calls) == 1:                  # not built by the constructor
            vp._build_layout()
        assert calls[1:3] == [f"Panel {sl.id}" for sl in vp._slots]
    finally:
        vp.close()


def test_builder_is_shared_in_the_source():
    from cubevis.toolbox.visplot.visibility_plotter import VisibilityPlotter as VP
    assert "self._build_gear_column(" in inspect.getsource(VP._build_panel_gear)
    assert "self._build_gear_column(" in inspect.getsource(VP._build_sidebar)


def test_top_row_is_plot_switch_swap(plotter):
    # Refinement 2 (Darrell, 2026-12-07): one top row, in the order
    # Plot, Raster / Scatter, Swap.
    from bokeh.models import RadioButtonGroup
    for i, sid in enumerate(("A", "B")):
        top = [getattr(c, "child", None) or c
               for c in plotter._panel_gear_cols[sid].children[0].children]
        assert top[0] is plotter._gear_plot_btns[i]
        assert isinstance(top[1], RadioButtonGroup)
        assert top[2] is plotter._swap_btns[i]



def test_open_gear_keeps_its_plot_toolbar_shown(plotter):
    # Research item (Darrell, 2026-12-08): while a gear column is open its
    # panel's toolbars do not auto-hide; closing it restores auto-hide.
    for sl in plotter._slots:
        col = plotter._panel_gear_cols[sl.id]
        cbs = col.js_property_callbacks.get("change:visible", [])
        tb = [cb for cb in cbs if "autohide" in cb.code]
        assert len(tb) == 1
        assert set(tb[0].args["toolbars"]) == {sl.raster.figure.toolbar,
                                               sl.scatter.figure.toolbar}
        assert tb[0].args["compact"] is bool(plotter._compact_toolbar)
