"""
test_notebook_cell_display.py
=============================
How visplot sits in a notebook cell (spin-off issue 2, 2026-12-02):

* its width is the cell's (``Showable(notebook_sizing='stretch_width')``):
  a fixed 1200 px was wider than JupyterLab's output (~1170 px at a 1600 px
  window) and the toolbar's right end was cut off;
* the comm bridge widget has no text: a front end without it (GitHub,
  nbviewer, a saved notebook) showed ``<...CommBridge object at 0x...>``;
* a saved notebook opened with no plotter hides the dead GUI under the
  companion's picture (``hideStaleGui`` in ``_PAGE_REATTACH_JS``, run here
  under node with a fake page).

Checked in JupyterLab with devel/tools/jupyterlab_headless.
"""
from __future__ import annotations

import inspect
import json
import re
import shutil
import subprocess
import textwrap
from types import SimpleNamespace

import pytest


# --- width ---------------------------------------------------------------------

def _attach(monkeypatch, showable, notebook):
    import bokeh.io.state
    from bokeh.document import Document
    monkeypatch.setattr(bokeh.io.state, "curstate",
                        lambda: SimpleNamespace(file=None if notebook else True, notebook=notebook))
    monkeypatch.setattr(type(showable), "_start_backend", lambda self, deregister_after=False: None)
    showable.document = Document()


def test_notebook_sizing_is_checked():
    from cubevis.bokeh.models import Showable
    with pytest.raises(ValueError, match="notebook_sizing"):
        Showable(notebook_sizing="stretch_both")


def test_fixed_in_a_notebook(monkeypatch):
    from cubevis.bokeh.models import Showable
    s = Showable(notebook_width=900, notebook_height=700)
    _attach(monkeypatch, s, notebook=True)
    assert (s.sizing_mode, s.width, s.height) == (None, 900, 700)


def test_stretch_width_in_a_notebook(monkeypatch):
    from cubevis.bokeh.models import Showable
    s = Showable(notebook_sizing="stretch_width", notebook_height=700)
    _attach(monkeypatch, s, notebook=True)
    assert (s.sizing_mode, s.width, s.height) == ("stretch_width", None, 700)


def test_a_tab_keeps_the_browser_sizing(monkeypatch):
    from cubevis.bokeh.models import Showable
    s = Showable(notebook_sizing="stretch_width")
    _attach(monkeypatch, s, notebook=False)
    assert s.sizing_mode == "stretch_both"


def test_visplot_takes_the_cells_width():
    from cubevis.toolbox.visplot.visibility_plotter import VisibilityPlotter
    src = inspect.getsource(VisibilityPlotter)
    assert re.search(r'Showable\(\s*app_context, startup, get_future,\s*notebook_sizing="stretch_width"', src)


# --- the bridge's text -----------------------------------------------------------

def test_the_bridge_has_no_text():
    from cubevis.bokeh.transport._low_level_transport import CommsTransport
    src = inspect.getsource(CommsTransport._display_bridge)
    body = src.split("class CommBridge(anywidget.AnyWidget):", 1)[1].split("self._bridge = CommBridge", 1)[0]
    assert re.search(r'def __repr__\(self\):\s*return ""', body)


# --- the dead GUI under the picture ------------------------------------------------

def _stale_js():
    from cubevis.toolbox.visplot.visibility_plotter import _PAGE_REATTACH_JS
    start = _PAGE_REATTACH_JS.index("function hideStaleGui()")
    end = _PAGE_REATTACH_JS.index("st.base = captureModels();")
    return _PAGE_REATTACH_JS[start:end]


def _page(snap: str, disabled_at: str) -> dict:
    """Run hideStaleGui's (and showCompanionInstead's) code on a fake page.  snap: 'picture', 'empty'
    (a companion with no picture yet), 'hidden' (a page that talks to a
    plotter hid it), 'none'; disabled_at: 'load', 'later', 'never', 'kernel'
    (the bridge's cubevis-kernel-ended for this page) or 'kernel-other'
    (for another CommMgr)."""
    js = textwrap.dedent("""
        const box = {style: {display: ''}};
        const gui = {closest: (sel) => sel.includes('.jp-OutputArea-child') ? box : null, style: {display: ''}};
        const SNAP = %(snap)s;
        const snapEl = SNAP === 'none' ? null : {
            querySelector: (s) => SNAP === 'empty' ? null : {},
            display: SNAP === 'hidden' ? 'none' : 'block'};
        // hideCompanion's rule: there when this page talked to the session
        // ('hidden'); removing it shows the picture (2026-12-06)
        const rule = SNAP === 'hidden' ? {remove: () => { snapEl.display = 'block'; }} : null;
        globalThis.document = {querySelector: (s) => s === '.cv-snap-k1' ? snapEl : null,
                               getElementById: (id) => id === 'cv-hide-k1' ? rule : null};
        globalThis.getComputedStyle = (el) => ({display: el.display});
        let cb = null;
        const sh = {type: 'cubevis.bokeh.models._showable.Showable', disabled: %(at_load)s,
                    properties: {disabled: {change: {connect: (f) => { cb = f; }}}}};
        const other = {type: 'Div'};
        globalThis.window = globalThis;
        globalThis.Bokeh = {index: {roots: [{model: other, el: {}}, {model: sh, el: gui}]}};
        const comm = {type: 'Comm', comm_mgr_id: 'cm1'};
        const doc = {all_roots: [other, sh], _all_models: new Map([[1, other], [2, sh], [3, comm]])};
        // the notebook bridge's word that the kernel went away (2026-12-06)
        let ended = null;
        globalThis.addEventListener = (name, f) => { if (name === 'cubevis-kernel-ended') ended = f; };
        const snap_key = 'k1';
        %(code)s
        setTimeout(() => {
            if (%(later)s) { sh.disabled = true; cb(); }
            if (%(kernel)s) {
                const wasDisabled = sh.disabled;
                ended({detail: {target_id: %(target)s, why: 'starting'}});
                if (sh.disabled && !wasDisabled) cb();   // Bokeh's change signal
            }
            setTimeout(() => { process.stdout.write(JSON.stringify({hidden: box.style.display === 'none'})); }, 20);
        }, 20);
    """) % {"snap": json.dumps(snap), "at_load": "true" if disabled_at == "load" else "false",
            "later": "true" if disabled_at == "later" else "false",
            "kernel": "true" if disabled_at.startswith("kernel") else "false",
            "target": json.dumps("other" if disabled_at == "kernel-other" else "cm1"),
            "code": _stale_js()}
    out = subprocess.run(["node", "-e", js], capture_output=True, text=True, timeout=30)
    assert out.returncode == 0, out.stderr
    return json.loads(out.stdout)


needs_node = pytest.mark.skipif(shutil.which("node") is None, reason="needs node")


@needs_node
@pytest.mark.parametrize("snap,disabled_at,hidden", [
    ("picture", "load", True),     # saved notebook, no plotter
    ("picture", "later", True),    # CommMgr gives up after a moment
    ("picture", "never", False),   # a live GUI
    ("empty", "load", False),      # no picture to stand in: keep the shutter
    ("none", "load", False),       # Colab / an older notebook: no companion
    # a page that talked to the session (hid the picture) -- 2026-12-06: when
    # the session ends under it, the picture takes the GUI's place
    ("hidden", "never", False),    # still running: the GUI stays, the picture hidden
    ("hidden", "later", True),     # ended (iclean's Stop): the picture instead
    ("hidden", "kernel", True),    # its kernel restarted or shut down: the same
    ("hidden", "kernel-other", False),  # another cell's kernel event: not this GUI
])
def test_hide_stale_gui(snap, disabled_at, hidden):
    assert _page(snap, disabled_at) == {"hidden": hidden}


# --- close() parks the page (2026-12-06) -------------------------------------------

def _parker(connected=True, headless=False, with_ids=True):
    import types
    sent = []

    class Pipe:
        async def send(self, mid, msg, cb=None):
            sent.append((mid, msg))

    class Transport:
        def is_connected(self):
            return connected

    vp = types.SimpleNamespace(
        _headless=headless, _pipe={"control": Pipe()},
        _ids={"closed": "C1"} if with_ids else {},
        _comm_mgr=types.SimpleNamespace(_transport=Transport()),
        _panel_mode=False, _panel_companion_timer=None)
    return vp, sent


@pytest.mark.parametrize("kw,want", [
    ({}, [("C1", {"reason": "closed"})]),
    ({"connected": False}, []),          # no page to tell
    ({"headless": True}, []),
    ({"with_ids": False}, []),
])
def test_close_tells_the_page(kw, want):
    import asyncio
    from cubevis.toolbox.visplot.visibility_plotter import VisibilityPlotter
    vp, sent = _parker(**kw)

    async def run():
        VisibilityPlotter._park_page(vp)
        await asyncio.sleep(0)
        t = getattr(vp, "_park_task", None)
        if t is not None:
            await t
    asyncio.run(run())
    assert sent == want


def test_close_parks_before_the_reader_closes():
    src = inspect.getsource(__import__("cubevis.toolbox.visplot.visibility_plotter",
                                       fromlist=["x"]).VisibilityPlotter.close)
    assert src.index("self._park_page()") < src.index("reader.close()")


def test_the_page_registers_the_closed_handler():
    from cubevis.bokeh.state._companion import COMPANION_PAGE_JS as js
    assert "ctrl.register(ids['closed'], function () {" in js
    assert "if (typeof flushPicture === 'function') flushPicture();" in js
    assert "const ids" not in js            # the page's own `ids` is not shadowed
    from cubevis.toolbox.visplot.visibility_plotter import _PAGE_REATTACH_JS
    assert "function flushPicture()" in _PAGE_REATTACH_JS
