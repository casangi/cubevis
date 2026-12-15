# Notebook state, reconnection and preferences (design, 2026-11-25)

Design for spin-off issues 1 (restore GUI state on reconnect), 2 (visplot in
notebooks) and 6 (user preferences) of `issue35_spinoffs.md`. Agreed with
Darrell on branch `44-visplot-in-notebooks`. Items marked **(verify)** are
assumptions to be checked with `devel/tools/jupyterlab_headless` before code
relies on them.

## Principles

* **The kernel is the source of truth.** A page that connects to a live
  session takes its view from the kernel; what the browser shows is never
  sent back as truth. Edits the kernel never received (a staged sidebar pick,
  an unsent cycleniter) are lost on reload. For visplot this is consistent
  with "stage, then plot". (visplot's page sends the kernel a snapshot of
  itself after each exchange, so a staged pick made *before* the page last
  talked to the kernel does come back; one made after it does not.)
* **Opening a notebook runs nothing.** As in Jupyter generally, outputs are
  snapshots until the user runs cells, in order. A GUI is never brought back
  to life on open: its data may depend on earlier cells that have not run.
* **Restore on run, with a check.** Running a cell may start the GUI from
  saved state, but data-dependent state is applied only if the inputs still
  match.
* **Preferences and state are different.** Preferences (how the user likes
  the tool) are data-independent, drawn from the portable vocabulary, and
  applied without checks. State (selection, iteration position, zoom, flags)
  depends on the data and is checked.

## Three cases

### A. Reload while the kernel lives (reattach)

Same session, so no fingerprint check. Saved notebook (restored output) and
unsaved notebook (`show(redisplay=True)`) take one path: when the page's
script connects and the session exists, it asks the kernel for the session's
state (or a fresh render) and brings its controls up to date. If the session
is gone, the GUI is shuttered (unchanged).

* **iclean first:** niter left, cycleniter, status / stop code, convergence
  data. Fixes the hazard of issue 1 (Continue after a reload resets the
  iteration budget to the niter given at `show()`).
* **visplot (done 2026-11-30):** the page as it was when it last talked to
  the kernel. Built as a page snapshot, not `view_state.py` units: see
  "visplot reattach, as built" below. The units are for case C, where the
  state must mean something outside this one document.

### visplot reattach, as built (2026-11-30)

What the kernel holds and what only the page knows, mapped first:

| Kernel holds | Only the page knows |
|---|---|
| selection, panel kinds/axes/quantities (from Plot) | choices staged in the sidebar, colorize checklists (sent only with Plot) |
| each panel's scaling, color mode, alpha, current viewport | the zoom ranges and reset extents as shown |
| layout, grid shape/color/iterate_by, sizes, theme, time labels | open sections, gear tabs and pins, sidebar open |
| pending flags, flag filter settings | table ticks, iteration position (`__cvIterCur`, `__cvScanCur`), the grid's page |

The Plot message itself is not kept; and putting widgets back by inverting
doPlot's collector (about 250 lines, plus the live controls it does not
read) was judged brittle. Instead the page snapshots itself:

* **When:** after every exchange with the kernel -- each comm's `send` is
  wrapped, the snapshot goes 1.5 s after the last answer, not while busy or
  while the grid plays. So the rule for users is: the page comes back as it
  was the last time it talked to the kernel; an edit after that is lost,
  like anything the kernel never received.
* **What:** each property that differs from the page as loaded, by model id
  (values, actives, open/closed, labels, tab lists, selections; not
  `disabled`, not figure sizes), the panels' ranges, the screen order and
  gear-title sources, the tables' `iter_cur`, the iteration globals and the
  grid's page and viewport. About 3 KB after a typical session (15 models).
  `VisibilityPlotter._handle_snapshot` keeps the last one; the kernel never
  reads it.
* **Reattach:** the page's init script (`_PAGE_REATTACH_JS`, appended to
  doPlot's script) asks `_handle_reattach`, which answers with the snapshot
  and the panels as drawn now, in the shape of a Plot answer (each panel's
  last image, labels, title, state, color controls; the tables' has-data;
  the grid). Nothing is queried. The page sets the globals and sources, then
  the properties (twice: one callback may set another), draws the panels
  with `cvPlotResponse` (doPlot's answer handler, now a function of its
  own), then the zoom, then the grid's page (once the grid is idle:
  restoring Rows/Cols and the layout draws pages of its own;
  `GridView.goto`).
* **Callbacks run** while it does: what they send the kernel already has (a
  scaling, the theme, time labels, a flag filter setting, a viewport), so
  the answers redraw what is there. Only plotting is held off
  (`window.__cvRestoring`, checked first thing in `doPlot`): Plot would
  commit staged choices the user had not committed.
* A first display gets `{"status": "none"}`. A re-run cell makes a new
  plotter, so the old page's ids answer nothing (case C's path). Saved
  reload and `show(redisplay=True)` both work (same model ids).

Checked in JupyterLab (`examples/visplot_reattach.py`, both modes;
`examples/visplot_reattach_grid.py`): Phase plotted, a live scaling change,
a zoom and Over / Under come back with Panel A's image at the zoom and Plot
green, and an unsent Y-axis edit does not; Grid on page 2 of 176, Light and
Elapsed come back the same. Tests: `tests/manual/visplot/test_page_reattach.py`.

Case B's picture rides in the same message (see "visplot snapshot, as
built"). Open: Colab's transport is still to check (`companion-colab.ipynb`
Part B).

### B. Notebook opened (no session)

The saved output shows a **snapshot**: a PNG of the last view
(`png_export.py`) and "run this cell to resume", in place of a dead GUI.
Renders on GitHub / nbviewer too.

### visplot snapshot, as built (2026-11-30)

* **The picture is taken by the page, not the kernel.** Each page snapshot
  (case A) also carries a PNG of the plots as drawn: the shown area's
  figures (the panels, or the grid's cells), each exported by BokehJS
  (`PlotView.export`) and drawn at its place on the page, at most 1200 px
  wide (about 180 KB for two panels). What the user saw, theme and all; no
  render in the kernel. Figures only: colorbars and legends are in the
  sidebar. (BokehJS's own `LayoutDOMView.export` was not used: it composites
  hidden children too.)
* **The companion output:** `VisibilityPlotter.show()` gives the Showable a
  companion (`Showable.set_companion`), shown just *before* the GUI (the
  repr path cannot show anything after its own output) with `display_id`
  `visplot-<12 hex>`: `application/vnd.cubevis.state+json` (`app`,
  `version`, `key`, `ms`, `saved`; case C's state goes here), `image/png`,
  `text/html` (caption "visplot of <ms> as last seen (<time>) -- run the
  cell to work with it again" and the picture, in a `div` of classes
  `cubevis-snapshot cv-snap-<key>`), `text/plain`. Before the first picture
  the HTML is an empty div.
* **Kept current:** `_handle_snapshot` takes the PNG out of the page
  snapshot and, when it differs from the last, `update_display`s the
  companion. A first display sends a picture at once (the reattach answer
  says `companion: true`); after that one goes with every snapshot, i.e.
  1.5 s after the page's last exchange with the kernel.
* **Hidden while the GUI runs:** when the page's reattach request is
  answered (`ok` or `none`: a plotter is there) its script adds a style
  rule hiding `.cv-snap-<key>` -- a rule rather than the element's style,
  so it holds across updates, which replace the element. No answer (no
  kernel, a new one, an untrusted notebook where the script never runs,
  GitHub, nbviewer): the picture shows.
* **Not in Colab** (`is_colab()`): its kernel cannot update an output after
  its cell (see "Colab" below); there `save_state()` will write one.

Checked in JupyterLab (`examples/visplot_companion.py`): first display and
after a Plot the companion has the picture, hidden; the saved `.ipynb` holds
it with all four mime types; after a reload with the plotter alive it stays
hidden; with the kernel restarted and the page reloaded (cell not run) it
shows, above the stale GUI. Grid: the picture is the grid's page as shown.
Tests: `test_page_reattach.py` (companion part).

Known so far: a hidden companion leaves a few pixels of empty output; each
update marks the notebook changed (JupyterLab's autosave then writes it).

**Stale GUI hidden (2026-12-02).** The stale GUI used to render below the
picture, greyed out by its CommMgr ("No active session -- re-run the cell to
restart"). Now the page script (`hideStaleGui`, `_PAGE_REATTACH_JS`) hides the
GUI's output when the Showable is disabled and the companion is there with a
picture and showing -- no page has hidden it, so none talks to a plotter. The
picture and its "run the cell" caption stand in for the GUI. Without a picture
(Colab, an older notebook) the disabled GUI stays. JupyterLab still shows the
bridge widget's "Error displaying widget: model not found" line (20 px) above
the picture; front ends without widgets showed its `text/plain`, the bridge's
repr, which is now empty. Checked with the harness (`visplot_companion.py`
unchanged; a saved notebook opened with a fresh kernel shows only the
picture). Tests: `test_notebook_cell_display.py`.

### iclean snapshot, as built (2026-12-06)

The companion's generic parts moved out of `visibility_plotter.py` into
`cubevis/bokeh/state/_companion.py`, which visplot, vispanel and iclean
share: the mime bundle (`companion_bundle`, the caption "<app> of
<subject> as last seen"), `update_companion` (`update_display`),
`saved_cell_outputs`, the page rules (`COMPANION_PAGE_JS`: `hideCompanion`,
`hideStaleGui`) and the picture (`CAPTURE_PNG_JS`: `capturePng(areas)`, the
visible figures of the first visible area, composited). visplot keeps its
own names for them (`_saved_cell_outputs`, `_COMPANION_PAGE_JS`), and its
snapshot (models by place, case C) stays its own.

iclean (`_ui.py`): `iclean.notebook(...)` turns the companion on outside
Colab (`InteractiveCleanNotebook.__call__`, the `_app.mustache` template:
`enable_companion`, `Showable.set_companion`); the task in a tab has none.
Its state JSON is only `app`, `version`, `key`, `imagename`, `saved`
(nothing is restored from it yet). A page script (`_COMPANION_SCRIPT_JS`,
an init script on the control pipe) asks the kernel on load -- on the
**convergence** pipe, which a running cycle does not hold, so the
companion is hidden at once even then -- and, if it keeps one, sends a
picture of the shown image tab (the image and whichever plot is beside it:
convergence, spectrum, histogram) 1.5 s after each exchange with the kernel
(every comm's send and answer: channel changes, cycles, mask edits) and
after a switch of image tab. Checked: `jupyterlab_headless/examples/
iclean_companion.py` (`ENTRY=iclean` notebook, a cube): first picture
hidden while the GUI runs; a channel change and a cycle each update it; the
saved notebook holds it; hidden after a reload with the kernel alive; with
the kernel restarted, the picture shows and the dead GUI is hidden; no page
errors. `reload_state.py` (iclean reattach) unchanged; visplot's and
vispanel's companion runs unchanged. Tests:
`tests/manual/iclean-imaging/test_companion.py`.

**Stop shows the picture (2026-12-06, Darrell).** Stop used to leave the
GUI greyed out under "Interaction Complete ✓"; now the cell shows what a
saved notebook opened later shows. Stop's click starts an asynchronous
chain (the cube's done, its answer disabling the Showable, then the clean
`stop`), so a second click callback on Stop takes the last picture in the
same click (`stop_btn.__cvFinalPicture`, on the convergence pipe; a
cancelled "Are you sure?" sends a harmless extra picture). In the shared
page rules, when the Showable is disabled under a page that talked to the
session (`hideCompanion`'s style rule is there) `showCompanionInstead`
removes that rule and hides the GUI's output; a page that never talked
(no kernel) hides the stale GUI as before (`hideStaleGui`); with no
picture the shutter stays. Checked: `jupyterlab_headless/examples/
iclean_stop.py` (a channel change, then Stop inside the 1.5 s: the GUI's
output hidden, the picture shown, the saved picture the one taken at
Stop).

**The kernel going away (2026-12-06).** A page in a cell was never told
that its session ended: a kernel restart or shutdown left the GUI enabled,
looking live (the CommMgr noticed only at its next request). Python cannot
say it: JupyterLab drops a kernel's comms on the page as soon as a restart
begins, so a message sent then never arrives (checked: neither from
`atexit` nor from a wrapped `do_shutdown`; the same message sent from a
cell does). The notebook bridge's ESM (`_low_level_transport.py`,
`watchKernel`) now watches the kernel connection it already uses for
`createComm` and, on `starting` (a new kernel process: a restart this page
did not start shows only this), `restarting`, `autorestarting`,
`terminating`, `dead` or its disposal, fires `cubevis-kernel-ended` with
its target (the CommMgr's id). The shared page rules listen for their own
CommMgr's id (the `comm_mgr_id` of the page's models) and end the GUI
("Session ended -- run the cell again to restart"); the picture then takes
its place as after Stop. Python-side JavaScript only: no bundle rebuild.
Checked: a REST restart and a REST shutdown with visplot, a restart from
the page itself with vispanel, a restart with iclean (each: GUI disabled
and hidden, the picture shown); `visplot_companion.py`,
`visplot_reattach.py` (a reload with the kernel alive ends nothing) and
`visplot_rerun.py` unchanged.

**`vp.close()` parks the GUI too (2026-12-06, Darrell).** `close()` used to
release the data reader only, leaving the GUI looking live (the page said
"this visplot session is closed" at its next request). Now it first tells
the page (`_park_page`: a message on the control comm to `ids['closed']`,
scheduled on the kernel's running loop; nothing when headless or with no
connected page). The shared page rules register that handler where the
page has `ctrl` and `ids` (visplot's and vispanel's pages): the page sends
a picture still pending (`flushPicture`, visplot's snapshot timer) and
disables the GUI ("Session closed -- run the cell again to restart"); the
picture takes its place. vispanel's picture is drawn in the kernel, so
`_park_page` draws a pending one before the reader closes. Checked:
`jupyterlab_headless/examples/visplot_close.py` (Phase plotted and closed
at once: parked, and the saved picture is the Phase plot); vispanel the
same way. (Found on the way: the kernel-ended listener's `const ids`
shadowed the page's `ids` inside its function -- renamed `mgrIds`.)

**`kernel_name=` (2026-12-06).** The companion lives where the GUI does
(the notebook's kernel), so a remote imager or reader changes nothing:
checked with `kernel_name='python3'` (a second local kernel as the
"remote"): `visplot_companion.py`, `vispanel_companion.py` (the panel's
kernel-side picture draws through the remote reader), `iclean_companion.py`
and `visplot_rerun.py` (the fingerprint comes from the remote metadata)
all pass. `_ms_fingerprint` normalises the path with the notebook host's
`realpath`; for a path only the remote host has, that is a plain
normalisation, the same on every run.

### C. Cell run in a new kernel (checked restore)

`show()` looks for saved state for this output and applies it:

| scope | restore | condition |
|---|---|---|
| `prefs` | yes | none |
| `display`, `layout`, `selection` (visplot) | yes | fingerprint matches |
| `data` (visplot pending flags) | no (explicit opt-in at most) | -- |
| iclean view (channel, colormap, ...) | yes | fingerprint matches |
| iclean iteration budget | **never** | niter comes from the cell's code |

Fingerprint: MS path plus modification time / size (maybe a table checksum);
for iclean, the image products too. On a mismatch the GUI starts fresh and
says why. Override: `show(state="auto" | "fresh" | <envelope>)`; an envelope
argument is also "state as code" (a button / `capture_view_state()` gives a
literal to paste into the cell).

### visplot restore on a re-run, as built (2026-12-01)

Decided 2026-12-01 (Darrell): **option B**, the page snapshot reused, not
semantic `view_state.py` units (option A: a reverse mapping for every
control, too much for a second-tier use); **no restore when anything in the
call changed**; a matching re-run **plots automatically**, back to about the
view the picture shows.

* **Snapshot keys are places, not ids.** The page names each model by its
  index in the document; the same call builds the same document in the same
  order (checked: two runs, and two different MSes, give the same model
  sequence). The snapshot carries the document's `structure` (model count
  and a hash of the types in order); a page applies one only when its own
  structure is the same. Reattach (case A) uses the same keys.
* **Two snapshots in one.** `committed`: the page as the last Plot sent it
  (taken in `doPlot`, kept when its answer is drawn); the rest: the page as
  it last talked to the kernel, as for reattach.
* **What the companion's JSON holds:** `call` (the constructor's arguments
  as given, `_call_signature`: plain values, other objects as
  `<TypeName>`), `data` (`_ms_fingerprint`: the MS's real path, field
  names, SPW ids with channel counts, antenna names -- not its modification
  time, which committing flags changes) and `page` (the snapshot). It is
  rewritten whenever the snapshot or the picture changes.
* **On a re-run** (`show()` -> `_find_saved_view`): the saved notebook
  (`__session__`) is read, this cell (`cellId`) found, and the Nth visplot
  companion taken for the Nth visplot this run shows. When `call` and
  `data` match, its picture shows at once and its page is offered to the
  page's first request (`_handle_reattach`: `status: "restore"`). The page
  checks the structure, sets `committed` and plots it (doPlot's own path,
  told when it is drawn), then sets the rest -- staged choices (Plot stays
  orange), later live changes, zoom, the grid's page -- and says so
  (`{"restored": "ok"}`).
* **Not restored, and the cell says why** (an INFO line): "the call has
  changed", "the MS has changed", "it was saved by a different visplot
  version" (structure). Nothing saved: nothing said.
* Not restored at all: pending (uncommitted) flags -- they lived in the old
  kernel; Colab (no companion there yet).

Checked in JupyterLab (`examples/visplot_rerun.py`): Phase plotted, Over /
Under, a zoom, the raster Y axis staged and a log scaling sent after it;
saved, kernel restarted, page reloaded, cell run: Phase plotted, the layout,
the zoom, log, and the Y axis staged with Plot orange. Then `theme='light'`
added to the call and run: the first view, and "the saved view was not
restored: the call has changed". Tests: `test_page_reattach.py` (case C).

Found on the way: on a page that had rendered more than one document (a
cell run again), `Object.values(Bokeh.index)` throws in Bokeh 3.10
("ownKeys ... duplicate entries"); the help marks warned. Every such
listing now uses `Bokeh.index.roots` (help_text.py, iteration_subset.py,
visibility_plot.py, visibility_plotter.py).

## Where the notebook state is kept: a companion output

`show()` emits a second display, with its own `display_id`, carrying
`application/vnd.cubevis.state+json` (state + prefs), `image/png` (the
snapshot) and `text/plain`. The kernel refreshes it with `update_display`
on meaningful events (Plot, Done, layout change), throttled; the kernel
cannot see the user's save. It is saved with the notebook by the normal save.

**Prototype, 2026-11-30** (`devel/tools/jupyterlab_headless/examples/`
`companion_nb.py`, `companion_output.py`; JupyterLab 4, an iclean GUI beside
the companion; Notebook 7, VS Code and Colab not tried):

* **Updating the companion leaves the GUI alone -- confirmed.** Updated by
  `display_id` from a later cell, from a thread, and from a cubevis comm
  handler (a patched `arun_cycle`, run by the GUI's Continue): each update
  reached the companion, and the iclean GUI kept working (its cycle ran).
* **It survives save and reload -- confirmed.** The saved `.ipynb` holds the
  last update with every mime type (state JSON, `image/png`, `text/html`,
  `text/plain`); after a reload the snapshot and the live GUI are back.
  Opened **untrusted** (a changed copy) the GUI does not run at all, and the
  snapshot shows: the sanitizer keeps an `<img>` with a `data:` URL and drops
  `data-*` attributes (so nothing the GUI needs may live in those).
* **The kernel finds it -- confirmed.** `__session__` and
  `$JPY_SESSION_NAME` give the notebook's path; the execute request's
  metadata gives the cell id (`get_parent()['metadata']['cellId']`); the
  saved file's cell of that id has the companion. (Cell ids need nbformat
  4.5, i.e. any notebook JupyterLab 3+ wrote; older ones: a key given to
  `show()`.) What is read is the last *save* (JupyterLab autosaves every
  2 minutes by default).
* **Metadata does not survive an update:** `display(..., metadata=)` is
  replaced by the update's (saved `{}`), so whatever identifies the output
  (key, MS, fingerprint) goes inside the state JSON.
* **Live, the snapshot shows below the working GUI** -- the same bundle is
  what is saved and what is shown. So the GUI's own script hides the
  `.cubevis-snapshot` of its output area while its session is connected,
  and leaves it when the session is gone (shuttered) or never runs
  (untrusted, GitHub, nbviewer). The `text/html` part is what JupyterLab
  renders (it ranks above `image/png`); `image/png` is for renderers that
  take no HTML.

**Colab, 2026-11-30** (`tests/manual/jupyter/companion-colab.ipynb`, Part A, run
by Darrell): Colab differs on every point that matters here.

* `update_display` from a **later cell** does not update the companion: Colab
  shows a new output in the later cell. From a **thread**, after its cell
  finished, the update is lost. An output is updated only from the cell that
  made it, while it runs.
* The kernel gets **no cell id** (the execute request's metadata has only
  `colab`), and `__session__` / `$JPY_SESSION_NAME` is the notebook's GitHub
  URL, not a file. `google.colab._message.blocking_request('get_ipynb')`
  (the page's copy of the notebook) is available.
* Each cell's outputs are in an **iframe** of their own: a script finds only
  the snapshots of its own cell (fine for hiding one GUI's snapshot).
* Design: one companion per GUI, never a notebook-wide singleton; the app's
  id goes in its state JSON (Darrell, 2026-11-30). A `BroadcastChannel`
  (as cubevis's Colab transport uses) can carry state between outputs'
  iframes, but only the kernel's output messages change what Colab saves.
* **Part A2 and after (2026-11-30):** updates sent *with the first cell's
  parent header* are ignored too, from a later cell, a thread or a timer:
  Colab accepts output for a cell only while it runs. `get_ipynb` reads the
  page's notebook with outputs and Colab's cell ids, but a cell run again has
  its outputs cleared before the kernel can read them (the re-run saw
  "not found"). A `BroadcastChannel` between two cells' outputs works, and a
  listener's script stays live; but what a script writes into an output is
  never saved (the saved listener still says "nothing yet"), and
  `localStorage` in an output does not survive a page reload (Colab gives
  output iframes fresh origins). A page reload of a notebook opened from
  GitHub refetches it (no outputs): reload tests need a Drive copy.

**Decision (Darrell, 2026-11-30): JupyterLab is the common case; Colab is
the documented limitation.** Written up, with what fails and the ways out
(`save_state()` and where its picture would come from), as KI-1 of
`devel/docs/known_issues.md` (2026-12-06; left for another time).

* **JupyterLab (and Jupyter front ends that update by `display_id`):** the
  companion beside the GUI is kept current automatically, as designed above.
* **Colab:** the kernel can write output only for the cell that is running,
  so the companion cannot follow the GUI. State is saved explicitly:
  `save_state()` (visplot's and iclean's) run in a cell writes a companion
  there -- the snapshot and the state as they are now. It does the same in
  JupyterLab, as a manual "now".
* **Restoring, both:** when cubevis is first used in a session it reads the
  notebook once -- JupyterLab the saved `.ipynb` (`__session__`), Colab the
  page's copy (`google.colab._message.blocking_request('get_ipynb')`) -- and
  keeps every companion by its key (the app id inside the state JSON; Colab
  passes no cell id). A GUI created and shown in later cells starts from its
  saved state (fingerprint checked). Creating and showing in separate cells,
  as the example notebooks do, keeps the showing cell's saved output readable
  (a cell run again has its own outputs cleared first, in Colab certainly).
* **Reload while the kernel lives (case A)** needs no companion: the kernel
  has the state and the page reattaches (iclean's, done). Over Colab's
  transport this is still to check (`companion-colab.ipynb` Part B).
* State is per output (cell id + instance key), so several visplot panels in
  one notebook each keep their own; no notebook-wide layer for now.

Rejected for now: a JupyterLab labextension (most flexible, but JupyterLab /
Notebook 7 only and a TypeScript extension to maintain against JupyterLab
releases); a sidecar file (not saved with the notebook, lost on copy, and out
of step with the user's saves). Revisit the extension only if the companion
output fails.

## Other tools (2026-11-30)

How others keep notebook state, for comparison (reading, and an experiment):

* **Matplotlib inline:** a static PNG; nothing live, nothing to restore.
* **Bokeh server apps in a notebook:** the server runs the app code for each
  browser connection and makes a new document; a reload starts from scratch,
  nothing is saved; the server lives until the kernel ends.
* **ipywidgets:** the front end's widget manager (not the outputs) keeps
  widget state in the notebook's metadata (a "Save Notebook Widget State"
  action, or an automatic setting); with a live kernel, a reloaded page
  restores widgets from the kernel. Known to be fragile ("widget state could
  not be found" after a kernel restart; JupyterLab 4 issues with automatic
  saving).
* **ipympl:** a widget that also puts a PNG in its output for viewing without
  a kernel -- our snapshot's idea; front ends do not always fall back to it
  (VS Code showed nothing until the PNG was picked by hand). Our snapshot is
  a separate output, so this cannot happen to it.
* **jupyter_bokeh** (Bokeh as an ipywidget), tried in JupyterLab 4 / Bokeh
  3.10 / ipywidgets 8 (`devel/tools/jupyterlab_headless/examples/`
  `jupyter_bokeh_reload.py`): while live, changes sync both ways; after a
  save and a reload with the kernel alive the widget came back **stale** (the
  value it was created with, 1, while Python had 7) -- the document is kept
  as first serialized; reopened with the kernel stopped: "Error displaying
  widget: model not found" (the output holds only a widget reference; no
  image, no widget state in the metadata by default). Worse than ours on
  both counts.
* **Colab** runs third-party widgets only after
  `output.enable_custom_widget_manager()` (from a CDN): its limits hit
  widgets too.

Conclusion: nothing does more than "state in the kernel, a snapshot for
without one"; saving through outputs (not the widget manager's metadata) and
reattaching from the kernel on reload put us at least level with ipywidgets.

## Preferences

Layers, lowest first: built-in defaults < user file
`~/.config/cubevis/prefs.json` < override file < the output's companion <
explicit arguments.

* Override file: `prefs=<path>` (on `VisibilityPlotter`, where the GUI is
  built in `__init__`; on the tasks) or `CUBEVIS_PREFS`. Override files are
  partial: only the keys they set, merged over the user file, so changes to
  the user file carry through. No automatic discovery of a file in the
  working directory ("no hidden functionality").
* Saving is explicit ("Save my defaults…", below) and says which file it
  wrote. The notebook companion records each output's settings as part of
  its state (that is not a save of defaults).
* Which files were applied is logged / shown.
* **Not a `view_state.py` scope (revised 2026-11-27):** preferences are
  applied before the GUI exists (they resolve constructor arguments ahead of
  `_build_gui()`), and saving them reads the *browser* (a Pin click or a
  colormap pick never reaches the kernel's models), so they are a module of
  their own, `cubevis/toolbox/visplot/prefs.py`: the known keys (built-in
  default, check, the argument each supplies), load / merge / save.
* **Three groups (2026-11-27):** `app` -- `theme`, `layout`, `pin_layout`,
  `compact_toolbar`, `sidebar_open`; `grid` -- `rows`, `cols`, `color`
  (the arguments `gridrows`, `gridcols`, `gridcolor`), `scale` (common /
  per cell), `speed` (pages per second), `loop`: a group of its own because
  a grid could be shown on its own too (a notebook cell of every baseline);
  `panel`, the starting values of every panel (Panels A and B, and a panel
  shown on its own once that exists) -- `time_labels`, `time_gaps`,
  `freq_gaps`, `raster_cmap`, `scatter_cmap`, `flag_display`, `flag_color`,
  `flag_show_flagged`, `flag_flagged_color`, `gear_pin`. Not split by raster
  and scatter: a panel can switch kind, and most settings mean the same for
  both; kind-specific settings are named by kind (`raster_cmap`). Not
  preferences: what changes the data shown or how it is computed
  (`averaging`, `datacolumn`, `detrend`, `autocorr`, `baseline_combine`, the
  selection, the stats windows, Grid's Iterate by / then and its panel tab);
  for now also `baseline_order`, the panel sizes. Gear Pin is one value for
  every panel (A pinned, B not, is a session's choice); it never opens a tab
  at startup, only starts a tab's Pin ticked.
* **Saving (done 2026-11-27; one button since 2026-11-30):** "Save my
  defaults…" in the sidebar's Panels section (a "Save as default" in each
  gear tab was removed 2026-11-30: one place, and its *Save to* field
  gives a prompt before anything is written). It writes `app`, `grid` and
  `panel`; the panel group comes from the panel on screen whose
  gear tab is open, else the one opened last, else the first on screen
  (`prefs.choose_panel`); a panel not on screen never supplies it, so in
  Grid only `app` and `grid` are written. The page sends what only it knows
  (layout buttons, Pin layout, the grid's controls, each panel's kind, gaps
  and Pin); theme, time labels and the flag display come from Python, which
  has each as soon as it changes (`prefs.assemble_save`). What the controls
  show is saved, staged edits included. Not written by Save (the file keeps
  them): `sidebar_open` (both buttons are in the sidebar, so it would always
  be saved open), `compact_toolbar` and the colormaps (no control changes
  them). Saving merges into the file (`save_prefs`). The notification line
  says what was saved and where, or why not (`prefs=False`, a dict).
* **Where, and how much (agreed 2026-11-30):** "Save my defaults…" opens a
  *Save to* path field, with the file this session's preferences came from
  filled in: the `prefs=` (or `$CUBEVIS_PREFS`) file, else the user file
  `~/.config/cubevis/prefs.json` -- so the user changes the preferences they
  named, sees where they are, and a project file's values never reach the
  user file unless the user points the field there. (`prefs=None` stays
  `None` in the signature, which would otherwise fix `~` and ignore
  `$XDG_CONFIG_HOME` in the generated layers; `inp()` shows it as the file
  in use.) Another path saves there
  (written by Python where the GUI is built; a browser download would land
  on the laptop when the kernel is remote) and later saves in the session go
  there too. Only the user file is read without being named, so the
  notification says how to use another (`prefs=` / `$CUBEVIS_PREFS`); the
  field then keeps the path the user gave. With no path (an empty field,
  `save_prefs()`) the file in use is written; with `prefs=False` or a dict,
  the user file.
  `VisibilityPlotter.save_prefs(path=None, panel=None)` does the same from
  Python, with the settings as last applied (Plot) and, for what only the
  page knows (grid Scale, Pages/s, Loop, gear Pin), the values the session
  started with. Only what differs from the layer below the file is written
  (`prefs.baseline_for`: the built-in defaults for the user file; those and
  the user file for any other), and a key that now equals it is removed --
  so later built-in defaults reach what the user never chose and an
  override stays partial. A value equal to today's default can still be put
  in the file by hand; loading honours it.
* **Panel A / B tabs in Grid (2026-11-27):** a pinned tab used to stay open
  in Grid, editing a panel off screen; the tabs are now hidden while Grid
  shows and come back, Pin as it was, when it is left (`_GRID_LAYOUT_JS`).
* **Constructor defaults:** most preferences are defaults of existing
  `VisibilityPlotter` arguments. `sync_layers` copies defaults verbatim into
  the task layers, which then pass every argument explicitly, so `__init__`
  cannot tell an explicit value from a default. Preference-backed arguments
  default to `None`, resolved through the layers, in `VisibilityPlotter`
  and in the generated layers alike. The casashell `inp()` shows such an
  argument as the value it comes to (`layout = 'over'`, default colour; the
  template's `prefs_module`, with the `prefs` global if set); `None` stays
  what is passed and written to `visplot.last`, so `tget()` does not pin
  today's preference as a user-set value.
* **Tests:** `CUBEVIS_PREFS=none` (built-in defaults only) is set by
  `tests/manual/visplot/conftest.py` and `tests/ci/run.py`, so a
  developer's own preference file does not change what tests see.
* **Remote kernels:** one preference set, read where the GUI is built (the
  user's host). No kernel-specific preferences: per-project needs are covered
  by notebook companions and override files. (verify) that GUI-side
  preferences never need to reach a remote kernel; if one affects kernel-side
  work, the local side sends the merged preferences at startup.
* A notebook on a remote Jupyter server builds the GUI in the kernel, so
  "user file" is the server's `~/.config/cubevis`; the companion covers
  per-notebook settings.

### iclean's preferences, as built (2026-12-06)

Decided with Darrell: the image **colormap** and **channel vs mask
statistics** ("Channel Statistics" / "Mask Statistics", per region or per
image plane). Not the control tab: starting elsewhere would move away from
the iteration controls; nothing the call sets.

* **One file:** an `iclean` group in visplot's `prefs.py` (`GROUPS`;
  `palette`, null = the default Plasma, checked against iclean's colormap
  menu; `statistics`, `channel` / `mask`). It has to be a known group:
  `save_prefs` rewrites only known groups, so a visplot save would have
  dropped an unknown one. Same layers (user file < `prefs=` /
  `$CUBEVIS_PREFS` < nothing explicit: iclean has no arguments for these).
  Problems are logged as "iclean ..." (`load_prefs(quiet=True)`).
* **Applied when built:** `CubeMask(palette=, statistics=)` -- the image's
  color mapper and the colormap menu's label start with the palette;
  with `statistics='mask'` and a mask, `statistics_config(use_mask=True)`
  before the first statistics and the menu says Mask Statistics.
* **`prefs=`** on `InteractiveClean` (the `_app.mustache` template) and on
  the task wrappers (`iclean`, `iclean.notebook`, casashell's `iclean`;
  their mustache templates), passed through like `kernel_name`; read where
  the GUI is built, so a remote kernel supplies none of its own.
* **Save my defaults...** at the foot of each field's Colormap tab, and
  of its Statistics tab -- the same widgets in both (Darrell: a sign that
  the statistics mode is saved too; shared, not duplicated, so it opens
  and reports alike in both): the
  colormap and statistics mode the page shows, to the file in use (the
  *Save to* field starts there) or another; on the convergence pipe, so a
  running cycle does not hold it; only what differs from the layer below
  (the default colormap is written as "no choice"); the iclean group only
  (visplot's groups in the same file are kept). The reply says where, and
  how to use a file other than the user file.
* Checked: `jupyterlab_headless/examples/iclean_prefs.py` (a `prefs=` file
  with Viridis and mask: the image starts in Viridis, Mask Statistics;
  Save to another file writes the iclean group); tests
  `tests/manual/iclean-imaging/test_iclean_prefs.py`.

## visplot in notebooks: single panels

The notebook idiom for visplot is a single configured panel: the cell's code
is the sidebar (change an argument, run the cell again), configured from the
portable `config=` vocabulary, with a small state (zoom, scaling, iteration
position). `VisibilityPlot.show()` exists but uses `bk_show` without the
CommMgr / `Showable` path, so re-render on pan/zoom and hover will not work in
a notebook. Open: a separate entry point, or a minimal-chrome mode of
`VisibilityPlotter`. The full app in a notebook stays supported (issue 2's
list: `visplot.notebook()` via a `visplot_notebook` layer, toolbar width,
Output View sharing the comm, stray "Bokeh is not defined").

**Decided and built (2026-12-03/05, steps 1-4): `vispanel`.** A panel mode
of `VisibilityPlotter`, not a separate class (phase 1's resolution is shared):

* **Entry and layers.** `VisibilityPlotter.panel(...)` (classmethod) carries
  the panel's signature -- about 45 of visplot's arguments, same names and
  defaults (`test_vispanel.py` pins that), plus `height` (one panel's
  `row_height`); none of layout/grid/iteration/flagging. It returns a
  `_VisibilityPanel`, a subclass whose `_panel_mode = True`, so `__init__`
  and visplot's layers are unchanged. `sync_layers` gained `entry:` (the
  method a layer copies and calls); three layers are generated from
  `panel`: `vispanel(...)` (a tab), `vispanel.notebook(...)`, the casashell
  `vispanel` with `inp()`. `from cubevis import vispanel` works as visplot.
  The two-panel presets (spectrum, timeseries) are refused.
* **Build.** Phases 1-2c as the app; `_build_panel_view()` replaces
  `_build_gui()`: slot A's active panel's own `layout` (figure, cursor
  readout, legend, colorbar filled once) and a one-line status (file and
  selection; `_status_text` drops "Layout" in panel mode). Pan/zoom and
  hover go over the panel's own comm. Flagging off (visplot's until users
  ask). The notebook box is the cell's width and the panel's height
  (`_panel_view_height`). In a tab: the same, on the dark page.
* **Export.** `plotfile=` is visplot's headless path unchanged (direct, no
  Bokeh). `p.export(path)` draws the panel as the browser last showed it:
  `VisibilityPlot._handle_rerender` records `_last_viewport` (the browser's
  ranges never reach Python otherwise), `rerender()`/`update_axes()` clear
  it, and `_export_png(viewports=...)` passes it to `render_result`.
* **Companion (step 3, 2026-12-05).** On in panel mode too (not Colab),
  but its picture is drawn by the kernel: the panel's PNG export
  (`_panel_companion_png`, matplotlib, at `_last_viewport`, 80 dpi, not
  announced in the log), at `show()` and then again once the panel has
  been still for 2 s after a pan/zoom re-render (`VisibilityPlot.
  _on_rerendered`, called on the event loop after each re-render; the
  refresh waits while `_rerenders_in_flight`). No page snapshot, no restore
  on a re-run (its arguments are its state; `_saved_view` stays None). The
  page side is `_PANEL_PAGE_JS`: visplot's two companion rules, now shared
  as `_COMPANION_PAGE_JS` (hide the picture once the plotter answers
  `_handle_reattach`; hide the dead GUI when none does). Checked
  (`jupyterlab_headless/examples/vispanel_companion.py`, then
  `cell_display_open.py`): a picture at once, hidden while live; a new one
  after a zoom; saved; reopened with no plotter only the picture shows.
  visplot's companion, re-run and reattach unchanged.
* **The gear (step 4, 2026-12-05).** A gear tool in the figure's toolbar
  (as visplot's; on both kinds' figures -- 2026-12-06, the first ⚙ button by
  the status line, under the colorbar, went unseen in testing) opens a column
  to the right of the plot: a Raster/Scatter switch, slot
  A's raster and scatter config panels (the app's gear tab, built by the
  same `_build_raster_config_panel` / `_build_scatter_config_panel`), an
  **Apply** and **Save my defaults…**. To share code with the app, the
  per-panel half of `cvPlotResponse` is now `cvApplyPanel(p, h, hide)` and
  `buildPanelPayload` / `rasterConflict` moved out of doPlot into
  `_PANEL_PAYLOAD_JS`; the app's Plot and the panel's Apply both use them
  (one copy each). Apply sends `{panels: {A: payload}}` to the usual
  `_handle_plot` (slots not in the message are left alone) and draws the
  answer with `cvApplyPanel`; a raster axes conflict is refused in the
  page with the warning in the status line. A plot answered in panel mode
  starts the companion's idle wait (`_panel_rerendered`), as a re-render
  does, so the saved picture follows Apply and a kind switch. Save sends
  `source: "standalone"`: `prefs.assemble_save` writes the **panel group
  only** (gaps, time labels, flag display, Pin -- kept as in use, the gear
  has none), only what differs from the layer below. The panel's kind,
  axes and quantity are not preferences (they are its arguments, as for
  visplot). **Apply is orange while unapplied (2026-12-06):** while what
  it would send differs from what it last sent (or what the page showed
  at load). The payload holds only the kind shown, so switching kind
  marks it, edits to the other kind count only while it is shown, and
  switching back (or undoing an edit) turns it green again -- unlike
  visplot's Plot ▶, which stays orange until a Plot. Every control Apply
  reads (the colorize handles included) and the kind switch re-check it;
  Apply has no dark sheet, which hid its colour. The gear column is the
  figure's height and scrolls; as in
  the app's sidebar each part keeps its own height (`max-height: none`),
  else Bokeh squeezes them and Save is drawn over the scatter settings
  (seen in the first screenshot). In the dark theme the column and the
  status row have the sidebar's background (the status text is light).
  Checked: `jupyterlab_headless/examples/vispanel_gear.py`
  (Apply Phase: new image and picture; conflict: refused, nothing sent;
  Scatter: shown, raster hidden, new picture; Save with Time gaps closed:
  `{"panel": {"time_gaps": "closed"}}`; no page errors); visplot's flow,
  reattach, re-run, companion and Output View unchanged.
* **Checked** with the harnesses: JupyterLab (`ENTRY=vispanel`): renders,
  fits the cell, re-renders on zoom, `export()` after a zoom draws the
  zoomed range; tab (`APP=panel`): renders, no page errors.

## Order

1. iclean reattach: niter etc. on reconnect (case A, iclean). **Done 2026-11-25.**
2. Preferences: loading (`prefs.py`, user file, override file, `None`
   defaults, `inp()`) and saving (the two buttons) **done 2026-11-27**.
3. Companion-output prototype in the headless harness (verify items). **Done
   2026-11-30: all held** (see "Prototype, 2026-11-30").
4. visplot reattach (case A) and snapshot (case B) **done 2026-11-30**;
   restore on a re-run (case C) **done 2026-12-01** (the page snapshot, by
   place; see "visplot restore on a re-run, as built").
5. Remaining issue 2 items; single-panel entry point. **2026-12-02:**
   toolbar width (the cell's width), the bridge's repr and the stale GUI
   under the picture done, with a guard for a task tab nobody can see.
   **2026-12-03:** an Output View restored with the notebook gets its own
   comm (`claim()`); Bokeh's double load left as it is. Issue 2 is done
   (`issue35_spinoffs.md` §2).
6. vispanel, steps 1-4 **done 2026-12-03/06** (see "visplot in notebooks:
   single panels").
7. iclean: companion (case B) and Stop showing its picture; the picture
   also replaces any GUI whose kernel restarts or shuts down **done
   2026-12-06** ("iclean snapshot, as built"); next its preferences (the palette; channel vs mask statistics
   -- Darrell, 2026-12-06: not the tabs, which would move away from the
   iteration controls) **done 2026-12-06** ("iclean's preferences, as
   built"). iclean's restore on a re-run (case C) **deferred** (Darrell,
   2026-12-06; KI-2 of `devel/docs/known_issues.md`).
8. Colab (`save_state()`, restore, session end): **left for another time**
   (2026-12-06); KI-1 of `devel/docs/known_issues.md`.
