"""
test_open_ms.py
===============
Issue #49 (2026-12-09): "Open MS..." opens another measurement set in a new
plotter, shown in a new tab; both stay open.

1. Arguments  what the new plotter is given (the first one's arguments
              without its data and selection), the folder listing of the
              browser (here and as the source a remote worker runs), the
              messages the page shows
2. Offered    only where the plotter owns its tab (transport='websocket',
              the visplot task); not in a notebook cell, vispanel or a
              headless export
3. Handler    a bad path and an MS already open are refused with a message;
              a good one builds a plotter (same preferences), shows it and
              serves it on the same loop
4. Lifecycle  the first plotter's task server returns only when every tab
              is done; a tab opened later closes its data with its tab
5. Remote     RemoteObjectConnection.sibling: a second worker on the same
              kernel; the kernel goes with the last close (no kernel here:
              the connection's parts are stand-ins)

MS-dependent tests take ``MS=`` (any MSv2, e.g. the quick tests' tiny one:
``python tests/ci/make_tiny_ms.py /tmp/ci.ms``) and skip without it; the
second MS is a copy of it.  The browser side was checked live with
devel/tools/visplot_headless (button, path row, bad path, same MS, second
tab served, Plot in both, the first tab closed while the second works, the
server ending with the last tab), locally and with kernel_name= a kernel on
this computer.
"""
from __future__ import annotations

import asyncio
import os
import shutil

import pytest

MS = os.environ.get("MS", "")
needs_ms = pytest.mark.skipif(not (MS and os.path.isdir(MS)), reason="needs MS=<an MSv2>")


# --------------------------------------------------------------------------
# 1. Arguments
# --------------------------------------------------------------------------

class TestArguments:

    def test_sibling_arguments_drop_the_data(self):
        from cubevis.toolbox.visplot.open_ms import sibling_arguments
        given = dict(ms="/a.ms", vis=None, ps=None, field="3c279", spw="0",
                     antenna="DA41", scan="5", timerange="", uvrange="",
                     correlation="XX", time_range=(1, 2), freq_range=None,
                     uvdist_range=None, raster_corr="XX", datacolumn="corrected",
                     plotfile=None, headless=False,
                     theme="light", layout="over", prefs="/p.json", kernel_name="k",
                     transport="websocket", flag_reason="rfi")
        kw = sibling_arguments(given, "/b.ms")
        assert kw["vis"] == "/b.ms"
        for gone in ("ms", "ps", "field", "spw", "antenna", "scan", "correlation",
                     "time_range", "raster_corr", "datacolumn", "plotfile", "headless"):
            assert gone not in kw, gone
        for kept in ("theme", "layout", "prefs", "kernel_name", "transport", "flag_reason"):
            assert kw[kept] == given[kept], kept

    def test_list_dir(self, tmp_path):
        from cubevis.toolbox.visplot.open_ms import list_dir
        (tmp_path / "b_folder").mkdir()
        (tmp_path / ".hidden").mkdir()
        (tmp_path / "plain.txt").write_text("x")
        ps = tmp_path / "z.ps.zarr"
        ps.mkdir()
        (ps / "zarr.json").write_text("{}")
        ls = list_dir(str(tmp_path))
        assert ls["kind"] == "dir" and ls["path"] == str(tmp_path)
        assert ls["parent"] == str(tmp_path.parent)
        # measurement sets first, then folders; no hidden, no files
        assert [e[:2] for e in ls["entries"]] == [["z.ps.zarr", "msv4"], ["b_folder", "dir"]]
        assert ls["entries"][0][2] == str(ps)
        assert list_dir(str(tmp_path / "nope"))["kind"] == "missing"
        assert list_dir(str(tmp_path / "plain.txt"))["kind"] == "file"
        assert list_dir(str(ps))["kind"] == "msv4" and list_dir(str(ps))["entries"] == []
        assert list_dir("/")["parent"] is None
        many = list_dir(str(tmp_path), limit=1)
        assert many["truncated"] and len(many["entries"]) == 1

    def test_list_dir_runs_from_its_source(self, tmp_path):
        """What a remote worker runs: the function's source, alone."""
        from cubevis.toolbox.visplot.open_ms import remote_list_code
        (tmp_path / "f").mkdir()
        ns = {}
        exec(remote_list_code(str(tmp_path)), ns)
        assert ns["_result"]["entries"] == [["f", "dir", str(tmp_path / "f")]]

    def test_normalize_and_same_data(self, tmp_path):
        from cubevis.toolbox.visplot.open_ms import normalize_path, same_data
        d = tmp_path / "x.ms"
        d.mkdir()
        assert normalize_path(f" {d}/ ") == str(d)
        assert same_data(str(d), str(d) + "/")
        assert not same_data(str(d), str(tmp_path))
        assert same_data("/remote/only.ms", "/remote/only.ms/")
        assert not same_data(None, str(d))

    def test_error_text(self):
        from cubevis.toolbox.visplot.open_ms import error_text
        exc = RuntimeError("remote call to \"create_object('VisplotRemoteBackend')\" failed: "
                           "vis='/x.ms': no such file or directory\n--- remote traceback ---\n"
                           "Traceback (most recent call last): ...")
        assert error_text(exc, "/x.ms") == "'/x.ms': no such file or directory"
        assert error_text(KeyError(), "/x.ms") == "KeyError"


# --------------------------------------------------------------------------
# 2-4. The plotter
# --------------------------------------------------------------------------

@pytest.fixture(scope="module")
def second_ms(tmp_path_factory):
    if not (MS and os.path.isdir(MS)):
        pytest.skip("needs MS=<an MSv2>")
    dst = tmp_path_factory.mktemp("open_ms") / "second.ms"
    shutil.copytree(MS, dst)
    return str(dst)


def _make(**kw):
    from cubevis.toolbox.visplot import VisibilityPlotter
    return VisibilityPlotter(ms=MS, **kw)


@needs_ms
class TestOffered:

    def test_task_plotter_has_the_button(self):
        vp = _make(transport="websocket")
        try:
            assert vp._owns_window
            assert vp._open_ms_btn is not None and vp._open_ms_row is not None
            assert vp._open_ms_row.visible is False
            assert "open_ms" in vp._ids
        finally:
            vp.close()

    def test_notebook_plotter_has_none(self):
        vp = _make(transport="auto")
        try:
            assert not vp._owns_window
            assert vp._open_ms_btn is None
            r = asyncio.run(vp._handle_open_ms({"path": MS}))
            assert r["status"] == "error" and "notebook" in r["message"]
        finally:
            vp.close()

    def test_vispanel_and_headless_have_none(self):
        from cubevis.toolbox.visplot import VisibilityPlotter
        vp = VisibilityPlotter.panel(ms=MS, transport="websocket")
        try:
            assert not vp._owns_window
        finally:
            vp.close()
        vp = _make(transport="websocket", headless=True)
        try:
            assert not vp._owns_window
        finally:
            vp.close()


@needs_ms
class TestHandler:

    def _run(self, coro):
        return asyncio.run(coro)

    def test_refusals(self):
        vp = _make(transport="websocket")
        try:
            r = self._run(vp._handle_open_ms({"path": ""}))
            assert r["status"] == "error" and "Give the path" in r["message"]
            r = self._run(vp._handle_open_ms({"path": "/no/such.ms"}))
            assert r["status"] == "error" and "no such file" in r["message"]
            r = self._run(vp._handle_open_ms({"path": MS + "/"}))
            assert r["status"] == "error" and "already open" in r["message"]
            # a folder is listed instead (the browser)
            r = self._run(vp._handle_open_ms({"path": os.path.dirname(os.path.abspath(MS))}))
            assert r["status"] == "browse"
            assert any(e[2] == os.path.abspath(MS) and e[1] == "msv2"
                       for e in r["listing"]["entries"])
        finally:
            vp.close()

    def test_browser_listing(self):
        vp = _make(transport="websocket")
        try:
            # null: the folder holding this plotter's data
            r = self._run(vp._handle_open_ms_list({"path": None}))
            assert r["status"] == "ok"
            assert r["listing"]["path"] == os.path.dirname(os.path.abspath(MS))
            # an MS given: the folder it is in
            r2 = self._run(vp._handle_open_ms_list({"path": MS}))
            assert r2["listing"]["path"] == r["listing"]["path"]
        finally:
            vp.close()

    def test_opens_serves_and_waits(self, second_ms, monkeypatch):
        """A good path: a plotter with the same preferences, shown (the page
        written; the browser not started here) and served on this loop; the
        first plotter's server waits for it, and it closes with its tab."""
        from cubevis.bokeh.models import BokehAppContext
        shown = []
        monkeypatch.setattr(BokehAppContext, "show", lambda self: shown.append(self))
        vp = _make(transport="websocket", theme="light", layout="over", field="")

        async def scenario():
            root = asyncio.ensure_future(vp._task_server())
            await asyncio.sleep(0.2)
            r = await vp._handle_open_ms({"path": second_ms})
            assert r["status"] == "ok", r
            group = vp._window_group
            assert group is not None and group.root is vp and len(group.plotters) == 2
            other = group.plotters[1]
            assert other._source_path == second_ms
            assert other._theme == "light" and other._layout == "over"
            assert other._window_group is group and other._owns_window
            assert len(shown) == 1
            # the same MS again, now open in the second tab: refused
            r2 = await vp._handle_open_ms({"path": second_ms})
            assert r2["status"] == "error" and "already open" in r2["message"]
            # the first tab done: its server waits for the second
            vp._stop()
            await asyncio.sleep(0.3)
            assert not root.done()
            other._stop()
            await asyncio.wait_for(root, 10)
            assert other._closed
        try:
            asyncio.run(scenario())
        finally:
            vp.close()

    def test_a_failure_says_so(self, second_ms, monkeypatch):
        vp = _make(transport="websocket")

        def boom(path):
            raise RuntimeError(f"vis={path!r}: the worker could not open it")
        monkeypatch.setattr(vp, "_open_sibling", boom)
        try:
            r = asyncio.run(vp._handle_open_ms({"path": second_ms}))
            assert r["status"] == "error"
            assert r["message"] == f"Could not open {second_ms}: {second_ms!r}: the worker could not open it"
            assert len(vp._window_group.plotters) == 1
        finally:
            vp.close()


@needs_ms
def test_second_page_has_only_its_own_load_scripts(second_ms, monkeypatch):
    """Each plotter's load-time scripts are init scripts of its own app
    context (2026-12-11; before, DocumentReady callbacks on curdoc(),
    which the page saved for a tab never carried), so a second page does
    not run the first one's (with the first one's pipes)."""
    from bokeh.io import curdoc
    from cubevis.toolbox.visplot import visibility_plotter as V
    a = _make(transport="websocket", theme="light")
    try:
        def load(vp):
            return [s for s, _id, d in (vp._app_context.init_scripts or [])
                    if d == "visplot: on page load"]
        mine_a = load(a)
        assert mine_a
        b = V.VisibilityPlotter(ms=second_ms, transport="websocket", theme="light")
        try:
            assert b._app_context is not a._app_context
            assert load(b)
            assert not any(s is x for s in load(b) for x in mine_a)
            cbs = curdoc().callbacks.js_event_callbacks.get("document_ready", [])
            assert not cbs
        finally:
            b.close()
    finally:
        a.close()


# --------------------------------------------------------------------------
# 5. Remote: one kernel, a worker each
# --------------------------------------------------------------------------

class _Ctx:
    def __init__(self, n):
        self.n, self.shut = n, False

    async def shutdown(self, timeout=10):
        self.shut = True


class _Link:
    def __init__(self):
        self.made, self.closed = 0, False

    async def create_context(self, config=None, timeout=None):
        self.made += 1
        return _Ctx(self.made)

    async def close(self):
        self.closed = True


class _Km:
    def __init__(self):
        self.down = False

    async def shutdown_kernel(self):
        self.down = True


class _Bridge:
    def __init__(self):
        self.stopped = False

    def run(self, coro, timeout=None):
        return asyncio.run(coro)

    def stop(self):
        self.stopped = True


def _conn():
    from cubevis.remote import RemoteObjectConnection
    c = object.__new__(RemoteObjectConnection)
    c.__dict__.update(_app="visplot", _kernel_name="k", _kwargs={"path": "/a.ms"}, _data="/a.ms",
                      _closed=False, _bridge=_Bridge(), _link=_Link(), _km=_Km(),
                      _context_config={}, _ctx=_Ctx(0), _handle="h0", _session_id=None,
                      _listeners=[], _worker_dead=False, call_stats={})
    return c


def test_sibling_shares_the_kernel(monkeypatch):
    from cubevis.remote import RemoteObjectConnection
    a = _conn()

    async def acreate(self):
        return "h-" + self._kwargs["path"]
    monkeypatch.setattr(RemoteObjectConnection, "_acreate_object", acreate)
    b = a.sibling({"path": "/b.ms"}, data="/b.ms")
    assert b._km is a._km and b._link is a._link and b._bridge is a._bridge
    assert b._ctx is not a._ctx and b._handle == "h-/b.ms" and b._data == "/b.ms"
    assert a._link.made == 1
    # the first closes: only its worker goes
    a.close()
    assert a._ctx.shut and not a._km.down and not a._link.closed
    # the last closes: the kernel goes
    b.close()
    assert a._km.down and a._link.closed and a._bridge.stopped


def test_sibling_of_a_closed_connection_is_refused():
    a = _conn()
    a._closed = True
    with pytest.raises(RuntimeError, match="closed"):
        a.sibling({"path": "/b.ms"})


def test_sibling_as_another_application(monkeypatch):
    """calplot C1e4: a sibling may be another application's object on the
    same kernel -- its class, register function, wire types and call
    settings (``as_app``); the first keeps its own."""
    from cubevis.remote import RemoteObjectConnection
    a = _conn()
    a._class_name = "VisplotRemoteBackend"
    a._context_config = {"register_function": "visplot:register", "wire_types": ["vw"]}
    a._data_methods = frozenset({"query_raster"})
    configs = []

    async def create_context(config=None, timeout=None):
        configs.append(config)
        return _Ctx(9)
    monkeypatch.setattr(a._link, "create_context", create_context)

    async def acreate(self):
        return f"{self._class_name}:{self._kwargs['path']}"
    monkeypatch.setattr(RemoteObjectConnection, "_acreate_object", acreate)
    b = a.sibling({"path": "/t.G"}, data="/t.G",
                  as_app=dict(class_name="CalplotRemoteBackend",
                              register_function="calplot:register", wire_types=[],
                              app="calplot", data_methods={"read"}, call_timeout=30.0))
    assert b._handle == "CalplotRemoteBackend:/t.G" and b._app == "calplot"
    assert configs == [{"register_function": "calplot:register", "wire_types": []}]
    assert b._data_methods == frozenset({"read"}) and b._call_timeout == 30.0
    assert b._km is a._km
    # the first one's are unchanged
    assert a._class_name == "VisplotRemoteBackend" and a._app == "visplot"
    assert a._context_config == {"register_function": "visplot:register", "wire_types": ["vw"]}
    assert a._data_methods == frozenset({"query_raster"})
    with pytest.raises(TypeError, match="no setting colour"):
        a.sibling({"path": "/u.G"}, as_app={"colour": 1})
