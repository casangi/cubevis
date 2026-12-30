"""Run visplot as the casatask does -- browser GUI plus a live websocket
kernel -- but record the page URL instead of opening a browser.

    python serve.py ms=<path> [VisibilityPlotter key=value ...]

Values "True"/"False" become booleans; everything else is passed as a
string, as the task's string arguments are.  APP=panel serves one panel
(``VisibilityPlotter.panel``, the vispanel task) instead of the app.  `live.sh` runs this with
BROWSER pointing at `record_url.sh`, which writes the URL to url.txt.

CVDEBUG=<logger>[,<logger>...] sets those loggers to DEBUG, e.g.
CVDEBUG=cubevis.bokeh.transport._comm_mgr,cubevis.bokeh.transport._low_level_transport
shows each handshake in serve.log.
"""
import os, sys, warnings, logging
warnings.filterwarnings("ignore")
for _name in filter(None, os.environ.get("CVDEBUG", "").split(",")):
    _log = logging.getLogger(_name.strip())
    _log.setLevel(logging.DEBUG)
    if not _log.handlers:
        _h = logging.StreamHandler()
        _h.setFormatter(logging.Formatter("[%(name)s] %(levelname)s: %(message)s"))
        _log.addHandler(_h)
        _log.propagate = False
HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.environ.get("CUBEVIS_ROOT", os.path.abspath(os.path.join(HERE, "..", "..", ".."))))
from uuid import uuid4
from cubevis import exe
from cubevis.toolbox.visplot.visibility_plotter import VisibilityPlotter

kw = {}
for a in sys.argv[1:]:
    k, v = a.split("=", 1)
    if v in ("True", "False"):
        v = v == "True"
    kw[k] = v
# SLOW_PLOT=<seconds>: delay every Plot reply, to check behaviour (e.g. the
# busy indicator) when a plot takes longer than the browser's own timers.
_slow = float(os.environ.get("SLOW_PLOT", "0") or 0)
if _slow > 0:
    import asyncio
    _orig_plot = VisibilityPlotter._handle_plot
    async def _slow_plot(self, msg, context=None):
        await asyncio.sleep(_slow)
        return await _orig_plot(self, msg, context=context)
    VisibilityPlotter._handle_plot = _slow_plot
# BLOCK_PLOT=<seconds>: the same, but holding the event loop (time.sleep), as
# a handler that does its work on the loop does: Python answers nothing
# meanwhile, not even the page's pings (HB-1).
_block = float(os.environ.get("BLOCK_PLOT", "0") or 0)
if _block > 0:
    import time as _time
    _orig_plot_b = VisibilityPlotter._handle_plot
    async def _block_plot(self, msg, context=None):
        _time.sleep(_block)
        return await _orig_plot_b(self, msg, context=context)
    VisibilityPlotter._handle_plot = _block_plot
# APP=panel (2026-12-03): one panel, as the vispanel task builds it
# (VisibilityPlotter.panel; no flagging).
if os.environ.get("APP") == "panel":
    app = VisibilityPlotter.panel(headless=False, **kw)
else:
    # transport="websocket": as the visplot task, which owns its tab (Open MS..., #49)
    app = VisibilityPlotter(headless=False, enable_flagging=True, transport="websocket", **kw)
# live.sh starts this in the background, where a non-interactive shell
# makes SIGINT ignored: put Python's own handler back, so a test can send
# the Ctrl-C a user would (an orphaned tab, 2026-12-04).
import signal
signal.signal(signal.SIGINT, signal.default_int_handler)
# GROUP_EVENT_FILE=<path> (A2, 2026-12-29): when that file appears, its
# text is taken as a calibration table's path and the plotter is told, as a
# calplot tab of its window group tells it after a Write
# (``_group_event("caltable_written")``); the file is then removed.
_evt = os.environ.get("GROUP_EVENT_FILE")
if _evt:
    _orig_ts = app._task_server

    async def _task_server_watching():
        import asyncio

        async def watch():
            while True:
                await asyncio.sleep(0.3)
                if os.path.exists(_evt):
                    with open(_evt) as f:
                        path = f.read().strip()
                    os.remove(_evt)
                    app._group_event("caltable_written", path=path, remote=False)
        t = asyncio.ensure_future(watch())
        try:
            return await _orig_ts()
        finally:
            t.cancel()
    app._task_server = _task_server_watching
ctx = exe.Context(exe.Mode.SYNC)
ui, task = app(ctx, uuid4())
ui.show()
print("SERVING", flush=True)
ctx.execute(task, uuid4())
