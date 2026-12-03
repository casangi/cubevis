"""Where the GUI is shown decides the transport, not where Python runs
(2026-11-25).

``visplot(...)`` run in a notebook cell opened its GUI in a browser tab
(``BokehAppContext.show``: ``webbrowser.open('file://...')``) while its
``CommMgr``, made in a Jupyter kernel with transport 'auto', chose Jupyter
comms.  A ``file://`` tab cannot reach the kernel's comms, so the GUI showed
its first (embedded) view and then waited forever on its first request
(stepping to the first Antenna).  The visplot and iclean tasks now ask for
'websocket', and ``BokehAppContext.show`` refuses a comms ``CommMgr`` instead
of hanging.

    MS=/path/to/small.ms pytest tests/manual/visplot/test_tab_transport.py
"""
import inspect
import os
from types import SimpleNamespace

import pytest

from cubevis.bokeh.transport import CommMgr
from cubevis.bokeh.transport import _environment
from cubevis.bokeh.models import BokehAppContext

MS = os.environ.get("MS", "/home/claude/data/live.ms")


@pytest.fixture
def in_kernel(monkeypatch):
    """Make CommMgr's transport detection see a Jupyter kernel."""
    monkeypatch.setattr(_environment, "is_jupyter_kernel", lambda: True)


def test_auto_in_a_kernel_is_comms(in_kernel):
    assert CommMgr().transport_type == "jupyter"


def test_websocket_asked_for_is_kept_in_a_kernel(in_kernel):
    assert CommMgr(transport_type="websocket").transport_type == "websocket"


def test_tab_show_refuses_a_comms_comm_mgr():
    fake = SimpleNamespace(comm_mgr=SimpleNamespace(transport_type="jupyter"))
    with pytest.raises(RuntimeError, match="browser tab cannot reach"):
        BokehAppContext.show(fake)


def test_iclean_tab_asks_for_websocket_notebook_for_auto():
    from cubevis.toolbox.iclean import InteractiveClean, InteractiveCleanNotebook
    assert InteractiveClean._TRANSPORT == "websocket"
    assert InteractiveCleanNotebook._TRANSPORT == "auto"
    from cubevis.toolbox.iclean import InteractiveCleanUI
    assert inspect.signature(InteractiveCleanUI.__init__).parameters["transport"].default == "auto"


def test_visplot_task_layers_ask_for_websocket():
    from cubevis.toolbox.visplot.visibility_plotter import VisibilityPlotter
    assert inspect.signature(VisibilityPlotter.__init__).parameters["transport"].default == "auto"
    import cubevis.private.casatasks.visplot as task
    assert "transport = 'websocket'" in inspect.getsource(task._visplot_t)


@pytest.mark.skipif(not os.path.isdir(MS), reason="no MS (MS=)")
def test_visplot_websocket_in_a_kernel(in_kernel):
    from cubevis.toolbox.visplot.visibility_plotter import VisibilityPlotter
    with VisibilityPlotter(ms=MS, transport="websocket") as vp:
        assert vp._comm_mgr.transport_type == "websocket"
        assert vp._comm_mgr.address            # _task_server serves it
    with pytest.raises(ValueError, match="transport must be"):
        VisibilityPlotter(ms=MS, transport="tab")


# --- A tab nobody can see (2026-12-02) ---------------------------------------
# The tab opens on the kernel's machine and talks to 127.0.0.1, so where no
# browser there reaches the user (JupyterHub, a Linux machine with no
# display) BokehAppContext.show stops at once: requests have no wall-clock
# timeout, so the task otherwise waited for ever.

from cubevis.utils._browser import tab_unreachable_reason, tab_unreachable_message


@pytest.mark.parametrize("env,plat,blocked", [
    ({"JUPYTERHUB_API_URL": "http://hub:8081/hub/api"}, "linux", "JupyterHub"),
    ({"JUPYTERHUB_SERVICE_PREFIX": "/user/a/", "DISPLAY": ":0"}, "linux", "JupyterHub"),
    ({"JUPYTERHUB_SERVICE_PREFIX": "/user/a/"}, "darwin", "JupyterHub"),
    ({}, "linux", "no display"),
    ({"DISPLAY": ":0"}, "linux", None),
    ({"WAYLAND_DISPLAY": "wayland-0"}, "linux", None),
    ({"BROWSER": "true"}, "linux", None),            # the override
    ({}, "darwin", None),
    ({}, "win32", None),
])
def test_tab_unreachable_reason(env, plat, blocked):
    reason = tab_unreachable_reason(environ=env, platform=plat)
    if blocked is None:
        assert reason is None
    else:
        assert blocked in reason


def test_tab_unreachable_message_points_to_the_alternatives():
    m = tab_unreachable_message("no display", app="'visplot'")
    assert m.startswith("'visplot' cannot be shown in a browser tab: no display")
    for hint in ("visplot.notebook(", "kernel_name=", "ssh -X", "BROWSER"):
        assert hint in m


def test_tab_show_refuses_where_no_browser_reaches(monkeypatch):
    for k in ("DISPLAY", "WAYLAND_DISPLAY", "BROWSER"):
        monkeypatch.delenv(k, raising=False)
    monkeypatch.setenv("JUPYTERHUB_API_URL", "http://hub:8081/hub/api")
    import webbrowser
    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda url, *a, **k: opened.append(url) or True)
    from bokeh.models import Div
    app = BokehAppContext(ui=Div(text="tab"), title="guard test")
    with pytest.raises(RuntimeError, match="JupyterHub"):
        app.show()
    assert opened == []                              # stopped before opening


def test_tab_show_refuses_when_no_browser_starts(monkeypatch):
    import webbrowser
    monkeypatch.delenv("JUPYTERHUB_API_URL", raising=False)
    monkeypatch.delenv("JUPYTERHUB_SERVICE_PREFIX", raising=False)
    monkeypatch.setenv("BROWSER", "true")
    monkeypatch.setattr(webbrowser, "open", lambda url, *a, **k: False)
    from bokeh.models import Div
    app = BokehAppContext(ui=Div(text="tab"), title="guard test")
    with pytest.raises(RuntimeError, match="no web browser could be started"):
        app.show()


def test_tab_show_opens_when_a_browser_reaches(monkeypatch):
    import webbrowser
    monkeypatch.delenv("JUPYTERHUB_API_URL", raising=False)
    monkeypatch.delenv("JUPYTERHUB_SERVICE_PREFIX", raising=False)
    monkeypatch.setenv("DISPLAY", ":0")
    opened = []
    monkeypatch.setattr(webbrowser, "open", lambda url, *a, **k: opened.append(url) or True)
    from bokeh.models import Div
    BokehAppContext(ui=Div(text="tab"), title="guard test").show()
    assert len(opened) == 1 and opened[0].startswith("file://")


def test_have_firefox_without_any_browser(monkeypatch):
    # webbrowser.get() raises where no browser can be found; the iclean GUI
    # asks have_firefox() while it is built, so a task on a machine with no
    # display failed there before show() could say why (2026-12-03).
    import webbrowser
    from cubevis.utils._browser import have_firefox
    def none():
        raise webbrowser.Error("could not locate runnable browser")
    monkeypatch.setattr(webbrowser, "get", none)
    assert have_firefox() is False
