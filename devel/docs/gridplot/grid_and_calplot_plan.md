# Iteration grids for `visplot` and a first `calplot`: plan

*Written 2026-11-10 against `casangi/cubevis` `main` at `a42cab5`; kept in
`devel/docs/gridplot`. G0 results: section 11. Builds on, and in one
place supersedes, `devel/notes/drs/visplot/visplot-grid-iteration-notes.md`
(July 2026, "the July notes" below).*

Confidence markers, as in `hrs_commissioning_workflow_survey.md`:

- **[doc]** from the documentation of the tool named (sources at the end).
- **[code]** read in this repository (or in `casangi/xradio`) at the commit
  named.
- **[recall]** general knowledge of CASA/AIPS practice, not re-checked in
  this session. Check before designing against the detail.

---

## 0. Short answer

1. **Grid plotting is a real, standard workflow, and calibration tables are
   its main use.** Every calibration plotter in the lineage (AIPS SNPLT,
   CASA plotcal, plotms, plotbandpass, difmap corplot) shows solutions one
   antenna per small plot, several per page, paged through the antennas.
   Visibility plotters do the same per baseline (AIPS VPLOT, difmap vplot,
   Miriad uvplt). "Channel maps" are the image-domain equivalent (a grid of
   cube planes). That is CARTA's job, not visplot's (section 1).
2. **Yes, `calplot`'s primary mode is the grid.** It is "iterate over
   antenna" with an optional overlay ("color by antenna/SPW/polarization")
   as the second idiom. Both are needed. The second already exists in
   visplot as color-by-axis.
3. **Build one shared grid component, with lightweight cells, used by both
   applications.** A cell is a plain Bokeh figure showing a `RenderedPanel`
   image produced by the existing headless panel path. One toolbar serves
   the whole grid. This **supersedes July decision 2** ("each cell is a full
   `VisibilityRaster`/`VisibilityScatter`"). Your "one set of tools for all
   grid plots" framing is the right one, and the code built since July
   (`RenderedPanel`, `png_export`'s M×N grid, `headless=True` panels) makes
   it cheap (section 3).
4. **Raster or scatter does not matter to the grid.** A cell is an RGBA image
   either way, so both come at no extra cost. visplot needs both (a grid of
   per-baseline waterfalls is the SPFLG problem solved). calplot needs
   mostly scatter.
5. **Flagging stays in the full panels at first.** A cell click opens that
   cell's configuration in Panel A ("drill down"). Box-flagging directly in
   cells is a later, separable step.
6. **Is it the next most important thing?** It is the most valuable *new
   capability*, but two things compete for the slot: HRS consolidation (GUI
   refactor, astronomer testing, due spring/summer 2027) and remote
   Scenario A (a network change hangs the GUI for 600 s). My recommendation
   is in section 5: take a small benchmark slice plus the shared component
   now, the visplot Grid layout before the GUI refactor, and calplot after.
   Your call.
7. **xradio has no calibration format to read yet.** The
   `calibration_set` schema is an unmerged draft branch that defines only a
   fringe-fit dataset. calplot should start on CASA cal tables behind a
   reader interface that an xradio backend can implement later
   (section 4.3).

---

## 1. How astronomers use grids of small plots

### 1.1 The pattern

Every tool below does the same thing. **One plot definition** (same axes,
same quantity) is repeated per value of an **iteration axis**, with **N per
page** and **next/previous page**. The cells are comparable because their
axes match. The point is to spot the one antenna, baseline or SPW that
looks different from its neighbours.

| Tool | Domain | Iterates over | Page control | Notes |
|---|---|---|---|---|
| plotms | MS and cal tables | `iteraxis` (scan, field, spw, baseline, antenna, time, corr) **[doc]/[recall]** | `gridrows`, `gridcols`; `exprange` exports one file per page **[doc]** | `xselfscale`/`yselfscale` give the iterated plots a common range; `xsharedaxis`/`ysharedaxis` draw one external axis per column/row **[doc]** |
| plotcal (removed in CASA 6.2) | cal tables | antenna, time, spw, field; several at once, fixed order **[doc]** | `subplot`, Next button **[doc]** | The canonical example in its docs is one bandpass per plot, six plots per page, iterating over antennas **[doc]** |
| plotbandpass | B and Tsys tables | antenna, spw, time | `subplot` rows×cols, default 2×2 **[doc]** | `overlay` = antenna/time/spw/baseband puts several in one frame in different colors **[doc]** |
| AIPS SNPLT | SN/CL tables | antenna | `NCOUNT` plots per page **[doc]** | The standard way to inspect gain solutions **[doc]** |
| AIPS VPLOT / POSSM | visibilities | baseline | `NPLOTS` per page **[doc]** | VPLOT: one baseline per plot, many per page, many pages **[doc]** |
| difmap vplot | visibilities | baselines of one telescope | `nplots` per page; `n`/`p` keys page **[doc]** | Groups baselines by telescope so a telescope-based problem shows up, then edits **[doc]** |
| difmap corplot | self-cal corrections | telescope (one per page) | keys | Flag/unflag corrections by clicking **[doc]** |
| Miriad uvplt | visibilities | baseline | `nxy` | One baseline per sub-plot by default **[doc]** |
| ragavi-gains | CASA gain tables (Bokeh + datashader) | (overlay; antenna selection) | — | Bokeh prior art: falls back to static images above ~30,000 points because interactive HTML becomes unresponsive **[doc]** |
| CARTA channel map | image cubes | channel | start channel; up to 100 panels **[doc]** | Image domain; raster only in 5.x **[doc]** |

The VLA pipeline weblog shows cal solutions as per-antenna plots. Its
published troubleshooting guide diagnoses pointing failures and phase jumps
from those gain-table plots **[doc]**. Pipeline users therefore already
expect this view.

### 1.2 What this means for cubevis

- **Calibration tables are where grids matter most.** A cal table is
  antenna-based, with tens of antennas, so "one antenna per cell" fits on
  one to three pages (VLA 27, VLBA 10, ALMA up to ~66; HRS size not yet
  known, per the survey). This is the
  default view in every tool above, not an option.
- **For visibilities, grids are one view among several.** visplot already
  covers the "image of everything" views (TVFLG/FTFLG, antenna matrix) that
  replace much per-baseline paging. A grid adds two things the HRS survey
  identified:
  (a) SPFLG's "look at a few short and a few long baselines before flagging
  generally" — a page of waterfalls rather than Prev/Next one at a time;
  (b) VPLOT/POSSM/EDITR-style per-baseline time series and spectra, grouped
  by antenna.
- **Channel maps are out of scope for visplot.** They belong to a future
  image viewer, if cubevis ever has one beyond iclean. CARTA has had them
  since 5.0. The shared component in section 3 would serve that case
  unchanged (a cell is an image).
- **Two comparison modes matter, and both should be in calplot from the
  start.** Grid (one cell per antenna, shared scales) shows the shape of
  each solution. Overlay (all antennas in one frame, colored) shows the
  outlier against the crowd. plotbandpass offers both for this reason.

### 1.3 Behaviours to carry over from plotms

These are the features users will look for first. All are cheap in the
design below:

- Common scale across cells by default (`selfscale`), with "each cell its
  own scale" as an option.
- External shared axes: tick labels only on the outer row/column, which
  saves a lot of space on a 4×4 page.
  *Decided 2026-11-11 (Darrell): with a common scale, the X axis is drawn
  across the **top** of the top row and the Y axis down the **left** of the
  first column -- not at the bottom as plotms does: the top row is always
  full (cells fill row by row), while a partly filled last page would put
  bottom axes in the middle of the grid; the axes then sit in one place on
  every page.  Each axis **name** appears **once** (centred over the top
  row, down the left column), which also leaves room for long names; tick
  numbers on every outer cell.  Cells are sized by their frame
  (`frame_width`/`frame_height`), so a cell with an axis has the same plot
  area as one without.  With a per-cell scale every cell has its own axes.
  The PNG export follows the same rule.*
- Export one PNG per page, for a page range (`exprange`). `png_export`
  already composites an M×N page with a shared colorbar and legend
  **[code]**.
- Iterating over the iteration axis *within* the current selection.
  Selecting antennas 1–5 gives five cells.

---

## 2. What we have now [code, `a42cab5`]

- **Two fully configurable panels** (`VisibilityPlotter.MAX_PANELS = 2`),
  each slot holding a raster and a scatter, with gear/Tabs configuration,
  swap, presets and per-panel arguments (`panels=[...]`).
- **A headless panel path.** `VisibilityPlot(headless=True)` builds no
  figure and no comm, and renders to a `RenderedPanel`: a
  `PanelSpec` plus a `(H, W) uint32` RGBA image, the same pixels the Bokeh
  `image_rgba` glyph shows. `plotfile=` uses it for every preset.
- **`png_export.export_png(panels, nrows, ncols, ...)`** composites an M×N
  grid. It already supports shared or per-cell colorbars, a figure-level
  legend when cells agree, blank-but-framed empty cells, and per-row/column
  sizes. Its docstring already names grid mode and "out_ant00.png …
  out_ant42.png" as the use case.
- **Iteration steppers**: Field / SPW / Antenna / Baseline Prev/Next
  (`iteration_step.py`, `antenna_baseline_select.py`). A grid page is
  "N consecutive steps shown at once".
- **Calibration placeholders**: `Axis.GAIN_AMPLITUDE`, `GAIN_PHASE`,
  `DELAY`, `TSYS`, `SNR`, `OPACITY` exist with `AxisType.CALIBRATION`. The
  reader raises `NotImplementedError("… requires a CalTableReader")`. The
  reduction context carries `list_caltables()` and
  `bandpass`/`gaincal`/`fluxscale`/`applycal` parameter classes, unused so
  far.
- **The July grid design** (decisions 2–8, never built) assumed each cell
  was a full interactive panel with its own comm registrations and flag
  tool, a 3×3 default and 6×6 cap, and cross-cell sync done by broadcasting
  range changes. Its sequencing rule (benchmark one panel first, then set
  the cap) still stands.

---

## 3. Design: one shared grid component

### 3.1 Change from the July notes

**Supersede July decision 2.** Grid cells are *not*
`VisibilityRaster`/`VisibilityScatter` instances. A cell is a lightweight
Bokeh figure holding one `image_rgba` glyph (plus overlays), fed a
`RenderedPanel` from a headless panel on the Python side.

Why the July reasoning no longer holds:

| July concern | Now |
|---|---|
| "Flagging needs live per-panel selection" | Flagging moves to drill-down (3.6): a click puts the cell into Panel A, which has the full tool set. Box-flag in cells stays possible later, because one shared tool can report which cell it was used in. |
| "Hover/probe would need reinventing per cell" | One probe handler for the grid. The message carries the cell index and Python asks that cell's headless panel. That is one comm registration, not N. |
| Cost of N×M live panels unknown | Lightweight cells cost a figure and an image each. No comm, flag tool or gear tab per cell, and no 2×N×M raster+scatter pre-build. The 6×6 cap becomes a legibility choice, not a resource limit. |
| One toolbar per cell | One merged toolbar for the grid (your requirement). Bokeh's grid layouts can merge per-figure tools into a single toolbar **[recall: `gridplot(merge_tools=True)`; check against Bokeh 3.10 and our custom tools]**. |

What survives from July: pagination (decision 3); uniform axes per grid by
default (4); pre-build the pool, render only the visible page (11);
`axes_override` reserved in the cell descriptor (8); crosshair-position
linking (7); Grid as a fourth Layout option (architecture piece 3).

### 3.2 Pieces

```
            ┌─────────────── shared (new: cubevis/toolbox/_grid/ or similar) ───────────────┐
 Python     │ GridSpec      : template PanelSpec + iterate_by + values + rows×cols + scaling │
            │ GridSource    : protocol  page(i) -> list[RenderedPanel]; probe(cell, x, y)     │
            │ GridController: paging, comm handlers (page, probe, rerender, export)          │
            │ export_png    : (moved from visplot) one file per page, exprange               │
            └───────────────────────────────────────────────────────────────────────────────┘
 Browser      GridView: rows×cols lightweight figures, one merged toolbar, page nav,
              shared ranges when selfscale, external axes, cell-click event
            ┌──────────── visplot ────────────┐     ┌──────────────── calplot ────────────────┐
            │ VisGridSource: headless          │     │ CalGridSource: headless cal panels       │
            │ VisibilityRaster/Scatter per cell│     │ over a CalTableReader (CASA; xradio later)│
            └──────────────────────────────────┘     └──────────────────────────────────────────┘
```

- **`GridSource` is the only thing each application provides.** visplot's
  source turns "template panel config + iteration value" into a selection
  and renders headlessly. calplot's does the same over a cal-table reader.
- **What moves out of `toolbox/visplot/`** so calplot can use it:
  `panel_spec.py`, `png_export.py`, `tick_format.py`, `palettes.py`,
  `colormap_scaling.py`, `panel_sizes.py`, and probably `raster_grid.py`
  and the scatter shading in `data/_scatter_render.py`. This is a mechanical
  move with re-exports left behind; it is the first refactor of the plan.

### 3.3 Ranges, zoom and the one toolbar

- **Common scale (default).** All cells of a kind share one `x_range` and one
  `y_range` object, so a pan or zoom in one cell moves them all with no
  sync code. This replaces July decision 6's broadcast. Each cell gets its
  own ranges when "each cell its own scale" is chosen.
- **Re-render on zoom.** A zoomed cell shows a stretched image until the end
  of the gesture. Then one `rerender(page, viewport)` message asks Python
  for the whole page at the new range. That is one request answered with N
  images, not N concurrent requests (this closes July's "burst of N
  queries" concern by construction).
- **Toolbar contents:** pan, box-zoom, reset, hover-probe, crosshair (shared
  `Span`s, July decision 7), save-page, a "drill down" tap tool, and later
  the flag tool.

### 3.4 Data path and performance

The risk is not the browser any more. It is rendering N headless panels per
page. Measured so far: headless export is 5–8 s per preset on 3c279, and
some VLBA presets are much slower (`hrs_visplot_plan.md` section 7).

- **G0 measures this before anything is built** (July's benchmark-first
  rule, now actually runnable): time a 3×3 and a 4×4 page of per-baseline
  waterfalls and per-antenna time series through the existing headless path.
- **Expected fix: read once, split by the iteration axis.** For visibilities,
  one frame read for the page's union selection is grouped by baseline or
  antenna, and the cells are rendered from the groups. The frame cache and
  averaged-points memo already work this way within a panel.
- **Cal tables are small** (antennas × solutions × channels × pols). calplot
  can read a whole table into memory and render cells from it. A page
  should be sub-second.

### 3.5 Export

- Page → `export_png(cells, nrows, ncols, colorbar="auto", legend="auto")`.
- Task argument `plotfile=` with `{page}`/`{value}` substitution and an
  `exprange` equivalent (`"all"` or a page range). This mirrors plotms
  users' scripts.
- The GUI's save-page toolbar button uses the same call. That also closes
  July's postponed "screenshot of the whole layout" item for grids.

### 3.6 Flagging

- **v1: drill-down.** Tapping a cell loads its configuration (template plus
  iteration value) into Panel A and switches Layout to One or Side. All
  existing flagging works there unchanged. This is how difmap vplot is used
  too: survey grouped plots, find the bad telescope, then edit it.
- **v2 (later, optional): flag in cells.** One shared box tool, whose message
  carries `(cell, box)`. Python turns it into a `FlagDelta` with the cell's
  iteration value added to the selection. "Flag reaches" applies as it
  does today. This needs no per-cell comm; it is a small extension of the
  existing flag message.
- **calplot flags solutions, not visibilities.** That is a write to the cal
  table's `FLAG` column **[recall]**, which is simpler than an MS commit, but
  it needs its own `commit`/backup in the reader. FlagDB's command list,
  undo and preview should be reused; the commit target differs.

### 3.7 Grid controls (visplot)

- Layout: One / Side / Over / **Grid**.
- Grid reveals: *Iterate by* (Antenna, Baseline, SPW, Field, Scan,
  Correlation; a compound such as "Antenna, then SPW": section 18), Rows,
  Cols, Scale (common / per cell), page nav, page "k of n".
- **The template is the Panel A configuration**, edited with the existing
  gear tab. No new configuration UI is needed. "Plot ▶" renders page 1.
  *Superseded 2026-11-12/13 (sections 14, 15): the grid has a panel of
  its own, "⚙ Grid panel" in the Grid section, started as a copy of
  Panel A; `grid_panel=` in scripts.*
- Presets: "Waterfalls by baseline", "Time series by baseline (grouped by
  antenna)", "Spectra by baseline".

---

## 4. `calplot`

### 4.1 Separate application, shared core

**Recommendation: `calplot` is its own application,** with `iclean` and
`visplot` in the same architecture: `cubevis.setup` kernels, remote
execution, `Showable`, a `casatasks`-style wrapper. It is not a
`caltable=` mode of visplot. Reasons:

- The selection model differs: antenna, not baseline; no data column, no
  UV range, no averaging at first; parameters depend on the cal type.
- The flag target differs (section 3.6).
- `visibility_plotter.py` is 10.6k lines. plotms's own docs admit that its
  caltable mode leaves irrelevant options visible in the GUI **[doc]**,
  which is the failure to avoid.
- Remote matters as much as for visplot: cal tables live next to the MS on
  the cluster.

Shared: the grid component, `PanelSpec`/`RenderedPanel`/export, the `Axis`
enum (calibration members already exist), palettes and tick formats, the
remote framework, FlagDB's command list.

### 4.2 Scope

| Cal type | Default grid | Y quantities | X |
|---|---|---|---|
| G / T (gain) | per antenna | amp, phase, SNR | time |
| B (bandpass) | per antenna (× SPW) | amp, phase, SNR | channel / frequency |
| K (delay) | per antenna, or one plot of delay vs antenna | delay | time / antenna |
| Fringe (VLBI fringe fit) | per antenna | phase, delay, rate, SNR | time |
| Tsys | per antenna (× SPW) | Tsys | frequency / time |
| Parameterised (antpos, opac, gaincurve) | one table | the stored parameters | antenna |

Plus: reference antenna named in titles; flagged solutions shown in a
different color or hidden; polarization overlay or ratio ("/" in plotms,
**[doc]**); overlay mode (color by antenna/SPW/pol, using the existing
color-by machinery); PARAMERR as error bars, which the scatter
renderer would need to learn.

**HRS relevance:** the survey lists SNPLT-style views (delay, rate, phase,
amplitude, Tsys per antenna vs time) as standard VLBI commissioning plots,
noted as out of scope "for later". Fringe and Tsys tables would be calplot's
first real users if HRS adopts it.

### 4.3 Reading cal tables

- **CASA cal tables (first backend).** A cal table is a CASA table
  **[doc]**. Its main table has, roughly, `TIME`, `FIELD_ID`,
  `SPECTRAL_WINDOW_ID`, `ANTENNA1`, `ANTENNA2` (reference antenna), `SCAN_NUMBER`,
  `CPARAM` or `FPARAM`, `PARAMERR`, `FLAG`, `SNR`, `WEIGHT`, and table
  keywords giving the type (`VisCal`, e.g. "G Jones", "B Jones") and
  parameter type **[recall: confirm column and keyword names on real tables
  before writing the reader]**. It can be read with python-casacore or
  casatools `table` into an xarray dataset shaped like xradio's draft
  (below), so the second backend is a swap.
- **xradio (second backend, later).** `casangi/xradio` `main` has no
  `calibration_set` package. Branch `545-calset-schema` (PR #578, last
  commit 2026-08-06) defines a schema with dims
  `(direction, time, antenna_name, frequency, receptor_label)`, but only one
  concrete dataset (`FringeJonesXds`: `CALPARAM_PHASE/DELAY/RATE`, errors,
  SNR). The baseline-based form is commented out as "obsolete … not ready to
  delete" **[code]**. No converter from CASA cal tables was found on that
  branch **[code]**. **Decision:** design calplot's internal dataset to
  follow that draft's dimension names, so an xradio reader is cheap when the
  schema lands. Do not wait for it.
- **MSv4 sub-datasets** (`system_calibration_xds`, `gain_curve_xds`,
  `phase_calibration_xds`) are not cal *solutions*. They are a natural
  later addition for Tsys **[doc]**. visplot's MSv4 backend does not read
  them today (no reference found at `a42cab5`) **[code]**. Note that xradio has open issues on
  `system_calibration_xds` frequency handling (#649, #685) **[doc]**.

---

## 5. Is this the next most important thing?

What is competing for the slot, from the handoffs:

| Item | Why it matters | Source |
|---|---|---|
| HRS consolidation: GUI refactor, then astronomer testing | The customer deadline is spring/summer 2027. The rule is that anything adding controls lands *before* the refactor. | `hrs_visplot_plan.md` section 8 |
| Remote Scenario A | A network change under a running session hangs the GUI for 600 s with no message. "More reliable than plotms" is a stated requirement. | `hrs_handoff_2026-11-04_sessions.md` |
| Leftover kernels, reattach, Session object | Robustness and ergonomics of the remote work | same |
| Grid (visplot) | SPFLG/VPLOT/EDITR-style survey views for commissioning. Not in CASR-385 as written. | this note |
| calplot | New capability. Covers the HRS survey's SNPLT item and replaces plotms's weakest mode. | this note |

**Recommendation.**

1. Do **Scenario A first** if HRS testing will use remote kernels on
   laptops. It is a hang with no message, the kind of failure that makes
   testers stop trusting the tool. If testing is local or on-site, it can
   wait.
2. Then **G0–G2** (benchmark, shared component, visplot Grid layout) before
   the GUI refactor. Grid adds a Layout option and controls, so under the
   consolidation rule it has to land before the refactor or wait for the
   round after.
3. **calplot (C0–C2) after**, in parallel with astronomer testing. It does
   not touch visplot's GUI, so it does not disturb what is being tested.

If calplot has a near-term stakeholder (HRS fringe/Tsys tables, a pipeline
group), swap 2 and 3. calplot alone also proves the shared component, and
visplot's grid can follow. G0–G1 are needed either way.

---

## 6. Staged plan

Sizes as in the HRS plan: S under a day, M one to three days, L one to two
weeks of sessions. Each stage has an exit test you run in the browser.

| Stage | What | Size | Exit |
|---|---|---|---|
| **G0** | Benchmark: page of 9/16 headless cells (waterfall per baseline; time series per baseline; one cal-like scatter), read-per-cell vs read-once-and-split. Record in this note. **Done 2026-11-10: section 11** (synthetic data; the cal-like scatter waits for C0; retake on real data) | S | Numbers; decide whether "read once, split" is needed in G2 or later |
| **G1a** | Move `panel_spec`, `png_export`, `tick_format`, `palettes`, `colormap_scaling`, `panel_sizes` (and shading helpers as needed) to a shared module; re-export from old paths **Done 2026-11-10** (`devel/notes/drs/gridplot/gridplot_notes.md` section 1) | S–M | Test suite unchanged; `plotfile=` output byte-identical |
| **G1b** | `GridView` (Bokeh) + `GridController` + `GridSource` protocol; a synthetic source for tests; paging; common/per-cell scale; external axes; one probe; crosshair; save-page; tap event. **Built 2026-11-11: section 12** (remote waits for G2) | M–L | Demo notebook with a synthetic 4×4 source, both themes, local and remote |
| **G2** | visplot: Layout "Grid", Iterate by, Rows/Cols, template = Panel A; `VisGridSource`; drill-down tap; `plotfile` per page + range; three presets. **Built 2026-11-11: sections 13, 14** (rasters; presets are the panel presets in Grid; TW Hya / VLBA to test) | M–L | Per-baseline waterfall grid on TW Hya and the VLBA subset; drill-down then flag works; PNG pages match the GUI |
| **G3** | visplot: read-once-and-split (if G0 says so); compound iteration; `axes_override` hook only; scatter grids; "whole grid" color scope by default (kept at "this page" for now: section 16); the grid's own template panel (section 14). **The grid's own panel built 2026-11-13: section 15; read once, split: section 16; scatter grids: section 17; compound iteration and the `axes_override` hook: section 18. G3 done** | M | Page time inside the G0 target |
| **C0** | `CalTableReader` interface + CASA backend (G, B, K, Fringe, Tsys) into an xradio-draft-shaped dataset; tests on small generated tables. **The `casa-caltab` reader built 2026-11-15: section 19; the synthetic source and a table writer 2026-11-16: section 20; `commit_flags`: section 21; `CalTableReader`: section 22; the document and example: section 23.  C0 done 2026-11-16** | M | Round-trip of values and flags against casatools reads |
| **C1** | calplot app: selection (antenna, SPW, field, pol, time), grid per antenna, overlay mode, flagged solutions shown, refant in titles, PNG pages; remote kernels via the existing setup; cell badges, outlier outlines and sort by a statistic in the shared grid (9.4 items 7–8, moved from G2) | L | Gain, bandpass and fringe tables from a real VLA/VLBA reduction |
| **C2** | Solution flagging: box in drill-down panel, FlagDB list/undo, commit to `FLAG` with a backup copy | M | Flag, undo, commit, reopen in plotms and see the same flags |
| G4 / C3 (optional) | Flag-in-cell with the shared tool (3.6 v2) | M | — |
| C4 (when xradio merges) | xradio calset backend | S–M | Parity with the CASA backend on a converted table |
| M0a–M0c (2026-12-16, section 25) | Objects both applications use, moved out of visplot into `toolbox/window`: CSS/JS, prefs, help, Open in a new tab, steppers (M0a); rail, drawers, toolbar, status (M0b); and into `toolbox/flagging`: flag bar and FlagDB with a committer per application (M0c) | M–L | visplot unchanged in behavior; calplot's window (C1b) built on them; M0c before C2 |
| A0–A2 (2026-12-15, section 25) | Calibration applied on the fly: `cubevis/calibration` API, a CASA harness, visplot's "corrected (on the fly)", calplot → visplot | M–L | Harness output equals `applycal`; a flagged solution flags its data in visplot |
| P1–P5 (2026-12-16, section 25) | Replacing plotbandpass: reader (BPOLY, MS link, basebands), table comparison (was C3), diagnostics, atmosphere curves (shared with visplot), a compatibility wrapper; PNG output only | L | plotbandpass's plots, files and returned result reproduced on ALMA B and Tsys tables |

---

## 7. Decisions (Darrell, 2026-11-10)

1. **July decision 2 is superseded.** Cells are lightweight RGBA images,
   with one toolbar for the grid and drill-down for flagging.
2. **calplot is its own application** sharing a core with visplot.
3. **Order as recommended**: Scenario A, then G0–G2, then calplot.
4. **First cal types**: the set that spans the implementation (section 9.5).
   **The stakeholder is xradio/RADPS**, so reader independence is a hard
   requirement: the xradio calibration format does not exist yet.
5. **Shared module: `cubevis/toolbox/gridplot`.** It holds the grid
   component and the plot core moved out of visplot (G1a).

Follow-up questions and answers are in section 9.

## 8. Things not established in this session

- Bokeh 3.10 merged-toolbar behaviour with cubevis's custom tools (flag,
  gear, `EvHover`) in a grid layout. G1b's first task.
- Real headless page cost (G0).
- Exact CASA cal-table column and keyword set per type, especially Fringe
  and the parameterised types.
- Whether the CASA team plans its own cal-table plotter for the PlotMS
  replacement. CASA docs say only that MS view and PlotMS are being migrated
  to a new unified MS plotting utility **[doc]**. Worth asking.

## 9. Follow-up questions (2026-11-10)

### 9.1 Playback ("tapedeck") mode

**Yes. It belongs in the plan, and it is a view of the same `GridSource`,
not a separate feature.** A grid shows values *k…k+N−1* side by side.
Playback shows value *k* in one large cell and advances *k* on a timer.
Same template, same iteration axis, same `page(i)` call with a page size of
one, and the same toolbar. The CASA viewer's tapedeck animated cube
channels. Here the useful axes are different:

| Application | Play through | Looking for |
|---|---|---|
| visplot | scan, time chunk (a new "time window" iteration axis), SPW | RFI that comes and goes; a baseline that degrades through the run |
| visplot | baseline, antenna | "flip book" survey at a size where detail is visible |
| calplot | solution time (a bandpass or Tsys spectrum per solution interval) | bandpass evolution, Tsys spikes |
| calplot | antenna | the same comparison as the grid, one at a time and larger |

Design points:

- **Scale is locked during playback.** A common scale is required, or the
  color and Y range jump every frame and change becomes unreadable. Play
  uses the grid's common-scale limits, computed over the whole iteration
  range, not per frame.
- **Prefetch on the client.** Frames are small (a 600×400 cell is about
  1 MB RGBA, much less as PNG). The controller renders ahead by a few frames
  and the browser keeps a ring buffer, so the frame rate is set by a JS
  timer, not by round trips. This matters on remote kernels.
- **Controls**: play/pause, step ±1, loop, speed, a slider for the value,
  and "bounce" (forward then back). Space bar and arrow keys through
  `casalib.hotkeys`, scoped to the grid, as iclean does.
- **Grid + playback together.** Advancing the *page* on a timer is the
  same mechanism. It is useful for paging a 4×4 grid of waterfalls scan by
  scan.
- **Export**: one PNG per frame, through the same per-page export. An
  animated GIF/MP4 is a small step from there (matplotlib's animation
  writers) if anyone asks.
- **Staging**: add playback to G1b as a view mode. It needs no new
  Python-side machinery beyond prefetch, and it is a good early test of the
  component because it exercises paging hardest.

### 9.2 One toolbar for the whole grid: no pushback, with three conditions

It is the right decision. Three things must hold for it to work, and G1b
should prove them first:

1. **Every tool knows which cell it was used in.** Probe, tap/drill-down
   and (later) the flag box get the cell from the figure the event came
   from, and send `(cell, …)`. No tool may assume one figure.
2. **Bokeh merging must not break custom tools.** `gridplot(merge_tools=True)`
   merges tools of the same type across figures into one toolbar button
   **[recall]**. It is unverified for cubevis's `CustomAction`s and the
   flag tool. If merging misbehaves, the fallback is one toolbar of our own
   (`CustomAction`s that act on whichever cell is active, set on hover).
   That is still one toolbar from the user's side.
3. **The toolbar does not autohide.** `compact_toolbar` suits a panel.
   For a grid, the toolbar belongs outside the cells, always visible, with
   the page controls next to it.

One behaviour to settle in G1b: box-zoom with a **per-cell** scale zooms
only that cell; with a **common** scale it zooms all cells, because they
share ranges. That is the natural result of the design and matches what a
user would expect from each mode.

*Proved in the G1b prototype (2026-11-11, `devel/notes/drs/gridplot/gridplot_notes.md`
section 2): all three hold, with tools identical in every cell and the cell
taken from the event's origin; Bokeh's merge does work with cubevis's
`InfoTool` and `FlagTool` when their arguments are the same in every cell.*

### 9.3 Maximum rows and columns: yes, two limits

- **A legibility floor, not a fixed shape.** Rows and columns are refused
  if a cell's data area would fall below about 120×90 px at the current
  window size. On a typical laptop that allows about 6×6. On a large
  monitor it allows more.
- **A hard cap of 8×8 (64 cells) for the interactive grid.** Without a Bokeh
  server, every cell figure is built at construction time and shown or
  hidden. The cap is the pool size. 64 hidden lightweight figures should be
  cheap, but G1b measures construction time and page-switch time at 64
  before the number is fixed. For comparison, ALMA's 66 antennas fit in two
  pages of 6×6. CARTA caps its channel map at 100 panels **[doc]**.
- *Prototype (2026-11-11): the pool costs about 55 ms a cell at start, so
  it defaults to 6 x 6, with up to 8 x 8 as an argument; rows x cols change
  by re-assigning the grid's children (70-760 ms), never by hiding cells
  (8 s).*
- **No cap for headless export** beyond memory, as in plotms **[doc]**:
  a PNG page of 12×6 is reasonable on paper even if not on screen.

### 9.4 Features current tools lack (and users have needed)

From the tools' own documentation, gaps calplot and the grid can fill:

1. **Effective values of parameterised tables.** plotms only plots the
   stored parameters of delay, antpos, gaincurve and opacity tables, not the
   amplitudes and phases they produce at observed times and frequencies
   **[doc]**. calplot can evaluate them: show a K table as phase vs
   frequency, or a gain curve as gain vs elevation. Evaluation lives in the
   reader, so it works for any backend.
2. **Averaging on cal tables.** Unsupported in plotms for cal tables
   **[doc]**. Averaging over time or channels (vector or scalar) already
   exists in visplot's scatter path and can be reused.
3. **Comparing two tables.** plotbandpass overlays a second and third table
   **[doc]**. plotms has no equivalent. calplot can overlay *and* show the
   difference or ratio of two tables of the same type: self-cal round *n*
   against *n−1*, or one pipeline run against another. RADPS will produce
   many such iterations.
4. **VLBI tables.** CASA kept plotcal for some VLBI cases after plotms
   took over, and then removed plotcal in 6.2 **[doc]**. Fringe-fit tables
   (phase, delay, rate) are a gap. They are also xradio's only concrete
   calibration schema so far.
5. **Interactivity at volume.** ragavi falls back to static images above
   about 30,000 points **[doc]**. datashader-shaded cells do not have that
   limit.
6. **A GUI that only shows what applies.** plotms leaves options that are
   irrelevant to cal tables visible in its GUI **[doc]**. A separate app
   avoids this.

New ideas of mine, which none of the tools surveyed offers. They are cheap
because every cell already has its data on the Python side:

7. **Order cells by a statistic.** "Worst first": sort the iteration values
   by phase RMS, flag fraction, SNR or Z-Score instead of by antenna number,
   so page 1 shows the problems. One metric per cell plus a sort key.
8. **Cell badges and outlier outlines.** A small per-cell number (rms, %
   flagged, median SNR) in the corner, and a colored outline on cells
   whose value is far from the median of the page. It is the small-
   multiples version of the TVFLG/LISTR "find the bad antenna" matrix.
9. **Links between calplot and visplot.** From a solution, open visplot on
   the visibilities it was solved from (same antenna, time interval, SPW,
   field). Flagged solutions could be offered as visibility flags (what
   `applycal` does with flagged solutions **[recall]**) and previewed in
   visplot before writing.

Proposed placement: 7 and 8 with G2 (and in calplot C1); 1 and 4 in C0/C1;
3 as C3; 2 and 9 later.

### 9.5 First calibration types, chosen to span the implementation

| Type | What it exercises |
|---|---|
| **G** (complex gain) | complex parameters; time axis; per-antenna grid; reference antenna |
| **B** (bandpass) | complex parameters; frequency axis; × SPW iteration; solution-time playback |
| **Fringe** (phase, delay, rate) | several float parameters per solution; matches xradio's `FringeJonesXds`, the only concrete schema to test against |
| **K** (delay) | float, parameterised; effective-value evaluation (9.4 item 1) |
| **Tsys** | float; time *and* frequency; later a second source (MSv4 `system_calibration_xds`) for the same view |

Between them these cover complex/float parameters, time and frequency axes,
single- and multi-parameter solutions, parameterised evaluation, and two
sources for the same quantity. Polarization (D-terms, X-Y phase) and
baseline-based tables come later.

### 9.6 Reader independence (xradio/RADPS)

The reader interface is the contract, and nothing above it sees a backend:

- `CalTableReader` (abstract): `open(path)`, `info()` (type, parameters,
  units, reference antenna, antennas, SPWs, fields, times),
  `read(selection) -> xarray.Dataset`, `evaluate(selection, at=...)` for
  parameterised types, and `flags`/`commit_flags`/`backup`.
- **The internal dataset follows the xradio draft's names**:
  dims `(time, antenna_name, frequency, receptor_label)`, data variables
  `CALPARAM_*`, `CALERROR_*`, `SNR`, `FLAG`, and attrs `type`,
  `reference_antenna`. Each backend converts to that. When the schema
  merges, an xradio backend is mostly a rename-free open.
- **Backends**: `casa_caltable` first (C0); `xradio_calset` when the schema
  lands (C4); a **synthetic** backend from day one, built on the draft
  schema, for tests and for exercising cases no real table gives us yet.
- **Detection** goes in `data_format.py` beside MS/PS detection, which
  already reads a CASA table's `table.info` `Type =` line **[code]**
  (cal tables carry their own type there **[recall]**).
- **Remote**: the reader runs in the kernel, like visplot's backends, so
  calplot inherits the remote framework without changes to the reader.
- Because the format is unsettled, keep a short "schema assumptions" list
  in the calplot notes and check it against PR #578 at each stage.

### 9.7 Channel maps

Agreed and recorded: no image-domain grids unless a cubevis application
needs one for its own workflow, as iclean does. The grid component would
support it unchanged if that ever happens.

### 9.8 Plan changes from this section

- G1a: the shared module is `cubevis/toolbox/gridplot`.
- G1b: adds the playback view and client prefetch; first proves the three
  toolbar conditions (9.2); measures a 64-cell pool (9.3).
- G2: adds the legibility floor and the 8×8 cap; cell badges, outliers and
  sort-by-statistic (9.4 items 7–8).  *Moved to C1 (2026-11-17): not
  built in G2 or G3; they go into the shared `GridView` when calplot
  needs them, and visplot gets them then (calplot handoff, "Next: C1",
  item 9).*
- C0: abstract `CalTableReader`, CASA and synthetic backends, the xradio
  draft's dataset names; G, B, Fringe, K, Tsys; effective values for K.
- C3 (new): two-table overlay, difference and ratio.

## 10. Reading CASA cal tables with arcae, as an xarray backend (2026-11-10)

Darrell's suggestion: read CASA cal tables with `arcae`, and make the
reader an xarray backend (working name `xarray-casa-caltab`), the cal-table
analogue of xarray-ms. It sits alongside the arcae-based xarray store for
CASA images that the iclean imaging layer already plans
(`iclean_imaging_layer_design.md` section 2.3).

### 10.1 Why this fits [code]

- **No new dependency.** `cubevis[visplot]` already requires xarray-ms,
  which requires `arcae>=0.5.4,<0.6.0` (`pyproject.toml`). visplot's
  MSv2 backend is arcae-only, and calplot can be too: no casatools in the
  kernel.
- **Flag commits are already solved.** `flag_commit.commit_msv2_arcae`
  writes the exact final flag state with arcae, after saving the old values
  and reading them back to verify. It replaced `flagdata` on 2026-09-30
  because `flagdata` writes were inexact. A cal table's `FLAG` column is
  the same problem, smaller.
- **arcae's API covers what a cal table needs** (arcae 0.5.8, 2026-10-20):
  `getcol`/`putcol` with numpy-style indexing, `getkeywords` and
  `getcolkeywords` (the cal type and parameter type are table keywords
  **[recall]**), `tabledesc`, `getcoldesc`, `nrow`, and subtables opened by
  path. Writes need `ninstances=1`. Reads can use several instances.
- **Reader independence becomes structural.** If the CASA reader is an
  xarray backend producing xradio-draft-shaped datasets, then *every*
  backend's contract is "open → `xarray.DataTree` in that shape". calplot
  above the reader never sees casacore. A future xradio calset is an
  `xr.open_datatree(...)` on Zarr, so most of C4 disappears.
- **It is useful outside cubevis.** RADPS needs a CASA → calset path, and
  the xradio branch has no converter **[code]**. An xarray backend gives
  that almost for free (`open_datatree(...).to_zarr(...)`). It is the
  natural thing to offer the xradio team, the way xarray-ms serves MSv2.

### 10.2 Shape

*As built (2026-11-15, section 19): the dims also have the draft's leading
`direction` (length 1); the source row is `SOURCE_ROW(time, antenna_name)`,
-1 where there is no solution; units are CASA's (delay in ns); a type the
backend does not know keeps its parameters as `CALPARAM` over a
`parameter` dim.*

```python
dt = xr.open_datatree("cal.G", engine="casa-caltab")   # entry point, like xarray-ms
dt["spw_0"]                                            # one node per SPW (frequency axis per SPW)
#  dims:   time, antenna_name, frequency, receptor_label   (xradio draft names)
#  vars:   CALPARAM_<name>, CALERROR_<name>, SNR, FLAG
#  coords: field_name(time), scan_name(time)
#  attrs:  type ("antenna_calibration"), caltype ("G", "B", "K", "Fringe", "Tsys"),
#          reference_antenna, source table path, schema assumptions version
```

- **Parameter splitting is the backend's job.** `CPARAM` becomes one complex
  `CALPARAM_GAIN`. A fringe table's packed `FPARAM` becomes
  `CALPARAM_PHASE`/`_DELAY`/`_RATE`, matching `FringeJonesXds`. The
  packing layout per type is **[recall]** and is C0's first check against
  real tables.
- **Each value's source row** is kept as a hidden integer variable, so a
  flag commit can map `(time, antenna, spw)` back to table rows without
  searching again.
- **Lazy only where it pays.** Most tables fit in memory, so the backend
  reads eagerly by default. It also provides a lazy `BackendArray` for
  large B and Tsys tables (many channels × antennas × solutions).
- **Read-only, like all xarray backends.** Writing is a separate
  `commit_flags(path, deltas)` beside it, reusing `commit_msv2_arcae`'s
  backup and verify steps.

### 10.3 Where it lives

Follow the `cubevis.imaging` rule: no Bokeh and no CASA at import, so a
remote worker, RADPS or a test can use it without the GUI.

```
cubevis/xarray/                  arcae-based xarray backends (no Bokeh, no casatools)
    _arcae_util.py               table.info type, keyword JSON, subtable open (shared)
    caltab/                      engine "casa-caltab": backend, per-type parameter maps, commit_flags
    (casaimage/ later)           engine "casa-image": the store iclean's ImageStore section plans
cubevis/toolbox/gridplot/        the shared grid component
cubevis/toolbox/calplot/         the application
```

The entry point is registered under `[project.entry-points."xarray.backends"]`
in `pyproject.toml`. It stays inside cubevis until the schema and the
backend settle. Splitting it into its own package (`xarray-casa-caltab`)
is then a move, not a rewrite. When to split is a question for the
xradio/RADPS team: they may prefer it inside xradio as their converter.

The existing `cubevis/data/casaimage/` (image utilities from 2023–24) is
unrelated. The new name avoids confusion with it.

### 10.4 Plan changes

- **C0 becomes:** the `casa-caltab` xarray backend on arcae (G, B, Fringe,
  K, Tsys), the synthetic backend built on the same shape, `commit_flags`
  with backup and verify, and a parity test against casatools reads where
  casatools is available. The `CalTableReader` of 9.6 shrinks to
  selection, effective-value evaluation, and the flag-commit hook over a
  `DataTree`.
- **C4 becomes:** open xradio calset Zarr with the same code path, once
  PR #578 merges, plus a converter check (`casa-caltab` → Zarr → reopen →
  identical).
- **New, optional, later:** the `casa-image` backend for iclean's
  `ImageStore`, sharing `_arcae_util.py`. It is not part of this plan's
  stages, but building `caltab` first leaves the pattern in place.

### 10.5 To verify in C0

*Checked 2026-11-15 on tables CASA 6.7.6 solved from a simulated MS
(`devel/tools/calplot/make_caltables.py`; notes
`devel/notes/drs/gridplot/gridplot_notes.md` section 14).  The type is
`table.info` `subType` and the `VisCal` keyword.  Fringe `FPARAM` is
(8, nchan): phase, delay, rate and dispersive delay for each of two pols.
arcae reads every column and keyword.  The first bullet is answered for
synthetic tables; a real VLBA fringe-fit and ALMA Tsys are still worth
checking.*

*Real tables 2026-11-15: TL016B, calibrated as in the CASA VLBA guide
(`devel/tools/calplot/tl016b_caltables.py`; notes section 14).  Nine
tables: Accor, Tsys, EPowerCurve (gain curve), two Fringe, B, K, and G
(phase and amplitude).  The fringe packing is confirmed.  arcae returns
FLAG as `uint8`.  The meaning of EPowerCurve's 16 values is still to be
checked.  An ALMA Tsys spectrum is still not covered.*

- Cal-table keyword names and the `FPARAM`/`CPARAM` packing per type, on
  real VLA, VLBA and ALMA tables.
- How arcae returns complex and variably shaped columns (its README: complex
  is a nested pair of floats; `getcol` reinterprets to numpy
  transparently) and `TpRecord` keywords, which arcae does not handle yet.
- Lock behaviour when calplot holds a table open while CASA writes a new
  version of it (RADPS iteration): `lockoptions`.

## 11. G0 results: what a page costs today (2026-11-10, base `089df90`)

`devel/tools/gridplot_bench/bench_g0.py`.  One headless `VisibilityPlotter`
holds the open data, as a `GridSource` will; each cell is the same panel
re-selected to one baseline and rendered to a `RenderedPanel`; the page is
composited with `export_png`.  **Data**: a synthetic MSv2 from the quick
tests' generator at VLBA size (10 antennas, 45 baselines, 1 SPW of 64
channels, 600 times, 2 correlations; `--make`).  **Machine**: the cloud
sandbox, 2 cores, 8 GB.  Not real data: the numbers that decide G2 should
be retaken on TW Hya and the VLBA TL016B subset (`--ms`).

| View | Page | All four panels re-rendered (today's `plotfile=` path) | Shown panel only | Page's baselines in one render | Compose (PNG) |
|---|---|---|---|---|---|
| Waterfall (Time × Channel raster) | 3×3 | 15.1 s (1.7 s/cell) | **2.1 s** (0.23 s/cell) | 0.24 s | 0.8 s |
| | 4×4 | 30.4 s | **3.6 s** (0.22 s/cell) | 0.22 s | 1.0 s |
| Time series (Amplitude vs Time scatter) | 3×3 | 26.4 s (3.0 s/cell) | **15.3 s** (1.8 s/cell) | 1.4 s | 0.5 s |
| | 4×4 | 44.7 s | **27.9 s** (1.7 s/cell) | 1.8 s | 1.0 s |

A second pass over the same page costs the same as the first: the cost is
per query, not the data read.

**Findings**

1. **Re-selecting re-rendered all four panel objects** (both kinds in both
   slots, shown or not): in the waterfall run, 5.0 s of 7.2 s went to
   hidden scatters.  Fixed in this slice for headless export:
   `_apply_selection_overrides(..., panels=)` re-queries only what the file
   shows and marks the rest stale; `_export_png` brings a stale panel up to
   date when a later call shows it (checked identical to a full refresh).
   Nine `plotfile=` calls of the waterfall preset (Side layout, two panels
   drawn): 23.3 s → 17.3 s.  A grid source must likewise re-render only
   its template panel.
2. **Raster grids are workable through today's path**: 0.22 s a cell,
   a 4×4 page in under 4 s plus a second to compose.  With playback's
   prefetch (9.1) that is usable for G2 as it is.
3. **Scatter grids are not**: 1.7 s a cell, 28 s for 4×4, while the same
   16 baselines in *one* render take 1.8 s.  The cost is the scatter
   pipeline per query (column query, binning, histogram equalisation), not
   the bytes.  **Read once, split by the iteration axis is required before
   scatter grids ship** -- G3's first item moves ahead of G2's scatter
   presets.  Rasters can ship first.
4. **Composing is not the bottleneck**: under a second for 16 cells,
   though it grows with the page's pixel size (4754×1513 px for a 4×4
   waterfall page).
5. **Not yet measured**: remote kernels (each cell a round trip, plus the
   images on the wire: about 1 MB RGBA a cell), and real data sizes.

**Plan changes**

- G2 ships raster grids (waterfall, Time × Baseline per antenna, antenna
  matrix) first; scatter grids wait for read-once-and-split.
- G3's "read once, split" is required, and first in G3.
- The grid source re-renders its template panel only: no hidden panels.

## 12. G1b built (2026-11-11, base `bdb2ec76`)

The grid view is built in `cubevis/toolbox/gridplot`: `GridSource` (the
protocol visplot and calplot implement) with a synthetic source,
`GridView` (pool of figures, one merged toolbar, paging with cache and
prefetch, common/per-cell scale, outer axes at common scale with each name
once, probe, crosshair, tap to drill, playback, Save PNG) and `GridApp`
(the view on its own page). `export_png` gains `axes="outer"`, so a saved
page follows the same axes rule; its default output is unchanged. A
browser check (13 items, raster and scatter) and a demo notebook come with
it. Details: `devel/notes/drs/gridplot/gridplot_notes.md` section 3.

Not yet exercised: a remote kernel. G2 does that with visplot's own data.

## 13. G2 built (2026-11-11, base `fe6c0b0d`)

visplot has a Grid layout: the panel shown first, once per baseline,
antenna, SPW, field, scan or correlation of the selection (`iterate_by`),
in the grid view of section 12 -- Plot in Grid draws page 1, a tap opens
the cell in One with the sidebar set to it, Grid again restores the grid's
selection; Export PNG writes the page; Light / Dark follows.  Raster
panels only (scatter after G3).  `plotfile=` writes pages
(`gridrows`, `gridcols`, `exprange` = current / all / page numbers), with
`png_export(axes="outer")`, which now sizes its margins from the tick
labels.  Local and remote (a kernel on this host) checked in the browser;
headless remote cells are pixel-identical to local.

Found on the way: Bokeh does not lay out a grid nested in visplot's plot
area (the grid has its own area), a hidden grid costs 1.4 s at page load
(attached on first use instead), and a cubevis message sent while the
websocket opens ends the session (the grid waits; the transport should be
fixed).  G1a's alias modules, never committed, are restored.  Details:
`devel/notes/drs/gridplot/gridplot_notes.md` section 4.

Open: one color scale for the grid, or per cell as now (notes section 4).
*Settled in section 14.*

## 14. G2 follow-ups (2026-11-11, base `fc3ea3b8`)

From Darrell's review of G2 (details: notes section 5):

- **The plots get the whole plot area.**  The grid's own control row is
  gone from visplot: Iterate by, Scale, Rows, Cols, Color, Pages/s and
  Loop are a Grid section at the top of the sidebar; paging and Play are
  in the toolbar; the cursor readout sits above the status bar.  The grid's
  configuration stays Panel A's tab (its Raster / Scatter switch included):
  one place to configure, no gear of the grid's own.  `GridView(embedded=True)`
  lets an application (calplot too) place the controls itself.
- **✱ on the iteration steppers** (Field, SPW, Antenna): back to all, and
  plot at once, as ◀ / ▶ do.  Other edits still stage until Plot.
- **Color scope** (*per cell*, *this page*, *whole grid*;
  `gridcolor=`).  Shared normalisation, not only a shared vmin/vmax: the
  cells color against one pooled sample of their values, so `eq_hist`
  shares one curve.  Default *this page*; *whole grid* is found in the
  background, a cell at a time, and becomes the default once G3 makes
  reading every cell cheap.
- **Frame cache budget** from the host: free memory decides, since remote
  hosts are usually compute nodes (up to 64 GiB with 48 GiB or more free;
  up to 16 GiB otherwise; 10 % under 12 GiB).

**Plan changes**: G3 adds "whole grid becomes the default color scope".
Next: G3 (read once and split; scatter grids).

**Later the same day (2026-11-12, Darrell agreed):**

- *The grid fits its cells.*  Rows x Cols is a page's most; when every
  cell fits on one page the grid shrinks to them (one cell is one plot the
  size of the grid; 4 are 2 x 2).  It stays in Grid.  Done.
- *The grid gets its own panel* (G3), superseding "Panel A's tab is the
  grid's configuration" above: a headless grid template with its own gear
  tab, started as a copy of Panel A; drill-down copies the cell into
  Panel A; the data selection stays shared.  Today, editing in Grid
  changes Panel A and every Plot in Grid re-renders it while hidden.

## 15. G3a built: the grid's own panel (2026-11-13, base `b694c8ad`)

What the grid repeats is a panel of its own: slot G, apart from Panels A
and B.  It is never drawn itself; its cells are drawn from it.  The details
were agreed on 2026-11-13:

- **`grid_panel=`**: one dict, with the keys of one `panels=` entry; a key
  left out takes Panel A's value.  `layout="grid"` can start with the grid
  and the panels each set up.  Without it the grid starts as a copy of
  Panel A, made the first time Grid is shown.
- **In the GUI**, "⚙ Grid panel" in the sidebar's Grid section: Panel A's
  gear-tab pickers, Raster / Scatter, and a color scaling applied at
  Plot (auto = the quantity's own).  Plot in Grid sends only it.  Panels A
  and B are drawn when shown again, for the grid's selection, so the
  hidden Panel A render on every Plot in Grid is gone.
- **A tapped cell** sets up the panel One shows as the grid's panel (axes,
  quantity, settings, color scaling) and plots it there.  Back to Grid
  does not restore Panel A.
- **Presets in Grid** set the grid's panel.  The reproducing call adds
  `grid_panel=dict(...)`.  `plotfile=` in Grid draws neither A nor B.
- **Scatter**: the switch is there.  Plot refuses Scatter until scatter
  grids come (G3 items 2 and 3).

Details: `devel/notes/drs/gridplot/gridplot_notes.md` section 7.  Next: G3
item 2, read once and split.

## 16. G3 item 2 built: read once, split (2026-11-13, base `732798c5`)

- **Read once.**  When the grid is configured, the reader holds the
  grid's rows in memory: the union's time rows and baselines, every
  channel and correlation.  Each cell's query carries the key it got back
  and is served from that copy, applying its own selection as it would
  to the data on disk.  Every other caller (panels, flagging, commits)
  reads as before.  The copy lives where the data are: in the worker,
  for a remote kernel.  It is held within the frame cache's budget;
  above that, the cells read one by one, as before.
- **Split.**  A scatter cell's samples are cut from the union's frames,
  which are read once.  Ready for scatter grids (item 3).
- **Same pixels.**  Every cell is identical whether drawn from memory or
  read alone.  This is checked across quantities, iteration axes,
  pending flags, autocorrelations and UV ranges, and through a remote
  kernel.
- **Numbers** (synthetic VLBA-sized MS, 45 baselines): page 1 of a 3×3
  waterfall grid in 2.0 s (was 3.5 s); all 45 cells 7.3 s (was 12.7 s);
  the whole grid's color range 4.3 s after page 1 (was 10.1 s).  A
  scatter cell is 0.25 s after the union's frames (was 0.79 s).
- **Not split**: raster cells.  They query from memory at ≈ 0.15 s;
  splitting them means redoing every raster reduction per cell.

The default color scope stays *this page* (2026-11-13): the whole
grid's range still takes seconds, tens of seconds on a large array.
Revisit with real-data timings.  Next: item 3, scatter grids.

## 17. G3 item 3 built: scatter grids (2026-11-13, base `eac9c066`)

- **Scatter cells.**  The grid's panel may be a scatter: set it to
  Scatter in the grid tab, pass `grid_panel=dict(kind="scatter", ...)`,
  or press Time series or Spectrum in Grid.  Each cell is a copy of that
  panel, with its layers, averaging and statistics, cut to its baseline,
  antenna, SPW, field, scan or correlation.  Cells share the X and Y
  range of the whole selection.  The probe and drill-down work as for
  rasters.
- **Density per cell.**  A scatter cell is shaded by its own counts.
  *This page* and *whole grid* apply to rasters only; a pooled count
  scale is left for later.
- **Read once, under a budget.**  Cells are cut from the union's frames.
  When averaging makes those frames larger than half the frame cache, the
  cut stops and the cells read their own rows from memory instead.
  Without that limit, the frames pushed each other out of the cache and
  were read again for every cell.
- **Numbers** (synthetic VLBA-sized MS, page of 9): Amplitude v Time
  2.4 s (was 4.5 s); time series 3.4 s (was 7.6 s); spectrum 3.3 s
  (was 7.6 s).  For the averaged grids, configuring takes about 6 s.
  Most of that is one averaged plot of the whole selection, which sets
  the shared range.
- **Same pixels.**  Each cell drawn from memory is identical to the cell
  read alone.  This holds across iteration axes, pending flags, and scan
  and channel averaging.

Details: `devel/notes/drs/gridplot/gridplot_notes.md` section 12.  G3 has
two items left: compound iteration and the `axes_override` hook.

## 18. G3 item 4 built: compound iteration, `axes_override` (2026-11-14, base `d5a14e6e`)

- **Compound iteration.**  `iterate_by="antenna,spw"`, or Iterate by
  Antenna *then* SPW in the GUI, makes a cell for each antenna and SPW:
  each antenna's SPWs in turn.  The inner axis's values come from the
  selection narrowed to each outer value, so a field's cells are its
  scans, and a SPW's baselines are those with rows in it.  A cell is
  titled "antenna · SPW", a tap selects both, and the status line and
  reproducing call name both axes.  The limit is two axes, not both
  Baseline and Antenna.  Raster and scatter grids alike.
- **`axes_override`, as a hook.**  `VisGridSource.set_axes_override`
  lets a cell draw other axes than the grid's panel (July decision 8).
  Such a cell keeps its own scale and color range, stays out of the
  common extent and zoom, and labels its axes on screen and in saved
  pages.  No GUI or task argument sets it yet; a per-cell editor can be
  built on it later.
- **Not done**: a page layout with one row per outer value, as plotms
  offers.  Cells fill row by row.

G3 is done.  What G3 measured on synthetic data is within the G0 target.
It should be retaken on TW Hya and the VLBA subset.  Details:
`devel/notes/drs/gridplot/gridplot_notes.md` section 13.  Next: C0, the
arcae `casa-caltab` xarray backend (sections 9.5, 9.6, 10).

## 19. C0, first slice built: the `casa-caltab` reader (2026-11-15, base `3ef11065`)

On branch `calplot`, started from `gridplot`.  Record:
`devel/notes/drs/calplot/calplot_notes.md` section 1.

- **Built**: `cubevis/xarray/` with `_arcae_util.py` and `caltab/`, and
  the `casa-caltab` entry point.  `xr.open_datatree(path)` gives one node
  per SPW; `engine=` is optional.  No Bokeh, no CASA.
- **Shape**: dims `direction, time, antenna_name, frequency,
  receptor_label`; variables `CALPARAM_<name>`, `CALERROR_<name>`, `SNR`,
  `FLAG`, `SOURCE_ROW` and `INTERVAL`; coords `field_name(time)` and
  `scan_name(time)`.
- **Types**: G, B and Accor give `CALPARAM_GAIN`; K gives `_DELAY` (ns);
  Tsys gives `_TSYS` (K); Fringe gives `_PHASE`, `_DELAY`, `_RATE` and
  `_DISP_DELAY`.  Any other type (EPowerCurve) is read as `CALPARAM` over
  a `parameter` dim.
- **Each SPW has its own `time`.**  A time and antenna with no row is NaN
  and flagged, with `SOURCE_ROW` -1.
- **The xradio draft is thinner than section 10 assumed** [code, xradio
  `f871ae3`]: one file, unchanged since 2026-08-06, defining only the
  fringe-fit dataset.  The names for G, B, K and Tsys, the node per SPW,
  `FLAG` and the units are this backend's choices.  They are all in
  `caltab/_schema.py`, and each tree lists them in `schema_deviations`.
- **`PolBasis` is `unknown`** in every table CASA 6.7 wrote, so the
  receptor labels are `pol_0`, `pol_1` unless the caller gives them.
- **Checked**: every value, flag, time and antenna of all 14 tables
  against casatools, exactly; the known answers of the simulated set; a
  table whose SPWs differ in channel count; to Zarr and back, identical
  (the CASA → calset path of 10.1).
- **Section 10.5**: the packing and keywords are settled for the types
  above.  Still open: an ALMA Tsys with channels, a one-receptor table,
  EPowerCurve's values, and locks while CASA rewrites a table.

Next: the synthetic backend, `commit_flags`, then the thin
`CalTableReader`.

## 20. C0, second slice built: the synthetic source and a table writer (2026-11-16, base `e5e11d15`)

Record: `devel/notes/drs/calplot/calplot_notes.md` section 2.

- **One builder.**  Every source fills in a cal table's rows
  (`RawCalTable`) and `build_tree` makes the tree, so every source's
  tree has the same shape.  The arcae reader now only reads the rows.
- **`synthetic_caltab(caltype, ...)`**: a tree from numbers, for G, T, B,
  K, Tsys, Fringe, Accor or an unknown type.  Its values follow a stated
  rule (`synthetic_value`).  It covers what no table at hand does: a
  Tsys with channels, one receptor, a reference antenna that changes,
  antennas with times of their own, 66 antennas.
- **`write_caltab(tree, path)`**: a CASA cal table from a tree, written
  with arcae alone.  It reads back as the same tree (11 synthetic cases,
  all 15 real tables), casatools reads it, and **`applycal` accepts it
  and corrects the data exactly as with the original table** (G, B and
  K on the simulated MS).  That is the calset → CASA direction of 10.1,
  which the plan did not have.  Its subtables hold names and
  frequencies only; positions and directions are zero.
- **The reader is now tested in CI**, on tables written there, with no
  CASA and no data.
- **`T Jones`** is a known type: one gain for both polarizations, with
  the receptor label `all`.  `make_caltables.py` solves one (`sim.T`).

- **The engine without the entry point** (later the same day, base
  `5016309a`; notes section 3).  Run from a checkout that is not
  installed, importing `cubevis.xarray.caltab` registers `casa-caltab`
  with xarray.  Installed, the import does nothing and does not import
  xarray.
- **C0 closes with a package for xradio's schema authors** (agreed
  2026-11-16): a short document of the choices made and the questions
  the draft leaves open, with an example that runs without CASA or data.

Next: `commit_flags`, then the thin `CalTableReader`.

## 21. C0, third slice built: `commit_flags` (2026-11-16, base `7f989ffb`)

Record: `devel/notes/drs/calplot/calplot_notes.md` section 4.

- **The tree is the request.**  Edit a tree's `FLAG`; `commit_flags(tree)`
  makes the table say the same.  `dry_run=True` only reports.
- **The steps of visplot's MSv2 commit** (section 10.1): check the table
  is the one the tree was read from, plan from a fresh read, back up the
  rows to be written in a side file, write, read back.  `restore_flags`
  undoes one commit; `list_flag_backups` finds them.
- **One flag per receptor**: a changed cell sets all of that receptor's
  parameters in the row, and an unchanged one is never written.
- **Reader independence** (9.6): the commit is done by a committer chosen
  by where the tree came from.  CASA's is the only one; a calset's
  registers beside it.
- **Checked**: only the changed cells differ, on each of the 15 real
  tables, by casatools; restore is exact; **`applycal` flags the data of a
  solution flagged here**.
- **For C2**: FlagDB's list, undo and preview edit the tree's `FLAG`, and
  this writes the result.  Section 3.6's "its own commit/backup in the
  reader" is this.

Next: the thin `CalTableReader`, then the document for xradio's schema
authors.

## 22. C0, fourth slice built: `CalTableReader` (2026-11-16, base `1d1dbbfd`)

Record: `devel/notes/drs/calplot/calplot_notes.md` section 5.

- **`cubevis/toolbox/calplot/reader.py`**: the first file of the
  application's package.  `CalTableReader.open(source)` takes a CASA cal
  table, a tree saved to Zarr, or a tree in hand.
- **It returns names and flat arrays, not the tree** (9.6): `info()` gives
  a `CalInfo`; `read(quantity, <selection>)` gives a `CalSamples` with one
  entry per solution.  **C1 is to be written against this class only**, so
  the tree's arrangement can follow xradio's without touching the
  application.
- **Selection** by antenna, window, field, scan, receptor, time, channel
  and frequency, by name or number.
- **A K table as the phase it applies** (9.4 item 1): `evaluate("phase")`.
  CASA references that phase to the table's own frequency, the middle of
  the band; checked against `applycal`.
- **Flags**: `set_flags(<selection>)` in memory, then section 21's commit.
- **Checked**: the same answers from a tree, a CASA table and a Zarr
  store; samples equal to casatools' values on real tables.
- **Changed below it**: the tree has `channel_width` along `frequency`.

Next: the document and example for xradio's schema authors, which closes
C0.  Then C1, the application.

## 23. C0 closed: the document and example (2026-11-16, base `d9a7690d`)

Record: `devel/notes/drs/calplot/calplot_notes.md` section 6.

- **`devel/docs/calplot/casa_caltab_xarray.md`**: the backend explained
  for the people working on CASA calibration and on xradio's schema, with
  what CASA's tables turned out to hold, the choices made where the draft
  is silent, questions and some suggestions.  It goes out with a short
  message of invitation.
- **`devel/tools/calplot/caltab_example.py`**: a tour that needs no CASA
  and no data; a test runs it.
- **The answers may change the schema** (the tree's arrangement, units,
  receptor labels).  That is an edit to `caltab/_schema.py`, and the
  application is behind `CalTableReader` (section 22).
- **Handoff**: `devel/notes/drs/calplot/calplot_handoff_2026-11-16.md`.

C0 is done.  Next: C1, the calplot application (section 4; stage table in
section 6).

## 24. xradio's PR 578 discussion and PR 690; the reader brought into line (2026-11-16, base `460f502e`)

Record: `devel/notes/drs/calplot/calplot_notes.md` section 7.

Sections 4.3, 10 and 19 describe xradio's draft from the branch's code,
which was all the sandbox could read.  The PR's discussion, read from a
saved page, has gone further (to 2026-11-09):

- **Each physical parameter is its own array with units** (delay, rate,
  Tsys): as built.
- **`receptor_label` is positional**, and `polarization_type(antenna_name,
  receptor_label)` says what a receptor is: **now built**.  The axis is no
  longer relabelled R, L.
- **Gains get a `parameter` axis** after the receptor (1 for a diagonal
  gain, 2 for a full Jones; polynomial coefficients along it): not in the
  branch's code yet, and not built here.
- **Not settled there**: how a set is arranged as a tree, flags and
  missing solutions.  The document asks.

Also followed now, from the branch's code and from PR 690's Conventions
page: **delays in seconds as float64** (this reverses section 19's
"CASA's units"); **`frequency` increasing**, with a window stored the
other way reversed and marked; `frequency`'s MSv4 attributes, with
`channel_width` there instead of section 22's coordinate; the draft's
`schema_version`, `type_version`, `creator` and `creation_date`.

**Still to do when the schema or the answers allow**: the `parameter`
axis on gains; the gain curve as receptor by polynomial coefficient;
units for the dispersive delay.  The application is behind
`CalTableReader`, so C1 does not wait for them.

## 25. C1 proposal, cross support with visplot, replacing plotbandpass (2026-12-15/16, base `d5b4af00`)

Records: `devel/notes/drs/calplot/calplot_c1_proposal.md` (survey of
cal-table plotters, George's answers of 2026-11-18, calplot's window,
slices C1a–C1e, decisions) and
`devel/notes/drs/calplot/plotbandpass_replacement.md` (plotbandpass,
parameter by parameter).

- **calplot looks like the refactored visplot**: the same rail and
  drawers, toolbar chips, keys and Open… in a new tab. It opens in Grid,
  one cell per antenna; a K table opens as one plot of delay against
  antenna. Grid cells stay images (a point-and-line rasterizer is added);
  single panels use native glyphs so solutions can be hovered and
  flagged.
- **George's answers** settle the dispersive delay's units (s⁻¹) and the
  EPowerCurve (two receptors × eight coefficients; plot the evaluated
  curve). CASA will store fringe-fit delays in s instead of ns
  (CAS-14723), so the reader must tell old tables from new.
- **Cross support with visplot** (proposal section 7):
  - *A cal-table layer* on visplot's time-series and spectrum panels: a
    line on a second y axis (an antenna's gain, or gᵢ·gⱼ\* for a
    baseline), read through `CalTableReader`. visplot needs a slot for an
    overlay layer on a panel. Planned with C1e.
  - *Calibration applied on the fly* (stages A0–A2): `cubevis/calibration`
    with an engine protocol, as `cubevis/imaging` has for gclean
    (`"CASA"` or a module `_calengine_NAME`). The CASA harness runs
    mstransform with the Cal Library on the view's selection into a
    scratch MS, so what is shown is what `applycal` writes. visplot gains
    a "corrected (on the fly)" column; a commit in calplot makes visplot
    redraw. The user's MS is never written, and flags that come from
    flagged solutions are shown but never committed.
- **Data access rule** (Darrell, 2026-12-16): calplot and visplot read
  data without casatools, as xarray-ms does: arcae stages it into xarray.
  CASA is used only inside an engine behind a protocol (the calibration
  harness, the atmosphere model), and what it produces is read back with
  arcae. casatools cannot give corrected data for a selection in memory,
  so the calibration harness writes a scratch MS that visplot's own
  reader opens.
- **Replacing plotbandpass** (agreed as the goal, 2026-12-16): about 20 of
  its 49 parameters are covered by C0 and C1, 7 more are small additions
  to C1, and stages P1–P5 do the rest. **P4, atmosphere curves, is shared
  with visplot**: plotms has the same `showatm`, `showtsky` and
  `showimage`, so `cubevis/atmosphere` (an engine protocol, CASA's
  `atmosphere` tool first) is drawn on the same overlay layer in both
  applications. Plan C3 (comparing tables) becomes P2.
  *2026-12-16*: plotbandpass's curves come from Pardo's ATM library
  (standard C++ only, no casacore, LGPL 2.1), which casatools wraps; not
  from `air_casawvr`/`bnmin1` (libAIR, for `wvrgcal`). AstroVIPER has no
  model: its `find_continuum` takes the transmission as an input.
  Measured: wet opacity is exactly proportional to PWV; ground
  temperature moves the curves most (up to 0.05 in transmission, 15 K in
  sky temperature for ±15 K). Recommended engine: ATM built unchanged as
  a small package of its own (bindings and wheels), shared with
  AstroVIPER; casatools' tool kept to check it
  (`plotbandpass_replacement.md` section 3.4.1). **ALMA B and Tsys
  tables with their MS are needed** before P1: every table at hand is
  VLBA.
- **Settled 2026-12-16** (proposal section 6): the first calplot is built
  on what is known now; #55 is taken as settled, and what calplot and
  visplot share is moved out of visplot into two cubevis subpackages both
  import, `toolbox/window` and `toolbox/flagging` (stages M0a–M0c,
  proposal section 10), before calplot's window. Order: C1a, M0a, M0b,
  C1b–C1e, M0c, C2. The atmosphere engine is ATM with a pybind11
  interface, kept to the calls plotbandpass makes.

## Sources

- plotms task reference (iteraxis, gridrows/gridcols, xselfscale,
  xsharedaxis, exprange, caltable support):
  https://casadocs.readthedocs.io/en/latest/api/tt/casaplotms.plotms.html ;
  https://casadocs.readthedocs.io/en/v4.7-v6.1/tasks540/plotms.xml.html
- plotcal (deprecated; iteration, subplot):
  https://casadocs.readthedocs.io/en/v6.2.0/api/tt/casatasks.visualization.plotcal.html
- plotbandpass (subplot, overlay):
  https://casadocs.readthedocs.io/en/latest/api/tt/casatasks.visualization.plotbandpass.html
- AIPS CookBook 6.3 (VPLOT) and 9.4 (POSSM NPLOTS):
  https://www.aips.nrao.edu/CookHTML/CookBookse35.html ;
  https://www.aips.nrao.edu/CookHTML/CookBookse58.html
- SNPLT usage (ATCA AIPS guide):
  https://www.atnf.csiro.au/computing/software/atca_aips/node41.html
- difmap vplot, corplot, editing help:
  https://ftp.eso.org/scisoft/scisoft4/sources/difmap/uvf_difmap/help/vplot.hlp ;
  https://ftp.eso.org/scisoft/scisoft4/sources/difmap/uvf_difmap/help/corplot.hlp ;
  https://ftp.eso.org/scisoft/scisoft4/sources/difmap/uvf_difmap/help/editing.hlp
- Miriad uvplt: https://astro.uni-bonn.de/~sysstw/lfa_html/miriad/node54.html
- ragavi-gains (Bokeh/datashader prior art):
  https://ragavi.readthedocs.io/en/dev/gains.html ; https://github.com/ratt-ru/ragavi
- VLA pipeline problems from gain-table plots:
  https://casaguides.nrao.edu/index.php/Pipeline:_Frequent_VLA_problems
- CARTA channel map view: https://carta.readthedocs.io/en/5.1/channel_map_control.html ;
  https://carta.readthedocs.io/en/dev/appendix_a_version_history.html
- CASA on the PlotMS/msview migration: https://casadocs.readthedocs.io/en/v6.7.3/notebooks/carta.html
- arcae (README, API, HISTORY at 0.5.8): https://github.com/ratt-ru/arcae
- xradio calibration schema draft: https://github.com/casangi/xradio/pull/578
  (branch `545-calset-schema`); MSv4 sub-datasets:
  https://xradio.readthedocs.io/en/stable/measurement_set/overview.html
