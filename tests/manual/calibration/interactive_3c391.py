#!/usr/bin/env python3
"""Calibration on the fly with real VLA data: the 3C391 continuum tutorial.

The CASA guide "VLA Continuum Tutorial 3C391" (casaguides.nrao.edu, CASA
6.2-6.5) calibrates a 7-pointing C-band mosaic of the supernova remnant
3C391 from uncalibrated data: antenna positions (gencal), the flux scale
(setjy), an initial phase solution, delays (K), the bandpass (B), gains
on both calibrators, fluxscale, and applycal with a different gainfield
and interpolation for each group of fields.  ``--prepare`` runs those
steps on a copy of the tutorial's MS, writes the Cal Library that does
what its three applycal calls do, runs those applycal calls for the
reference, and compares visplot's calibrated column with it::

    tar xzf 3c391_ctm_mosaic_10s_spw0.ms.tgz            # 3.1 GB, from the guide
    python interactive_3c391.py --prepare /data/try/3c391 --ms 3c391_ctm_mosaic_10s_spw0.ms
    python interactive_3c391.py --prepare /data/try/3c391 --ms ... --selfcal   # also the guide's first self-calibration
    python interactive_3c391.py /data/try/3c391           # the steps to look at, in a browser
    python interactive_3c391.py /data/try/3c391 --compare # the numbers again
    python interactive_3c391.py /data/try/3c391 --check   # the MS untouched since --prepare? its flags

The folder needs room: the MS copy (3.1 GB) and its CORRECTED_DATA
(about 1.7 GB), plus visplot's calibrated copies (up to the scratch
limit); with ``--selfcal`` the split targets (about 2 GB) too.  Not
``$HOME``.

The guide's flags are applied as it does (scan 1, ea13, ea15, the first
integration of each scan, and ea05 after the first look); they are the
MS's flags.  ``gencal(caltype='antpos')`` looks the corrections up on
the net; without it, the guide's printed offsets are used.  The guide's
interactive tclean (``--selfcal``) runs non-interactively here
(``--niter``): the self-calibration table only needs some model.

Needs casatasks and casatools, xarray-ms, and this checkout on
PYTHONPATH.  Run visplot in the Python you work in, on the same machine.
"""
from __future__ import annotations

import os
import sys
import warnings
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _interactive as W                                   # noqa: E402
from _interactive import Step                              # noqa: E402

TITLE = "Calibration on the fly with the VLA 3C391 tutorial"
BASE = "3c391_ctm_mosaic_10s_spw0"
REF = "ea21"
#: the guide's antenna position offsets (its gencal log), when the lookup fails
GUIDE_ANTPOS = {
    "ea01": (0.0, 0.0030, 0.0), "ea02": (-0.0008, 0.0, 0.0), "ea03": (-0.0028, 0.0, 0.0),
    "ea05": (0.0, 0.0028, 0.0), "ea11": (0.0009, 0.0, 0.0), "ea12": (-0.0100, 0.0045, -0.0017),
    "ea13": (0.0, -0.0008, 0.0), "ea17": (-0.0012, 0.0, 0.0), "ea18": (0.0004, -0.0008, 0.0004),
    "ea22": (-0.0257, 0.0027, -0.0190), "ea23": (-0.0014, 0.0, 0.0), "ea24": (-0.0015, 0.0, 0.0),
    "ea26": (-0.0019, 0.0, 0.0021), "ea27": (0.0, 0.0019, -0.0016)}


def _paths(d: Path) -> dict:
    t = lambda ext: str(d / f"{BASE}.{ext}")                # noqa: E731
    return {"D": str(d), "MS": str(d / f"{BASE}.ms"), "CALLIB": str(d / "3c391.callib"),
            "ANTPOS": t("antpos"), "G0": t("G0"), "K0": t("K0"), "B0": t("B0"),
            "G1": t("G1"), "FLUX": t("fluxscale1"),
            "SMS": str(d / "3c391_ctm_mosaic_spw0.ms"), "SELFCAL": str(d / "3c391_ctm_mosaic_spw0.selfcal1"),
            "SCALLIB": str(d / "3c391-selfcal1.callib")}


STEPS = [
    Step("3C391", "Open the calibrated column with the guide's Cal Library",
         'from cubevis import visplot\n'
         'visplot(vis="{MS}", callib="{CALLIB}", datacolumn="onthefly",\n'
         '        layout="one", panels=[dict(kind="scatter")])\n'
         'One scatter panel: steps 2-6 set their values in it (the gear ⚙ and the Data '
         'drawer); step 7 switches it to Raster.',
         'The title ends "— CORRECTED (OTF)".  The Calibration drawer lists six rows: antpos, '
         'fluxscale1 three times (fields J1331+3030, J1822-0938 and 2~8, each with its field '
         'map and interpolation), K0 and B0.  No traceback in the terminal.'),
    Step("3C391", "The delays are gone (3C286)",
         'Field J1331+3030, baseline ea01&ea21, all four correlations, Phase vs Channel, '
         'time averaged (60 s or more).  DATA, then CORRECTED (OTF).',
         'DATA: every correlation\'s phase slopes across the window (the guide\'s Figure 3C).  '
         'OTF: RR and LL flat at 0° (its Figure 12B); RL and LR keep their slope, an X '
         'across them (the guide does no polarization calibration, so the cross-hand delay '
         'stays).'),
    Step("3C391", "The bandpass and the flux scale (3C286)",
         'Same, RR and LL only, Amplitude vs Channel.',
         'OTF: about 7.5-7.7 Jy, nearly flat (3C286 falls slowly with frequency), the edge '
         'channels no longer low (its Figure 12A).  DATA: the bandpass shape in the '
         'correlator\'s units (about 0.15 here: no flux scale), low at the edges.'),
    Step("3C391", "The phase calibrator's flux density",
         'Field J1822-0938, all baselines, RR, Amplitude vs Time (or vs UV distance).',
         'About 2.3 Jy throughout (fluxscale found 2.296 Jy); flat against UV distance (a point '
         'source).'),
    Step("3C391", "The targets, calibrated from J1822-0938 by linear interpolation",
         'Field 3C391 C1 (and C4), RR, Amplitude vs UV distance; then Phase vs Time on '
         'ea01&ea21.',
         'Amplitude falls steeply with UV distance (a resolved source, its Figure 3B, now in '
         'Jy).  Phase changes smoothly between calibrator scans, no jumps.'),
    Step("3C391", "Fields the guide does not calibrate",
         'Field J0319+4130, Amplitude vs Time, DATA then OTF.',
         'The same: the guide applies nothing to it, nor does its Cal Library.'),
    Step("3C391", "The guide's flags are the MS's",
         'Show flagged data on (Flag drawer); Baseline vs Time, all fields, RR, OTF.',
         'Grey: scan 1, ea05, ea13, ea15, the first integration of every scan.  Light blue: '
         'data flagged only by their solutions (few here: the guide\'s solutions are good).'),
    Step("3C391", "The tables in calplot",
         'In the Calibration drawer press ↗ on fluxscale1, then on B0 and K0.',
         'calplot opens each in a tab of the same window group: amplitude near 1 after '
         'fluxscale for both calibrators; flat bandpass phases; delays within a few ns.'),
    Step("3C391", "A flag in calplot reaches the targets",
         'In fluxscale1\'s calplot tab, flag ea01\'s solutions on J1822-0938 from 10:00 to '
         '11:00, Write flags.  Back in visplot (field 2~8, Show flagged data on).',
         'visplot draws again by itself; ea01\'s baselines of the targets between those '
         'calibrator scans are light blue.  Unflag them in calplot, Write: back as data.'),
    Step("3C391", "Everything at once: the size guard",
         'All fields, all four correlations, CORRECTED (OTF), Plot.',
         'Either a calibrated copy is made (the status line gives its size, near 2 GB) or the '
         'message gives the estimate and the scratch_gb preference; never a traceback.'),
    Step("3C391-selfcal", "Self-calibration: many data flagged by their solutions",
         'Only with --selfcal.\n'
         'visplot(vis="{SMS}", callib="{SCALLIB}", datacolumn="onthefly", flag_show_flagged=True)\n'
         'Baseline vs Time, all fields, RR.',
         'Much is light blue: the guide says about 45% of the data lose their solution '
         '(minsnr=3, 30 s).  The Calibration drawer gives the count.  With DATA none is light '
         'blue.'),
    Step("3C391-selfcal", "The MS is never written",
         'python interactive_3c391.py {D} --check',
         'The MS is as prepared (only the guide\'s flags, which --prepare put there).'),
]


# ---------------------------------------------------------------------- #
# Preparing: the guide's steps                                              #
# ---------------------------------------------------------------------- #

def _antpos(ms: str, table: str) -> str:
    from casatasks import gencal
    import shutil
    try:
        # When the lookup finds nothing, gencal turns every UserWarning into
        # an error for the rest of the session (simplefilter('error') in
        # task_gencal.py); the reference read then failed on xarray-ms's
        # metadata notes.  catch_warnings puts the filters back.
        with warnings.catch_warnings():
            gencal(vis=ms, caltable=table, caltype="antpos")
        if os.path.isdir(table):
            return "looked up"
    except Exception as exc:                               # noqa: BLE001
        print(f"   gencal's lookup failed ({exc}); using the guide's offsets")
    if os.path.isdir(table):
        shutil.rmtree(table)
    ants = sorted(GUIDE_ANTPOS)
    gencal(vis=ms, caltable=table, caltype="antpos", antenna=",".join(ants),
           parameter=[v for a in ants for v in GUIDE_ANTPOS[a]])
    return "the guide's offsets"


def _calibrate(p: dict) -> None:
    from casatasks import bandpass, flagdata, fluxscale, gaincal, setjy
    ms = p["MS"]
    W.run("flag scan 1", flagdata, vis=ms, flagbackup=False, mode="manual", scan="1")
    W.run("flag ea13, ea15", flagdata, vis=ms, flagbackup=False, mode="manual",
          antenna="ea13,ea15")
    W.run("quack", flagdata, vis=ms, flagbackup=False, mode="quack", quackinterval=10.0,
          quackmode="beg")
    how = W.run("antenna positions", _antpos, ms, p["ANTPOS"])
    print(f"   antpos: {how}")
    W.run("setjy", setjy, vis=ms, field="J1331+3030", standard="Perley-Butler 2017",
          model="3C286_C.im", usescratch=False, scalebychan=True, spw="")
    # the guide looks at G0all, finds ea05's phase jumps and flags it
    W.run("flag ea05", flagdata, vis=ms, flagbackup=False, mode="manual", antenna="ea05")
    W.run("G0", gaincal, vis=ms, caltable=p["G0"], field="J1331+3030", refant=REF,
          spw="0:27~36", calmode="p", solint="int", minsnr=5, gaintable=[p["ANTPOS"]])
    W.run("K0", gaincal, vis=ms, caltable=p["K0"], field="J1331+3030", refant=REF,
          spw="0:5~58", gaintype="K", solint="inf", combine="scan", minsnr=5,
          gaintable=[p["ANTPOS"], p["G0"]])
    W.run("B0", bandpass, vis=ms, caltable=p["B0"], field="J1331+3030", spw="", refant=REF,
          combine="scan", solint="inf", bandtype="B",
          gaintable=[p["ANTPOS"], p["G0"], p["K0"]])
    W.run("G1 (3C286)", gaincal, vis=ms, caltable=p["G1"], field="J1331+3030", spw="0:5~58",
          solint="inf", refant=REF, gaintype="G", calmode="ap", solnorm=False,
          gaintable=[p["ANTPOS"], p["K0"], p["B0"]], interp=["", "", "nearest"])
    W.run("G1 (J1822-0938)", gaincal, vis=ms, caltable=p["G1"], field="J1822-0938",
          spw="0:5~58", solint="inf", refant=REF, gaintype="G", calmode="ap",
          gaintable=[p["ANTPOS"], p["K0"], p["B0"]], append=True)
    W.run("fluxscale", fluxscale, vis=ms, caltable=p["G1"], fluxtable=p["FLUX"],
          reference="J1331+3030", transfer=["J1822-0938"], incremental=False)


def _applycal_calls(p: dict) -> list:
    tabs = [p["ANTPOS"], p["FLUX"], p["K0"], p["B0"]]
    return [dict(field="J1331+3030", gaintable=tabs, gainfield=["", "J1331+3030", "", ""],
                 interp=["", "nearest", "", ""], calwt=False),
            dict(field="J1822-0938", gaintable=tabs, gainfield=["", "J1822-0938", "", ""],
                 interp=["", "nearest", "", ""], calwt=False),
            dict(field="2~8", gaintable=tabs, gainfield=["", "J1822-0938", "", ""],
                 interp=["", "linear", "", ""], calwt=False)]


def _callib_entries(p: dict) -> list:
    """What the three applycal calls do, as one Cal Library: antpos, K0 and
    B0 on the fields they calibrate; fluxscale1 a line a group of fields."""
    every = "0~8"
    return [dict(caltable=p["ANTPOS"], field=every, calwt=False),
            dict(caltable=p["FLUX"], field="J1331+3030", tinterp="nearest", calwt=False,
                 fldmap="J1331+3030"),
            dict(caltable=p["FLUX"], field="J1822-0938", tinterp="nearest", calwt=False,
                 fldmap="J1822-0938"),
            dict(caltable=p["FLUX"], field="2~8", tinterp="linear", calwt=False,
                 fldmap="J1822-0938"),
            dict(caltable=p["K0"], field=every, calwt=False),
            dict(caltable=p["B0"], field=every, calwt=False)]


CASES = [dict(name="3C286", field_names=["J1331+3030"], pols=["RR", "LL", "RL"],
              baseline=["ea01", "ea21"]),
         dict(name="J1822-0938", field_names=["J1822-0938"], pols=["RR", "LL"],
              baseline=["ea01", "ea21"]),
         dict(name="3C391 C1", field_names=["3C391 C1"], pols=["RR", "LL"],
              baseline=["ea01", "ea21"]),
         dict(name="3C391 C4", field_names=["3C391 C4"], pols=["LL"])]
SELFCAL_CASES = [dict(name="selfcal 3C391 C1", field_names=["3C391 C1"], pols=["RR", "LL"],
                      baseline=["ea01", "ea21"]),
                 dict(name="selfcal 3C391 C5", field_names=["3C391 C5"], pols=["RR"])]


def _selfcal(p: dict, niter: int) -> None:
    from casatasks import delmod, gaincal, split, statwt, tclean
    import shutil
    for q in (p["SMS"], p["SMS"] + ".flagversions"):
        if os.path.exists(q):
            shutil.rmtree(q)
    # the guide splits the calibrated targets (CORRECTED_DATA, with the
    # flags applycal left) -- here those flags are the APPLIED version
    W.run("split targets", split, vis=p["MS"], outputvis=p["SMS"], datacolumn="corrected",
          field="2~8", correlation="RR,LL")
    W.run("statwt", statwt, vis=p["SMS"], datacolumn="data")
    W.run("delmod", delmod, vis=p["SMS"])
    img = str(Path(p["D"]) / "3c391_ctm_spw0_ms_I")
    for ext in (".image", ".model", ".psf", ".residual", ".pb", ".mask", ".sumwt", ".weight"):
        if os.path.exists(img + ext):
            shutil.rmtree(img + ext)
    W.run(f"tclean (non-interactive, niter={niter})", tclean, vis=p["SMS"], imagename=img,
          field="", spw="", specmode="mfs", niter=niter, gain=0.1, threshold="1mJy",
          gridder="mosaic", deconvolver="multiscale", scales=[0, 5, 15, 45],
          smallscalebias=0.9, interactive=False, imsize=[480, 480],
          cell=["2.5arcsec", "2.5arcsec"], stokes="I", weighting="briggs", robust=0.5,
          pbcor=False, savemodel="modelcolumn")
    W.run("selfcal1", gaincal, vis=p["SMS"], caltable=p["SELFCAL"], field="", spw="",
          selectdata=False, solint="30s", refant=REF, minblperant=4, minsnr=3,
          gaintype="G", calmode="p")


def prepare(d: Path, a) -> int:
    if not a.ms or not os.path.isdir(os.path.expanduser(a.ms)):
        print("Name the tutorial's MS:  --prepare FOLDER --ms 3c391_ctm_mosaic_10s_spw0.ms")
        return 1
    d.mkdir(parents=True, exist_ok=True)
    p = _paths(d)
    W.run("copy the MS", W.copy_ms, a.ms, Path(p["MS"]))
    for k in ("ANTPOS", "G0", "K0", "B0", "G1", "FLUX"):
        if os.path.exists(p[k]):
            import shutil
            shutil.rmtree(p[k])
    _calibrate(p)
    text = W.write_callib(Path(p["CALLIB"]), _callib_entries(p))
    print("Cal Library:\n" + text)
    W.run("applycal (the guide's three calls)", W.applycal_keeping_flags, p["MS"],
          _applycal_calls(p))
    cases = list(CASES)
    if a.selfcal:
        _selfcal(p, a.niter)                  # splits with the flags applycal left
    W.restore_before(p["MS"])
    W.stamp_ms(d, p["MS"])
    ref = W.run("reference", W.snapshot_reference, p["MS"], W.cases_from(cases),
                str(d / "checks" / "reference.npz"))
    state = dict(ms=p["MS"], callib=p["CALLIB"], reference=ref, cases=cases)
    if a.selfcal:
        W.write_callib(Path(p["SCALLIB"]), [dict(caltable=p["SELFCAL"], tinterp="nearest",
                                                 calwt=False)])
        W.run("applycal (selfcal1)", W.applycal_keeping_flags, p["SMS"],
              [dict(gaintable=[p["SELFCAL"]], gainfield=[""], interp=["nearest"],
                    calwt=[False], applymode="calflag")])
        W.restore_before(p["SMS"])
        state["selfcal"] = dict(ms=p["SMS"], callib=p["SCALLIB"], cases=SELFCAL_CASES,
                                reference=W.snapshot_reference(
                                    p["SMS"], W.cases_from(SELFCAL_CASES),
                                    str(d / "checks" / "reference-selfcal.npz")))
    W.save_state(d, **state)
    parts = [["--part", "main"]] + ([["--part", "selfcal"]] if a.selfcal else [])
    ok = all([W.compare_in_subprocess(__file__, d, x) for x in parts])
    print(f"\nPrepared {d}.  Next:  python {Path(__file__).name} {d}")
    return 0 if ok else 1


def compare(d: Path, a=None) -> bool:
    from cubevis.calibration import ApplySpec
    st = W.load_state(d)
    if not st:
        print("Not prepared (no checks/prepared.json).")
        return False
    limit = getattr(a, "scratch_gb", None) or 4.0
    part = getattr(a, "part", None)
    if part is None and st.get("selfcal"):
        return all([W.compare_in_subprocess(__file__, d, ["--part", x])
                    for x in ("main", "selfcal")])
    ok = True
    if part in (None, "main"):
        ok = W.compare(st["ms"], ApplySpec.from_file(st["callib"]),
                       W.cases_from(st["cases"]), st["reference"],
                       workdir=str(d / "scratch"), limit_gb=limit,
                       report=d / "checks" / "compare.md")
        print(f"(peak memory {W.peak_memory_gb():.1f} GB)")
    if st.get("selfcal") and part in (None, "selfcal"):
        s = st["selfcal"]
        print()
        ok &= W.compare(s["ms"], ApplySpec.from_file(s["callib"]), W.cases_from(s["cases"]),
                        s["reference"], workdir=str(d / "scratch-selfcal"), limit_gb=limit,
                        report=d / "checks" / "compare-selfcal.md")
        print(f"(peak memory {W.peak_memory_gb():.1f} GB)")
    return ok


def _args(ap) -> None:
    ap.add_argument("--ms", help="the tutorial's 3c391_ctm_mosaic_10s_spw0.ms (copied)")
    ap.add_argument("--selfcal", action="store_true",
                    help="also the guide's first self-calibration (split, tclean, gaincal)")
    ap.add_argument("--niter", type=int, default=500, help="tclean's niter for --selfcal")
    ap.add_argument("--scratch-gb", type=float, default=4.0,
                    help="visplot's limit for a calibrated copy in the comparison")
    ap.add_argument("--part", choices=("main", "selfcal"),
                    help="with --compare: only the guide's calibration or its self-calibration")


def main(argv=None) -> int:
    return W.main(argv, title=TITLE, steps=STEPS, paths=_paths, prepare=prepare,
                  compare_fn=compare, prepare_args=_args, doc=__doc__)


if __name__ == "__main__":
    sys.exit(main())
