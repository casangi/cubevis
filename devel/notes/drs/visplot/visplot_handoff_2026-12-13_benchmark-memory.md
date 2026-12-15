# Handoff: benchmarking, memory and ngVLA-sized data (branch `55-second-ui-refactor`, 2026-12-13)

Successor to `visplot_handoff_2026-12-02_notebook-state.md`. This session
started from the HRS demo checklist (now at the top of
`visibility_plotter_implementation_plan.md`), built a benchmark of the live
GUI, made a synthetic ngVLA-shaped MS, reworked the frame cache's memory
rules and removed several costs that the benchmark exposed. Measurements
below are Darrell's 24 GB Apple-silicon Mac unless marked "sandbox".

## Where things stand

* **Branch `55-second-ui-refactor`**, pushed by Darrell through `5a861a1e`
  ("benchmark: 10 improvement cycles"), on top of the #55 UI refactor
  (`9bd126f0`). Everything from this session is in it; nothing pending.
  #55's own review is still pending.
* **No TypeScript changed.** The CustomJS strings touched are Python-side;
  no bundle rebuild needed. The task/shell layers were regenerated with
  `python -m scripts.sync_layers` (docstring change) and `--check` passes.
* **Tests**: new `test_raster_cache.py` (13, no MS needed) and new tests in
  `test_frame_cache.py` (floor, clamp, defaults). Compared before/after on
  a small synthetic MS: flag, flag-reach, frame-cache, scatter, two-level,
  preset and iteration files give the same results as before (their
  existing failures there need TW Hya). Not run against TW Hya here.

## Tools added

* **`tests/manual/visplot/run_bench.py`** -- like `run_suite.py`, for
  speed: `--init` writes `visplot-bench.toml` (git-ignored); cases name a
  data set, constructor args and actions (`plot`, `reload`, `preset:NAME`,
  `next:/prev:AXIS`, `zoom:F`, `wait:S`). Each case runs `repeat` times in a
  fresh `serve.py` + headless Chromium; an action is timed from the click
  or key until the page is quiet (busy off, no image change for
  `quiet_ms`). Records startup, load, server peak memory (`wait4`), memory
  after each action (`ps`; **understated on macOS**, which compresses idle
  pages -- trust the peak), the `visplot timing:` lines, the longest
  event-loop stall (#45) and a screenshot per action. `summary.txt`
  compares medians with the previous run. Pitfalls fixed on the way: a
  relative `outdir` broke the server's URL hand-off (now resolved against
  the setup file); `webbrowser.open` is replaced in the server so no real
  tab opens.
* **`tests/manual/visplot/make_ngvla_ms.py`** -- synthetic MSv2 with the
  ngVLA main array's 214 antennas (22 791 baselines; core / spiral arms /
  mid baselines, in outline, at the VLA site), calibrator/target scans,
  Earth-rotation uv tracks, a resolved source, phase drifts, bandpass,
  noise, flagged edge channels, one antenna flagged in one scan, unflagged
  RFI, a phase jump. `--size tiny|small|medium|large` (`--list`); written
  in pieces. `small` = 88 M samples, ~3x TW Hya's largest frame, 1.1 GB.
  `tl016b`/`tl018b` (VLBA, 45 baselines) are right for HRS, not for ngVLA.
* **`run_suite.py`** now records each file's peak memory.
* **Timing lines** in `serve.log` (all INFO, prefix `visplot timing:`):
  `read N scatter frame(s) vs X (...; MiB, rows) in T s`;
  `read raster Y x X (...) in T s` / `raster ... from the cache`;
  `Plot (or a preset or step) handled in T s: A raster ..; B scatter ..
  [frames, flag mask, flag copy, bin, reference]; other ..`;
  `Scatter redraw T s: <how it was served and why>` (resampled locally /
  same view as drawn / re-binned with the failing check and by how much).

## What changed, with the measurement that justified it

1. **Frame cache budget** (`reader.py`): with the memory floor on (a floor
   set and free memory measurable), **half of RAM, up to 48 GiB**, no
   start-up cap; without it, 40 %, at most half of what is free at
   start-up, up to 32 GiB. <12 GiB hosts: a tenth (read peaks ~4x a frame).
   Why: macOS reported 7.9 GiB "free", the old cap gave 4.0 GiB, and the
   two 2213 MiB frames evicted each other -- a 4x zoom took 9.4 s; with
   12 GiB, 3.2 s every repeat.
2. **Memory floor** (`_FrameCache.relieve`, `CUBEVIS_VISPLOT_MEMORY_FLOOR_MB`,
   default 15 % of RAM, >= 2 GiB, <= 25 %; `0` off): before a read and a
   put, below the floor the cache gives back LRU frames and keeps nothing
   new; one WARNING per episode. Free memory: Linux `MemAvailable`, psutil,
   else macOS `kern.memorystatus_level` (works on Darrell's Mac). It cannot
   catch a read's transient peak, nor memory panels hold outside the cache.
3. **A set budget is held to 85 % of RAM** with a warning; a value ending
   in `!` (environment variable only -- the task layer type-checks a
   number) is taken as given. Darrell's experience: past RAM, macOS froze
   everything but Finder once swap and the compressor filled.
4. **Raster result cache** (`XArrayReader.query_raster_cached`, via
   `LocalVisibilityReader.query_raster`, so remote workers too;
   `CUBEVIS_VISPLOT_RASTER_CACHE_MB`, default 256). Key: axes, quantity,
   correlation, `max_cells`, selection fingerprint (`baseline_combine`
   ignored when each cell is one baseline -- waterfall-all leaves it at
   "max"), `cache_generation`, `pending_version` (must equal the backend's
   installed version), `_cv_disk_epoch` (bumped by commit/restore, which
   clear it). Saved only ~1 s per return on the Mac (rasters read in ~1 s
   there; the sandbox overstated them). **Anything new that changes a
   raster must change one of these.**
5. **Size change during a Plot** (`VisibilityPlot._handle_rerender`,
   scatter only): a preset that switches layout resizes the figure while
   its Plot runs; the size-only redraw carries the previous view's ranges
   (vs CHANNEL for a vs UVDIST plot -- "x needs 17039x"). It is now drawn
   for the panel's current view; the redraw after the Plot's answer then
   matches the view just drawn and is answered from the last image
   (`_last_push`, cleared when flags/overlays go stale -- a bug the flag
   test `test_zoomed_redraw_after_flag_skips_full_extent_reference` caught).
6. **Local reference 3x** (`_REF_SCALE_LOCAL_DEFAULT`; remote stays 1.0
   because the reference travels on every render -- measured in
   September). The side-by-side scatter needed 1.31x what 2x held.
7. **Flag-view copy cheaper** (`_rows_without`): only kept columns, by
   position; when nothing is hidden, the cached columns are shared
   (`_columns_without`; rarely applies -- real data have flags).

Net, `ngvla_small.ms`: 4x zoom 9.4 -> 3.3 s; return to radplot after
waterfall-all 12.6-17 s -> ~8.7-9.4 s; redraws after a layout change
2 x 3.4 s -> 0.3 s + 0.

## Measurements (Mac, 3 repeats, medians; run 20261213-211229)

| Data | Slowest actions | Peak |
|---|---|---|
| VLBA subset (demo) | spectrum 7.1 s, phaserms-time 4.8 s, waterfall-all 3.2 s, uvcoverage 3.1 s; steps/Plot/zoom <= 2.3 s; startup 6 s | 5.6 GiB |
| TW Hya 3c279 | uvcoverage 3.8 s, waterfall-all 2.5 s; rest < 2 s | 2.8 GiB |
| ngVLA small (88 M samples) | antmatrix 19.5 s, phaserms-time 15.5 s, next:field 11.5 s, waterfall-all 11.0 s, uvcoverage 6.9 s, zoom 3.4 s; startup 17-23 s | 8.5-9.9 GiB |

Nothing on the demo data is a blocker.

## Open, in the order proposed (measure first -- see "Cautions")

1. **Flag-view copy, ~3.4 s per Plot on ngVLA small** (latest split:
   `flag copy 3.42` of `frames 3.83`; the mask itself is negligible). Much
   slower on the Mac than in the Linux sandbox (fresh multi-GB
   allocations). Options: keep the filtered frame per x axis within the
   cache budget (memory: a 2.2 GiB copy per frame), or bin with the keep
   mask instead of copying rows -- the real fix, but the hover grid,
   antenna summary and reference read those rows too. After the demo.
2. **Spectrum preset reads twice**: amplitude/real/imaginary in one read,
   phase in another (~0.7 s of 7.1 s on VLBA); phase can come from
   real/imaginary.
3. **Slow ngVLA presets** (antmatrix, phaserms-time, field switch): not
   yet broken down; first visits are dominated by reads and binning of
   88 M samples. Use the `handled in` breakdown before changing anything.
4. **Binning cost** (~2.5-3.5 s per pass over 88 M samples): binning only
   rows in the visible range, or parallel binning, would help zooms and
   every Plot. Largest piece of work.
5. **Memory a session holds** in panels, outside the cache (an 8 GB
   sandbox OOM-killed a tiny-ngVLA GUI session at ~4.4 GiB; on the Mac
   memory rises and falls with the view, no leak seen).
6. `medium` ngVLA (875 M samples) has not been run; it will not fit a
   24 GB Mac without the memory guard.

## Cautions (Darrell: "whack-a-mole if we optimize too aggressively in
one area")

* Two changes this session did nothing in practice because they acted on
  a guess (the "same view" shortcut before the stale-range cause was
  known; the no-copy path, defeated by flagged data), and the raster cache
  was justified by a sandbox estimate the Mac did not bear out. Read the
  timing lines on the target machine first, change one thing, rerun the
  **whole** benchmark (`python run_bench.py`) to catch regressions in
  other cases, not just the case being tuned.
* The sandbox (Linux, 8 GB) is not the Mac: memory copies and RSS behave
  differently. Use it to check that code works, not for numbers.

## Plan and docs touched

* `visibility_plotter_implementation_plan.md`: HRS demo readiness block
  (items for #48, #49, #50 done; #55 under review; benchmark item), X-4
  line naming `make_ngvla_ms.py` / `run_bench.py`.
* `docs/source/applications/visplot.rst`: cache budget, floor, raster
  cache. `visplot_flagging_maintenance.md`: budget, floor and raster-cache
  key. `tests/manual/visplot/README.md`: run_bench, make_ngvla_ms.

## Working conventions (Darrell)

Unchanged: investigate and confirm before changing code; complete files
in a zip with repo-root paths; Darrell tests, commits, pushes and rebuilds
bundles. Benchmark runs live under `tests/manual/visplot/visplot-bench-runs/`
on his machine; send `summary.txt` and the `visplot timing` greps.
