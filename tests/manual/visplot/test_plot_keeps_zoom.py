"""
test_plot_keeps_zoom.py
=======================
Issue #48: a raster zoomed in, then Plot ▶ with nothing changed, showed the
whole raster squeezed into the zoomed box -- the axes (and so flagging)
stayed zoomed while the picture looked reset to the full view.

Plot's answer for a panel whose axes did not change carries the panel's
``_image_source`` image and no extent (the browser keeps its zoom).  The
raster's pan / zoom drawing returned the viewport's image without keeping
it there, so that answer was the full-extent image of the last Plot.  The
scatter always kept it (``_push_image``).  Now the raster does too, and its
re-shade (a scaling change) draws the viewport on screen as well.

Takes ``MS=`` (any MSv2, e.g. ``python tests/ci/make_tiny_ms.py /tmp/ci.ms``).
The browser was checked live with devel/tools/visplot_headless: zoomed,
Plot pressed, the picture the same as before the press (it was the full
raster before the fix).
"""
from __future__ import annotations

import asyncio
import os

import numpy as np
import pytest

MS = os.environ.get("MS", "")
pytestmark = pytest.mark.skipif(not (MS and os.path.isdir(MS)), reason="needs MS=<an MSv2>")


@pytest.fixture(scope="module")
def plotter():
    from cubevis.toolbox.visplot import VisibilityPlotter
    vp = VisibilityPlotter(ms=MS)
    yield vp
    vp.close()


def _raster_slot(vp):
    return next(sl for sl in vp._slots if sl.kind == "raster")


def _zoom(panel):
    x0, x1 = panel._x_range
    y0, y1 = panel._y_range
    view = dict(x0=x0 + (x1 - x0) * 0.25, x1=x0 + (x1 - x0) * 0.5,
                y0=y0 + (y1 - y0) * 0.25, y1=y0 + (y1 - y0) * 0.5)
    return view, panel._handle_rerender(dict(view))


def _plot_same(vp, slot):
    panel = slot.raster
    msg = {"panels": {slot.id: {"kind": "raster", "y": panel._y_dim.name,
                                "x": panel._x_dim.name, "qty": panel._quantity.name}}}
    return asyncio.run(vp._handle_plot(msg))


def test_zoom_keeps_the_image_source_at_the_viewport(plotter):
    panel = _raster_slot(plotter).raster
    view, out = _zoom(panel)
    d = panel._image_source.data
    assert d["x"][0] == pytest.approx(view["x0"]) and d["dw"][0] == pytest.approx(view["x1"] - view["x0"])
    assert np.array_equal(d["image"][0], out["image"])


def test_plot_with_nothing_changed_answers_with_the_zoomed_picture(plotter):
    slot = _raster_slot(plotter)
    _plot_same(plotter, slot)                       # settle: axes as the panel has them
    _view, out = _zoom(slot.raster)
    resp = _plot_same(plotter, slot)
    p = resp["panels"][slot.id]
    assert p["x0"] is None                          # the browser keeps its zoom ...
    assert np.array_equal(p["image"], out["image"])   # ... and gets the picture for it


def test_reshade_draws_the_viewport(plotter):
    panel = _raster_slot(plotter).raster
    view, _out = _zoom(panel)
    panel.update_scaling()                          # a scaling change re-shades
    d = panel._image_source.data
    assert d["x"][0] == pytest.approx(view["x0"]) and d["y"][0] == pytest.approx(view["y0"])
