# visplot GUI refactor (#55): background research and layout proposals

*2026-12-09. Status: research, for discussion. Base: `main` at `4633340`
(after #50, #48 and transport-stability-01 merged). #55 is blocked by #49
(Open MS), which adds one more control that has to find a home. No GUI code
in this note.*

Companions, read with this note:

- `visplot_layout_proposal.md` (2026-10-11): the deferred first proposal
  (Data / View / Flag tabs, stepping strip, grouped views). This note keeps
  its information architecture and changes how it is presented.
- `hrs_commissioning_workflow_survey.md`: what TVFLG, SPFLG, FTFLG, EDITR,
  POSSM, VPLOT and LISTR do, with AIPS CookBook section numbers.
- `devel/notes/lmc/visplot_gap_analysis.md`: the team's own side-by-side of
  msview, TVFLG, SPFLG, FTFLG and visplot, and its missing-features list.
- `devel/docs/visplot/visplot_feedback_as_designed.md`: earlier tester
  feedback that turned out to be "as designed" (often a sign the layout,
  not the behaviour, was the problem).

Confidence markers, as in the workflow survey:

- **[code]** read from the source at `4633340`.
- **[doc]** from a primary document (AIPS CookBook, CASA manual), either
  quoted in the companion notes or confirmed by search in this session.
- **[recall]** general knowledge of AIPS / CASA / UI practice, not checked
  against a primary source this session. The NRAO and CASA documentation
  hosts were not reachable from the research environment, so PlotMS details
  below are mostly [recall]; confirm against a running `plotms` before
  designing against a detail.

---

## 1. What a user is doing when they use visplot

### 1.1 The workflow

Inspecting and flagging a visibility data set is a loop, not a form to fill
in. For HRS commissioning (survey §3, §4) it runs:

1. **Orient.** What is in the MS: fields, SPWs, scans, antennas. (listobs;
   visplot's Info panel.)
2. **Survey: find what is wrong.** Whole-observation views that make a bad
   antenna, baseline, time range or channel range stand out: Baseline x
   Time amplitude (TVFLG), Antenna x Antenna (LISTR MATX), All-baseline
   waterfall (FTFLG), Z-Score, phase RMS vs time / uv distance.
3. **Inspect: look closely at one thing.** One baseline, one antenna or one
   SPW at a time, stepping: Waterfall / phase waterfall (SPFLG), Spectrum
   (POSSM), Time series (VPLOT, EDITR).
4. **Flag** what was found, with a deliberate *scope* (this baseline, all
   baselines to this antenna, all baselines; this channel or all; this
   correlation or all), a reason, and undo.
5. **Confirm**: replot, often with a different view, that the flag did what
   was meant and did not take good data with it (the FTFLG warning in survey
   §1.3: an all-baseline view can make one bad baseline look like all).
6. **Commit** the flags to the MS (or export them), with a backup.

Steps 3 to 5 repeat many times per data set, so they set the design. Steps
1, 2 and 6 happen once or a few times. Two consequences:

- **Stepping is the most frequent action** (◀ ▶ over baseline, antenna,
  SPW, field). The AIPS editors are built around it: EDITR's NEXT BASELINE /
  NEXT ANTENNA, SPFLG's one-baseline-at-a-time image [doc, survey §1.2,
  §1.4]. In visplot today it lives in the Data section of the sidebar
  [code], above the antenna and baseline tables, so while flagging the user
  scrolls up for it.
- **Flag scope must be visible at the moment of flagging.** Every AIPS
  editor shows the current scope switches in its menu while you flag [doc,
  survey §1.1, §1.4]. In visplot "Flag reaches" is in the Flagging section
  of the sidebar [code]; if the sidebar is hidden to give the plot room,
  the user flags without seeing what a box will cover.

### 1.2 What visplot has, by workflow step

From `_build_sidebar`, `_build_toolbar`, `_build_gear_column`, the presets
and `flag_controls.py` [code]:

| Step | Controls today | Where today | How often used |
|---|---|---|---|
| Orient | Source path, Info / "Describe this plot" | sidebar top, panel toolbar | once |
| Open data (#49) | Open MS (coming) | not yet placed | once per MS |
| Choose data | data column, Field, SPW table, Correlation, Autocorrelations, Scan, Antenna table, Baseline table (+ tick-from-text, Either / Both ends), Time range, UV range | sidebar "Data" | a few times per MS |
| Step | Field / SPW / Scan / Antenna / Baseline ◀ ▶ | sidebar "Data", beside each heading | **constantly** |
| Choose a view | 12 preset buttons (vplot, radplot, Waterfall, Z-Score, φrms·t, φrms·ν, φrms·uv, φ Wfall, All-BL, Ant×Ant, Spectrum, Time series) | top toolbar, wraps on a laptop | often in a survey, then rarely |
| Arrange | One / Side by Side / Over / Under / Grid, Row height, Swap | top toolbar; Swap in gear column | occasionally |
| Tune a panel | Raster or Scatter axes, quantity, correlation shown, averaging, baselines combined, baseline order, gaps, time / channel window, color scaling, colormap | gear column beside each panel (#50) | occasionally, in bursts |
| Plot | Plot ▶, Reload ↺ | top toolbar, gear column | after every change |
| Flag | filters (+ Preview), Flag reaches, reason, display of pending / flagged, undo / redo / clear, Describe pending | sidebar "Flagging" | **constantly while flagging** |
| Commit | export JSON, write to MS, backups | sidebar "Flagging" | once |
| Look and keep | Export PNG, theme, Time labels, Save my defaults, Help | toolbar, sidebar "Panels" | rarely |

The mismatch is plain in the last column: the two things done constantly
(step, flag) are in a long scrolling sidebar, mixed with things done once,
while the top toolbar holds twelve view buttons that matter mostly at the
start.

### 1.3 What the team already said

From the gap analysis (`lmc/visplot_gap_analysis.md`):

- The left panel "is very easy to understand"; the msview equivalent is
  "awful due to the small window". So: keep the grouping, fix the space.
- TVFLG's menu "is overlayed on top of the data, which negatively impacts
  readability". Relevant to any overlay design (section 3): an overlay must
  get out of the way the moment the user goes back to the plot.
- Missing: opening a new MS (#49), keyboard shortcuts, flag all times / all
  antennas scope, progress for long loads.

---

## 2. Precedents: PlotMS and classic AIPS

### 2.1 PlotMS layout and its tradeoffs

The layout team members propose when they say "make it like PlotMS"
[recall unless marked]:

- **Top-level tabs** across the top of the control area: Plots, Flagging,
  Tools, Annotator, Options [doc for Plots, Flagging, Tools, Options; the
  Annotator tab is recall].
- **Under Plots, a second row of tabs down the left side**: Data,
  Calibration, Axes, Page (grid and iteration), Transform, Display, Canvas
  [doc for Data, Axes, Trans, Iter; the rest recall]. Each is a form.
- **Plot button** at the bottom of the control panel; nothing redraws until
  it is pressed. A Reload checkbox beside it re-reads the MS.
- **A toolbar under the plot**: zoom, pan, annotate, mark regions, clear
  regions, flag, unflag, locate, iteration ◀◀ ◀ ▶ ▶▶, hold drawing [doc for
  mark / clear / flag / unflag / locate; layout recall].
- **The control panel can be hidden** (View menu), leaving the canvas and
  its toolbar [recall].

What that buys and what it costs:

| PlotMS choice | Gain | Cost |
|---|---|---|
| Everything is a tabbed form, one tab visible | Every option is findable by tab name; scales to hundreds of options | Two levels of tabs before you reach a control; you cannot see Data and Axes settings at once, so the current state is hidden |
| Explicit Plot button | No surprise slow redraws on a large MS | The "I changed it but nothing happened" trap; visplot has the same trap (`visplot_feedback_as_designed.md` §6) |
| Mark regions, then press Flag | A flag is a two-step, deliberate act; regions can be reviewed | Slower than AIPS's one-key flag; scope (extended flagging) is on a different tab from the plot toolbar |
| Iteration controls on the plot toolbar, beside the canvas | Stepping is where the eye is | Iteration *axis* is chosen in Page, a form tab away |
| Desktop Qt window, fixed panes | Predictable | Plot area loses the full width of the control panel unless it is hidden |
| Calibration-table options shown for an MS and the reverse | One code path | Users meet controls that do nothing (CASA docs say irrelevant options are not hidden) [doc] |

Reported user experience: a 2019 VLBI workshop comparison calls the PlotMS
GUI "slow but powerful" [doc, search]; no survey of PlotMS layout
satisfaction was found. My reading [recall]: people ask for PlotMS's layout
because it *organises* (tabs by kind of setting), not because its plot area
or flagging flow is good. visplot should take the organisation and not the
form-heavy depth.

### 2.2 Classic AIPS: the four-button model and hotkeys

- The AIPS TV has four "buttons" A, B, C, D; on a workstation they are the
  keys **A, B, C, D** (or F3 to F6), with F2 / F7 toggling full screen [doc,
  CookBook §2.3]. Every interactive AIPS task is driven by moving the cursor
  and pressing one of four keys. That is what AIPS users mean by hotkeys:
  **the hand never leaves cursor and keyboard, and the same keys mean the
  same thing in every task** (A: do it / select, B and C: variants, D:
  exit / abort) [recall for the meanings].
- TVFLG / SPFLG show a five-column menu on the display itself, beside or
  over the image, with the current scope switches as menu items; choose an
  item by pointing and pressing A [doc, AIPS Memo 127 opening; survey
  §1.1].
- EDITR and MIRIAD's BLFLAG / TVFLAG use single-character commands at the
  plot cursor: in BLFLAG `a` flags the nearest point, `c` clears a
  baseline's flags, `q` quits; SmaBLFLAG adds `z` / `u` zoom / unzoom [doc,
  MIRIAD docs, search].
- The command list (LIST FLAGS, UNDO by number, REDO, SET REASON) is
  shown, and nothing is written to the data until exit [doc, survey §1.1].

What visplot has [code]: `?` opens help for the control under the pointer,
and `Esc` leaves a text field (`help_text.py`). `_hotkey_scope_id` is
created in the constructor but nothing binds keys to it. Bokeh's own tools
have no keyboard shortcuts.

What to take from AIPS:

1. A **small, fixed** key set for the inner loop (step, flag, undo, plot),
   the same in every view, shown on screen (a `?` sheet), not a large
   vocabulary.
2. Keys act on what is **under the cursor / current panel**, so they need
   no focus on a control.
3. Scope visible while flagging.

---

## 3. Keeping configuration available while maximizing plot area

### 3.1 Constraints from Bokeh and the rest of visplot

- **Reflow is expensive and fiddly.** Changing the width of the plot area
  makes Bokeh re-lay-out and redraw every figure; visplot already manages
  sizes centrally (`__cvApplySizes`, `panel_sizes.py`) and each figure is
  laid out twice (Side by Side and Over / Under containers; layout
  proposal §5). An **overlay** (a panel drawn over the plot with CSS
  `position:absolute` and a z-index, toggled with `visible` or a class)
  does not change the plot's size, so nothing redraws when it opens.
- **Hidden-widget bugs.** A Select in a never-shown tab throws when set
  (layout proposal §5). Any drawer / tab design has to fix that once,
  generally.
- **Notebook embedding (#46, later).** Overlays must be positioned
  relative to the visplot root, not the page, so they work inside a
  Jupyter output cell; key handlers must be scoped to visplot (the `?`
  handler already stops propagation so Jupyter does not see the key).
- **Hover does not exist on touch screens** and is unreliable over remote
  desktop / VNC, which remote users (#47) may use.

### 3.2 Options

**(a) Hover-reveal vertical tabs (Darrell's idea).** A narrow rail
(~28 px) of vertical tab labels down the left edge: Data, View, Flag.
Pointing at a label opens its panel as an overlay over the plot; moving
away closes it.

- Gains: nearly the whole window for plots; state one gesture away.
- Risks: accidental opening when the pointer crosses the rail on its way to
  the left y-axis or the Bokeh toolbar; panels that close while you are
  using a Select dropdown (dropdowns render outside the panel, so
  "pointer left" fires); no hover on touch / flaky over VNC; the overlay
  covers the left of the plot, which is exactly where TVFLG users
  complained about menus over data (gap analysis).
- Mitigations (standard practice [recall]): hover *intent* delay
  (~300 ms) to open and a grace delay (~500 ms) to close; click also
  opens; a **pin** turns the overlay into a docked panel that pushes the
  plot over (reflow, once); keep it open while any control inside has
  focus or a dropdown is open; `Esc` closes.

**(b) Click-to-open drawers on the same rail (VS Code / JupyterLab
activity bar).** The rail is the same, but a click opens a panel and a
second click (or `Esc`) closes it; panels can be pinned. No accidental
opening, works on touch and VNC, and it is the pattern most of the team
already use daily [recall]. The difference from (a) is one click.

**(c) Collapsible docked panel with tabs (PlotMS / the October
proposal).** Data / View / Flag tabs in a left panel that pushes the plot;
the existing ⟨ toggle collapses it. Familiar, simplest to build from what
exists, but every open / close is a reflow and the plot loses ~270 px
whenever it is open.

**(d) Summary chips instead of open panels.** Whatever the panel scheme,
show the current state compactly where the eye is: a one-line strip above
the plots such as `3c279 · SPW 0-3 · RR,LL · BL BR&FD ◀▶ · Scan all`, each
part clickable to open the control that sets it. This is what lets the
panels stay closed most of the time without the state being hidden (the
PlotMS cost above). It also absorbs the stepping strip.

**(e) Context strip for flagging.** When a flag selection exists (or Flag
mode is on), a thin strip appears at the bottom of the plot area: reach
(this baseline / all to antenna / all baselines, channels, correlations,
time), reason, Flag, Undo, Redo, pending count. The full Flag panel
(filters, display, commit) stays in its drawer. This is the AIPS "scope
visible while flagging" rule without a permanent panel.

**(f) Gear column as an overlay.** #50 put each panel's settings in a
column beside the panel, which takes width from the plots while open. The
same column could float over the right edge of its panel instead. Cheap
follow-on once overlays exist; not needed for the first prototype.

**(g) Views as a dropdown / palette.** The twelve preset buttons become a
"View ▾" menu grouped Survey / One baseline / Band and interference
(layout proposal §3.3), with the current view's name on the button, and
number keys for the first few. The toolbar stops wrapping.

---

## 4. Hotkeys: a proposed starting set

Scoped to the visplot root (active when the pointer is over visplot or
focus is inside it, inactive while typing in a field, as `?` already is).
Shown by `?` when no control is under the pointer.

| Key | Action | Precedent |
|---|---|---|
| `←` / `→` (or `[` / `]`) | previous / next on the current step axis (default Baseline) | EDITR NEXT BASELINE, PlotMS iteration |
| `Shift+←` / `Shift+→` | previous / next Antenna | EDITR NEXT ANTENNA |
| `↑` / `↓` | previous / next SPW | |
| `Enter` | Plot ▶ | PlotMS Plot |
| `F` | flag the current selection with the shown reach | AIPS A / BLFLAG `a` |
| `U`, `Shift+U` | undo, redo last flag command | AIPS UNDO / REDO FLAGS |
| `Esc` | clear the selection; close an open drawer | AIPS D (abort) |
| `B`, `Z`, `P`, `0` | box-select (flag) tool, box zoom, pan, reset zoom | SmaBLFLAG `z` / `u` |
| `R` | cycle reach: baseline → all to antenna → all baselines | EDITR scope rotation |
| `1` … `4` | One / Side by Side / Over-Under / Grid | |
| `D`, `V`, `G` | open the Data, View, flaG drawer | |
| `?` | help for the control under the pointer, else the key sheet | exists |

Open questions: arrow keys conflict with nothing in Bokeh, but in a
notebook they must not leak to Jupyter; whether AIPS users would rather
have literal `A/B/C/D` semantics (ask the team).

---

## 5. Layout proposals

All three keep the October information architecture (Data / View / Flag,
in workflow order) and the #50 gear column; they differ in presentation.

### Proposal 1: Rail and drawers, with pin (recommended)

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ Plot ▶ ↺ │ 3c279 ▾ · SPW 0-3 ◀▶ · RR,LL · BL BR&FD ◀▶ · Scan all │ View: Waterfall ▾ │ One│Side│Over│Grid │ ⤓ ☀ ? │
├──┬───────────────────────────────────────────────────────────────────────────┤
│D │                                                                           │
│a │                                                                           │
│t │                        panels (full width)                                │
│a │                                                                           │
│──│                                                                           │
│V │                                                                           │
│──│ ┌───────────── flag strip (when a selection exists) ──────────────────┐   │
│F │ │ Reach: [baseline|ant|all] chans:[sel|all] corr:[shown|all] · Reason │   │
│  │ │ Flag F · Undo U · Redo · 37 pending                                 │   │
├──┴─┴─────────────────────────────────────────────────────────────────────┴───┤
│ status / help line                                                           │
└──────────────────────────────────────────────────────────────────────────────┘
```

- Rail on the left: Data, View, Flag (and Open MS from #49 at the top of
  Data, or a 📂 on the rail). **Click** opens a drawer as an overlay;
  hover-to-open is a preference (option (a) mitigations), off by default
  for the first prototype so the team can try both. A pin docks the
  drawer (option (c)).
- Top bar: Plot / Reload, the **summary chips with stepping** (option (d)),
  the View dropdown (option (g)), layout, export, theme, help.
- Flag strip (option (e)) over the bottom of the plot area.
- Hotkeys (section 4).
- Plot area gains the full sidebar width (`_SIDEBAR_WIDTH`) whenever no
  drawer is pinned.

Why: it gives Darrell's goal (maximal plot area) without making hover the
only way in, and pinning makes it behave like the PlotMS-style panel for
anyone who prefers that, so the team's feedback compares two behaviours of
one build instead of two builds.

### Proposal 2: PlotMS-style docked tabs (the October proposal, tidied)

```
┌──────────────────────────────────────────────────────────────────────────────┐
│ ⟨ Plot ▶ ↺ │ Field ◀▶ │ SPW ◀▶ │ Baseline ◀▶ │ View ▾ │ One│Side│Over│Grid │ ⤓ ☀ ? │
├────────────────────────┬─────────────────────────────────────────────────────┤
│ [ Data ][ View ][ Flag ]│                                                    │
│   (tab contents)       │                     panels                          │
│                        │                                                     │
├────────────────────────┴─────────────────────────────────────────────────────┤
│ status / help line                                                           │
└──────────────────────────────────────────────────────────────────────────────┘
```

- Lowest risk and closest to what the team asks for; reuses today's sidebar
  and ⟨ toggle almost as is.
- Costs: ~270 px of plot width while open; flag scope hidden when the
  panel is collapsed or on another tab; every toggle reflows.

### Proposal 3: Workflow modes

A mode switch on the top bar, **Survey | Inspect | Flag**, each a preset
arrangement: Survey shows the View list and whole-observation views; Inspect
puts the stepping strip and one-baseline views forward; Flag shows the flag
strip and full flag panel docked. Data selection is a drawer in every mode.

- Teaches the workflow to new users and fits a demo narrative well.
- Costs: the biggest change; modes hide things ("where did X go?"); real
  users move between modes constantly, which is friction. Better as a
  later layer on Proposal 1 (a mode = which drawers are pinned) than as
  the structure.

### Recommendation and pushback

- **Build Proposal 1**, with click-to-open as the default and hover as a
  preference. I would push back gently on hover as the *only* trigger: the
  rail sits next to the left y-axis and the Bokeh toolbar, dropdowns
  inside a hover panel close it, and remote / VNC users lose hover. Making
  it a preference lets the team decide from use rather than argument.
- **Stepping chips, the flag strip and the core hotkeys matter more than
  the drawer mechanism.** If time is short before the demo, do those three
  with Proposal 2's docked tabs and leave overlays for after.
- **Scope for the demo**: rail + drawers, chips with stepping, View
  dropdown, flag strip, the hotkeys in section 4 minus `R` / `D V G`.
  Leave modes and the overlay gear column for after the presentation.
- Fix the hidden-widget Select problem first; every option depends on it.

### What to ask the team with the first devel wheel

- Did you pin a drawer? Which one, and did you leave it pinned?
- Hover or click: which did you turn on, and did anything open when you
  did not mean it to?
- Which keys did you use without looking at the `?` sheet? Which did you
  want that were missing?
- Could you always tell what a flag box would cover before you drew it?
- Did the summary chips tell you what is plotted without opening Data?

---

## 6. Getting devel wheels to the team from GitHub

Today Darrell builds a wheel locally and posts it in chat. The repository
already publishes to PyPI from `publish.yml` on a `v*` tag with trusted
publishing [code]. Options, in order of recommendation:

1. **A rolling "devel" prerelease on GitHub Releases.** A workflow on push
   to the #55 branch (or `workflow_dispatch`) runs `pdm build` and replaces
   the wheel on a release tagged e.g. `devel-55` marked *pre-release*
   (`gh release upload devel-55 dist/*.whl --clobber`, or
   `softprops/action-gh-release`). Testers run
   `pip install --force-reinstall https://github.com/casangi/cubevis/releases/download/devel-55/<wheel>`
   (a fixed file name needs a copy step, since the SCM version changes).
   No login needed for a public repo, a stable URL, nothing permanent on
   PyPI. The release notes can carry "what changed / what to try".
2. **Actions artifacts.** Simplest workflow (`actions/upload-artifact`),
   but downloads need a GitHub login with read access, come as a zip, and
   expire (90 days by default) [doc, search]. `nightly.link` gives a
   no-login link to the latest artifact for a branch [doc, search]; a
   third-party service, though.
3. **TestPyPI or PyPI dev releases** (`1.2.0.devN`). pip ignores
   pre-releases unless `--pre` or an exact version is given, so a PyPI dev
   release does not reach ordinary users; TestPyPI needs
   `--extra-index-url` for dependencies, which is a dependency-confusion
   risk. Both need a version PyPI accepts: the SCM version on an untagged
   commit carries a local part (`+g<sha>`), which PyPI rejects, so the
   build would need `PDM_BUILD_SCM_VERSION` set or a no-local-version
   scheme. Worth it only if the team installs with pip from an index and
   not from a URL.

Recommendation: option 1, triggered by `workflow_dispatch` so Darrell
decides when a build goes out. It is a small new workflow file and leaves
`publish.yml` untouched.

---

## Sources

- AIPS CookBook §2.3, *Managing windows* (TV buttons A to D as keys):
  https://aips.nrao.edu/CookHTML/CookBookse7.html
- AIPS Memo 127, *Interactive flagging in AIPS*:
  https://aips.nrao.edu/TEXT/PUBL/AIPSMEM127.PDF (opening sections only
  seen via search; the full menu description should be read before
  copying AIPS semantics)
- CASA Cookbook, plotms sections (tabs Plots / Flagging / Tools / Options;
  Data, Axes, Trans, Iter; Mark Regions, Flag, Unflag, Locate):
  https://casa.nrao.edu/UserMan/UserMansu117.html,
  https://casa.nrao.edu/UserMan/UserMansu121.html,
  https://casa.nrao.edu/UserMan/UserMansu132.html
- CASA task docs on plotms (irrelevant options not hidden for CalTables):
  https://casadocs.readthedocs.io/en/v6.5.3/api/tt/casaplotms.plotms.html
- CASA Guides, *Data flagging with plotms*:
  https://casaguides.nrao.edu/index.php/Data_flagging_with_plotms
- "slow but powerful" plotms remark, VLBI CASA/AIPS comparison (2019):
  https://star.herts.ac.uk/regvlbi/files/mex19_rygl.pdf
- MIRIAD BLFLAG / TVFLAG single-key commands:
  https://www.atnf.csiro.au/computing/software/miriad/doc/blflag.html,
  https://www.atnf.csiro.au/computing/software/miriad/userguide/node61.html
- GitHub, downloading workflow artifacts:
  https://docs.github.com/en/actions/how-tos/manage-workflow-runs/download-workflow-artifacts
- nightly.link: https://nightly.link/
