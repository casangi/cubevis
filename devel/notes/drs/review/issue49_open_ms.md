# Issue #49: Open MS... (2026-12-09)

Branch `49-support-opening-new-ms`. What was built, the lifecycle answers the issue left open, and
what is left for later.

## What it does

- **Where.** An **Open MS…** button under *Source* at the top of the sidebar. It opens a path row
  ("Open in a new tab", Open / Cancel), the same pattern as *Save my defaults…*. Enter in the field
  is the same as Open. The spot is provisional: #55 reworks the layout.
- **When it is offered.** Only when the plotter owns its tab: `transport='websocket'`, which is what
  the `visplot` task (casatasks and casashell layers, also when called from a notebook cell) passes.
  Not in `visplot.notebook(...)` / `VisibilityPlotter.show()` (open the next MS in another cell),
  not in vispanel, not in a headless export.
- **Browser** (Darrell, after the first test): the row has a scroll list (a `MultiSelect`) of the
  measurement sets (◆, MSv2/MSv4, first) and folders in a folder, starting with the folder of the
  plotter's data. A folder opens on a click, `↑ ..` goes up, an MS fills the path, a double click
  on an MS opens it. A folder typed in the path and Open lists that folder. Hidden entries and plain
  files are not shown; an MS is not looked into; at most 2000 entries.
- **Where the listing runs.** `open_ms.list_dir`, where the data are read: here, or in the
  plotter's worker on the kernel's host (`exec_code` with the function's source, so a kernel whose
  cubevis predates it can still list). The same listing says what a typed path is (MS, folder,
  file, missing) before anything is built.
- **Checks.** An MS already open in one of the session's tabs is refused: two FlagDBs for one MS
  would each commit without the other.
- **The new plotter.** `vis=<path>` plus the first plotter's arguments without its data and
  selection (`open_ms.DATA_ARGUMENTS`: field, spw, antenna, scan, time/uv ranges, correlation,
  `raster_corr`, `datacolumn`, `plotfile`). Same `prefs=`, so *Save my defaults…* in one tab is what
  a tab opened later starts with. It starts from the arguments, not from what the first tab shows
  now (a theme toggled in the page, say).
- **Off the loop.** Building it (opening the data, the first render, a remote worker) runs in an
  executor thread, so the open tabs keep answering. Showing it (the page written, the browser
  started) too.

## Lifecycle (the issue's open questions)

- **One process**, one plotter per tab, all served on the first plotter's event loop
  (`open_ms.WindowGroup`). A process per MS would replace `WindowGroup.start` only.
- **`visplot()` returns when every tab is done.** The first plotter's task server, after its own
  Done (its tab closed), waits for the others; with `exe.Mode.SYNC` that also keeps
  `asyncio.run` from stopping the loop under them.
- **Done in one tab ends only that tab.** A tab opened later closes its data (and its remote
  worker) when it ends; the first one's are closed as before.
- **Shared:** preferences (the file). **Per tab:** selection, pending flags, caches, the comm.

## Remote (`kernel_name=`)

`RemoteObjectConnection.sibling(kwargs)`: a new execution context (worker) on the same kernel and
link, so a second MS costs a worker start (~2 s on a local kernel), not a new connection
(~2.5 min on zuul06). The kernel, link and bridge are shut down by the last `close()`; earlier ones
shut down only their worker. `RemoteReductionContext(share_with=...)` uses it;
`VisibilityPlotter._open_sibling` passes the first plotter's context.

## Found on the way

`curdoc()` is the process's, and five page-load scripts (help key, text-input guard, no-autofill,
light theme at start, the remote connection status) were added to it with `js_on_event`. A second
page written in the same process carried the first page's scripts as well, with the first page's
pipes ("no CommMgr named ..." in the second tab's console; its connection status chip polled the
wrong pipe). Also true before #49 for `visplot()` run twice in one CASA session. Now a plotter
that owns its tab drops the scripts an earlier one added (`_forget_earlier_tab_scripts`); notebook
plotters are left alone.

## Later

- The link has one comm, so a long remote call in one tab waits for the other's (#47 RK-2), and
  locally a long render holds the GIL for both (#45).
- Start the new tab from what the first shows now (theme, layout), if the team asks.
- A recent-paths list; a filter box for big folders.
- JupyterHub / Binder: the task's tab cannot be shown there at all (guard from #44), so Open MS is
  not reachable there either.
