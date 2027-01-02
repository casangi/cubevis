"""
test_saved_views.py
===================
Saved views (V, 2026-12-31): the ``visplot(...)`` arguments that reproduce
what is drawn, as a small JSON file, written from the page (Save view...),
a script (``save_view()``) or a pipeline (``viewfile=`` beside a
``plotfile=`` PNG), and read at start-up (``view=``) or from the page (Open
view..., a new tab).  And Revert, in each gear column.

1. Call       the reproducing call carries the theme, colour maps set by
              argument, how flagged data are shown and the flag reach, and
              each scatter layer's colour by axis and colour scale; running
              the call gives back the same call
2. File       the format, default names, a later version, not a view; the
              browser's listing (views and folders) and labels
3. view=      the same call again; explicit arguments win (an argument is
              explicit when it differs from its default), panels merge key
              by key; unknown arguments noted; another data set: the view's
              selection that does not fit it left out, with a message
4. Pipeline   viewfile= beside the PNG (the constructor's and a call's)
5. Page       the handlers: Save view; Open view's refusals (no own tab,
              pending flags on this data set, the data set open in another
              tab), a view on another data set beside this tab, one on this
              data set replacing it
6. Revert     the page script under node: values back, options too

MS-dependent tests take ``MS=`` (the quick tests' tiny MS) and skip
without it.  The browser side was checked live with
devel/tools/visplot_headless (examples/saved_views.py, examples/revert.py).
"""
from __future__ import annotations

import asyncio
import json
import os
import shutil
import subprocess

import pytest

MS = os.environ.get("MS", "")
needs_ms = pytest.mark.skipif(not (MS and os.path.isdir(MS)), reason="needs MS=<an MSv2>")


def _make(**kw):
    from cubevis.toolbox.visplot import VisibilityPlotter
    if "view" not in kw:
        kw.setdefault("ms", MS)
    kw.setdefault("headless", "transport" not in kw)
    return VisibilityPlotter(**kw)


def _round_trip(p):
    from cubevis.toolbox.visplot import VisibilityPlotter
    call = p.reproducing_call()
    built = {}

    def visplot(**kw):
        built["p"] = VisibilityPlotter(headless=True, **kw)
    exec(call, {"visplot": visplot})
    try:
        return call, built["p"].reproducing_call()
    finally:
        built["p"].close()


@pytest.fixture(scope="module")
def second_ms(tmp_path_factory):
    if not (MS and os.path.isdir(MS)):
        pytest.skip("needs MS=<an MSv2>")
    dst = tmp_path_factory.mktemp("views") / "second.ms"
    shutil.copytree(MS, dst)
    return str(dst)


# --------------------------------------------------------------------------
# 1. The call
# --------------------------------------------------------------------------

@needs_ms
class TestCall:

    def test_display_and_flag_settings(self):
        p = _make(theme="light", flag_show_flagged=True, flag_display="color",
                  flag_color="#00ff00", flag_reach="antennas,scan,channels")
        try:
            from cubevis.toolbox.visplot.plot_summary import reproducing_args
            a = reproducing_args(p)
            assert a["theme"] == "light" and a["flag_show_flagged"] is True
            assert a["flag_display"] == "color" and a["flag_color"] == "#00ff00"
            assert a["flag_reach"] == {"baselines": "antennas", "channels": True,
                                       "scan": True}
            call, again = _round_trip(p)
            assert call == again
        finally:
            p.close()

    def test_defaults_stay_out(self):
        p = _make()
        try:
            from cubevis.toolbox.visplot.plot_summary import reproducing_args
            a = reproducing_args(p)
            for k in ("theme", "raster_cmap", "scatter_cmap", "flag_show_flagged",
                      "flag_display", "flag_color", "flag_flagged_color", "flag_reach"):
                assert k not in a, k
        finally:
            p.close()

    def test_colour_maps_set_by_argument(self):
        p = _make(raster_cmap="viridis")
        try:
            from cubevis.toolbox.visplot.plot_summary import reproducing_args
            assert reproducing_args(p)["raster_cmap"] == "viridis"
            assert "scatter_cmap" not in reproducing_args(p)
        finally:
            p.close()

    def test_scatter_layers(self):
        p = _make(layout="one", panels=[dict(
            kind="scatter", scatter_x="CHANNEL", scatter_y="AMPLITUDE",
            scatter_colorize=[{"coloring": "categorical", "colorize_axis": "ANTENNA1",
                               "category_priority": "majority"}],
            scatter_scaling=[None, {"scaling": "linear", "vmin": 0, "vmax": 2}])])
        try:
            from cubevis.toolbox.visplot.plot_summary import reproducing_args
            d = reproducing_args(p)["panels"][0]
            assert d["scatter_colorize"] == [{"coloring": "categorical",
                                              "colorize_axis": "ANTENNA1",
                                              "category_priority": "majority"}]
            lay = p._slots[0].scatter._layers
            if len(lay) > 1:
                assert d["scatter_scaling"] == [None, {"scaling": "linear", "vmin": 0.0,
                                                       "vmax": 2.0}]
                assert lay[1].scaling == "linear" and lay[1].scaling_vmax == 2.0
            assert lay[0].coloring == "categorical"
            call, again = _round_trip(p)
            assert call == again
        finally:
            p.close()

    def test_bad_layer_settings(self):
        from cubevis.toolbox.visplot.visibility_plotter import (
            _normalize_layer_colorize, _normalize_layer_scaling)
        with pytest.raises(ValueError, match="colorize_axis"):
            _normalize_layer_colorize([{"coloring": "categorical"}], "t")
        with pytest.raises(ValueError, match="unknown key"):
            _normalize_layer_scaling([{"scale": "linear"}], "t")
        with pytest.raises(ValueError, match="scaling must be one of"):
            _normalize_layer_scaling([{"scaling": "wavy"}], "t")
        assert _normalize_layer_colorize([None, None], "t") is None


# --------------------------------------------------------------------------
# 2. The file
# --------------------------------------------------------------------------

class TestFile:

    def test_write_and_read(self, tmp_path):
        from cubevis.toolbox.visplot import view_file as vf
        path = vf.write_view({"ms": "rel.ms", "field": "0", "panels": [{"kind": "raster"}],
                              "range": (1, 2)}, tmp_path / "a.view.json")
        d = json.loads(open(path).read())
        assert d["format"] == vf.FORMAT and d["version"] == vf.VERSION
        assert os.path.isabs(d["args"]["ms"]) and d["args"]["range"] == [1, 2]
        assert vf.read_view(path)["field"] == "0"
        # a directory: a default name in it
        p2 = vf.write_view({"ms": "/data/x.ms"}, tmp_path)
        assert os.path.basename(p2).startswith("x_") and p2.endswith(vf.SUFFIX)

    def test_default_names(self, tmp_path):
        from cubevis.toolbox.visplot import view_file as vf
        assert vf.default_path("/d/a.ms", beside="/o/p.png") == os.path.abspath("/o/p.view.json")
        assert os.path.basename(vf.default_path("/d/a.ms")).startswith("a_")

    def test_not_a_view_and_later_version(self, tmp_path, caplog):
        from cubevis.toolbox.visplot import view_file as vf
        bad = tmp_path / "b.json"
        bad.write_text(json.dumps({"format": "other", "args": {}}))
        with pytest.raises(vf.ViewError, match="not a visplot view"):
            vf.read_view(bad)
        with pytest.raises(vf.ViewError, match="no such file"):
            vf.read_view(tmp_path / "none.json")
        (tmp_path / "c.json").write_text("{not json")
        with pytest.raises(vf.ViewError, match="not a readable view"):
            vf.read_view(tmp_path / "c.json")
        later = tmp_path / "l.json"
        later.write_text(json.dumps({"format": vf.FORMAT, "version": 99, "args": {"a": 1}}))
        assert vf.read_view(later) == {"a": 1}
        assert any("later cubevis" in r.message for r in caplog.records)
        # the arguments alone, as a dict
        assert vf.read_view({"field": "x"}) == {"field": "x"}

    def test_merge(self):
        from cubevis.toolbox.visplot import view_file as vf
        view = {"ms": "/a.ms", "field": "f", "theme": "light", "newthing": 1,
                "panels": [{"kind": "scatter", "scatter_x": "CHANNEL"}, {"kind": "raster"}],
                "grid_panel": {"kind": "raster", "raster_qty": "PHASE"}}
        kw, notes = vf.merge(view, {"panels": [{"scatter_y": "PHASE"}, None],
                                    "grid_panel": {"raster_qty": "AMPLITUDE"},
                                    "theme": "dark"},
                             {"ms", "vis", "field", "theme", "panels", "grid_panel"})
        assert kw["panels"][0] == {"kind": "scatter", "scatter_x": "CHANNEL",
                                   "scatter_y": "PHASE"}
        assert kw["panels"][1] == {"kind": "raster"}
        assert kw["grid_panel"] == {"kind": "raster", "raster_qty": "AMPLITUDE"}
        assert kw["theme"] == "dark" and "newthing" not in kw
        assert any("newthing" in n for n in notes)
        kw, _ = vf.merge(view, {"vis": "/b.ms"}, {"ms", "vis", "field", "panels"})
        assert "ms" not in kw and kw["vis"] == "/b.ms" and kw["field"] == "f"
        assert vf.other_data_set(view, {"vis": "/b.ms"})
        assert not vf.other_data_set(view, {"ms": "/a.ms"})
        assert vf.view_selection(view, {}) == ["field"]
        assert vf.view_selection(view, {"field": "g"}) == []


class TestBrowser:
    """The saved-views browser's listing (V, Darrell 2027-01-01)."""

    def test_list_dir_views(self, tmp_path):
        from cubevis.toolbox.window.open_tab import list_dir
        (tmp_path / "sub").mkdir()
        (tmp_path / "a.view.json").write_text("{}")
        (tmp_path / "notes.txt").write_text("")
        ls = list_dir(str(tmp_path), want=("view",))
        assert [e[:2] for e in ls["entries"]] == [["a.view.json", "view"], ["sub", "dir"]]
        assert list_dir(str(tmp_path / "a.view.json"), want=("view",))["kind"] == "view"
        # the Open MS browser still lists no plain files
        assert [e[1] for e in list_dir(str(tmp_path))["entries"]] == ["dir"]

    def test_suffix_added(self, tmp_path):
        """A view is saved under a name the browser lists (Darrell,
        2027-01-02: one saved as step-2 was not listed)."""
        from cubevis.toolbox.visplot import view_file as vf
        assert vf.with_suffix("a/step-2") == "a/step-2.view.json"
        assert vf.with_suffix("step-2.json") == "step-2.view.json"
        assert vf.with_suffix("x.view.json") == "x.view.json"
        out = vf.write_view({"ms": "/d/obs.ms"}, tmp_path / "step-2")
        assert out == str(tmp_path / "step-2.view.json")
        assert vf.read_view(out)["ms"] == "/d/obs.ms"

    def test_describe(self, tmp_path):
        from cubevis.toolbox.visplot import view_file as vf
        p = vf.write_view({"ms": "/d/obs.ms", "layout": "side"}, tmp_path / "v.view.json")
        lab = vf.describe(p)
        assert lab.startswith("obs.ms, side, 20")
        (tmp_path / "x.view.json").write_text("nonsense")
        assert vf.describe(tmp_path / "x.view.json") == ""


# --------------------------------------------------------------------------
# 3. view=
# --------------------------------------------------------------------------

@needs_ms
class TestViewArgument:

    def _saved(self, tmp_path, **kw):
        p = _make(**kw)
        try:
            return p.save_view(tmp_path / "v.view.json"), p.reproducing_call()
        finally:
            p.close()

    def test_same_call_again(self, tmp_path):
        path, call = self._saved(tmp_path, layout="over", theme="light", panels=[
            dict(kind="scatter", scatter_x="CHANNEL", scatter_y="PHASE",
                 scatter_avg_time=60), dict(kind="raster", raster_qty="PHASE")])
        q = _make(view=path)
        try:
            assert q.reproducing_call() == call
            assert q._view_notes == []
        finally:
            q.close()
        # the file's dict works as well
        q = _make(view=json.loads(open(path).read()))
        try:
            assert q.reproducing_call() == call
        finally:
            q.close()

    def test_explicit_arguments_win(self, tmp_path):
        path, _ = self._saved(tmp_path, layout="one", panels=[
            dict(kind="scatter", scatter_x="CHANNEL", scatter_y="PHASE",
                 scatter_avg_time=60)])
        q = _make(view=path, theme="light", panels=[dict(scatter_y="AMPLITUDE")])
        try:
            from cubevis.toolbox.visplot.plot_summary import reproducing_args
            a = reproducing_args(q)
            assert a["theme"] == "light" and a["layout"] == "one"
            assert a["panels"][0]["scatter_y"] == "AMPLITUDE"
            assert a["panels"][0]["scatter_avg_time"] == 60.0       # kept from the view
        finally:
            q.close()

    def test_a_default_value_does_not_override(self, tmp_path):
        path, _ = self._saved(tmp_path, theme="light")
        q = _make(view=path, theme=None)
        try:
            assert q._theme == "light"
        finally:
            q.close()

    def test_unknown_argument_is_noted(self, tmp_path):
        path, call = self._saved(tmp_path)
        d = json.loads(open(path).read())
        d["args"]["from_the_future"] = 3
        q = _make(view=d)
        try:
            assert q.reproducing_call() == call
            assert any("from_the_future" in n for n in q._view_notes)
        finally:
            q.close()

    def test_another_data_set(self, tmp_path, second_ms):
        path, _ = self._saved(tmp_path)
        d = json.loads(open(path).read())
        d["args"]["field"] = "NO_SUCH_FIELD"
        with pytest.raises(ValueError, match="NO_SUCH_FIELD"):
            _make(view=d)                          # its own data set: the error stands
        q = _make(view=d, vis=second_ms)
        try:
            assert q._source_path == second_ms and q._field_str == ""
            assert any("field" in n and "left out" in n for n in q._view_notes)
        finally:
            q.close()

    def test_not_a_view(self, tmp_path):
        from cubevis.toolbox.visplot.view_file import ViewError
        with pytest.raises(ViewError):
            _make(view=str(tmp_path / "missing.view.json"))


# --------------------------------------------------------------------------
# 4. The pipeline
# --------------------------------------------------------------------------

@needs_ms
class TestPipeline:

    def test_viewfile_beside_the_png(self, tmp_path):
        from cubevis.toolbox.visplot import VisibilityPlotter
        p = VisibilityPlotter(ms=MS, plotfile=str(tmp_path / "amp.png"), viewfile=True)
        try:
            out = p()
            v = tmp_path / "amp.view.json"
            assert os.path.exists(out) and v.exists()
            # a call's own viewfile: a path
            out2 = p(plotfile=str(tmp_path / "b.png"), viewfile=str(tmp_path / "b_view.json"))
            # ... ending in .view.json, so the saved-views browser lists it
            assert os.path.exists(out2) and (tmp_path / "b_view.view.json").exists()
            q = VisibilityPlotter(view=str(v), headless=True)
            try:
                assert q._source_path == os.path.abspath(MS)
            finally:
                q.close()
        finally:
            p.close()

    def test_bad_viewfile(self):
        from cubevis.toolbox.visplot import VisibilityPlotter
        with pytest.raises(ValueError, match="viewfile"):
            VisibilityPlotter(ms=MS, headless=True, viewfile=3)


# --------------------------------------------------------------------------
# 5. The page's handlers
# --------------------------------------------------------------------------

@needs_ms
class TestHandlers:

    def test_save_view(self, tmp_path):
        vp = _make(transport="websocket")
        try:
            r = asyncio.run(vp._handle_save_view({"path": str(tmp_path / "s.view.json")}))
            assert r["status"] == "ok" and os.path.exists(r["path"])
            assert vp._save_view_btn is not None and vp._open_view_btn is not None
        finally:
            vp.close()

    def test_view_list_and_blank_save(self, tmp_path, monkeypatch):
        """The browser lists the folder last used (else the working
        directory); a blank path saves the default name there."""
        monkeypatch.chdir(tmp_path)
        vp = _make(transport="websocket")
        try:
            r = vp._handle_view_list({})
            assert r["status"] == "ok" and r["listing"]["path"] == str(tmp_path)
            assert r["default"].endswith(".view.json")
            sub = tmp_path / "views"
            sub.mkdir()
            r = asyncio.run(vp._handle_save_view({"path": str(sub / "a.view.json")}))
            assert r["status"] == "ok" and vp._view_dir == str(sub)
            r = vp._handle_view_list({})
            assert r["listing"]["path"] == str(sub)
            ent = r["listing"]["entries"][0]
            assert ent[:2] == ["a.view.json", "view"]
            assert ent[3].startswith(os.path.basename(MS.rstrip("/")))   # its label
            r = asyncio.run(vp._handle_save_view({"path": ""}))
            assert r["status"] == "ok" and os.path.dirname(r["path"]) == str(sub)
            # a bare name: in the folder shown, with the suffix
            r = asyncio.run(vp._handle_save_view({"path": "step-2"}))
            assert r["path"] == str(sub / "step-2.view.json")
            # a file's path lists its folder
            r = vp._handle_view_list({"path": str(sub / "a.view.json")})
            assert r["listing"]["path"] == str(sub)
        finally:
            vp.close()

    def test_open_view_only_with_its_own_tab(self, tmp_path):
        vp = _make()                                       # headless: no tab
        try:
            r = asyncio.run(vp._handle_open_view({"path": "x"}))
            assert r["status"] == "error" and "visplot(view=" in r["message"]
        finally:
            vp.close()

    def test_refusals(self, tmp_path, second_ms):
        vp = _make(transport="websocket")
        try:
            path = vp.save_view(tmp_path / "v.view.json")
            r = asyncio.run(vp._handle_open_view({"path": str(tmp_path / "none.json")}))
            assert r["status"] == "error" and "no such file" in r["message"]
            # pending flags on this data set
            vp._flag_db.has_pending = lambda: True
            r = asyncio.run(vp._handle_open_view({"path": path}))
            assert r["status"] == "error" and "pending flags" in r["message"]
            r = asyncio.run(vp._handle_open_view({"path": path, "here": True}))
            assert r["status"] == "error" and "pending flags" in r["message"]
            # the view's data set open in another tab of this window
            from cubevis.toolbox.visplot.open_ms import WindowGroup

            class Other:
                _source_path, _closed = second_ms, False
            vp._window_group = WindowGroup(vp)
            vp._window_group.plotters.append(Other())
            d = json.loads(open(path).read())
            d["args"]["ms"] = second_ms
            other = tmp_path / "o.view.json"
            other.write_text(json.dumps(d))
            r = asyncio.run(vp._handle_open_view({"path": str(other)}))
            assert r["status"] == "error" and "already open in another" in r["message"]
        finally:
            vp.close()

    def test_beside_and_replacing(self, tmp_path, second_ms, monkeypatch):
        """Another data set: a new tab, this one stays.  This data set: a new
        tab that replaces this one (its data closed after the reply)."""
        from cubevis.bokeh.models import BokehAppContext
        shown = []
        monkeypatch.setattr(BokehAppContext, "show", lambda self: shown.append(self))
        vp = _make(transport="websocket", theme="light")

        async def scenario():
            root = asyncio.ensure_future(vp._task_server())
            await asyncio.sleep(0.2)
            path = vp.save_view(tmp_path / "v.view.json")
            d = json.loads(open(path).read())
            d["args"]["ms"] = second_ms
            d["args"]["layout"] = "one"
            other = tmp_path / "o.view.json"
            other.write_text(json.dumps(d))
            r = await vp._handle_open_view({"path": str(other)})
            assert r["status"] == "ok" and not r.get("retired"), r
            b = vp._window_group.plotters[-1]
            assert b._source_path == second_ms and b._layout == "one"
            assert b._theme == "light" and b._owns_window
            await asyncio.sleep(0.3)               # its task server running
            b._stop()
            await asyncio.sleep(0.3)
            # this data set: replaces this tab
            r = await vp._handle_open_view({"path": path})
            assert r["status"] == "ok" and r.get("retired"), r
            assert "this tab is now closed" in r["message"]
            c = vp._window_group.plotters[-1]
            assert c is not vp and c._source_path == os.path.abspath(MS)
            await asyncio.sleep(1.0)
            assert vp._closed
            c._stop()
            await asyncio.wait_for(root, 10)
        try:
            asyncio.run(scenario())
        finally:
            vp.close()
        assert len(shown) == 2


# --------------------------------------------------------------------------
# 6. Revert's page script
# --------------------------------------------------------------------------

NODE = shutil.which("node")


@pytest.mark.skipif(NODE is None, reason="node not on PATH")
def test_revert_script():
    from cubevis.toolbox.visplot.visibility_plotter import _REVERT_JS
    harness = r"""
const window = {};
const sel = {value: 'off', options: [['off', 'Off'], ['custom', 'Custom…']]};
const cbg = {active: [0, 1, 2, 3]};
const inp = {value: '08:00~09:00'};
const src = {data: {}, selected: {indices: [1, 2]}};
const ws = [sel, cbg, inp, src];
const plot_btn = {};
let pending = [];
window.__cvPlotPending = (on) => pending.push(on);
const setTimeout = (f) => f();
new Function('window', 'ws', 'plot_btn', 'setTimeout', CODE)(window, ws, plot_btn, setTimeout);
sel.options = [['off', 'Off'], ['45', '45 s'], ['custom', 'Custom…']]; sel.value = '45';
cbg.active = [0]; inp.value = ''; src.selected.indices = [];
window.__cvPlotRevert();
console.log(JSON.stringify([sel.value, sel.options.length, cbg.active, inp.value,
                            src.selected.indices, pending, window.__cvReverting]));
""".replace("CODE", json.dumps(_REVERT_JS))
    out = subprocess.run([NODE, "-e", harness], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout.strip().splitlines()[-1]) == [
        "off", 2, [0, 1, 2, 3], "08:00~09:00", [1, 2], [False], False]


@needs_ms
def test_revert_buttons_wired():
    vp = _make(transport="websocket")
    try:
        btns = vp._gear_revert_btns
        assert len(btns) == 2 and all(b.disabled for b in btns)
        assert all("gear-revert" in b.tags for b in btns)
    finally:
        vp.close()
