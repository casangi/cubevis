"""visplot's "corrected (on the fly)" against applycal (stage A1a).

    CALTABLES=... pytest -q -rs tests/manual/calibration/test_calibration_onthefly.py

The exit test of A1a: what visplot draws from the data column
``CORRECTED (ON THE FLY)`` (``OnTheFlyReader``: the selection calibrated
into scratch data) equals what it draws from CORRECTED_DATA after
``applycal`` into a copy of the MS -- every sample's amplitude and phase,
and which samples are flagged -- for one table and a chain, on the whole
MS, on a selection, and narrowed by the size guard; a flagged solution and
a pending flag drawn on the calibrated data; a table changed after the
scratch data were made.  The remote half (the same through a kernel's
worker) is ``test_calibration_onthefly_remote.py``.

The argument and preference checks at the top need neither CASA nor the
tables.  The rest needs casatasks and xarray-ms in the same Python, and
``CALTABLES/sim`` (the simulated MS and its tables).
"""
from __future__ import annotations

import os
import shutil
import sys
import warnings

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, ROOT)
warnings.filterwarnings("ignore")

from cubevis.toolbox.visplot import onthefly_reader as O    # noqa: E402


def _env_path(name):
    v = os.environ.get(name)
    return os.path.abspath(os.path.expanduser(v)) if v else None


CALTABLES = _env_path("CALTABLES")
SIM = os.path.join(CALTABLES or "", "sim")


# ---------------------------------------------------------------------- #
# The arguments, the column's name, the preferences                        #
# ---------------------------------------------------------------------- #

def test_arguments():
    assert O.calibration_arguments() is None
    assert O.calibration_arguments(callib="", gaintable=[]) is None   # the task layers' empties
    a = O.calibration_arguments(gaintable=("a.G", "a.B"), interp="linear")
    assert a == {"gaintable": ["a.G", "a.B"], "interp": "linear"}
    with pytest.raises(ValueError, match="not both"):
        O.calibration_arguments(callib="c.txt", gaintable="a.G")
    with pytest.raises(ValueError, match="without gaintable"):
        O.calibration_arguments(interp="nearest")
    spec = O.spec_from_arguments({"gaintable": ["a.G", "a.B"], "interp": ["nearest", "linear,linear"]})
    assert [e.caltable for e in spec] == ["a.G", "a.B"]
    assert spec.entries[1].finterp == "linear"
    spec = O.spec_from_arguments({"callib": "caltable='x.G' calwt=False tinterp='nearest'"})
    assert spec.entries[0].tinterp == "nearest"


def test_datacolumn_names():
    for v in ("onthefly", "OTF", "on the fly", "corrected (on the fly)", "On-The-Fly"):
        assert O.normalize_datacolumn(v) == O.ON_THE_FLY
        assert O.is_on_the_fly(v)
    assert O.normalize_datacolumn("corrected") == "CORRECTED"
    assert O.normalize_datacolumn(None) == "DATA"
    assert not O.is_on_the_fly("DATA")


def test_preferences():
    from cubevis.toolbox.window import prefs as P
    d = P.builtin_defaults()
    assert d["calibration"] == {"scratch_gb": 2.0, "scratch_dir": None}
    assert d["calplot"]["flag_reach"] == []
    assert P.PREFS["calplot"]["flag_reach"].check(["channels", "receptors"]) == \
        ["receptors", "channels"]
    with pytest.raises(P.PrefError):
        P.PREFS["calplot"]["flag_reach"].check(["everything"])
    with pytest.raises(P.PrefError):
        P.PREFS["calibration"]["scratch_gb"].check(0)
    assert not [a for g, k, a in P.ARGUMENT_KEYS if g == "calibration"]


def test_coverage():
    C, f = O.Coverage, frozenset
    whole = C()
    assert whole.covers(C(time=(1, 2), antennas=f({"A"})))
    by_time = C(time=(0, 10))
    assert by_time.covers(C(time=(1, 2))) and not by_time.covers(C(time=(9, 11)))
    assert not by_time.covers(C())                              # all times: more
    ants = C(antennas=f({"A", "B"}))
    assert ants.covers(C(antennas=f({"A"})))
    assert ants.covers(C(baselines=f({f({"A", "Z"})})))       # a baseline with A
    assert not ants.covers(C(baselines=f({f({"Y", "Z"})})))
    assert not ants.covers(C(antennas=f({"Z"})))
    pairs = C(baselines=f({f({"A", "B"})}))
    assert pairs.covers(C(baselines=f({f({"A", "B"})})))
    assert not pairs.covers(C(antennas=f({"A"})))
    spw = C(spws=f({0}))
    assert spw.covers(C(spws=f({0}))) and not spw.covers(C(spws=f({0, 1}))) \
        and not spw.covers(C())


# ---------------------------------------------------------------------- #
# Against applycal                                                          #
# ---------------------------------------------------------------------- #

def _need():
    pytest.importorskip("casatasks")
    pytest.importorskip("xarray_ms")
    if not CALTABLES or not os.path.isdir(os.path.join(SIM, "sim.ms")):
        pytest.skip("CALTABLES/sim/sim.ms not found")


def _reader(ms, column="DATA"):
    from cubevis.toolbox.visplot.data.msv2_backend import MSv2Backend
    from cubevis.toolbox.visplot.local_visibility_reader import LocalVisibilityReader
    b = MSv2Backend(ms, data_column=column)
    b.open()
    return LocalVisibilityReader(b)


def _applycal(tmp_path, tables, tag, **kw):
    """visplot's reader on CORRECTED_DATA of a copy of the MS after
    applycal (the reference)."""
    from casatasks import applycal
    ref = str(tmp_path / f"ref-{tag}.ms")
    shutil.copytree(os.path.join(SIM, "sim.ms"), ref)
    applycal(vis=ref, gaintable=list(tables), applymode="calflag", flagbackup=False, **kw)
    return _reader(ref, "CORRECTED_DATA")


def _otf(tmp_path, spec, **kw):
    ms = os.path.join(SIM, "sim.ms")
    return O.OnTheFlyReader(_reader(ms), ms, spec, workdir=str(tmp_path / "scratch"), **kw)


def _sel(**kw):
    from cubevis.toolbox.visplot.selection import SelectionSpec
    return SelectionSpec(**kw)


def _raster(reader, sel, y, x, q, pol):
    from cubevis.toolbox.visplot.axes import Axis
    agg = reader.query_raster(Axis[y], Axis[x], Axis[q], sel, polarization=pol,
                              max_cells=10_000_000)[0]
    return np.asarray(agg.values, dtype=float)


#: (y, x) rasters compared: every baseline against time, and with one
#: baseline (a per-sample raster: one cell is one sample)
_VIEWS = (("BASELINE", "TIME"), ("CHANNEL", "TIME"))


def _same_as(otf, ref, sel_kw, views=_VIEWS, pols=("RR", "LL", "RL")):
    """Every compared raster of the on-the-fly reader equals the reference's
    (CORRECTED_DATA after applycal): values, and NaN where flagged."""
    import dataclasses
    n = 0
    for y, x in views:
        kw = dict(sel_kw)
        if y == "CHANNEL":
            kw.setdefault("baselines", [("W04", "W08")])
            kw.setdefault("spw", ["spw1"])
        for q in ("AMPLITUDE", "PHASE"):
            for pol in pols:
                s = _sel(data_column=O.ON_THE_FLY, **kw)
                a = _raster(otf, s, y, x, q, pol)
                r = _raster(ref, dataclasses.replace(s, data_column="CORRECTED"), y, x, q, pol)
                assert a.shape == r.shape, (y, x, q, pol, a.shape, r.shape)
                assert np.array_equal(np.isnan(a), np.isnan(r)), (y, x, q, pol, "flags")
                tol = 1e-3 if q == "PHASE" else 1e-5
                assert np.allclose(a, r, rtol=1e-5, atol=tol, equal_nan=True), (y, x, q, pol)
                n += 1
    return n


def test_one_table_whole_ms(tmp_path):
    _need()
    tab = os.path.join(SIM, "sim.G")
    ref = _applycal(tmp_path, [tab], "G")
    otf = _otf(tmp_path, O.spec_from_arguments({"gaintable": [tab]}))
    try:
        assert _same_as(otf, ref, {}) == 12
        assert len(otf._scratch) == 1                    # one scratch MS for every view
        # the calibration did something: DATA differs from it
        a = _raster(otf, _sel(data_column=O.ON_THE_FLY), "BASELINE", "TIME", "AMPLITUDE", "RR")
        d = _raster(otf, _sel(), "BASELINE", "TIME", "AMPLITUDE", "RR")
        assert not np.allclose(a, d, equal_nan=True)
        assert O.ON_THE_FLY in otf.metadata()["data_columns"]
    finally:
        otf.close()


def test_chain_on_a_selection(tmp_path):
    _need()
    tabs = [os.path.join(SIM, t) for t in ("sim.K", "sim.B", "sim.G")]
    ref = _applycal(tmp_path, tabs, "KBG")
    otf = _otf(tmp_path, O.spec_from_arguments({"gaintable": tabs}))
    try:
        t0, t1 = otf.metadata()["time_range"]
        kw = dict(spw=["spw1"], scan=["2", "3", "4"], time_range=(t0 + 700, t0 + 2500))
        _same_as(otf, ref, kw)
        assert len(otf._scratch) == 1
        cov = otf._scratch[0].coverage
        assert cov.spws == frozenset({1}) and cov.scans == frozenset({"2", "3", "4"})
        assert cov.time is None                          # under the limit: not narrowed
        # a view inside it uses the same scratch MS; one outside makes another
        _same_as(otf, ref, dict(kw, scan=["3"], antenna_names=["W06"]), views=_VIEWS[:1],
                 pols=("RR",))
        assert len(otf._scratch) == 1
        _same_as(otf, ref, dict(kw, spw=["spw0"]), views=_VIEWS[:1], pols=("RR",))
        assert len(otf._scratch) == 2
    finally:
        otf.close()


def test_narrowed_and_refused(tmp_path):
    _need()
    from cubevis.toolbox.visplot.data.reader import SelectionTooLargeError
    tab = os.path.join(SIM, "sim.G")
    ref = _applycal(tmp_path, [tab], "G")
    otf = _otf(tmp_path, O.spec_from_arguments({"gaintable": [tab]}))
    try:
        whole = otf.estimate(O.Coverage())
        # 10 antennas, 45 baselines, 80 integrations, 2 x 32 channels, 4 correlations
        assert whole == 45 * 80 * 64 * 4 * 8
        t0, _t1 = otf.metadata()["time_range"]
        kw = dict(time_range=(t0 + 600, t0 + 1800), antenna_names=["W06", "W10"])
        tight = otf.estimate(otf.coverage_of(_sel(**kw)))
        # a limit the time range alone does not meet: narrowed to the antennas too
        otf.limit_bytes = tight
        _same_as(otf, ref, kw, views=_VIEWS[:1])
        cov = otf._scratch[0].coverage
        assert cov.time is not None and cov.antennas == frozenset({"W06", "W10"})
        assert "W06" in otf.last_note or "&&" in otf.last_note
        # under any narrowing: refused with the estimate, nothing made
        otf.forget()
        otf.limit_bytes = 1000
        with pytest.raises(SelectionTooLargeError, match="scratch_gb"):
            _raster(otf, _sel(data_column=O.ON_THE_FLY, **kw), "BASELINE", "TIME",
                    "AMPLITUDE", "RR")
        assert not otf._scratch
    finally:
        otf.close()


def test_baselines_selected(tmp_path):
    _need()
    tab = os.path.join(SIM, "sim.G")
    ref = _applycal(tmp_path, [tab], "G")
    otf = _otf(tmp_path, O.spec_from_arguments({"gaintable": [tab]}))
    try:
        kw = dict(baselines=[("W04", "W08"), ("W12", "W02")])
        otf.limit_bytes = otf.estimate(otf.coverage_of(_sel(**kw)))
        _same_as(otf, ref, kw)
        assert otf._scratch[0].coverage.baselines is not None
        assert "&" in otf.casa_selection(otf._scratch[0].coverage).antenna
    finally:
        otf.close()


def _flag_antenna(tab, ant):
    """Flag every solution of antenna number *ant* in a table copy
    (casatools): its data are then flagged (applycal's calflag), where a
    few flagged solutions would only be interpolated over."""
    from casatools import table
    tb = table()
    tb.open(tab, nomodify=False)
    try:
        f = tb.getcol("FLAG")
        f[..., tb.getcol("ANTENNA1") == ant] = True
        tb.putcol("FLAG", f)
    finally:
        tb.close()


def test_flagged_solutions_and_a_table_changed(tmp_path, monkeypatch):
    _need()
    monkeypatch.setattr(O, "STAMP_SECONDS", 0.0)
    tab = str(tmp_path / "sim.G")
    shutil.copytree(os.path.join(SIM, "sim.G"), tab)
    otf = _otf(tmp_path, O.spec_from_arguments({"gaintable": [tab]}))
    try:
        ref = _applycal(tmp_path, [tab], "G0")
        _same_as(otf, ref, {}, views=_VIEWS[:1], pols=("RR",))
        first = otf._scratch[0].made.path
        _flag_antenna(tab, 3)                               # as calplot's Write flags would
        ref = _applycal(tmp_path, [tab], "G1")
        _same_as(otf, ref, {})
        assert otf._scratch[0].made.path != first          # made again
        r = _raster(ref, _sel(data_column="CORRECTED"), "BASELINE", "TIME", "AMPLITUDE", "RR")
        assert np.isnan(r).any()                            # the flagged solutions show
    finally:
        otf.close()


def test_pending_flag_on_calibrated_data(tmp_path):
    """A box drawn on the calibrated data is a pending flag of the user's
    MS, shown in both columns."""
    _need()
    tab = os.path.join(SIM, "sim.G")
    otf = _otf(tmp_path, O.spec_from_arguments({"gaintable": [tab]}))
    try:
        t0, _t1 = otf.metadata()["time_range"]
        s = _sel(data_column=O.ON_THE_FLY)
        a = _raster(otf, s, "BASELINE", "TIME", "AMPLITUDE", "RR")
        assert not np.isnan(a).all()
        out = otf.evaluate_flag_request({
            "flag": True, "selection": s, "kind": "raster", "x_axis": "TIME",
            "x0": t0 - 1, "x1": t0 + 900, "y_axis": "BASELINE", "y0": -0.5, "y1": 44.5,
            "polarization": "RR", "source": "test"})
        d = out["delta"]
        assert d is not None and out["counts"]
        from cubevis.toolbox.visplot.flag_model import FlagDelta
        otf.set_pending_flags([FlagDelta.from_dict(d)], version=1)
        a2 = _raster(otf, _sel(data_column=O.ON_THE_FLY, cache_generation=1),
                     "BASELINE", "TIME", "AMPLITUDE", "RR")
        d2 = _raster(otf, _sel(cache_generation=1), "BASELINE", "TIME", "AMPLITUDE", "RR")
        assert np.isnan(a2).sum() > np.isnan(a).sum()
        assert np.array_equal(np.isnan(a2), np.isnan(d2))   # the same samples in DATA
        assert not os.path.exists(os.path.join(SIM, "sim.ms", ".cubevis"))  # nothing written
    finally:
        otf.close()


def test_never_writes_the_ms(tmp_path):
    _need()
    from cubevis.calibration._spec import _newest
    ms = os.path.join(SIM, "sim.ms")
    before = _newest(ms)
    otf = _otf(tmp_path, O.spec_from_arguments({"gaintable": [os.path.join(SIM, "sim.G")]}))
    try:
        _raster(otf, _sel(data_column=O.ON_THE_FLY), "BASELINE", "TIME", "AMPLITUDE", "RR")
        scratch = otf._scratch[0].made.path
        assert scratch.startswith(str(tmp_path / "scratch"))
    finally:
        otf.close()
    assert _newest(ms) == before
    assert not os.path.exists(scratch)


def test_the_corrected_column_by_either_name():
    """xarray-ms names the MS's CORRECTED_DATA VISIBILITY_CORRECTED in some
    versions and keeps CORRECTED_DATA in others (twhya_calibrated.ms,
    2026-12-30): the backend reads either."""
    import xarray as xr
    from cubevis.toolbox.visplot.data.msv2_backend import MSv2Backend
    b = object.__new__(MSv2Backend)
    b._data_column = "CORRECTED_DATA"
    v = xr.DataArray(np.ones((2, 3), complex), dims=("time", "frequency"))
    for name in ("VISIBILITY_CORRECTED", "CORRECTED_DATA"):
        ds = xr.Dataset({"VISIBILITY": v * 0, name: v})
        assert b._resolve_vis(ds).equals(v)
    with pytest.raises(KeyError):
        b._resolve_vis(xr.Dataset({"VISIBILITY": v}))
    b._data_column = "DATA"
    assert b._resolve_vis(xr.Dataset({"VISIBILITY": v, "CORRECTED_DATA": v * 0})).equals(v)


def test_opens_after_gencal_made_warnings_errors():
    """gencal(caltype='antpos'), finding no offsets, leaves
    warnings.simplefilter('error', UserWarning) set for the session; the
    MS must still open, xarray-ms's metadata notes staying notes (the 3C391
    prepare, 2026-12-31)."""
    _need()
    from cubevis.toolbox.visplot.data.msv2_backend import MSv2Backend
    with warnings.catch_warnings():
        warnings.simplefilter("error", UserWarning)
        b = MSv2Backend(os.path.join(SIM, "sim.ms"))
        b.open()
        assert b._datatree is not None
