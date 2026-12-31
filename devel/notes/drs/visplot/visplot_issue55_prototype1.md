# visplot #55, prototype 1: drawers, stepping chips, flag strip, keys

*2026-12-10, branch `55-second-ui-refactor` (after #49 merged). Follows
`visplot_issue55_layout_research.md` Proposal 1, with Darrell's choice
(2026-12-09): drawers open with a click, never on hover.*

## Revision 2 (2026-12-10, after Darrell's first look)

| Darrell asked | Done |
|---|---|
| The View dropdown did not close on a second click | View ▾ is now our own pop-up: a second click, a pick, `Esc` or a click elsewhere closes it |
| A history of views | **Recent** at the top of the View menu: the last 5 views chosen, newest first, for this session. Not saved in the preferences yet (see below) |
| The flag strip could pop down, e.g. as a tab | The **flag bar** (renamed from flag strip) is hidden unless you are flagging: it shows by itself while a Flag or Unflag tool is chosen on a plot, or while the Flag drawer is open. Its own 📌 (or key `B`) keeps it shown. Revision 3: a "Flag bar" tab at the bottom of the rail sat oddly above the bar, so the one Flag tab now covers both, with a pin on each part (the drawer's 📌 and the bar's 📌) |
| Move the layout buttons off the toolbar | Layout (One / Side / Over / Grid, labels shortened to fit), Row height and Export PNG are in the View drawer under **Layout**. Keys `1`–`4` still switch it, and the views set it themselves |
| Tabs along the bottom for flagging and view | Tried a Flag bar tab at the bottom of the rail; dropped in revision 3 (above). View stays one rail button (see below) |

The toolbar is now Plot, Reload, what is plotted (with ◀ ▶), View ▾ and
Help. It fits one line down to about 1100 px.

Where I pushed back:

- **No separate Layout tab.** Layout is part of how the data are shown,
  and the views already set it, so it sits in the View drawer. A fourth
  drawer would be one more place to look for a control used now and then.
- **View on the rail only once.** A second View tab at the bottom would
  open the same drawer from two places.
- **Flag bar shows by itself while flagging.** The point of the bar is to
  see what a box will reach at the moment you draw it. If it stayed
  collapsed while flagging, it would be easy to flag with a reach you
  did not mean. So it follows the flag tool, and the tab only keeps it
  shown the rest of the time.
- **History saved in preferences: not yet.** Recent views are useful
  within a session (survey view, then look closely, then back). Across
  sessions they describe a different data set, so they mostly mean "my
  usual views", which the preferences' layout and defaults already
  cover. Saving them is a small change if the team wants it.
- **"Back to where I was"** for astronomers usually means the same view
  *and* the same baseline / antenna and panel settings, not only the
  preset. Recent views re-run the preset on the current selection. Real
  "back" would need a snapshot of the selection and panel settings, for
  which "Describe this plot" already builds the reproducing call. That
  could become bookmarks later. Worth asking the team whether they miss
  it.

## What changed (prototype 1)

| Before | Now |
|---|---|
| One long sidebar (Source, Data, Flagging, Panels), hidden with ⟨ on the toolbar | A **rail** down the left edge with **Data**, **View** and **Flag**. A click opens that drawer; another click on it, `Esc` or ✕ closes it |
| The sidebar pushed the plots over | A drawer **floats over** the left of the plots, so the plots keep the full width and nothing redraws. **📌 Pin** docks it beside the plots, as the sidebar was |
| Twelve preset buttons on the toolbar, wrapping on a laptop | The same buttons, **grouped** in the View drawer (Survey / One baseline / Band and interference), and a **View ▾** menu on the toolbar. The menu names the last view chosen |
| Stepping (◀ ✱ ▶) only beside each heading in the sidebar | The toolbar shows **what is plotted**: Field, SPW, Corr, Scan, Ant, BL, each with its value (▶ name while stepping). ◀ ▶ step from there. A click on a name opens the Data drawer |
| Flag reaches, reason and Undo inside the Flagging section | A **flag strip** under the plots: reaches, reason, Undo / Redo / Clear and the pending count. It is always visible, so you can see what a box will cover. Filter, Preview, display and export / commit stay in the Flag drawer |
| `?` for help on the control under the pointer | Plus a small set of **keys** (below). `?` with nothing under the pointer lists them |
| Light / Dark on the toolbar | In the View drawer (Panels) |
| `sidebar_open` preference, default on | Default **off**: every drawer starts closed. On, the Data drawer starts open and pinned |

Keys. They are ignored while typing in a field or table, and when Ctrl,
Cmd or Alt is held. In a notebook they work only while the pointer is
over that visplot.

| Key | Does |
|---|---|
| `←` `→` | previous / next baseline, and plot |
| `Shift+←` `Shift+→` | previous / next antenna, and plot |
| `[` `]` | previous / next spectral window, and plot |
| `{` `}` | previous / next field, and plot |
| `Enter` | Plot ▶ |
| `U`, `Shift+U` | undo / redo the last flag |
| `R` | Flag reaches, Baselines: the next choice |
| `1` `2` `3` `4` | One / Side by Side / Over / Under / Grid |
| `D` `V` `G` | open or close the Data / View / Flag drawer |
| `Esc` | close the drawer, unless it is pinned |

Every key and every toolbar ◀ ▶ press an existing button's own callbacks,
so a key does exactly what its button does.

## Code

- `visibility_plotter.py`
  - `_build_sidebar`: the drawers (`self._drawers`), their header (title,
    Pin, ✕) and the rail (`self._rail`, `self._rail_btns`).
    `self._sidebar_col` is still the container, now holding the header and
    the three drawers.
  - `_DRAWER_JS`: `window.__cvDrawerFor[uid].open(name)` and `.pin(on)`,
    per plotter (a notebook can hold several). `uid` is
    `self._hotkey_scope_id`, which existed but was unused.
  - `_build_views`, `_build_step_strip`, `_install_hotkeys`: new.
    `_STEP_SUMMARY_JS` fills the chips; `_HOTKEYS` / `_HOTKEYS_JS` are the
    keys.
  - `_build_layout`: the body row is rail, drawer container, plots
    (`position: relative`, the box a floating drawer is placed in). The
    flag strip sits above the status area. The root has
    `cv-root-<uid>`.
- `flag_controls.py`: `build_widgets(strip=True)` puts reaches, reason,
  Undo / Redo / Clear and the info line in `self.strip`.
- `prefs.py`: `sidebar_open` defaults to False.
- Tests: `tests/manual/visplot/test_drawers.py` (new, in the
  `visplot-panels` quick suite), plus updates to `test_prefs.py` and
  `test_flag_reach.py`. `test_hrs_presets_diff_phase.py`'s
  "help is wired everywhere" test already failed before this change: it
  expected the Open MS help (#49) on a plotter that does not own its tab,
  where the button is not offered. It now leaves that help out there.
- Checked: the quick tests (`tests/ci/run.py`, the visplot suites and
  syntax) pass. The visplot test files touching the sidebar, presets,
  stepping and flagging pass on the tiny MS. Tests that need the TW Hya
  MS (field 3c279) were not run: no TW Hya data in the cloud session.
  The browser side was checked with `devel/tools/visplot_headless` at
  1700 x 1100 and 1440 x 900.

## Not done yet (on purpose, for after the team has tried it)

- The user documentation (`docs/source/applications/visplot*.md`) still
  describes the sidebar and the toolbar presets.
- The gear columns are unchanged (still beside their panels). Floating
  them over the panel edge is the follow-on from the research note, §3.2 (f).
- No workflow modes (Proposal 3).
- The toolbar fits one line at 1700 px. Narrower, it wraps to two lines
  (the chips take the room the presets did; the layout buttons were
  narrowed to make space). If that bothers people, the fixes are shorter
  chips or the layout buttons as a menu.
- The theme starts dark in the headless check even with `theme=light`.
  Not looked into; it may be the headless browser.

## What to ask the team

- Did you pin a drawer? Which one, and did it stay pinned?
- Could you always tell what a flag box would cover before you drew it
  (the flag strip)?
- Which keys did you use without looking them up (`?`)? Which were
  missing?
- Did the chips tell you what is plotted without opening Data?
- Is the View menu or the View drawer the way you pick a view?

## Revision 4 (2026-12-10)

Darrell's feedback on revision 3, and what changed:

| Feedback | Change |
|---|---|
| Reload, View and Help stay white in dark mode | They take the theme like the drawers' buttons. Plot ▶ keeps its green |
| Rail tabs: maybe light blue, darker when selected; the same in both themes | Done as suggested, and fixed in both themes: pale blue tabs (`#d6e4fb`, navy text) and the open drawer's tab strong blue (`#2563eb`, white text) |
| Pinned panels cover the plot | A bug: pinning showed the pin as on but left the drawer floating. Bokeh keeps a style that is deleted from `.styles` on the element, so `position: absolute` stayed. Each floating style is now overwritten, and pinning moves the plots over (they scroll sideways if they do not fit) |
| The bottom bar takes plot room, and can run past the bottom of the window | The bar never overlays the plots: the plot area gets shorter and scrolls ("more below"). The pending count now sits under Undo / Redo / Clear, so the bar is one line in a 1300 px window (about 100 px). It could not be made to run past the window here (1300×800 and 1100×650, headless Chrome); a screenshot of that case would help |

Light mode also had pale text that the theme switch did not reach: the rail and flag bar backgrounds, the toolbar's chips, the View drawer's captions and the Flag drawer's notes, and the Layout heading.

- **Code:** these colors are now CSS custom properties (`--cv-bar-bg`, `--cv-bar-border`, `--cv-chip-c`, `--cv-chip-b`, `--cv-muted`). The theme switch sets them on `<html>`, and they inherit into each widget's shadow root, which a page-level class rule cannot reach.
- **Suggestion:** with the drawer pinned, Height "fit" makes the plots fill what is left. The default height is fixed at 550 px, so the plot area scrolls instead.

## Revision 5 (2026-12-11): Bokeh attribution

The plots' toolbars no longer show Bokeh's logo (#57), because users clicked it and ended up at bokeh.org. Darrell wants visplot to still say what it is built with, outside the menus and controls.

- **Where:** the right end of the status line, at the bottom right. It shows Bokeh's own 20 px logo (from bokeh.min.js, embedded) and the word "Bokeh", dimmed.
- **Hover:** "visplot (cubevis *version*) is built with Bokeh *version* ...". The cubevis version is there so testers can quote it in a report.
- **Click:** opens bokeh.org in a new tab, so the session is not lost.
- It hides with the status line while help is shown, like the rest of that line.

## Before a devel release (suggestions, 2026-12-11)

1. **User docs and the key sheet:** the user docs still describe the old sidebar and toolbar. A one-page "what changed" note (the rail and drawers, pins, the View menu and Recent, the chips with stepping, the flag bar, the keys) would save each tester from finding it all alone.
2. **Light theme at launch:** `theme='light'` (or the saved pref) gives light colormaps on a dark page. This happens on the unmodified branch too (8ad53392), headless; check it in a real browser. Light/Dark in the View drawer works.
3. **Browsers:** checked only in Chrome. The rail's vertical labels (`writing-mode`) and the CSS custom properties should be checked in Safari and Firefox.
4. **Jupyter:** the drawers and keys are kept per plotter for a notebook with several visplots, but this was not tried in a real notebook.
5. **Prefs:** `sidebar_open` now means "Data drawer pinned at start". The flag bar's pin and the Recent views are not saved. That is fine for a first round; ask testers whether they miss them.
6. **Full test suite:** the TW Hya-dependent tests (e.g. test_layout_pin_and_stepping) cannot run in the cloud env; run them locally before tagging.
7. **Feedback:** give testers a short list of what to try and a place to report it (an issue template or one tracking issue). Ask them to include the version from the Bokeh mark's hover.

## Revision 6 (2026-12-11): page-load scripts in a tab

`theme='light'`, or a saved light pref, opened with light colormaps on a dark page. The cause was wider than the theme: `_on_document_ready` put its callbacks on `curdoc()` as DocumentReady callbacks. But the page a tab gets is saved from the app context (`BokehAppContext.show` → `save(self, ...)`), and that document never carried them. So in a tab, none of these ran:

- the startup light theme;
- **?** opening the documentation (the key sheet still showed; it comes from a different script);
- the remote connection status in the busy chip;
- the no-autofill and text-input view guards.

They are now init scripts of the plotter's own app context, which run as the page loads, in a tab and in a notebook alike. Because each plotter has its own context, the second tab of Open MS no longer needs `_forget_earlier_tab_scripts`. That function stays for the curdoc() fallback (no app context). test_open_ms checks the new arrangement.

## Installing the branch for testers

The JavaScript is prebuilt and committed (`cubevis/__js__`), so pip can build the branch straight from GitHub. It needs only git and pdm-backend, and pip fetches pdm-backend itself. Checked here: it builds `cubevis-1.1.11.devN+g<commit>`.

    pip3 install "cubevis[visplot] @ git+https://github.com/casangi/cubevis@55-second-ui-refactor"

- **Update** to the latest push (dependencies untouched):

      pip3 install --force-reinstall --no-deps "cubevis @ git+https://github.com/casangi/cubevis@55-second-ui-refactor"

- **Back to the release:** `pip3 install cubevis==1.1.10`
- **The version** is shown in the Bokeh mark's hover at the bottom right, e.g. `1.1.11.dev12+g28885dd`. The `g…` part is the commit.
- **Remote kernels:** the kernel side must match by fingerprint, and a branch build matches no release. Those testers need a clone, `pip3 install .` from it, and `python -m cubevis.setup HOST --devel` (not tried here: no ssh rig). Local testing needs none of this.
- **Without git:** build one wheel (`pip3 wheel --no-deps git+https://...@55-second-ui-refactor`, about 2.5 MB) and share the file, e.g. as a GitHub pre-release asset. The research note's rolling pre-release is the automated form of this.

## Revision 7 (2026-12-11): tests the layout change broke

Darrell's local run (TW Hya) failed `test_root_body_plot_area_and_sidebar_use_stretch_both_sizing`, then seemed to hang in `test_gear_column_has_no_close_glyph_in_page`. Fixed in the tests; nothing in the code needed to change:

- **stretch_both:** the body row is now rail, drawer, plot area, grid area, so the plot area is `children[2]`. A floating drawer's `height: 100%` is allowed: it is absolute, outside Bokeh's layout, so nothing reasserts it. The same applies in `test_sidebar_has_no_leftover_height_override`.
- **The "hang":**
  - The test rendered the whole page and asserted that it held no ✕. The drawer header's close is a ✕, so the test failed.
  - pytest then built its failure diff of the page's HTML, megabytes with the TW Hya data, and that is what took forever.
  - The two gear-column tests now walk the gear column's layout tree, not `references()`: since #55 the Plot button's callbacks name the drawers, so references reach the whole page. They also check that the drawer's close is the only ✕ on the page.
- **test_panel_sizes:** it found "the toolbar" as the first wrapping row, which can now be the flag bar. It uses `_toolbar_row` instead.

**How this was checked here:** a stand-in MS was made from the tiny CI MS, with field `3c279` and correlations XX, YY. Every `tests/manual/visplot/test_*.py` was then run with it, before and after the refactor (8ad53392). Failures that are the same on both come from the stand-in data, not the GUI: TW Hya antenna names and counts, flag commit and frame cache. After these fixes, none are left that the refactor caused.

## Revision 8 (2026-12-11): a test runner with a saved setup

`tests/manual/visplot/run_suite.py` (see that directory's README) replaces running `pytest test_*.py` from shell history.

- **Setup:** read from `visplot-tests.toml`, which `--init` writes. It holds the env (MS, PS, the remote kernel, the frame cache) and the run options (files, skips, timeout, open files, outdir).
- **Memory:** it runs each file in its own process, and `_backend_matrix` files once per backend. One pytest process for everything held the process-wide frame cache (8 GiB as Darrell ran it) and every plotter until the end. On macOS that brought up the "quit some applications" prompt unless Chrome was closed.
- **Runs:** each run gets a directory of logs, `summary.txt` and `results.json`. The summary ends with what changed since the previous run. `--failed` reruns only the failures, `-k` picks files by name, and `--list` shows the plan.
- **Fixtures:** three module fixtures now close their plotter: test_info_block_integration, test_frame_cache and test_colorize_by_axis_part5d_legend_status.
- **Old script:** `devel/tools/visplot_headless/runtests.sh` is left in place and notes that it is superseded.
