"""calplot's flag operations, without the window (slice C2a, 2026-12-22).

    pytest -q tests/manual/calplot/test_calplot_flags.py

What a flag operation is (``toolbox/calplot/flags.py``: solutions named
by time, antenna, window, receptor and channel, widened by a reach), how
a box or a click on a plot becomes one (from ``panel.panel_points``:
exactly what is drawn there), how the reader applies the pending list
(``apply_flag_deltas``: the store's flags with the whole list applied, in
order) and writes it (the four ``FlagCommitter`` methods over
``caltab.commit_flags``), on tables written here with arcae.

With a Jupyter kernel (``python3`` here; ``CUBEVIS_TEST_KERNEL``), the
same through the remote reader, including a worker that lost the list.
With ``CALTABLES``, a flag, commit and restore on a copy of each real
table.
"""
from __future__ import annotations

import glob
import json
import os
import shutil
import sys
import warnings

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, ROOT)
pytest.importorskip("xarray")
pytest.importorskip("arcae")
warnings.filterwarnings("ignore")

from cubevis.toolbox.calplot import flags as F                               # noqa: E402
from cubevis.toolbox.calplot.grid_source import CalView, default_views        # noqa: E402
from cubevis.toolbox.calplot.panel import panel_data, panel_points            # noqa: E402
from cubevis.toolbox.calplot.reader import CalTableReader                     # noqa: E402
from cubevis.toolbox.flagging import FlagCommitter                            # noqa: E402
from cubevis.xarray import _arcae_util as au                                  # noqa: E402
from cubevis.xarray.caltab import synthetic_caltab, write_caltab              # noqa: E402

KERNEL = os.environ.get("CUBEVIS_TEST_KERNEL", "python3")
CALTABLES = os.environ.get("CALTABLES")


def _table(tmp_path, kind="G", name=None, **kw):
    kw.setdefault("nant", 5)
    kw.setdefault("ntime", 6)
    kw.setdefault("seed", 11)
    kw.setdefault("flag_fraction", 0.1)
    return write_caltab(synthetic_caltab(kind, **kw), str(tmp_path / (name or f"t.{kind}")))


def _flagged(r, quantity="amplitude", **sel):
    """{(time, antenna, spw, receptor, channel): flag} of every solution."""
    s = r.read(quantity, **sel)
    info = r.info()
    return {(float(s.time[k]), info.antennas[int(s.antenna[k])], int(s.spw[k]),
             info.receptors[int(s.receptor[k])], int(s.channel[k])): bool(s.flag[k])
            for k in range(len(s))}


def _unflagged_point(r, quantity="amplitude", k=0):
    s = r.read(quantity, include_flagged=False)
    info = r.info()
    return (float(s.time[k]), info.antennas[int(s.antenna[k])], int(s.spw[k]),
            info.receptors[int(s.receptor[k])], int(s.channel[k]))


# ---------------------------------------------------------------------- #
# the operation                                                            #
# ---------------------------------------------------------------------- #

def test_delta_round_trip_and_db():
    d = F.CalFlagDelta(flag=True, points=[(1.5e9, "A01", 0, "pol_0", 0), ("*", "A02", "*", "*", "*")],
                       reach=["spws", "receptors"], reason="RFI", n_solutions=7,
                       provenance={"tool": "box", "box": [1, 2, 3, 4]})
    assert d.reach == ("receptors", "spws")                  # REACHES' order
    e = F.CalFlagDelta.from_dict(json.loads(json.dumps(d.to_dict())))
    assert (e.points, e.reach, e.reason, e.n_solutions, e.delta_id, e.flag) == \
        (d.points, d.reach, d.reason, d.n_solutions, d.delta_id, d.flag)
    assert e.info["box"] == [1, 2, 3, 4]
    assert "Flag 7 solutions" in d.describe() and "all receptors" in d.describe()
    db = F.CalFlagDB()
    db.add(d)
    db.add(F.CalFlagDelta(flag=False, points=[(1.5e9, "A01", 0, "pol_0", 0)]))
    assert [x.seq for x in db.deltas()] == [1, 2]
    db.undo()
    assert len(db) == 1
    db.redo()
    text = db.to_jsonl({"source": "t.G"})
    assert json.loads(text.splitlines()[0])["format"] == F.JSONL_FORMAT
    db2 = F.CalFlagDB.from_jsonl(text)
    assert [x.delta_id for x in db2.deltas()] == [x.delta_id for x in db.deltas()]
    with pytest.raises(ValueError):
        F.CalFlagDelta.from_dict({"kind": "visplot", "flag": True})


def test_points_and_reach(tmp_path):
    r = CalTableReader.open(_table(tmp_path, "B", nchan=8))
    info = r.info()
    s = r.read("amplitude", antenna="A01", spw=0, channel=(2, 3))
    pts, n = F.points_of(s, info)
    assert n == len(s) and len(pts) == len(s)
    assert all(p[1] == "A01" and p[2] == 0 and p[4] in (2, 3) for p in pts)
    pts, _ = F.points_of(s, info, ["channels", "receptors"])
    assert all(p[3] == F.ANY and p[4] == F.ANY for p in pts)
    assert len(pts) == len(set(np.unique(s.time)))           # one per time
    pair = r.read("amplitude", antenna="A01", spw=0, receptor_pair=True)
    assert all(p[3] == F.ANY for p in F.points_of(pair, info)[0])


def test_evaluated_points_name_the_solution(tmp_path):
    r = CalTableReader.open(_table(tmp_path, "K"))
    s = r.evaluate("phase", antenna="A02", nfreq=16)
    pts, n = F.points_of(s, r.info())
    assert n == len(s) and all(p[4] == F.ANY for p in pts)
    assert len(pts) == len(r.read("delay", antenna="A02"))


# ---------------------------------------------------------------------- #
# applying the pending list                                                #
# ---------------------------------------------------------------------- #

def test_apply_is_the_whole_list(tmp_path):
    r = CalTableReader.open(_table(tmp_path))
    before = _flagged(r)
    p = _unflagged_point(r)
    d1 = F.CalFlagDelta(flag=True, points=[p])
    assert r.apply_flag_deltas([d1]) == {"flagged": 1, "unflagged": 0}
    after = _flagged(r)
    assert after[p] and sum(after[k] != before[k] for k in before) == 1
    s = r.read("amplitude")
    assert s.pending is not None and int(s.pending.sum()) == 1
    assert r.apply_flag_deltas([d1]) == {"flagged": 1, "unflagged": 0}      # again: the same
    d2 = F.CalFlagDelta(flag=False, points=[p])                                # a later unflag wins
    assert r.apply_flag_deltas([d1, d2]) == {"flagged": 0, "unflagged": 0}
    assert r.apply_flag_deltas([d1, d2, d1])["flagged"] == 1
    assert r.apply_flag_deltas([]) == {"flagged": 0, "unflagged": 0}
    assert _flagged(r) == before
    # dicts (from a file or the wire) work as well
    r.apply_flag_deltas([json.loads(json.dumps(d1.to_dict()))])
    assert _flagged(r)[p]


def test_unflag_a_stored_flag(tmp_path):
    r = CalTableReader.open(_table(tmp_path))
    flagged = [k for k, v in _flagged(r).items() if v]
    assert flagged, "the synthetic table has flagged solutions"
    out = r.apply_flag_deltas([F.CalFlagDelta(flag=False, points=[flagged[0]])])
    assert out == {"flagged": 0, "unflagged": 1}
    s = r.read("amplitude")
    assert int(s.pending.sum()) == 1 and not s.flag[s.pending][0]


@pytest.mark.parametrize("reach,count", [
    (("receptors",), lambda info: len(info.receptors)),
    (("spws",), lambda info: len(info.spws)),
    (("antennas",), lambda info: len(info.antennas)),
    (("channels",), lambda info: info.spws[0].nchan),
])
def test_reaches(tmp_path, reach, count):
    r = CalTableReader.open(_table(tmp_path, "B", nchan=4))
    info = r.info()
    p = _unflagged_point(r)
    s = r.read("amplitude", antenna=p[1], spw=p[2], receptor=p[3], channel=(p[4], p[4]),
               time=(p[0], p[0]))
    pts, _ = F.points_of(s, info, reach)
    assert len(pts) == 1
    r.apply_flag_deltas([F.CalFlagDelta(flag=True, points=pts, reach=reach)])
    after = _flagged(r)
    took = {k for k in after if _matches(k, pts[0])}
    assert len(took) == count(info)                      # every solution the reach names
    assert all(after[k] for k in took)


def _matches(k, p):
    # the synthetic windows' times differ by 1 s (solutions 60 s apart): the same interval
    return all(pv == F.ANY or (abs(kv - pv) < 20 if i == 0 else kv == pv)
               for i, (kv, pv) in enumerate(zip(k, p)))


def test_saved_operation_on_the_table_opened_again(tmp_path):
    path = _table(tmp_path)
    r = CalTableReader.open(path)
    p = _unflagged_point(r, k=3)
    db = F.CalFlagDB()
    db.add(F.CalFlagDelta(flag=True, points=[p], reason="test"))
    text = db.to_jsonl()
    r2 = CalTableReader.open(path)
    _, deltas = F.CalFlagDB.parse_jsonl(text)
    r2.apply_flag_deltas(deltas)
    assert _flagged(r2)[p]


# ---------------------------------------------------------------------- #
# a box or a click on a plot                                               #
# ---------------------------------------------------------------------- #

def test_box_takes_what_is_drawn(tmp_path):
    r = CalTableReader.open(_table(tmp_path))
    info = r.info()
    view = default_views(info)[0]                        # G: phase against time
    P = panel_points(r, view, antennas=[1])
    shown = np.nonzero(P.shown)[0]
    k = shown[len(shown) // 2]
    box = {"x0": P.x[k] - 1, "x1": P.x[k] + 1, "y0": P.y[k] - 1e-6, "y1": P.y[k] + 1e-6}
    d = F.delta_from_box(P, info, box, reason="spike")
    assert d is not None and d.n_solutions >= 1
    assert all(p[1] == info.antennas[1] for p in d.points)
    assert d.info["tool"] == "box" and d.info["quantity"] == "phase"
    r.apply_flag_deltas([d])
    P2 = panel_points(r, view, antennas=[1])
    assert int(P2.shown.sum()) == int(P.shown.sum()) - d.n_solutions
    # a box over nothing: no operation
    assert F.delta_from_box(P, info, {"x0": -1, "x1": -0.5, "y0": 1e6, "y1": 2e6}) is None
    # the whole plot: every drawn solution, flagged solutions left out
    whole = {"x0": -1e18, "x1": 1e18, "y0": -1e9, "y1": 1e9}
    d = F.delta_from_box(P2, info, whole, flag=False)
    assert d.n_solutions == int(P2.shown.sum())


def test_box_with_show_flagged_unflags(tmp_path):
    r = CalTableReader.open(_table(tmp_path))
    info = r.info()
    view = default_views(info)[0]
    P = panel_points(r, view, show_flagged=True)
    whole = {"x0": -1e18, "x1": 1e18, "y0": -1e9, "y1": 1e9}
    d = F.delta_from_box(P, info, whole, flag=False)
    r.apply_flag_deltas([d])
    assert r.pending_counts()["unflagged"] > 0
    assert not any(_flagged(r, "phase").values())


def test_click(tmp_path):
    r = CalTableReader.open(_table(tmp_path))
    info = r.info()
    view = default_views(info)[0]
    P = panel_points(r, view, antennas=[2])
    k = int(np.nonzero(P.shown)[0][0])
    click = {"x": P.x[k] + 2.0, "y": P.y[k], "px": 1.0, "py": 0.1}     # 2 px away
    d = F.delta_from_click(P, info, click)
    assert d is not None and d.info["tool"] == "click"
    assert any(abs(p[0] - P.s.time[k]) < 1e-3 for p in d.points)
    far = {"x": P.x[k] + 1e9, "y": P.y[k], "px": 1.0, "py": 0.1}
    assert F.delta_from_click(P, info, far) is None


def test_panel_data_unchanged_by_the_split(tmp_path):
    """``panel_data`` draws from ``panel_points``: the same points."""
    r = CalTableReader.open(_table(tmp_path, "B", nchan=6))
    for view in default_views(r.info()):
        d = panel_data(r, view, antennas=[0])
        P = panel_points(r, view, antennas=[0])
        assert d["n"] == int(P.shown.sum())
        assert np.allclose(d["pts"]["x"], P.x[P.shown]) and np.allclose(d["pts"]["y"], P.y[P.shown])


# ---------------------------------------------------------------------- #
# writing (FlagCommitter)                                                  #
# ---------------------------------------------------------------------- #

def test_committer(tmp_path):
    path = _table(tmp_path)
    r = CalTableReader.open(path)
    assert isinstance(r, FlagCommitter)
    caps = r.flag_commit_capabilities()
    assert caps["write"] and caps["format"] == "casa-caltab"
    before = _flagged(r)
    p, q = _unflagged_point(r, k=0), _unflagged_point(r, k=5)
    deltas = [F.CalFlagDelta(flag=True, points=[p]), F.CalFlagDelta(flag=True, points=[q])]
    dry = r.commit_pending_flags(deltas, dry_run=True)
    assert dry["expected_changes"] == 2 and dry["written"] == 0
    assert not r.list_flag_backups()
    rep = r.commit_pending_flags(deltas)
    assert rep["written"] == 2 and rep["verified"] and rep["backup"]
    assert r.pending_counts() == {"flagged": 0, "unflagged": 0}      # written: not pending
    assert int(r.read("amplitude").pending.sum()) == 0
    fresh = _flagged(CalTableReader.open(path))
    assert fresh[p] and fresh[q] and sum(fresh[k] != before[k] for k in before) == 2
    backups = r.list_flag_backups()
    assert len(backups) == 1 and "2 flagged" in backups[0]["summary"]
    # nothing more to write
    again = r.commit_pending_flags([])
    assert again["written"] == 0 and again["verified"]
    # restore: the table and this reader as before
    out = r.restore_flag_backup(backups[0]["path"])
    assert out["verified"]
    assert _flagged(CalTableReader.open(path)) == before == _flagged(r)


def test_synthetic_tree_cannot_be_written():
    r = CalTableReader.open(synthetic_caltab("G", nant=3, ntime=3))
    caps = r.flag_commit_capabilities()
    assert not caps["write"] and caps["write_reason"]


# ---------------------------------------------------------------------- #
# remote                                                                   #
# ---------------------------------------------------------------------- #

def _have_kernel() -> bool:
    try:
        from jupyter_client.kernelspec import KernelSpecManager
        return KERNEL in KernelSpecManager().find_kernel_specs()
    except Exception:
        return False


@pytest.fixture()
def remote(tmp_path):
    if not _have_kernel():
        pytest.skip(f"no Jupyter kernel {KERNEL!r}")
    from cubevis.toolbox.calplot.remote import RemoteCalTableReader
    old = os.environ.get("PYTHONPATH")
    os.environ["PYTHONPATH"] = ROOT + (os.pathsep + old if old else "")
    path = _table(tmp_path)
    rr = RemoteCalTableReader(path, KERNEL)
    yield path, rr
    rr.close()
    if old is None:
        os.environ.pop("PYTHONPATH", None)
    else:
        os.environ["PYTHONPATH"] = old


def test_remote_flags(remote):
    path, rr = remote
    local = CalTableReader.open(path)
    p = _unflagged_point(local, k=2)
    d = F.CalFlagDelta(flag=True, points=[p])
    assert rr.apply_flag_deltas([d]) == {"flagged": 1, "unflagged": 0}
    assert rr.flag_token
    s = rr.read("amplitude")
    assert int(s.pending.sum()) == 1
    # the worker loses the list (as a new worker would): the next read puts it back
    rr.connection.call("apply_flag_deltas", deltas=[], token="")
    s = rr.read("amplitude")
    assert int(s.pending.sum()) == 1
    assert rr.flag_commit_capabilities()["write"]
    rep = rr.commit_pending_flags([d])
    assert rep["written"] == 1 and rep["verified"] and rr.flag_token == ""
    assert _flagged(CalTableReader.open(path))[p]
    assert int(rr.read("amplitude").pending.sum()) == 0
    b = rr.list_flag_backups()
    assert len(b) == 1 and b[0]["summary"]
    assert rr.restore_flag_backup(b[0]["path"])["verified"]
    assert not _flagged(CalTableReader.open(path))[p]


# ---------------------------------------------------------------------- #
# real tables (CALTABLES)                                                  #
# ---------------------------------------------------------------------- #

def _real_tables():
    if not CALTABLES:
        return []
    return sorted(p for p in glob.glob(os.path.join(CALTABLES, "*", "*"))
                  if au.is_table(p) and au.table_info(p).get("type") == "Calibration")


@pytest.mark.parametrize("src", _real_tables() or [None],
                         ids=lambda p: os.path.basename(p) if p else "none")
def test_real_table_flag_commit_restore(tmp_path, src):
    if src is None:
        pytest.skip("CALTABLES not set")
    path = str(tmp_path / os.path.basename(src))
    shutil.copytree(src, path)
    r = CalTableReader.open(path)
    info = r.info()
    view = default_views(info)[0]
    P = panel_points(r, view, antennas=[0])
    if not P.shown.any():
        pytest.skip("nothing drawn for the first antenna")
    k = int(np.nonzero(P.shown)[0][0])
    d = F.delta_from_box(P, info, {"x0": P.x[k], "x1": P.x[k], "y0": P.y[k], "y1": P.y[k]},
                         reach=("receptors",))
    assert d is not None
    before = _flagged(r, view.quantity)
    rep = r.commit_pending_flags([d])
    assert rep["verified"] and rep["written"] >= 1
    after = _flagged(CalTableReader.open(path), view.quantity)
    assert sum(after[x] != before[x] for x in before) == rep["written"]
    r.restore_flag_backup(r.list_flag_backups()[0]["path"])
    assert _flagged(CalTableReader.open(path), view.quantity) == before


@pytest.mark.parametrize("name,reach", [("tl016b/cal1.apcal", "spws"),
                                        ("tl016b/tl016b.tsys", "antennas")])
def test_real_reach_finds_the_same_interval(name, reach):
    """TL016B's windows' solution times differ by a fraction of a second,
    and its Tsys antennas have times of their own: a reach still takes
    the solution of the same interval in each, and only that one."""
    src = os.path.join(CALTABLES or "", name)
    if not CALTABLES or not os.path.isdir(src):
        pytest.skip(f"no {name} in CALTABLES")
    r = CalTableReader.open(src)
    info = r.info()
    q = default_views(info)[0].quantity
    s = r.read(q, include_flagged=False)
    k = len(s) // 2
    one = s.where(np.arange(len(s)) == k)
    pts, _ = F.points_of(one, info, (reach,))
    r.apply_flag_deltas([F.CalFlagDelta(flag=True, points=pts, reach=(reach,))])
    t0, col = float(one.time[0]), "spw" if reach == "spws" else "antenna"
    after = r.read(q)
    took = after.where(after.pending)
    # at most one solution per window (or antenna), each close in time
    keys = getattr(took, col)
    assert len(np.unique(keys)) == len(keys) >= 2
    assert np.all(np.abs(took.time - t0) < 300)
    assert np.all(took.receptor == one.receptor[0]) and np.all(took.channel == one.channel[0])


# ---------------------------------------------------------------------- #
# against CASA: flagdata, and the data flags applycal derives (casatasks)  #
# ---------------------------------------------------------------------- #

def _casa_flags(path):
    from casatools import table
    tb = table()
    tb.open(path)
    try:
        return tb.getcol("FLAG")
    finally:
        tb.close()


def test_same_flags_as_flagdata(tmp_path):
    """calplot's flags on a fringe table equal CASA's ``flagdata`` with the
    same selection (2026-12-26, T17 of the calibration team's list): with
    "All receptors" every element of the row; one receptor alone, its
    four elements (phase, delay, rate, dispersive delay) and not the
    other's -- which ``flagdata`` cannot select on such a table."""
    import datetime
    pytest.importorskip("casatasks")
    from casatasks import flagdata
    src = os.path.join(CALTABLES or "", "tl016b", "tl016b.gff")
    if not CALTABLES or not os.path.isdir(src):
        pytest.skip("no tl016b/tl016b.gff in CALTABLES")
    ours, theirs, one = (str(tmp_path / n) for n in ("cp.gff", "casa.gff", "one.gff"))
    for p in (ours, theirs, one):
        shutil.copytree(src, p)
    r = CalTableReader.open(ours)
    s = r.read("delay", antenna="BR", spw=0, receptor="pol_0", include_flagged=False)
    times = sorted(set(float(t) for t in s.time))[:3]
    pts = [(t, "BR", 0, F.ANY, 0) for t in times]
    r.apply_flag_deltas([F.CalFlagDelta(flag=True, points=pts, reach=("receptors",))])
    assert r.commit_flags()["verified"]
    for t in times:
        f = lambda x: datetime.datetime.fromtimestamp(x, datetime.timezone.utc).strftime(
            "%Y/%m/%d/%H:%M:%S.%f")[:-5]
        flagdata(vis=theirs, mode="manual", antenna="BR", spw="0",
                 timerange=f"{f(t - 1)}~{f(t + 1)}", flagbackup=False)
    assert np.array_equal(_casa_flags(ours), _casa_flags(theirs))
    # one receptor: its four elements of each of those rows, nothing else
    r1 = CalTableReader.open(one)
    r1.apply_flag_deltas([F.CalFlagDelta(flag=True, points=[(t, "BR", 0, "pol_0", 0)
                                                               for t in times])])
    assert r1.commit_flags()["verified"]
    before, after = _casa_flags(src), _casa_flags(one)
    rows = np.nonzero((after != before).any(axis=(0, 1)))[0]
    assert len(rows) == 3
    assert after[:4, :, rows].all() and np.array_equal(after[4:, :, rows], before[4:, :, rows])
