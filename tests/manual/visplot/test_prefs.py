"""
test_prefs.py
=============
visplot preferences (``cubevis/toolbox/visplot/prefs.py``; issue 6 of
``devel/notes/drs/review/issue35_spinoffs.md``, design in
``notebook_state_design.md``, 2026-11-27).

1. Layers       built-in < user file < override (prefs= / CUBEVIS_PREFS),
                an override partial; prefs=False / CUBEVIS_PREFS=none; a dict
2. Bad input    invalid values, unknown keys, bad JSON, a newer schema: all
                reported and ignored, never raised
3. Saving       save_prefs merges into the file, only the groups given, checks
                everything first, writes nothing on an error
4. Vocabulary   prefs.py's copies of the plotter's choices and defaults pinned
                to their sources
5. Signature    every preference-backed VisibilityPlotter argument defaults
                to None (the layers pass every argument; AST, no import), and
                the generated layers agree
6. Constructor  with an MS (``MS=``, skipped without): a preference reaches
                the plotter; an explicit argument wins
7. Save         "Save my defaults…": which panel supplies the panel group
                (choose_panel), what is written (assemble_save), only what
                differs from the layer below (baseline_for, 2026-11-30), and
                the kernel handler, a path, and vp.save_prefs() with an MS

Tests 1-5 need neither Bokeh nor an MS.
"""
from __future__ import annotations

import ast
import json
import os
from pathlib import Path

import pytest

from cubevis.toolbox.visplot import prefs as P

ROOT = Path(__file__).resolve().parents[3]
PLOTTER = ROOT / "cubevis" / "toolbox" / "visplot" / "visibility_plotter.py"
MS = os.environ.get("MS", "")


def _write(path: Path, data) -> Path:
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(data if isinstance(data, str) else json.dumps(data))
    return path


@pytest.fixture
def user(tmp_path):
    return tmp_path / "config" / "cubevis" / "prefs.json"


def load(user, prefs=None, env=None):
    return P.load_prefs(prefs, env=env or {}, user_path=user, quiet=True)


# --------------------------------------------------------------------------- #
# 1. Layers
# --------------------------------------------------------------------------- #

class TestLayers:

    def test_no_file_is_builtin(self, user):
        r = load(user)
        assert r.values == P.builtin_defaults()
        assert r.sources == [] and r.problems == []
        assert r.save_path == user                 # "Save" would create it

    def test_user_file(self, user):
        _write(user, {"app": {"theme": "light"}, "panel": {"time_labels": "elapsed"}})
        r = load(user)
        assert r.get("app", "theme") == "light"
        assert r.get("panel", "time_labels") == "elapsed"
        assert r.get("app", "layout") == "side"    # not set: built-in
        assert r.sources == [str(user)]

    def test_override_is_partial(self, user, tmp_path):
        _write(user, {"app": {"theme": "light", "layout": "over"}})
        o = _write(tmp_path / "project.json", {"app": {"layout": "one"}})
        r = load(user, prefs=str(o))
        assert r.get("app", "layout") == "one"     # the override
        assert r.get("app", "theme") == "light"    # the user file, still
        assert r.sources == [str(user), str(o)]
        assert r.save_path == o                    # saving writes the file in use

    def test_env_override(self, user, tmp_path):
        o = _write(tmp_path / "e.json", {"panel": {"time_gaps": "closed"}})
        r = load(user, env={P.ENV: str(o)})
        assert r.get("panel", "time_gaps") == "closed" and r.save_path == o

    def test_argument_beats_env(self, user, tmp_path):
        a = _write(tmp_path / "a.json", {"app": {"theme": "light"}})
        e = _write(tmp_path / "e.json", {"app": {"theme": "dark", "layout": "over"}})
        r = load(user, prefs=str(a), env={P.ENV: str(e)})
        assert r.get("app", "theme") == "light"
        assert r.get("app", "layout") == "side"    # e.json not read

    def test_missing_override_is_where_save_goes(self, user, tmp_path):
        r = load(user, prefs=str(tmp_path / "new.json"))
        assert r.problems == [] and r.save_path == tmp_path / "new.json"

    @pytest.mark.parametrize("off", [False, "none", "NONE", "off"])
    def test_builtin_only(self, user, off):
        _write(user, {"app": {"theme": "light"}})
        r = load(user, prefs=off) if off is False else load(user, env={P.ENV: off})
        assert r.values == P.builtin_defaults()
        assert r.sources == [] and r.save_path is None

    def test_dict(self, user):
        _write(user, {"app": {"theme": "light"}})
        r = load(user, prefs={"panel": {"flag_display": "color"}})
        assert r.get("panel", "flag_display") == "color"
        assert r.get("app", "theme") == "light"
        assert r.sources == [str(user), "prefs= argument"]
        assert r.save_path is None                 # nothing to save to

    def test_null_means_not_set(self, user, tmp_path):
        _write(user, {"app": {"theme": "light"}, "panel": {"raster_cmap": "viridis"}})
        o = _write(tmp_path / "o.json", {"app": {"theme": None}, "panel": {"raster_cmap": None}})
        r = load(user, prefs=str(o))
        assert r.get("app", "theme") == "light"    # null: the layer below
        # a colormap's built-in is null (follow the theme), so an override
        # can put it back to that
        assert r.get("panel", "raster_cmap") is None

    def test_resolve(self, user):
        _write(user, {"app": {"layout": "over"}})
        r = load(user)
        assert r.resolve("app", "layout", None) == "over"
        assert r.resolve("app", "layout", "one") == "one"   # explicit wins
        assert r.resolve("app", "pin_layout", False) is False

    def test_xdg(self, tmp_path, monkeypatch):
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        assert P.user_prefs_path() == tmp_path / "cubevis" / "prefs.json"
        monkeypatch.delenv("XDG_CONFIG_HOME")
        assert P.user_prefs_path() == Path.home() / ".config" / "cubevis" / "prefs.json"

    def test_describe(self, user):
        assert load(user).describe() == "preferences: built-in defaults"
        _write(user, {"app": {"theme": "light"}})
        assert str(user) in load(user).describe()

    def test_layer_defaults(self, monkeypatch, tmp_path):
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        monkeypatch.delenv(P.ENV, raising=False)
        _write(tmp_path / "cubevis" / "prefs.json", {"app": {"layout": "over"}})
        d = P.layer_defaults()
        assert d["layout"] == "over" and d["theme"] == "dark"
        assert "gear_pin" not in d and "sidebar_open" not in d   # GUI only
        assert "speed" not in d and "loop" not in d and "scale" not in d
        assert set(d) == {a for _, _, a in P.ARGUMENT_KEYS} | {"prefs"}
        # inp() shows prefs=None as the file in use
        assert d["prefs"] == str(tmp_path / "cubevis" / "prefs.json")
        o = _write(tmp_path / "project.json", {})
        assert P.layer_defaults(str(o))["prefs"] == str(o)

    def test_grid_keys_supply_grid_arguments(self, monkeypatch, tmp_path):
        # the grid group's short keys feed the arguments of their own names
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path))
        monkeypatch.delenv(P.ENV, raising=False)
        _write(tmp_path / "cubevis" / "prefs.json", {"grid": {"rows": 5, "color": "grid"}})
        d = P.layer_defaults()
        assert (d["gridrows"], d["gridcols"], d["gridcolor"]) == (5, 3, "grid")


# --------------------------------------------------------------------------- #
# 2. Bad input: reported, ignored, never raised
# --------------------------------------------------------------------------- #

class TestBadInput:

    @pytest.mark.parametrize("group,key,value", [
        ("app", "theme", "purple"), ("app", "layout", 3), ("app", "pin_layout", "yes"),
        ("grid", "rows", 0), ("grid", "rows", 9), ("grid", "cols", True),
        ("grid", "color", "row"), ("grid", "scale", "shared"), ("grid", "speed", 3),
        ("grid", "speed", "2"), ("grid", "loop", "yes"), ("panel", "time_labels", "local"),
        ("panel", "time_gaps", "open"), ("panel", "raster_cmap", "no-such-map"),
        ("panel", "flag_color", "#12345"), ("panel", "flag_color", "rgb(1,2,3)"),
        ("panel", "flag_display", "show"), ("panel", "gear_pin", 1),
    ])
    def test_invalid_value(self, user, group, key, value):
        _write(user, {group: {key: value, }, "app": {"compact_toolbar": False}} if group != "app"
               else {"app": {key: value, "compact_toolbar": False}})
        r = load(user)
        assert r.get(group, key) == P.PREFS[group][key].default
        assert r.get("app", "compact_toolbar") is False      # the rest still applies
        assert len(r.problems) == 1 and f"{group}.{key}" in r.problems[0]

    def test_unknown_key_and_group(self, user):
        _write(user, {"app": {"colour": "red"}, "panle": {}, "panel": {"time_labels": "elapsed"}})
        r = load(user)
        assert r.get("panel", "time_labels") == "elapsed"
        assert len(r.problems) == 2

    def test_bad_json(self, user):
        _write(user, "{not json")
        r = load(user)
        assert r.values == P.builtin_defaults() and "not valid JSON" in r.problems[0]
        assert r.sources == []

    def test_not_an_object(self, user):
        _write(user, "[1, 2]")
        assert "not a JSON object" in load(user).problems[0]

    def test_newer_schema(self, user):
        _write(user, {"schema": P.SCHEMA + 1, "app": {"theme": "light"}})
        r = load(user)
        assert r.get("app", "theme") == "dark" and "newer" in r.problems[0]

    def test_other_format(self, user):
        _write(user, {"format": "something.else", "app": {"theme": "light"}})
        assert load(user).get("app", "theme") == "dark"

    def test_problems_are_logged(self, user, caplog):
        _write(user, {"app": {"theme": "purple"}})
        with caplog.at_level("WARNING", logger="cubevis.toolbox.visplot.prefs"):
            P.load_prefs(None, env={}, user_path=user)
        assert any("app.theme" in r.message for r in caplog.records)


# --------------------------------------------------------------------------- #
# 3. Saving
# --------------------------------------------------------------------------- #

class TestSave:

    def test_creates_file_and_dirs(self, tmp_path):
        f = tmp_path / "a" / "b" / "prefs.json"
        out = P.save_prefs(f, {"app": {"theme": "light"}})
        assert json.loads(f.read_text()) == out
        assert out == {"format": P.FORMAT, "schema": P.SCHEMA, "app": {"theme": "light"}}

    def test_merges_and_keeps_other_group(self, tmp_path):
        f = _write(tmp_path / "p.json", {"app": {"theme": "light", "layout": "over"},
                                          "panel": {"time_labels": "elapsed"}})
        P.save_prefs(f, {"app": {"layout": "one"}, "panel": {"gear_pin": True}},
                     groups=("panel",))
        data = json.loads(f.read_text())
        # only the panel group was saved: the app group is as it was
        assert data["app"] == {"theme": "light", "layout": "over"}
        assert data["panel"] == {"time_labels": "elapsed", "gear_pin": True}

    def test_round_trip(self, user):
        P.save_prefs(user, {"grid": {"rows": 4, "speed": 0.5}, "panel": {"scatter_cmap": None}})
        r = load(user)
        assert r.get("grid", "rows") == 4 and r.get("grid", "speed") == 0.5
        assert r.get("panel", "scatter_cmap") is None

    def test_invalid_writes_nothing(self, tmp_path):
        f = _write(tmp_path / "p.json", {"app": {"theme": "light"}})
        before = f.read_text()
        for bad in ({"app": {"theme": "purple"}}, {"app": {"nope": 1}}, {"other": {}}):
            with pytest.raises(P.PrefError):
                P.save_prefs(f, bad)
            assert f.read_text() == before
        assert [p.name for p in tmp_path.iterdir()] == ["p.json"]   # no temp file left

    def test_baseline_writes_only_differences(self, tmp_path):
        f = _write(tmp_path / "p.json", {"app": {"theme": "light", "layout": "over",
                                                 "sidebar_open": False}})
        base = P.builtin_defaults()
        out = P.save_prefs(f, {"app": {"theme": "dark", "layout": "one", "pin_layout": False},
                               "grid": {"rows": 3}}, baseline=base)
        # theme back at its default: the stale "light" is removed, not kept;
        # pin_layout and rows as the defaults: not written; sidebar_open is
        # not among the values saved: left alone
        assert out["app"] == {"layout": "one", "sidebar_open": False}
        assert "grid" not in out                      # an empty group is dropped

    def test_baseline_for(self, tmp_path):
        user = _write(tmp_path / "u" / "prefs.json", {"app": {"theme": "light"}})
        assert P.baseline_for(user, user) == P.builtin_defaults()
        other = P.baseline_for(tmp_path / "project.json", user)
        assert other["app"]["theme"] == "light"       # the user file is below an override
        assert other["app"]["layout"] == "side"

    def test_override_stays_partial(self, tmp_path):
        # saving into a project file compares with the user file under it
        user = _write(tmp_path / "u" / "prefs.json", {"app": {"theme": "light"}})
        proj = tmp_path / "project.json"
        P.save_prefs(proj, {"app": {"theme": "light", "layout": "over"}},
                     baseline=P.baseline_for(proj, user))
        assert json.loads(proj.read_text())["app"] == {"layout": "over"}

    def test_unreadable_is_replaced(self, tmp_path):
        f = _write(tmp_path / "p.json", "{broken")
        assert P.save_prefs(f, {"app": {"theme": "light"}})["app"] == {"theme": "light"}


# --------------------------------------------------------------------------- #
# 4. Vocabulary pinned to its sources
# --------------------------------------------------------------------------- #

class TestVocabulary:

    def test_grid(self):
        from cubevis.toolbox.visplot.vis_grid_source import COLOR_SCOPES
        from cubevis.toolbox.gridplot.grid_view import MAX_POOL
        assert P.GRID_COLOR_SCOPES == tuple(COLOR_SCOPES)
        assert P.GRID_MAX == tuple(MAX_POOL)

    def test_grid_controls(self):
        from cubevis.toolbox.gridplot import grid_view as gv
        assert P.GRID_SCALES == tuple(gv.SCALES)
        assert tuple(float(x) for x in gv.SPEEDS) == tuple(float(x) for x in P.GRID_SPEEDS)
        for v in P.GRID_SPEEDS:
            assert float(gv._speed_option(v)) == float(v)
        assert gv._speed_option(3) == "1" and gv._speed_option("x") == "1"

    def test_flags(self):
        from cubevis.toolbox.visplot import flag_controls as fc
        assert P.FLAG_DISPLAY_MODES == tuple(fc.DISPLAY_MODES)
        assert P.PREFS["panel"]["flag_color"].default == fc.DEFAULT_PENDING_COLOR
        assert P.PREFS["panel"]["flag_flagged_color"].default == fc.DEFAULT_FLAGGED_COLOR

    def test_gaps(self):
        from cubevis.toolbox.gridplot.raster_grid import normalize_time_gaps
        assert tuple(normalize_time_gaps(g) for g in P.GAPS) == P.GAPS

    def test_every_default_passes_its_check(self):
        for g, keys in P.PREFS.items():
            for k, spec in keys.items():
                assert spec.check(spec.default) == spec.default, f"{g}.{k}"

    def test_palettes(self):
        from cubevis.toolbox.gridplot import palettes
        for name in palettes.raster_names():
            assert P.PREFS["panel"]["raster_cmap"].check(name) == name
        for name in palettes.scatter_names():
            assert P.PREFS["panel"]["scatter_cmap"].check(name) == name


# --------------------------------------------------------------------------- #
# 5. Signature: preference-backed arguments default to None (AST)
# --------------------------------------------------------------------------- #

def _init_defaults(path: Path, cls: str = "VisibilityPlotter") -> dict:
    tree = ast.parse(path.read_text())
    for node in ast.walk(tree):
        if isinstance(node, ast.ClassDef) and node.name == cls:
            for f in node.body:
                if isinstance(f, ast.FunctionDef) and f.name == "__init__":
                    a = f.args
                    return {arg.arg: ast.literal_eval(d) if isinstance(d, ast.Constant) else ast.unparse(d)
                            for arg, d in zip(a.kwonlyargs, a.kw_defaults) if d is not None}
    raise AssertionError(f"{cls}.__init__ not found in {path}")


class TestSignature:

    def test_preference_arguments_default_to_none(self):
        defaults = _init_defaults(PLOTTER)
        for _g, _k, key in P.ARGUMENT_KEYS:
            assert key in defaults, key
            assert defaults[key] is None, f"{key} defaults to {defaults[key]!r}, not None"
        assert defaults["prefs"] is None

    def test_builtin_defaults_documented(self):
        # each argument's documented built-in is the one prefs.py uses
        text = PLOTTER.read_text()
        assert 'Default ``"side"``' in text and P.PREFS["app"]["layout"].default == "side"
        assert "(1-8, default 3)" in text and P.PREFS["grid"]["rows"].default == 3

    def test_layers_pass_none(self):
        # the generated layers (sync_layers) default these to None too, so a
        # task call that leaves them alone gets the preference
        layer = ROOT / "cubevis" / "private" / "casatasks" / "visplot.py"
        text = layer.read_text()
        import re
        for _g, _k, key in P.ARGUMENT_KEYS:
            assert re.search(rf"^        {key}: [^=]+= None,$", text, re.M), key
        shell = (ROOT / "cubevis" / "private" / "casashell" / "visplot.py").read_text()
        assert "from cubevis.toolbox.visplot.prefs import layer_defaults" in shell


# --------------------------------------------------------------------------- #
# 7. "Save my defaults…" (no MS: the rules; the handler is in TestConstructor)
# --------------------------------------------------------------------------- #

def _gui(**kw):
    gui = {"layout": "side", "pin_layout": True, "order": ["A", "B"],
           "open_slot": None, "last_slot": None,
           "grid": {"rows": 2, "cols": 4, "color": "grid", "scale": "per cell",
                    "speed": 0.5, "loop": False},
           "panels": {"A": {"kind": "raster", "time_gaps": "closed", "freq_gaps": "shown", "pin": True},
                      "B": {"kind": "scatter", "time_gaps": "shown", "freq_gaps": "closed", "pin": False}}}
    gui.update(kw)
    return gui


KERNEL = {"theme": "light", "time_labels": "elapsed", "flag_display": "color",
          "flag_color": "#00ff00", "flag_show_flagged": True, "flag_flagged_color": "#123456"}


class TestSaveAsDefault:

    @pytest.mark.parametrize("layout,order,shown", [
        ("side", ["A", "B"], ["A", "B"]), ("over", ["B", "A"], ["B", "A"]),
        ("one", ["B", "A"], ["B"]), ("grid", ["A", "B"], [])])
    def test_visible_slots(self, layout, order, shown):
        assert P.visible_slots(layout, order) == shown

    @pytest.mark.parametrize("kw,want", [
        ({}, "A"),                                               # first on screen
        ({"order": ["B", "A"]}, "B"),
        ({"open_slot": "B"}, "B"),                               # the open tab
        ({"last_slot": "B"}, "B"),                               # else the last opened
        ({"open_slot": "A", "last_slot": "B"}, "A"),
        ({"layout": "one", "order": ["A", "B"], "open_slot": "B"}, "A"),   # B is hidden
        ({"layout": "one", "order": ["B", "A"], "last_slot": "A"}, "B"),
        ({"layout": "grid", "open_slot": "A"}, None),            # nothing on screen
    ])
    def test_choose_panel_app(self, kw, want):
        assert P.choose_panel("app", None, _gui(**kw)) == want

    def test_choose_panel_gear_tab(self):
        # a panel named (vp.save_prefs(panel=)) supplies it, on screen or not
        assert P.choose_panel("panel", "B", _gui(layout="one")) == "B"

    def test_assemble(self):
        r = P.assemble_save("panel", "B", _gui(layout="over"), KERNEL)
        assert r["groups"] == ("app", "grid", "panel") and r["panel"] == "B"
        assert r["values"]["app"] == {"theme": "light", "layout": "over", "pin_layout": True}
        assert r["values"]["grid"] == {"rows": 2, "cols": 4, "color": "grid",
                                       "scale": "per cell", "speed": 0.5, "loop": False}
        assert r["values"]["panel"] == {
            "time_labels": "elapsed", "time_gaps": "shown", "freq_gaps": "closed",
            "flag_display": "color", "flag_color": "#00ff00", "flag_show_flagged": True,
            "flag_flagged_color": "#123456", "gear_pin": False}
        assert r["skipped"] == []
        # never written by Save
        for g, k in (("app", "sidebar_open"), ("app", "compact_toolbar"),
                     ("panel", "raster_cmap"), ("panel", "scatter_cmap")):
            assert k not in r["values"].get(g, {})

    def test_assemble_standalone(self):
        # vispanel's gear: one panel on its own, the panel group only
        r = P.assemble_save("standalone", "B", _gui(layout="grid"), KERNEL)
        assert r["groups"] == ("panel",) and r["panel"] == "B"
        assert set(r["values"]) == {"panel"}
        assert r["values"]["panel"]["freq_gaps"] == "closed"

    def test_assemble_grid_has_no_panel(self):
        r = P.assemble_save("app", None, _gui(layout="grid"), KERNEL)
        assert r["groups"] == ("app", "grid") and r["panel"] is None
        assert "panel" not in r["values"] and r["values"]["app"]["layout"] == "grid"

    def test_assemble_drops_what_is_not_valid(self):
        gui = _gui(grid={"rows": 99, "cols": None, "color": "page", "scale": "common",
                         "speed": 1, "loop": True})
        r = P.assemble_save("app", None, gui, dict(KERNEL, theme="purple"))
        assert "rows" not in r["values"]["grid"] and "cols" not in r["values"]["grid"]
        assert "theme" not in r["values"]["app"]
        assert len(r["skipped"]) == 3

    def test_saved_file_keeps_what_save_does_not_write(self, tmp_path):
        f = _write(tmp_path / "p.json", {"app": {"sidebar_open": False},
                                          "panel": {"raster_cmap": "viridis", "gear_pin": True}})
        r = P.assemble_save("app", None, _gui(layout="grid"), KERNEL)
        P.save_prefs(f, r["values"], groups=r["groups"])
        data = json.loads(f.read_text())
        assert data["app"]["sidebar_open"] is False and data["app"]["layout"] == "grid"
        assert data["panel"] == {"raster_cmap": "viridis", "gear_pin": True}   # untouched


# --------------------------------------------------------------------------- #
# 6. The constructor (needs an MS)
# --------------------------------------------------------------------------- #

@pytest.fixture
def ms():
    if not os.path.isdir(MS):
        pytest.skip("no MS (MS=)")
    return MS


class TestConstructor:

    def test_preferences_reach_the_plotter(self, ms):
        from cubevis.toolbox.visplot import VisibilityPlotter
        prefs = {"app": {"theme": "light", "layout": "over",
                         "pin_layout": True, "compact_toolbar": False},
                 "grid": {"rows": 2, "color": "grid"},
                 "panel": {"time_labels": "elapsed", "time_gaps": "closed",
                           "flag_display": "color", "flag_color": "#00ff00",
                           "raster_cmap": P.PREFS["panel"]["raster_cmap"].check(
                               __import__("cubevis.toolbox.gridplot.palettes",
                                          fromlist=["x"]).raster_names()[-1])}}
        with VisibilityPlotter(ms=ms, headless=True, prefs=prefs) as vp:
            assert vp._theme == "light"
            assert vp._layout == "over"
            assert vp._grid_shape == (2, 3)
            assert vp._pin_layout is True
            assert vp._grid_color == "grid"
            assert vp._compact_toolbar is False
            assert vp._time_labels == "elapsed"
            assert vp._time_gaps == "closed"
            assert vp._flags.display == "color" and vp._flags.color == "#00ff00"
            assert vp._raster_cmap_name == prefs["panel"]["raster_cmap"]
            assert vp._raster_cmap_user_set          # kept across theme changes
            assert not vp._scatter_cmap_user_set     # follows the theme

    def test_explicit_argument_wins(self, ms):
        from cubevis.toolbox.visplot import VisibilityPlotter
        prefs = {"app": {"theme": "light", "layout": "over"}, "panel": {"time_labels": "elapsed"}}
        with VisibilityPlotter(ms=ms, headless=True, prefs=prefs,
                               theme="dark", layout="side", time_labels="utc") as vp:
            assert (vp._theme, vp._layout, vp._time_labels) == ("dark", "side", "utc")

    def test_builtin_only(self, ms):
        from cubevis.toolbox.visplot import VisibilityPlotter
        with VisibilityPlotter(ms=ms, headless=True, prefs=False) as vp:
            assert (vp._theme, vp._layout, vp._time_labels) == ("dark", "side", "utc")
            assert vp._prefs.sources == []

    def test_gui_only_preferences(self, ms):
        # sidebar_open acts on the GUI as it is built; gear_pin is accepted
        # and does nothing since the gear columns have no Pin (issue #50)
        from cubevis.toolbox.visplot import VisibilityPlotter
        # Issue #55: sidebar_open True opens the Data drawer, pinned; the
        # default (False) starts with every drawer closed.
        prefs = {"app": {"sidebar_open": False}, "panel": {"gear_pin": True},
                 "grid": {"scale": "per cell", "speed": 4, "loop": False}}
        vp = VisibilityPlotter(ms=ms, prefs=prefs)
        try:
            vp._build_layout()
            rows, cols, scale = vp._grid_view.widgets["shape"]
            _play, speed, loop = vp._grid_view.widgets["play"]
            assert (scale.value, speed.value, loop.active) == ("per cell", "4", [])
            assert vp._sidebar_col.visible is False
            assert vp._drawer_start is None
            assert all(b.button_type == "default" for b in vp._rail_btns.values())
            assert not hasattr(vp, "_panel_pin")
        finally:
            vp.close()
        vp = VisibilityPlotter(ms=ms, prefs=False)
        try:
            vp._build_layout()
            assert vp._sidebar_col.visible is False          # the default
        finally:
            vp.close()
        vp = VisibilityPlotter(ms=ms, prefs={"app": {"sidebar_open": True}})
        try:
            vp._build_layout()
            assert vp._sidebar_col.visible is not False
            assert vp._drawers["data"].visible and vp._drawer_pin.active
            assert vp._rail_btns["data"].button_type == "primary"
            assert "position" not in vp._sidebar_col.styles     # pinned: beside the plots
        finally:
            vp.close()

    def test_save_handler(self, ms, tmp_path, monkeypatch):
        import asyncio
        from cubevis.toolbox.visplot import VisibilityPlotter
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
        f = tmp_path / "saved.json"
        vp = VisibilityPlotter(ms=ms, prefs=str(f), theme="light", time_labels="elapsed")
        try:
            vp._build_layout()
            # Save to starts at the prefs= file: the preferences named
            assert vp._save_prefs_path.value == str(f)
            assert not hasattr(vp, "_panel_save_btn")        # one Save, in the sidebar
            resp = asyncio.run(vp._handle_save_prefs(
                {"source": "app", "slot": None, "gui": _gui(open_slot="B"), "path": ""}))
            assert resp["status"] == "ok" and str(f) in resp["message"]
            assert "prefs=" not in resp["message"]            # the file named already
            data = json.loads(f.read_text())
            assert data["app"]["theme"] == "light"              # from the kernel
            assert data["panel"]["time_labels"] == "elapsed"
            assert data["panel"]["freq_gaps"] == "closed"       # Panel B's
            # as the defaults: not written
            assert "time_gaps" not in data["panel"] and "flag_display" not in data["panel"]
            assert data["grid"]["rows"] == 2
            # another file, from the path field: written there, later saves too
            g = tmp_path / "other" / "mine.json"
            resp = asyncio.run(vp._handle_save_prefs(
                {"source": "panel", "slot": "A", "gui": _gui(), "path": str(g)}))
            assert resp["status"] == "ok" and resp["path"] == str(g)
            assert f"prefs='{g}'" in resp["message"]          # not read unless named
            assert json.loads(g.read_text())["panel"]["time_gaps"] == "closed"   # Panel A's
            assert vp._prefs.save_path == g
            # a directory is refused
            resp = asyncio.run(vp._handle_save_prefs(
                {"source": "app", "gui": _gui(), "path": str(tmp_path)}))
            assert resp["status"] == "error" and "directory" in resp["message"]
        finally:
            vp.close()

    def test_save_prefs_from_python(self, ms, tmp_path, monkeypatch):
        import asyncio
        from cubevis.toolbox.visplot import VisibilityPlotter
        from cubevis.toolbox.visplot.prefs import PrefError
        monkeypatch.setenv("XDG_CONFIG_HOME", str(tmp_path / "xdg"))
        with VisibilityPlotter(ms=ms, headless=True, prefs=False, layout="over",
                               time_gaps="closed", gridrows=4) as vp:
            user = tmp_path / "xdg" / "cubevis" / "prefs.json"
            written = vp.save_prefs()                        # prefs=False: the user file
            assert written == str(user)
            assert written == str(user)
            data = json.loads(user.read_text())
            # as Python has them: applied layout, grid shape, a panel's gaps
            assert data["app"] == {"layout": "over"}
            assert data["grid"] == {"rows": 4}
            assert data["panel"] == {"time_gaps": "closed"}
        # no path (an empty Save to field): the user file
        vp = VisibilityPlotter(ms=ms, prefs=False)
        try:
            vp._build_layout()
            user = tmp_path / "xdg" / "cubevis" / "prefs.json"
            assert vp._save_prefs_path.value == str(user)    # Save to starts there
            resp = asyncio.run(vp._handle_save_prefs({"source": "app", "gui": _gui(), "path": ""}))
            assert resp["status"] == "ok" and resp["path"] == str(user)
            assert "prefs=" not in resp["message"]           # read without being named
        finally:
            vp.close()
