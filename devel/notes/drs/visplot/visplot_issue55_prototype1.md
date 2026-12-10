# visplot #55, prototype 1: drawers, stepping chips, flag strip, keys

*2026-12-10, branch `55-second-ui-refactor` (after #49 merged). Follows
`visplot_issue55_layout_research.md` Proposal 1, with Darrell's choice
(2026-12-09): drawers open with a click, never on hover.*

## What changed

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
