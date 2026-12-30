"""visplot's "corrected (on the fly)" through a kernel's worker (stage A1a).

    CALTABLES=... pytest -q -rs tests/manual/calibration/test_calibration_onthefly_remote.py

The remote half of ``test_calibration_onthefly.py``: the scratch data are
made in the worker, where the data are, and what the worker's reader draws
from them equals CORRECTED_DATA after ``applycal`` (read here); the
calibration is one of the worker object's arguments, so a new worker has
it too; ``visplot(kernel_name=..., gaintable=...)`` offers the column.

``CUBEVIS_TEST_KERNEL`` names the kernel (default ``python3``, a kernel
on this computer, as the remote layer's own tests use); its Python needs
casatasks and xarray-ms, as this one does.  A kernel on another computer
also needs ``CUBEVIS_TEST_KERNEL_CALTABLES``: the ``CALTABLES`` folder as
that computer sees it (the same tables; the reference is made here).  The
scratch data are then in the worker's own temporary folder, so where they
went is not checked.
"""
from __future__ import annotations

import os
import shutil
import sys
import warnings

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, ROOT)
warnings.filterwarnings("ignore")
pytest.importorskip("casatasks")
pytest.importorskip("xarray_ms")
pytest.importorskip("jupyter_client")

from cubevis.toolbox.visplot import onthefly_reader as O    # noqa: E402

KERNEL = os.environ.get("CUBEVIS_TEST_KERNEL", "python3")
_v = os.environ.get("CALTABLES")
CALTABLES = os.path.abspath(os.path.expanduser(_v)) if _v else None
SIM = os.path.join(CALTABLES or "", "sim")
_k = os.environ.get("CUBEVIS_TEST_KERNEL_CALTABLES")
#: the simulated set as the kernel's computer sees it
K_SIM = os.path.join(_k, "sim") if _k else SIM
#: the kernel is on another computer: its scratch folder is not ours to look in
FAR = bool(_k)


def _have_kernel() -> bool:
    try:
        from jupyter_client.kernelspec import KernelSpecManager
        return KERNEL in KernelSpecManager().find_kernel_specs()
    except Exception:
        return False


pytestmark = [
    pytest.mark.skipif(not _have_kernel(), reason=f"no Jupyter kernel {KERNEL!r}"),
    pytest.mark.skipif(not CALTABLES or not os.path.isdir(os.path.join(SIM, "sim.ms")),
                       reason="CALTABLES/sim/sim.ms not found"),
]


@pytest.fixture(scope="module", autouse=True)
def _kernel_sees_this_checkout():
    old = os.environ.get("PYTHONPATH")
    os.environ["PYTHONPATH"] = ROOT + (os.pathsep + old if old else "")
    yield
    if old is None:
        os.environ.pop("PYTHONPATH", None)
    else:
        os.environ["PYTHONPATH"] = old


def _reference(tmp_path):
    from casatasks import applycal
    from cubevis.toolbox.visplot.data.msv2_backend import MSv2Backend
    from cubevis.toolbox.visplot.local_visibility_reader import LocalVisibilityReader
    ref = str(tmp_path / "ref.ms")
    shutil.copytree(os.path.join(SIM, "sim.ms"), ref)
    applycal(vis=ref, gaintable=[os.path.join(SIM, "sim.G")], applymode="calflag",
             flagbackup=False)
    b = MSv2Backend(ref, data_column="CORRECTED_DATA")
    b.open()
    return LocalVisibilityReader(b)


def _raster(reader, sel, pol="RR", q="AMPLITUDE"):
    from cubevis.toolbox.visplot.axes import Axis
    agg = reader.query_raster(Axis.BASELINE, Axis.TIME, Axis[q], sel, polarization=pol)[0]
    return np.asarray(agg.values, dtype=float)


def test_worker_equals_applycal(tmp_path):
    import dataclasses
    from cubevis.toolbox.visplot.remote_reduction_context import RemoteReductionContext
    from cubevis.toolbox.visplot.selection import SelectionSpec
    ref = _reference(tmp_path)
    ctx = RemoteReductionContext(os.path.join(K_SIM, "sim.ms"), KERNEL, backend_kind="msv2")
    try:
        # offered for an MSv2 from the start (A1b: the Calibration drawer
        # can set what to apply later)
        assert O.ON_THE_FLY in ctx.metadata_dto().data_columns
        ctx.set_calibration({"gaintable": [os.path.join(K_SIM, "sim.G")],
                             "scratch_dir": None if FAR else str(tmp_path / "scratch"),
                             "scratch_gb": 2.0})
        assert O.ON_THE_FLY in ctx.metadata_dto().data_columns
        for kw in ({}, {"spw": ["spw1"], "scan": ["3", "4"]}):
            s = SelectionSpec(data_column=O.ON_THE_FLY, **kw)
            for pol in ("RR", "RL"):
                for q in ("AMPLITUDE", "PHASE"):
                    a = _raster(ctx, s, pol, q)
                    r = _raster(ref, dataclasses.replace(s, data_column="CORRECTED"), pol, q)
                    assert a.shape == r.shape
                    assert np.array_equal(np.isnan(a), np.isnan(r))
                    assert np.allclose(a, r, rtol=1e-5, atol=1e-3, equal_nan=True)
        assert FAR or os.listdir(str(tmp_path / "scratch"))   # made there, in the worker
        # the calibration is the object's: kept by a worker made again
        assert "calibration" in ctx.connection._kwargs
        # DATA still DATA
        d = _raster(ctx, SelectionSpec())
        assert not np.allclose(d, _raster(ref, SelectionSpec(data_column="CORRECTED")),
                               equal_nan=True)
    finally:
        ctx.close()


def test_solution_flags_through_the_worker(tmp_path):
    """A1c: the samples flagged by their solutions are told apart in the
    worker too (drawn in the "calflag" view, counted in the status)."""
    if FAR:
        pytest.skip("needs a calibration table the kernel's computer can read")
    sys.path.insert(0, os.path.dirname(__file__))
    from test_calibration_onthefly import _flag_antenna
    from cubevis.toolbox.visplot.remote_reduction_context import RemoteReductionContext
    from cubevis.toolbox.visplot.selection import SelectionSpec
    tab = str(tmp_path / "sim.G")
    shutil.copytree(os.path.join(SIM, "sim.G"), tab)
    _flag_antenna(tab, 3)
    ctx = RemoteReductionContext(os.path.join(K_SIM, "sim.ms"), KERNEL, backend_kind="msv2")
    try:
        ctx.set_calibration({"gaintable": [tab], "scratch_dir": str(tmp_path / "scratch"),
                             "scratch_gb": 2.0})
        eff = _raster(ctx, SelectionSpec(data_column=O.ON_THE_FLY))
        cal = _raster(ctx, SelectionSpec(data_column=O.ON_THE_FLY, flag_view="calflag"))
        usr = _raster(ctx, SelectionSpec(data_column=O.ON_THE_FLY, flag_view="flagged"))
        assert np.isfinite(cal).sum() == 9 * 80
        assert np.array_equal(np.isfinite(cal), np.isnan(eff))
        assert not np.isfinite(usr).any()
        assert ctx.calibration_status()["solution_flagged"] == 9 * 80 * 64 * 4
    finally:
        ctx.close()


def test_too_large_is_a_message(tmp_path):
    from cubevis.toolbox.visplot.data.reader import SelectionTooLargeError
    from cubevis.toolbox.visplot.remote_reduction_context import RemoteReductionContext
    from cubevis.toolbox.visplot.selection import SelectionSpec
    ctx = RemoteReductionContext(os.path.join(K_SIM, "sim.ms"), KERNEL, backend_kind="msv2")
    try:
        ctx.set_calibration({"gaintable": [os.path.join(K_SIM, "sim.G")],
                             "scratch_dir": None if FAR else str(tmp_path / "scratch"),
                             "scratch_gb": 1e-6})
        with pytest.raises(SelectionTooLargeError, match="scratch_gb"):
            _raster(ctx, SelectionSpec(data_column=O.ON_THE_FLY))
    finally:
        ctx.close()


def test_visplot_with_a_kernel(tmp_path):
    from cubevis.toolbox.visplot.visibility_plotter import VisibilityPlotter
    prefs = {"calibration": {"scratch_dir": None if FAR else str(tmp_path / "scratch")}}
    vp = VisibilityPlotter(ms=os.path.join(K_SIM, "sim.ms"), kernel_name=KERNEL,
                           backend="remote", gaintable=[os.path.join(K_SIM, "sim.G")],
                           datacolumn="onthefly", prefs=prefs, headless=True)
    try:
        assert vp._datacolumn == O.ON_THE_FLY
        assert O.ON_THE_FLY in vp._meta.data_columns
        assert FAR or os.listdir(str(tmp_path / "scratch"))
    finally:
        vp.close()
