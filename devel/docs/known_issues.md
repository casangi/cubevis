# cubevis: known issues

Issues that are understood but deliberately not fixed yet: what happens,
why, what is done today, and the ways out considered. Not a bug tracker --
each entry should be enough for someone picking the issue up later to start
without the conversation that found it. Add an entry when an issue is
investigated and parked; remove it (or mark it done, with a pointer) when
it is fixed.

| ID | Area | Issue | Status |
|---|---|---|---|
| KI-1 | notebooks | Colab: notebook state (the companion output, restore, session end) does not work as in JupyterLab | Open -- documented limitation (Darrell, 2026-11-30, 2026-12-06) |
| KI-2 | iclean, notebooks | iclean does not restore its view when its cell is run again in a new kernel | Deferred (Darrell, 2026-12-06): modest gain |

---

## KI-1. Colab: notebook state

**Area:** visplot / vispanel / iclean shown in a notebook cell
(`visplot.notebook(...)`, `vispanel.notebook(...)`, `iclean.notebook(...)`).
**Design:** `devel/notes/drs/review/notebook_state_design.md` ("Three
cases", "Where the notebook state is kept: a companion output", "Colab,
2026-11-30").

### What JupyterLab does today

1. **Companion output (case B).** `show()` displays a second output just
   before the GUI, with a `display_id` (`Showable.set_companion`;
   `cubevis/bokeh/state/_companion.py`): a state JSON
   (`application/vnd.cubevis.state+json`), the last picture of the GUI
   (`image/png`, and captioned HTML). The page takes a picture of its
   figures a moment after each exchange with the kernel and sends it; the
   kernel replaces the output's contents with `update_display`, from
   whatever cell or thread happens to be running. JupyterLab saves that
   output with the notebook, so a notebook opened later (no kernel, a new
   one, GitHub, nbviewer) shows the last view, with "run the cell to work
   with it again". While a page talks to its kernel a style rule hides the
   picture; opened without a kernel, the dead GUI under it is hidden.
2. **Reattach (case A).** A page reloaded while the kernel lives asks the
   kernel for its state (iclean: `session_state()`; visplot: the page
   snapshot it last sent) and puts itself back.
3. **Restore on a re-run (case C, visplot and vispanel).** A cell run again
   in a new kernel reads the notebook as last saved -- the file is
   `__session__`, the cell is the running request's `cellId` -- finds the
   companion, checks the call and the MS fingerprint, and plots back to the
   view the picture shows.
4. **Session end.** When the session ends -- iclean's Stop, `vp.close()`, or
   the kernel restarting or shutting down -- the GUI is parked: disabled,
   with the companion's picture in its place. The kernel going away is seen
   by the notebook bridge's JavaScript, which watches JupyterLab's kernel
   connection (`watchKernel` in `_low_level_transport.py`): JupyterLab
   drops a kernel's comms on the page as a restart begins, so nothing the
   kernel sends then arrives.

### How Colab differs (tested 2026-11-30, `tests/manual/jupyter/companion-colab.ipynb` Part A, by Darrell)

* **A cell's output can be written only while that cell runs.**
  `update_display` from a later cell shows a new output there instead;
  from a thread or a timer after the cell finished, or with the first
  cell's parent header, it is ignored. The companion cannot follow the GUI.
* **No cell id, no notebook file.** The execute request's metadata has only
  `colab`; `__session__` / `$JPY_SESSION_NAME` is the notebook's GitHub
  URL. `google.colab._message.blocking_request('get_ipynb')` returns the
  page's copy of the notebook with its outputs -- but a cell run again has
  its outputs cleared before the kernel can read them.
* **Each cell's outputs are in an iframe of their own** with a fresh origin
  on reload: a script sees only its own cell (the hide rules work within a
  cell only), `localStorage` does not survive a reload, and what a script
  writes into an output is never saved. A `BroadcastChannel` between
  outputs works (cubevis's Colab transport uses it).
* **The transport is different:** `google.colab.kernel.comms` and the
  widget bridge relaying through `BroadcastChannel`s, with Python's replies
  polled for. The bridge's Colab path has no JupyterLab kernel connection,
  so `watchKernel` does not run there.

### How this fails in Colab now

* **No companion** (`is_colab()`: `show()` does not set one, and the page is
  told not to send pictures): a Colab notebook saved and opened later shows
  the GUI disabled ("No active session -- re-run the cell") where the
  plots were, not a picture of them.
* **No restore on a re-run** (case C): no cell id and no saved file to read.
* **Session end:** iclean's Stop shuts the GUI as before ("Interaction
  Complete"; no picture to show); a kernel restart is not noticed by the
  page until its next request fails.
* **Reload while the kernel lives** (case A) over Colab's transport: not yet
  checked (`companion-colab.ipynb` Part B).

### Possible solutions

1. **`save_state()`** (agreed in principle, 2026-11-30): run in a cell of its
   own, it writes a companion *there* -- the picture and the state as they
   are now. In JupyterLab it is a manual "now" beside the automatic one.
   The catch: it must have the picture when it is called. It cannot ask the
   page and wait -- in Colab the page's reply reaches the kernel only after
   the cell has finished (a JS-to-Python comm message waits for the
   kernel; expected from how Colab queues comm messages, not yet measured).
   Ways to have the picture in hand:
   * **The page keeps the kernel's picture current**, as in JupyterLab, but
     in Colab throttled (after ~5 s idle, and only when it changed): a
     picture is 100-250 KB of base64, and Colab's transport relays every
     message through the bridge. Simple; the traffic is the risk.
   * **The kernel draws the picture itself**: vispanel already does
     (`_panel_companion_png`, the panel's matplotlib export at its last
     viewport); visplot could do the same with its headless export
     (`_export_png`) of every shown panel at the viewport each last asked
     for -- no page involved, so nothing to send over Colab's transport.
     iclean would need a kernel-side picture of the shown plane (its image
     cube, colormap and range are in the kernel; the convergence plot is
     not drawn there today). The picture then matches the PNG export's
     chrome, not the GUI's (fonts, toolbar), as `export()` does.
2. **Restore on a re-run in Colab** (design note, "Restoring, both"): read
   the notebook once, when cubevis is first used in the session, with
   `get_ipynb`, and keep every companion by its key (the app id in the state
   JSON); a GUI created and shown in *later* cells starts from its saved
   state (fingerprint checked). Creating and showing in separate cells keeps
   the showing cell's saved output readable (a cell run again has its
   outputs cleared first). Needs `save_state()` outputs to restore from.
3. **Session end in Colab:** find whether `google.colab.kernel` exposes the
   kernel's status to an output's script (unknown); otherwise the GUI is
   parked only by what Python ends itself (Stop, `close()`), which can tell
   the page while the kernel runs.
4. **Check Part B** (reload with the kernel alive) before any of the above.

### Status

Open. JupyterLab is the common case and works as above; Colab is the
documented limitation (Darrell, 2026-11-30). Revisited 2026-12-06 and left
for another time.

---

## KI-2. iclean: no restore when its cell is run again

**Area:** `iclean.notebook(...)` in a cell run again in a new kernel (case C).
**Design:** `notebook_state_design.md`, case C table ("iclean view").

visplot and vispanel come back to the view their companion saved when the
same call is run again on the same data. iclean starts fresh: its companion
(the picture, 2026-12-06) is shown until the GUI starts, but nothing is read
back from it.

**What it would restore:** the image tab, the control tab, the channel and
Stokes plane, and the zoom. **Never** the iteration or automask values (they
come from the cell's code), the colormap range (it follows the residual) or
the masks (they are on disk). The check would be the call plus each image
product's shape and coordinates, not their contents (a previous run's
cycles change the residual, so a check of contents would almost never
match). Unlike visplot's restore (the page snapshot, models by place),
iclean's Python side would declare which models are view state: its page is
built mostly from CubeMask parts, where excluding by type would be fragile.

**Status:** deferred (Darrell, 2026-12-06): a modest gain next to the
companion and the preferences, which are done. Revisit if users ask.
