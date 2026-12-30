# Calibration on the fly (`cubevis.calibration`)

Stage A0 of calibration applied on the fly (the project notes,
`calplot_c1_proposal_2026-12-15.md` section 7.2): what to apply
(`ApplySpec`, CASA's Cal Library), the engine protocol, the CASA harness
(`mstransform` with the Cal Library into a scratch MS) and a session that
caches its results; and A1a, visplot's "corrected (on the fly)", which
uses them.

| File | What it checks |
|---|---|
| `test_calibration_spec.py` | No CASA. The Cal Library read and written (quotes, brackets, comments, the keys and their checks, line numbers in errors); paths from a callib file's folder; `from_applycal`; the identity `spwmap`; `describe()` against tables written with arcae; a flag commit changing the spec's stamp; another engine by name (`_calengine_NAME`) and the session's cache over it |
| `test_calibration_harness.py` | casatasks and `CALTABLES` (`sim/sim.ms` and its tables). The exit test of A0: the harness's data and flags equal `applycal` into a copy, row by row, for G, B, K, Fringe and T, whole and on a selection, and chained (K, B, G); the same through the second way (the selection copied out, `applycal` on the copy: what a VLBA gain curve needs, since it makes CASA write a keyword to the MS it reads), and the copy carrying the MS's other subtables (`GAIN_CURVE`); a solution flagged and written with calplot's reader flags the same data, and the session makes the data again; refusals (a missing table, writing inside the MS, nothing to apply); the session keeps a few results and removes its folder. With `TL016B_MS` (the MS the TL016B tables came from) every TL016B table on it, spw 0 |
| `test_calibration_onthefly.py` | A1a, visplot's "corrected (on the fly)" (`onthefly_reader`). No CASA: the arguments, the column's names, the preferences, what a scratch MS covers. With casatasks, xarray-ms and `CALTABLES`: every compared raster equals CORRECTED_DATA after `applycal` (values and flagged samples) for one table and a chain, on the whole MS, a selection, by baselines, and narrowed by the size guard; refused over the limit; a flagged table and a changed table; a box drawn on the calibrated data as a pending flag of the MS; the MS never written |
| `test_calibration_onthefly_remote.py` | The same through a kernel's worker (`CUBEVIS_TEST_KERNEL`, default `python3`; `CUBEVIS_TEST_KERNEL_CALTABLES` for a kernel on another computer); the refusal as a message; `visplot(kernel_name=..., gaintable=...)` |
| `test_calibration_drawer.py` | A1b, visplot's Calibration drawer. No CASA: the recipe (add, move, set, text, revert). With casatasks, xarray-ms, Bokeh and `CALTABLES`: the drawer's changes and messages, the column offered with no calibration given and refused with nothing to apply, the draft applied by Plot only, the reproducing call, the scratch settings and Save my defaults; K, B, G added in the drawer draw the same as `gaintable=` and as `callib=` from the list saved; the same through a kernel's worker (`CUBEVIS_TEST_KERNEL`) |
| `test_calibration_solution_flags.py` | A1c, data flagged by their solutions. With casatasks, xarray-ms and `CALTABLES`, every W08 solution of a sim.G copy flagged: the samples found and counted; hidden as `applycal` hides them; drawn alone in the `calflag` view, raster and scatter; not in `flagged` (the Unflag target); an Unflag box leaves them and a Flag box counts them; none in DATA or with no flagged solution |
| `test_calibration_group.py` | A2, calplot's Write redrawing visplot. With casatasks, xarray-ms, Bokeh and `CALTABLES`: a visplot tab and a calplot tab on a sim.G copy in one window group; the copy flagged and calplot's controller telling the group; visplot marks it and its next Plot draws W08's baselines flagged from a new calibrated copy; only tables applied (not another table, not the draft, not a kernel's path for a local table); a closed tab not told; the same through a kernel's worker |
| `test_interactive_compare.py` | The real-data scripts' comparison (`_interactive`), on the simulated set: applycal on the MS itself with its flags saved and put back, the reference read from the flags applycal left, visplot's calibrated column agreeing with it (and a different calibration not); a Cal Library with field selections and field maps; `interactive_twhya.py --prepare` start to end |

## By hand: `interactive.py`

What the tests cannot see (the plots, the drawers, the messages), walked
through step by step in a browser. Each stage adds its steps; the earlier
ones stay.

```
python interactive.py --prepare ~/try/otf     # copy CALTABLES/sim there, plus sim-w08.G (W08's solutions flagged)
python interactive.py ~/try/otf               # walk the steps: p(assed) f(ailed) s(kip) n(ote) b(ack) q(uit)
python interactive.py ~/try/otf --stage A1c   # one stage
python interactive.py ~/try/otf --check       # the MS untouched since --prepare? its flags by baseline
python interactive.py --markdown              # the steps, to read
```

The results go to `~/try/otf/checks/<stamp>.md`.

### Real data: `interactive_3c391.py`, `interactive_twhya.py`

The same command line (shared in `_interactive.py`), one script per
dataset from a CASA guide. `--prepare` runs the guide's calibration on a
copy of its MS, writes the Cal Library that does what the guide's
`applycal` does, runs that `applycal` for the reference (with the MS's
flags saved before and put back after, so visplot starts from the MS's
own flags) and compares visplot's calibrated column with it: the same
flags, values within float32 rounding. `--compare` runs the comparison
again; the table goes to `<folder>/checks/compare*.md`.

| Script | Guide and data | What it brings |
|---|---|---|
| `interactive_3c391.py` | VLA Continuum Tutorial 3C391 (CASA 6.2-6.5), `3c391_ctm_mosaic_10s_spw0.ms` (3.1 GB) | The whole chain from raw data: antpos, setjy, G0, K0, B0, G1, fluxscale; three groups of fields with their own gainfield and interpolation, as one Cal Library; full polarization. `--selfcal`: the guide's first self-calibration (about 45% of the data flagged by their solutions) |
| `interactive_twhya.py` | ALMA First Look at Self Calibration (CASA 6.6.1), `twhya_calibrated.ms` | Four rounds on the data split from the round before: linear feeds, failed solutions, gaintype T, two tables in a chain |

```
tar xzf 3c391_ctm_mosaic_10s_spw0.ms.tgz
python interactive_3c391.py --prepare /data/try/3c391 --ms 3c391_ctm_mosaic_10s_spw0.ms [--selfcal]
python interactive_3c391.py /data/try/3c391           # the steps to look at
python interactive_twhya.py --prepare /data/try/twhya --ms twhya_calibrated.ms
python interactive_twhya.py /data/try/twhya --compare
```

The folders need a few times the MS's size (not `$HOME`). The guides'
interactive `tclean` runs non-interactively (`--niter`): the
self-calibration tables need only some model. `test_interactive_compare.py`
runs the comparison, and `interactive_twhya.py --prepare` start to end, on
the simulated set.

## Running them: `run_suite.py`

As visplot's and calplot's runners: the setup (the interpreter, the
tables, `TL016B_MS`, the kernel) in a TOML file, one process per test
file, a log per file and what changed since the last run.

```
python run_suite.py --init        # write calibration-tests.toml here; edit it
python run_suite.py --list        # what it found: the interpreter's casatasks / xarray-ms, the tables, the kernel
python run_suite.py               # run them all
python run_suite.py -k onthefly   # only these files
python run_suite.py --no-remote   # the kernel tests on this computer, this once
python run_suite.py --fetch       # make CALTABLES/sim (and get tl016b/), as calplot's runner does
```

The tests against `applycal` need **casatasks and xarray-ms in the same
Python** (`[run] python`); `--list` says what the interpreter lacks.
`CALTABLES` is the same folder calplot's tests use.

Without the runner:

```
CALTABLES=~/data/caltables pytest -q tests/manual/calibration
TL016B_MS=~/data/tl016b.ms CALTABLES=~/data/caltables pytest -q tests/manual/calibration
```

All of them also run in the CI suite `calibration` (`tests/ci/run.py`); without
casatasks (and xarray-ms) the tests against `applycal` skip.
