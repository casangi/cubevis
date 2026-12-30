"""The comparison the real-data interactive scripts run (``_interactive``):
applycal on the MS itself with its flags saved and put back, the reference
read from the flags applycal left, and visplot's calibrated column compared
with it.  Checked on the simulated set (a sim.G copy with W08's solutions
flagged), so a real dataset's ``--prepare`` runs code already tested.

Needs casatasks, xarray-ms and ``CALTABLES/sim``.
"""
from __future__ import annotations

import os
import shutil
import sys

import numpy as np

sys.path.insert(0, os.path.dirname(__file__))
import _interactive as W                 # noqa: E402
import test_calibration_onthefly as T    # noqa: E402


def test_compare_on_the_ms_itself(tmp_path):
    T._need()
    from cubevis.calibration import ApplySpec
    ms = W.copy_ms(os.path.join(T.SIM, "sim.ms"), tmp_path / "sim.ms")
    tab = str(tmp_path / "sim.G")
    shutil.copytree(os.path.join(T.SIM, "sim.G"), tab)
    T._flag_antenna(tab, 3)
    W.applycal_keeping_flags(ms, [dict(gaintable=[tab], applymode="calflag")])
    W.restore_before(ms)
    cases = [W.Case("all", pols=("RR", "LL")),
             W.Case("one field, W04&W08", field_names=["J1200+3400"], pols=("RR",),
                    baseline=("W04", "W08"))]
    ref = W.snapshot_reference(ms, cases, str(tmp_path / "ref.npz"))
    # the MS's own flags are back (none), CORRECTED_DATA kept
    from cubevis.xarray import _arcae_util as au
    t = au.open_table(ms)
    try:
        assert not au.as_bool(t.getcol("FLAG")).any()
        assert "CORRECTED_DATA" in t.columns()
    finally:
        t.close()
    stored = np.load(ref)
    assert np.isnan(stored["all__BASELINExTIME__AMPLITUDE__RR"]).all(axis=1).sum() == 9
    spec = ApplySpec.from_applycal([tab])
    report = tmp_path / "checks" / "compare.md"
    assert W.compare(ms, spec, cases, ref, workdir=str(tmp_path / "scratch"), report=report)
    text = report.read_text()
    assert "All agree." in text and "flagged by their solutions" in text
    assert "184,320" in text
    # and a different calibration does not agree
    other = ApplySpec.from_applycal([os.path.join(T.SIM, "sim.G")])
    assert not W.compare(ms, other, cases[:1], ref, workdir=str(tmp_path / "scratch2"))


def test_write_callib_round_trip(tmp_path):
    from cubevis.calibration import ApplySpec
    tab = tmp_path / "x.G"
    tab.mkdir()
    text = W.write_callib(tmp_path / "x.callib", [
        dict(caltable=str(tab), field="J1331+3030", tinterp="nearest", calwt=False,
             fldmap="J1331+3030"),
        dict(caltable=str(tab), field="2~8", tinterp="linear", calwt=False,
             fldmap="J1822-0938")])
    spec = ApplySpec.from_file(str(tmp_path / "x.callib"))
    assert len(spec.entries) == 2
    assert spec.entries[1].fldmap == "J1822-0938" and spec.entries[1].field == "2~8"
    assert "tinterp='nearest'" in text


def test_twhya_prepare_on_the_simulated_set(tmp_path):
    """interactive_twhya.py's --prepare, start to end (four rounds of
    tclean, gaincal, applycal, split, the references and the comparisons),
    on sim.ms standing in for twhya_calibrated.ms."""
    T._need()
    import interactive_twhya as TW
    d = tmp_path / "tw"
    rc = TW.main(["--prepare", str(d), "--ms", os.path.join(T.SIM, "sim.ms"),
                  "--field", "0", "--refant", "W02", "--niter", "50"])
    assert rc == 0
    for i in range(1, 5):
        assert "All agree." in (d / "checks" / f"compare-{i}.md").read_text()
    assert TW.main([str(d), "--compare"]) == 0


def test_field_selections_and_field_maps_as_3c391_uses_them(tmp_path):
    """The 3C391 Cal Library's forms: a field range on some entries, a field
    map by name with nearest interpolation on another -- against the
    applycal call that does the same (gainfield, interp)."""
    T._need()
    from cubevis.calibration import ApplySpec
    ms = W.copy_ms(os.path.join(T.SIM, "sim.ms"), tmp_path / "sim.ms")
    K, B, G = (os.path.join(T.SIM, f"sim.{x}") for x in "KBG")
    field = W.field_names(ms)[0]
    W.applycal_keeping_flags(ms, [dict(field=field, gaintable=[K, G, B],
                                       gainfield=["", field, ""],
                                       interp=["", "nearest", ""], calwt=False)])
    W.restore_before(ms)
    cases = [W.Case("field", field_names=[field], pols=("RR", "LL"), baseline=("W04", "W08"))]
    ref = W.snapshot_reference(ms, cases, str(tmp_path / "ref.npz"))
    W.write_callib(tmp_path / "x.callib", [
        dict(caltable=K, field="0~0", calwt=False),
        dict(caltable=G, field=field, tinterp="nearest", calwt=False, fldmap=field),
        dict(caltable=B, field="0~0", calwt=False)])
    spec = ApplySpec.from_file(str(tmp_path / "x.callib"))
    assert W.compare(ms, spec, cases, ref, workdir=str(tmp_path / "scratch"))
