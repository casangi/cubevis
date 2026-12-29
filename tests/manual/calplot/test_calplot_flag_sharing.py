"""One table flagged from more than one place (2026-12-28).

    pytest -q tests/manual/calplot/test_calplot_flag_sharing.py

Two readers of one table that are not one window group (two ``calplot``
calls, two notebook cells, two computers):

* a Write keeps what the other wrote, except where its own operations
  change it, and says so (``changed_elsewhere``, ``conflicts``);
* the counts, the status and the report are against the table as it is
  now (``check_store``);
* restoring a backup puts back only what that commit wrote (backup
  version 2): a later write of the same rows stays;
* a window with pending flags leaves a marker beside the table, which
  another window sees (``sharing``), and which goes at Write, when the
  list is emptied and on close; a stale marker is ignored.

On tables written here (``write_caltab``): no CASA, no CALTABLES.
"""
from __future__ import annotations

import glob
import json
import os
import sys
import time
import warnings

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..", "..")))
warnings.filterwarnings("ignore")
pytest.importorskip("xarray")
pytest.importorskip("arcae")

from cubevis.toolbox.calplot import sharing as SH                             # noqa: E402
from cubevis.toolbox.calplot.flags import ANY, CalFlagDelta                    # noqa: E402
from cubevis.toolbox.calplot.reader import CalTableReader                     # noqa: E402
from cubevis.xarray.caltab import synthetic_caltab, write_caltab              # noqa: E402


@pytest.fixture(autouse=True)
def _look_every_time(monkeypatch):
    monkeypatch.setattr(CalTableReader, "STORE_CHECK_SECONDS", 0.0)


def _table(tmp_path, name="t.G"):
    return write_caltab(synthetic_caltab("G", nant=5, ntime=6, seed=3, flag_fraction=0.0),
                        str(tmp_path / name))


def _flag(ant, flag=True, receptor=ANY):
    return CalFlagDelta(flag, points=((ANY, ant, ANY, receptor, ANY),))


def _flags_of(path, ant, receptor=None):
    """Every flag of antenna *ant* in the table on disk."""
    r = CalTableReader.open(path)
    s = r.read("amplitude", antenna=[ant], receptor=[receptor] if receptor else None)
    r.close()
    return np.asarray(s.flag, bool)


def _names(path):
    i = CalTableReader.open(path).info()
    return list(i.antennas), list(i.receptors)


def test_a_write_keeps_what_was_written_elsewhere(tmp_path):
    path = _table(tmp_path)
    ants, _ = _names(path)
    a, b = CalTableReader.open(path), CalTableReader.open(path)
    a.apply_flag_deltas([_flag(ants[1])])
    b.apply_flag_deltas([_flag(ants[2])])
    ra = a.commit_pending_flags([_flag(ants[1])], backup=False)
    assert ra["changed_elsewhere"] == 0
    rb = b.commit_pending_flags([_flag(ants[2])], backup=False)
    assert rb["changed_elsewhere"] > 0 and rb["conflicts"] == 0
    assert _flags_of(path, ants[1]).all()               # the first Write is kept
    assert _flags_of(path, ants[2]).all()
    assert not _flags_of(path, ants[3]).any()


def test_where_both_change_one_solution_the_last_write_wins(tmp_path):
    path = _table(tmp_path)
    ants, _ = _names(path)
    a, b = CalTableReader.open(path), CalTableReader.open(path)
    b.apply_flag_deltas([_flag(ants[1], False)])        # unflag: nothing pending yet here
    a.commit_pending_flags([_flag(ants[1])], backup=False)
    sh = b.flag_sharing()                                # sees it, and its own list differs
    assert sh["solutions"] > 0 and sh["conflicts"] == sh["solutions"]
    c = sh["conflict_list"][0]
    assert c["antenna"] == ants[1] and c["flag_here"] is False and "receptor" in c
    assert b.pending_counts()["unflagged"] == sh["conflicts"]
    rb = b.commit_pending_flags([_flag(ants[1], False)], backup=False)
    assert rb["conflicts"] > 0
    assert not _flags_of(path, ants[1]).any()


def test_counts_are_against_the_table_now(tmp_path):
    path = _table(tmp_path)
    ants, _ = _names(path)
    a, b = CalTableReader.open(path), CalTableReader.open(path)
    n = b.apply_flag_deltas([_flag(ants[1])])["flagged"]
    assert n > 0
    a.commit_pending_flags([_flag(ants[1])], backup=False)
    assert b.pending_counts() == {"flagged": 0, "unflagged": 0}   # already so on disk
    assert b.flag_sharing()["conflicts"] == 0
    # what b draws shows them flagged: the table's flags, not pending
    s = b.read("amplitude", antenna=[ants[1]])
    assert np.asarray(s.flag).all() and not np.asarray(s.pending).any()


def test_a_restore_keeps_a_later_write_of_the_same_rows(tmp_path):
    path = _table(tmp_path)
    ants, recs = _names(path)
    a = CalTableReader.open(path)
    ra = a.commit_pending_flags([_flag(ants[1], receptor=recs[0])])
    backup = ra["backup"]
    b = CalTableReader.open(path)                        # the same rows, the other receptor
    b.commit_pending_flags([_flag(ants[1], receptor=recs[1])], backup=False)
    rep = a.restore_flag_backup(backup)
    assert rep["skipped"] > 0 and rep["restored_values"] > 0 and rep["verified"]
    assert not _flags_of(path, ants[1], recs[0]).any()   # a's own flags went back
    assert _flags_of(path, ants[1], recs[1]).all()       # b's later write stayed
    with np.load(backup) as z:
        assert json.loads(str(z["manifest"]))["version"] == 2


def test_markers(tmp_path):
    path = _table(tmp_path)
    ants, _ = _names(path)
    a, b = CalTableReader.open(path), CalTableReader.open(path)
    marks = lambda: glob.glob(f"{path}{SH.MARKER_TAG}*.json")          # noqa: E731
    assert not marks() and b.flag_sharing()["others"] == []
    a.apply_flag_deltas([_flag(ants[1])])
    assert len(marks()) == 1
    others = b.flag_sharing()["others"]
    assert len(others) == 1 and others[0]["pid"] == os.getpid()
    assert a.flag_sharing()["others"] == []                            # not its own
    assert "since" in SH.describe(others[0])
    a.apply_flag_deltas([])                                            # nothing pending: gone
    assert not marks()
    a.apply_flag_deltas([_flag(ants[1])])
    a.commit_pending_flags([_flag(ants[1])], backup=False)            # written: gone
    assert not marks()
    a.apply_flag_deltas([_flag(ants[2])])
    a.close()                                                          # closed: gone
    assert not marks()
    # a window that died: its marker is ignored once stale
    with open(f"{path}{SH.MARKER_TAG}gone-1-x.json", "w") as f:
        json.dump({"host": "gone", "user": "u", "pid": 1, "since": 0,
                   "refreshed": time.time() - SH.STALE - 1}, f)
    assert b.flag_sharing()["others"] == []


def test_the_window_says_so(tmp_path):
    """calplot's controller: the notice at a list's first operation, the
    status, the report and the Write's message."""
    pytest.importorskip("bokeh")
    from cubevis.toolbox.calplot.cal_plotter import CalPlotter
    from cubevis.toolbox.calplot.flag_report import report_html
    path = _table(tmp_path)
    ants, _ = _names(path)
    p1, p2 = CalPlotter(path, prefs=False), CalPlotter(path, prefs=False)
    try:
        r1 = p1.flags._add(_flag(ants[1]), "x")
        assert "another window" not in (r1["notify_text"] or "")
        r2 = p2.flags._add(_flag(ants[2]), "x")
        assert "also has pending flags in another window" in r2["notify_text"]
        assert "also pending in another window" in r2["flag_info"]
        r2b = p2.flags._add(_flag(ants[3]), "x")                     # said once
        assert "another window" not in (r2b["notify_text"] or "")
        assert "Pending elsewhere" in report_html(p2.flags)
        rep = p1.reader.commit_pending_flags(p1.flags.db.deltas(), backup=False)
        p1.flags.db.clear(record=False)
        assert "Written elsewhere since opened" in report_html(p2.flags)
        assert "Pending elsewhere" not in report_html(p2.flags)       # p1 let go
        rep = p2.reader.commit_pending_flags(p2.flags.db.deltas(), backup=False)
        assert "had been written elsewhere" in p2.flags._commit_details(rep)
    finally:
        p1.close()
        p2.close()
    assert not glob.glob(f"{path}{SH.MARKER_TAG}*.json")


def test_through_the_worker_class(tmp_path):
    """What a remote calplot calls in its worker (no kernel needed)."""
    from cubevis.toolbox.calplot.remote import REPEATABLE, CalplotRemoteBackend
    path = _table(tmp_path)
    ants, _ = _names(path)
    w1, w2 = CalplotRemoteBackend(path), CalplotRemoteBackend(path)
    w1.apply_flag_deltas([_flag(ants[1]).to_dict()], token="t1")
    sh = w2.flag_sharing()
    json.dumps(sh)                                                     # wire-safe
    assert len(sh["others"]) == 1 and "flag_sharing" in REPEATABLE
    w1.commit_pending_flags([_flag(ants[1]).to_dict()], backup=False)
    w2.apply_flag_deltas([_flag(ants[2]).to_dict()], token="t2")
    rep = w2.commit_pending_flags([_flag(ants[2]).to_dict()], backup=False)
    assert rep["changed_elsewhere"] > 0
    w1.close()
    w2.close()
