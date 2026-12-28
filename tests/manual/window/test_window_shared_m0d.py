"""test_window_shared_m0d.py -- what M0d (2026-12-18) opened up for calplot.

On ``55-second-ui-refactor``, before calplot's help:

* ``window.status.hover`` (and ``StatusArea.hover``): the wrapping that
  shows a help row while the pointer is over a control, moved from
  visplot's ``_hover``, which calls it;
* ``window.help_text.PREFIXES`` / ``INDEX_LABELS``: a help label prefix per
  application (``vp-``, ``cp-``), kept the same as the documentation
  extension's (``docs/source/extensions/vp_help.py``), and the Help
  button's optional index;
* ``window.open_tab.list_dir(want=)`` with the ``caltable`` kind, and
  ``sibling_arguments(data_arguments=, path_arg=)``;
* the ``calplot`` preferences group.

visplot's own tests check that its behavior did not change.
"""
from __future__ import annotations

import importlib.util
import json
import os
import shutil
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[3]
sys.path.insert(0, str(ROOT))
DOCS = ROOT / "docs" / "source"


def _table(path: Path, ttype: str) -> str:
    path.mkdir(parents=True)
    (path / "table.dat").write_bytes(b"")
    (path / "table.info").write_text(f"Type = {ttype}\nSubType = G Jones\n")
    return str(path)


# ---------------------------------------------------------------------- #
# hover                                                                    #
# ---------------------------------------------------------------------- #

def test_hover_wraps_and_leaves_alone():
    pytest.importorskip("bokeh")
    from bokeh.models import Select
    from cubevis.bokeh.models import EvHover
    from cubevis.toolbox.window.status import StatusArea, hover
    area = StatusArea("x")
    h1, h2 = area.hint("one"), area.hint(("two", "cp-two"))
    sel = Select(width=120)
    assert hover(sel, None, status_row=area.status_row, all_hints=[h1]) is sel
    assert hover(sel, h1, status_row=None, all_hints=[h1]) is sel
    area.all_hints = [h1, h2]
    w = area.hover(sel, h2)
    assert isinstance(w, EvHover) and w.child is sel and w.width == 120
    cbs = [cb for v in w.js_event_callbacks.values() for cb in v]
    assert len(cbs) == 2
    for cb in cbs:
        assert cb.args["hint"] is h2 and cb.args["all_hints"] == [h1, h2]
        assert cb.args["status_row"] is area.status_row
    assert area.hover(sel, None) is sel
    col = area.finish([h1, h2])
    assert h2.tags == [{"cv_help": "cp-two"}] and col is area.column


def test_visplot_hover_calls_the_shared_one():
    src = (ROOT / "cubevis" / "toolbox" / "visplot" / "visibility_plotter.py").read_text()
    body = src[src.index("    def _hover(self, widget, name: str):"):]
    body = body[:body.index("\n    def ", 10)]
    assert "from cubevis.toolbox.window.status import hover" in body
    assert "EvHover(" not in body


# ---------------------------------------------------------------------- #
# help prefixes                                                            #
# ---------------------------------------------------------------------- #

def _vp_help():
    spec = importlib.util.spec_from_file_location("vp_help", DOCS / "extensions" / "vp_help.py")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def test_prefixes_agree_with_the_docs_extension():
    from cubevis.toolbox.window import help_text as ht
    ext = _vp_help()
    assert tuple(ht.PREFIXES.values()) == ext.PREFIXES
    assert ht.PREFIXES["visplot"] == ht.LABEL_PREFIX == ext.PREFIX == "vp-"
    assert ht.INDEX_LABELS["visplot"] == ext.INDEX_LABEL
    for app, label in ht.INDEX_LABELS.items():
        assert label.startswith(ht.PREFIXES[app])


def test_docs_extension_takes_every_prefix():
    ext = _vp_help()

    class App:
        class env:
            domaindata = {"std": {
                "anonlabels": {"vp-scan": ("visplot_help", "vp-scan"),
                               "cp-help": ("calplot_help", "cp-help"),
                               "cap-data": ("cap", "cap-data")},
                "labels": {"cp-help": ("calplot_help", "cp-help", "calplot controls")}}}
    t = ext.help_targets(App)
    assert set(t) == {"vp-scan", "cp-help"}
    assert t["cp-help"] == ("calplot_help", "cp-help", "calplot controls")


@pytest.mark.skipif(shutil.which("node") is None, reason="node not on PATH")
@pytest.mark.parametrize("args, want", [
    ({"base": "https://d/"}, "https://d/help/index.html"),
    ({"base": "https://d/", "index": "cp-help"}, "https://d/help/cp-help.html")])
def test_help_button_opens_the_index(args, want):
    from cubevis.toolbox.window import help_text as ht
    decl = "".join(f"const {k} = {json.dumps(v)};\n" for k, v in args.items())
    code = ("const opened = []; const window = {open: (u, n) => { opened.push(u); "
            "return {focus() {}}; }};\n" + decl + ht.HELP_BUTTON_JS
            + "\nconsole.log(JSON.stringify(opened));")
    out = subprocess.run(["node", "-e", code], capture_output=True, text=True, timeout=60)
    assert out.returncode == 0, out.stderr
    assert json.loads(out.stdout) == [want]


# ---------------------------------------------------------------------- #
# Open ... in a new tab                                                    #
# ---------------------------------------------------------------------- #

def test_list_dir_by_application(tmp_path):
    from cubevis.toolbox.window.open_tab import list_dir, remote_list_code
    _table(tmp_path / "a.ms", "Measurement Set")
    cal = _table(tmp_path / "cal.G", "Calibration")
    (tmp_path / "sub").mkdir()
    (tmp_path / "file.txt").write_text("x")
    names = lambda ls: [(e[0], e[1]) for e in ls["entries"]]          # noqa: E731
    vis = list_dir(str(tmp_path))
    assert names(vis) == [("a.ms", "msv2"), ("sub", "dir")]           # a table is not a folder
    cp = list_dir(str(tmp_path), want=("caltable",))
    assert names(cp) == [("cal.G", "caltable"), ("sub", "dir")]
    assert list_dir(cal)["kind"] == "caltable"
    ns: dict = {}
    exec(remote_list_code(str(tmp_path), want=("caltable",)), ns)     # as a remote worker does
    assert names(ns["_result"]) == names(cp)
    ns = {}
    exec(remote_list_code(str(tmp_path)), ns)
    assert names(ns["_result"]) == names(vis)


def test_sibling_arguments_per_application():
    from cubevis.toolbox.window.open_tab import sibling_arguments
    assert sibling_arguments({"vis": "a", "spw": "0", "theme": "light"}, "b") == {
        "vis": "b", "theme": "light"}
    got = sibling_arguments({"caltable": "a.G", "refant": "BR", "theme": "light"}, "b.G",
                            data_arguments={"caltable", "refant"}, path_arg="caltable")
    assert got == {"caltable": "b.G", "theme": "light"}


# ---------------------------------------------------------------------- #
# Preferences                                                              #
# ---------------------------------------------------------------------- #

def test_calplot_preferences_group(tmp_path):
    from cubevis.toolbox.window import prefs as P
    # C1e2 (2026-12-18) added Save PNG\u2026's file name pattern
    assert "calplot" in P.GROUPS and P.builtin_defaults()["calplot"] == {
        "theme": "dark", "png": "{table}-plots/{view}-page{page}.png", "flag_reach": []}
    assert not [a for g, k, a in P.ARGUMENT_KEYS if g == "calplot"]   # not visplot's arguments
    f = tmp_path / "p.json"
    f.write_text(json.dumps({"format": P.FORMAT, "schema": P.SCHEMA,
                             "calplot": {"theme": "light"}, "app": {"theme": "dark"}}))
    p = P.load_prefs(str(f), env={})
    assert p.values["calplot"]["theme"] == "light" and p.values["app"]["theme"] == "dark"
    assert not p.problems


def test_open_row_script_moved():
    """C1e2: the script that opens a path row (visplot's Save my defaults…
    and Open MS…, calplot's Save PNG… and Save my defaults…) lives in
    toolbox/window; visplot holds it under its old name, unchanged."""
    pytest.importorskip("bokeh")
    from cubevis.toolbox.visplot import visibility_plotter as vp
    from cubevis.toolbox.window.path_row import OPEN_ROW_JS
    assert vp._SAVE_PREFS_OPEN_JS is OPEN_ROW_JS
    assert OPEN_ROW_JS.lstrip().startswith("row.visible = !row.visible;")


def test_png_pattern_preference(tmp_path):
    from cubevis.toolbox.window import prefs as P
    f = tmp_path / "p.json"
    f.write_text(json.dumps({"format": P.FORMAT, "schema": P.SCHEMA,
                             "calplot": {"png": "{tabl}.png"}}))
    p = P.load_prefs(str(f), env={})
    assert p.values["calplot"]["png"] == "{table}-plots/{view}-page{page}.png"   # ignored
    assert any("tabl" in x for x in p.problems)


def test_window_imports_nothing_of_visplot():
    code = ("import sys; import cubevis.toolbox.window.status, cubevis.toolbox.window.help_text, "
            "cubevis.toolbox.window.open_tab, cubevis.toolbox.window.prefs; "
            "print([m for m in sys.modules if m.startswith('cubevis.toolbox.visplot')])")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True,
                         timeout=120, env={**os.environ, "PYTHONPATH": str(ROOT)})
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == "[]"
