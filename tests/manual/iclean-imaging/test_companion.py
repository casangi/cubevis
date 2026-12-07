'''iclean's companion output (notebook_state_design.md, case B, 2026-12-06):
the kernel side, its page script, and the parts shared with visplot
(``cubevis.bokeh.state._companion``).  The page itself is checked with
``devel/tools/jupyterlab_headless/examples/iclean_companion.py``.'''

import asyncio
import inspect
import shutil
import subprocess

import pytest

from cubevis.bokeh.state import _companion as C
from test_clean_controls import make_ui, close, no_browser  # noqa: F401  (fixture)


def _handler(ui):
    '''the companion's handler, on the convergence pipe (which a running
    cycle does not hold), not on the control pipe'''
    conv = ui._clean['converge']['pipe']
    hid = ui._clean_ids['companion']
    mgr = ui._comm_mgr
    owners = [k for k, hs in mgr._handlers.items() if hid in hs]
    assert len(owners) == 1
    return mgr._handlers[owners[0]][hid], owners[0], conv


def _call(h, msg):
    r = h(msg, context=None) if 'context' in inspect.signature(h).parameters else h(msg)
    return asyncio.run(r) if asyncio.iscoroutine(r) else r


def test_off_unless_turned_on(monkeypatch):
    ic, ui = make_ui('local', monkeypatch, imagename='comp-off')
    try:
        sent = []
        monkeypatch.setattr(C, 'update_companion', lambda b, k: sent.append(k))
        h, _, _ = _handler(ui)
        assert _call(h, {}) == {'status': 'ok', 'companion': False}
        _call(h, {'png': 'aGVsbG8='})
        assert sent == [] and ui._companion_png is None
    finally:
        close(ic)


def test_pictures_reach_the_companion(monkeypatch):
    ic, ui = make_ui('local', monkeypatch, imagename='comp-on')
    try:
        sent = []
        monkeypatch.setattr(C, 'update_companion', lambda b, k: sent.append((b, k)))
        ui.enable_companion()
        h, owner, conv = _handler(ui)
        assert _call(h, {})['companion'] is True
        bundle, key = ui._companion_for_show()
        assert key.startswith('iclean-') and key == ui._companion_key
        state = bundle[C.COMPANION_MIME]
        assert state['app'] == 'iclean' and state['imagename'] == 'comp-on'
        assert 'image/png' not in bundle                    # none yet
        _call(h, {'png': 'aGVsbG8='})
        (b, k), = sent
        assert k == key and b['image/png'] == 'aGVsbG8='
        assert f'cv-snap-{key}' in b['text/html'] and 'iclean of comp-on' in b['text/html']
        _call(h, {'png': 'x' * (C.COMPANION_PNG_MAX + 1)})  # too big: dropped
        assert len(sent) == 1
    finally:
        close(ic)


def test_the_page_script(monkeypatch, tmp_path):
    from cubevis.toolbox.iclean import _ui as U
    js = U._COMPANION_SCRIPT_JS
    assert C.COMPANION_PAGE_JS in js and C.CAPTURE_PNG_JS in js
    for part in ('hideCompanion();', 'capturePng([shownArea()])', 'conv_pipe.send(companion_id'):
        assert part in js
    if not shutil.which('node'):
        pytest.skip('needs node')
    f = tmp_path / 'c.js'
    f.write_text('(function(){' + js + '\n})')
    r = subprocess.run(['node', '--check', str(f)], capture_output=True, text=True)
    assert r.returncode == 0, r.stderr


def test_the_notebook_class_shows_it_outside_colab():
    import cubevis.toolbox.iclean._app as app
    src = inspect.getsource(app.InteractiveCleanNotebook.__call__)
    assert 'if not is_colab( ):' in src
    assert 'self._ui.enable_companion( )' in src
    assert 'showed.set_companion( self._ui._companion_for_show )' in src


def test_shared_parts():
    b = C.companion_bundle('k1', 'app', 'subj', {'a': 1})
    assert b[C.COMPANION_MIME] == {'a': 1} and 'image/png' not in b
    assert b['text/html'] == '<div class="cubevis-snapshot cv-snap-k1"></div>'
    b = C.companion_bundle('k1', 'app', 'a<b', {}, png='UE5H', saved='2026-12-06 10:00')
    assert 'app of a&lt;b as last seen (2026-12-06 10:00)' in b['text/html']
    assert b['text/plain'] == 'app of a<b: picture of the last view'
    assert C.png_acceptable('UE5H') and not C.png_acceptable('') and not C.png_acceptable(None)
    # visplot uses the shared copies
    import cubevis.toolbox.visplot.visibility_plotter as V
    assert V._saved_cell_outputs is C.saved_cell_outputs
    assert V._COMPANION_PAGE_JS is C.COMPANION_PAGE_JS
    assert C.CAPTURE_PNG_JS in V._PAGE_REATTACH_JS and 'capturePng(snap_areas)' in V._PAGE_REATTACH_JS


def test_stop_takes_a_last_picture(monkeypatch):
    '''Stop (2026-12-06): a second click callback on Stop calls the page
    script's last picture, in the same click as the shutdown it starts'''
    from cubevis.toolbox.iclean import _ui as U
    assert 'stop_btn.__cvFinalPicture = function ()' in U._COMPANION_SCRIPT_JS
    ic, ui = make_ui('local', monkeypatch, imagename='comp-stop')
    try:
        stop = ui._control['iteration']['stop']
        codes = [cb.code for cb in stop.js_event_callbacks.get('button_click', [])]
        assert any('cb_obj.origin.__cvFinalPicture' in c for c in codes)
        assert len(codes) >= 2                       # iclean's own, and the picture
    finally:
        close(ic)


def test_the_picture_takes_the_place_of_an_ended_gui():
    '''a page that talked to the session (hideCompanion's rule is there)
    shows the picture when the GUI is disabled; one that never did (a saved
    notebook, no kernel) hides the stale GUI as before'''
    js = C.COMPANION_PAGE_JS
    assert 'function showCompanionInstead()' in js
    assert "setTimeout(talked ? showCompanionInstead : hideStaleGui, 0);" in js
    body = js.split('function showCompanionInstead()', 1)[1].split('\n}\n', 1)[0]
    assert "if (!snap || !snap.querySelector('img')) return;" in body   # no picture: the shutter stays
    assert 'rule.remove();' in body and 'hideStaleGui();' in body


def test_the_kernel_going_away_ends_the_gui():
    '''2026-12-06: JupyterLab drops a kernel's comms as a restart begins, so
    the notebook bridge watches the kernel connection and fires
    ``cubevis-kernel-ended`` with its target; the page rules end the GUI
    (and the picture takes its place)'''
    import inspect as _inspect
    import cubevis.bokeh.transport._low_level_transport as L
    src = _inspect.getsource(L)
    assert 'watchKernel(kernel);' in src
    assert '["starting", "restarting", "autorestarting", "terminating", "dead"]' in src
    assert 'new CustomEvent("cubevis-kernel-ended"' in src
    js = C.COMPANION_PAGE_JS
    assert "window.addEventListener('cubevis-kernel-ended'" in js
    assert '!mgrIds.has(d.target_id)' in js and 'sh.disabled = true;' in js
