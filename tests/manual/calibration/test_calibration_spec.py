"""cubevis.calibration's ApplySpec: the Cal Library, without CASA (stage A0).

    pytest -q tests/manual/calibration/test_calibration_spec.py
"""
from __future__ import annotations

import os
import sys

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..", "..")))

from cubevis.calibration import ApplyEntry, ApplySpec, Selection, as_spec   # noqa: E402

TEXT = """# a pipeline's callib
caltable='cal.G' field='B0007+106; J0010+109,GRB021004' tinterp='nearest' calwt=False spwmap=[0, 0, 1]

   caltable="cal.B" finterp='cubic' fldmap='nearest'
#caltable='off.K'
caltable='cal.K' intent="CALIBRATE_PHASE*" obs='0' antmap=[0, 1] obsmap=[0] fldmap=[2, 2]
"""


def test_read_and_write_the_cal_library(tmp_path):
    s = ApplySpec.from_text(TEXT, base=str(tmp_path))
    assert len(s) == 3 and [e.name for e in s] == ["cal.G", "cal.B", "cal.K"]
    g, b, k = s.entries
    assert g.field == "B0007+106; J0010+109,GRB021004" and g.tinterp == "nearest"
    assert g.calwt is False and g.spwmap == [0, 0, 1]
    assert b.finterp == "cubic" and b.fldmap == "nearest" and b.tinterp is None
    assert k.intent == "CALIBRATE_PHASE*" and k.antmap == [0, 1] and k.fldmap == [2, 2]
    again = ApplySpec.from_text(s.to_text())
    assert again == s                                  # round trip, base aside
    assert s.tables() == [str(tmp_path / n) for n in ("cal.G", "cal.B", "cal.K")]
    path = str(tmp_path / "out.txt")
    s.write(path)
    back = ApplySpec.from_file(path)
    assert [e.caltable for e in back] == s.tables()    # written with absolute paths


def test_file_paths_are_from_its_folder(tmp_path):
    (tmp_path / "sub").mkdir()
    f = tmp_path / "sub" / "callib.txt"
    f.write_text("caltable='x.G'\n")
    assert as_spec(str(f)).tables() == [str(tmp_path / "sub" / "x.G")]
    assert as_spec("caltable='y.G'").entries[0].caltable == "y.G"


@pytest.mark.parametrize("bad,why", [
    ("field='x'", "no caltable"),
    ("caltable='a' tinterp='cubic'", "tinterp"),
    ("caltable='a' finterp='quadratic'", "finterp"),
    ("caltable='a' gaintype='G'", "unknown key"),
    ("caltable='a' field=x", "literal"),
    ("caltable='a' spwmap=[0, 1", "unclosed"),
    ("caltable='a' caltable='b'", "twice"),
    ("caltable='a' # note", "key=value"),
])
def test_bad_lines(bad, why):
    with pytest.raises(ValueError, match=why):
        ApplySpec.from_text("\n" + bad)
    with pytest.raises(ValueError, match="line 2"):
        ApplySpec.from_text("\n" + bad)


def test_from_applycal():
    s = ApplySpec.from_applycal(["a.K", "a.B", "a.G"], interp=["nearest", "linear,cubic", ""],
                                spwmap=[[], [0, 0], []], gainfield=["", "nearest", "J1"],
                                calwt=[False, True, True])
    k, b, g = s.entries
    assert (k.tinterp, k.finterp, k.spwmap, k.fldmap, k.calwt) == ("nearest", None, None, None, False)
    assert (b.tinterp, b.finterp, b.spwmap, b.fldmap) == ("linear", "cubic", [0, 0], "nearest")
    assert (g.tinterp, g.fldmap) == (None, "J1")
    one = ApplySpec.from_applycal("x.G", spwmap=[0, 0], interp="nearestflag")
    assert one.entries[0].spwmap == [0, 0] and one.entries[0].tinterp == "nearest"
    with pytest.raises(ValueError, match="phase-delay"):
        ApplySpec.from_applycal("x.G", interp="linearPD")


def test_identity_spwmap_and_selection():
    s = ApplySpec.from_text("caltable='a'\ncaltable='b' spwmap=[1, 1]")
    w = s.with_identity_spwmap(3)
    assert w.entries[0].spwmap == [0, 1, 2] and w.entries[1].spwmap == [1, 1]
    sel = Selection.of({"spw": "1", "antenna": "0~3", "field": None})
    assert sel.items() == [("spw", "1"), ("antenna", "0~3")] and "spw='1'" in sel.describe()
    assert Selection.of(None).describe() == "all"


def test_describe(tmp_path):
    from cubevis.xarray.caltab import synthetic_caltab, write_caltab
    pytest.importorskip("arcae")
    t = write_caltab(synthetic_caltab("G", nant=3, ntime=3, seed=1), str(tmp_path / "t.G"))
    s = ApplySpec((ApplyEntry(caltable=t, spwmap=[0, 7]), ApplyEntry(caltable=str(tmp_path / "no.B"))))
    d = s.describe()
    assert d[0]["exists"] and d[0]["type"] == "G" and d[0]["spws"] == [0, 1]
    assert any("[7]" in p for p in d[0]["problems"])
    assert d[1]["problems"] == ["no such table"]
    stamp0 = s.stamp()
    import time
    time.sleep(0.02)
    from cubevis.toolbox.calplot.reader import CalTableReader
    r = CalTableReader.open(t)
    s0 = r.read("amplitude", include_flagged=False)
    r.set_flags(True, antenna=r.info().antennas[int(s0.antenna[0])])
    r.commit_flags()
    assert s.stamp() != stamp0                         # a flag commit is seen


def test_another_engine_by_name(tmp_path, monkeypatch):
    """``resolve_engine("NAME")``: a module ``_calengine_NAME`` with a class
    ``Engine`` (as ``_gclean_NAME`` for interactive clean)."""
    from cubevis.calibration import CalibrationEngine, LocalCalibrationSession, resolve_engine
    from cubevis.calibration import CorrectedData
    (tmp_path / "_calengine_STUB.py").write_text(
        "import os\n"
        "from cubevis.calibration import CorrectedData\n"
        "class Engine:\n"
        "    name = 'STUB'\n"
        "    calls = 0\n"
        "    def capabilities(self):\n"
        "        return {'jones'}\n"
        "    def corrected(self, vis, spec, selection, outputvis):\n"
        "        Engine.calls += 1\n"
        "        os.makedirs(outputvis)\n"
        "        return CorrectedData(path=outputvis, selection=selection, engine='STUB')\n")
    monkeypatch.syspath_prepend(str(tmp_path))
    eng = resolve_engine("STUB")
    assert isinstance(eng, CalibrationEngine) and eng.capabilities() == {"jones"}
    ms = tmp_path / "x.ms"
    ms.mkdir()
    with LocalCalibrationSession("STUB", workdir=str(tmp_path / "w")) as cs:
        a = cs.corrected(str(ms), "caltable='t.G'", {"spw": "0"})
        b = cs.corrected(str(ms), "caltable='t.G'", {"spw": "0"})
        c = cs.corrected(str(ms), "caltable='t.G'", {"spw": "1"})
        assert isinstance(a, CorrectedData) and b.from_cache and not c.from_cache
        assert type(eng).calls == 2
    with pytest.raises(ImportError, match="_calengine_NOPE"):
        resolve_engine("NOPE")
