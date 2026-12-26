"""cubevis.calibration's CASA harness against applycal (stage A0).

    CALTABLES=... pytest -q -rs tests/manual/calibration/test_calibration_harness.py
    TL016B_MS=.../tl016b.ms CALTABLES=... pytest -q -rs ...   # the TL016B tables too

``CALTABLES``: a folder with ``sim/`` (the simulated MS and its tables)
and ``tl016b/`` (the TL016B tables), or a folder holding the TL016B
tables themselves.  Relative paths are from where pytest is run.
``-rs`` says why a test was skipped (no casatasks, no tables).

The exit test of A0: what the harness makes (mstransform with the Cal
Library, on a selection, into a scratch MS) equals ``applycal`` into a
copy -- the calibrated visibilities and the flags, row by row -- for G, B,
K and Fringe tables on the simulated MS (``CALTABLES/sim``), one at a time
and chained, on the whole MS and on a selection; a flagged solution flags
the same data; the session's cache sees a flag commit; the user's MS is
never written.  With ``TL016B_MS``, every TL016B table on that MS.

Needs casatasks (and casatools, to read both results for the
comparison).
"""
from __future__ import annotations

import glob
import os
import shutil
import sys
import warnings

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, ROOT)
pytest.importorskip("casatasks")
pytest.importorskip("arcae")
warnings.filterwarnings("ignore")

from cubevis.calibration import (ApplySpec, LocalCalibrationSession, Selection,   # noqa: E402
                                 resolve_engine)
from cubevis.calibration._spec import _newest                                     # noqa: E402

def _env_path(name):
    v = os.environ.get(name)
    return os.path.abspath(os.path.expanduser(v)) if v else None


CALTABLES = _env_path("CALTABLES")
SIM = os.path.join(CALTABLES or "", "sim")
TL016B_MS = _env_path("TL016B_MS")


def _need_sim():
    if not CALTABLES or not os.path.isdir(os.path.join(SIM, "sim.ms")):
        pytest.skip("CALTABLES/sim/sim.ms not found")


def _rows(path, column):
    """{(time, ant1, ant2, ddid): (data, flag)} of an MS (casatools: the test's
    reader, not the application's)."""
    from casatools import table
    tb = table()
    tb.open(path)
    try:
        c = {k: tb.getcol(k) for k in ("TIME", "ANTENNA1", "ANTENNA2", "DATA_DESC_ID",
                                       column, "FLAG")}
    finally:
        tb.close()
    keys = zip(np.round(c["TIME"], 3), c["ANTENNA1"], c["ANTENNA2"], c["DATA_DESC_ID"])
    return {k: (c[column][..., i], c["FLAG"][..., i]) for i, k in enumerate(keys)}


def _applycal(tmp_path, ms, tables, tag, **kw):
    from casatasks import applycal
    ref = str(tmp_path / f"ref-{tag}.ms")
    shutil.copytree(ms, ref)
    applycal(vis=ref, gaintable=list(tables), applymode="calflag", flagbackup=False, **kw)
    return _rows(ref, "CORRECTED_DATA")


def _same(made, ref, n_expected=None):
    got = _rows(made.path, made.datacolumn)
    assert got, "the harness wrote no rows"
    missing = [k for k in got if k not in ref]
    assert not missing, f"{len(missing)} rows not in applycal's result"
    if n_expected is not None:
        assert len(got) == n_expected
    worst = 0.0
    for k, (d, f) in got.items():
        rd, rf = ref[k]
        assert np.array_equal(f, rf), f"flags differ at {k}"
        ok = ~f
        if ok.any():
            worst = max(worst, float(np.max(np.abs(d[ok] - rd[ok]))))
            scale = max(1.0, float(np.max(np.abs(rd[ok]))))
            assert worst <= 1e-6 * scale, f"data differ by {worst} at {k}"
    return len(got)


@pytest.mark.parametrize("name", ["sim.G", "sim.B", "sim.K", "sim.fringe", "sim.T"])
def test_each_table_equals_applycal(tmp_path, name):
    _need_sim()
    ms, tab = os.path.join(SIM, "sim.ms"), os.path.join(SIM, name)
    ref = _applycal(tmp_path, ms, [tab], name)
    before = _newest(ms)
    eng = resolve_engine("CASA")
    whole = eng.corrected(ms, ApplySpec.from_applycal(tab), Selection(), str(tmp_path / "w.ms"))
    assert _same(whole, ref, n_expected=len(ref)) == len(ref)
    part = eng.corrected(ms, ApplySpec.from_applycal(tab), Selection(spw="1", antenna="0~3"),
                         str(tmp_path / "p.ms"))
    n = _same(part, ref)
    assert 0 < n < len(ref)
    assert _newest(ms) == before, "the user's MS was written"


@pytest.mark.parametrize("name", ["sim.G", "sim.B", "sim.K", "sim.fringe"])
def test_via_a_copy_equals_applycal(tmp_path, name):
    """The second way (the selection copied out, applycal on the copy),
    used when a table needs a writable MS (a VLBA gain curve): the same
    answers."""
    _need_sim()
    from cubevis.calibration._casa import CasaCalibrationEngine
    ms, tab = os.path.join(SIM, "sim.ms"), os.path.join(SIM, name)
    ref = _applycal(tmp_path, ms, [tab], name)
    before = _newest(ms)
    eng = CasaCalibrationEngine(via_copy=True)
    made = eng.corrected(ms, ApplySpec.from_applycal(tab), Selection(spw="1", antenna="0~3"),
                         str(tmp_path / "v.ms"))
    assert made.datacolumn == "CORRECTED_DATA"
    assert _same(made, ref) > 0
    assert _newest(ms) == before, "the user's MS was written"


def test_copy_carries_the_other_subtables(tmp_path):
    """A subtable mstransform does not carry (a VLBA MS's GAIN_CURVE) is
    copied into the scratch MS and named in its keywords."""
    _need_sim()
    from casatools import table
    from cubevis.calibration._casa import _copy_subtables
    from casatasks import mstransform
    ms = str(tmp_path / "with.ms")
    shutil.copytree(os.path.join(SIM, "sim.ms"), ms)
    shutil.copytree(os.path.join(ms, "SYSCAL"), os.path.join(ms, "GAIN_CURVE"))
    tb = table()
    tb.open(ms, nomodify=False)
    tb.putkeyword("GAIN_CURVE", "Table: " + os.path.join(ms, "GAIN_CURVE"))
    tb.close()
    out = str(tmp_path / "out.ms")
    mstransform(vis=ms, outputvis=out, datacolumn="data", spw="0", reindex=False)
    tb.open(out, nomodify=False)                   # (CASA 6.7's mstransform carries it;
    if "GAIN_CURVE" in tb.keywordnames():          #  take it away to test the copy)
        tb.removekeyword("GAIN_CURVE")
    tb.close()
    shutil.rmtree(os.path.join(out, "GAIN_CURVE"), ignore_errors=True)
    copied = _copy_subtables(ms, out)
    assert "GAIN_CURVE" in copied
    tb.open(out)
    assert tb.getkeyword("GAIN_CURVE").endswith(os.path.join("out.ms", "GAIN_CURVE"))
    tb.close()
    assert _copy_subtables(ms, out) == []                  # once only


def test_chained_tables_equal_applycal(tmp_path):
    _need_sim()
    ms = os.path.join(SIM, "sim.ms")
    tabs = [os.path.join(SIM, n) for n in ("sim.K", "sim.B", "sim.G")]
    ref = _applycal(tmp_path, ms, tabs, "chain", interp=["nearest", "linear,linear", "linear"])
    spec = ApplySpec.from_applycal(tabs, interp=["nearest", "linear,linear", "linear"])
    made = resolve_engine().corrected(ms, spec, Selection(), str(tmp_path / "c.ms"))
    assert _same(made, ref) == len(ref)


def test_flagged_solution_and_the_cache(tmp_path):
    """A solution flagged and written in calplot's reader flags the same
    data in both; the session makes the data again after the commit."""
    _need_sim()
    from cubevis.toolbox.calplot.flags import CalFlagDelta
    from cubevis.toolbox.calplot.reader import CalTableReader
    ms = os.path.join(SIM, "sim.ms")
    tab = str(tmp_path / "sim.G")
    shutil.copytree(os.path.join(SIM, "sim.G"), tab)
    with LocalCalibrationSession(workdir=str(tmp_path / "work")) as cs:
        spec = ApplySpec.from_applycal(tab)
        first = cs.corrected(ms, spec)
        again = cs.corrected(ms, spec)
        assert again.from_cache and again.path == first.path
        r = CalTableReader.open(tab)
        s = r.read("amplitude", include_flagged=False)
        info = r.info()
        pts = [(float(s.time[k]), info.antennas[int(s.antenna[k])], int(s.spw[k]), "*", 0)
               for k in range(3)]
        r.apply_flag_deltas([CalFlagDelta(flag=True, points=pts, reach=("receptors",))])
        assert r.commit_flags()["verified"]
        after = cs.corrected(ms, spec)
        assert not after.from_cache
        ref = _applycal(tmp_path, ms, [tab], "flagged")
        _same(after, ref)
        n_before = sum(f.sum() for _, f in _rows(first.path, "DATA").values()) \
            if os.path.isdir(first.path) else None
        n_after = sum(f.sum() for _, f in _rows(after.path, "DATA").values())
        assert n_before is None or n_after > n_before
    assert not os.path.exists(str(tmp_path / "work" / "x"))


def test_refuses_what_it_cannot_do(tmp_path):
    _need_sim()
    ms = os.path.join(SIM, "sim.ms")
    eng = resolve_engine()
    with pytest.raises(ValueError, match="no such table"):
        eng.corrected(ms, ApplySpec.from_applycal(str(tmp_path / "nope.G")), Selection(),
                      str(tmp_path / "o.ms"))
    with pytest.raises(ValueError, match="never writes"):
        eng.corrected(ms, ApplySpec.from_applycal(os.path.join(SIM, "sim.G")), Selection(),
                      os.path.join(ms, "inside.ms"))
    with pytest.raises(ValueError, match="nothing to apply"):
        eng.corrected(ms, ApplySpec(), Selection(), str(tmp_path / "o.ms"))
    with pytest.raises(ImportError, match="_calengine_NOPE"):
        resolve_engine("NOPE")


def test_session_keeps_a_few(tmp_path):
    _need_sim()
    ms = os.path.join(SIM, "sim.ms")
    spec = ApplySpec.from_applycal(os.path.join(SIM, "sim.G"))
    cs = LocalCalibrationSession(keep=2)
    work = cs.workdir
    paths = [cs.corrected(ms, spec, {"spw": w}).path for w in ("0", "1")]
    paths.append(cs.corrected(ms, spec, {"antenna": "0~2"}).path)
    assert len(cs.results()) == 2 and not os.path.exists(paths[0]) and os.path.isdir(paths[2])
    cs.close()
    assert not os.path.exists(work)


def _tl016b_tables():
    """The TL016B tables: in CALTABLES/tl016b, or CALTABLES itself."""
    if not (CALTABLES and TL016B_MS):
        return []
    where = os.path.join(CALTABLES, "tl016b")
    if not os.path.isdir(where):
        where = CALTABLES
    return sorted(p for p in glob.glob(os.path.join(where, "*"))
                  if os.path.isfile(os.path.join(p, "table.dat"))
                  and not p.endswith(".ms") and os.path.abspath(p) != TL016B_MS)


@pytest.mark.parametrize("tab", _tl016b_tables() or [None],
                         ids=lambda p: os.path.basename(p) if p else "none")
def test_tl016b(tmp_path, tab):
    if tab is None:
        pytest.skip("no TL016B tables: give TL016B_MS and CALTABLES (a folder of them, "
                    "or one with tl016b/ in it)")
    ref = _applycal(tmp_path, TL016B_MS, [tab], os.path.basename(tab), spw="0")
    made = resolve_engine().corrected(TL016B_MS, ApplySpec.from_applycal(tab), Selection(spw="0"),
                                      str(tmp_path / "t.ms"))
    assert _same(made, ref) > 0
