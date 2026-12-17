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
