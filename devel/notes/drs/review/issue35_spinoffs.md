# Issues spun off from #35 (2026-11-25)

Drafts for GitHub, one section per issue. Each refers to the review
(`devel/notes/drs/review/transport_review_2026-11-16.md`, "the review") by item.

---

## 1. Restore GUI state when a page reconnects to a running session

**Labels:** iclean, visplot, notebook

After a page reload in JupyterLab -- saved notebook or `show(redisplay=True)` -- the GUI starts from its
state at `show()` while the kernel-side session carries on. A saved notebook restores the output as it
was first rendered; `redisplay=True` renders the kernel-side Bokeh models, which the browser's changes
never reach. Checked with `devel/tools/jupyterlab_headless/examples/reload_state.py`: after one iclean
cycle with niter=40 (5 left) and an unsent cycleniter edit, both paths came back with niter 50,
cycleniter 10, status "initial residual image" and a one-point convergence plot. Images and masks come
from the cubes and are current.

**The hazard:** Continue after such a reload sends niter=50, not 5 -- the user's iteration budget is
reset without any sign.

Shape of a fix: when a page connects to an existing session, it asks the kernel for the session's state
and brings its controls up to date. The kernel already holds most of it (iterations left, convergence
data, the last stop code). Edits never sent (a cycleniter change, regions not yet applied) stay lost
unless the GUI sends them as they happen. iclean first, then visplot (its view state: selection,
iteration position, layout).

Related: the earlier question of clean vs resumed state, restoring a saved-as-active notebook (a new
kernel has no session: the GUI is shuttered, which is correct).

**iclean done on `44-visplot-in-notebooks` (2026-11-25):** a page that loads asks the kernel for the
session's state (`InteractiveCleanUI.session_state`: the iteration and automask values the imager has,
niter and nmajor as left, the last result, the whole log, whether a cycle runs) and applies it; a page
loaded while a cycle runs waits for it with the buttons disabled. `reload_state.py` (saved and
`redisplay=True`) and `reload_running.py` check it.

**visplot done on `44-visplot-in-notebooks` (2026-11-30):** the page sends the kernel a snapshot of
itself after each exchange (what differs from the page as loaded, by model id, plus zoom, iteration
position and the grid's page) and, when it loads, gets it back with the panels as drawn now, in the
shape of a Plot answer; nothing is queried and nothing is plotted while it is put back. A page comes
back as it was when it last talked to the kernel. `examples/visplot_reattach.py` (saved and
`redisplay=True`) and `examples/visplot_reattach_grid.py` check it; `test_page_reattach.py` the kernel
side. Design and the kernel/page state map: `notebook_state_design.md`, "visplot reattach, as built".

**visplot's saved picture done (2026-11-30, case B):** `show()` puts a companion output before the
GUI; each page snapshot carries a PNG of the plots (taken in the page from the drawn figures), which
the kernel puts in the companion. The GUI hides it while it runs; a notebook saved and opened without
the plotter shows the plots as last seen. `examples/visplot_companion.py` checks it. Not in Colab
(`save_state()` there, to do).

**visplot restored when its cell is run again (2026-12-01, case C):** the companion also saves the
call, the MS's identity and the page snapshot (now keyed by each model's place in the document, plus
the snapshot as of the last Plot). Running the cell again in a new kernel with the same call and MS
plots what the last Plot sent and puts back the rest (staged choices, zoom, the grid's page); a
changed call, MS or visplot version starts fresh and says why. `examples/visplot_rerun.py`.

Design agreed 2026-11-25: `devel/notes/drs/review/notebook_state_design.md` (reattach, snapshot on
open, checked restore on run). Colab (2026-11-30): only the running cell's output can be written, so
there notebook state is saved explicitly (`save_state()`); JupyterLab keeps it current automatically.
Colab is the documented limitation (`notebook_state_design.md`, "Decision").

---

## 2. visplot in notebooks

**Labels:** visplot, notebook

Found in the 2026-11-24/25 notebook checks (`devel/tools/jupyterlab_headless`):

- ~~`visplot.notebook(...)` is not implemented ("not yet available"); notebooks use
  `VisibilityPlotter` directly. Needs a `visplot_notebook` layer from `scripts/sync_layers`, as iclean
  has `iclean_notebook`.~~ **Done 2026-12-01:** `cubevis/private/casatasks/visplot_notebook.py` is
  generated from the casatask template with `notebook: true` (the task's arguments, checks and log
  lines; returns the VisibilityPlotter unshown, transport `'auto'` rather than the task's websocket).
  Both layers' `notebook()` call it, and the harness notebook (`make_notebook.py`) now uses it:
  `from cubevis import visplot; vp = visplot.notebook(ms=...); vp.show()`. Tests:
  `test_notebook_layer.py`.
- ~~The top toolbar row is wider than a default notebook output and is cut off on the right.~~
  **Done 2026-12-02:** `Showable` gives a notebook GUI a fixed 1200 x 800 box, wider than JupyterLab's
  output (~1170 px at a 1600 px window). It now takes `notebook_sizing='stretch_width'` (the cell's
  width, `notebook_height` high) and visplot uses it: the toolbar wraps (three rows at 1280 px) and
  nothing is clipped. iclean keeps `'fixed'`.
- ~~When the cell output and an Output View of it render at the same moment (JupyterLab restoring a
  workspace with the view open), both copies share one kernel comm; the copy that does not hold
  `comm.onMsg` gets no replies (review JC-1, "found, not fixed").~~ **Done 2026-12-03.** In that
  restore the bridge widget renders *once* (one cubevis comm in the kernel) and both GUI copies took
  its comm from `window["cubevis_"+id]`; a view opened later works because the bridge renders again
  and opens a second comm. The bridge's slot now has `claim()` (first claim: the bridge's comm; later
  ones: a new comm on the same kernel connection) and `CommsTransport.retrieveComm` claims, falling
  back to `comm` for an older bridge -- an old bundle with the new bridge behaves as before. Colab's
  path hands out its one comm. Python unchanged (several comms per transport, replies on the
  request's comm). Harness `examples/output_view.py`: after the restore both copies hold their own
  comm and a Plot in each is answered and redraws; tests `test_bridge_claim.py`. Bundle rebuild.
  Closing an Output View leaves its comm open on the Python side, as a later-opened view already did.
- ~~Occasional stray "Bokeh is not defined" when a restored output's script runs before BokehJS.~~
  **Closed 2026-12-03, no change:** in the same restore Bokeh's notebook loader runs once per copy;
  it is generated with `force = true`, so the second copy resets the shared loading state and injects
  the five scripts again (the counter ends at -5). Wasteful, but in five of six restores BokehJS
  loaded in about 3 s and both GUIs ran; the one failure (still loading after 20 s, right after a
  fresh JupyterLab start) did not come back. Avoiding it would mean replacing Bokeh's loader.
- ~~Stray output (seen 2026-11-30): the cell that calls `iclean.notebook(...)` ends with the repr
  `<cubevis.bokeh.transport._low_level_transport.CommsTransport._display_bridge.<locals>.CommBridge
  object at 0x...>` -- something returns the bridge where Jupyter prints it.~~ **Done 2026-12-02:**
  nothing returned it: it is the `text/plain` of the bridge widget's own display, which a front end
  without the widget shows (a saved notebook, GitHub, nbviewer; JupyterLab shows "Error displaying
  widget: model not found" instead). `CommBridge.__repr__` is now empty.
- **Done 2026-12-02:** a saved notebook opened with no plotter showed the companion's picture and,
  below it, the whole GUI greyed out ("No active session"). The page now hides the GUI when its
  picture stands in for it (`notebook_state_design.md`, case B).
- **Guard, 2026-12-02:** the `visplot(...)`/`iclean(...)` task's tab is a local file talking to
  127.0.0.1, so it needs a browser on the kernel's machine. On JupyterHub, or Linux with no display
  (ssh without X), nothing opened and the task waited for ever (no wall-clock timeouts, issue #35).
  `BokehAppContext.show` now raises with the alternatives (`cubevis.utils._browser.
  tab_unreachable_reason`): `JUPYTERHUB_API_URL`/`JUPYTERHUB_SERVICE_PREFIX` set, or Linux with neither
  `DISPLAY` nor `WAYLAND_DISPLAY` (`BROWSER` set overrides), or `webbrowser.open` returning False (its
  result was ignored). Real tab support on a hub (HTTP through `jupyter-server-proxy`, the tab opened
  from the cell) would be its own issue. Tests: `test_tab_transport.py`.
- In a kernel, a long synchronous render holds the kernel: TW Hya's initial scatter (102 M samples,
  ~10.5 GB with 4.7 GB free) took 10.7 s. See issue 3.

Direction agreed 2026-11-25 (`notebook_state_design.md`): a single configured panel as the notebook
idiom, the full app still supported.

Fixed on `44-visplot-in-notebooks` (2026-11-25): a reloaded page that sent before its comm was found
closed the comm and retried a WebSocket for ever (`comm_mgr.ts`; see the `jupyterlab_headless` README).

Fixed on `35-transport-bugs` (for reference): `visplot(...)` run in a cell opened a tab that could not
reach the kernel (review WS-7).

---

## 3. Long handlers off the event loop (HB-1, rest)

**Labels:** transport, performance

The review's HB-1 (1) and (2) are done (busy-tolerant heartbeat, loop-lag monitor). Still to do: move
handlers the lag monitor shows to be long off the event loop. Static audit: every image-cube handler
(`_image_pipe` channel fetch with statistics and histogram, spectrum, `edit_mask` -- cube scope can be
long -- and the colormap histogram) runs on the loop; moving them needs one lock per cube, as casacore is
not thread-safe and loop-side code touches the same cube.

Decided 2026-11-23: measure first. Run iclean and visplot on TW Hya with `CUBEVIS_DEBUG=1` and collect
`event loop blocked for N s (running: <handler> ...)` lines (DEBUG from 1 s, INFO from 8 s); move what
they show, in order of time.

---

## 4. Colab transport (review §5)

**Labels:** transport, colab

Untested in this round. Open: CO-1 (`_colab_inflight` accounting), CO-2 (chunk reassembly assumes `init`
first), CO-4 (encoding overhead), CO-5 (kernel `_parents` from a worker thread), CO-6 (BroadcastChannel
premise), CO-7 (messages before the bridge listens), CO-8 (dead code). CO-3 fixed. Also: check JC-1's
behaviour (reload, second view, `show(redisplay=True)` -- which currently says "not available" in Colab)
on Colab.

---

## 5. Remote-kernel bridge (review §6)

**Labels:** transport, remote

RK-1 fixed (forget on timeout). Open: RK-2 (one comm serialises every remote call, including status
polls), RK-3 (an undecodable frame kills the relay for a worker), RK-4 (unobserved background tasks),
RK-5 (`KernelClientTransport.run` error handling), RK-6 (kernel-side transport never reports connected),
RK-7 (`JobRegistry` keeps every job), RK-8 (read loops awaiting callbacks inline), RK-9 (small items),
and the remote data-path optimisations (OPT-*). Order from the review: RK-3/RK-4 first, then RK-2, RK-5,
RK-6, RK-7; measure OPT-1 with `tests/manual/visplot/bench_remote_overhead.py`.

---

## 6. User preferences: save and restore

**Labels:** iclean, visplot, notebook

Save and restore data-independent preferences: gear tab shown / pinned (`gear_pin`), `pin_layout`,
initial layout or preset, sidebar collapsed, theme, `time_labels`, colormap defaults. Wanted inside
notebooks (issue 1's notebook state) and outside them alike.

**Done on `44-visplot-in-notebooks` (2026-11-27):** `cubevis/toolbox/visplot/prefs.py`, three groups
(`app`, `grid`, `panel`); the preference-backed `VisibilityPlotter` arguments default to `None`; `prefs=`
/ `$CUBEVIS_PREFS` (`none`: built-in only); `inp()` shows the value a `None` comes to (`None` is still
passed and saved in `visplot.last`); "Save my defaults…" in the sidebar (a gear-tab button, removed
2026-11-30) (`prefs.choose_panel`, `prefs.assemble_save`, `_handle_save_prefs`), the sidebar's with a
*Save to* path starting at the `prefs=` file, else the user file (2026-11-30), `vp.save_prefs(path)`, writing only what differs from the layer below
(`prefs.baseline_for`); Panel A / B gear tabs hidden
while Grid shows; `test_prefs.py`. Design as built in `notebook_state_design.md`. Still to do: the
notebook companion output storing these with each output's state; iclean's few preferences.

Agreed 2026-11-25 (design in `devel/notes/drs/review/notebook_state_design.md`): a `prefs` scope in
`view_state.py` (revised 2026-11-27: a module of its own); layers built-in defaults < `~/.config/cubevis/prefs.json` < override file (`prefs=` on
`VisibilityPlotter` and the tasks, or `CUBEVIS_PREFS`; partial, merged over the user file) < the
notebook output's saved state < explicit arguments. Saving is explicit ("Save my defaults…"). One
preference set, read where the GUI is built; no kernel-specific preferences for remote kernels.
Preference-backed constructor arguments need a sentinel default, as `sync_layers` copies defaults
verbatim into the task layers.

---

## 7. visplot: open another MS in a new tab

**Labels:** visplot, enhancement

> **Filed as #49 (2026-12-02)**, scheduled separately from the notebook work; the issue is now the
> record. Refined there: "Open MS..." is offered only when visplot owns its window (the
> `visplot(...)` task, including from a notebook cell and in cubevis remote sessions, where B reuses
> A's kernel with a new execution context), and hidden when the GUI is embedded in a cell output
> (`visplot.notebook(...)`: open B in a new cell). The task's tab needs the GUI's Python on the
> browser's machine; on JupyterHub, remote servers or Binder it cannot show a tab (a guard on
> `44-visplot-in-notebooks`; real support is a separate issue). The text below is the original note.

Users have asked to open another MS after starting with one. Changing the MS in place is a rebuild
of everything the GUI offers (tables, panels, grid, flags with their pending edits, caches), and with
no Bokeh server Python cannot reshape the page. Darrell's idea (2026-11-30): "Open MS..." collects a
path, Python checks it (the browser cannot see the files; `detect_data_format`) and makes a **new**
plotter with the same preferences, shown in a **new tab**, both left open. One route for every front
end: a notebook GUI cannot make a new output (in Colab not at all) but can open a tab.

Open: one Python process (a new plotter with its own app context; reuses what exists; costs are
memory -- caches doubled -- and the GIL: a long render in one freezes the other, issue 3) or a
process per MS (isolated; slower start, no sharing, who owns it); can two tab sessions coexist in one
process (ports, event loops); lifecycle -- does casashell's `visplot()` return when its window or all
windows close, does one plotter's Done affect the other. Sharing: preferences already (the file);
pending flags stay per MS; linked cursors across MSs would be the only reason to share a process.
Suggested start: same process, kept so that a process per MS stays possible. Notebook state keys do not
include the MS (`visplot#1`, or `key=`); the MS is in the saved state.

---

## Not an issue: cubevis release

The kernel fingerprint (`python -m cubevis._fingerprint`) changed several times on `35-transport-bugs`;
a release when the branch merges, so remote kernels and notebooks pick up the new JS tag.
