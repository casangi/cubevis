'''iclean's preferences (2026-12-06): the "iclean" group of visplot's
preference file -- the image colormap and channel vs mask statistics --
applied when the GUI is built, and "Save my defaults..." in the Colormap
tab.  The page is checked with
``devel/tools/jupyterlab_headless/examples/iclean_prefs.py``.'''

import inspect
import json
import shutil
import subprocess

import pytest

from cubevis.toolbox.visplot import prefs as P
from test_clean_controls import make_ui, close, no_browser  # noqa: F401  (fixture)


@pytest.fixture
def user_file(tmp_path, monkeypatch):
    '''the user preference file, in a temporary XDG_CONFIG_HOME'''
    monkeypatch.setenv('XDG_CONFIG_HOME', str(tmp_path / 'xdg'))
    monkeypatch.delenv('CUBEVIS_PREFS', raising=False)
    path = tmp_path / 'xdg' / 'cubevis' / 'prefs.json'
    path.parent.mkdir(parents=True)
    return path


def test_the_group():
    assert 'iclean' in P.GROUPS
    assert P.builtin_defaults()['iclean'] == {'palette': None, 'statistics': 'channel'}
    r = P.load_prefs({'iclean': {'palette': 'Viridis', 'statistics': 'mask'}}, user_path='/nonexistent')
    assert r.get('iclean', 'palette') == 'Viridis' and r.get('iclean', 'statistics') == 'mask'
    r = P.load_prefs({'iclean': {'palette': 'NoSuchMap', 'statistics': 'region'}}, user_path='/nonexistent')
    assert r.get('iclean', 'palette') is None and r.get('iclean', 'statistics') == 'channel'
    assert len(r.problems) == 2                        # reported and ignored, never raised
    # not a VisibilityPlotter argument
    assert not [a for g, k, a in P.ARGUMENT_KEYS if g == 'iclean']


def test_a_visplot_save_keeps_the_iclean_group(tmp_path):
    f = tmp_path / 'p.json'
    P.save_prefs(f, {'iclean': {'palette': 'Viridis'}}, groups=('iclean',))
    P.save_prefs(f, {'panel': {'time_gaps': 'closed'}}, groups=('panel',))
    data = json.loads(f.read_text())
    assert data['iclean'] == {'palette': 'Viridis'} and data['panel'] == {'time_gaps': 'closed'}


def test_preferences_are_applied_when_built(user_file, monkeypatch):
    user_file.write_text(json.dumps({'iclean': {'palette': 'Viridis', 'statistics': 'mask'}}))
    ic, ui = make_ui('local', monkeypatch, imagename='prefs-on')
    try:
        for imid, d in ui._clean_targets.items():
            cube = d['gui']['cube']
            assert cube._initial_palette == 'Viridis'
            assert cube._palette.label == 'Viridis'
            assert cube._chan_image.glyph.color_mapper.palette[0] == \
                   __import__('bokeh.palettes', fromlist=['x']).Viridis256[0]
            if cube._statistics_mask is not None:       # there is a mask
                assert cube._statistics_use_mask is True
                assert cube._statistics_mask.label == 'Mask Statistics'
    finally:
        close(ic)


def test_the_defaults_without_a_file(user_file, monkeypatch):
    ic, ui = make_ui('local', monkeypatch, imagename='prefs-off')
    try:
        cube = next(iter(ui._clean_targets.values()))['gui']['cube']
        assert cube._palette.label == 'Plasma' and cube._statistics_use_mask is False
        if cube._statistics_mask is not None:
            assert cube._statistics_mask.label == 'Channel Statistics'
    finally:
        close(ic)


def test_save_my_defaults(user_file, monkeypatch, tmp_path):
    user_file.write_text(json.dumps({'panel': {'time_labels': 'elapsed'}}))
    ic, ui = make_ui('local', monkeypatch, imagename='prefs-save')
    try:
        h = ui._handle_save_prefs
        r = h({'palette': 'Magma', 'statistics': 'mask', 'path': ''})
        assert r['status'] == 'ok' and str(user_file) in r['message']
        assert 'prefs=' not in r['message']             # the user file: read without being named
        data = json.loads(user_file.read_text())
        assert data['iclean'] == {'palette': 'Magma', 'statistics': 'mask'}
        assert data['panel'] == {'time_labels': 'elapsed'}   # visplot's, kept
        # the defaults again: the keys go (only what differs is written)
        h({'palette': 'Plasma', 'statistics': 'channel', 'path': ''})
        assert 'iclean' not in json.loads(user_file.read_text())
        # another file: it says how to use it
        other = tmp_path / 'mine.json'
        r = h({'palette': 'Greys', 'path': str(other)})
        assert r['status'] == 'ok' and f"prefs='{other}'" in r['message']
        assert json.loads(other.read_text())['iclean'] == {'palette': 'Greys'}
        assert ui._prefs.save_path == other              # the next save goes there
        r = h({'palette': 'NoSuchMap', 'path': ''})
        assert r['status'] == 'error'
    finally:
        close(ic)


def test_the_save_button(user_file, monkeypatch, tmp_path):
    from bokeh.models import Button
    ic, ui = make_ui('local', monkeypatch, imagename='prefs-js')
    try:
        tabs = list(ui._image_control_tab_groups.values())[0]
        cm = [t for t in tabs.tabs if t.title == 'Colormap'][0].child
        labels = {b.label for b in cm.select({'type': Button})}
        assert {'Save my defaults…', 'Save'} <= labels
        go = [b for b in cm.select({'type': Button}) if b.label == 'Save'][0]
        code = go.js_event_callbacks['button_click'][0].code
        assert 'conv_pipe.send( save_id, msg' in code
        if shutil.which('node'):
            f = tmp_path / 'b.js'
            f.write_text('(function(){' + code + '\n})')
            r = subprocess.run(['node', '--check', str(f)], capture_output=True, text=True)
            assert r.returncode == 0, r.stderr
    finally:
        close(ic)


def test_prefs_reaches_the_gui_from_every_entry():
    import cubevis.toolbox.iclean._app as app
    assert 'prefs=prefs' in inspect.getsource(app.InteractiveClean.__init__)
    import os
    import cubevis
    root = os.path.dirname(cubevis.__file__)
    for rel in ('private/casatasks/iclean.py', 'private/casatasks/iclean_notebook.py',
                'private/casashell/iclean.py'):
        src = open(os.path.join(root, rel)).read()
        assert 'kernel_name=None, prefs=None )' in src and src.count('prefs=prefs') == 2, rel


def test_the_statistics_tab_shares_the_save_widgets(user_file, monkeypatch):
    '''2026-12-06 (Darrell): the same "Save my defaults..." in the Statistics
    tab -- the same models, not a copy, so it opens and reports alike'''
    ic, ui = make_ui('local', monkeypatch, imagename='prefs-share')
    try:
        for imid, d in ui._clean_targets.items():
            tabs = ui._image_control_tab_groups[imid]
            by_title = {t.title: t.child for t in tabs.tabs}
            shared = d['gui']['save-prefs']
            assert shared in by_title['Colormap'].children
            assert shared in by_title['Statistics'].children
    finally:
        close(ic)
