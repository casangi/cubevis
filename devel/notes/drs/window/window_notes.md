# The shared window: notes

*`cubevis.toolbox.window` (and, from M0c, `cubevis.toolbox.flagging`): what
visplot and calplot share, moved out of visplot. The plan and the rule are
in `devel/notes/drs/calplot/calplot_c1_proposal.md` section 10 (on the
`calplot` branch). One section per slice.*

Agreed with Darrell, 2026-12-16:

- The M0 slices are done on `55-second-ui-refactor`, as a visplot refactor
  that changes nothing the evaluators of #55 see, before work on #55's
  review points begins. Those points then land in the shared code, and
  calplot gets them too.
- Two subpackages, not one: `toolbox/window` (the window) and
  `toolbox/flagging` (edits to flags, whatever holds them). They are sets
  of objects inside cubevis, not packages of their own.
- Code moves when a second application needs it, as it is; it is made
  general only where that application needs it to be.

---

## 1. M0a: the window's constants and four modules (2026-12-16, base `f522cbb2`)

### What moved

**25 constants** from `visibility_plotter.py` (546 lines, each with the
comments above it), into six modules. Their names lose the leading
underscore; `visibility_plotter` imports each back under its old name, so
every use, and every test that reads `vp._NAME`, is unchanged.

| Module | Constants |
|---|---|
| `theme` | `DARK_TABLE_CSS`, `LIGHT_TABLE_CSS`, `DARK_WIDGET_CSS`, `LIGHT_WIDGET_CSS`, `DARK_TABS_CSS`, `LIGHT_TABS_CSS` |
| `drawers` | `RAIL_WIDTH`, `DRAWER_FLOAT_STYLES`, `RAIL_BTN_CSS`, `DRAWER_JS`, `DRAWER_CALL_JS` |
| `view_menu` | `VIEW_MENU_JS` |
| `toolbar` | `CHIP_CSS`, `ICON_BTN_CSS`, `GEAR_ICON_SVG`, `GEAR_ICON_DATA_URI` |
| `status` | `STATUS_HEIGHT`, `HINT_ALERT_ROW_PX`, `SHOW_HINT_JS`, `NOTIFY_CHANGED_JS`, `HIDE_HINT_JS`, `STATUS_TEXT_CUE_JS` |
| `page` | `CONNECTION_STATUS_JS`, `TEXT_INPUT_VIEW_GUARD_JS`, `NO_AUTOFILL_PAGE_JS` |

**Four modules**, moved whole with `git mv`:

| Old | New |
|---|---|
| `toolbox/visplot/prefs.py` | `toolbox/window/prefs.py` |
| `toolbox/visplot/help_text.py` | `toolbox/window/help_text.py` |
| `toolbox/visplot/iteration_step.py` | `toolbox/window/iteration_step.py` |
| `toolbox/visplot/open_ms.py` | `toolbox/window/open_tab.py` |

Each old file is now an alias of the moved module (`sys.modules[__name__]
= moved`), as G1a did for `gridplot`: old imports, `from ... import`, and
monkeypatches reach the moved module. iclean (which reads `prefs`), the
casashell wrappers and the tests are unchanged.

The cut was made with a script that finds each constant with Python's own
parser, takes the comment lines directly above it and a note string
directly after it, checks no two cuts overlap, and writes the modules.
Runs of four or more blank lines left behind were reduced to three; the
file's syntax tree is unchanged by that (checked).

### What did not move, and why

They name visplot's own controls, so moving them as they are would put
visplot in the shared code. They come in M0b, split into what is shared
and what each application passes in:

- the keys: `_HOTKEYS` (visplot's bindings) and `_HOTKEYS_JS` (the handler,
  with visplot's bindings and the title "visplot keys" in it);
- the chips' contents: `_STEP_SUMMARY_JS` (field, SPW, correlation, scan,
  antenna, baseline);
- the theme switch: `_THEME_RESTYLE_JS` (a list of visplot's widgets);
- the drawer titles (`_DRAWER_TITLES`) and View groups (`_VIEW_GROUPS`);
- the rail's, drawers' and toolbar's construction (`_build_sidebar`,
  `_build_toolbar`, `_build_status_bar`);
- the flag strip (`_FLAG_STRIP_JS`): M0c, to `toolbox/flagging`;
- the sidebar section colors (`_SECTION_DARK`, `_SECTION_LIGHT`): their
  note sits after `_CMAP_TEXT_LIGHT`, which is visplot's; left for M0b.

Also unchanged for now: `open_tab.list_dir` recognizes measurement sets
only (it asks visplot's `data_format`, lazily). calplot adds cal tables
when it opens one.

### Checks

- **The page is the same, byte for byte.**
  `devel/tools/window/page_json.py` builds visplot's whole page (every
  Bokeh model, property, CSS sheet and JavaScript callback) and writes it
  as JSON; ids repeat between runs (Bokeh's simple ids, and `uuid4`
  seeded before cubevis is imported), and binary buffers are written as a
  hash of their bytes. Two runs before the move: identical. Before and
  after, on the quick tests' tiny MS: **identical**, for the default
  layout and for `layout="grid"`.
- **New tests**, `tests/manual/window/test_window_moves.py` (14, in a new
  quick-test suite `window`): the old module names are the moved modules;
  `visibility_plotter` holds each moved constant under its old name, as
  the same object; the status heights and the rail width still reach the
  JavaScript that uses them; `cubevis.toolbox.window` imports nothing of
  visplot.
- **Quick tests** (`tests/ci/run.py`) and **visplot's whole manual
  directory** (`tests/manual/visplot/run_suite.py`, one process per file,
  with `MS` set to the tiny MS): run on an untouched checkout and on the
  moved code, and compared file by file. Results: section 1.1.

### 1.1 Results

**Quick tests**, before and after: the same suites pass; `setup` fails in
both (no `ssh` in the sandbox); the new `window` suite passes.

**visplot's manual directory**, 126 files, `MS` = the tiny MS, one process
per file, frame cache 1 GiB (two runs at once with 4 GiB each ran the
sandbox out of memory; those results were thrown away and both runs
repeated one after the other):

| | ok | FAIL | no tests |
|---|---|---|---|
| Untouched (`f522cbb2`) | 97 | 24 | 5 |
| Moved | 96 | 25 | 5 |

The 24 files that fail before the move fail the same way after it (same
counts per file); most expect the TW Hya data set, not the tiny MS. The
one new failure was `test_colormap_sync.py::TestWiring::
test_page_wide_no_autofill_installed`, which looked for the autofill
JavaScript in `visibility_plotter.py`'s source text. That test now checks
`window.page.NO_AUTOFILL_PAGE_JS` and that visplot uses it; it and the
other files that read moved constants (`test_help_text`,
`test_raster_phase_stats`) pass, 520 tests.

### Notes for later

- **Log names.** The moved modules log under their new names
  (`cubevis.toolbox.window.prefs`, `...open_tab`), so messages from them
  now carry those names.
- **The `setup` quick test fails in the sandbox before any change**: it
  needs `ssh`, which the sandbox does not have.
- `page_json.py` is worth keeping for M0b and M0c, where code moves out of
  `_build_sidebar` and `_build_toolbar`: the page must come out the same.

---

## 2. M0b1 and M0b2: the status area and the drawers as classes (2026-12-16, base `a2ff7321`)

Branch `shared-toolbox` (Darrell, 2026-12-16, from `55-second-ui-refactor`
with M0a committed as `a2ff7321`).

M0b is split in four, so each part can be checked on its own:

| Slice | What | How it is checked |
|---|---|---|
| **M0b1** | the status area: `window.status.StatusArea` | page identical |
| **M0b2** | the drawers and the rail: `window.drawers.Drawers` | page identical |
| M0b3 | the page around them (`_build_layout`: the page's CSS and background, the body row, the root column, the page-wide scripts) | page identical |
| M0b4 | the toolbar's frame, the keys and the theme switch, whose JavaScript names visplot's controls today | JavaScript changes, so not identical: tests and a check in a browser |

### M0b1: `StatusArea`

`_build_status_bar` made the status line, the message line, every help
row, the area's fixed height and the JavaScript that keeps them in step.
The making moves; what is shown stays. `StatusArea(status_text)` makes the
two lines and their row; `area.hint(spec)` makes a help row (a plain
string, or (tracking, label) for **?**); `area.finish(hints)` caps each
row at the area's height, wires the message line's JavaScript
(`NOTIFY_CHANGED_JS`, `STATUS_TEXT_CUE_JS`) and returns the column. visplot
still decides which help rows exist and keeps each as `self._hint_<name>`
(its `_hover` and `_hint_divs` find them there). The styles are
`HINT_STYLE`, `STATUS_STYLE`, `NOTIFY_STYLE`.

### M0b2: `Drawers`

`_build_sidebar` built the drawer container, each drawer, the header
(title, 📌, ✕) and the rail. `Drawers(contents, titles, start=, pinned=,
uid=, width=, column_width=, stylesheet=, title_color=, hover=)` does it
now; `script_args()` gives `DRAWER_JS`'s arguments for the page script in
`_build_layout`. visplot gives the drawers' contents, the titles
(`_DRAWER_TITLES`), the drawer open at start (the `sidebar_open`
preference), its sizes and section color, and `hover` (its `_hover`, which
attaches a help row). The attributes visplot had (`_drawers`,
`_drawer_title`, `_drawer_pin`, `_drawer_close`, `_sidebar_col`,
`_rail_btns`, `_rail`) are the frame's models, so everything that used
them is unchanged.

### Checks

- **The page, before and after**, with `page_json.py`, which gains
  `--canonical` (ids renamed by where they first appear, so the same
  models made in another order still compare equal) and `--prefs` (a
  preference layer as JSON). Identical, **with Bokeh's own ids too** (the
  models are made in the same order as before), for: the default page;
  `layout="grid"`; and the Data drawer open and pinned in the light theme
  (`--prefs '{"app": {"sidebar_open": true, "theme": "light"}}'`, compared
  with the untouched `f522cbb2`).
- **New tests** in `tests/manual/window/test_window_moves.py`: the status
  area's lines, rows, height and wiring; the drawers floating or pinned,
  the drawer open at start, the rail's buttons, `hover` called for each
  control, `script_args`. 16 tests.
- **visplot's files that cover these parts**, one process each, against
  the untouched code: `test_drawers` 24, `test_help_labels` 7,
  `test_build_layout_visibility` 6, `test_flag_reach` 56,
  `test_startup_settings` 6, `test_open_ms` 15, `test_prefs` 82: as
  before. `test_layout_pin_and_stepping` fails as before on the tiny MS.
  `test_help_text` had one failure, a test reading the moved lines from
  `visibility_plotter.py`'s source; it now reads them from `StatusArea`'s
  and checks that visplot uses it (166 pass).
- Eight test files in **one** pytest process ran the sandbox out of
  memory; run them one per process (`run_suite.py` does).

---

## 3. M0b3: the page around the drawers and plots (2026-12-16, base `936c6948`)

### What moved, to `window/page.py`

- Two page scripts from `visibility_plotter.py`, unchanged:
  `MORE_BELOW_JS` (the "more below" chip on an overflowing plot area) and
  `VIEW_GUARD_JS` (the orphaned-twin view guards, at page load and in
  doPlot). visplot imports both under their old names.
- From `_build_layout`: `PAGE_BACKGROUND_JS` (the page's dark background
  before anything renders) and `PAGE_CSS` with `page_css_div()` (the light
  theme's overrides for the drawers, rail and flag strip, and html/body
  height for the root's stretch); `body_row(*children)` (rail, drawers,
  plot areas, side by side, `position: relative` for a floating drawer);
  `root_column(*children, uid=)` (`stretch_both`, classes `cv-root`,
  `cv-root-<uid>`).
- From `_on_document_ready`: `on_document_ready(app_context, cb,
  description=, tab_scripts=)`. visplot passes its description and, when
  it owns a tab, its list of tab scripts (issue #49).

visplot still decides what goes in the body and below it (grid area, grid
readout, flag strip, status area, flag preview box) and installs its own
page scripts (`_install_*`) through `on_document_ready`.

### A gap in the page check, closed

`page_json.py` wrote the layout only. The app context, which holds the
**init scripts** (the page scripts and their arguments, such as
`DRAWER_JS`'s from M0b2), was not in it, so changes to them would not have
shown. It now adds the app context to the document it writes, and writes
the comm manager's port (random on every run) as 0.

With that, every M0 slice so far is checked against the untouched
`f522cbb2`: **identical, layout and init scripts**, for the default page,
`layout="grid"`, and the Data drawer open and pinned in the light theme,
with model ids renamed (`--canonical`) and with Bokeh's own ids.

### Tests

- `tests/manual/window/test_window_moves.py`: the page helpers (CSS,
  body row, root column, the two scripts), `on_document_ready` with an
  app context and without one (curdoc and the tab scripts). 19 tests.
- `test_checkbox_guard.py` rebuilt doPlot's JavaScript from the modules'
  source and read `_VIEW_GUARD_JS` from `visibility_plotter.py`; it now
  reads `VIEW_GUARD_JS` from `window/page.py`, and checks that the guards'
  one copy is there and none is left in visplot. 2 pass.
- visplot's files that cover the page, tabs and layout, one process each,
  against the untouched code: `test_page_reattach` 20,
  `test_build_layout_visibility` 6, `test_notebook_cell_display` 21,
  `test_showable_notebook_script` 6, `test_colormap_sync` 31,
  `test_tab_transport` 20, `test_drawers` 24, `test_help_text` 166,
  `test_open_ms` 15, `test_startup_settings` 6, `test_custom_window` 15,
  `test_flag_reach` 56, `test_raster_phase_stats` 323: as before.
  `test_info_block_integration` and `test_panel_sizes` fail on the tiny MS
  as before (they need TW Hya); the first checks the built page, not the
  source, so the move does not touch it.

## 4. M0b4: the keys, the chips, the toolbar row, the theme switch (2026-12-16, base `5957cd5d`)

The last part of M0b. Each of these mixed what any cubevis window does
with what visplot does, so each is split: the frame goes to `window/`,
visplot keeps its own part and composes the two. Composed, each script is
the same string as before, so the page check still applies.

### What moved

- **Keys**, new `window/keys.py`: `keys_js(cases, helpers=, title=)`.
  The frame is what any application's keys need: act only over the
  application in a notebook (always when it owns the window), leave typing
  and Ctrl / Cmd / Alt alone, `?` shows the key sheet (titled by `title`,
  rows from the `keys` arg), Esc closes an unpinned drawer, and `press(b)`
  runs a button's own callbacks. visplot keeps its key table (`_HOTKEYS`),
  its stepping helper (`_HOTKEY_STEP_JS`) and its cases
  (`_HOTKEY_CASES_JS`: arrows, brackets, Enter, U, R, 1-4, D V G, B);
  `_HOTKEYS_JS` is now `keys_js(...)` of those.
- **Chips**, `window/toolbar.py`: `chips_js(values)` is the frame of
  `_STEP_SUMMARY_JS` (`esc`, `pick` -- a selection table's ticked rows or
  the row being stepped -- and drawing each chip, a click opening the Data
  drawer); visplot keeps `_STEP_VALUES_JS`, which reads its field, SPW,
  correlation, scan, antenna and baseline controls. `CHIPS_LATER_JS` is
  `_STEP_SUMMARY_LATER_JS`. `step_chips(axes, stylesheets=, btn_dims=)`
  builds the chips and their ◀ ▶ (from `_build_step_strip`).
- **Toolbar row**, `window/toolbar.py`: `toolbar_row(*groups)` with
  `separator()` between groups, wrapping in a narrow window (from
  `_build_toolbar`). visplot passes its groups: Plot and Reload, what is
  plotted, View, Help and the grid's navigation.
- **Theme switch**, `window/theme.py`: `THEME_RESTYLE_JS`, moved
  unchanged. Every block in it already runs only for the parts it is
  given, so calplot passes what it has. The callback around it stays
  visplot's: it asks visplot's server side for re-shaded images.

### Checks

- Page JSON against the untouched `f522cbb2`: identical with `--canonical`
  for the default page, `layout="grid"`, and the Data drawer open and
  pinned in the light theme. With Bokeh's own ids the only difference is
  the ids of the three separators, now created after the controls beside
  them (24 id lines; nothing else).
- In Chromium (`devel/tools/visplot_headless`, tiny MS), before and after,
  same results: V opens the View drawer, Esc closes it, D opens Data; →
  steps to the first baseline and plots, and the BL chip shows
  `▶ test_antenna_0&test_antenna_1`; `?` away from any control shows
  "visplot keys" and the sheet, a key closes it; the theme switch turns
  the page white and the label to "🌙 Dark", and back.
- `test_drawers.py` runs `_HOTKEYS_JS` under node (the inner-loop keys,
  typing and modifiers, notebook scope): 12 pass, as before.
- `test_window_moves.py`: each composed script equals the frame around
  visplot's part; the frames name none of visplot's controls;
  `step_chips`, `toolbar_row`; and the key frame under node with another
  application's key table (its own key, Esc, `?` with the sheet titled
  "calplot keys"). 25 tests.
- `test_colormap_sync.py` checked the restyle's text in visplot's source;
  it now reads `THEME_RESTYLE_JS` from `window/theme.py`. 31 pass.
- `test_time_gaps` 17, `test_freq_gaps` 50, `test_scatter_time_gaps` 32,
  `test_help_text` 166, `test_checkbox_guard` 2, `test_scatter_presets`
  24, `test_time_labels` 29, `test_panel_sizes` 26 (9 skip): as before.

### Not moved

visplot's key table and cases, its chips' values, which controls its
toolbar holds, and the theme callback's request for re-shaded images.
Flagging's shared parts (flag bar, FlagDB, committer interface) are M0c,
into `cubevis.toolbox.flagging`, before calplot's C2.
