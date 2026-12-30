"""Stage A2: calplot writes a table's flags; visplot tabs of the same
window group that apply it draw the calibrated data again.

calplot's flag controller tells the group (``WindowGroup.notify``,
``"caltable_written"``) after a Write or a restore; a visplot tab whose
*applied* calibration uses the table marks it (``_cal_changed``) and tells
its page, which plots at once when idle (the page side is checked live by
``devel/tools/visplot_headless/examples/calibration_group.py``).  The next
Plot drops the calibrated copies and draws them again.

Needs casatasks, xarray-ms, Bokeh and ``CALTABLES/sim``.
"""
from __future__ import annotations

import os
import shutil
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(__file__))
import test_calibration_drawer as D      # noqa: E402
import test_calibration_onthefly as T    # noqa: E402

SIM = D.SIM


@pytest.fixture
def group(tmp_path):
    """A visplot tab applying a copy of sim.G, and a calplot tab on that
    copy, in one window group."""
    D._need()
    from cubevis.toolbox.window.open_tab import WindowGroup
    from cubevis.toolbox.calplot.cal_plotter import CalPlotter
    tab = str(tmp_path / "sim.G")
    shutil.copytree(os.path.join(SIM, "sim.G"), tab)
    vp = D._plotter(tmp_path, gaintable=[tab], datacolumn="onthefly")
    cp = CalPlotter(tab)
    g = WindowGroup(vp)
    vp._window_group = g
    g.plotters.append(cp)
    cp._window_group = g
    try:
        yield vp, cp, tab
    finally:
        cp.close()
        vp.close()


def _w08_rows_nan(vp):
    """Baselines (rows of Baseline x Time) entirely flagged."""
    _resp, a = D._plot(vp, "otf")
    return int(np.isnan(a).all(axis=1).sum())


def test_a_write_in_calplot_redraws(group):
    vp, cp, tab = group
    assert _w08_rows_nan(vp) == 0
    first = vp._reader._scratch[0].made.path
    T._flag_antenna(tab, 3)                       # what calplot's Write leaves on disk
    cp.flags._after_disk_change()                 # ... and then tells the group
    assert vp._cal_changed == {"sim.G"}
    assert _w08_rows_nan(vp) == 9                 # W08's nine baselines
    assert vp._cal_changed is None
    assert vp._reader._scratch[0].made.path != first


def test_only_tables_applied(group, tmp_path):
    vp, cp, tab = group
    g = vp._window_group
    other = str(tmp_path / "other.G")
    assert g.notify(cp, "caltable_written", path=other, remote=False) == 1
    assert not getattr(vp, "_cal_changed", None)
    # the same path through another spelling counts
    g.notify(cp, "caltable_written", path=tab + "/", remote=False)
    assert vp._cal_changed == {"sim.G"}
    vp._cal_changed = None
    # a table on a kernel's computer is not this one
    g.notify(cp, "caltable_written", path=tab, remote=True)
    assert not vp._cal_changed
    # only in the drawer's draft (not applied): not yet
    D._op(vp, op="add", path=os.path.join(SIM, "sim.B"))
    g.notify(cp, "caltable_written", path=os.path.join(SIM, "sim.B"), remote=False)
    assert not vp._cal_changed
    # other events, and a closed tab, are let be
    g.notify(cp, "something_else", path=tab, remote=False)
    assert not vp._cal_changed


def test_a_closed_tab_is_not_told(group):
    vp, cp, tab = group
    vp._closed = True
    try:
        assert vp._window_group.notify(cp, "caltable_written", path=tab, remote=False) == 0
    finally:
        vp._closed = False


def test_through_a_kernel(tmp_path):
    """A visplot tab on a kernel: the calibrated copies dropped in its
    worker, the data drawn again (a calplot tab on the same kernel tells it
    with ``remote=True``)."""
    D._need()
    pytest.importorskip("jupyter_client")
    from jupyter_client.kernelspec import KernelSpecManager
    if D.KERNEL not in KernelSpecManager().find_kernel_specs():
        pytest.skip(f"no Jupyter kernel {D.KERNEL!r}")
    if os.environ.get("CUBEVIS_TEST_KERNEL_CALTABLES"):
        pytest.skip("needs a table copy the kernel's computer can read")
    from cubevis.toolbox.window.open_tab import WindowGroup
    old = os.environ.get("PYTHONPATH")
    os.environ["PYTHONPATH"] = D.ROOT + (os.pathsep + old if old else "")
    tab = str(tmp_path / "sim.G")
    shutil.copytree(os.path.join(SIM, "sim.G"), tab)
    try:
        vp = D._plotter(tmp_path, kernel_name=D.KERNEL, backend="remote")
        try:
            D._op(vp, op="add", path=tab)
            assert _w08_rows_nan(vp) == 0
            T._flag_antenna(tab, 3)
            g = WindowGroup(vp)
            assert g.notify(object(), "caltable_written", path=tab, remote=False) == 1
            assert not getattr(vp, "_cal_changed", None)       # not this computer's table
            g.notify(object(), "caltable_written", path=tab, remote=True)
            assert vp._cal_changed == {"sim.G"}
            assert _w08_rows_nan(vp) == 9
        finally:
            vp.close()
    finally:
        if old is None:
            os.environ.pop("PYTHONPATH", None)
        else:
            os.environ["PYTHONPATH"] = old
