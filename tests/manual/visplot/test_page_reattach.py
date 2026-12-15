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
    assert _run(vp._handle_reattach({})) == {"status": "none", "companion": False}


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


# ---------------------------------------------------------------------------
# The companion output (case B): a picture of the plots, saved with the notebook
# ---------------------------------------------------------------------------

def test_companion_bundle_before_any_picture(vp):
    b = vp._companion_bundle()
    state = b[vp.COMPANION_MIME]
    assert state["app"] == "visplot" and state["key"] == vp._companion_key
    assert "image/png" not in b
    # an empty div of the class the page hides: nothing shows yet
    assert b["text/html"] == f'<div class="cubevis-snapshot cv-snap-{vp._companion_key}"></div>'


def test_a_picture_goes_to_the_companion(vp, monkeypatch):
    import IPython.display
    sent = []
    monkeypatch.setattr(IPython.display, "update_display",
                        lambda b, raw, display_id: sent.append((b, raw, display_id)))
    monkeypatch.setattr(vp, "_companion_on", True)
    monkeypatch.setattr(vp, "_companion_png", None)
    snap = dict(SNAP, png="iVBORw0KGgo=")
    assert _run(vp._handle_snapshot(snap))["status"] == "ok"
    assert "png" not in vp._page_snapshot            # the snapshot is kept without it
    assert len(sent) == 1
    b, raw, display_id = sent[0]
    assert raw and display_id == vp._companion_key
    assert b["image/png"] == "iVBORw0KGgo="
    assert f'class="cubevis-snapshot cv-snap-{vp._companion_key}"' in b["text/html"]
    assert 'src="data:image/png;base64,iVBORw0KGgo="' in b["text/html"]
    assert b[vp.COMPANION_MIME]["saved"]
    # the same picture again: no update
    _run(vp._handle_snapshot(dict(SNAP, png="iVBORw0KGgo=")))
    assert len(sent) == 1


def test_no_companion_no_update(vp, monkeypatch):
    import IPython.display
    sent = []
    monkeypatch.setattr(IPython.display, "update_display", lambda *a, **k: sent.append(1))
    monkeypatch.setattr(vp, "_companion_on", False)
    _run(vp._handle_snapshot(dict(SNAP, png="AAAA")))
    assert not sent and "png" not in vp._page_snapshot
    # nor a picture too large
    monkeypatch.setattr(vp, "_companion_on", True)
    _run(vp._handle_snapshot(dict(SNAP, png="A" * (vp._COMPANION_PNG_MAX + 4))))
    assert not sent


def test_reattach_says_whether_to_send_pictures(vp, monkeypatch):
    monkeypatch.setattr(vp, "_companion_on", True)
    vp._page_snapshot = None
    assert _run(vp._handle_reattach({}))["companion"] is True
    vp._page_snapshot = dict(SNAP)
    assert _run(vp._handle_reattach({}))["companion"] is True


def test_the_page_knows_the_companion(vp):
    args = vp._app_context.init_scripts[-1][0].args
    assert args["snap_key"] == vp._companion_key
    assert args["snap_areas"] == [vp._plot_area, vp._grid_area]


def test_showable_shows_the_companion_first(monkeypatch):
    from cubevis.bokeh.models import Showable
    import IPython.display
    shown = []
    monkeypatch.setattr(IPython.display, "display",
                        lambda b, raw=False, display_id=None: shown.append((b, raw, display_id)))
    s = Showable()
    s._display_companion()                   # none set: nothing
    assert shown == []
    s.set_companion(lambda: ({"text/plain": "x"}, "cv-1"))
    s._display_companion()
    assert shown == [({"text/plain": "x"}, True, "cv-1")]
    s.set_companion(lambda: None)
    s._display_companion()
    assert len(shown) == 1


# ---------------------------------------------------------------------------
# A notebook cell run again (case C): the saved view, checked, put back
# ---------------------------------------------------------------------------

def test_call_signature_compares_across_kernels():
    from cubevis.toolbox.visplot.visibility_plotter import _call_signature
    a = _call_signature({"self": object(), "ms": "x.ms", "gaps": (1, 2), "f": lambda: 0,
                         "d": {"k": [1.5, None]}})
    b = _call_signature({"self": object(), "ms": "x.ms", "gaps": [1, 2], "f": lambda: 1,
                         "d": {"k": [1.5, None]}})
    assert a == b and "self" not in a and a["f"] == "<function>"
    import json
    assert json.loads(json.dumps(a)) == a            # survives the notebook


def test_companion_state_holds_what_a_run_again_checks(vp):
    st = vp._companion_state()
    assert st["call"] == vp._call_args and st["call"]["ms"] == vp._ms_path
    assert st["data"]["path"] and st["data"]["antennas"] and st["data"]["spws"]
    assert "page" in st


def _saved(vp, **over):
    state = dict(vp._companion_state(), page=dict(SNAP, version=2, structure="x"), **over)
    return {"output_type": "display_data",
            "data": {vp.COMPANION_MIME: state, "image/png": "OLD="}}


def _find(vp, monkeypatch, outputs, req="r1"):
    import cubevis.toolbox.visplot.visibility_plotter as M
    monkeypatch.setattr(M, "_saved_cell_outputs", lambda: outputs)
    monkeypatch.setattr(type(vp), "_SHOWN_BY_REQUEST", {})

    class _K:
        def get_parent(self):
            return {"header": {"msg_id": req}}

    class _IP:
        kernel = _K()
    import IPython
    monkeypatch.setattr(IPython, "get_ipython", lambda: _IP())
    monkeypatch.setattr(vp, "_companion_png", None)
    return vp._find_saved_view()


def test_the_saved_view_is_found_and_its_picture_shown(vp, monkeypatch):
    page = _find(vp, monkeypatch, [{"output_type": "stream"}, _saved(vp)])
    assert page["structure"] == "x"
    assert vp._companion_png == "OLD="                # shown until a new one comes


def test_not_restored_when_the_call_or_the_ms_changed(vp, monkeypatch, caplog):
    import logging
    caplog.set_level(logging.INFO)
    call = dict(vp._call_args, theme="light")
    assert _find(vp, monkeypatch, [_saved(vp, call=call)]) is None
    assert "the call has changed" in caplog.text
    data = dict(vp._companion_state()["data"], antennas=["X"])
    assert _find(vp, monkeypatch, [_saved(vp, data=data)]) is None
    assert "the MS has changed" in caplog.text
    assert vp._companion_png is None


def test_nothing_saved_nothing_restored(vp, monkeypatch):
    assert _find(vp, monkeypatch, None) is None
    assert _find(vp, monkeypatch, [{"output_type": "stream"}]) is None


def test_the_nth_visplot_of_a_cell_gets_the_nth_saved_view(vp, monkeypatch):
    first = _saved(vp)
    second = _saved(vp)
    second["data"][vp.COMPANION_MIME]["page"] = dict(SNAP, version=2, structure="second")
    import cubevis.toolbox.visplot.visibility_plotter as M
    monkeypatch.setattr(M, "_saved_cell_outputs", lambda: [first, second])
    shown = {}
    monkeypatch.setattr(type(vp), "_SHOWN_BY_REQUEST", shown)

    class _IP:
        class kernel:
            @staticmethod
            def get_parent():
                return {"header": {"msg_id": "same-run"}}
    import IPython
    monkeypatch.setattr(IPython, "get_ipython", lambda: _IP())
    assert vp._find_saved_view()["structure"] == "x"
    assert vp._find_saved_view()["structure"] == "second"
    assert vp._find_saved_view() is None              # a third: none saved


def test_reattach_offers_the_saved_view_once(vp, monkeypatch):
    monkeypatch.setattr(vp, "_page_snapshot", None)
    monkeypatch.setattr(vp, "_saved_view", {"structure": "x"})
    r = _run(vp._handle_reattach({}))
    assert r["status"] == "restore" and r["saved"] == {"structure": "x"}
    assert _run(vp._handle_reattach({}))["status"] == "none"


def test_the_page_reports_a_mismatch(vp, caplog):
    import logging
    caplog.set_level(logging.INFO)
    assert _run(vp._handle_reattach({"restored": "structure"}))["status"] == "ok"
    assert "different visplot version" in caplog.text
