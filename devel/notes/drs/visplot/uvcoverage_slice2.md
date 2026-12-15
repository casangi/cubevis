# uvcoverage, slice 2: mirror points, equal scales, the window-level read

*2026-12-12, on branch `uvcoverage` at `7a3d082` (slice 1).  Follows
`uvcoverage_slice1.md` §4, with the answers from chat:*

* **Mirror points on by default**, with a switch to hide them.  Precedent:
  AstroVIPER's imaging-weight gridder adds every weight at a sample's
  (u, v) cell and at its conjugate cell, so the coverage the RADPS imager
  works with is symmetric (ASTROHACK has no uv plot: its "sky coverage"
  is the holography raster's l, m; nor do XRADIO, GraphVIPER, ToolVIPER).
  A mirror point is the same visibility, not another one.
* **Equal scales** set on each Plot, centred on (0, 0); a zoom is free.
* **A uv-only read** rather than waiting for the general
  averaging-inside-the-reduction work.

## 1. What it does

| Change | Where |
|---|---|
| New module: `uv_pair`, `mirror_on`, `window_mode`, `box_hit` (a box tests (x, y) and, with mirror, (-x, -y) of the same sample), `mirror_frame`, `window_values`, `window_frequency`, `equal_scale_ranges` | `data/_uv_coverage.py` |
| `SelectionSpec.uv_mirror` (default `True`): stamped on by the scatter panel like `avg_chan`; in no cache key (`_NOT_IN_FINGERPRINT`), so switching it re-reads nothing | `selection.py`, `data/reader.py` |
| **Window-level read** `XArrayReader._uv_window_frames`: when X and every Y are uv-plane axes, channels are averaged over "All" and time is not averaged, one row per integration, baseline and window, from UVW and the flags only. Position at the mean frequency of the window's *selected* channels (flagging moves no point); drawn when any channel is drawn in the current flag view (`_flag_mask`: effective, flagged, pending, proposal all work); `avg_n` = channels drawn behind the point. Cached per flag state like the uncached path's frames (key marked `"uvwin"`), never as per-sample raw frames | `data/reader.py` (`_query_columns_cached` routes to it) |
| Mirror points appended in both backends' `query_columns`, after every cache (extents, canvas, hover grid follow) | `msv2_backend.py`, `msv4_backend.py` |
| Equal scales: for a uv pair the full ranges are centred on 0 and equal-scaled for the size Python knows; the page then widens the narrower range for the frame as actually drawn (`cvEqualScale`, from the figure view's `frame.bbox`), flagged by `equal_scale` in the Plot answer | backends' `query_columns`; `visibility_plotter.py` (`_APPLY_PANEL_JS`, `_handle_plot`) |
| Flag boxes and InfoTool in window mode take the general (MS) path; `_scatter_layer_masks` tests each window's position and spreads the hit over the window's channels. Mirror test in all three resolvers (`_scatter_layer_masks`, `_scatter_box_from_frames` incl. averaged points, `_probe_from_frames`); a mirrored box's delta carries the provenance line "box also matched at (-u, -v): the mirror points" | `flag_engine.py` |
| Gear control "Mirror points (−u, −v)" (checkbox), shown only with U / V on both axes; JS payload `uv_mirror`; `_handle_plot` reads it and re-renders on change; vispanel's Apply too | `visibility_plotter.py`, `visibility_scatter.py` (`uv_mirror`, `uv_plot` properties; `update_axes(uv_mirror=)`) |
| Argument `scatter_uv_mirror=True` (visplot, vispanel, `panels=[...]` key); task layers regenerated | `visibility_plotter.py`, `cubevis/private/...` |
| Summary: row "Mirror points (−u, −v)" for uv plots; `scatter_uv_mirror=False` in the reproducing call when off | `plot_summary.py` |
| Help: gear hover `s_mirror`; guide section `vp-preset-uvcoverage` (equal scales, mirror, window read, box semantics); uv cov button text | `visibility_plotter.py`, `docs/source/applications/visplot_help.md` |

## 2. Found on the way

1. **A figure's size is unknown until it has been laid out.** A figure
   hidden since the page loaded has no `inner_width`; reading it throws
   (`UnsetValueError`), and doPlot's size read for that panel failed
   silently, so a panel switching kind (any preset, the kind switch) was
   drawn for the size it was built with.  Now: read safely, and fall back
   to the slot's other figure, which fills the same place.  Helps every
   kind switch, not only uv.  Even so the model's `inner_width` read 0 for
   visible figures in the headless browser, hence `cvEqualScale` reads the
   view's `frame.bbox` instead.
2. **InfoTool sent the panel's plain selection**, FlagTool the one with
   the panel's own settings (`_with_stat_settings`).  On an averaged
   scatter the InfoTool resolved a box against samples, not points; with
   window mode and the mirror switch it would disagree with the FlagTool.
   InfoTool now stamps the settings too.
3. **Size, measured.**  Simulated 10-station session, 720 integrations,
   4 windows x 128 channels, RR: the uv plot draws 259,200 points (mirror
   included) in 2.2 s; the per-sample path for the same selection needs
   1.7 GB and is refused under `CUBEVIS_VISPLOT_MEMORY_GUARD=1000`.

## 3. Decisions taken here, to confirm

1. **Not a preference.**  `scatter_uv_mirror` is a plain argument
   (default on), like averaging, not a saved preference like the gap
   settings.  Easy to move into `prefs` if wanted.
2. **Grid layout:** no mirror control in the Grid tab; a uv plot in Grid
   uses the configured value (on).
3. **Window position** at the mean of the *selected* channels, flagged or
   not (slice 1's per-sample averaging used the unflagged ones; that path
   still does, with "Average over channels" a number, or time averaged).
4. **Window mode** only with channels "All" and time off; other averaging
   of a uv plot goes through the per-sample path as in slice 1.
5. **Resize** keeps the current ranges until the next Plot (Reset returns
   to the equal-scaled extent of the last Plot).  Equal to ~1% after a
   Plot (the frame can change a little once the new tick labels are laid
   out).
6. The mirror points double what is *drawn* (`n_in_view`, which only
   feeds the automatic transparency), never what is counted: flag counts,
   InfoTool counts and the readout are per visibility.

## 4. Tests

* `tests/manual/visplot/test_uvcoverage.py`: 74 (35 new), both backends.
  Window mode rule; window frames in metres and λ against the MS's own
  UVW and frequencies; flagged view; no per-sample read; a pending Flag
  box takes the point (effective) and shows it (flagged); an Unflag box
  takes only the flagged channels; InfoTool agrees with the FlagTool;
  mirror default, fingerprint, `mirror_frame`; a box on a mirror point,
  window and per-sample, through the frames and the MS path, and none
  with the mirror off; `query_columns` draws twice the points; toggling
  re-reads nothing; equal-scale ranges, and not for other axes; the
  constructor, `panels=`, the gear control's visibility, a Plot message,
  the summary, the payload JS and `equal_scale` in the answer.
* Live (`devel/tools/visplot_headless`, simulated VLBA-like MS): the uv
  cov button, then Mirror points off + Plot; screenshots show the full
  ellipses, then the measured half, on equal scales (100 Mλ grid squares).
* Changed expectation: `test_scatter_presets.py::TestDisplay::test_redraw_js`
  pinned the old size-read text (`e[0].w = f.inner_width`); it now checks
  the guarded read with the fallback (finding 2.1).
* Suite here, one process per file (125 files, no TW Hya / VLBA subset, so
  files needing them skip): all pass or skip except the same 10 files as
  on `7a3d082` without these changes, which need `pytest_asyncio`,
  `jupyter_client` and `sshpyk` (`test_casa_optional`,
  `test_comms_transport`, `test_page_reattach`, `test_reask`,
  `test_reconnection`, the five `test_remote_*`).
  `python3 -m scripts.sync_layers --check`: in sync.

## 5. To try with TL016B

```python
from cubevis import visplot
visplot(vis="tl016b_sub.ms", preset="uvcoverage", correlation="RR")
# uv cov; untick Mirror points in panel B's gear column, Plot;
# Show flagged data; a Flag box on a mirror point, then on Baseline x Time
```
