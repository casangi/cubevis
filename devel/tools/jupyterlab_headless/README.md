# Headless JupyterLab harness

Drives a JupyterLab notebook running visplot in headless Chromium, to check
the Jupyter comm transport (`CommsTransport`) the way a user meets it: page
reloads, a second view of the output, the kernel connection dropping.  Written
for transport review JC-1 (issue #35, 2026-11-24).

## Setup

    pip install jupyterlab anywidget playwright
    MS=/path/to/some.ms python make_notebook.py /tmp/jl
    # its one cell is what users write: visplot.notebook(ms=...); vp.show()
    # (ENTRY=class constructs VisibilityPlotter directly; ENTRY=vispanel
    # writes vispanel.notebook(...), one panel, with VPKW="kind='scatter', ...")
    jupyter lab --no-browser --port 8899 --ServerApp.token='' --ServerApp.password='' \
        --ServerApp.disable_check_xsrf=True --LabApp.expose_app_in_browser=True \
        --ServerApp.root_dir=/tmp/jl &

`expose_app_in_browser` gives the page `window.jupyterapp`, through which
cells are run with JupyterLab's own commands.

## Running

    python drive.py examples/jc1_views_reload.py /tmp/out/jc1
    python drive.py examples/visplot_flow.py /tmp/out/flow

Every run starts with a fresh kernel and a reset workspace.  The steps file is exec'd with `pg`,
`ctx` (`ctx.set_offline(True)` drops the kernel connection), `run_cell(i)`
(returns the cell's output text), `add_cell(code)`, `cell_output(i)`,
`wait_idle()`, `reload()`, `console` and `out`.  The page's console goes to
`OUT_console.txt`, a screenshot to `OUT.png`.

Environment: `JL_URL` (default `http://127.0.0.1:8899/lab/tree/t.ipynb`),
`CHROME` (browser executable), `BUNDLE` (a cubevisjs.min.js to serve instead
of the one in `cubevis/__js__`, e.g. a fresh `bokeh build`), `INIT_JS` (a
script run in the page before anything else, for tracing).

## Seen with it (JupyterLab 4.6, 2026-11-24)

- A reload of a notebook **not saved** since the GUI was shown leaves no GUI
  (JupyterLab rebuilds the page from the file) while the session runs on in
  the kernel, which cannot tell.  `vp.show(redisplay=True)` /
  `ic.show(redisplay=True)` shows it again and it carries on; a plain second
  `show()` says so (`examples/reload_unsaved.py`; iclean checked the same way,
  with CASA 6.7.6 and a simulated VLA MS).
- After a reload, saved or not, the iclean GUI starts from its state when
  `ic.show()` ran, while the kernel carries on from where it was
  (`examples/reload_state.py`, 2026-11-25).  After one cycle with niter=40
  (5 left) and an unsent cycleniter edit, both paths came back with
  niter 50, cycleniter 10, status "initial residual image" and a one-point
  convergence plot.  A saved notebook keeps the output as it was first
  rendered; `redisplay=True` renders the kernel-side Bokeh models, which the
  browser's changes never reach.  The image and the mask come from the cubes,
  so they are current.  Continue after such a reload sends niter=50, not 5.
  **Fixed on `44-visplot-in-notebooks` (2026-11-25, spin-off issue 1):** the
  page asks the kernel for the session's state when it loads
  (`InteractiveCleanUI.session_state`).  With niter=400 and cycleniter=15
  sent, then cycleniter=7 typed: both paths come back with niter 345,
  cycleniter 15 (7 was never sent), the cycle's status and a two-point plot,
  and Continue carries on from 345.  `examples/reload_running.py` reloads
  while a cycle runs (a notebook that slows `arun_cycle`): the page shows the
  cycle's settings and progress with the buttons disabled, and its result
  when it ends.
- visplot the same way (2026-11-30): after a reload the page showed its first
  view (Amplitude, Side by Side, full extent) whatever had been plotted.
  **Fixed on `44-visplot-in-notebooks`:** the page sends the kernel a
  snapshot of itself after each exchange and gets it back, with the panels
  as drawn now, when it loads.  `examples/visplot_reattach.py` (`MODE=saved`
  or `unsaved`, the latter through `vp.show(redisplay=True)`): Phase plotted,
  sqrt scaling, a zoom and Over / Under come back, Plot green, and a Y-axis
  edit made after the last exchange does not.
  `examples/visplot_reattach_grid.py`: Grid on page 2 of 176, Light theme and
  Elapsed time labels come back.
- visplot's companion output (2026-11-30, case B): a saved notebook opened
  without the plotter showed only a dead GUI.  **Added on
  `44-visplot-in-notebooks`:** `show()` puts a picture of the plots as last
  seen before the GUI, kept current from the page and hidden while the GUI
  runs.  `examples/visplot_companion.py`: the picture arrives (first display,
  after a Plot), hidden; saved with all four mime types; hidden after a
  reload; shown after a kernel restart and a page reload (the kernel is
  restarted through the server's API: the menu command waits on a dialog).
- visplot restored when its cell is run again (2026-12-01, case C).
  `examples/visplot_rerun.py`: Phase plotted, Over / Under, a zoom, a staged
  Y axis and a later log scaling; saved, kernel restarted, cell run: all of
  it back (Plot orange for the staged Y axis).  With `theme='light'` added to
  the call: the first view, and the cell says the call changed.
- A reloaded notebook page that sent before its comm was found (the bridge
  can take a while, JC-3) took that for a lost connection: the CommMgr closed
  the comm and retried a **WebSocket**, which a notebook page has no address
  for (`object null is not iterable`, for ever).  The page then never heard
  from the kernel again.  Seen first through the iclean state request above,
  which is sent from an init script; any early send could do it.  Fixed in
  `comm_mgr.ts` (2026-11-25): the comms setup counts as the attempt under way
  (early sends wait for it) and a reconnect makes a transport of the kind
  chosen at load.  Needs rebuilt bundles.
- `visplot(...)` / `iclean(...)` run in a cell open a browser tab, which
  could not reach the kernel: its CommMgr had chosen Jupyter comms, so the
  first request (stepping to the first Antenna) never returned (2026-11-25,
  review WS-7).  The tasks now ask for a websocket
  (`examples/visplot_task_tab.py`: cell 0 records `webbrowser.open`'s URL,
  which the steps open in a second page).
- A reload did not bring the visplot output back (`Bokeh is not defined`: the
  restored embed script ran before BokehJS loaded); the bridge did, opening a
  new comm.  Fixed the same day (`_showable._wait_for_bokehjs`): the output
  comes back and carries on the session.
- Losing the kernel connection for up to 60 s loses nothing: jupyter_server
  replays what was sent meanwhile.
- When the cell output and an Output View of it render at the same moment
  (JupyterLab restoring a workspace with the view open), both copies share one
  kernel comm; the copy that does not hold `comm.onMsg` gets no replies.  Open.
- The basic flow (`examples/visplot_flow.py`: Plot, the flag tool, layouts,
  iteration) behaves as in a browser tab.  The top toolbar row is wider than a
  default notebook output and is cut off on the right.
- JupyterLab restores the panels of the previous run (an Output View left open
  renders the output a second time); `drive.py` opens with `?reset` to avoid
  it.

- **Companion output prototype (2026-11-30)**, `examples/companion_nb.py` (writes the
  notebook: `python examples/companion_nb.py /home/claude/jl/comp.ipynb MS`) and
  `examples/companion_output.py` (`NB=` the notebook's path): an output beside an
  iclean GUI, updated by `display_id` from a later cell, a thread and a cubevis comm
  handler, saved, reloaded, read back by the kernel. All held; findings in
  `devel/notes/drs/review/notebook_state_design.md` ("Prototype, 2026-11-30").
- **jupyter_bokeh comparison (2026-11-30)**, `examples/jupyter_bokeh_reload.py`
  (`NB=` the notebook's path; the notebook layout is in its header): sync works
  both ways while live; after save and reload with the kernel alive the widget
  shows its value at creation (stale); reopened without a kernel, "model not
  found". Findings in `notebook_state_design.md`, "Other tools".
- **visplot in a cell (2026-12-02, spin-off issue 2)**, `examples/cell_display.py`
  (`VW=` the window width) then `examples/cell_display_open.py`: the GUI was a
  fixed 1200 px, wider than the output (~1170 px at 1600 px), and the toolbar's
  right end was cut off; it now takes the cell's width (nothing clipped at
  1280 or 1600 px).  The bridge widget's saved `text/plain` was its repr
  (`<...CommBridge object at 0x...>`, shown where the widget cannot be);
  now empty.  Opened with no plotter, the notebook showed the picture and
  the greyed-out GUI below it; now only the picture.
- **Output View (2026-12-02)**, `examples/output_view.py`: a view opened after
  the cell ran works; a page load that restores the notebook and the view
  together runs the BokehJS loader twice (once it never finished) and only
  the view's copy gets replies.  **2026-12-03:** the bridge rendered once and
  both copies took its comm; with `claim()` (needs the rebuilt bundle, or
  `BUNDLE=` a build) each copy has its own and step C's Plot is answered in
  both.  The double load is Bokeh's own loader; left as it is.
- **iclean in this sandbox (2026-12-03):** `have_network()` fails here (the
  Google probe is not reachable), so iclean asks for its scripts as `file://`
  URLs, which the page may not load.  Cell 0 of an iclean notebook needs
  `import cubevis.bokeh.state._initialize as _i; _i.have_network = lambda: True`
  (`drive.py` serves the CDN URLs).  With the calplot `sim.ms`, use
  `cell='10arcsec'` (at 4 arcsec the PSF fit fails); `reload_state.py` then
  passes (its "niter below 345" was for another MS).
- On a machine with no display, `visplot(...)`/`iclean(...)` tasks now refuse
  to open a tab; set `BROWSER` (as `visplot_headless/live.sh` does) for the
  harness's task examples.
- **vispanel's gear (2026-12-05)**, `examples/vispanel_gear.py` (`ENTRY=vispanel`
  notebook): hovers the plot and clicks the toolbar's gear (2026-12-06),
  checks Apply's orange (switch kind, edit the other kind, switch back,
  edit, Apply, undo; `OUT_pending.png`), Applies Phase, an axes conflict (refused in the page),
  Scatter, then Save my defaults with Time gaps closed (to `OUT_prefs.json`).
  Reports the image/point updates, the status line, which kind is shown and
  whether the companion's picture followed each Apply.
- **iclean's companion (2026-12-06)**, `examples/iclean_companion.py`:
  `ENTRY=iclean make_notebook.py` writes `iclean.notebook(vis=$MS, ...)` (images
  `ic.*` beside the MS; `ICKW` replaces the arguments after `vis`, e.g. with
  `specmode='cube'` for a channel slider).  Checks the picture arrives and is
  hidden while the GUI runs, follows a channel change and a cycle, is saved,
  stays hidden after a reload and shows (the GUI hidden) after a kernel restart.
- **iclean's Stop (2026-12-06)**, `examples/iclean_stop.py` (`ENTRY=iclean`, a
  cube): Stop shows the companion's picture in the GUI's place; the walkthrough
  accepts Stop's `confirm()` (`pg.on("dialog", ...)`: Playwright otherwise
  dismisses it and iclean never stops).  `VPKW` / `ICKW` with
  `kernel_name='python3'` run the companion walkthroughs with a second local
  kernel as the remote one.
- **The kernel going away (2026-12-06):** a REST restart
  (`POST /api/kernels/<id>/restart`) reaches the page only as kernel status
  `starting` (never `restarting`, which a restart from the page itself shows);
  comm messages sent by the exiting kernel (from `atexit` or `do_shutdown`) do
  not arrive -- JupyterLab drops the comms first.  The bridge's ESM watches the
  status (`watchKernel`); `kernel.restart()` from `pg.evaluate` is a restart
  from the page.  `examples/kernel_ended.py` (`HOW=rest|ui|shutdown`) checks it.
- **`vp.close()` (2026-12-06)**, `examples/visplot_close.py`: parks the GUI (the
  picture in its place); Plot then close at once checks the pending picture is
  sent first.
- **iclean's preferences (2026-12-06)**, `examples/iclean_prefs.py`: write
  `{"iclean": {"palette": "Viridis", "statistics": "mask"}}` to `$PREFS`
  (default `/tmp/iclean_prefs_test.json`) and add `prefs='...'` to `ICKW`; the GUI
  starts with them, and Save my defaults... writes `$PREFS.saved.json`.
