# Sequencing the open development issues (2026-12-07)

Scope: the open issues in casangi/cubevis that are about code development. The verification,
testing and analysis tickets (#10 epic, #11 SPFLag, #12 MSView, #13 TVFLG, #14 FTFLG, #15 docs
validation, #16 performance testing) are left out. Snapshot taken against `main` at `2375a056`.

Priorities this follows:

1. The visplot UI refactor, for the HRS stakeholder presentation (Jan/Feb 2027). The UI freezes
   after that (or once the internal group is happy); later changes come from HRS feedback.
2. The release, around May/June 2027.
3. Remote execution (the cubevis remote Jupyter kernel) matters more than visplot/iclean inside
   JupyterLab or Colab. Notebook and Colab support are low priority for both milestones.

## 1. Summary

| Order | Work | Issues | Size | When |
|---|---|---|---|---|
| 0 | Housekeeping: close #19, land #48 with #50 | #19, #48 | hours | now |
| 1 | UI refactor, including the layout decisions that other issues need | #50 (+#48) | in progress | now -> demo |
| 2 | Remote kernel: "never die silently" | #47 RK-3, RK-4, RK-6, RK-5 | ~3-3.5 days | before the demo, in parallel with 1 |
| 3 | Measure event-loop blocking | #45 (measure step only) | ~0.5 day | before the demo |
| -- | **Demo / UI freeze** | | | Jan/Feb |
| 4 | Concurrency bundle: one comm per context, callbacks off the read loop, long handlers off the loop | #47 RK-2 + RK-8, #45 rest | ~5-8 days | after the demo |
| 5 | Open another MS in a new tab | #49 | ~3-5 days | after 4 |
| 6 | Data selection bundle: channels and scan intent | #31, #29 | large + small | after the demo, before release, if HRS confirms |
| 7 | Remote transport speed | #47 OPT-2, OPT-3, then bench, OPT-1/OPT-4 | ~1 day + 2-5 days | before release |
| 8 | Filler | #47 RK-9, RK-7 | ~1.5-2 days | any gap |
| -- | **Release** | | | May/June |
| 9 | Feedback-driven, park until asked | #28, #30, #32 | M-L each | after HRS feedback |
| 10 | Separate tracks | #46 Colab, #23 calplot | ~4-5 days; open | after release / when unblocked |

Before the demo that is the refactor plus about 4 days of transport work. Between the demo and the
release it is roughly 15-25 days of development, plus whatever HRS feedback adds.

## 2. Housekeeping (now)

- **#19 (compress empty space in raster plots)** is implemented. Commit `0611d912` "add optional
  empty space compression for raster plots (#19)" is on `main`. Close it once jmarvil (the
  reporter) confirms it does what was asked, or close it now and let them reopen.
- **#48 (Plot button loses raster zoom)** is fixed on `50-initial-ui-refactor`. It closes when that
  branch merges. If the demo build might be cut from `main` before #50 merges, cherry-pick the fix to
  `main` first, since it can cause wrong flags.

## 3. Before the demo

### 3.1 #50 UI refactor (in progress)

This is the critical path. Three open issues add controls, and their place should be decided in the
layout now even though they are built later. Otherwise each lands after the freeze as a layout
change that HRS did not see.

- **Stepping** (#28 time, #30 correlation; scan stepping already exists from `debug-0003`). The
  layout proposal (`devel/notes/drs/visplot/visplot_layout_proposal.md` §4.1) asks whether ◀ ▶
  moves to a stepping strip on the top bar. Whatever is chosen should have room for more step axes.
- **Data selection** (#31 channels, #29 scan intent). Decide where per-SPW channel ranges are typed
  (CASA `spw='2:10~50'` in the SPW box, a channel column in the SPW table, or both) and where intent
  goes (the issue proposes Data selection, not iteration). A disabled or hidden placeholder is
  enough for the demo.
- **"Open MS..."** (#49). It needs a menu or button spot, shown only when visplot owns its window.

No other open issue touches the files #50 changes, so the transport work below can run at the same
time in a separate branch without merge conflicts.

### 3.2 #47 remote kernel, first part: "never die silently" (~3-3.5 days)

Do RK-3 + RK-4 together, then RK-6, then RK-5 (details in the
transport review, `devel/notes/drs/review/transport_review_2026-11-16.md` §6, and the 2026-12-07
status assessment of #47). These turn
hangs into errors the user sees, and RK-5 adds the `supervisor_info` round trip, so a wrong kernel
name fails at once. If any part of the demo runs remotely, this is demo insurance, which is why it
goes before the freeze. None of it changes the wire format, so there is no kernel-fingerprint bump.

Branch suggestion: `47-remote-kernel-robustness` from `main`.

### 3.3 #45, measure step only (~0.5 day)

The decision recorded on #45 (2026-11-23) is to measure before moving any handler: run iclean and
visplot on TW Hya with `CUBEVIS_DEBUG=1` and collect the "event loop blocked for N s" lines. Do this
before the demo, because the numbers decide how big step 4 is, and a handler that blocks for many
seconds during the demo is worth knowing about now. Running the same measurement through a remote
kernel as well shows whether the single comm (RK-2) or the handlers dominate.

## 4. After the demo, before the release

### 4.1 Concurrency bundle: #47 RK-2 + RK-8 and the rest of #45 (~5-8 days)

These three are one theme. A slow request should not hold up everything else:

- RK-2: one comm per execution context plus a control comm, instead of one `"worker"` comm.
- RK-8: read loops stop awaiting callbacks inline (a deadlock risk once there is more than one comm).
- #45: move the long image-cube handlers (`_image_pipe` channel fetch with stats, spectrum,
  `edit_mask`, colormap histogram) off the event loop in order of measured blocking time. This
  needs a lock per cube, since casacore is not thread-safe.

RK-2 changes the wire format. The supervisor kernel survives reattach, so it needs a version
handshake or a fingerprint bump that forces a fresh supervisor. Bundle it with OPT-3 (4.4) if
possible, so the wire changes once.

### 4.2 #49 Open another MS in a new tab (~3-5 days)

After 4.1. With one comm, a long render in one tab blocks the other on a remote kernel (RK-2), and
in one process the GIL does the same locally (#45). Start as the issue suggests: a new plotter in
the same process with its own app context, kept so that a process per MS stays possible. The open
lifecycle questions (when `visplot()` returns, whether Done in one tab closes the other) should be
answered before coding.

This is the most visible post-demo feature. If HRS asks for it at the demo, it can move ahead of
4.3 but not ahead of 4.1.

### 4.3 Data selection bundle: #31 channels + #29 scan intent

Both live under Data selection, and both touch `SelectionSpec` and the selection GUI, so one branch.

- **#31 channel selection** (large). It is a real PlotMS parity gap. Questions 1-3 in the issue
  (per-SPW ranges, syntax, absolute channel numbers through `FlagDelta`, both back ends and JSON
  flag files) must be answered first. The flag write-back is where the risk is, so it needs tests on
  MSv2 and MSv4.
- **#29 scan intent** (small-medium). The issue itself suggests that selecting by Field may cover
  most cases and the first step could be documentation. Do it with #31 only if HRS commissioning
  actually distinguishes scans by intent.

Do this before the release if HRS confirms they need channel selection. It is the largest single
item after the demo and should not start before the demo, because it changes the selection GUI
after #50 has settled it.

### 4.4 #47 transport speed: OPT-2 + OPT-3, then benchmark (~1 day + 2-5 days)

OPT-2 and OPT-3 are cheap (~0.5 day each). Then run `bench_remote_overhead.py --gui` against a
local kernel and a real remote host to decide whether OPT-1 (binary arrays instead of
base64-in-JSON) and OPT-4 are worth 2-5 days. Remote speed on real HRS data is what stakeholders
will notice after the release, so the benchmark is worth doing even if OPT-1 is not.

### 4.5 Filler: #47 RK-9 and RK-7

RK-9 is seven independent small fixes (~1-1.5 days total). RK-7 (JobRegistry never pruned) is latent
because no app uses `dispatch_async`; do it, or remove `STUCK`, when something starts using it. When
these are done, #47 can close.

## 5. Park until HRS feedback

The maintainer comments on these three already push back, and each rests on one tester's request in
#24. Keep them open, but do not schedule them unless the demo or the release brings a concrete
workflow that the current tools miss.

- **#30 step through correlations** (medium). Clicking already reaches any of 2 or 4 correlations.
  If it goes ahead, step the raster's "Correlation shown".
- **#28 step through time, one integration at a time** (large). Wait until scan stepping has been
  used; stepping by scan or a typed time window may cover it. If done, it pairs with #30 as
  "more step axes" on the stepping strip from #50.
- **#32 per-cell aggregation and statistic windows for every quantity** (large). Ask for cases where
  Maximum, Phase RMS and Z-Score fall short. A small first step (Max and Std for Amplitude) may be
  enough.

## 6. Separate tracks

- **#46 Colab transport** (~4-5 days plus 3-4 manual Colab runs). On hold by decision (2026-12-07):
  JupyterLab and Colab are low priority for both milestones. Schedule after the release, starting
  with CO-8 (a deletion) and CO-2 (review §5; 2026-12-07 status assessment of #46). It does
  not overlap with #47 or #50, so it can be picked up whenever there is time.
- **#23 RADPS calplot**. Blocked on the xradio calibration schema and on George's answers to the
  calset questions in the issue. The `calplot` branch is 8 commits ahead of `main` and 110 behind, so
  rebase it before any new work. It is a separate tool and does not compete with visplot for the
  demo or the release unless RADPS sets its own date.

## 7. Dependencies at a glance

```
#50 layout decisions ──► #31/#29 placement, #49 entry point, #28/#30 step strip
#47 RK-3/4/6/5 ──► #47 RK-2+RK-8 ──► #49
#45 measure ──► #45 handler moves ──► #49
#47 RK-2 + OPT-3 ──► one wire-format change (handshake or fingerprint bump)
#47 OPT-2/OPT-3 ──► bench ──► OPT-1/OPT-4 or not
xradio cal schema ──► #23
```
