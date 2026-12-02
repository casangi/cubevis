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
- The top toolbar row is wider than a default notebook output and is cut off on the right.
- When the cell output and an Output View of it render at the same moment (JupyterLab restoring a
  workspace with the view open), both copies share one kernel comm; the copy that does not hold
  `comm.onMsg` gets no replies (review JC-1, "found, not fixed").
- Occasional stray "Bokeh is not defined" when a restored output's script runs before BokehJS
  (`_showable._wait_for_bokehjs` fixed the common case).
- Stray output (seen 2026-11-30): the cell that calls `iclean.notebook(...)` ends with the repr
  `<cubevis.bokeh.transport._low_level_transport.CommsTransport._display_bridge.<locals>.CommBridge
  object at 0x...>` -- something returns the bridge where Jupyter prints it.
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
