"""calplot's flagging in the window, without a browser (slice C2b, 2026-12-22).

    pytest -q tests/manual/calplot/test_calplot_flag_window.py

``CalPlotter`` with its ``CalFlagController`` (``flag_controls.py``): the
window builds with the Flag drawer, the flag strip and the panel's Flag /
Unflag tools; a box or a click from the panel becomes a pending
operation, drawn at once (the panel filled again, or the grid); Undo,
Redo, Clear; the reaches and the reason; refused outside one plot; the
Export / commit menu writes the table (confirmed first), saves and loads
the operations, restores a backup.  The browser half is
``calplot_browser_check.py`` (step "flag").
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import warnings

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, ROOT)
pytest.importorskip("xarray")
pytest.importorskip("arcae")
pytest.importorskip("bokeh")
warnings.filterwarnings("ignore")

from cubevis.toolbox.calplot.cal_plotter import CalPlotter                   # noqa: E402
from cubevis.toolbox.calplot.reader import CalTableReader                    # noqa: E402
from cubevis.xarray.caltab import synthetic_caltab, write_caltab             # noqa: E402

WHOLE = {"x0": -1e18, "x1": 1e18, "y0": -1e9, "y1": 1e9}


def _table(tmp_path, kind="G", **kw):
    kw.setdefault("nant", 4)
    kw.setdefault("ntime", 6)
    kw.setdefault("seed", 5)
    kw.setdefault("flag_fraction", 0.1)
    return write_caltab(synthetic_caltab(kind, **kw), str(tmp_path / f"t.{kind}"))


def run(coro):
    return asyncio.run(coro)


@pytest.fixture()
def plotter(tmp_path):
    p = CalPlotter(_table(tmp_path), prefs="none")
    p.select({"view": 0, "antennas": [1], "drill": True})          # a cell opened
    return p


def _box_around(P, k, *, flag=True, panel=0):
    return {"x0": P.x[k] - 1, "x1": P.x[k] + 1, "y0": P.y[k] - 1e-6, "y1": P.y[k] + 1e-6,
            "flag": flag, "panel": panel}


def test_window_builds_with_the_flag_controls(plotter):
    plotter._build()
    m = plotter._models
    from cubevis.toolbox.calplot.cal_plotter import DRAWER_TITLES
    assert DRAWER_TITLES["flag"] == "Flag"
    assert m["flag_strip"] is not None and m["flag_pin"] is not None
    assert len(plotter.panel.flag_tools) == 4                     # Flag, Unflag on each figure
    from cubevis.bokeh.tools._flag_tool import FlagTool
    assert all(isinstance(t, FlagTool) and t.comm is plotter._pipe for t in plotter.panel.flag_tools)
    assert {t.panel for t in plotter.panel.flag_tools} == {"0", "1"}
    fw = m["flag_widgets"]
    assert fw["undo"].disabled and fw["redo"].disabled
    # the reaches this table can use: two receptors, two windows, four antennas, one channel
    assert set(plotter.flags._widgets["reach"]) == {"receptors", "spws", "antennas"}


def test_box_flags_and_draws_again(plotter):
    P = plotter.panel_points(0)
    shown = int(P.shown.sum())
    k = int(np.nonzero(P.shown)[0][0])
    resp = plotter.flags.box(_box_around(P, k))
    assert resp["pending"] == 1 and "Flagged" in resp["notify_text"]
    assert resp["can_undo"] and not resp["can_redo"]
    assert "panels" in resp and resp["panels"][0]["n"] < shown
    assert "not yet written" in resp["status_text"]
    assert "1 operation" in resp["flag_info"]
    # undo: drawn as before
    resp = run(plotter.flags.handle_action({"action": "undo"}))
    assert resp["pending"] == 0 and resp["panels"][0]["n"] == shown
    resp = run(plotter.flags.handle_action({"action": "redo"}))
    assert resp["pending"] == 1
    resp = run(plotter.flags.handle_action({"action": "clear"}))
    assert resp["pending"] == 0 and resp["can_undo"]


def test_second_panel_and_click(plotter):
    v = plotter.shown
    assert v.also                                            # G: amplitude under the phase
    P = plotter.panel_points(1)
    assert P is not None and P.s.quantity == v.also
    k = int(np.nonzero(P.shown)[0][0])
    resp = plotter.flags.click({"x": P.x[k], "y": P.y[k], "px": 1.0, "py": 1e-3,
                                "flag": True, "panel": 1})
    assert resp["pending"] == 1
    d = plotter.flags.db.deltas()[0]
    assert d.info["tool"] == "click" and d.info["quantity"] == v.also
    # a click on nothing
    resp = plotter.flags.click({"x": P.x[k] + 1e12, "y": P.y[k], "px": 1.0, "py": 1e-3,
                                "flag": True, "panel": 1})
    assert resp["pending"] == 1 and "No solution" in resp["notify_text"]


def test_unflag_with_show_flagged(tmp_path):
    p = CalPlotter(_table(tmp_path), prefs="none", show_flagged=True)
    p.select({"view": 0, "antennas": [0], "drill": True, "show_flagged": True})
    before = p.info.nflagged
    assert before
    resp = p.flags.box({**WHOLE, "flag": False, "panel": 0})
    assert resp["pending"] == 1 and p.flags.counts()["unflagged"] > 0
    # the pending colour is drawn for flags not yet written
    resp = p.flags.box({**WHOLE, "flag": True, "panel": 0})
    from cubevis.toolbox.calplot.grid_source import PENDING_COLOR
    assert PENDING_COLOR in resp["panels"][0]["pts"]["color"]


def test_reach_and_reason(plotter):
    resp = plotter.flags.configure({"reach": ["receptors", "spws", "nonsense"],
                                    "reason": "  RFI  "})
    assert plotter.flags.reach == ("receptors", "spws") and plotter.flags.reason == "RFI"
    assert "all receptors" in resp["reach_text"]
    P = plotter.panel_points(0)
    k = int(np.nonzero(P.shown)[0][0])
    plotter.flags.box(_box_around(P, k))
    d = plotter.flags.db.deltas()[0]
    assert d.reach == ("receptors", "spws") and d.reason == "RFI"
    assert all(p[2] == "*" and p[3] == "*" for p in d.points)
    assert d.info["view"] == plotter.shown.name


def test_refused_in_the_grid(tmp_path):
    p = CalPlotter(_table(tmp_path), prefs="none")
    assert not p.in_panel()
    resp = p.flags.box({**WHOLE, "flag": True, "panel": 0})
    assert resp["pending"] == 0 and "open a cell" in resp["notify_text"]
    # an undo in the grid redraws the grid
    p.select({"view": 0, "antennas": [0], "drill": True})
    p.flags.box({**WHOLE, "flag": True, "panel": 0})
    p.select({"view": 0, "antennas": [], "drill": False})
    resp = run(p.flags.handle_action({"action": "undo"}))
    assert resp.get("grid") == len(p.info.antennas) and "panels" not in resp


def test_grid_sees_pending_flags(plotter):
    n0 = int((~plotter.source.samples.flag).sum())
    plotter.flags.box({**WHOLE, "flag": True, "panel": 0})
    assert int((~plotter.source.samples.flag).sum()) < n0
    assert plotter.source.samples.pending.any()


def test_arguments():
    with pytest.raises(ValueError):
        from cubevis.toolbox.calplot.flag_controls import CalFlagController
        CalFlagController(type("P", (), {"reader": None})(), reach=["everything"])


def test_flag_reach_argument(tmp_path):
    p = CalPlotter(_table(tmp_path), prefs="none", flag_reach="receptors, antennas",
                   flag_reason="test")
    assert p.flags.reach == ("receptors", "antennas") and p.flags.reason == "test"


def test_commit_through_the_menu(plotter, tmp_path):
    path = plotter._path
    on_disk = int(CalTableReader.open(path).read("phase").flag.sum())
    P = plotter.panel_points(0)
    k = int(np.nonzero(P.shown)[0][0])
    plotter.flags.box(_box_around(P, k))
    opts = dict(plotter.flags.export_options())
    assert opts.get("commit") == "Write flags to the table"
    resp = run(plotter.flags.handle_action({"action": "export", "kind": "commit"}))
    assert resp["preview"]["id"] and "Write to" in resp["preview"]["html"]
    assert int(CalTableReader.open(path).read("phase").flag.sum()) == on_disk   # not yet
    resp = run(plotter.flags.handle_action({"action": "accept", "id": resp["preview"]["id"]}))
    assert resp["preview_closed"] and "Wrote 1 operation" in resp["notify_text"]
    assert "solution changes" in resp["notify_text"] and "verified" in resp["notify_text"]
    assert resp["pending"] == 0
    fresh = CalTableReader.open(path)
    assert int(fresh.read("phase").flag.sum()) > on_disk
    assert int(fresh.read("phase").flag.sum()) == int(plotter.reader.read("phase").flag.sum())
    assert int(plotter.reader.read("phase").pending.sum()) == 0
    # the backup is listed and restores
    resp = run(plotter.flags.handle_action({"action": "export", "kind": "list_backups"}))
    assert resp["backups"] and "flagged" in resp["backups"][0][1]
    bpath = resp["backups"][0][0]
    resp = run(plotter.flags.handle_action({"action": "export", "kind": "restore",
                                            "path": bpath}))
    resp = run(plotter.flags.handle_action({"action": "accept", "id": resp["preview"]["id"]}))
    assert "Restored" in resp["notify_text"]
    assert int(CalTableReader.open(path).read("phase").flag.sum()) == on_disk
    assert int(plotter.reader.read("phase").flag.sum()) == on_disk


def test_save_and_load(plotter, tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    plotter.flags.configure({"reason": "saved"})
    plotter.flags.box({**WHOLE, "flag": True, "panel": 0})
    out = str(tmp_path / "f.flags.jsonl")
    resp = run(plotter.flags.handle_action({"action": "export", "kind": "json", "path": out}))
    assert "Wrote 1 operation" in resp["notify_text"]
    head = json.loads(open(out).readline())
    assert head["format"] == "cubevis.calplot.flagdb" and head["caltype"] == "G"
    run(plotter.flags.handle_action({"action": "clear"}))
    resp = run(plotter.flags.handle_action({"action": "export", "kind": "load", "path": out}))
    assert "Loaded 1" in resp["notify_text"] and resp["pending"] == 1
    assert plotter.flags.db.deltas()[0].reason == "saved"
    # a file naming antennas this table does not have
    bad = str(tmp_path / "bad.flags.jsonl")
    lines = open(out).read().splitlines()
    op = json.loads(lines[1])
    op["points"] = [[p[0], "ZZ99", p[2], p[3], p[4]] for p in op["points"]]
    op["delta_id"] = "x"
    open(bad, "w").write(lines[0] + "\n" + json.dumps(op) + "\n")
    resp = run(plotter.flags.handle_action({"action": "export", "kind": "load", "path": bad}))
    assert "ZZ99" in resp["notify_text"] and resp["pending"] == 1


def _have_kernel(name) -> bool:
    try:
        from jupyter_client.kernelspec import KernelSpecManager
        return name in KernelSpecManager().find_kernel_specs()
    except Exception:
        return False


def test_remote_flag_and_commit(tmp_path, monkeypatch):
    """The table read on a kernel (``python3`` here; ``CUBEVIS_TEST_KERNEL``):
    a box flags there, the panel shows it, the write is the worker's."""
    kernel = os.environ.get("CUBEVIS_TEST_KERNEL", "python3")
    if not _have_kernel(kernel):
        pytest.skip(f"no Jupyter kernel {kernel!r}")
    monkeypatch.setenv("PYTHONPATH", ROOT + os.pathsep + os.environ.get("PYTHONPATH", ""))
    path = _table(tmp_path)
    on_disk = int(CalTableReader.open(path).read("phase").flag.sum())
    p = CalPlotter(path, prefs="none", kernel_name=kernel)
    try:
        assert p.flags.is_remote
        p.select({"view": 0, "antennas": [1], "drill": True})
        P = p.panel_points(0)
        k = int(np.nonzero(P.shown)[0][0])
        resp = p.flags.box(_box_around(P, k))
        took = p.flags.db.deltas()[0].n_solutions
        assert resp["pending"] == 1 and resp["panels"][0]["n"] == int(P.shown.sum()) - took
        resp = run(p.flags.handle_action({"action": "export", "kind": "commit"}))
        resp = run(p.flags.handle_action({"action": "accept", "id": resp["preview"]["id"]}))
        assert "verified" in resp["notify_text"], resp["notify_text"]
        assert int(CalTableReader.open(path).read("phase").flag.sum()) == on_disk + took
    finally:
        p.close()


def test_describe_pending_flags(plotter):
    """The "Describe pending flags" page, and its Python repeating the
    flags exactly (run here on the table)."""
    import html as _html
    import re
    resp = run(plotter.flags.handle_action({"action": "report"}))
    assert "No pending flag operations" in resp["report_html"]
    assert "Repeat these flags" not in resp["report_html"]
    plotter.flags.configure({"reach": ["receptors"], "reason": "RFI <spike>"})
    P = plotter.panel_points(0)
    k = int(np.nonzero(P.shown)[0][2])
    plotter.flags.box(_box_around(P, k))
    plotter.flags.configure({"reach": [], "reason": ""})
    plotter.select({"view": 0, "antennas": [1], "drill": True, "show_flagged": True})
    P = plotter.panel_points(0)
    plotter.flags.box({**WHOLE, "flag": False, "panel": 0})
    page = run(plotter.flags.handle_action({"action": "report"}))["report_html"]
    assert page.startswith("<!DOCTYPE html>") and "Pending flags \u2014 t.G" in page
    assert "#1 \u2014 Flag" in page and "#2 \u2014 Unflag" in page
    assert "RFI &lt;spike&gt;" in page and "all receptors" in page
    assert "Times (UTC)" in page and re.search(r"\d{4}-\d\d-\d\d \d\d:\d\d:\d\d\.\d{3}", page)
    assert "box on" in page
    script = _html.unescape(re.search(r"<pre class='cv-py'>(.*?)</pre>", page, re.S).group(1))
    assert "# table.commit_flags()" in script
    ns: dict = {}
    exec(compile(script, "repeat.py", "exec"), ns)
    again = ns["table"]
    a, b = plotter.reader.read("phase"), again.read("phase")
    assert np.array_equal(a.flag, b.flag) and np.array_equal(a.pending, b.pending)
    assert again.pending_counts() == plotter.flags.counts()


def test_one_antenna_is_a_cell_opened(tmp_path):
    """One antenna in a grid view, however reached (stepped to, ticked
    alone, asked for at the start), is shown as a cell opened: one plot,
    flaggable -- not a grid of one cell (2026-12-26)."""
    path = _table(tmp_path)
    p = CalPlotter(path, prefs="none")
    resp = p.select({"view": 0, "antennas": [2], "drill": False})
    assert resp["mode"] == "panel" and resp["drill"] and p.in_panel()
    assert len(resp["panels"]) == 2                        # G: amplitude under the phase
    P = p.panel_points(0)
    assert p.flags.box({**WHOLE, "flag": True, "panel": 0})["pending"] == 1
    resp = p.select({"view": 0, "antennas": [1, 2], "drill": False})
    assert resp["mode"] == "grid" and not resp["drill"]
    resp = p.select({"view": 0, "antennas": [], "drill": False})      # all
    assert resp["mode"] == "grid"
    assert P is not None
    # asked for at the start
    p2 = CalPlotter(path, prefs="none", antenna="A01")
    assert p2.drilled and p2.in_panel()
    # a one-plot view is not changed by it
    k = CalPlotter(_table(tmp_path / "k", "K") if (tmp_path / "k").mkdir() is None else None,
                   prefs="none")
    one = [i for i, v in enumerate(k.views) if v.layout != "grid"][0]
    resp = k.select({"view": one, "antennas": [0], "drill": False})
    assert resp["mode"] == "panel" and not resp["drill"]
