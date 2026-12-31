# uvcoverage, slice 3: time averaging at window level, the uv readout

*2026-12-12, on top of slice 2 (`uvcoverage_slice2.md`; branch `uvcoverage`
at `7a3d082` plus the slice-2 zip).  The two follow-ups agreed in chat
after Darrell's tests on `tl016b_sub.ms` and `tl018b.ms`.*

## 1. What it does

| Change | Where |
|---|---|
| **Time averaging stays on the window-level read.** `window_mode` is now "uv pair and channels averaged over All", any time averaging. With `avg_time` set, each partition's integrations go into time windows (`time_bins`: the windows `_scatter_average.group_rows` makes -- from the start of each scan, never spanning two; by scan, or gap-free runs without scan information), and a point is one time window x baseline x spectral window. Position: plain mean of the per-integration window positions over ALL integrations of the time window, flagged or not (as in slice 2, flagging moves no point). Drawn when any channel of any of its integrations is drawn in the current flag view; `avg_n` = those channel samples; `time` = the mean time; scan / field from the first integration | `data/_uv_coverage.py` (`window_time`, `time_segments`, `time_bins`, `bin_mean`, `bin_sum`), `data/reader.py` (`_uv_window_frames`) |
| Flag boxes and InfoTool on time-averaged uv points: the general path tests each time window's averaged position (and its mirror) and spreads a hit over every integration and channel of the window (Flag: the unflagged samples; Unflag: the flagged) | `flag_engine.py` (`_scatter_layer_masks`) |
| **uv readout.** Hovering a uv plot shows `U, V: ≈12, −46 Mλ` (cell centre, in the axis unit chosen from the full extent of both axes, digits stopping at the hover cell size) and `Corr: LL, RR` (correlations with data in the cell; `RR —` when none), instead of one `V <corr>: -1.94613e+06` per layer in bare wavelengths with no U | `visibility_scatter.py` (`_uv_reading_html`, `_handle_probe`) |
| **Hover frequency fix** (all panels): the nearest-channel fallback in `_match_identity` now applies only to the spectral window whose band holds the cell.  It applied to every window, so a cell between two channels of one window also took the nearest channel of each other window | `visibility_plot.py` (`_match_identity`) |
| Help: time averaging and the readout in `vp-preset-uvcoverage` | `docs/source/applications/visplot_help.md` |

## 2. Findings

* **The hover frequency bug** (§1, last-but-one row) predates uvcoverage:
  any hover cell narrower than a channel on a multi-window plot reported
  a frequency range reaching the nearest channel of every window.  A
  window-level uv point (at a window's mean frequency, usually between
  two channels) always hit it.  Between windows the readout now gives no
  frequency rather than a made-up range.
* **Size** (simulated 10-station MS, 720 integrations, 4 x 128 channels,
  RR, `CUBEVIS_VISPLOT_MEMORY_GUARD=1000`): time off 259,200 points;
  60 s 8,640 points in 0.3 s; scan 360 points in 0.3 s.  Before this
  slice the two averaged cases took the per-sample path (refused here;
  the 43 GB read on `tl018b.ms`).
* The scatter hover grid is coarse (about 64 x 48 cells), so the U, V
  shown are good to a cell: hence the `≈` and the digits.
* The `tl018b.ms` log showed the slow part was the default view's
  amplitude vs uv distance scatter (423 M samples, 43 GB, not cached), not
  the uv plot.  The default view is waiting on the team (chat, 2026-12-12).

## 3. Decisions to confirm

* Time-averaged position = unweighted mean over all integrations of the
  window (flagged ones included), at the mean frequency of all selected
  channels.  The per-sample averaging path (channels not "All") averages
  only the drawn samples at their own frequencies; the two agree when
  nothing is flagged.
* Channel averaging other than "All" (a number, or Off) still takes the
  per-sample path: what to do for large sets there is part of the
  default-view discussion.
* The readout gives the cell centre, not the nearest point.

## 4. Tests

`tests/manual/visplot/test_uvcoverage.py`: 98 tests (was 74).  The
module fixture now gives the MS two scans (integrations 0-3, 4-5) for
the time windows.  New: `TestTimeWindows` (points for scan / 24 s / 16 s
windows, flagged view, no sample frames read, boxes on the point and its
mirror, a partly flagged window), `TestUvReadout` (format, digits,
metres, a live hover on a real panel), `TestFreqMatch` (the fallback
fix; two of its three fail on slice 2).  Changed expectation:
`TestWindowMode::test_mode_rule` (time averaging now in window mode).

Suite here, one process per file (125 files): all pass or skip except the
same 10 files as before, which need `pytest_asyncio`, `jupyter_client` and
`sshpyk` (see `uvcoverage_slice2.md` §4).  `sync_layers --check`: in sync
(no argument changes in this slice).
