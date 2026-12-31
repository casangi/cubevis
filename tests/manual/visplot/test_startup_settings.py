"""Settings that must reach a panel before its first draw (2026-12-14).

A panel of the kind on screen renders and builds its figure inside its
constructor.  The plotter used to set ``_time_labels`` and
``_title_context_fn`` on the panels after constructing them, so:

* a saved ``time_labels="elapsed"`` default (or the argument) came up
  with the Time labels switch on Elapsed but the plots in UTC: the state
  source, the axis label and the tick spacing (base 60) were all made
  for UTC, and nothing made them again until the switch was clicked;
* a selection narrowed to one field, SPW, antenna or baseline at startup
  drew titles without it (the "  --  SPW 1" a later Plot adds).

Both are now constructor arguments of ``VisibilityPlot``.  These tests
build a browser (non-headless) plotter, which never needs a browser to
construct, and look at the Bokeh models as they would be sent.
"""

from __future__ import annotations

import logging
import os
import sys
import warnings

import pytest

warnings.filterwarnings("ignore")
ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
pytest.importorskip("xradio")
pytest.importorskip("arcae")


@pytest.fixture(scope="module")
def ms(tmp_path_factory):
    sys.path.insert(0, os.path.join(ROOT, "tests", "ci"))
    import make_tiny_ms
    return make_tiny_ms.make(str(tmp_path_factory.mktemp("startup") / "tiny.ms"))


def _plotter(ms, **kw):
    from cubevis.toolbox.visplot.visibility_plotter import VisibilityPlotter
    logging.disable(logging.INFO)
    try:
        return VisibilityPlotter(ms=ms, **kw)
    finally:
        logging.disable(logging.NOTSET)


def _time_axes(panel):
    """``(axis, is_time)`` for each of the panel's drawn axes."""
    st = panel._state_source.data
    return ([(a, bool(st["x_is_time"][0])) for a in panel._fig.xaxis]
            + [(a, bool(st["y_is_time"][0])) for a in panel._fig.yaxis])


def _check_panels(vp, mode):
    """Every panel's state, and each drawn time axis's label and ticker,
    agree with *mode*; at least one time axis is checked."""
    checked = 0
    for p in vp._all_panels:
        assert p._time_labels == mode
        assert p._state_source.data["time_labels"] == [mode], type(p).__name__
        # A panel not drawn yet (the other kind of each slot) has a
        # placeholder extent, so no date in its label: its figure is
        # brought up to date when it is first drawn.
        if p._fig is None or p._defer_initial_render:
            continue
        for axis, is_time in _time_axes(p):
            if not is_time:
                continue
            checked += 1
            if mode == "utc":
                assert "[UTC," in axis.axis_label
                assert axis.ticker.base == 60
            else:
                assert "[elapsed from" in axis.axis_label
                assert axis.ticker.base == 10
    assert checked, "no time axis drawn: the test checks nothing"


# The default preset draws Time on Panel A's raster (Time x Frequency).

def test_default_is_utc(ms):
    vp = _plotter(ms, prefs=False)
    try:
        _check_panels(vp, "utc")
    finally:
        vp.close()


def test_elapsed_argument_reaches_the_first_draw(ms):
    vp = _plotter(ms, prefs=False, time_labels="elapsed")
    try:
        assert vp._time_labels_rbg.active == 1
        _check_panels(vp, "elapsed")
    finally:
        vp.close()


def test_saved_elapsed_default_reaches_the_first_draw(ms):
    """The tester's report: "Save my defaults..." with Elapsed, restart."""
    vp = _plotter(ms, prefs={"panel": {"time_labels": "elapsed"}})
    try:
        assert vp._time_labels_rbg.active == 1      # the switch, as before
        _check_panels(vp, "elapsed")                 # and now the plots
    finally:
        vp.close()


def test_grid_panel_and_clones_take_time_labels(ms):
    vp = _plotter(ms, prefs=False, time_labels="elapsed")
    try:
        for p in (vp._grid_slot.raster, vp._grid_slot.scatter):
            assert p._time_labels == "elapsed"
    finally:
        vp.close()


def test_narrowed_selection_is_in_the_first_titles(ms):
    """The tiny MS has two SPWs: spw="0" narrows to one of them."""
    vp = _plotter(ms, prefs=False, spw="0")
    try:
        ctx = vp._title_context()
        assert ctx.startswith("SPW ")
        for slot in vp._slots:
            assert slot.active._fig.title.text.endswith(ctx), slot.id
        # A grid cell is labelled by its own value, not the selection's.
        assert vp._grid_slot.raster._title_context_fn is None
    finally:
        vp.close()


def test_time_labels_constructor_argument_is_checked(ms):
    from cubevis.toolbox.visplot.visibility_raster import VisibilityRaster
    vp = _plotter(ms, prefs=False, headless=True)
    try:
        with pytest.raises(ValueError, match="time_labels"):
            VisibilityRaster(backend=vp._reader, selection=vp._selection,
                             y_dim=vp._slots[0].raster._y_dim,
                             x_dim=vp._slots[0].raster._x_dim,
                             quantity=vp._slots[0].raster._quantity,
                             headless=True, defer_initial_render=True,
                             time_labels="local")
    finally:
        vp.close()
