"""visplot's Calibration drawer (stage A1b, 2026-12-29).

    CALTABLES=... pytest -q -rs tests/manual/calibration/test_calibration_drawer.py

The exit test of A1b: K, B and G added in the drawer of a visplot opened
with no calibration, and Plot, draw the same as ``gaintable=[...]``; the
list saved as a Cal Library and opened with ``callib=`` draws the same
again; locally and through a kernel's worker.  Also: the recipe's changes
(``calibration_recipe.Recipe``), the drawer's messages, the column
offered for every MSv2 and refused with nothing to apply, the draft
applied only by Plot, the reproducing call, the scratch settings and Save
my defaults.  The page side is checked live by
``devel/tools/visplot_headless/examples/calibration_drawer.py``.

The recipe checks need neither CASA nor tables; the rest needs casatasks,
xarray-ms and Bokeh in this Python, and ``CALTABLES/sim``.  The kernel
test is ``CUBEVIS_TEST_KERNEL`` (default ``python3``) on this computer.
"""
from __future__ import annotations

import asyncio
import json
import os
import sys
import warnings

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, ROOT)
warnings.filterwarnings("ignore")

from cubevis.toolbox.visplot.calibration_recipe import Recipe, RecipeError   # noqa: E402

_v = os.environ.get("CALTABLES")
CALTABLES = os.path.abspath(os.path.expanduser(_v)) if _v else None
SIM = os.path.join(CALTABLES or "", "sim")
KERNEL = os.environ.get("CUBEVIS_TEST_KERNEL", "python3")
TABLES = ("sim.K", "sim.B", "sim.G")


# ---------------------------------------------------------------------- #
# The recipe                                                                #
# ---------------------------------------------------------------------- #

def test_recipe():
    r = Recipe()
    assert not r.pending and r.rows() == []
    r.add("/x/a.G")
    r.add("/x/b.B")
    with pytest.raises(RecipeError, match="already"):
        r.add("/x/a.G")
    assert r.pending and [x["name"] for x in r.rows()] == ["a.G", "b.B"]
    r.move(1, -1)
    assert [x["name"] for x in r.rows()] == ["b.B", "a.G"]
    r.move(0, -1)                                            # already first: nothing
    r.set(0, "finterp", "nearest")
    r.set(1, "spwmap", "0, 0,1")
    r.set(1, "fldmap", "nearest")
    r.set(1, "calwt", "false")
    with pytest.raises(RecipeError, match="spwmap"):
        r.set(1, "spwmap", "0,a")
    with pytest.raises(RecipeError, match="one of"):
        r.set(0, "tinterp", "cubic")
    t = r.text()
    assert "finterp='nearest'" in t and "spwmap=[0, 0, 1]" in t and "fldmap='nearest'" in t
    assert "calwt=False" in t
    row = r.rows()[1]
    assert row["spwmap"] == "0,0,1" and row["calwt"] == "false"
    assert r.take() and not r.pending and not r.take()
    r.remove(0)
    assert r.pending
    r.revert()
    assert not r.pending and len(r.rows()) == 2
    r.set_text("caltable='rel.G' field='3C286'\n", base="/data")
    assert r.rows()[0]["path"] == "/data/rel.G" and "field='3C286'" in r.rows()[0]["other"]
    with pytest.raises(RecipeError):
        r.set_text("caltable='a' nonsense=1")


# ---------------------------------------------------------------------- #
# The drawer in visplot                                                     #
# ---------------------------------------------------------------------- #

def _need():
    pytest.importorskip("casatasks")
    pytest.importorskip("xarray_ms")
    pytest.importorskip("bokeh")
    if not CALTABLES or not os.path.isdir(os.path.join(SIM, "sim.ms")):
        pytest.skip("CALTABLES/sim/sim.ms not found")


def _plotter(tmp_path, **kw):
    from cubevis.toolbox.visplot.visibility_plotter import VisibilityPlotter
    prefs = {"calibration": {"scratch_dir": str(tmp_path / "scratch")}}
    vp = VisibilityPlotter(ms=os.path.join(SIM, "sim.ms"), prefs=prefs, layout="side", **kw)
    vp._build_layout()
    return vp


def _plot(vp, col):
    from cubevis.toolbox.visplot.onthefly_reader import ON_THE_FLY
    W = vp._panel_axis_widgets
    msg = {"field": "", "correlation": "RR,LL", "reload": False,
           "datacolumn": ON_THE_FLY if col == "otf" else col,
           "spw_ids": [s.spw_id for s in vp._meta.spws],
           "antenna_names": [], "baselines": [], "both_ends_antennas": 0,
           "panels": {"A": {"kind": "raster", "y": "BASELINE", "x": "TIME", "qty": "PHASE"},
                      "B": {"kind": "scatter", "x": W["B"]["scatter"]["x_sel"].value,
                            "y": W["B"]["scatter"]["y_sel"].value,
                            "colorize": [None, None]}}}
    resp = asyncio.run(vp._handle_plot_timed(msg))
    return resp, np.asarray(vp._slots[0].raster._agg, float)


def _op(vp, **msg):
    return asyncio.run(vp._handle_calib(msg))


def test_the_drawer(tmp_path):
    _need()
    from cubevis.toolbox.visplot.onthefly_reader import ON_THE_FLY
    vp = _plotter(tmp_path)
    try:
        d = vp._calib_drawer
        assert d is not None and "calib" in vp._drawers
        assert ON_THE_FLY in vp._col_select.options                 # with no calibration given
        resp, _ = _plot(vp, "otf")                                  # nothing to apply: said
        assert resp["status"] == "error" and "Calibration drawer" in resp["notify_text"]
        r = _op(vp, op="add", path=os.path.join(SIM, "sim.G"))
        assert r["count"] == 1 and r["pending"] and "Added sim.G" in r["message"]
        assert "\u2713" in r["html"] and ">G<" in r["html"].replace("G Jones", "G")
        r = _op(vp, op="add", path=os.path.join(SIM, "nothing.G"))
        assert r["ok"] is False and r["count"] == 1
        r = _op(vp, op="browse", path=SIM)
        assert any(e[1] == "caltable" and e[0] == "sim.K" for e in r["listing"]["entries"])
        r = _op(vp, op="add", path=SIM)                             # a folder: listed instead
        assert r["listing"]["kind"] == "dir"
        r = _op(vp, op="set", i=0, key="spwmap", value="0,9")       # the check sees it
        assert "spwmap names window" in r["html"]
        r = _op(vp, op="set", i=0, key="spwmap", value="")
        r = _op(vp, op="calplot", i=0)                             # not a window of its own here
        assert r["ok"] is False
        r = _op(vp, op="frobnicate")
        assert r["ok"] is False and "unknown" in r["message"]
        # the draft is applied by Plot only
        assert vp._recipe.applied.to_text() == ""
        resp, x = _plot(vp, "otf")
        assert resp["status"] != "error" and resp["calib"]["pending"] is False
        assert "1 table applied" in resp["calib"]["status"]
        assert "calibrated" in resp["calib"]["scratch"]["text"]
        assert "callib=" in vp.reproducing_call()
        # the scratch settings: applied at once, saved by Save my defaults
        r = _op(vp, op="scratch", limit_gb=0.5)
        assert vp._reader.limit_bytes == int(0.5e9) and r["scratch"]["limit_gb"] == 0.5
        r = _op(vp, op="scratch", limit_gb=0)
        assert r["ok"] is False
        vp.save_prefs(str(tmp_path / "p.json"))
        assert json.loads((tmp_path / "p.json").read_text())["calibration"]["scratch_gb"] == 0.5
        r = _op(vp, op="clear_scratch")
        assert vp._reader.status()["scratch"] == 0
    finally:
        vp.close()


def test_drawer_equals_arguments_and_callib(tmp_path):
    """The exit test: the drawer's K, B, G == gaintable=[...] == callib=."""
    _need()
    paths = [os.path.join(SIM, t) for t in TABLES]
    a = _plotter(tmp_path)
    try:
        for p in paths:
            _op(a, op="add", path=p)
        _, x = _plot(a, "otf")
        _, raw = _plot(a, "DATA")
        r = _op(a, op="save", path=str(tmp_path / "k_b_g.callib"))
        assert r["ok"] is not False
    finally:
        a.close()
    assert not np.allclose(x, raw, equal_nan=True)                  # it did calibrate
    assert np.nanstd(x) < 5 < np.nanstd(raw)                        # phases near 0 after
    for kw in ({"gaintable": paths}, {"callib": str(tmp_path / "k_b_g.callib")}):
        b = _plotter(tmp_path, datacolumn="onthefly", **kw)
        try:
            assert len(b._recipe.rows()) == 3 and not b._recipe.pending
            _, y = _plot(b, "otf")
            assert np.allclose(x, y, equal_nan=True), kw
        finally:
            b.close()


def test_through_a_kernel(tmp_path):
    """The same through a kernel's worker: the drawer's checks, listing,
    Cal Library files and scratch data are on the kernel's computer."""
    _need()
    pytest.importorskip("jupyter_client")
    from jupyter_client.kernelspec import KernelSpecManager
    if KERNEL not in KernelSpecManager().find_kernel_specs():
        pytest.skip(f"no Jupyter kernel {KERNEL!r}")
    old = os.environ.get("PYTHONPATH")
    os.environ["PYTHONPATH"] = ROOT + (os.pathsep + old if old else "")
    paths = [os.path.join(SIM, t) for t in TABLES]
    try:
        local = _plotter(tmp_path, gaintable=paths, datacolumn="onthefly")
        try:
            _, x = _plot(local, "otf")
        finally:
            local.close()
        vp = _plotter(tmp_path, kernel_name=KERNEL, backend="remote")
        try:
            assert vp._calib_drawer is not None
            for p in paths:
                r = _op(vp, op="add", path=p)
                assert r["ok"] is not False and "\u2713" in r["html"]
            r = _op(vp, op="save", path=str(tmp_path / "remote.callib"))
            assert os.path.isfile(tmp_path / "remote.callib")      # the same computer here
            _, y = _plot(vp, "otf")
            assert np.allclose(x, y, equal_nan=True)
            r = _op(vp, op="status")
            assert r["scratch"]["text"] and "3 tables applied" in r["status"]
            # the calibration is the worker object's, for a worker made again
            assert "calibration" in vp._remote_context().connection._kwargs
        finally:
            vp.close()
    finally:
        if old is None:
            os.environ.pop("PYTHONPATH", None)
        else:
            os.environ["PYTHONPATH"] = old


def test_rows_fit_a_narrow_drawer():
    """The table cards in narrow lines (2026-12-31, the 3C391 walk-
    through: names, the type and four columns of settings ran past the
    260 px drawer): the name alone on its line, cut short with its path
    as the tooltip; type, check and buttons on the next; one setting per
    line; and the Div's inline-block wrapper made block."""
    import re
    from cubevis.toolbox.visplot import calibration_drawer as cd
    rows = [dict(index=0, name="3c391_ctm_mosaic_10s_spw0.fluxscale1",
                 path="/tmp/3c391/3c391_ctm_mosaic_10s_spw0.fluxscale1",
                 tinterp="nearest", finterp="", fldmap="J1331+3030", spwmap="",
                 calwt="F", other="")]
    html = cd.rows_html("u", rows, [dict(type="B Jones", problems=[])])
    head = re.search(r"<div class='head'>(.*?)</div>", html).group(1)
    assert "button" not in head and "fluxscale1" in head
    assert "title='/tmp/3c391/3c391_ctm_mosaic_10s_spw0.fluxscale1'" in head
    tools = re.search(r"<div class='tools'>(.*?)</div>", html).group(1)
    assert "B Jones" in tools and tools.count("<button") == 4
    labels = re.findall(r"<div class='set'>(.*?)</div>", html)[0]
    assert re.findall(r"<span title='[^']*'>(\w+)</span>", labels) == [
        "time", "freq", "field", "spwmap", "calwt"]
    assert "grid-template-columns: auto minmax(0, 1fr);" in cd._CSS
    assert "div.bk-clearfix { display: block !important; }" in cd._CSS
