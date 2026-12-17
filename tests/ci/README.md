# Quick tests

Minutes-long tests that need no real network, cluster or downloaded data,
run on every push and pull request to main (`.github/workflows/quick-tests.yml`)
and by hand:

    pip install -e ".[visplot]" -r tests/ci/requirements.txt
    python tests/ci/run.py            # all; --list, --only, --skip, --lint, --strict

What runs is listed in `suites.toml`; adding tests means adding a
`[[suite]]` there (a pytest path, or any command) -- the workflow does not
change.

The tests themselves stay with their subject under `tests/manual/` (e.g.
`tests/manual/iclean-imaging/`, next to that subject's demos and slower
checks), where they can be run by hand on their own; `tests/ci/` holds only
the runner, the list of suites and what exists for CI alone (`make_tiny_ms.py`).
A test is a quick test because a suite names it, not because of where it is.  Today:

* **setup** -- `python -m cubevis.setup` without the ssh test rig (the
  rig's tests skip themselves).
* **remote** -- the remote layer against a kernel on this computer:
  transport, worker, objects, a dead worker reported.
* **imaging**, **imaging-remote** -- interactive clean's imaging layer,
  here and on a kernel on this computer, with a scripted imager (no CASA).
* **iclean-parity** -- interactive clean with real tclean, here and on a
  kernel (also one started in another directory, and the notebook variant):
  needs casatasks and CASA's data, so it is skipped where they are not
  installed (the GitHub workflow today).
* **visplot-grid** -- visplot's Grid layout without a browser
  (`tests/manual/gridplot/test_vis_grid.py`, on a tiny MS it makes itself):
  iteration, color scopes, the grid's panel, drill-down, `plotfile=` pages,
  rows held in memory, scatter grids, flags added after the grid was drawn.
* **tiny-ms**, **visplot-remote** -- a 3 MB MSv2 made by `make_tiny_ms.py`
  (xradio's generator, then given real times, UVWs, data and frequencies),
  and `tests/manual/visplot/remote_visplot_check.py` on it: visplot local
  and with `backend="remote"`, compared step by step through the GUI's
  handlers.  This is the guard against local changes breaking remote
  plotting.
* **visplot-panels** -- each panel's gear column beside its plot (issue
  #50) and a zoomed raster keeping its picture through Plot (#48), on the
  tiny MS.
* **window** -- the window pieces visplot and calplot share
  (`cubevis.toolbox.window`): old module names still reach the moved
  modules, and the package imports none of visplot.
* **flagging** -- the flagging pieces visplot and calplot share
  (`cubevis.toolbox.flagging`): `FlagDB` with another application's
  delta type, the committer interface, visplot's `FlagDB` and readers on
  them; the package imports none of visplot.
* **calplot-grid** -- calplot C1a: a calibration table as a grid of
  antennas (the point and line rasterizer, the reader's additions,
  `CalGridSource`) on synthetic tables; the TL016B tables with
  `CALTABLES`.  The browser half is
  `tests/manual/calplot/cal_grid_browser_check.py`.
* **syntax** (lint) -- `compileall` only.  A stricter checker can be
  another `[[lint]]` entry; JavaScript kept in Python strings is not
  checked by any of them.
