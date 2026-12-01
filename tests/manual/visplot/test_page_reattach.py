"""
test_page_reattach.py
=====================
A visplot page loaded again while its plotter lives (a reloaded notebook, a
redisplay) comes back as it was (spin-off issue 1, case A, 2026-11-30).

The page sends a snapshot of itself after each exchange with the kernel
(``_handle_snapshot`` keeps it) and asks for it when it loads
(``_handle_reattach`` answers with it and the panels as drawn now, in the
shape of a Plot answer).  These tests cover the kernel side and the wiring;
the page side was checked in JupyterLab with
``devel/tools/jupyterlab_headless/examples/visplot_reattach*.py``.
"""
from __future__ import annotations

import asyncio
import warnings

import pytest

warnings.filterwarnings("ignore")


@pytest.fixture(scope="module")
def vp(tmp_path_factory):
    from cubevis.toolbox.visplot import VisibilityPlotter
    sim = pytest.importorskip("xarray_ms.testing.simulator")
    path = str(tmp_path_factory.mktemp("reattach") / "sim.ms")
    sim.MSStructureSimulator(ntime=4, nantenna=4, data_description=[(8, ["XX", "YY"])],
                             simulate_data=True).simulate_ms(path)
    p = VisibilityPlotter(ms=path)
    yield p
    p.close()


def _run(coro):
    return asyncio.new_event_loop().run_until_complete(coro)


SNAP = {"format": "cubevis.visplot.page", "version": 1,
        "models": {"x": {"value": "PHASE"}}, "sources": {}, "ranges": {},
        "globals": {}, "grid": None, "plot_btn": "success"}


def test_a_first_display_gets_nothing(vp):
    vp._page_snapshot = None
    assert _run(vp._handle_reattach({})) == {"status": "none"}


def test_only_a_page_snapshot_is_kept(vp):
    vp._page_snapshot = None
    assert _run(vp._handle_snapshot({"format": "something else"}))["status"] == "ignored"
    assert _run(vp._handle_snapshot("not a dict"))["status"] == "ignored"
    assert vp._page_snapshot is None
    assert _run(vp._handle_snapshot(dict(SNAP)))["status"] == "ok"
    assert vp._page_snapshot["models"] == SNAP["models"]


def test_reattach_answers_like_a_plot(vp):
    vp._page_snapshot = dict(SNAP)
    r = _run(vp._handle_reattach({}))
    assert r["status"] == "ok"
    assert r["snapshot"] == vp._page_snapshot
    assert "grid" not in r                       # not in the Grid layout
    for key in ("status_text", "bl_has_data", "ant_has_data", "scan_has_data"):
        assert key in r
    assert set(r["panels"]) == {s.id for s in vp._slots}
    for slot in vp._slots:
        p = r["panels"][slot.id]
        assert p["kind"] == slot.kind
        d = slot.active._image_source.data
        # the image the panel last drew, over the extent it covers
        assert p["image"] is d["image"][0]
        assert p["x0"] == pytest.approx(d["x"][0])
        assert p["x1"] == pytest.approx(d["x"][0] + d["dw"][0])
        assert p["y1"] == pytest.approx(d["y"][0] + d["dh"][0])
        for key in ("x_label", "y_label", "title", "state", "cmap", "colorbar_html"):
            assert key in p, key
        assert ("legend_html" in p) == (slot.kind == "scatter")


def test_reattach_queries_nothing(vp, monkeypatch):
    vp._page_snapshot = dict(SNAP)

    def boom(*a, **k):
        raise AssertionError("reattach must not query the data")
    # (the panels are Bokeh models: patched on their classes)
    for cls in {type(vp._slots[0].raster), type(vp._slots[0].scatter)}:
        for name in ("update_axes", "_rerender", "_do_viewport_rerender"):
            if hasattr(cls, name):
                monkeypatch.setattr(cls, name, boom)
    assert _run(vp._handle_reattach({}))["status"] == "ok"


def test_a_panel_that_drew_nothing_is_left_out(vp, monkeypatch):
    vp._page_snapshot = dict(SNAP)
    slot = vp._slots[1]
    src = slot.active._image_source
    kept = dict(src.data)
    src.data = {"image": [], "x": [], "y": [], "dw": [], "dh": []}
    try:
        r = _run(vp._handle_reattach({}))
    finally:
        src.data = kept
    assert slot.id not in r["panels"] and vp._slots[0].id in r["panels"]


def test_wiring(vp):
    ids = vp._ids
    assert {"snapshot", "reattach"} <= set(ids)
    # the init script: after every other, with doPlot's script
    ctx = vp._app_context
    scripts = [(s, d) for s, _, d in ctx.init_scripts]
    assert scripts[-1][1] == "page reattach"
    code = scripts[-1][0].code
    assert code.startswith(vp._do_plot_js)
    assert "function cvPlotResponse(resp, _quiet, _done, opts)" in code
    args = scripts[-1][0].args
    assert len(args["snap_figs"]) == 2 * len(vp._slots)
    # nothing plots while a page is put back
    assert "if (window.__cvRestoring) return;" in vp._do_plot_js
    # Plot's own answer goes through the same function
    assert "function(resp) { cvPlotResponse(resp, _quiet, _done); }" in vp._do_plot_js
