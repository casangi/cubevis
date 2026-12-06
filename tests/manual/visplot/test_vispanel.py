"""
test_vispanel.py
================
``vispanel``: one raster or scatter panel of visplot on its own
(``VisibilityPlotter.panel``, 2026-12-03; spin-off issue 2, item 2).

* ``panel()`` is the layers' ``entry`` (sync_layers): its arguments are a
  subset of ``__init__``'s with the same defaults, so the two cannot drift;
  it returns a ``_VisibilityPanel`` (layout "one", no flagging) and refuses
  the two-panel presets and a bad ``height``.
* The generated layers call ``VisibilityPlotter.panel`` and carry none of
  the app's arguments.
* Panel mode builds ``_build_panel_view`` (the panel's own layout and a
  status line), not ``_build_gui``; the notebook box is the panel's height.
* ``export()`` draws the view the browser last asked for
  (``_last_viewport``, recorded by ``_handle_rerender``).

MS-dependent tests take ``MS=`` (any MSv2) and skip without it.  The harness
checks are ``devel/tools/jupyterlab_headless`` (``ENTRY=vispanel``) and
``devel/tools/visplot_headless`` (``APP=panel``).
"""
from __future__ import annotations

import inspect
import os

import pytest

from cubevis.toolbox.visplot.visibility_plotter import (
    VisibilityPlotter, _VisibilityPanel, _PAIR_PRESETS, _PRESETS)

MS = os.environ.get("MS", "")
needs_ms = pytest.mark.skipif(not (MS and os.path.isdir(MS)), reason="needs MS=<an MSv2>")


# --- the entry ------------------------------------------------------------------

def _params(fn):
    return {n: p for n, p in inspect.signature(fn).parameters.items() if n not in ("self", "cls")}


def test_panel_arguments_are_visplots():
    panel, init = _params(VisibilityPlotter.panel), _params(VisibilityPlotter.__init__)
    own = {"height"}                                  # row_height, as one number
    for name, p in panel.items():
        if name in own:
            continue
        assert name in init, name
        assert p.default == init[name].default, name
        assert p.kind is inspect.Parameter.KEYWORD_ONLY, name


def test_panel_leaves_out_the_apps_arguments():
    panel = _params(VisibilityPlotter.panel)
    for name in ("layout", "pin_layout", "panels", "grid_panel", "iterate_by", "gridrows",
                 "gridcols", "column_width", "row_height", "enable_flagging",
                 "compact_toolbar", "flag_filters", "flag_preview", "flag_reach"):
        assert name not in panel, name


def test_panel_class():
    assert _VisibilityPanel._panel_mode is True
    assert VisibilityPlotter._panel_mode is False
    assert issubclass(_VisibilityPanel, VisibilityPlotter)


@pytest.mark.parametrize("preset", sorted(_PAIR_PRESETS))
def test_two_panel_presets_are_refused(preset):
    with pytest.raises(ValueError, match="shows two panels"):
        VisibilityPlotter.panel(ms="x", preset=preset)


@pytest.mark.parametrize("height", [0, -5, 2.5, "500", True])
def test_bad_height(height):
    with pytest.raises(ValueError, match="height"):
        VisibilityPlotter.panel(ms="x", height=height)


def test_panel_passes_the_panel_settings(monkeypatch):
    seen = {}
    monkeypatch.setattr(_VisibilityPanel, "__init__", lambda self, **kw: seen.update(kw))
    VisibilityPlotter.panel(ms="a.ms", kind="scatter", scatter_x="uvdist", height=300,
                            field="3c279")
    assert seen["layout"] == "one" and seen["pin_layout"] is True
    assert seen["enable_flagging"] is False
    assert seen["row_height"] == 300 and "height" not in seen
    assert (seen["kind"], seen["scatter_x"], seen["field"]) == ("scatter", "uvdist", "3c279")
    assert set(seen) - {"layout", "pin_layout", "enable_flagging", "row_height"} \
        == set(_params(VisibilityPlotter.panel)) - {"height"}


# --- the generated layers ----------------------------------------------------------

@pytest.mark.parametrize("layer", ["casatasks/vispanel.py", "casatasks/vispanel_notebook.py",
                                   "casashell/vispanel.py"])
def test_layers_call_panel(layer):
    import cubevis
    with open(os.path.join(os.path.dirname(cubevis.__file__), "private", layer)) as fh:
        src = fh.read()
    assert "_app = VisibilityPlotter.panel(" in src
    for name in ("enable_flagging", "pin_layout", "grid_panel", "flag_filters"):
        assert name not in src, name
    assert "height: int | None = None" in src


def test_vispanel_is_importable_like_visplot():
    import cubevis
    assert "vispanel" in dir(cubevis)
    from cubevis.private import apps
    assert "vispanel" in apps.__all__ and "vispanel_notebook" in apps.__all__


# --- panel mode ----------------------------------------------------------------------

def test_status_text_has_no_layout_in_panel_mode():
    src = inspect.getsource(VisibilityPlotter._status_text)
    assert 'f"<b>{fname}</b>  |  " if self._panel_mode' in src


@needs_ms
def test_panel_mode_builds_the_panel_view(monkeypatch):
    def no_gui(self):
        raise AssertionError("_build_gui ran in panel mode")
    monkeypatch.setattr(VisibilityPlotter, "_build_gui", no_gui)
    p = VisibilityPlotter.panel(ms=MS, kind="raster", height=320)
    try:
        panel = p._panel_view_panel()
        ui = p._app_context.ui
        assert list(ui.children) == [panel.layout, p._status_div]
        assert "Layout" not in p._status_div.text
        assert panel.figure.height == 320
        assert p._panel_view_height() >= 320 + 60 + 22
        assert p._layout == "one" and not p._enable_flagging
    finally:
        p.close()


@needs_ms
def test_export_draws_the_last_viewport(monkeypatch, tmp_path):
    with VisibilityPlotter.panel(ms=MS, kind="raster", headless=True) as p:
        panel = p._panel_view_panel()
        seen = []
        orig = type(panel).render_result
        monkeypatch.setattr(type(panel), "render_result",
                            lambda self, vp=None: seen.append(vp) or orig(self, vp))
        out = p.export(str(tmp_path / "full.png"))
        assert os.path.exists(out) and seen[-1] is None
        x0, x1 = panel._x_range
        y0, y1 = panel._y_range
        vp = {"x0": x0, "x1": (x0 + x1) / 2, "y0": y0, "y1": y1}
        panel._handle_rerender(dict(vp))
        assert panel._last_viewport == (vp["x0"], vp["x1"], vp["y0"], vp["y1"])
        p.export(str(tmp_path / "zoomed.png"))
        assert seen[-1] == panel._last_viewport
        panel.rerender()                              # a new full render
        assert panel._last_viewport is None


# --- the companion: a picture drawn by the kernel (step 3, 2026-12-05) ------------------

def test_panel_page_script_has_the_companion_rules():
    from cubevis.toolbox.visplot.visibility_plotter import (
        _PANEL_PAGE_JS, _COMPANION_PAGE_JS, _PAGE_REATTACH_JS)
    for js in (_PANEL_PAGE_JS, _PAGE_REATTACH_JS):
        assert _COMPANION_PAGE_JS in js
        assert js.count("function hideCompanion()") == 1 and js.count("function hideStaleGui()") == 1
    # the panel page hides the picture once the plotter answers, and snapshots nothing
    assert "ctrl.send(ids['reattach'], {}, function (r)" in _PANEL_PAGE_JS
    assert "hideCompanion();" in _PANEL_PAGE_JS.split(_COMPANION_PAGE_JS, 1)[1]
    assert "snapshot" not in _PANEL_PAGE_JS.split(_COMPANION_PAGE_JS, 1)[1]


class _FakePanel:
    def __init__(self):
        self._last_viewport = None
        self._rerenders_in_flight = 0
        self._on_rerendered = None


class _Stand:
    """Enough of a panel-mode VisibilityPlotter for the companion's timing."""
    _PANEL_COMPANION_IDLE_S = 0.05
    _panel_rerendered = VisibilityPlotter._panel_rerendered
    _refresh_panel_companion = VisibilityPlotter._refresh_panel_companion

    def __init__(self):
        self._companion_on = True
        self.panel = _FakePanel()
        self.drawn, self.updated = 0, []

    def _panel_view_panel(self):
        return self.panel

    def _panel_companion_png(self):
        self.drawn += 1
        return f"png{self.drawn}"

    def _update_companion(self, png):
        self.updated.append(png)


def test_picture_follows_the_panel_once_it_is_still():
    import asyncio

    async def go():
        s = _Stand()
        for _ in range(3):                         # a burst of re-renders
            s._panel_rerendered()
            await asyncio.sleep(0.01)
        await asyncio.sleep(0.15)
        return s
    s = asyncio.run(go())
    assert s.drawn == 1 and s.updated == ["png1"]  # drawn once, after the burst


def test_picture_waits_for_a_rerender_in_flight():
    import asyncio

    async def go():
        s = _Stand()
        s.panel._rerenders_in_flight = 1
        s._panel_rerendered()
        await asyncio.sleep(0.12)
        assert s.drawn == 0                        # postponed while one draws
        s.panel._rerenders_in_flight = 0
        await asyncio.sleep(0.12)
        return s
    s = asyncio.run(go())
    assert s.drawn == 1 and s.updated == ["png1"]


def test_no_companion_no_picture():
    import asyncio

    async def go():
        s = _Stand()
        s._companion_on = False
        s._panel_rerendered()
        await asyncio.sleep(0.1)
        return s
    assert asyncio.run(go()).drawn == 0


def test_notify_rerendered_calls_back_and_never_fails():
    from cubevis.toolbox.visplot.visibility_plot import VisibilityPlot
    seen = []

    class _P:
        _notify_rerendered = VisibilityPlot._notify_rerendered
    p = _P()
    p._on_rerendered = None
    p._notify_rerendered()                         # nothing set: nothing happens
    p._on_rerendered = lambda: seen.append(1)
    p._notify_rerendered()
    p._on_rerendered = lambda: 1 / 0
    p._notify_rerendered()                         # logged, not raised
    assert seen == [1]


def test_rerender_wrappers_count_and_notify():
    import inspect
    from cubevis.toolbox.visplot.visibility_plot import VisibilityPlot
    for fn in (VisibilityPlot._handle_rerender_async, VisibilityPlot._handle_rerender_async_unlogged):
        src = inspect.getsource(fn)
        assert "self._rerenders_in_flight += 1" in src and "self._rerenders_in_flight -= 1" in src
        assert src.index("finally:") < src.index("self._notify_rerendered()")


@needs_ms
def test_companion_for_show_draws_and_follows(monkeypatch):
    p = VisibilityPlotter.panel(ms=MS, kind="raster")
    try:
        p._companion_on = True
        bundle, key = p._companion_for_show()
        assert key == p._companion_key
        assert bundle["application/vnd.cubevis.state+json"]["app"] == "vispanel"
        assert len(bundle.get("image/png", "")) > 1000
        assert "vispanel of" in bundle["text/html"] and f"cv-snap-{key}" in bundle["text/html"]
        assert p._panel_view_panel()._on_rerendered == p._panel_rerendered
        assert p._saved_view is None or not p._panel_mode
    finally:
        p.close()


@needs_ms
def test_companion_pictures_are_not_announced(caplog, tmp_path):
    import logging
    with VisibilityPlotter.panel(ms=MS, kind="raster", headless=True) as p:
        with caplog.at_level(logging.INFO):
            caplog.clear()
            assert p._panel_companion_png()
            assert not [r for r in caplog.records if "wrote" in r.getMessage()]
            p.export(str(tmp_path / "x.png"))      # export() still says where it wrote
            assert [r for r in caplog.records if "wrote" in r.getMessage()]
