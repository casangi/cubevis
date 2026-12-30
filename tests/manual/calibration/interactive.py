#!/usr/bin/env python3
"""The interactive check of calibration on the fly, by hand, in a browser.

The automated tests (``run_suite.py``) compare numbers; this walks a person
through what they cannot see: the plots, the drawers, the messages.  Each
stage adds its steps here, and the earlier ones stay, so one pass checks
everything built so far::

    python interactive.py --prepare ~/try/otf      # copy the simulated set there, make the extra tables
    python interactive.py ~/try/otf                # walk the steps; results to ~/try/otf/checks/
    python interactive.py ~/try/otf --stage A1c    # only one stage's steps
    python interactive.py ~/try/otf --from 12      # start at step 12
    python interactive.py ~/try/otf --check        # what the script can check itself (MS untouched, its flags)
    python interactive.py --markdown > steps.md    # the steps to read, without running anything

The real datasets have scripts of their own (``interactive_3c391.py``,
``interactive_twhya.py``), sharing this command line (``_interactive.py``).

``--prepare`` copies ``$CALTABLES/sim`` (``run_suite.py --fetch`` makes it)
into the folder and adds ``sim-w08.G``: ``sim.G`` with every solution of
antenna W08 flagged, as calplot's Write flags would leave it.  The steps
work on that copy, never on ``$CALTABLES``.

At each step: ``p`` passed, ``f`` failed (asks what was seen), ``s`` skip,
``n`` add a note, ``b`` back one step, ``q`` stop (the results so far are
kept).  The results go to ``<folder>/checks/<stamp>.md``.

Run visplot and calplot in the Python you work in (Jupyter, IPython), with
this checkout on PYTHONPATH; this script only guides and checks.  Needs
arcae (or casatools) for ``--prepare`` and ``--check``.
"""
from __future__ import annotations

import os
import shutil
import sys
from pathlib import Path

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))
import _interactive as W                                   # noqa: E402
from _interactive import Step                              # noqa: E402,F401

TITLE = "Calibration on the fly: the interactive check"

STEPS = [
    # ---- A1a: the column, against DATA -------------------------------------------------
    Step("A1a", "Start with the calibrated column",
         'from cubevis import visplot\n'
         'visplot(vis="{MS}", gaintable=["{K}", "{B}", "{G}"], datacolumn="onthefly")',
         'A plot comes up; its title ends "— CORRECTED (OTF)".  The terminal shows '
         'visplot\'s INFO lines (one "calibrated ... in ... s") and no CASA SEVERE or '
         'traceback; no "missing the following fields: scan scanmap" lines.'),
    Step("A1a", "Phase against frequency, one baseline",
         'Selection: baseline W04&W08, correlation RR, spw0 and spw1.  Phase vs Channel '
         '(or Frequency).  Plot with Data column DATA, then CORRECTED (OTF).',
         'DATA: the phase slopes across each window (the simulated delay) and jumps between '
         'windows.  OTF: flat, near 0° in both windows.'),
    Step("A1a", "Amplitude against frequency",
         'Same selection, Amplitude vs Channel, DATA then OTF.',
         'DATA: the bandpass shape (edges lower).  OTF: flat.'),
    Step("A1a", "Phase against time",
         'Same baseline, Phase vs Time, every channel averaged or one channel.',
         'DATA: the phase wanders with time (the simulated gains).  OTF: near 0° throughout.'),
    Step("A1a", "A narrower view reuses the calibrated copy",
         'With OTF, select only scan 3 (or one antenna) and Plot.',
         'No new "calibrated ..." line in the terminal; the Calibration drawer\'s "Last:" '
         'is unchanged.'),
    Step("A1a", "The size guard",
         'Close the plot; start again with a tiny limit:\n'
         'visplot(vis="{MS}", gaintable=["{G}"], datacolumn="onthefly",\n'
         '        prefs={{"calibration": {{"scratch_gb": 0.002}}}})\n'
         'Plot all the data; then only RR; then a quarter of the time range.',
         'All: refused, with the estimate and the preference name scratch_gb, nothing '
         'drawn and no traceback.  RR only: drawn.  A quarter of the time: drawn.'),
    Step("A1a", "A flag drawn on calibrated data is a flag of the MS",
         'Back to the full limit.  With OTF, draw a Flag box over some points (Flag drawer, '
         'colour display on).  Switch the column to DATA and Plot.  Then Undo.',
         'The box\'s samples are pending in OTF and in DATA alike (same places).  Undo '
         'clears them in both.  Nothing is written (step "check" later confirms).'),
    Step("A1a", "Refusals are messages",
         'visplot(vis="{MS}", datacolumn="onthefly")  (no tables), Plot.',
         'The Calibration drawer opens saying there is nothing to apply; no traceback.'),
    # ---- A1b: the Calibration drawer ---------------------------------------------------
    Step("A1b", "The drawer and the column",
         'visplot(vis="{MS}")  then choose Data column CORRECTED (OTF).',
         'The Calibration drawer (rail icon) opens by itself, empty, with its hint.'),
    Step("A1b", "Add, browse, order, remove",
         'Add {K} by typing its path; add {B} and {G} with Browse.  Move G up with ▲, '
         'back with ▼; remove and re-add one with ✕.  Press ↗ on a row.',
         'Rows show each table\'s type and what it holds; the order follows the arrows; '
         '"not yet applied" shows until Plot.  ↗ opens calplot on that table in a new tab.'),
    Step("A1b", "Row settings, and Plot applies",
         'Change G\'s interp to nearest, B\'s calwt; Plot.',
         'The rows are marked changed until Plot; after Plot the plot is calibrated and the '
         'marks clear.  The plot summary\'s call carries callib= with these settings.'),
    Step("A1b", "Save, load, text, revert",
         'Save the list to {D}/try.callib; Clear; Load it back.  Edit the text box (a typo), '
         'see the message; Revert.',
         'The loaded list equals the saved one.  A typo gives a message with the line '
         'number; Revert puts back what was applied.'),
    Step("A1b", "The scratch settings",
         'Set the size limit to 0.5 GB and the folder to {D}/scratch; Plot; then Remove '
         'calibrated copies.',
         'The copy is made in {D}/scratch (a cubevis-calibration-* folder); the status line '
         'says how many copies and their size; Remove empties the folder.'),
    Step("A1b", "Through a kernel",
         'visplot(vis="{MS}", gaintable=["{K}", "{B}", "{G}"], datacolumn="onthefly",\n'
         '        kernel_name="python3")\n'
         'and repeat "Phase against frequency, one baseline".',
         'The same plot as locally; the drawer\'s folder says "on the kernel\'s computer" '
         'when it is a temporary one.'),
    # ---- A1c: data flagged by their solutions ------------------------------------------
    Step("A1c", "Flagged solutions hide their data",
         'visplot(vis="{MS}", gaintable=["{GW}"], datacolumn="onthefly")\n'
         'Amplitude, Baseline vs Time (raster), all baselines, RR.',
         'The nine baselines of W08 are empty (as applycal would flag them).  With DATA they '
         'are drawn.'),
    Step("A1c", "Show flagged data draws them in their own colour",
         'Flag drawer: Show flagged data on.',
         'W08\'s baselines appear in light blue (not the grey of the user\'s flagged data).  '
         'With Data column DATA, no light blue.'),
    Step("A1c", "The drawer counts them",
         'Open the Calibration drawer.',
         'The status says 184,320 samples flagged by their solutions (9 baselines × 80 '
         'times × 64 channels × 4 correlations) and how to show them.'),
    Step("A1c", "Unflag does not reach them",
         'Draw an Unflag box over the light-blue baselines.',
         'Nothing to unflag (0 samples); they stay light blue.'),
    Step("A1c", "Flag over them is a flag of the MS",
         'Draw a Flag box over one W08 baseline; look at the counts; Undo.',
         'The counts include those samples (they would be flagged in the MS); Undo clears.'),
    Step("A1c", "The scatter shows them too",
         'Amplitude vs Time scatter, baseline W04&W08, Show flagged data on.',
         'Its points are light blue; with Show flagged data off, none are drawn.'),
    Step("A1c", "A calplot round trip",
         'calplot("{GW}"): select W08\'s solutions, Unflag, Write flags.  In visplot press '
         'Plot.  Then in calplot flag them again, Write flags, Plot in visplot.',
         'After the unflag: the copy is made again (a new "calibrated" line) and W08\'s '
         'baselines are drawn as data, no light blue.  After flagging again: light blue '
         'again.'),
    Step("A1c", "Writing the user's flags leaves them out",
         'With W08 flagged in {GW} and a Flag box on another baseline (W02&W04), Write the '
         'pending flags to the MS.  Then run:  python interactive.py {D} --check',
         'The check reports W02&W04 flagged in {MS} and nothing on W08\'s other baselines.'),
    Step("A1c", "Through a kernel",
         'As "Flagged solutions hide their data" with kernel_name="python3".',
         'The same light blue with Show flagged data; the drawer\'s count is the same.'),
    # ---- A2: calplot's Write redraws visplot ---------------------------------------------
    Step("A2", "A Write in calplot redraws visplot",
         'visplot(vis="{MS}", gaintable=["{G}"], datacolumn="onthefly", flag_show_flagged=True)\n'
         'Amplitude, Baseline vs Time, all baselines, RR; Plot.  Open {G} with the Open row '
         '(it opens calplot in a new tab of the same group).  In calplot select every solution '
         'of W08, Flag, Write flags.  Go back to the visplot tab.',
         'visplot drew again by itself: W08\'s nine baselines are light blue, and the notice '
         'says "Drawn again with sim.G as written in calplot".'),
    Step("A2", "With edits not yet plotted: a notice instead",
         'In visplot change the selection (untick a scan) without pressing Plot (Plot turns '
         'orange).  In calplot unflag W08\'s solutions and Write flags.',
         'visplot does not redraw; its notice says sim.G was written in calplot and to press '
         'Plot.  After Plot: W08 drawn as data, no light blue, the scan left out.'),
    Step("A2", "A restore counts as a write",
         'In calplot, flag W08 again and Write; then Export / commit > Restore from a commit '
         'backup, the newest, and confirm.',
         'visplot redraws after the Write (light blue) and again after the restore (none).'),
    Step("A2", "A table not applied, or only in the draft, is left alone",
         'In visplot\'s Calibration drawer add {B} without Plot.  Open {B} in calplot from the '
         'Open row, flag a solution, Write.',
         'visplot does not redraw and says nothing (sim.B is not applied until Plot).'),
    Step("A2", "Another calplot() is not the group",
         'In another notebook cell (or Python), calplot("{G}"); flag a solution of W06, Write.',
         'visplot does not redraw by itself.  Its next Plot draws W06\'s data as calibrated '
         'with the new flags (the reader sees the table changed).'),
    Step("A2", "Through a kernel",
         'As "A Write in calplot redraws visplot" with kernel_name="python3" (calplot opened '
         'from visplot\'s Open row uses the same kernel).',
         'The same redraw by itself, and the same notice.'),
]


# ---------------------------------------------------------------------- #


# ---------------------------------------------------------------------- #
# Preparing                                                                 #
# ---------------------------------------------------------------------- #

def _paths(d: Path) -> dict:
    return {"D": str(d), "MS": str(d / "sim.ms"), "K": str(d / "sim.K"),
            "B": str(d / "sim.B"), "G": str(d / "sim.G"), "GW": str(d / "sim-w08.G")}


def _flag_solutions(tab: str, antenna: str) -> int:
    """Flag every solution of *antenna* in the table at *tab*."""
    try:
        from cubevis.xarray import _arcae_util as au
        names = list(au.open_subtable(tab, "ANTENNA").getcol("NAME"))
        t = au.open_table(tab, readonly=False)
        try:
            import numpy as np
            f = au.as_bool(t.getcol("FLAG"))
            rows = np.asarray(t.getcol("ANTENNA1")) == names.index(antenna)
            f[rows] = True
            t.putcol("FLAG", f)
            return int(rows.sum())
        finally:
            t.close()
    except ImportError:
        from casatools import table
        tb = table()
        tb.open(tab + "/ANTENNA")
        names = list(tb.getcol("NAME"))
        tb.close()
        tb.open(tab, nomodify=False)
        try:
            f = tb.getcol("FLAG")
            rows = tb.getcol("ANTENNA1") == names.index(antenna)
            f[..., rows] = True
            tb.putcol("FLAG", f)
            return int(rows.sum())
        finally:
            tb.close()


def prepare(d: Path, _args=None) -> int:
    src = os.environ.get("CALTABLES")
    sim = Path(os.path.expanduser(src)) / "sim" if src else None
    if sim is None or not (sim / "sim.ms").is_dir():
        print("Set CALTABLES to the folder holding sim/ (run_suite.py --fetch makes it).")
        return 1
    d.mkdir(parents=True, exist_ok=True)
    for name in ("sim.ms", "sim.K", "sim.B", "sim.G"):
        if (d / name).exists():
            shutil.rmtree(d / name)
        shutil.copytree(sim / name, d / name)
    gw = d / "sim-w08.G"
    if gw.exists():
        shutil.rmtree(gw)
    shutil.copytree(sim / "sim.G", gw)
    n = _flag_solutions(str(gw), "W08")
    W.stamp_ms(d, str(d / "sim.ms"))
    print(f"Prepared {d}: sim.ms, sim.K, sim.B, sim.G, and sim-w08.G ({n} solutions of W08 "
          f"flagged).\nNext:  python {Path(__file__).name} {d}")
    return 0


def main(argv=None) -> int:
    return W.main(argv, title=TITLE, steps=STEPS, paths=_paths, prepare=prepare,
                  doc=__doc__)


if __name__ == "__main__":
    sys.exit(main())
