# calplot C1: how other tools plot calibration tables, and a proposal

*2026-12-15, branch `calplot` at `d5b4af00` (the visplot UI refactor,
Open MS, the uv-coverage view and the benchmark harness merged in).
Follows `devel/docs/gridplot/grid_and_calplot_plan.md` (sections 4, 6,
9.4 to 9.6) and the C0 handoff
(`devel/notes/drs/calplot/calplot_handoff_2026-11-16.md`).*

Confidence markers, as in the plan:

- **[doc]** from the documentation of the tool named (sources at the end).
- **[code]** read in this repository at `d5b4af00`.
- **[recall]** general knowledge, not re-checked in this session.

---

## 0. Short answer

1. **The survey confirms the plan's shape, and adds six things to it.**
   Every tool shows one antenna per small plot, several per page, with
   polarizations and windows in color. What the better tools add, and the
   plan did not have yet:
   - **re-referencing phase** to another antenna after the fact (LoSoTo,
     H5plot);
   - **differences**: polarization difference or ratio, first difference
     along time or frequency, and one table against another (plotcal,
     LoSoTo, H5plot, plotbandpass);
   - **other x axes**: elevation, hour angle, azimuth (SNPLT), antenna (K
     tables), and a time axis with the gaps between scans removed (SPLOT);
   - **a stacked view**: every antenna in one plot, each offset vertically
     (SPLOT);
   - **a time × frequency waterfall** per antenna for bandpass and Tsys
     tables (H5plot, LoSoTo);
   - **flagging the way EDITA does it**: one antenna large, others small
     for context, and switches for whether a flag reaches all windows,
     polarizations, antennas or sources.
2. **calplot should look and work like the refactored visplot**: the same
   rail with Data, View and Flag drawers, the toolbar chips with ◀ ▶,
   View ▾ with per-type views, the flag bar, the keys, the status line,
   and Open… in a new tab. Its default layout is **Grid, one cell per
   antenna**, because that is what every cal plotter opens with (section 3).
3. **George's reply settles four of the schema items** waiting from C0
   (section 2). Two need code: the EPowerCurve as receptor × coefficient
   (plotted as gain against elevation, not as coefficients), and the
   fringe delay's units, which CASA is changing from ns to s (CAS-14723),
   so the reader must tell old tables from new ones.
4. **Five decisions before C1a** (section 6). The largest: whether to
   build calplot's window shell as a shared module now, or to copy
   visplot's while its refactor is still being evaluated. I recommend a
   shared module, built for calplot first, with visplot moved onto it
   after the evaluation round.

---

## 1. What changed since C0

| Item | Where | Effect on calplot |
|---|---|---|
| Open MS in a new tab (#49) | `visplot/open_ms.py` | The pattern for "Open cal table…" and for opening calplot from visplot: `WindowGroup`, `sibling_arguments`, `list_dir`, one worker per tab on the same kernel **[code]** |
| Grid in service | `toolbox/gridplot`, `visplot/vis_grid_source.py` | `CalGridSource` follows `VisGridSource` |
| UI refactor (#55) | `visibility_plotter.py` `_build_sidebar`, `_build_toolbar`, `_build_views`, `_build_step_strip`, `_HOTKEYS` | The look calplot should match (section 3.1). It is under evaluation, so it may still change |
| Benchmark harness | `tests/manual/visplot/run_bench.py`, `bench_remote_overhead.py` | calplot's page and remote timings can use it |
| George's reply (2026-11-18) | email | Section 2 |

`visibility_plotter.py` is now 15,034 lines **[code]**. The shell (rail,
drawers, toolbar chips, keys, theme variables, status line, Bokeh mark)
lives inside `VisibilityPlotter`, so calplot cannot import it today.

---

## 2. George's answers against the waiting schema items

From the C0 handoff's list ("Waiting for the schema, or for George and
Des") and the document's questions. George says his answers are
provisional and that Des owns the schema's details.

| Item | Answer | What to do |
|---|---|---|
| How a calibration set is arranged (we use a node per window) | Still under discussion. It may reach beyond the axes processing sets are indexed by (SPW, scan). Associating calibration with data is a bookkeeping job still to come | Nothing. The node per window stays; `CalTableReader` hides it from calplot |
| Where flags live | Under discussion: the same shape as the data arrays, or only some of the world-coordinate axes | Nothing yet. One flag per receptor per solution, as built |
| Missing versus flagged | A missing solution will nominally be a flagged one. How to say *why* a solution is flagged is not settled. Des may comment | The tree already knows: `SOURCE_ROW` is -1 where there is no row. calplot should draw "flagged" and "no solution" differently (section 3.5). Worth sending to Des as a concrete proposal: a reason code, or keeping the source-row map |
| EPowerCurve's 16 values | Yes: two polarizations of eight polynomial coefficients (CAS-8548). Plotting the coefficients is not interesting; plot the evaluated polynomials | `_schema.py`: receptor × coefficient. Reader: `evaluate("gain")` against elevation. The polynomial's variable (elevation or zenith angle, degrees) must be checked in CAS-8548 or the CASA source before coding **[recall: VLA gain curves are in zenith angle]** |
| Units of the fringe table's dispersive delay | s⁻¹ (phase = 2π·D/ν, so D is in Hz). No change coming | `_schema.py`: units `Hz` (or `s-1`) on `CALPARAM_DISP_DELAY` |
| K delay phase reference | Confirmed: the table's own frequency is authoritative; never the centroid of a later channel selection | Nothing: already how `evaluate("phase")` works |
| (new) Fringe-fit table contents change soon (CAS-14723) | Ordinary delay will be stored in s, not ns | **Reader must tell old tables from new ones**, or it will scale new delays by 10⁻⁹. Ask George or Des how a table records which it is (a keyword, a table version, or only the CASA version that wrote it). Until then, a sanity check on magnitude is a fallback, not a fix |

Each change to `_schema.py` changes the tree, so it needs your go. None
blocks C1a.

---

## 3. The survey

### 3.1 The tools, feature by feature

| Tool | Layout | Color | Axes | Special | Flagging |
|---|---|---|---|---|---|
| **AIPS SNPLT** | One antenna per plot, several per page, more pages as needed; or the most discrepant value over all antennas in one plot **[doc]** | IFs and polarizations separate or together, optionally by color; or sources by color **[doc]** | Against time, elevation, hour angle, azimuth or sidereal time **[doc]**; amplitude, phase, delay, rate, SNR, Tsys (`OPTYPE`) **[recall]** | Several parameter types in one run **[doc]** | None (plot only) |
| **AIPS SPLOT** (31DEC26) | One plot, each IF or antenna offset vertically **[doc]** | | Time on a regular or irregular axis **[doc]** | Differences from the average **[doc]** | None |
| **AIPS SNIFS / SNRMS / SNBLP** | | | SNIFS: the IF on the x axis; SNBLP: solutions per baseline, as they affect the data **[doc]** | SNRMS: statistics of a table **[doc]** | None |
| **AIPS POSSM, BPLOT** | POSSM plots BP tables (`APARM(8)=2`); BPLOT across times or antennas **[doc]** | | Frequency | | None |
| **AIPS EDITA / SNEDT** | The antenna being edited large, with smaller plots of other antennas around it; a time range ("frame") can be edited on its own **[doc]** | With `CROWDED` and `DO3COL`, polarizations and IFs together in colors **[doc]** | A second observable below (`DOTWO`), e.g. phase with amplitude for comparison **[doc]** | Limited to one antenna in the edit window at a time **[doc]** | Switches for whether the next flag applies to all IFs, times, antennas, polarizations, sources; flag a time, a time range, points above or below a level, single points; Exit applies, Abort discards **[doc]**. EDITA writes uv-data flags to an FG table; SNEDT edits the table itself **[doc]** |
| **CASA plotcal** (removed in 6.2) | `subplot` rows × cols, Next button; iterate over antenna, time, SPW, field in a fixed order **[doc]** | | x: time, scan, channel, frequency, antenna, …; y: amp, phase, real, imag, SNR, Tsys, delay, rate, disp, spgain **[doc]** | Polarization `"/"`: amplitude ratio and phase difference **[doc]**; `overplot` of two runs **[doc]** | `showflags` **[doc]** |
| **CASA plotms** | `gridrows`, `gridcols`, `iteraxis`, shared axes, `exprange` (plan section 1.1) | `coloraxis` **[recall]** | Calibration axes: gain amp, phase, real, imag; delay, delay rate, dispersive delay; SwPower, Tsys, opacity, SNR, TEC; antenna position **[doc]** | Antenna selection matches ANTENNA1; ANTENNA2 is the reference antenna **[doc]**. Parameterised tables plotted as stored parameters only **[doc]** | Locate and flag work on most cal tables **[doc]**; not on BPOLY or GSPLINE **[doc]** |
| **plotbandpass** | `subplot` 11 to 81, or 22, 32, 42 **[doc]** | `overlay` by antenna, time, SPW, baseband, or time and antenna **[doc]** | Channel or frequency; amp, phase, both, Tsys; dB **[doc]** | A second and third table overlaid (`caltable2/3`), `zoom='intersect'`; atmospheric transmission and sky temperature overlays; platforming detection with statistics **[doc]** | `showflagged` (display only) **[doc]** |
| **Miriad gpplt** | | | Gains against time; bandpass against frequency; leakages against antenna number; amp, phase, real, imag **[doc]** | X/Y gain ratio and X·Y product **[doc]** | None (`gpedit` edits) **[recall]** |
| **difmap corplot** | One telescope per page **[doc]** (plan 1.1) | | | | Click to flag or unflag self-cal corrections **[doc]** |
| **ragavi-gains** (Bokeh, MeerKAT) | All antennas overlaid, one legend; a click on a legend entry hides that antenna **[doc]** | A colormap over antennas **[doc]** | x chosen per table type; amp and phase, real and imag, or all **[doc]** | Several tables in one HTML page; checkboxes for fields, SPWs, correlations; hover readouts **[doc]**. Above 30,000 points, static images are made as well, because the HTML stops responding **[doc]** | None |
| **LoSoTo PLOT** (LOFAR) | `axisInTable`: one plot per value (e.g. antenna); `NColFig` **[doc]** | `axisInCol`: values of an axis in colors (e.g. polarization) **[doc]** | 1 or 2 axes: a line plot or a 2-D image (e.g. time × frequency) **[doc]** | `axisDiff` (e.g. XX − YY); `refAnt` for phases; `doUnwrap`; `soltabsToAdd` (clock or TEC added to phase); antenna positions colored by value; a movie of the plots **[doc]** | `plotFlag` draws flagged points in red **[doc]** |
| **H5plot** (LOFAR GUI over LoSoTo) | A list of antennas; Next/Previous antenna in each plot window **[doc]** | Polarizations together in 1-D plots **[doc]** | Against time, frequency, or a waterfall (time × frequency, color the value) **[doc]** | A Ref. Ant. menu re-references phase-like quantities; time, frequency and polarization differences; step through time or frequency slots with a scroll bar **[doc]** | Shows weights as flags **[doc]** |
| **Pipeline weblogs** (ALMA, VLA) | A combined plot against time per SPW, then per-antenna detail plots **[doc]** | | | Phase-offset diagnostics that should scatter around zero **[doc]** | None (static) |

### 3.2 What every tool does

- **One antenna per cell, a page of cells, more pages.** Every plot-only
  tool opens this way. calplot's default is Grid, iterate by antenna.
- **Polarizations and windows in color**, not in separate cells, unless
  asked. Two receptors in one cell is the norm.
- **The reference antenna is part of the picture.** plotms treats
  ANTENNA2 as the reference; LoSoTo and H5plot let you change it.
- **Flagged solutions are shown only on request**, and then in another
  color (LoSoTo red, plotbandpass `showflagged`, plotcal `showflags`).

### 3.3 What the better tools add, and calplot should

| Feature | From | How in calplot | Cost |
|---|---|---|---|
| Re-reference phase to another antenna | LoSoTo `refAnt`, H5plot Ref. Ant. | View option "Phase relative to: as solved / *antenna*": φ(ant) − φ(ref) per time, receptor and channel, from the same table; no solution for the reference means no point | Small, in the reader (`read(..., refant=)`) |
| Polarization difference or ratio | plotcal `"/"`, LoSoTo `axisDiff`, H5plot Pol. diff., gpplt `xygains` | Receptor choice "R / L" (amplitude ratio, phase difference) beside R, L, both | Small, in the reader |
| First difference along time or frequency | H5plot | View option; shows jumps | Small |
| One table against another | plotbandpass `caltable2`, plotcal `overplot` | Overlay, difference or ratio of two tables of the same type (plan C3) | Medium |
| Elevation, hour angle, azimuth on x | SNPLT | Needs the antenna positions and field directions (the cal table's subtables) and a sidereal-time calculation: astropy, no CASA | Medium |
| Time with the gaps removed | SPLOT's irregular axis | "Scan index" or "solution index" x axis, with the scan boundaries marked. VLBI calibrator scans are short and far apart, so most of a time axis is empty | Small |
| Antenna on x | plotms, ragavi `--k-xaxis` | Delay against antenna, one point per solution: a whole K table in one plot | Small |
| Stacked view | SPLOT | Layout "Stack": every antenna in one plot, offset vertically, with its name at the left | Medium (a new panel kind) |
| Waterfall | H5plot, LoSoTo 2-D | A raster cell: time × frequency per antenna for B and Tsys; visplot's raster cells already do this | Small to medium |
| The most discrepant antenna | SNPLT, SNRMS | Cell badges, outlines and sort-by-statistic (plan 9.4 items 7 and 8, assigned to C1) | Medium |
| Evaluated values | plotms lacks it **[doc]**; George asks for it | K as phase against frequency (built); gain curve as gain against elevation (new); fringe as phase over time and frequency (later) | Small to medium |
| EDITA-style flag reach | EDITA | The flag bar's reaches: this cell / all windows / all receptors / all antennas at that time / all fields | Small; FlagDB has the idea already |

### 3.4 Defaults by table type

What opens when a table is loaded. Each line is a View ▾ entry; the
first is the default.

| Type | Default view | Other views |
|---|---|---|
| G, T | Grid by antenna: phase against time, receptors in color; amplitude in a second panel (Side) | Amplitude only; overlay of all antennas per SPW (the weblog's summary); phase against scan index |
| B | Grid by antenna: amplitude against frequency, receptors in color, SPWs side by side on one frequency axis | Phase against frequency; waterfall time × frequency (several solution times); play through solution times |
| K | One plot: delay (ns) against antenna, receptors in color | Grid by antenna, delay against time; evaluated phase against frequency |
| Fringe | Grid by antenna: delay (ns) against time | Rate (mHz) against time; phase against time; dispersive delay; SNR against time |
| Tsys | Grid by antenna: Tsys against time, receptors in color | Against frequency, when it has channels; waterfall |
| Accor | Grid by antenna: amplitude against time | |
| EPowerCurve | One plot: gain against elevation, a curve per antenna and receptor | The coefficients as a table |
| Unknown type | One plot of each stored parameter against antenna | |

### 3.5 Flagged and missing

George's answer leaves "why is it flagged" open. calplot can still show
the difference, because the tree has `SOURCE_ROW`:

- **Flagged**: hidden by default; "Show flagged" draws them in the
  flag color (as visplot does), on the same scale.
- **No solution** (no row; Tsys tables are ragged): nothing is drawn;
  the readout says "no solution", and a line plot breaks there instead
  of joining across.
- **Fully flagged antenna**: the cell is drawn empty with the note
  "all flagged" (the grid already supports a note on an empty cell
  **[code]**), and a badge counts it.

`CalSamples` has no "missing" today: it returns solutions with a row
**[code]**. The reader needs a way to ask for the gaps (a count per cell
at least).

---

## 4. calplot's window

### 4.1 Same shell as visplot

| visplot (refactored) | calplot |
|---|---|
| Rail: Data, View, Flag | The same three |
| Data drawer: MS, field, SPW, scan, correlation, antenna, baseline tables | Table (path, type, reference antenna, CASA version that wrote it), antennas, SPWs, fields, scans, receptors, time range |
| View drawer: grouped presets, Layout, Row height, Export PNG, theme | Per-type views (section 3.4); Layout One / Side / Over / **Grid** / Stack; phase options (wrap, unwrap, relative to); Show flagged; Export PNG; theme |
| Flag drawer and flag bar | The same; reaches as in section 3.3; Commit writes the table's `FLAG` with backup and read-back (`commit_flags`, built in C0) |
| Toolbar chips (Field, SPW, Corr, Scan, Ant, BL) with ◀ ▶ | Ant, SPW, Field, Receptor, Quantity, with ◀ ▶ |
| Keys | The same keys where they mean the same; `←` `→` step antennas (there are no baselines) |
| Open MS… in a new tab | Open cal table… in a new tab; and from visplot, "Open cal table…" opens calplot in a new tab of the same `WindowGroup` |
| Gear per panel; grid panel | The same idea, with fewer settings: quantity, x axis, color by, marker size, lines on/off, error bars on/off |
| Status line, Bokeh mark, `?` help | The same |

### 4.2 How a cell is drawn

The grid's cells are RGBA images rendered on the Python side (decided
2026-11-10). That stays for calplot: it is what makes 64 cells cheap and
the PNG pages identical to the screen. A cal cell needs what visplot's
scatter path does not draw: **markers of a fixed size, lines joining
solutions in time order, and error bars**. Cal cells hold tens to
thousands of points, so density shading adds nothing.

Recommendation:

- **Grid cells**: images, from a small point-and-line rasterizer in
  `toolbox/gridplot` (markers, lines broken at gaps, vertical error bars,
  a color per receptor or SPW). Probe answers from Python with the
  nearest solution, as visplot's does.
- **One, Side, Over** (a drill-down from a cell, or a single plot):
  native Bokeh glyphs, so each solution can be hovered and clicked, and
  box- or point-flagged as in difmap and EDITA. A panel above about
  50,000 points falls back to an image (ragavi's lesson at 30,000,
  with headroom).

This keeps decision 1 of the plan for the grid, and puts EDITA's "one
antenna large" in the drill-down, with the other antennas still visible
in the grid beside it if the layout allows.

### 4.3 What the reader needs for C1

`CalTableReader` gives names and flat arrays (handoff rule: calplot talks
to it only). C1 needs it to add:

1. the **reference antenna per solution** (ANTENNA2), for titles when it
   varies and for re-referencing;
2. **gaps**: where an antenna has no solution (section 3.5);
3. **re-referenced phase** and **receptor ratio or difference**;
4. **elevation, hour angle, azimuth** per solution (later slice);
5. **gain-curve evaluation** after the schema change (section 2).

---

## 5. Slices

| Slice | What | Exit (in the browser) |
|---|---|---|
| **C1a** | `CalGridSource` over `CalTableReader`; the rasterizer (markers, lines, gaps, error bars, color by receptor/SPW); shown in `GridApp` with no application around it | G, B, K, Fringe and Tsys from TL016B as grids by antenna, with the right units (ns, mHz) and receptor names |
| **M0a, M0b** | The window's shared objects moved out of visplot into `toolbox/window` (section 10); visplot unchanged in behavior | visplot's tests and browser checks unchanged; `visibility_plotter.py` smaller by the moved code |
| **C1b** | The window, built from those shared objects: rail, drawers, toolbar chips, keys, status, theme; `calplot(caltable=...)` task wrapper; detection in `data_format.py` | A table opens to its default view; ◀ ▶ step antennas; Light/Dark |
| **C1c** | Views per type (section 3.4); drill-down to a native-glyph panel; Show flagged; gaps | Every default view of section 3.4 on the TL016B tables and the simulated set |
| **C1d** | Phase options (wrap, unwrap, relative to an antenna); receptor ratio and difference; antenna and scan-index x axes; cell badges and sort by statistic | A K table in one plot; a phase re-referenced to another antenna matches the table re-solved with that reference (checked against a `gaincal` run) |
| **C1e** | PNG pages (`plotfile=`, `exprange`); remote kernels; Open cal table… from calplot and from visplot | Same pixels local and remote; PNG pages match the screen |
| **M0c** | The flag bar and FlagDB's command list moved to `toolbox/flagging`, with a committer per application (the MS commit; `commit_flags` for cal tables) | visplot's flagging unchanged |
| **C2** | Flagging in the drill-down, on M0c: point and box, EDITA reaches, FlagDB undo, commit | Flag, undo, commit, reopen in plotms: the same flags; `applycal` flags the data |
| Later | Elevation and HA axes; gain curve evaluated; stack layout; waterfall; two-table compare (C3); fringe evaluation | |

---

## 6. Decisions to settle

1. **The window's shell.** *(a)* Build `cubevis/toolbox/appshell` (rail,
   drawers with pins, toolbar chips with ◀ ▶, the keys, theme variables,
   status line, Bokeh mark, help) for calplot first, and move visplot onto
   it after its evaluation round. *(b)* Copy what calplot needs from
   `visibility_plotter.py` now, and merge the two later. *(c)* Move
   visplot's shell out first, then build calplot on it.
   **Recommendation: (a).** (c) changes the code the team is evaluating;
   (b) leaves two copies to keep in step while feedback is still changing
   them. (a) costs a later move for visplot, but it is a move onto
   something already proven by calplot.
2. **How cells are drawn**: images with a point-and-line rasterizer in the
   grid, native glyphs in single panels (section 4.2). **Recommendation:
   yes.**
3. **Defaults per type** as in section 3.4, in particular K as one plot
   of delay against antenna rather than a grid. **Recommendation: yes;**
   it is what plotms users of K tables do **[recall]**.
4. **The schema changes of section 2** (EPowerCurve as receptor ×
   coefficient; units for the dispersive delay; detecting the fringe
   delay's units). **Recommendation: the units now; EPowerCurve when the
   gain curve is evaluated; ask George or Des how a table records
   CAS-14723's change.**
5. **What goes back to Des**: the missing-versus-flagged proposal
   (section 2, row 3). **Recommendation: a short note with the C1a
   pictures of a ragged Tsys table**, which show the difference better
   than prose.
6. **Calibration applied on the fly** (section 7.2): an independent
   `cubevis/calibration` API with a CASA harness, as `cubevis/imaging`
   does for gclean, staged as A0 to A2 after C1b. **Recommendation:
   yes; ask Des what AstroVIPER's apply will look like before fixing the
   protocol.**

### Settled (Darrell, 2026-12-16)

- **The first version of calplot is built on what is known now.** No
  further answers from George or Des are waited for; questions still
  open go out, but the work does not stop for them.
- **#55 (visplot's UI refactor) is taken as settled.** What calplot and
  visplot both need is **moved out of visplot into two subpackages of
  cubevis that both import, `toolbox/window` and `toolbox/flagging`**
  (section 10), **before calplot's window is built**. They are sets of
  objects inside cubevis, not packages of their own. This replaces decision 1's recommendation (a) with (c): one copy
  from the start, no later move.
- **Decisions 2 to 6** go as recommended unless Darrell says otherwise.
  For decision 4, the fringe delay's units cannot wait for an answer:
  the reader takes ns (all tables so far), and gives a `delay_unit=`
  argument and a warning when delays look a factor of 10⁹ off, until
  CASA says how a table records CAS-14723's change.
- **Atmosphere** (`plotbandpass_replacement.md` 3.4.1): ATM with a
  pybind11 interface is accepted as the first engine, without
  enthusiasm for the C++ dependency.

**Order**: C1a (it needs no window), then M0a and M0b, then C1b to C1e;
M0c before C2.

---

## 10. Shared objects for both applications (M0, added 2026-12-16)

What calplot and visplot both use, moved out of visplot into **two
subpackages of cubevis**, beside `toolbox/gridplot`, which already holds
the shared grid and PNG code. They are sets of objects both applications
import, with no API promised outside cubevis and no release of their own.
They are split because they change for different reasons (names agreed
2026-12-16):

- **`cubevis/toolbox/window`**: the window every cubevis application
  opens. The frame (rail, drawers with pins, toolbar slots, plot area,
  status line, Bokeh mark); toolbar parts (chips with ◀ ▶ steppers, Plot
  and Reload, the View ▾ menu filled with the application's presets);
  keys (the handler and map, with each application's own keys added);
  the light and dark theme; the help overlay (the text stays per
  application); preferences (the store, grouped by application); and
  Open … in a new tab (`WindowGroup` and the file dialog, with a filter
  for what can be opened).
- **`cubevis/toolbox/flagging`**: edits to flags, whatever holds them.
  FlagDB's command list, undo and preview state; the flag bar and its
  reach controls; a committer interface, with visplot's MS commit and
  calplot's `commit_flags` as its two implementations; listing and
  restoring flag backups.

**What stays in each application**: readers, selection, plot kinds and
their axes, the presets' contents, the help text. **Already shared**:
`toolbox/gridplot` (grid, PNG export, palettes, ticks, color scaling) and
`cubevis.setup` (remote kernels).

**Rule for what moves**: only what both applications use now, when
calplot needs it. Nothing is made general in case.

**Rule**: a move, not a rewrite. The code is lifted from visplot as it
is after #55, made generic only where calplot needs it to be, and visplot
calls it from its new place. visplot's look and behavior do not change.

What is where today **[code, `573a2344`]**:

| Part | Where now | Moves in |
|---|---|---|
| CSS and JS for the rail, drawers, chips, View menu, keys, theme, icon buttons, hints (about 1,300 lines of module constants: `_RAIL_BTN_CSS`, `_DRAWER_JS`, `_VIEW_MENU_JS`, `_HOTKEYS_JS`, `_CHIP_CSS`, `_DARK_WIDGET_CSS`, …) | `visibility_plotter.py` | M0a → `window` |
| Preferences (already grouped: "visplot", and interactive clean in its own group) | `prefs.py` | M0a → `window` |
| Help overlay | `help_text.py` | M0a → `window` (the text stays per application) |
| Open … in a new tab (`WindowGroup`, `list_dir`, the file dialog) | `open_ms.py`, `_list_dir`, `_wire_open_ms` | M0a → `window`, with a filter for what can be opened (an MS, a cal table) |
| ◀ ▶ steppers | `iteration_step.py` | M0a → `window` |
| Rail, drawers with pins, toolbar skeleton, status line, Bokeh mark, the theme switch | `_build_sidebar` (1,031 lines), `_build_toolbar` (1,782), `_build_status_bar`, parts of `wire` | M0b → `window`: the skeleton moves; visplot's own chips, pickers and presets are passed in |
| Flag bar, FlagDB's command list and undo | `flag_db.py`, `flag_model.py`, `flag_controls.py` (2,042 lines, 23 references to visplot's data) | M0c → `flagging`: the bar and the list move; a committer interface takes the MS commit and calplot's `commit_flags` |
| Grid view, PNG export, palettes, ticks | `toolbox/gridplot` | Already shared |
| Remote kernels, sessions | `cubevis.setup` and visplot's remote modules | Shared as they are; calplot registers its own handlers |

**Risk.** `_build_toolbar` and `_build_sidebar` mix the skeleton with
visplot's own widgets, so M0b is the hard part. It is split by what is
passed in: the shared objects lay out drawers and toolbar slots, and each
application fills them.

**Exit for each M slice**: visplot's test suite unchanged; the browser
checks of #55 repeated, both themes, local and remote; a reproducing
call gives the same plot.

---

## 7. Cross support with visplot (added 2026-12-15)

People have asked for plotms's "cal table lines over MS plots". plotms
does three different things that fit that description:

1. **Two plots in one panel, each from its own file.** `plotindex`
   addresses a plot within a panel, `yaxislocation` puts its data on the
   left or right axis, and `vis` may be an MS or a cal table **[doc]**.
   So gain amplitude can be drawn on the right axis over visibility
   amplitude on the left **[recall: the case itself is not shown in the
   docs read]**.
2. **Atmosphere curves** (`showatm`, `showtsky`, `showimage`), computed
   from a model, not read from a cal table **[doc]**.
3. **Calibration applied while plotting** (`callib`, the Cal Library),
   in plotms and mstransform since CASA 4.5 **[doc]**.

### 7.1 Cal-table layer in visplot (cheap; C1e)

A visplot time-series or spectrum panel for one antenna or baseline gets
an optional cal-table layer on a right-hand axis: that antenna's gain,
or, for a baseline *i-j*, gᵢ·gⱼ\* (or each antenna's gain). The layer
reads through `CalTableReader`, which imports no GUI, and is drawn with
native Bokeh glyphs over the panel's image. The data are few points. Its
probe names the solution. What it needs in visplot is a slot for an
overlay layer on a panel. The layer exists as soon as calplot's reader
does.

### 7.2 Calibration applied on the fly: an independent API, as for imaging

`cubevis/imaging` already has the shape to copy **[code]**:

- a protocol shaped to what the engine offers (`Deconvolver`, gclean's
  surface);
- `resolve_deconvolver(iclean_backend)`: `"PROD"` is casatasks' gclean,
  and any other NAME is a module `_gclean_NAME` (an alternate or a stub);
- `LocalImagingSession` runs it in this process, and
  `RemoteImagingSession` is a proxy in front of the same class on a
  kernel.

**Proposal: `cubevis/calibration/`, beside `cubevis/imaging/`.** No
Bokeh, and no CASA at import.

**Data access rule** (Darrell, 2026-12-16): where calplot and visplot
read data themselves, they do not depend on casatools. They follow
xarray-ms: arcae stages the data into xarray (as `casa-caltab` already
does for cal tables, and visplot's MSv2 backend for visibilities). CASA
appears only inside an engine behind a protocol, for what our own code
should not reimplement (applying calibration here; the atmosphere model in
`plotbandpass_replacement.md` section 3.4), and what such an engine
produces is read back the same way.

| Piece | What it is |
|---|---|
| `ApplySpec` | What to apply, independent of CASA: an ordered list of entries (table, time and frequency interpolation, field map, SPW map, `calwt`, the data selection the entry applies to). It reads and writes CASA's Cal Library text, so a pipeline's callib file is accepted as it is. It can be checked against the tables (`describe()`: which tables, which fields and windows each reaches, what is missing) before anything is run |
| `CalibrationEngine` (protocol) | `corrected(vis, spec, selection) -> CorrectedData`: the corrected visibilities, flags and weights for a selection, as **something visplot's existing readers open** (an MS path, or an MSv4/xarray dataset). Optional `capabilities()`: `"jones"` if the engine can also evaluate the antenna Jones terms at given times and frequencies, which plots of "what the table applies" (calplot's evaluate) could then use |
| `resolve_engine(name)` | `"CASA"` (the default) is the harness below; any other NAME is a module `_calengine_NAME`, as `_gclean_NAME` is. The obvious second engine is AstroVIPER's apply, if RADPS gives it one |
| `CasaCalibrationEngine` (the harness) | Runs **CASA's own code**: `mstransform` with the Cal Library, on the selection, into a scratch MS (`datacolumn="corrected"`), then hands back its path. visplot reads that MS with its own arcae
(xarray-ms) reader, as it reads any MSv2: casatasks runs the task,
but no casatools call reads the result. Because applycal's own code does the interpolation and the field and SPW mapping, the result is what `applycal` will write. That is the point of a harness: we do not reimplement those rules |
| `CalibrationSession` local and remote | Runs the engine in the kernel worker beside the data, as `LocalImagingSession` and `RemoteImagingSession` do |

How visplot uses it: a data column **"corrected (on the fly)"** beside
DATA and CORRECTED_DATA, given an `ApplySpec` (`callib=` in the task, or
a file picked in the Data drawer). The scratch result is cached by
(spec, its tables' modification times, selection). It is redone only
when one of those changes.

The workflow it enables, and why it is worth the cost: **flag a solution
in calplot, commit, and see the corrected data change in visplot.** The
commit changes the table's modification time, so the cache knows.

Rules to keep from the start:

- **Never write the user's MS.** The harness writes only scratch data.
  `applycal` into the user's CORRECTED_DATA is not a way to "plot on the
  fly".
- **Flags seen are not flags to commit.** With `calflag`, flagged
  solutions flag data **[doc]**. Those flags are shown, but visplot's
  flag commit writes only the user's own edits to the original MS. Data
  flagged only because a solution is flagged are drawn in their own
  color, so the cause is visible.
- **Selection first.** The harness runs on the view's selection
  (fields, windows, time, antennas), not the whole MS. A whole VLA or
  ALMA MS through mstransform is minutes; a selection is seconds
  **[recall; to be measured with the benchmark harness]**.
- **Same answers checked.** A test compares the harness's corrected data
  with `applycal` into a copy, for G, B, K and Fringe, as C0 checked
  `write_caltab`.

**Answered** (Darrell, 2026-12-16): casatools cannot give corrected
data for a selection in memory. The scratch MS is the cost of using
CASA's code, and the engine protocol leaves room for a faster engine
later.

**What is not known yet:**

- What AstroVIPER's calibration apply looks like, and whether RADPS
  plans one. Worth asking Des. A Jones-level engine fits the protocol's
  optional capability.

**Staging.** Not part of C1. Proposed as its own stages after C1b, since
it is useful to visplot without calplot:

| Stage | What | Exit |
|---|---|---|
| A0 | `ApplySpec` (with Cal Library text in and out), the protocol, `resolve_engine`, the CASA harness, local session | Harness output equals `applycal` into a copy, for G, B, K, Fringe on the simulated MS and TL016B |
| A1 | visplot: "corrected (on the fly)", `callib=`, cache, flags-by-solution color; remote session | TW Hya with the pipeline's callib: the same plots as after `applycal` |
| A2 | calplot ↔ visplot: commit in calplot, visplot redraws | Flag a solution; the data it calibrates turn flagged in visplot |
| A3 (added 2026-12-28) | A lazy engine for the simple types (G, T, B, K, Fringe, Tsys) in numpy, with no scratch copy; or AstroVIPER's apply, if Des describes one | Equals the CASA harness on the simulated MS and TL016B |

A1 is split (2026-12-28): **A1a** the reader path (the column, `callib=` /
`gaintable=`, the size guards, local and remote); **A1b** the Calibration
drawer; **A1c** data flagged by their solutions in a color of their own.

**Why A3** (2026-12-28, the ngVLA estimate): at ngVLA rates (Computing Memo
11: 1.93 GVis/s average, 0.032 median; 4 h scheduling blocks) a block is
roughly 4–14 TB at the median and 200–300 TB on average. CASA's
calibration writes CORRECTED_DATA beside DATA, and `split` makes a third
copy; the tables themselves stay small. A scratch copy per view is fine for
today's data and for a narrow ngVLA view, not for a whole ngVLA block. The
CASA harness stays the reference that any faster engine is checked
against.

**The size guards (A1a, agreed 2026-12-28).** Before a scratch copy, its
size is estimated (rows × channels × correlations × 8 bytes). Under the
limit (2 GB by default) it is made for the view's fields, windows and
scans. Over it, the copy is narrowed to the view: first its time range,
then its antennas or baselines, then its correlations. If even that is
over, the view is refused with the estimate. The scratch folder is
settable.

**A1a built 2026-12-28** (zip `calibration-a1a_894229bb.zip`):
- `visplot(callib=...)`, or `gaintable=` with `applycal`'s `gainfield=`,
  `interp=`, `spwmap=`, `calwt=`. The Data drawer then offers
  "CORRECTED (ON THE FLY)", and `datacolumn="onthefly"` starts with it.
- `visplot/onthefly_reader.py`: `OnTheFlyReader` wraps the MSv2 reader.
  A call for that column is answered from a scratch MS; every other call
  is unchanged.
  - A scratch MS is used again for every view it covers.
  - It is made again when the MS or a table changes.
  - Flags drawn on it are pending flags of the user's MS, shown in every
    column.
- Remotely, the calibration is one of the worker object's arguments, so a
  new worker has it too. The scratch data are made on the kernel's
  computer.
- **Deviation from the agreed guards:** channels are never narrowed. A
  channel selection in `mstransform` renumbers the scratch MS's channels.
  So the order is time, antennas or baselines, then correlations.
- Preferences: `calibration.scratch_gb` (2.0) and `calibration.scratch_dir`.
  No control changes them yet. `calplot.flag_reach` is saved by calplot's
  Save my defaults.
- `MSv2Backend(data_column="CORRECTED_DATA")` now reads that column. It is
  needed when the gain-curve fallback leaves the result in CORRECTED_DATA.
  The Data drawer still offers one stored column per MSv2.
- **Exit met on the simulated MS** (`test_calibration_onthefly.py`, and
  `_remote.py` through a kernel's worker). Every compared raster equals
  CORRECTED_DATA after `applycal`, values and flagged samples:
  - one table and a chain (K, B, G);
  - the whole MS, a selection, and narrowed by the guard;
  - a selection by baselines;
  - all of a table's solutions for an antenna flagged.

  TW Hya with the pipeline's callib is still to be run.

**Division of labor** (agreed 2026-12-28; user page
`docs/source/applications/visplot_and_calplot.md`):
- calplot draws solutions and writes a table's FLAG column.
- visplot draws visibilities, writes the MS's flags, and holds the recipe:
  which tables, their order, interpolation and maps.
- The Calibration drawer edits the recipe and never plots solutions.
- One table per calplot tab, and one tab per file in a window group.
- The cal-table overlay on a visplot panel (7.1) stays read-only context.

**Finding, 2026-12-28: two places writing one table lose work.** calplot's
Write puts the whole FLAG column as that reader read it, with the pending
list applied. So a second reader that opened the table before the first
one's Write undoes the first one's flags. This was checked on a copy of
sim.G: reader A flags W04 and writes, then reader B flags W06 and writes.
W04 was unflagged again. A window group already avoids it, because Open…
does not open a file twice, but two `calplot()` calls or two notebook
cells do not.

**Fixed 2026-12-28** (zip `calplot-flag-sharing_24cd6185.zip`):
- `CalTableReader.check_store` looks at the table's files (sizes and
  modification times) whenever flags are counted, applied or written. If
  another window wrote the table, it takes the table's flags again and
  applies the pending list on top. Where both changed one solution, the
  last Write wins, and it is counted as a conflict.
- Commit backups are now version 2: they hold what was written as well as
  what it replaced. A restore puts back only values still as that write
  left them, and reports the rest as `skipped`.
- A window with pending flags leaves a marker beside the table
  (`calplot/sharing.py`): `<table>.cubevis_flagging_<host>-<pid>-<id>.json`.
  It is refreshed every 60 s and ignored after 180 s.
- calplot shows it in the notice at the first flag, the Flag drawer line,
  Describe pending flags and the Write message. Docs: `cp-flag-elsewhere`.
- visplot's MS commit writes only the cells its own operations change, so
  it already keeps other windows' writes (read in the code, not tested).
  It has no markers yet.

**UX touches 2026-12-30** (zip `ux1_affe945b.zip`), from walking the TW
Hya steps:
- The Baseline table lists only the baselines the Antenna ticks select
  (Either / Both ends), unticking ticked baselines it no longer lists;
  **Show all baselines** lists every one; the line under the table says
  "9 of 45 baselines are those with W04". `baseline_rows_for` (Python,
  for the first paint) and `NARROW_BASELINES_JS` (a CDSView IndexFilter).
  Darrell had ticked DV22, then DA42&DA45 from the full list, which
  overrode the antenna.
- A ⚙ under each panel (at the end of the cursor readout) opens its settings,
  as the toolbar's gear does: a short panel's toolbar (Over / Under) put
  the gear in the "⋯" menu. Bokeh 3 groups a toolbar's tools by kind
  (gestures before actions), so the gear cannot simply go first there.
- Colour bars folded to one line by default, scatter and raster alike
  (Darrell: so it is clear they exist): a `<details>` whose summary gives
  each bar's name, a swatch and its range; open or folded is kept per Div
  across new text (`window.__cvCbOpen`, `CB_REOPEN_JS`) and across the
  panel's two views. The colour bar box is as tall as its content.
- The View drawer marks the view chosen last (primary); it stays
  pressable.
- The Data drawer says averaging is each scatter panel's ⚙.
- Checked live: `devel/tools/visplot_headless/examples/ux_panels.py`
  (12 checks); `tests/manual/visplot/test_baseline_narrowing.py`.

**Stage T started 2026-12-30** (zip `calibration-t1_73cf9cef.zip`): checks on
real data from CASA guides, one interactive script per dataset.
- Agreed (Darrell, 2026-12-30): `twhya_calibrated.ms` is already
  calibrated (no pipeline Cal Library to replay), so the ALMA check is
  the guide's self-calibration; the whole calibration chain comes from
  the VLA 3C391 continuum tutorial (3.1 GB, Darrell downloading); a VLBA
  check (TL016B guide, FITS-IDI 3.8 GB plus the EOP file, made from
  scratch so tables and MS match) after these. Order: T, then J, then A3.
- `tests/manual/calibration/_interactive.py`: the shared command line
  and walker (moved out of `interactive.py`), and the numeric comparison:
  applycal on the MS itself with its flags saved before
  (`cubevis_before_applycal`) and after (`cubevis_after_applycal`) and
  put back, the reference rasters read with the after flags
  (`snapshot_reference`, an `.npz`), visplot's calibrated column compared
  with them (`compare`: same NaN pattern, amplitude within 1e-4
  relative, phase within 0.01°).
- `interactive_3c391.py`: the tutorial's steps (flags, antpos with the
  guide's printed offsets if the lookup fails, setjy, G0, K0, B0, G1 on
  both calibrators, fluxscale); its three applycal calls as one Cal
  Library (fluxscale1 a line per group of fields with its fldmap and
  tinterp; antpos, K0, B0 on fields 0~8); `--selfcal` adds the guide's
  first self-calibration on the split targets (non-interactive tclean).
  **Not yet run on the real data.**
- `interactive_twhya.py`: the guide's four rounds (phase inf, 170 s,
  30 s T, then amp+phase after phase_3), each round's MS split from the
  one before; non-interactive tclean (`--niter`). Run start to end on
  sim.ms standing in (`--field 0 --refant W02`): all four rounds agree.
- `test_interactive_compare.py` (CI `calibration`): the comparison and
  the TW Hya prepare on the simulated set.
- Found by the first real run (TW Hya, 2026-12-30): Darrell's xarray-ms
  keeps the MS's name `CORRECTED_DATA` where ours renames it to
  `VISIBILITY_CORRECTED`; `MSv2Backend._resolve_vis` now takes either
  (also visplot's calibrated copies when CASA writes CORRECTED_DATA).
- The second run: round 1 agreed on real data (345,600 samples flagged
  by their solutions, as applycal flags them); the process was then
  killed (macOS, likely memory) at round 2's comparison. Each round's
  comparison now runs in a Python of its own and reports its peak
  memory; `solution_flags` no longer copies the flagged rows' FLAG once
  per row (quadratic in the rows with flags); the per-sample view's
  baseline is the one with the most unflagged rows on the target
  (round 1's DV22 baseline was flagged throughout).
- Third run: all four rounds agree with applycal on the real data
  (8.6 million samples flagged by their solutions in round 2), each
  comparison peaking at 1.8 GB. The walk-through's first step looked
  wrong until averaged (one channel of one integration is noise for TW
  Hya); the steps now say to average and to use a DV22 baseline. Round
  1's corrections on DV22&DV23 are a few degrees.
- First 3C391 run (2026-12-31): every CASA step ran (gencal's lookup
  found no offsets, so the guide's were used; selfcal1 flagged 1–6 of
  40–46 solutions per interval at SNR < 3), then the reference read
  failed: xarray-ms warns (ImputedMetadataWarning, a UserWarning) about
  the empty STATE table, and gencal, when it finds no offsets, sets
  `warnings.simplefilter('error', UserWarning)` for the rest of the
  session (casatasks `task_gencal.py`). Two fixes (zip
  `calibration-t2_733e46f0.zip`): `MSv2Backend.open` opens inside
  `catch_warnings` with xarray-ms's UserWarnings shown, never raised
  (any CASA session that ran such a gencal before visplot hit this);
  the script's lookup runs in `catch_warnings`. Test
  `test_opens_after_gencal_made_warnings_errors`.
- Second 3C391 run: the reference read then failed with xarray-ms's
  PartitioningError: rows with the same TIME and baseline in one
  partition, so it has no single (time, baseline) grid; visplot's default
  schema (`DATA_DESC_ID`, `OBSERVATION_ID`) couldn't open the MS at all.
  A first fix added FIELD_ID; the third run showed the repeats are within
  one field (G0's log names 08:02:25 twice for field 0): most likely the
  10 s averaging, a bin straddling a scan change getting a row per scan,
  both at the bin's centre. Now `MSv2Backend`, when the caller left the
  schema to it, reads TIME, the antennas and FIELD_ID / SCAN_NUMBER /
  STATE_ID from the MS (`schema_that_grids`, only after the refusal; zip
  `calibration-t3_e11bfe34.zip`) and
  adds the fewest of those that make every row unique (logged at INFO);
  when none does, `GridError` says how many rows repeat and where the
  first is. Tests (CI `calibration`) on sim.ms with one time repeated:
  in a second field, in a second scan of the same field (opened and the
  whole comparison), and with nothing to tell the rows apart.
- Raised by Darrell (2026-12-31): calibration in visplot/calplot should
  catch these failures and report them in the GUI rather than as
  tracebacks and CASA's log, bearing in mind CASA and AstroVIPER/RADPS
  fail differently. Proposed: an error contract at the calibration-engine
  boundary (to settle with A3, which adds the second engine).
  Order agreed (Darrell left it to me, 2026-12-31): finish T (3C391,
  the TW Hya walk-through), then E1 (the page shows a one-line summary
  with the details folded, for opening an MS and calibration on the fly;
  CASA's log lines from a failed call kept in the details), then J, then
  A3 starting with the engine-neutral error contract.
  E1 also folds xarray-ms's warnings (the STATE/PROCESSOR imputation and
  IrregularBaselineGrid notes, ~100 per open of the 3C391 MS, one per
  partition) into one summary line per open, the rest at DEBUG.
- Fourth 3C391 run (2026-12-31): prepare completes. The 10 s MS and its
  calibrated copies open by SCAN_NUMBER, the split selfcal MS by
  FIELD_ID. The guide's calibration agrees with applycal (3C286 and
  J1822-0938 exactly; 3C391 C1 and C4 within 2.4e-07 in amplitude and
  3e-05 deg in phase; 3,825,664 samples flagged by their solutions); the
  first self-calibration agrees exactly (C1, C5; 1,131,136). Peak memory
  1.6 GB. casatools stays out of visplot's read path: `schema_that_grids`
  reads through arcae, as xarray-ms does; MSv2 only, so the move to
  xradio / MSv4 (issue #5) meets the same repeated rows there. An issue
  upstream (xarray-ms choosing the finer schema itself) offered, not yet
  filed.
- 3C391 walk-through, steps 1 and 2 (Darrell, 2026-12-31): the plots look
  right (J1331+3030 on ea01&ea21: the parallel hands' phase flat at 0
  after calibration; the cross hands keep their slope, as the guide does
  no polarization calibration). Two fixes (zip `ux3_49c14ab8.zip`):
  - the scatter panel's Average over time / channels offered Custom…
    with no box to type in: `_custom_window` now wraps them too (its
    *name* None: the column around them is wrapped for help), with the
    checks the statistic windows use, which `normalize_avg_time` /
    `normalize_avg_chan` accept. Tests in `test_custom_window.py`,
    including one on a built panel. Then (Darrell: the dropdown went back
    to Off with the box open, as if the choice had not taken): every
    Custom… dropdown stays on Custom… while its box is open, the box takes
    the focus, leaving it empty goes back to the last value, and Plot
    while Custom… is still shown keeps the panel's value (`_drop_custom`
    takes `"custom"` out of the Plot message). Checked live.
- 3C391 walk-through, steps 2-4 passed (Darrell, 2026-12-31), then paused
  (Darrell: useful but time consuming, and things look good; to be picked
  up later, at step 5):
  - step 2: with all four correlations the calibrated phases make an X
    (RR, LL flat at 0; RL, LR keep the cross-hand delay, no polarization
    calibration), easier to check than RR and LL alone (which, the axis
    fitted to them, show their few degrees of scatter);
  - step 3: OTF 7.5-7.7 Jy, falling slowly, edges not low; DATA the
    bandpass shape at about 0.15 (the correlator's units), not "near 1";
  - step 4: J1822-0938 at 2.15-2.45 Jy in every scan, about 2.3 (fluxscale
    2.296 Jy); DATA 0.01-0.08.
  Zip `t4_913eaef9.zip`: the step texts say so (step 2 all four
  correlations, step 3 RR and LL, DATA's level); step 1 (and TW Hya's
  round 1) opens one scatter panel (`layout="one", panels=[dict(kind=
  "scatter")]`), the values still set by hand (that setting by hand is
  what found most of the fixes, Darrell); step 7 switches it to Raster.
  The raster has not yet been exercised in a walk-through: step 7 (3C391)
  and the TW Hya flags steps do.
- Raised by Darrell: save the current configuration to a file that can be
  given when the GUI is created. `reproducing_call()` / "Describe this
  plot" already print the `visplot(...)` call. Agreed (2026-12-31) as V,
  next after this zip, before E1, J, A3 (built: see **V built** below):
  - Save view (View menu) writes those arguments as JSON (named after the
    MS, in the working directory unless a path is given; the page says
    where); `visplot(view=<file>, ...)` starts from it, explicit arguments
    win; what does not fit the MS opened says so, no traceback.
  - The gaps in the call closed first (Show flagged data, the scatter
    colour scales, ...), and a round-trip test: a view saved, a new
    plotter from it, the same call.
  - Revert in each gear panel (Darrell): the panel's controls back to what
    the last Plot used, Custom… values included; disabled when nothing
    changed; nothing re-read. Shares V's record of the last Plot.
  - Not a fixed +-180 deg phase axis (Darrell: not needed).
  - Not the zoom (agreed: only if users ask).
  - Added by Darrell: Open view in the page (to short-circuit walk-through
    steps, and to share a configuration), and writing views from a script
    (a pipeline's PNGs with their views, to explore the layout behind one).

**V built 2026-12-31** (zip `v_0e7617c4.zip`): saved views and Revert.
- The call (`plot_summary.reproducing_args`, the one source; the call text
  `call_text` from it) now carries the theme, `raster_cmap` /
  `scatter_cmap` when set by argument or preference (the page has no
  palette picker), `flag_show_flagged`, `flag_display`, `flag_color`,
  `flag_flagged_color`, `flag_reach` (as a mapping), each only when not the
  default; and per scatter panel two new `panels=` keys, `scatter_colorize`
  (the Plot message's colorize form) and `scatter_scaling` (scaling, alpha,
  gamma, vmin, vmax), one entry per layer, None "as built", trailing Nones
  dropped (`layer_settings`; applied before the panel's first draw,
  `_with_layer_scaling`, also in the grid's panel). The summary page's
  "not reproduced" is now the zoom and pending flags.
- `view_file.py`: `{"format": "cubevis-visplot-view", "version": 1,
  "cubevis", "written", "args"}`, `.view.json`; JSON so reading never runs
  code; data paths absolute; a later version read with a warning.
- `view=` (constructor, so the task layers, regenerated by
  `scripts/sync_layers`): the view's arguments, explicit ones on top. An
  argument is explicit when it differs from its default -- the generated
  layers pass every parameter (and CASA tasks can take globals), so "typed"
  cannot be seen; as CASA's inp. `panels` merge entry by entry, key by key;
  `grid_panel` key by key; a data set given replaces the view's; unknown
  arguments noted and dropped; on another data set the view's selection is
  left out, with a note, when the view does not fit it (its own data set:
  the error stands).
- `save_view(path)` (headless too); `viewfile=` (constructor and
  `__call__`): True beside the PNG (`<png stem>.view.json`) or a path. The
  Grid layout's view opens at page 1 (no start-page argument; not added).
- Page: View drawer "Saved views" (Save view..., Open view...), also in the
  View menu (which opens the drawer). Save writes what the last Plot drew
  (blank: named after the data set, in the working directory). Open view
  builds a plotter from the view in a new tab (as Open MS..., this tab's
  session: transport, kernel, prefs), because applying a view in place
  would mean setting every control: on another data set beside this tab;
  on this tab's data set (the view's, or "On this tab's data set") the new
  tab replaces this one -- this one's data close and its page parks, as
  one data set is open in one tab (pending flags) -- refused while it has
  pending flags; refused when another tab has that data set. Only where
  visplot owns its tab; a notebook uses `visplot(view=...)`.
- Revert beside "Changes apply when you press Plot", in each gear column:
  every control Plot reads (both panels and the Data drawer: one Plot
  applies all) back to the last Plot that drew (`_REVERT_JS`: a snapshot at
  page load and whenever Plot turns green; a Select's options too, for
  Custom…); enabled only while Plot is orange.
- The saved-views browser (Darrell, 2027-01-01: "a dropdown file
  selector for the views"): under Save view... and Open view..., as Open
  MS...'s, a folder line and a list of the folder's views and sub-folders,
  listed where the plotter runs (where views are written and read;
  `list_dir` learned kind `"view"`, plain files ending `.view.json`, only
  when asked for). Each view labelled with its data set, layout and when
  written (local time; `view_file.describe`). Opening a row lists the
  folder last saved to or opened from (else the working directory); Save
  fills the default name there (a path typed meanwhile is kept), keeps the
  file name when the folder changes, and says when a picked view will be
  replaced; a blank path now means the default name in that folder (not the
  working directory). Open: a click fills the path, a double click opens.
  `_VIEW_BROWSER_JS`, one per row (`window.__cvViewBrowser[key]`).
- Names end in `.view.json` (Darrell, 2027-01-02: a view saved as
  `step-2` was not listed; the browser lists by name, it does not open
  files). `view_file.with_suffix` adds it where a view is written (Save
  view..., `save_view()`, `viewfile=`): `step-2` and `step-2.json` become
  `step-2.view.json`. A name without a folder is saved in the folder the
  browser shows. Typing a name says `Saves as step-2.view.json`, or
  `Saving replaces ...` for a listed view. A file without the ending still
  opens by its path.
- Fix (2027-01-02): Light / Dark had moved into Saved views (it was placed
  two items from the end of the View drawer); now placed before Save my
  defaults..., after Time labels, found by that item.
- Tests: `test_saved_views.py` (CI suite `visplot-views`, 27); headless
  `examples/saved_views.py` and `examples/revert.py` (all checks ok); docs:
  `visplot_starting.md` "Saving and opening views", `capabilities/output.md`.
  - Calibration drawer cards ran past the 260 px drawer: Bokeh wraps a
    Div's text in an inline-block `.bk-clearfix`, which took the width of
    the longest name, so `div.bk-clearfix { display: block !important }`
    in the drawer's sheet; the card in narrow lines (name alone, cut
    short with its path as the tooltip; type, check and buttons; then one
    setting per line). `test_rows_fit_a_narrow_drawer`; the headless
    example checks nothing of a row passes the drawer's edge.

**A2 built 2026-12-29** (zip `calibration-a2_4c64ee35.zip`): calplot's
Write redraws visplot tabs of the same window group.
- `WindowGroup.notify(sender, event, **details)` (`window/open_tab.py`)
  tells the group's other open plotters through their `_group_event`.
- calplot's flag controller sends `"caltable_written"` (path, remote)
  from `_after_disk_change`, so after a Write and after a restore.
- visplot's `_group_event`: only when its *applied* calibration uses the
  table (path compared after normalizing; a kernel's path matches only a
  remote tab). It marks `_cal_changed` and pushes a message to the page
  (`ids["calib_push"]` on the calib pipe; `me.changed` in `DRAWER_JS`).
- The page: idle (no request in flight, Plot not orange) and showing the
  calibrated column, with no flag proposal open → it plots at once.
  Otherwise the notice says to press Plot, and Plot turns orange. With
  another column shown, the calibrated column is remade at its next Plot.
- The Plot handler, seeing `_cal_changed`: drops the calibrated copies
  (here, or `clear_scratch` in the worker), bumps the cache generation,
  redraws, and its notice starts "↻ Drawn again with sim.G as written in
  calplot."
- Agreed (Darrell, 2026-12-29): automatic redraw when possible.
- **Exit met on the simulated MS** (`test_calibration_group.py`, with a
  real CalPlotter and through a kernel): flagging W08 in the table and
  the controller telling the group makes visplot's next Plot draw W08's
  nine baselines flagged from a new copy. The page side was checked live
  with `devel/tools/visplot_headless/examples/calibration_group.py`
  (`serve.py`'s `GROUP_EVENT_FILE` standing in for the calplot tab):
  idle, the page plots by itself; with edits pending, a notice.
- `interactive.py` gains the A2 steps.

**Journal, stage J (agreed 2026-12-29, not built):** a small log of
actions, not a way to reproduce them.
- Kept per user (`~/.cubevis/journal/`, a preference to move it) and
  small, because NRAO `$HOME` is on NetApp with tight space: one short
  line per write (when, which application, which file, how many
  flags/solutions, the backup's path), no operation lists, rolled over
  at a size limit.
- It does not repeat what is already kept: visplot's JSON Lines export of
  pending flags, calplot's commit backups (v2, before and after values),
  the HISTORY rows calplot writes.
- A log to *reproduce* edits, if wanted later, belongs with the data (a
  sidecar beside the MS or table), not in `$HOME`.

**A1c built 2026-12-29** (zip `calibration-a1c_4942d076.zip`): data
flagged by their solutions, kept apart from the user's flags.
- `visplot/calibration_flags.py`: when a scratch MS is made,
  `solution_flags` reads the FLAG of its flagged rows and of the same
  rows of the user's MS (arcae; rows matched by time, antenna names and
  window by frequency, since the scratch copy may renumber). The
  difference is kept a row at a time, only where there is any
  (`SolutionFlags`; none costs nothing).
- The scratch MS's backend (`ScratchBackend` in `onthefly_reader.py`)
  gives them apart: `_disk_flag_mask` is the user's flags,
  `_solution_flag_mask` the solutions' only. Every other reader's
  `_solution_flag_mask` is None.
- Flag views (`XArrayReader._flag_mask`, `flag_engine.frame_keep_mask`,
  with a `__sol_flag` column in raw frames): `effective` and `disk`
  hide them; `flagged` (the Unflag target) leaves them out; new
  `calflag` draws only them; new `user` is the user's flags with pending
  ones, used by the flag engine to count a box. So an Unflag box cannot
  reach them, and a Flag box over them counts them (it flags them in the
  MS too). A commit writes only the user's deltas, as before.
- Show flagged data adds a `calflag` overlay in light blue (`#74c7ec`;
  peach is the proposal's), drawn only on panels showing the on-the-fly
  column (`overlay_applies`).
- The Calibration drawer's status counts them and says how to show them.
- **Exit met on the simulated MS** (`test_calibration_solution_flags.py`,
  and through a kernel in `_remote.py`): with every W08 solution of sim.G
  flagged, the 184,320 samples applycal flags are found; `effective`
  equals applycal; `calflag` draws exactly them; `flagged` none; an
  Unflag box over them changes nothing. Checked live with
  `devel/tools/visplot_headless/examples/solution_flags.py`.
- **Note:** in a raster whose cells hold many samples (mean of baselines),
  a cell is painted when any of its samples is flagged by its solution,
  as the grey flagged overlay does. A fraction-shaded overlay could come
  later if that hides too much.
- **Interactive check** (`tests/manual/calibration/interactive.py`): the
  manual steps of A1a, A1b and A1c in one walk through, with
  `--prepare` (a copy of the simulated set, plus `sim-w08.G`), results to
  a Markdown file, and `--check` (the MS untouched since prepare; its
  flags by baseline). Each stage adds its steps there.
- Removed dead lines left after `return` in `OnTheFlyReader._session_now`.

**A1b built 2026-12-29** (zip `calibration-a1b_aae53666.zip`): visplot's
**Calibration** drawer (`visplot/calibration_drawer.py`,
`visplot/calibration_recipe.py`), with the four decisions as recommended:
- **When changes apply:** the drawer edits a draft (`Recipe`), and Plot
  applies it (`_take_calibration`) and redraws the column.
- **Editing:** a row a table, with its type and a check (`describe`,
  run where the data are), time and freq interpolation, gainfield,
  spwmap, calwt, ▲ ▼ ✕. Add, by path or with a folder browser of
  calibration tables. Load / Save Cal Library, and Edit as text.
- **Scratch:** the size limit and folder apply at once, and visplot's
  Save my defaults keeps them (the `calibration` group).
- **Open in calplot:** ↗ on a row, through Open MS…'s path, so a table
  already open is not opened twice.

Other changes:
- The column is offered for every MSv2, with no calibration given.
  Choosing it with an empty list opens the drawer; plotting it with
  nothing to apply says so.
- `OnTheFlyReader` always wraps an MSv2 reader, its spec may be None,
  and it gains `set_spec`, `set_scratch` and `status`. The scratch
  session is made when first needed.
- The remote worker changes the calibration in place, with the MS kept
  open, and `RemoteObjectConnection.set_kwargs` keeps it for a restart.
- The reproducing call names what is applied as `callib=`.
- **Fix:** `OnTheFlyReader.close` now closes the MS it wraps. Without
  that, always wrapping kept a grid's preload reserved after close; the
  CI test `test_rows_held_count_in_the_frame_cache` caught it.
- **Exit met on the simulated MS** (`test_calibration_drawer.py`): K, B
  and G added in the drawer draw the same as `gaintable=`, and as
  `callib=` from the list saved; also through a kernel's worker. The
  page was checked live with
  `devel/tools/visplot_headless/examples/calibration_drawer.py`.

**A0 built 2026-12-26** (zip `calibration-a0_231df9a8.zip`):
- `cubevis/calibration` contains:
  - `ApplySpec` / `ApplyEntry`: Cal Library text in and out,
    `from_applycal`, `describe()`, `stamp()`;
  - `Selection`;
  - `CalibrationEngine` and `resolve_engine` (`"CASA"`, or a module
    `_calengine_NAME`);
  - `CasaCalibrationEngine`: `mstransform` with `docallib=True`,
    `datacolumn="corrected"`, `reindex=False`;
  - `LocalCalibrationSession`: a cache keyed on the MS, the Cal Library
    text, each table's newest file and the selection; it keeps 4 results.
- **Finding:** CASA 6.7.6 refuses a Cal Library line with no `spwmap`
  for some tables ("incorrect data type unknown used for field spwmap",
  seen with sim.K). The harness therefore writes every line with an
  `spwmap`, the identity over the MS's windows when none was given.
- **Exit met on the simulated MS:**
  - data and flags equal `applycal`'s row by row (maximum difference 0)
    for G, B, K, Fringe and T, on the whole MS and on a selection, and
    chained (K, B, G);
  - a solution flagged with calplot gives the same flags, and the cache
    remakes the data after the commit.

  TL016B (Darrell, 2026-12-26): 8 of 9 tables equal `applycal`. The
  gain curve `tl016b.gc` (EPowerCurve) failed: CASA's calibrater writes
  a keyword to the MS it reads ("Table::rwKeywordSet cannot be used: …
  is not writable"), and `mstransform` opens that MS read-only. The fix
  is a fallback, used when that message is logged: copy the selection
  out (DATA, own numbering), copy any MS subtable `mstransform` did not
  carry (`GAIN_CURVE`; CASA 6.7's `mstransform` already carries it), then
  `applycal` with the same callib on the copy, so the result is its
  CORRECTED_DATA (`CorrectedData.datacolumn`). It gives the same answers
  on sim, and `tl016b.gc` is to be re-run by Darrell.
- **Decided for A1** (Darrell, 2026-12-26):
  - a separate visplot drawer, "Calibration"; the Data drawer gains only
    "corrected (on the fly)";
  - "All receptors" stays off by default; `flag_reach` is to be saved by
    Save my defaults.

---

## 8. Needed to start C1a

- `caltables.tgz`: received 2026-12-15 (the nine TL016B tables). The
  simulated set still has to be rebuilt with `make_caltables.py` (needs
  casatools).
- `calplot` on GitHub is at `d5b4af00` (confirmed 2026-12-15).
- Darrell's answers to section 6.

---

## 9. Replacing plotbandpass (added 2026-12-16)

Darrell, 2026-12-16: replacing plotbandpass completely would be a good
outcome. The assessment, parameter by parameter, is
`plotbandpass_replacement.md` beside this file. In brief:

- **About 20 of its 49 parameters** need nothing beyond what C0 built and
  C1 plans; **7 more are small additions to C1**: solution-time grouping
  with a threshold (each SPW has its own time axis), selection by
  solution-time index, overlay by time and by time and antenna, dB,
  autoscaling on a channel range, and a per-panel y range for "both".
- **New stages P1 to P5**: P1 the reader (BPOLY, an optional MS beside
  the table, basebands: the cal table's `SPECTRAL_WINDOW` has no
  `BBC_NO`); P2 comparing tables (plan C3, moved forward); P3 bandpass
  diagnostics (derivative, outliers, platforming, a returned result);
  P4 atmosphere curves; P5 sequential file names, `showfdm`, and a
  `plotbandpass(...)` compatibility wrapper. Output is PNG only;
  `buildpdf` is not carried over (2026-12-16).
- **P4 is shared with visplot.** plotms has the same `showatm`,
  `showtsky` and `showimage` switches, so `cubevis/atmosphere/` (an
  engine protocol, CASA's `atmosphere` tool first) serves both, drawn on
  the overlay layer of section 7.1.
- **ALMA data are the prerequisite.** Every table at hand is VLBA; a
  plotbandpass replacement is judged on ALMA B and Tsys tables with their
  MS.

---

## Sources

- AIPS CookBook 6.3 (SNPLT, SPLOT, SNIFS, SNBLP, POSSM, BPLOT):
  https://www.aips.nrao.edu/CookHTML/CookBookse35.html
- AIPS CookBook 4.3.11 (EDITA) and 4.3.12 (SNPLT example):
  https://aips.nrao.edu/CookHTML/CookBookse23.html
- AIPS Memo 121 (EDITA, SNEDT, EDITR limited to one antenna or baseline):
  https://www.aips.nrao.edu/TEXT/PUBL/AIPSMEM121.PDF
- AIPS task list (SNRMS, SNIFS, SNPLT): https://www.aips.nrao.edu/CookHTML/CookBookse112.html
- plotcal (6.2): https://casadocs.readthedocs.io/en/v6.2.0/api/tt/casatasks.visualization.plotcal.html
- plotms cal-table axes and antenna selection:
  https://casadocs.readthedocs.io/en/stable/notebooks/data_examination.html
- plotms on parameterised tables, BPOLY/GSPLINE:
  https://casadocs.readthedocs.io/en/v4.7-v6.1/tasks540/plotms.xml.html
- plotbandpass: https://casadocs.readthedocs.io/en/latest/api/tt/casatasks.visualization.plotbandpass.html
- Miriad gpplt: https://astro.uni-bonn.de/~sysstw/lfa_html/miriad/gpplt.html
- ragavi-gains: https://ragavi.readthedocs.io/en/dev/gains.html
- LoSoTo operations (PLOT): https://revoltek.github.io/losoto/losoto.operations.html
- H5plot: https://tikk3r.github.io/lofar-h5plot/docs/plotting.html
- ALMA pipeline heuristics (combined gain plots per SPW): https://arxiv.org/pdf/2306.07420
- hifa_timegaincal (weblog plots): https://pipe-docs.readthedocs.io/en/latest/_autosummary/pipeline.hifa.cli.hifa_timegaincal.html
- plotms parameters (`plotindex`, `yaxislocation`, `callib`, `showatm`, `showtsky`, `showimage`):
  https://casadocs.readthedocs.io/en/v4.7-v6.1/tasks540/plotms.xml.html ;
  https://casadocs.readthedocs.io/en/v4.7-v6.1/tasks610/plotms.xml.html
- Cal Library (plotms and mstransform on the fly since CASA 4.5):
  https://casadocs.readthedocs.io/en/stable/_sources/notebooks/cal_library_syntax.ipynb.txt ;
  https://casadocs.readthedocs.io/en/stable/notebooks/synthesis_calibration.html
- applycal `calflag`: https://casadocs.readthedocs.io/en/v6.2.0/api/tt/casatasks.calibration.applycal.html
- George Moellenbrock, email "Re: CASA calibration tables as xarray", 2026-11-18 (CAS-8548, CAS-14723)
