# Calibration on the fly (`cubevis.calibration`)

Stage A0 of calibration applied on the fly (the project notes,
`calplot_c1_proposal_2026-12-15.md` section 7.2): what to apply
(`ApplySpec`, CASA's Cal Library), the engine protocol, the CASA harness
(`mstransform` with the Cal Library into a scratch MS) and a session that
caches its results.  No GUI yet: visplot's "corrected (on the fly)" is A1.

| File | What it checks |
|---|---|
| `test_calibration_spec.py` | No CASA. The Cal Library read and written (quotes, brackets, comments, the keys and their checks, line numbers in errors); paths from a callib file's folder; `from_applycal`; the identity `spwmap`; `describe()` against tables written with arcae; a flag commit changing the spec's stamp; another engine by name (`_calengine_NAME`) and the session's cache over it |
| `test_calibration_harness.py` | casatasks and `CALTABLES` (`sim/sim.ms` and its tables). The exit test of A0: the harness's data and flags equal `applycal` into a copy, row by row, for G, B, K, Fringe and T, whole and on a selection, and chained (K, B, G); the same through the second way (the selection copied out, `applycal` on the copy: what a VLBA gain curve needs, since it makes CASA write a keyword to the MS it reads), and the copy carrying the MS's other subtables (`GAIN_CURVE`); a solution flagged and written with calplot's reader flags the same data, and the session makes the data again; refusals (a missing table, writing inside the MS, nothing to apply); the session keeps a few results and removes its folder. With `TL016B_MS` (the MS the TL016B tables came from) every TL016B table on it, spw 0 |

```
CALTABLES=~/data/caltables pytest -q tests/manual/calibration
TL016B_MS=~/data/tl016b.ms CALTABLES=~/data/caltables pytest -q tests/manual/calibration
```

Both also run in the CI suite `calibration` (`tests/ci/run.py`); without
casatasks the harness file skips.
