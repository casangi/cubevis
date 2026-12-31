"""The raster result cache (2026-12-13): ``XArrayReader.query_raster_cached``.

Returning to a view re-read its raster from the data (11 s of Python on the
ngVLA-shaped benchmark MS, though the scatter frames were cached).  These
tests pin what a kept raster is valid for: one data generation, one
pending-flag state, one on-disk flag state.  No data set needed: a stand-in
backend counts its reads.
"""
from __future__ import annotations

import numpy as np
import pytest
import xarray as xr

from cubevis.toolbox.visplot.data import reader as rd
from cubevis.toolbox.visplot.axes import Axis
from cubevis.toolbox.visplot.selection import SelectionSpec


class _Backend:
    """Just what query_raster_cached uses: query_raster, the pending version."""
    query_raster_cached = rd.XArrayReader.query_raster_cached
    _forget_rasters = rd.XArrayReader._forget_rasters

    def __init__(self):
        self.reads = 0
        self._cv_pending_version = 0

    def query_raster(self, y_dim, x_dim, quantity, selection, polarization=None,
                     max_cells=2_000_000):
        self.reads += 1
        agg = xr.DataArray(np.full((4, 5), float(self.reads)), dims=("y", "x"),
                           coords={"y": np.arange(4.0), "x": np.arange(5.0)})
        return agg, (0.0, 4.0), (0.0, 3.0), False


def _q(be, sel=None, **kw):
    sel = sel or SelectionSpec()
    args = dict(y_dim=Axis.BASELINE, x_dim=Axis.TIME, quantity=Axis.AMPLITUDE,
                selection=sel, polarization="XX")
    args.update(kw)
    return be.query_raster_cached(**args)


@pytest.fixture(autouse=True)
def _default_limit(monkeypatch):
    monkeypatch.delenv(rd.RASTER_CACHE_ENV, raising=False)


def test_the_same_raster_twice_is_read_once():
    be = _Backend()
    a, *_ = _q(be)
    b, *_ = _q(be)
    assert be.reads == 1
    assert np.array_equal(a.values, b.values)


def test_a_different_view_is_read():
    be = _Backend()
    _q(be)
    _q(be, quantity=Axis.PHASE)
    _q(be, polarization="YY")
    _q(be, x_dim=Axis.CHANNEL)
    _q(be, sel=SelectionSpec(flag_view="disk"))
    _q(be, sel=SelectionSpec(baseline_combine="max"), y_dim=Axis.TIME, x_dim=Axis.CHANNEL)
    _q(be, y_dim=Axis.TIME, x_dim=Axis.CHANNEL)
    assert be.reads == 7


def test_reload_reads_again():
    be = _Backend()
    _q(be, sel=SelectionSpec(cache_generation=0))
    _q(be, sel=SelectionSpec(cache_generation=1))
    assert be.reads == 2


def test_a_change_of_pending_flags_reads_again():
    be = _Backend()
    _q(be)
    be._cv_pending_version = 1
    _q(be, sel=SelectionSpec(pending_version=1))
    assert be.reads == 2


def test_a_selection_built_for_other_pending_flags_is_not_kept():
    """The backend's installed pending state and the selection's disagree
    (a race): compute it, keep nothing."""
    be = _Backend()
    be._cv_pending_version = 2
    _q(be, sel=SelectionSpec(pending_version=1))
    _q(be, sel=SelectionSpec(pending_version=1))
    assert be.reads == 2


def test_a_commit_forgets_every_raster():
    be = _Backend()
    _q(be)
    be._forget_rasters()
    _q(be)
    assert be.reads == 2


def test_changing_a_returned_raster_does_not_change_the_kept_one():
    be = _Backend()
    a, *_ = _q(be)
    a.values[:] = -1
    b, *_ = _q(be)
    c, *_ = _q(be)
    b.values[:] = -2
    assert be.reads == 1 and float(c.values[0, 0]) == 1.0


def test_zero_keeps_nothing(monkeypatch):
    monkeypatch.setenv(rd.RASTER_CACHE_ENV, "0")
    be = _Backend()
    _q(be)
    _q(be)
    assert be.reads == 2


def test_the_limit_evicts_the_least_recently_used(monkeypatch):
    one = 4 * 5 * 8 + 4 * 8 + 5 * 8            # values and coordinates
    monkeypatch.setenv(rd.RASTER_CACHE_ENV, str(2.5 * one / 2 ** 20))
    be = _Backend()
    _q(be, quantity=Axis.AMPLITUDE)
    _q(be, quantity=Axis.PHASE)
    _q(be, quantity=Axis.AMPLITUDE)            # hit: AMPLITUDE most recent
    _q(be, quantity=Axis.REAL)                 # evicts PHASE
    assert be.reads == 3
    _q(be, quantity=Axis.AMPLITUDE)
    assert be.reads == 3
    _q(be, quantity=Axis.PHASE)
    assert be.reads == 4


def test_baseline_combine_does_not_matter_when_baseline_is_an_axis():
    """waterfall-all sets baseline_combine="max" and radplot leaves it: a
    Baseline x Time raster is the same either way, so it must still hit."""
    be = _Backend()
    _q(be, sel=SelectionSpec(baseline_combine="mean"))
    _q(be, sel=SelectionSpec(baseline_combine="max"))
    assert be.reads == 1
    _q(be, sel=SelectionSpec(baseline_combine="mean"), y_dim=Axis.TIME, x_dim=Axis.CHANNEL)
    _q(be, sel=SelectionSpec(baseline_combine="max"), y_dim=Axis.TIME, x_dim=Axis.CHANNEL)
    assert be.reads == 3                       # there it does matter


# --- 2026-12-13, same session: two more savings on returning to a view ------

def test_a_frame_without_hidden_rows_shares_the_cached_columns():
    import pandas as pd
    df = pd.DataFrame({"x": np.arange(6.0), "y": np.arange(6.0) * 2,
                       "b": pd.Categorical(list("aabbaa")), "__disk_flag": np.zeros(6, bool)})
    df.attrs["extent"] = (0, 5)
    out = rd._columns_without(df, ("__disk_flag",))
    assert list(out.columns) == ["x", "y", "b"]
    assert np.shares_memory(out["x"].to_numpy(), df["x"].to_numpy())
    assert isinstance(out["b"].dtype, pd.CategoricalDtype)
    assert out.attrs["extent"] == (0, 5)
    out["z"] = 1                                   # a new column on the result ...
    assert "z" not in df.columns                   # ... does not touch the cached frame


def test_the_view_just_drawn_is_recognised():
    from cubevis.toolbox.visplot import visibility_scatter as vs
    last = (0.0, 1e9 + 0.5, -3.0, 7.0, 800, 600, None)
    assert vs._same_view(last, (0.0, 1e9 + 0.5 + 1e-3, -3.0, 7.0, 800, 600))  # browser round trip
    assert not vs._same_view(last, (0.0, 0.9e9, -3.0, 7.0, 800, 600))
    assert not vs._same_view(last, (0.0, 1e9 + 0.5, -3.0, 7.0, 801, 600))


def test_hidden_rows_are_dropped_with_the_helper_columns():
    import pandas as pd
    df = pd.DataFrame({"x": np.arange(6.0), "b": pd.Categorical(list("abcabc")),
                       "__disk_flag": np.zeros(6, bool), "__spw": np.zeros(6, np.int8)})
    df.attrs["extent"] = (0, 5)
    keep = np.array([True, False, True, True, False, True])
    out = rd._rows_without(df, np.flatnonzero(keep), ("__disk_flag", "__spw", "__chan"))
    ref = df.loc[keep].drop(columns=["__disk_flag", "__spw"]).reset_index(drop=True)
    pd.testing.assert_frame_equal(out, ref)
    assert out.attrs["extent"] == (0, 5)
