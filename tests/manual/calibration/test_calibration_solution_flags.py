"""Stage A1c: data flagged by their calibration solutions.

With calibration on the fly, a sample whose solution is flagged is flagged
in the calibrated data (applycal's calflag).  visplot keeps those apart
from the user's flags: hidden like flagged data, drawn in a color of their
own with "Show flagged data" (``flag_view="calflag"``), never the target of
an Unflag box, never written to the MS.

Needs casatasks, xarray-ms and CALTABLES (sim/sim.ms, sim/sim.G).
"""
from __future__ import annotations

import os
import shutil
import sys

import numpy as np
import pytest

sys.path.insert(0, os.path.dirname(__file__))
import test_calibration_onthefly as T    # noqa: E402

O = T.O


@pytest.fixture
def flagged_g(tmp_path):
    """A copy of sim.G with every solution of antenna 3 (W08) flagged,
    its on-the-fly reader, and applycal's result."""
    T._need()
    tab = str(tmp_path / "sim.G")
    shutil.copytree(os.path.join(T.SIM, "sim.G"), tab)
    T._flag_antenna(tab, 3)
    otf = T._otf(tmp_path, O.spec_from_arguments({"gaintable": [tab]}))
    ref = T._applycal(tmp_path, [tab], "Gflag")
    try:
        yield otf, ref
    finally:
        otf.close()


def _r(reader, view, **kw):
    s = T._sel(data_column=O.ON_THE_FLY, flag_view=view, **kw)
    return T._raster(reader, s, "BASELINE", "TIME", "AMPLITUDE", "RR")


def test_found_and_counted(flagged_g):
    otf, _ref = flagged_g
    _r(otf, "effective")
    # 9 baselines of W08 x 80 integrations x 2 windows x 32 channels x 4 correlations
    assert otf._scratch[0].solution_flagged == 9 * 80 * 64 * 4
    st = otf.status()
    assert st["solution_flagged"] == 9 * 80 * 64 * 4
    assert "flagged by their solutions" in st["note"]


def test_views(flagged_g):
    otf, ref = flagged_g
    eff = _r(otf, "effective")
    want = T._raster(ref, T._sel(data_column="CORRECTED"), "BASELINE", "TIME", "AMPLITUDE", "RR")
    assert np.array_equal(np.isnan(eff), np.isnan(want))          # as applycal hides them
    assert np.array_equal(np.isnan(_r(otf, "disk")), np.isnan(want))
    # the user's MS has no flags: nothing for "flagged" (the Unflag target)
    assert not np.isfinite(_r(otf, "flagged")).any()
    # "calflag" draws exactly the samples applycal flagged
    cal = _r(otf, "calflag")
    assert np.array_equal(np.isfinite(cal), np.isnan(want))
    assert np.isfinite(cal).sum() == 9 * 80


def test_scatter_views(flagged_g):
    """The scatter path (raw frames, ``__sol_flag``) agrees with the raster."""
    otf, _ref = flagged_g
    from cubevis.toolbox.visplot.axes import Axis
    from cubevis.toolbox.visplot.data.reader import ScatterLayerSpec
    n = {}
    for view in ("effective", "calflag", "flagged"):
        s = T._sel(data_column=O.ON_THE_FLY, flag_view=view, baselines=[("W04", "W08")],
                   spw=["spw1"])
        res = otf.query_columns(Axis.TIME, [ScatterLayerSpec(y_axis=Axis.AMPLITUDE, cmap=("#ffffff", "#ffffff"),
                                                             polarization="RR")], s,
                                width=200, height=100)
        im = res.layers[0].image
        n[view] = int((np.asarray(im, dtype=np.uint32) >> 24 > 0).sum()) if im is not None else 0
    assert n["effective"] == 0 and n["flagged"] == 0 and n["calflag"] > 0


def test_unflag_box_leaves_them(flagged_g):
    otf, _ref = flagged_g
    t0, _t1 = otf.metadata()["time_range"]
    s = T._sel(data_column=O.ON_THE_FLY)
    box = {"selection": s, "kind": "raster", "x_axis": "TIME", "x0": t0 - 1, "x1": t0 + 1e5,
           "y_axis": "BASELINE", "y0": -0.5, "y1": 44.5, "polarization": "RR", "source": "t"}
    out = otf.evaluate_flag_request(dict(box, flag=False))
    assert out["counts"]["n_changed"] == 0
    # a Flag box over them flags them in the user's MS (they are not its flags)
    out = otf.evaluate_flag_request(dict(box, flag=True))
    assert out["counts"]["n_changed"] == 45 * 80 * 64


def test_other_columns_and_readers_have_none(flagged_g):
    otf, _ref = flagged_g
    d = T._raster(otf, T._sel(flag_view="calflag"), "BASELINE", "TIME", "AMPLITUDE", "RR")
    assert not np.isfinite(d).any()                      # DATA: no solution flags
    assert otf.base._backend._solution_flag_mask(None) is None
    from cubevis.toolbox.visplot.flag_controls import overlay_applies
    assert overlay_applies("calflag", T._sel(data_column=O.ON_THE_FLY))
    assert not overlay_applies("calflag", T._sel())
    assert overlay_applies("flagged", T._sel())


def test_none_without_flagged_solutions(tmp_path):
    T._need()
    otf = T._otf(tmp_path, O.spec_from_arguments({"gaintable": [os.path.join(T.SIM, "sim.G")]}))
    try:
        _r(otf, "effective")
        assert otf._scratch[0].solution_flagged == 0
        assert not otf._scratch[0].reader._backend._cv_solution
        assert not np.isfinite(_r(otf, "calflag")).any()
    finally:
        otf.close()
