# calplot's manual tests

The casa-caltab xarray backend (`cubevis.xarray.caltab`), calplot's reader
(`CalTableReader`), and calplot's grid (`CalGridSource`, the point and line
rasterizer):

| File | What |
|---|---|
| `test_caltab.py` | the schema table, the backend's entry point, real and simulated tables against CASA's own reads |
| `test_caltab_synthetic.py` | the synthetic source; tables written with arcae and read back |
| `test_caltab_flags.py` | flags committed to a table, with backup and read-back |
| `test_calplot_reader.py` | `CalTableReader`: selection, quantities, evaluation, flags |
| `test_cal_grid.py` | calplot C1a: `CalGridSource` and the reader's additions |
| `cal_grid_browser_check.py` | calplot C1a in Chromium (not pytest; see its docstring) |

Most of it runs on synthetic tables, with no data and no CASA.

## Data

`CALTABLES` names a folder holding two sets of tables:

    $CALTABLES/tl016b/   caltables.tgz from devel/tools/calplot/tl016b_caltables.py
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

The setup's `[browser]` section runs `cal_grid_browser_check.py` on the
tables it names, as one more run (`cal_grid_browser_check`), with its
screenshots beside its log. It needs playwright and Chrome or Chromium
(`chrome =`); without playwright it reports "nothing run". `enabled =
false` leaves it out.

Each run writes `<outdir>/<stamp>/` (default `~/calplot-test-runs`): a log
per run, `summary.txt` and `results.json`. The summary lists the runs
with failures, and ends with what changed since the previous run in the
same outdir.

The runners' machinery is shared: `tests/manual/suite_runner.py`.
