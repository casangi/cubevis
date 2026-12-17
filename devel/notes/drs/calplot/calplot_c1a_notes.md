# calplot C1a: a calibration table as a grid of antennas

Slice C1a of `calplot_c1_proposal.md` (section 5), 2026-12-17, on
`calplot` at `0368ca3c` (after `shared-toolbox` and `55-second-ui-refactor`
were merged). No window yet: a table in the grid view (`GridApp`), which is
what C1b's window will hold.

## What was built

| Where | What |
|---|---|
| `cubevis/toolbox/gridplot/points.py` (new) | `rasterize(layers, viewport, size)`: markers (circle, square, cross, x), lines joining points in order and broken where asked (or at a NaN), vertical error bars, in a cell's RGBA image -- the grid's convention (uint32 ABGR, row 0 at the bottom, transparent background). numpy only, no antialiasing; segments clipped to the cell first, so a zoom far in costs nothing. About 20 ms for 10,000 points in a 240 x 160 cell |
| `cubevis/toolbox/calplot/grid_source.py` (new) | `CalGridSource(reader, view, spw=, show_flagged=, theme=, marker=)`: the `GridSource` of a table, one cell per antenna. `CalView(quantity, x, color_by, lines, errors)`; `default_views(info)` per type (proposal 3.4, the grids) |
| `cubevis/toolbox/calplot/reader.py` | `CalSamples.refant` and `.time_index` per solution; `CalTableReader.missing()`; `CalInfo.ragged`; `open(..., delay_unit=)` for fringe tables; `DataTree.ds` (deprecated in xarray 2026.12) replaced by `.dataset` here, in `cubevis.xarray.caltab`, its tests and its example |
| `cubevis/xarray/caltab/_schema.py` | The dispersive delay's unit: `Hz` (George: s⁻¹, phase = 2π·D/ν). Decision 4, "the units now" |
| `cubevis/toolbox/gridplot/tick_format.py` | `ns` is given no further SI prefix (an axis in ns read "mns" at 0.8 ns) |
| `tests/manual/gridplot/test_points.py`, `tests/manual/calplot/test_cal_grid.py` (new) | 16 + 31 tests; CI suite `calplot-grid` |
| `tests/manual/calplot/cal_grid_browser_check.py` (new) | The exit check in a browser, per table |

## How a cell is drawn

- **Views per type** (the default first): G, T -- phase, amplitude against
  time; B -- amplitude, phase against frequency; K -- delay against time
  (the "one plot against antenna" default is C1c, as it is not a grid);
  Fringe -- delay, rate, phase, dispersive delay against time; Tsys --
  Tsys against time (and frequency, with channels); Accor -- amplitude;
  a type the schema does not know -- its first parameter; every type --
  SNR last.
- **Units**: phase in degrees; delay in ns; rate in Hz, which the axis
  shows as mHz (s/s × the window's frequency); Tsys in K. The axis name
  carries the unit its ticks are in (`Rate (mHz)`, `Frequency (GHz)`).
- **Colors**: one per receptor (default) or per window, from the
  categorical palette; the receptors' names are the table's
  (`pol_0`, `pol_1`) unless it says what they are -- or the caller does:
  `CalTableReader.open(path, polarization_type=["R", "L"])` names them
  R and L.
- **Lines** join each (window, receptor, channel) in time order, or each
  (window, receptor, solution time) in frequency order. A line breaks at
  a hidden flagged solution, and where the step to the next solution is
  more than three times the series' median step (a scan change, a gap).
  Not at missing rows: in a ragged table (Tsys) most of a window's times
  belong to other antennas, and breaking there would leave no line.
- **Flagged**: hidden by default; `show_flagged=True` draws them as gray
  crosses (visplot's flagged color). An antenna all flagged is an empty
  cell noted "all flagged"; one with no solutions, "no solutions".
- **Error bars** only where the errors vary. **CASA fills the parameter
  error with one value for every solution** in every TL016B table that
  has one: 1 for the fringe fit's phase, rate and dispersive delay, 1 ns
  for its delay, 0.1 K for Tsys, 0 for the K table. Drawn, the fringe
  delays were hidden behind ±1 ns bars. Worth telling Des (below).
- **Probe**: the solution nearest the cursor: antenna, receptor, window,
  time (UTC) or frequency and channel, the value in the axis's unit, scan,
  the reference antenna when another, "(flagged)".

## The reader's additions

- `refant`: a number into `antennas` (-1: none), from the table's
  per-solution reference antenna when it varies, else its one.
- `time_index`: the solution's place on its window's time axis -- a B
  table's solution intervals, a waterfall's rows later.
- `missing(spw=)`: per antenna, the times of its windows at which some
  antenna was solved and it was not. `info().ragged` says when that is
  mostly other antennas' own times (fewer than two thirds of time ×
  antenna have a row; TL016B's Tsys: 48 %).
- `delay_unit=` (settled 2026-12-16): fringe delays are taken as ns, as
  CASA has stored them; `delay_unit="s"` reads a table written after
  CAS-14723; with neither, a warning when the delays as read are below
  1e-15 s (they would be 10⁻⁹ too small). K tables are not affected.

## Checks

- `cal_grid_browser_check.py` in Chromium, on cal1.apcal (G), tl016b.bpass
  (B), cal1.dcal (K), tl016b.gff (Fringe, delay and rate views),
  tl016b.tsys (Tsys), tl016b.accor (Accor): for each, ten cells titled by
  antenna, all drawn; the Y axis named with its unit; the probe naming
  the antenna, a window and the value in the axis's unit; per-cell scale;
  Save PNG; no console errors. 42 of 42.
- The proposal's exit: G, B, K, Fringe and Tsys from TL016B as grids by
  antenna, with ns and mHz and the receptors' names -- yes, with the
  names TL016B gives (`pol_0`, `pol_1`); R and L when opened with
  `polarization_type`.
- `test_cal_grid.py` 31 (6 on the TL016B tables with `CALTABLES`),
  `test_points.py` 16; the caltab and reader tests, 131 with
  `CALTABLES` (43 skip: casatools); quick CI 16 of 17 (setup: no ssh here).

## Seen in the pictures

- TL016B's Tsys has unflagged spikes to 14,000 K (BR, LA, SC): at a common
  scale every other cell is flat. Per-cell scale shows them; the grid
  does not clip, so outliers stay visible.
- In the PNG pages (`png_export`) the time tick labels of 240 px cells
  run into each other; the browser's do not. `png_export`'s tick density,
  not this slice.

## For Des (decision 5)

The note on missing versus flagged now has its pictures (the ragged Tsys
grid). It can add: CASA's tables carry a parameter error of one value for
every solution (1, 1 ns, 0.1 K, 0), which a reader cannot tell from an
error; xradio could leave it out, or mark it.

## Next

C1b: calplot's window from `toolbox/window` and `toolbox/flagging` --
rail, Data / View / Flag drawers, toolbar chips stepping antennas, keys,
status, theme -- around this grid; `calplot(caltable=...)`; detection in
`data_format.py`.
