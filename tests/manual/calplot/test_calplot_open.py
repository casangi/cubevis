"""Open… between calplot and visplot (slice C1e4, 2026-12-18).

calplot's Open… (Data drawer) and visplot's Open MS… list calibration
tables and measurement sets, and open each in its own application, in a
new tab of the same group (``toolbox/window/open_tab.py``: ``OPENABLE``,
``APP_FOR_KIND``, ``WindowGroup``, ``show_in_new_tab``); a remote window's
new tab uses the same kernel, with a worker of its own application
(``RemoteObjectConnection.sibling(as_app=...)``).

1. listing     both kinds listed, here and from the source sent to a worker
2. calplot     Open…: refusals (empty, missing, a file, open already, in a
               notebook), a folder browsed, another table (this window's
               settings, not its table's), a measurement set in visplot; the
               first window's server waits for the others
3. visplot     Open MS… on a calibration table: a calplot in visplot's group
4. remote      on a kernel (``python3`` here; ``CUBEVIS_TEST_KERNEL``):
               another table, and a measurement set in visplot, each a new
               worker on the same kernel; the kernel let go with the last

The measurement set is the quick tests' tiny one (``MS=``, else made with
tests/ci/make_tiny_ms.py when xradio is there).  The page side (the row,
the list, a new tab opening) is ``calplot_browser_check.py``'s "open" step.

Run:  python -m pytest test_calplot_open.py -q
"""
from __future__ import annotations

import asyncio
import os
import shutil
import subprocess
import sys
import warnings

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, ROOT)
pytest.importorskip("xarray")
pytest.importorskip("arcae")
pytest.importorskip("bokeh")
warnings.filterwarnings("ignore")

from cubevis.toolbox.calplot.cal_plotter import CalPlotter                    # noqa: E402
from cubevis.toolbox.window import open_tab                                   # noqa: E402
from cubevis.xarray.caltab import synthetic_caltab, write_caltab              # noqa: E402

KERNEL = os.environ.get("CUBEVIS_TEST_KERNEL", "python3")


def _have_kernel() -> bool:
    try:
        from jupyter_client.kernelspec import KernelSpecManager
        return KERNEL in KernelSpecManager().find_kernel_specs()
    except Exception:
        return False


@pytest.fixture(scope="module")
def folder(tmp_path_factory):
    """A folder with two calibration tables, a measurement set, a sub-folder
    and a plain file."""
    d = tmp_path_factory.mktemp("open")
    write_caltab(synthetic_caltab("G", nant=5, seed=1), str(d / "a.G"))
    write_caltab(synthetic_caltab("B", nant=4, seed=2), str(d / "b.B"))
    (d / "sub").mkdir()
    (d / "notes.txt").write_text("x")
    ms = os.environ.get("MS", "")
    if ms and os.path.isdir(ms):
        shutil.copytree(ms, d / "c.ms")
    else:
        try:
            import xradio  # noqa: F401
        except ImportError:
            pass
        else:
            subprocess.run([sys.executable, os.path.join(ROOT, "tests", "ci", "make_tiny_ms.py"),
                            str(d / "c.ms")], check=True, capture_output=True, timeout=600)
    return d


def _ms(folder):
    p = folder / "c.ms"
    if not p.is_dir():
        pytest.skip("no measurement set (MS=, or xradio to make one)")
    return str(p)


@pytest.fixture
def no_browser(monkeypatch):
    """Pages written, no browser started; what was shown is recorded."""
    from cubevis.bokeh.models import BokehAppContext
    shown = []
    monkeypatch.setattr(BokehAppContext, "show", lambda self: shown.append(self))
    return shown


# ---------------------------------------------------------------------- #
# 1. listing                                                               #
# ---------------------------------------------------------------------- #

def test_both_kinds_listed(folder):
    ls = open_tab.list_dir(str(folder), want=open_tab.OPENABLE)
    kinds = {e[0]: e[1] for e in ls["entries"]}
    assert kinds["a.G"] == kinds["b.B"] == "caltable" and kinds["sub"] == "dir"
    assert "notes.txt" not in kinds
    if (folder / "c.ms").is_dir():
        assert kinds["c.ms"] == "msv2"
    # what a worker runs: the source alone
    ns = {}
    exec(open_tab.remote_list_code(str(folder), want=open_tab.OPENABLE), ns)
    assert ns["_result"]["entries"] == ls["entries"]
    assert open_tab.APP_FOR_KIND == {"msv2": "visplot", "msv4": "visplot", "caltable": "calplot"}


def test_moved_scripts():
    from cubevis.toolbox.visplot import visibility_plotter as V
    assert V._OPEN_MS_JS is open_tab.OPEN_JS and V._OPEN_MS_BROWSER_JS is open_tab.BROWSER_JS
    assert V._OPEN_MS_PICK_JS is open_tab.PICK_JS
    assert "caltable" in open_tab.BROWSER_JS and "caltable" in open_tab.PICK_JS


# ---------------------------------------------------------------------- #
# 2. calplot's Open…                                                       #
# ---------------------------------------------------------------------- #

def _run(coro):
    return asyncio.run(coro)


def test_refusals_and_browsing(folder, tmp_path):
    a = str(folder / "a.G")
    c = CalPlotter(a, prefs=False)
    r = _run(c._handle_open({"path": ""}))
    assert r["status"] == "error" and "Give the path" in r["message"]
    r = _run(c._handle_open({"path": str(folder / "nope.G")}))
    assert r["status"] == "error" and "no such file" in r["message"]
    r = _run(c._handle_open({"path": str(folder / "notes.txt")}))
    assert r["status"] == "error" and "not a calibration table" in r["message"]
    r = _run(c._handle_open({"path": a + "/"}))
    assert r["status"] == "error" and "already open" in r["message"]
    r = _run(c._handle_open({"path": str(folder)}))           # a folder: listed
    assert r["status"] == "browse" and any(e[0] == "b.B" for e in r["listing"]["entries"])
    r = _run(c._handle_open_list({"path": None}))             # the table's folder
    assert r["status"] == "ok" and r["listing"]["path"] == str(folder)
    r = _run(c._handle_open_list({"path": a}))                # a table: its folder
    assert r["listing"]["path"] == str(folder)
    nb = CalPlotter(a, prefs=False, owns_window=False)
    r = _run(nb._handle_open({"path": str(folder / "b.B")}))
    assert r["status"] == "error" and "notebook" in r["message"]


def test_opens_another_table_and_waits(folder, no_browser):
    c = CalPlotter(str(folder / "a.G"), prefs=False, theme="light", antenna=["A1"]
                   if "A1" in CalPlotter(str(folder / "a.G"), prefs=False).info.antennas
                   else None, badge="noise", worst_first=True, view=1)
    c._build()

    async def scenario():
        root = asyncio.ensure_future(c._task_server())
        await asyncio.sleep(0.2)
        c._theme = "dark"                                     # as the window has it now
        r = await c._handle_open({"path": str(folder / "b.B")})
        assert r["status"] == "ok" and r["message"] == "Opened b.B in a new tab", r
        group = c._window_group
        assert group.root is c and len(group.plotters) == 2
        other = group.plotters[1]
        assert isinstance(other, CalPlotter) and other._source_path == str(folder / "b.B")
        assert other._theme == "dark" and other._window_group is group and other._owns_window
        assert other.source.stat == "noise" and other.source.worst_first
        assert sorted(other.source.antennas) == list(range(len(other.info.antennas)))  # not A1
        assert other.shown is other.views[0]                  # its type's first view
        assert len(no_browser) == 1
        r2 = await c._handle_open({"path": str(folder / "b.B")})
        assert r2["status"] == "error" and "already open" in r2["message"]
        c._stop()                                             # the first tab done:
        await asyncio.sleep(0.3)
        assert not root.done()                                # it waits for the other
        other._stop()
        await asyncio.wait_for(root, 10)
        assert other._closed
    _run(scenario())


def test_opens_a_measurement_set_in_visplot(folder, no_browser):
    ms = _ms(folder)
    from cubevis.toolbox.visplot.visibility_plotter import VisibilityPlotter
    c = CalPlotter(str(folder / "a.G"), prefs=False, theme="light")
    c._build()

    async def scenario():
        root = asyncio.ensure_future(c._task_server())
        await asyncio.sleep(0.2)
        r = await c._handle_open({"path": ms})
        assert r["status"] == "ok" and r["message"] == "Opened c.ms in visplot, in a new tab", r
        other = c._window_group.plotters[1]
        assert isinstance(other, VisibilityPlotter) and other._theme == "light"
        assert other._window_group is c._window_group and other._owns_window
        r2 = await c._handle_open({"path": ms})
        assert r2["status"] == "error" and "already open" in r2["message"]
        other._stop()
        c._stop()
        await asyncio.wait_for(root, 20)
    _run(scenario())


# ---------------------------------------------------------------------- #
# 3. visplot's Open MS… on a calibration table                              #
# ---------------------------------------------------------------------- #

def test_visplot_opens_a_table_in_calplot(folder, no_browser):
    ms = _ms(folder)
    from cubevis.toolbox.visplot import VisibilityPlotter
    vp = VisibilityPlotter(ms=ms, transport="websocket", theme="light", prefs=False)

    async def scenario():
        root = asyncio.ensure_future(vp._task_server())
        await asyncio.sleep(0.2)
        ls = await vp._handle_open_ms_list({"path": None})
        assert any(e[1] == "caltable" for e in ls["listing"]["entries"])
        r = await vp._handle_open_ms({"path": str(folder / "a.G")})
        assert r["status"] == "ok" and "in calplot" in r["message"], r
        other = vp._window_group.plotters[1]
        assert isinstance(other, CalPlotter) and other._theme == "light"
        assert other._window_group is vp._window_group
        other._stop()
        vp._stop()
        await asyncio.wait_for(root, 20)
    try:
        _run(scenario())
    finally:
        vp.close()


# ---------------------------------------------------------------------- #
# 4. remote: the same kernel                                                #
# ---------------------------------------------------------------------- #

@pytest.fixture
def kernel_sees_checkout(monkeypatch):
    if not _have_kernel():
        pytest.skip(f"no Jupyter kernel {KERNEL!r}")
    old = os.environ.get("PYTHONPATH")
    monkeypatch.setenv("PYTHONPATH", ROOT + (os.pathsep + old if old else ""))


def test_remote_opens_on_the_same_kernel(folder, kernel_sees_checkout, no_browser):
    c = CalPlotter(str(folder / "a.G"), prefs=False, kernel_name=KERNEL)
    km = c.reader.connection._km
    try:
        b = c._open_calplot(str(folder / "b.B"))
        try:
            assert b.reader.connection._km is km                # no new kernel
            assert b.reader.connection._class_name == "CalplotRemoteBackend"
            assert b.info.caltype == "B" and b.kernel_name == c.kernel_name
        finally:
            b.close()
        if (folder / "c.ms").is_dir():
            v = c._open_visplot(str(folder / "c.ms"))
            try:
                conn = v._remote_context().connection
                assert conn._km is km and conn._class_name == "VisplotRemoteBackend"
                assert conn._context_config["wire_types"] == ["cubevis.toolbox.visplot._wire_types"]
                assert conn._app == "visplot" and len(v._remote_context().list_antennas()) > 0
                # data cross the wire as visplot's own types (xr.DataArray):
                # the kernel calplot connected first relays them (wire_types)
                import numpy as np
                from cubevis.toolbox.visplot import VisibilityPlotter
                from cubevis.toolbox.visplot.axes import Axis
                local = VisibilityPlotter(ms=str(folder / "c.ms"), transport="websocket",
                                          prefs=False)
                try:
                    def raster(vp):
                        g = vp._reader.query_raster(Axis.BASELINE, Axis.TIME, Axis.AMPLITUDE,
                                                    vp._selection,
                                                    polarization=vp._slots[0].raster._polarization)
                        return np.asarray(g[0], float)
                    ra, la = raster(v), raster(local)
                    assert ra.shape == la.shape and np.isfinite(ra).sum() > 0
                    assert np.allclose(ra, la, equal_nan=True)
                finally:
                    local.close()
            finally:
                v.close()
        assert not c.reader.connection._closed               # the first one still open
    finally:
        c.close()
