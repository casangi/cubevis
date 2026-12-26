# calplot's manual tests

The casa-caltab xarray backend (`cubevis.xarray.caltab`), calplot's reader
(`CalTableReader`), calplot's grid (`CalGridSource`, the point and line
rasterizer), and calplot's window (`CalPlotter`, the `calplot` task):

| File | What |
|---|---|
| `test_caltab.py` | the schema table, the backend's entry point, real and simulated tables against CASA's own reads |
| `test_caltab_synthetic.py` | the synthetic source; tables written with arcae and read back |
| `test_caltab_flags.py` | flags committed to a table, with backup and read-back |
| `test_calplot_reader.py` | `CalTableReader`: selection, quantities, evaluation, flags |
| `test_cal_grid.py` | calplot C1a: `CalGridSource` and the reader's additions |
| `test_calplot_window.py` | calplot C1b and C1c: `CalPlotter`'s arguments and selection, cal-table detection, the source's antenna subset; one plot (K by antenna), a cell opened, the panel's data (lines broken where there is no solution, flagged shown) |
| `test_calplot_derived.py` | calplot C1d: phase relative to another antenna, the receptors' ratio or difference, unwrapped phase (`CalTableReader.read`), in the grid, the panel and the window; with CASA, a phase made relative to an antenna against `gaincal` solving with it as the reference |
| `conftest.py` | the tests see the built-in preferences, not yours (`CUBEVIS_PREFS=none`, as visplot's tests) |
| `test_calplot_help.py` | calplot's in-window help: every `cp-` label in the code defined in the documentation (`calplot_help.md`), once; texts without an entry fit the status area; every help wired to a control; `cubevis.docs('calplot')` |
| `test_calplot_export.py` | calplot C1e1: `plotfile=` without a window: file names (`{antenna}`, `{spw}`, `{page}`), `exprange`, a grid page the same pixels as the window's Save PNG, one-plot views, badges and outlines in the PNG; C1e2: `{table}`, `{view}`, the heading, the window's Save PNG… (this page, all pages, an opened cell) and Save my defaults… (the `calplot` preferences written and read back) |
| `test_calplot_remote.py` | calplot C1e3: the table read on a kernel (`python3` on this computer; `CUBEVIS_TEST_KERNEL`): the wire, the remote reader against the local one, errors, the same PNG pages local and remote |
| `test_calplot_flags.py` | calplot C2a: flag operations on solutions (`flags.py`): points and reaches, a box or a click taking what is drawn there, the reader applying the whole pending list and writing it (`FlagCommitter`: commit, backups, restore), the same through the remote reader (a worker that lost the list gets it again); real tables: a flag, commit and restore on a copy of each, a reach across TL016B's windows and Tsys antennas; with casatasks, the same `FLAG` column as `flagdata` on `tl016b.gff`, and one receptor's four elements alone |
| `test_calplot_flag_window.py` | calplot C2b, C2c: flagging in the window without a browser: the window built with the Flag drawer, flag bar and the panel's Flag / Unflag tools; a box or a click from either panel drawn again at once; Undo, Redo, Clear; reaches and reason; refused in the grid; the grid sees pending flags; the Export / commit menu writing (confirmed first), saving, loading (antennas checked) and restoring; the "Describe pending flags" page, its Python run to give the same flags; remotely on a kernel |
| `test_calplot_open.py` | calplot C1e4: Open… between calplot and visplot: both kinds listed, another table in calplot and an MS in visplot in a new tab of the same group, visplot's Open MS… opening a table in calplot, and remotely the same kernel for both (`MS=`, else a tiny MS made with xradio) |
| `cal_grid_browser_check.py` | calplot C1a in Chromium (not pytest; see its docstring) |
| `calplot_browser_check.py` | calplot's window in Chromium: stepping, keys, drawers, Light / Dark (C1b); one plot, a cell opened, stepped and closed (C1c); badges and worst first (C1d); hover help, ? and the Help button opening the documentation; Save PNG… and `plotfile=` the same pixels, Save my defaults… (C1e); Open… another table and an MS in new tabs (C1e4); flagging in a cell opened: a box, a click, U and Shift+U, pending drawn, Write flags asked and rejected, Clear (C2b, the table is not written); the busy indicator up for each request and gone after (2026-12-20); with `--kernel`, the tables read on a kernel, its Save PNG… against a local `plotfile=` (C1e3) (not pytest) |

Most of it runs on synthetic tables, with no data and no CASA.

## Data

`CALTABLES` names a folder holding two sets of tables:

    $CALTABLES/tl016b/   vlba_tl016b_caltables_v1.tar.gz (made by devel/tools/calplot/tl016b_caltables.py)
    $CALTABLES/sim/      python devel/tools/calplot/make_caltables.py $CALTABLES/sim

Without it the tests of those tables skip. With casatools in the
interpreter, the tables are also compared with CASA's own reads.

## Running the tests: `run_suite.py`

As visplot's (`tests/manual/visplot/README.md`): every test file in its own
process, from a setup saved in a TOML file:

```bash
cd tests/manual/calplot
python run_suite.py --init      # writes calplot-tests.toml here (git ignores it); edit CALTABLES, ...
python run_suite.py             # everything, and the browser check
python run_suite.py -k caltab   # only runs whose names contain "caltab" (repeatable)
python run_suite.py --failed    # only what failed last time
python run_suite.py --list      # what would run, with what
```

`--init -c ~/.config/cubevis/calplot-tests.toml` keeps the setup outside
the checkout; the runner finds it there too.

**No remote kernel for a while?** Set `remote = false` in the setup's `[run]` section: the remote-kernel settings (`CUBEVIS_TEST_KERNEL`, `CUBEVIS_TEST_KERNEL_MS`, `CUBEVIS_TEST_KERNEL_PS`) stay in the file but are left out of every run, including any set in your shell, so the kernel tests run as when they are not given: on a kernel on this computer (`python3`), or skipped. The `[browser]` section's `kernel` becomes `python3`. `--no-remote` does the same for one run, and `--remote` the opposite.

The setup's `[browser]` section runs `cal_grid_browser_check.py` and
`calplot_browser_check.py` on the tables it names, as two more runs
(`cal_grid_browser_check`, `calplot_browser_check`), with their
screenshots beside their logs. It needs playwright and Chrome or Chromium
(`chrome =`); without playwright it reports "nothing run". `enabled =
false` leaves it out. With `kernel = "python3"` (or another kernel that sees
the tables at the same paths) the window is checked once more with the
tables read on that kernel (`calplot_browser_check[remote]`, C1e3).

Each run writes `<outdir>/<stamp>/` (default `~/calplot-test-runs`): a log
per run, `summary.txt` and `results.json`. The summary lists the runs
with failures, and ends with what changed since the previous run in the
same outdir.

## Getting the data: `--fetch`

```bash
python run_suite.py --fetch     # fills $CALTABLES from the setup's [fetch] section, then stops
```

It does only what is missing, so it can be run again after a change to
`[fetch]`:

- `tl016b/`: downloads and unpacks
  <https://casa.nrao.edu/download/devel/casavis/data/vlba_tl016b_caltables_v1.tar.gz>
  (`tl016b_tgz` names another archive, a path or URL, checked against
  `tl016b_sha256` when given). When `tl016b_source` is given instead, it
  runs `tl016b_caltables.py` on it: the full TL016B.idifits (the CASA
  guide "VLBA Basic Phase-referencing Calibration and Imaging", or the
  NRAO archive, project TL016) or its MS. A subset such as casangi's
  VLBA_TL016B_split.ms makes different tables, and the tests check the
  numbers of the full run.
- `sim/`: runs `make_caltables.py` when `make_sim = true`.
- `casangi/`: the items named in `casangi` from casangi's test-data
  manifest (`casangi_manifest`), downloaded into `downloads/` and
  unpacked; a SHA-256 that differs from the manifest's is reported.

Making tables needs casatools and casatasks: `casa_python =` names an
interpreter that has them (empty: `[run] python`). In a fresh venv,
`pip install casatools casatasks casadata six` (casatasks imports `six`
without requiring it). Logs of the scripts go to `$CALTABLES/fetch-logs/`.
It exits 1 if anything could not be got or made.

The runners' machinery is shared: `tests/manual/suite_runner.py`.
