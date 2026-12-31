# The shared flagging objects (`cubevis.toolbox.flagging`)

M0c of the calplot plan (`devel/notes/drs/calplot/calplot_c1_proposal.md`,
section 10): the parts of flagging that calplot needs as much as visplot,
moved out of `toolbox/visplot`. As with `toolbox/window`, it is not a
package of its own, and it imports neither application. Three slices:

| Slice | What | Status |
|---|---|---|
| M0c1 | `FlagDB` (delta type supplied by the application) and `FlagCommitter` | section 1 |
| M0c2 | The Export / commit menu's logic: save, load, recover, list and restore backups, commit with its confirmation, autosave | section 2 |
| M0c3 | The flag strip's frame: pin, Undo / Redo / Clear, the count, the reason, how pending flags are shown | section 3 |

What stays visplot's: `FlagDelta` and its evaluation (`flag_model`,
`flag_engine`), the flag reaches, the filters, turning a drawn box into a
proposal (`FlagController.build_request` / `evaluate`), and the writes
themselves (`flag_commit`, `flag_casa`). They are about visibilities.

## 1. M0c1: FlagDB and the committer interface (2026-12-16, base `70d65dad`)

### What moved

- `toolbox/flagging/db.py`: `FlagDB`, unchanged in behavior. What it needs
  from a delta is listed in its docstring: `delta_id`, `seq`,
  `with_seq(n)`, `describe()`, `to_dict(json_safe=True)`, `from_dict` on
  the class. An application subclasses it to name `delta_type`,
  `JSONL_FORMAT` and `JSONL_VERSION`. `parse_jsonl` became a classmethod
  (it reads with `cls.delta_type`); calls through the class work as before.
- `toolbox/visplot/flag_db.py` is now that subclass, with visplot's
  `FlagDelta` and format (`cubevis.visplot.flagdb`, version 2); its module
  constants `JSONL_FORMAT` / `JSONL_VERSION` stay for `flag_export` and
  `flag_controls`.
- `toolbox/flagging/commit.py`: `FlagCommitter`, a Protocol of the four
  methods the Export / commit menu uses -- `flag_commit_capabilities`,
  `commit_pending_flags`, `list_flag_backups`, `restore_flag_backup` --
  and what each returns. visplot's readers already have them (the local
  reader, the remote reduction context, the data backends). calplot's
  reader gets them in C2, over `cubevis.xarray.caltab`'s `commit_flags`,
  `list_flag_backups` and `restore_flags`.

`FlagDB.commit(context)` stays: tests use it. The menu writes through the
committer and then calls `clear(record=False)`.

### Checks

- `tests/manual/flagging/test_flagging_moves.py` (new, 8 tests, CI suite
  `flagging`): the package imports no application; `FlagDB` with a delta
  type that is not visplot's (add, undo, redo, clear and its undo,
  listeners, version; JSON Lines round trip); a `FlagDB` without a delta
  type refuses to read; commit through a context; the Protocol;
  visplot's readers have the four methods; visplot's `FlagDB` is the
  shared one with its own format.
- visplot's flag files, one process each, on the tiny MS, against an
  untouched `70d65dad`: `test_flagdb_v2` 53, `test_flag_commit` 19,
  `test_flag_filters_curated` 32, `test_flag_reach` 56,
  `test_flagdb_remote` 13, `test_remote_flagging` 11, `test_view_state`
  40, `test_baseline_combine` 73, `test_cell_widths` 55,
  `test_raster_grid` 83 (3 skip), `test_raster_zoom` 48,
  `test_scatter_average` 35, `test_flag_commit_real` (2 skip, needs a
  real MS): the same.

## 2. M0c2: the Export / commit menu's logic (2026-12-17, base `bf4c1d32`)

### What moved

`toolbox/flagging/menu.py`: `FlagFileMenu`, a mixin; visplot's
`FlagController` inherits it. Moved from `FlagController` without change
of behavior: `export`, the autosave (`autosave_path`,
`_schedule_autosave`, `_autosave_now`, `autosaved`), `capabilities`,
`export_options`, `_json_header`, `load_jsonl`, `list_flag_files`,
`_default_path`, `_refuse_existing`, `_export_action`, `_do_commit`, and
from `handle_action` the menu's and the strip's actions as `menu_action`
(undo, redo, clear, a write or restore confirmed or cancelled, `export`,
`export_jsonl`). `NOTIFY_OK` / `NOTIFY_WARN` moved with it; visplot
imports them.

What the menu said or did that is visplot's became class attributes and
hooks, which `FlagController` sets:

| visplot's | as |
|---|---|
| "visplot" in file names, the autosave folder, "what visplot showed" | `APP_NAME` |
| the source path (`_plotter._source_path`) | `flag_source()` |
| "Write flags to the MS / PS" | `write_label(caps)` |
| the CASA `flagdata` write | `extra_commit_options(caps)` and `COMMIT_KINDS["commit_casa"]` |
| "(.npz)" | `BACKUP_EXT` |
| the help mark `vp-flag-export` | `EXPORT_HELP` |
| the spectral-window table, data column and cubevis version in a saved file | `json_header_extra()` |
| refusing a file whose spectral windows are not in the data | `check_loaded(header, deltas)` |
| the commit's description (arcae, zarr, CASA) | `_commit_html` (visplot's, unchanged) |
| "CASA flag version", "A HISTORY entry", "in N MS row(s)", "with CASA flagdata" in the report | `_commit_saved_as(rep)`, `_commit_details(rep)` |
| redrawing after a commit (in place when the cached frames were refreshed) | `_after_commit(rep)`, `_after_disk_change()` |

A saved file is written in the format of the application's `FlagDB`
(`db.JSONL_FORMAT`): the same bytes as `flag_export.to_jsonl` for visplot.

### Checks

- `test_flagging_moves.py`: 9 more tests (17 in all), with a stand-in for
  calplot (its own `FlagDB`, a committer, "Write flags to the table",
  `.bak` backups): the menu's options; save, refuse to overwrite, list
  and load (twice: once); write refused when unwritable; write confirmed
  and cancelled, with the DB emptied and the redraw hook called; restore
  listed, confirmed and done; undo / redo / clear; autosave and recover
  in a remote session, under `~/.cache/cubevis/calplot/autosave`;
  visplot's controller is the menu and keeps none of its logic.
- visplot's files that cover the menu, one process each, tiny MS,
  against an untouched `bf4c1d32`: `test_flag_commit` 19 (options, CASA
  option, autosave and recover), `test_flagdb_v2` 53, `test_flag_reach`
  56 (load, list of saved files), `test_flagdb_remote` 13,
  `test_remote_flagging` 11, `test_help_text` 166, `test_help_labels` 7
  (finds `vp-flag-export` in `EXPORT_HELP`), `test_prefs` 76 (6 skip),
  `test_flag_filters_curated` 32, `test_view_state` 40,
  `test_tab_transport` 19 (1 skip): the same.

## 3. M0c3: the flag strip's frame (2026-12-17, base `bf4c1d32` + M0c2)

### What moved

`toolbox/flagging/strip.py`:

- Unchanged scripts: `FLAG_RESPONSE_JS` (`cvApplyFlagResponse`: the
  notice, status line, pending count, confirmation box, redrawing the
  panels whose flags changed), `ACTION_JS` (Undo / Redo / Clear and the
  confirmation's Accept / Reject), `EXPORT_JS` (Go), `BACKUP_LIST_JS`
  (the list of backups or saved files for Restore and Load), from
  `flag_controls`; `FLAG_STRIP_JS` and `FLAG_STRIP_UPDATE_JS` (the strip
  shown only while flagging or pinned), from `visibility_plotter`.
  visplot keeps the names it still uses (`_FLAG_RESPONSE_JS`,
  `_ACTION_JS`, `_FLAG_STRIP_JS`, which `test_drawers` runs).
- From `FlagController.build_widgets`: `undo_buttons(width)`,
  `export_menu(options, width)` (menu, list, file box, Go),
  `wire_flag_actions(export, buttons, comm=, msg_id=, response_args=,
  prefix_js=)`, `strip_row(*children)`.
- From the plotter: `add_strip_pin(strip, uid=, stylesheets=, hover=)`
  (the 📌 at the strip's start; the strip starts hidden),
  `watch_flag_tools(toolbars, uid)`, `strip_init_script(app_context,
  ...)`.

visplot still decides what is in the strip -- the flag reaches, the
reason, Undo and the count -- with their help names, and keeps the
confirmation box (`build_preview_box`: it needs the response args after
the box exists), the "Describe pending flags" button and page, and
`_CONFIG_JS` (filter, reaches, reason, how pending flags are shown).

### Checks

- Page JSON against an untouched `bf4c1d32` (whose page has the strip and
  the menu): identical for the default page, `layout="grid"`, the Data
  drawer open and pinned in the light theme (canonical ids), and with
  Bokeh's own ids. The scripts and the widgets are created in the same
  order as before.
- In Chromium (`devel/tools/visplot_headless`, tiny MS), before and after,
  same results: the strip hidden at start; G (Flag drawer) shows it, Esc
  hides it; B pins it, B again unpins; Undo answers "Nothing to undo.";
  Go (Save flags as JSON) writes "Wrote 0 operation(s)", and the two
  files' headers are the same, key order included.
- `test_flagging_moves.py`: 7 more tests (24 in all): `strip` imports no
  application; visplot's names are the shared scripts and the ones it
  no longer uses are gone; the buttons and the menu; the wiring; the
  strip row, pin and tool watch; the init script; `FLAG_STRIP_JS` under
  node (hidden; shown with the Flag drawer, a flag tool, the pin).
