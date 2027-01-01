#!/usr/bin/env python3
"""Calibration on the fly with real ALMA data: TW Hya self-calibration.

The CASA guide "First Look at Self Calibration" (CASA 6.6.1) starts from
``twhya_calibrated.ms`` (already calibrated, from the "First Look" data
package) and self-calibrates TW Hya (field 5) in four rounds, each on the
data the round before split off:

====  =====================  ===========================================
round  MS                    table
====  =====================  ===========================================
1      twhya_calibrated.ms   phase_1.cal  phase, solint inf, gaintype G
2      twhya_selfcal_1.ms    phase_2.cal  phase, 170 s, G (some solutions fail)
3      twhya_selfcal_2.ms    phase_3.cal  phase, 30 s, gaintype T (one for both)
4      twhya_selfcal_3.ms    amp.cal      amplitude and phase, inf, after phase_3
====  =====================  ===========================================

``--prepare`` runs them on a copy (its tclean non-interactive,
``--niter``: the tables only need some model), runs each round's applycal
for the reference, and compares visplot's calibrated column of each MS
with it.  Linear feeds (XX, YY), many antennas, a field selection, failed
solutions (round 2), single-polarization solutions applied to both (round
3), and two tables in a chain (round 4)::

    python interactive_twhya.py --prepare /data/try/twhya --ms twhya_calibrated.ms
    python interactive_twhya.py /data/try/twhya             # the steps to look at
    python interactive_twhya.py /data/try/twhya --compare   # the numbers again

Needs casatasks and casatools, xarray-ms, and this checkout on
PYTHONPATH.  The folder needs a few times the MS's size.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _interactive as W                                   # noqa: E402
from _interactive import Step                              # noqa: E402

TITLE = "Calibration on the fly with the ALMA TW Hya self-calibration"
FIELD = "5"
REF = "DV22"


def _paths(d: Path) -> dict:
    return {"D": str(d), "MS": str(d / "twhya_calibrated.ms"),
            "MS1": str(d / "twhya_selfcal_1.ms"), "MS2": str(d / "twhya_selfcal_2.ms"),
            "MS3": str(d / "twhya_selfcal_3.ms"),
            "P1": str(d / "phase_1.cal"), "P2": str(d / "phase_2.cal"),
            "P3": str(d / "phase_3.cal"), "AP": str(d / "amp.cal"),
            "C1": str(d / "round1.callib"), "C2": str(d / "round2.callib"),
            "C3": str(d / "round3.callib"), "C4": str(d / "round4.callib")}


STEPS = [
    Step("TW Hya", "Round 1: a phase table on the target",
         'from cubevis import visplot\n'
         'visplot(vis="{MS}", callib="{C1}", datacolumn="onthefly",\n'
         '        layout="one", panels=[dict(kind="scatter")],\n'
         '        scatter_avg_chan="all", scatter_avg_time=30)\n'
         'Field TW Hya (5), Phase vs Time, a baseline WITH DV22 (the reference antenna: '
         'its baselines show each other antenna\'s correction), XX and YY; DATA then OTF.  '
         'Unaveraged, one channel of one integration is mostly noise (TW Hya is weak): '
         'its phase fills ±180° in both columns.',
         'DATA: a phase offset from scan to scan (solint inf: one solution a scan, a few '
         'tens of degrees).  OTF: those offsets gone, the scans at one level near the '
         'source\'s own phase.  Other fields: OTF equals DATA (the round-1 Cal Library '
         'selects field 5 only).'),
    Step("TW Hya", "Round 2: failed solutions flag data",
         'visplot(vis="{MS1}", callib="{C2}", datacolumn="onthefly", flag_show_flagged=True)\n'
         'Field TW Hya, Baseline vs Time, XX.',
         'Light blue where gaincal flagged solutions (low signal to noise, the guide\'s "a '
         'number of failed solutions"); the Calibration drawer counts them.  DATA: none.'),
    Step("TW Hya", "Round 2: the solutions in calplot",
         'Calibration drawer: ↗ on phase_2.cal; plot SNR vs Time and Phase vs Time, iterate '
         'over antennas.',
         'Flagged solutions where the light blue is; phases within ±30°.'),
    Step("TW Hya", "Round 3: one solution for both polarizations",
         'visplot(vis="{MS2}", callib="{C3}", datacolumn="onthefly",\n'
         '        scatter_avg_chan="all", scatter_avg_time=30)\n'
         'Field TW Hya, Phase vs Time, a baseline with DV22, XX and YY; DATA then OTF.',
         'XX and YY move together (gaintype T: the same correction for both).'),
    Step("TW Hya", "Round 4: two tables, amplitude and phase",
         'visplot(vis="{MS3}", callib="{C4}", datacolumn="onthefly")\n'
         'The drawer lists phase_3.cal then amp.cal.  Field TW Hya, Amplitude vs UV distance.',
         'Scatter smaller than DATA\'s; the amplitude level kept (solnorm).  Open amp.cal in '
         'calplot: amplitudes near 1, some offset between XX and YY.'),
    Step("TW Hya", "Edit a solution, see the data",
         'In amp.cal\'s calplot tab flag one antenna\'s solutions, Write flags; back in '
         'visplot (Show flagged data on).',
         'visplot draws again by itself; that antenna\'s baselines are light blue.  Unflag, '
         'Write: back.'),
    Step("TW Hya", "The MSs are never written",
         'python interactive_twhya.py {D} --check',
         'twhya_calibrated.ms is as prepared.'),
]


def _clean_files(prefix: str) -> None:
    for ext in (".image", ".model", ".psf", ".residual", ".pb", ".mask", ".sumwt", ".weight"):
        if os.path.exists(prefix + ext):
            shutil.rmtree(prefix + ext)


def _image(ms: str, name: str, d: Path, niter: int, field: str) -> None:
    from casatasks import tclean
    prefix = str(d / name)
    _clean_files(prefix)
    W.run(f"tclean {name} (niter={niter})", tclean, vis=ms, imagename=prefix, field=field,
          spw="", specmode="mfs", deconvolver="hogbom", nterms=1, gridder="standard",
          imsize=[250, 250], cell=["0.1arcsec"], weighting="briggs", threshold="0mJy",
          niter=niter, interactive=False, savemodel="modelcolumn")


def _split(src: str, dst: str) -> None:
    from casatasks import split
    for q in (dst, dst + ".flagversions"):
        if os.path.exists(q):
            shutil.rmtree(q)
    W.run(f"split {os.path.basename(dst)}", split, vis=src, outputvis=dst,
          datacolumn="corrected")


def _round(ms, table, callib, entries, applycal_kw, next_ms, d, n, cases_for):
    """applycal for round *n* (flags kept apart), the split the guide does,
    the reference, and the Cal Library."""
    W.write_callib(Path(callib), entries)
    W.run(f"applycal round {n}", W.applycal_keeping_flags, ms, [applycal_kw])
    if next_ms:
        _split(ms, next_ms)
    W.restore_before(ms)
    cases = cases_for(ms)
    ref = W.run(f"reference round {n}", W.snapshot_reference, ms, W.cases_from(cases),
                str(d / "checks" / f"reference-{n}.npz"))
    return dict(ms=ms, callib=callib, cases=cases, reference=ref)


def prepare(d: Path, a) -> int:
    if not a.ms or not os.path.isdir(os.path.expanduser(a.ms)):
        print("Name the guide's MS:  --prepare FOLDER --ms twhya_calibrated.ms")
        return 1
    from casatasks import gaincal
    FIELD, REF = str(a.field), a.refant               # noqa: N806 (the guide's, by default)
    d.mkdir(parents=True, exist_ok=True)
    (d / "checks").mkdir(exist_ok=True)
    p = _paths(d)
    W.run("copy the MS", W.copy_ms, a.ms, Path(p["MS"]))
    W.stamp_ms(d, p["MS"])
    for k in ("P1", "P2", "P3", "AP"):
        if os.path.exists(p[k]):
            shutil.rmtree(p[k])
    target = W.field_names(p["MS"])[int(FIELD)]
    pols = W.corr_names(p["MS"])
    par = [c for c in pols if c[0] == c[1]] or pols[:1]

    def cases_for(ms):
        # a baseline with REF that has data on the target in this MS
        return [dict(name=f"{target}", field_names=[target], pols=par,
                     baseline=W.best_baseline(ms, int(FIELD), REF))]

    rounds = []
    # round 1
    _image(p["MS"], "no_selfcal", d, a.niter, FIELD)
    W.run("phase_1", gaincal, vis=p["MS"], caltable=p["P1"], field=FIELD, solint="inf",
          calmode="p", refant=REF, gaintype="G")
    sel = dict(field=FIELD, calwt=True)
    rounds.append(_round(p["MS"], p["P1"], p["C1"],
                         [dict(caltable=p["P1"], tinterp="linear", **sel)],
                         dict(field=FIELD, gaintable=[p["P1"]], interp="linear"),
                         p["MS1"], d, 1, cases_for))
    # round 2
    _image(p["MS1"], "selfcal_1", d, a.niter, FIELD)
    W.run("phase_2", gaincal, vis=p["MS1"], caltable=p["P2"], field=FIELD, solint="170s",
          calmode="p", refant=REF, gaintype="G")
    rounds.append(_round(p["MS1"], p["P2"], p["C2"],
                         [dict(caltable=p["P2"], tinterp="linear", **sel)],
                         dict(field=FIELD, gaintable=[p["P2"]], interp="linear"),
                         p["MS2"], d, 2, cases_for))
    # round 3
    _image(p["MS2"], "selfcal_2", d, a.niter, FIELD)
    W.run("phase_3", gaincal, vis=p["MS2"], caltable=p["P3"], field=FIELD, solint="30s",
          calmode="p", refant=REF, gaintype="T")
    rounds.append(_round(p["MS2"], p["P3"], p["C3"],
                         [dict(caltable=p["P3"], tinterp="linear", **sel)],
                         dict(field=FIELD, gaintable=[p["P3"]], interp="linear"),
                         p["MS3"], d, 3, cases_for))
    # round 4
    _image(p["MS3"], "selfcal_3", d, a.niter, FIELD)
    W.run("amp", gaincal, vis=p["MS3"], caltable=p["AP"], field=FIELD, solint="inf",
          calmode="ap", refant=REF, gaintype="G", gaintable=[p["P3"]], solnorm=True)
    rounds.append(_round(p["MS3"], p["AP"], p["C4"],
                         [dict(caltable=p["P3"], tinterp="linear", **sel),
                          dict(caltable=p["AP"], tinterp="linear", **sel)],
                         dict(field=FIELD, gaintable=[p["P3"], p["AP"]], interp="linear"),
                         None, d, 4, cases_for))
    W.save_state(d, rounds=rounds)
    # each round's comparison in a Python of its own (memory)
    ok = all([W.compare_in_subprocess(__file__, d, ["--round", str(i)])
              for i in range(1, len(rounds) + 1)])
    print(f"\nPrepared {d}.  Next:  python {Path(__file__).name} {d}")
    return 0 if ok else 1


def compare(d: Path, a=None) -> bool:
    from cubevis.calibration import ApplySpec
    st = W.load_state(d)
    if not st:
        print("Not prepared (no checks/prepared.json).")
        return False
    only = getattr(a, "round", None)
    if only is None and len(st["rounds"]) > 1:
        return all([W.compare_in_subprocess(__file__, d, ["--round", str(i)])
                    for i in range(1, len(st["rounds"]) + 1)])
    ok = True
    for i, r in enumerate(st["rounds"], 1):
        if only is not None and i != only:
            continue
        print(f"\nRound {i}: {os.path.basename(r['ms'])}")
        ok &= W.compare(r["ms"], ApplySpec.from_file(r["callib"]), W.cases_from(r["cases"]),
                        r["reference"], workdir=str(d / f"scratch-{i}"),
                        limit_gb=getattr(a, "scratch_gb", None) or 4.0,
                        report=d / "checks" / f"compare-{i}.md")
        print(f"(peak memory {W.peak_memory_gb():.1f} GB)")
    return ok


def _args(ap) -> None:
    ap.add_argument("--ms", help="the guide's twhya_calibrated.ms (copied)")
    ap.add_argument("--niter", type=int, default=1000, help="tclean's niter in each round")
    ap.add_argument("--round", type=int, help="with --compare: only this round")
    ap.add_argument("--field", default=FIELD, help="the target's field (the guide's: 5)")
    ap.add_argument("--refant", default=REF, help="the reference antenna (the guide's: DV22)")
    ap.add_argument("--scratch-gb", type=float, default=4.0,
                    help="visplot's limit for a calibrated copy in the comparison")


def main(argv=None) -> int:
    return W.main(argv, title=TITLE, steps=STEPS, paths=_paths, prepare=prepare,
                  compare_fn=compare, prepare_args=_args, doc=__doc__)


if __name__ == "__main__":
    sys.exit(main())
