"""
test_notebook_layer.py
======================
``visplot.notebook(...)`` -- what users are told to write in a notebook::

    from cubevis import visplot
    vp = visplot.notebook(ms="twhya_calibrated.ms")
    vp.show()

It is the generated notebook layer (``cubevis/private/casatasks/
visplot_notebook.py``, scripts/sync_layers, 2026-12-01): the task's arguments,
checks and log lines, returning the VisibilityPlotter unshown, for the cell to
show(), with the notebook's own transport instead of the task's websocket.
Both layers' ``notebook()`` call it.
"""
from __future__ import annotations

import inspect
import warnings

import pytest

warnings.filterwarnings("ignore")


@pytest.fixture(scope="module")
def ms(tmp_path_factory):
    sim = pytest.importorskip("xarray_ms.testing.simulator")
    path = str(tmp_path_factory.mktemp("nblayer") / "sim.ms")
    sim.MSStructureSimulator(ntime=4, nantenna=4, data_description=[(8, ["XX", "YY"])],
                             simulate_data=True).simulate_ms(path)
    return path


def test_notebook_returns_the_plotter_unshown(ms):
    from cubevis import visplot
    from cubevis.toolbox.visplot import VisibilityPlotter
    vp = visplot.notebook(ms=ms)
    try:
        assert isinstance(vp, VisibilityPlotter)
        assert vp._transport == "auto"          # not the task's 'websocket'
        assert vp._headless is False
        assert getattr(vp, "_showable", None) is None   # not shown: the cell does that
    finally:
        vp.close()


def test_casashell_notebook_is_the_same_entry_point(ms):
    # The casashell wrapper imports casashell itself: only in a CASA shell
    # environment (2026-12-11: elsewhere it failed instead of skipping).
    pytest.importorskip("casashell")
    from cubevis.private.casashell.visplot import visplot as shell
    from cubevis.toolbox.visplot import VisibilityPlotter
    vp = shell.notebook(ms=ms)
    try:
        assert isinstance(vp, VisibilityPlotter) and vp._transport == "auto"
    finally:
        vp.close()


def test_arguments_are_checked():
    from cubevis import visplot
    with pytest.raises(ValueError, match="'ms'"):
        visplot.notebook(ms=3)


def test_same_arguments_as_the_task():
    from cubevis.private.casatasks.visplot import visplot as task
    from cubevis.private.casatasks.visplot_notebook import visplot_notebook as nb
    params = lambda o: list(inspect.signature(type(o).__call__).parameters)
    assert params(nb) == params(task)
    assert not hasattr(nb, "notebook")          # no notebook() of its own


def test_reachable_from_apps():
    from cubevis.private import apps
    from cubevis.private.casatasks.visplot_notebook import visplot_notebook
    assert apps.visplot_notebook is visplot_notebook
