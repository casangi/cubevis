# calplot C2: flagging calibration solutions (proposal, 2026-12-22)

Base: `calplot` at `6d202a5c`.

## 1. Does M0c need more for calplot? No.

What `toolbox/flagging` already gives, and what calplot uses as-is:

| Shared piece | calplot's use |
|---|---|
| `FlagDB` (ordered list, undo/redo, listeners, version, JSON Lines) | Subclass with calplot's delta type, as `visplot/flag_db.py` does |
| `FlagCommitter` (4 methods) | The reader implements them over `caltab.commit_flags` / `list_flag_backups` / `restore_flags` (built in C0) |
| `FlagFileMenu` (save, load, recover, backups, write with confirmation, remote autosave) | A calplot controller mixes it in: `APP_NAME="calplot"`, `BACKUP_EXT=".npz"`, `flag_source()` = the table |
| `strip.py` (strip, pin, Undo/Redo/Clear, Export/commit widgets, `wire_flag_actions`, `FLAG_RESPONSE_JS`) | Used unchanged. `resp.refresh` stays empty: calplot redraws its panel from its own reply handler after `cvApplyFlagResponse` |
| `FlagTool` (`cubevis/bokeh/tools`) | Works with no `state_source`: a drag sends the box; a click does nothing (its 1:1 zoom gives up quietly). Python ignores `at_pixel_res`. No TypeScript change |

What stays per application, as M0c intended (delta type, how a box
becomes a delta, the reaches, the writes), is calplot's to write in C2.
Nothing needs to move first.

## 2. Design (recommendations)

1. **A delta names solutions, not a box.** `CalFlagDelta{flag, points:
   [[time, antenna, spw, receptor, channel], ...], reach, reason}` with
   names (antenna, receptor) and values (time in s, spw id), not indices,
   so a saved file reloads on the same table opened again. A reach widens
   a column to `"*"`. A box drawn on phase-vs-time picks the points inside
   it in x *and* y; re-evaluating the box later would depend on the view
   (re-referencing, unwrapping), so it is resolved once, when drawn.
2. **Where you flag: the drill-down panel (One/Side/Over)**, as planned
   (plan 3.6 v1). Grid cells stay read-only; flag-in-cell remains the
   optional G4/C3.
3. **Box and point.** Flag / Unflag `FlagTool`s on each panel figure for
   the box. A click on a solution with Flag or Unflag active flags or
   unflags that one solution (a Bokeh `TapTool` with a CustomJS, active
   only while a flag tool is the active drag): EDITA's point edit.
4. **Reaches (EDITA)**, in the strip as checkboxes: *all receptors*,
   *all spectral windows*, *all antennas* (at those times), *all channels*
   (B and Tsys with channels: the whole spectrum at those times). EDITA's
   "all sources" is left out: in a cal table a source is a set of times,
   so it adds nothing a time box doesn't.
5. **Pending is applied in the reader, idempotently.** The reader keeps
   the flags as read; `apply_flag_deltas(deltas)` resets to them and
   applies the whole list. Undo/redo/clear and load just send the list
   again. Remote: the same call to the worker, so a reconnect to a new
   worker (which reopens the table) is put right by the next send.
6. **What you see.** A flagged solution disappears, as committed ones do
   now. With *Show flagged*: committed flags as gray crosses (today),
   pending flags as crosses in the flag color, so the edit is visible
   before it is written. Grid cells redraw too; the "% flagged"
   badge/sort counts pending.
7. **No preview step.** A box flags at once and Undo takes it back
   (EDITA, difmap). visplot's preview exists because a visibility box can
   reach millions of rows; a cal box is tens to thousands of solutions.
9. **"Describe pending flags"** (Darrell, 2026-12-22: yes, as visplot's).
   A button in the Flag drawer opens a page in a new tab: the summary
   (table, pending operations, undo/redo state, reaches and reason now
   set, not yet written), then each operation in order (flag or unflag,
   reason, reach, the solutions it names per antenna, SPW and receptor
   with times in UTC, and counts). It ends with a Python block that
   repeats the operations exactly with `CalTableReader.set_flags`
   followed by `commit_flags`. CASA `flagdata` lines are not offered at
   first: visplot removed its flagdata export, and point lists become
   one command per solution.
8. **Commit** through the shared menu: dry-run counts in the
   confirmation, write with backup and read-back (`commit_flags`), then
   the reader's "as read" copy is reset to what was written. Restore puts
   a backup back and redraws.

## 2a. C2a as built (2026-12-22, zip `calplot-c2a_6d202a5c.zip`)

- `toolbox/calplot/flags.py`: `CalFlagDelta` (points `(time, antenna,
  spw, receptor, channel)`, `"*"` for a widened column), `CalFlagDB`
  (JSON Lines `cubevis.calplot.flagdb` v1), `points_of`,
  `solutions_in_box` / `solution_at` and `delta_from_box` /
  `delta_from_click`.
- `panel.panel_points` split out of `panel_data`, so a box takes exactly
  what is drawn under it. `panel_data`'s output is unchanged (a test
  checks).
- Reader: keeps the stored flags; `apply_flag_deltas` (the whole list,
  idempotent, with a token); `pending_counts`; `CalSamples.pending`; the
  four `FlagCommitter` methods. A commit, reload or restore makes the
  written flags the new "stored".
- **Time matching (a finding):** TL016B's windows' solution times differ
  by 0.1–0.2 s, and its Tsys antennas have times of their own. A point
  names an antenna's nearest solution time in a window within 0.4 of
  that antenna's shortest spacing there (one solution: half its interval,
  at least 30 s). The "all spectral windows" and "all antennas" reaches
  therefore find the same interval and never its neighbour.
- Remote: worker methods for all of the above; each read carries the
  token, and a worker without the list says so, gets it and is read
  again.
- Shared menu: a backup entry's `summary` is shown in place of "N op(s)"
  (calplot's backups count solutions and rows).
- Test runners: `[run] remote = false` (and `--no-remote` / `--remote`)
  leaves out `CUBEVIS_TEST_KERNEL*` for every run, and calplot's browser
  `kernel` becomes `python3`.

## 2b. C2b as built (2026-12-22, zip `calplot-c2b_c6604ae4.zip`)

The Export / commit menu came along with C2b, because it is the shared
`FlagFileMenu`. C2c keeps the "Describe pending flags" page.

- `toolbox/calplot/flag_controls.py`: `CalFlagController(FlagFileMenu)`.
  - The pending list, reaches and reason.
  - `box` / `click` turned into operations through `panel_points`.
  - Replies carry `panels` (the panel refilled with its axes kept) or
    `grid` (the grid redrawn).
  - `build_widgets`: the flag strip, the Flag drawer and the confirmation
    box.
- Panel: Flag/Unflag `FlagTool`s and a `TapTool` (click while one is
  active) on both figures (`PanelFigures.add_flag_tools`);
  `fill(panels, keep)`.
- Window:
  - A Flag drawer: how to flag; Show flagged (moved there from View, as
    in visplot); Export / commit.
  - The flag strip under the plots, with its pin.
  - Keys F, U, Shift+U and B.
  - The status line shows "N flag operations not yet written".
  - New arguments `flag_reach=` and `flag_reason=`.
- Drawing: pending flags shown magenta (visplot's pending colour) with
  Show flagged on, in the panel and the grid. `CalGridSource.reload()`.
- Shared menu changes:
  - `CHANGE_NOUN` ("sample"; calplot: "solution") in commit and restore
    reports.
  - Remote restore no longer checks that the backup path exists locally
    (it is the worker's path). This was a bug in visplot too.
- Tests:
  - `test_calplot_flag_window.py` (12, including remote), added to the
    CI suite `calplot-flags`.
  - Browser step "flag": 15 tables local (279/279) and 2 with
    `--kernel python3` (39/39).
- Note: on `tl016b.gc` many solutions are drawn on one spot, so one click
  takes all of them (by design: what is drawn there).

## 2c. C2c as built (2026-12-23, zip `calplot-c2c_73d95b80.zip`)

- `toolbox/calplot/flag_report.py` builds the "Describe pending flags"
  page, opened in a new tab from a button in the Flag drawer (as in
  visplot). It shows:
  - a summary;
  - each operation (action, reason, reach, how it was made, the
    solutions per antenna, window and receptor, with channels and times
    in UTC);
  - Python that repeats the flags.
- **Change from the plan:** the script rebuilds the operations as
  `CalFlagDelta`s and calls `CalTableReader.apply_flag_deltas`, not
  `set_flags`, so it reproduces exactly the flags the session has. Its
  last line, `commit_flags()`, is commented out.
- A test runs the page's script and checks it gives the same flags. The
  browser step "flag" opens the page: 15 tables, 279/279.
- Still to do: Darrell's check that the flags read back in plotms and
  that `applycal` honours them.

## 3. Slices

| Slice | What | Exit |
|---|---|---|
| **C2a** | `CalFlagDelta`, calplot `FlagDB`, box/point → delta with reaches (`cal_flag_engine`), reader `apply_flag_deltas` + pending mask + the four committer methods; remote backend methods. Tests only | Flag/unflag/reach/undo/commit/restore round trips on the simulated tables and TL016B, local and remote |
| **C2b** | Flag drawer and strip; Flag/Unflag tools and point taps in the drill-down; pending drawn; status and pending count; keys as visplot's | Browser check: box and point flags, each reach, undo/redo/clear, on G, B, K, Fringe, Tsys |
| **C2c** | Export/commit menu (save/load JSON Lines, write, backups, restore, remote autosave); "Describe pending flags" page with its Python block; help and docs | Flag, undo, commit, reopen in plotms: the same flags; `applycal` flags the data (Darrell's check) |
