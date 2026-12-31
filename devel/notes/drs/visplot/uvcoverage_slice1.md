# uvcoverage, slice 1: U / V in wavelengths, flags, averaging, the preset

*2026-12-11/12, against `55-second-ui-refactor` at `2ec6530` (to become
the `uvcoverage` branch).  Background: `devel/docs/visplot/
visplot_hrs_capability_analysis.md` §3 (how AIPS, CASA, difmap and Miriad
draw uv coverage, and the proposal).  Agreed in chat before starting:
flagged samples are hidden by default, as everywhere else in visplot, and
the existing "Show flagged data" switch shows them.*

## 1. What the investigation found

Read before changing anything; three findings changed the plan.

1. **Flagged U / V were already hidden on the usual path.** The comment in
   `MSv2Backend._lazy_quantity` said U / V as Y are "deliberately NOT
   flag-masked" (coverage, not data quality), but that rule held only on
   the uncached path.  Nearly every scatter goes through the cached raw
   frames (`_query_columns_cached_raw`), where `frame_keep_mask` drops
   flagged rows whatever the Y axis is.  The two paths disagreed, and the
   "Show flagged data" overlay (flag view `flagged`) would have painted
   every uv point as flagged on the uncached path.
2. **Three bugs on the uv path:**
   * MSv4: U / V as scatter Y raised `NotImplementedError`
     (`_lazy_quantity` had no `ds` and no U / V branch) while the Y
     dropdown offered them.  MSv2 only.
   * MSv2: a scatter flag box with U / V as Y raised `ValueError`
     ("requires ds") on the MS path (`flag_engine._scatter_layer_masks`
     called `_lazy_quantity` without `ds`).  Only reached when the cached
     frames cannot answer (`force_ms`, an MS path filter).
   * (MSv4, the same flag-box call: `NotImplementedError`.)
   No Known Issues table was found in this branch's
   `visibility_plotter_implementation_plan.md`; recorded here instead.
3. **Scale.** U / V are broadcast to the visibility's shape: one row per
   time x baseline x channel x correlation.  For the full TL016B (10
   stations, ~2,700 integrations, 4 x 128 channels) that is ~62 M rows per
   correlation, so the scatter memory guard refuses the coverage of the
   whole observation, though only (time, baseline, window) positions are
   wanted.  Averaging (below) reduces what is *drawn*, not what is *read*:
   it works on the raw frames.  This is the general "average inside the
   reduction" item of `hrs_visplot_plan.md` §7, and the one thing standing
   between this slice and real VLBI sessions.  See §5.

## 2. What slice 1 does

| Change | Where |
|---|---|
| `Axis.U_LAMBDA`, `Axis.V_LAMBDA` (DERIVED, unit λ): u, v times each channel's frequency over c | `axes.py` |
| `UV_PLANE_AXES` = {U, V, U_LAMBDA, V_LAMBDA} | `axes.py` |
| `_uv_plane(ds, axis)` per backend (metres: time x baseline; λ: x frequency; MSv4 refuses single-dish) | `msv2_backend.py`, `msv4_backend.py` |
| U / V family as scatter X and Y, both backends; as Y masked by flags on every path | `_lazy_quantity`, `_lazy_x_axis` in both backends |
| MSv4 `_lazy_quantity(..., ds=None, stat=None)`; `ds` passed only for uv-plane axes (as `stat` only for the window statistics), so tests that replace the method with the four-argument signature keep working | `msv4_backend.py` |
| Scatter box on the MS path passes `ds` for uv-plane axes | `flag_engine._scatter_layer_masks` |
| Averaging: `averages()` includes the uv-plane axes; they take a plain mean of their own `y` (no Real / Imaginary frames, so no VISIBILITY read). With Average over channels = All: one point per baseline, integration and window at the mean frequency of the window's unflagged channels (difmap's one point per IF); a fully flagged window has no point; a box takes the samples behind the points | `data/_scatter_average.py`, `reader.averaged_view` |
| Title says "(mean: all channels)" when only uv positions are averaged (Vector / Scalar does not apply) | `_scatter_average.ScatterAverage.describe(plain=)`, `visibility_scatter` |
| λ axes take k / M / G prefixes (kλ, Mλ), never sub-unit ones | `gridplot/tick_format.si_prefix`, `si_scale` (`_prefixes_for`) |
| Dropdowns: "U (wavelengths)", "V (wavelengths)" on X and Y | `visibility_plotter._SCATTER_X_OPTIONS` / `_Y_OPTIONS` |
| Preset `uvcoverage`: raster Baseline x Time Amplitude, scatter V_LAMBDA vs U_LAMBDA, Side by Side. Button: scatter Average over time Off, over channels All (`_PRESET_SCATTER_AVG` -> `_PRESET_SETS`), every layer Categorical by Baseline (`_PRESET_COLORIZE`). `preset=` in the constructor: axes and averaging (where left at "off"); the coloring only from the button, as for Z-Score | `visibility_plotter.py` |
| View drawer group "Sampling: where the array measures" | `_VIEW_GROUPS` |
| Help: status-area text for the button; guide section `vp-preset-uvcoverage`; averaging section mentions U / V | `visibility_plotter._PRESET_BUTTONS`, `docs/source/applications/visplot_help.md` |
| Docstrings: `preset`, `scatter_x` / `scatter_y`; task layers regenerated (`python3 -m scripts.sync_layers`) | `visibility_plotter.py`, `cubevis/private/...` |
| Plan §4.3 axis lists corrected (no longer "unmasked by flags") | `devel/docs/visplot/visibility_plotter_implementation_plan.md` |

## 3. Decisions taken in this slice, to confirm

1. **U / V masked by flags everywhere** (as agreed): applies to every plot
   with U or V on Y, not only the preset.  A point averaged over channels
   is drawn while any of its channels is unflagged.
2. **The raster beside the coverage is vplot's** (Baseline x Time,
   Amplitude): which baselines have data when; a flag there takes the
   points off the coverage at the next Plot.  Alternatives: Ant x Ant, or
   the preset as one scatter panel (no current preset is single-panel;
   `_preset_js` assumes raster + scatter).
3. **Colored by Baseline from the button only.** The constructor has no
   coloring argument (Z-Score's precedent).  Baseline has 45 values for 10
   stations, over `HIGH_CARDINALITY_THRESHOLD` (20), so colors are shared
   by bins of baselines; SPW (16 or fewer) or Antenna 1 would give
   distinct colors.  Easy to change in `_PRESET_COLORIZE`.
4. **kλ / Mλ / Gλ** on λ axes.  Also changes radplot's UV Distance (λ)
   labels, which read plain λ before (λ was excluded from prefixes on
   purpose, reason not recorded).  Metres keep their prefixes, so a VLBI U
   in metres reads Mm, as UV Distance in metres already did.
5. **Vector / Scalar has no effect on uv points** (plain mean); the
   control is left visible.
6. A box in metres takes every window of an integration (the windows share
   the row's UVW); in wavelengths windows are apart.  Inherent, noted in
   the guide ("flag on Baseline x Time").

## 4. Not done here (slice 2), with the questions

Seen on a simulated 10-station VLBA-like MS (S and X windows, 12 h): the
preset draws the right tracks in Mλ, but as half ellipses, on unequal
scales.

**a. Conjugate points (−u, −v).** Proposed: on by default for a U / V
pair, with a per-panel switch.  Design choice:
* where: at render time in `query_columns` (both backends): after the
  frames are final (and averaged), append a copy with x, y negated;
  extents and the probe grid follow.  Not in the raw frames (doubles the
  cache) and not in `SelectionSpec` row selection.
* flags and probes: `_scatter_box_from_frames`, `_probe_from_frames` and
  `_scatter_layer_masks` also test (−x, −y) against the box, so a box
  drawn on a mirrored point takes its samples.
* control: a gear checkbox "Mirror (−u, −v)" shown only with a U / V pair;
  argument `scatter_uv_conjugate` (panels key, summary, sync_layers); in
  `_NOT_IN_RAW_KEY` so it re-reads nothing.
* Q: default on (AIPS / Miriad `uc,vc` style) or off (plotms, difmap)?

**b. Equal scales.** Proposed: with a U / V pair, set the ranges so one
unit is the same number of pixels on both axes, centred on 0 (from max
|u|, |v| and the frame's aspect), on Plot and on resize; box zoom then
breaks it, as in plotms.  Q: is that acceptable, or should zoom keep the
aspect (Bokeh `match_aspect` on the figure, interacting with the two-level
render and the datashader canvas size)?

**c. Reading at window level (finding 3).** Q: a uv-specific reduced read
(frames at time x baseline x window when only uv-plane axes are drawn and
channels are averaged: the flag read is still per channel, reduced with
"any unflagged"), or wait for the general averaging-inside-the-reduction
work?  The uv-specific one is smaller: no visibility, and the flag
semantics above.  Without one of them the preset is refused on a full
VLBA session and works on a scan or a field.

**d. Hover readout** of an averaged uv point gives the window's first
sample's identity with mean time and frequency, as for other averaged
points; nothing uv-specific (e.g. the baseline length) is shown.

## 5. Tests

* New: `tests/manual/visplot/test_uvcoverage.py`, 39 tests, both backends,
  simulated MS with UVW, channel frequencies and flags written into it
  (4 antennas, two windows at 1.0-1.3 and 8.0-8.3 GHz).  Values against
  the MS's own UVW and frequencies on both frame paths; flagged / flagged
  view; averaging per window including a partly and a fully flagged
  window, and that no Real / Imaginary frames are read; boxes in λ, in
  metres and on averaged points through the cached frames and the MS
  path; preset table, constructor, button JS, help anchor; λ prefixes.
  Against `2ec6530` 11 of the selected ones fail as expected (MSv4
  NotImplementedError, MSv2 flag-box ValueError, uncached path drawing
  flagged points).
* Changed expectations: none.  `AVERAGED_QUANTITIES` keeps its four
  complex quantities (a test iterates it); `averages()` adds the uv
  axes.
* The suite here, one process per file (124 files; no TW Hya, no VLBA
  subset, so files needing them skip): 114 pass or skip; 10 fail or
  error, the same 10 with the same counts on `2ec6530` without these
  changes -- this sandbox lacks `pytest_asyncio`, `jupyter_client` and
  `sshpyk` (`test_casa_optional`, `test_comms_transport`,
  `test_page_reattach`, `test_reask`, `test_reconnection`, the five
  `test_remote_*`).  The full run with `MS` / `PS` / `VLBA` set is still
  to do on Darrell's machine.
* `python3 -m scripts.sync_layers --check`: in sync after regenerating.
* Rendered check: `plotfile=` with `preset="uvcoverage"` on the simulated
  VLBA-like MS (3.2 s): tracks, Mλ labels and the "(mean: all channels)"
  title as expected; the MK baselines flagged for the first quarter are
  blank rows in the raster.
* Live check (`devel/tools/visplot_headless/live.sh`, the same MS): the
  button's callbacks run as the View menu runs them; afterwards panel B
  has X `U_LAMBDA`, Y `V_LAMBDA`, Average over channels All, Categorical
  by Baseline, and the toolbar reads "View: uv cov".  The legend shows
  the binning of decision 3: 45 baselines in 20 colors, each swatch a
  range ("BR&MK–FD&KP").  Steps file used: a few lines that run the
  button's `button_click` callbacks and read back the Selects (not kept).
  Still to do with TL016B on Darrell's machine.

## 6. To try with TL016B

```python
from cubevis import visplot
visplot(vis="tl016b_sub.ms", preset="uvcoverage", correlation="RR")
# then press "uv cov" in the View drawer (coloring), Field > one source,
# Show flagged data on and off
```
