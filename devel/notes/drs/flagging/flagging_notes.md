# The shared flagging objects (`cubevis.toolbox.flagging`)

M0c of the calplot plan (`devel/notes/drs/calplot/calplot_c1_proposal.md`,
section 10): the parts of flagging that calplot needs as much as visplot,
moved out of `toolbox/visplot`. As with `toolbox/window`, it is not a
package of its own, and it imports neither application. Three slices:

| Slice | What | Status |
|---|---|---|
| M0c1 | `FlagDB` (delta type supplied by the application) and `FlagCommitter` | this note, section 1 |
| M0c2 | The Export / commit menu's logic: save, load, recover, list and restore backups, commit with its confirmation, autosave | next |
| M0c3 | The flag strip's frame: pin, Undo / Redo / Clear, the count, the reason, how pending flags are shown | after M0c2 |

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
