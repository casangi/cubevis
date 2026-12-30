"""
test_grid_values_with_rows-v2.py
=============================
PR #59: Grid cells for Field / SPW / Scan only where there are rows.

The bug (reproduced on ``55-second-ui-refactor`` at f522cbb): combining
Baseline with Field (or Scan) in the Grid layout gives a different number
of cells depending on which axis is outer.  The Baseline axis drops
baselines without rows (``VisGridSource._pairs_with_rows``); Field, SPW and
Scan listed every value in the metadata, so as the *inner* axis they made
a cell for every (baseline, field) pair, rows or not.  On the data below:
Baseline x Field 12 cells, Field x Baseline 11; Baseline x Scan 24, Scan x
Baseline 21.

What a fix must also keep:

* the user's own choice on the iterated axis -- with only FIELD-1 ticked,
  "iterate by field" is one cell, not one per field with data (as
  ``_pairs_with_rows`` narrows back to the ticked baselines / antennas);
* the metadata's order, as ``_pairs_with_rows`` does;
* the cost: the presence answer cached, and not one read of every
  partition per outer value (Baseline x Field on 210 baselines would be
  210 passes over UVW; ngVLA many more);
* the remote path: ``values_with_rows`` listed in ``DATA_METHODS`` /
  ``REPEATABLE_METHODS``, on ``RemoteReductionContext`` and the remote
  registration, so a remote session gets the fix too (today the call
  raises AttributeError there, which ``_values_with_rows`` logs at debug
  level before falling back to the old metadata lists).

The tests check behaviour, not the implementation: whether the
iterated axis's own filter is kept in the reader or re-applied in the
grid is the author's choice.

Location in repository:
    cubevis/tests/manual/visplot/test_grid_values_with_rows-v2.py

Run:
    pytest cubevis/tests/manual/visplot/test_grid_values_with_rows-v2.py -v

Data: a small simulated MSv2 (and its MSv4 zarr twin): 4 antennas (6
baselines), FIELD-0 with scans 1-2, FIELD-1 with scans 11-12, and holes
(UVW NaN, as xarray-ms pads absent rows): baseline ANTENNA-0 & ANTENNA-1
has no rows in FIELD-1, ANTENNA-2 & ANTENNA-3 none in scan 2.  The
simulator's SPWs have no usable ids (both are ``<Unknown>``), so SPW is
checked against a stub reader.
"""
from __future__ import annotations

import types
import warnings

import numpy as np
import pytest

from cubevis_test_paths import ensure_cubevis_importable
ensure_cubevis_importable()

xr = pytest.importorskip("xarray")

from cubevis.toolbox.visplot.selection import SelectionSpec          # noqa: E402
from cubevis.toolbox.visplot.vis_grid_source import VisGridSource    # noqa: E402

warnings.filterwarnings("ignore")

T0, DUMP, NTIME = 5.0e9, 8.0, 8
NO_ROWS = {("ANTENNA-0", "ANTENNA-1", "FIELD-1"),       # (a1, a2, field)
           ("ANTENNA-2", "ANTENNA-3", "scan 2")}        # (a1, a2, scan)


def _transform(desc, data):
    t = np.asarray(data["TIME"][1], dtype=np.float64)
    idx = np.floor((t - T0) / DUMP + 1e-6).astype(int)
    f = int(np.asarray(desc.FIELD_ID).ravel()[0])
    scan = 10 * f + 1 + idx // 4
    data["SCAN_NUMBER"] = (data["TIME"][0], scan.astype(np.int32))
    data["TIME"] = (data["TIME"][0], t + 1000.0 * f)
    if "TIME_CENTROID" in data:
        cd, c = data["TIME_CENTROID"]
        data["TIME_CENTROID"] = (cd, np.asarray(c, dtype=np.float64) + 1000.0 * f)
    a1 = np.asarray(data["ANTENNA1"][1])
    a2 = np.asarray(data["ANTENNA2"][1])
    ud, u = data["UVW"]
    u = np.asarray(u, dtype=np.float64).copy()
    hole = ((f == 1) & (a1 == 0) & (a2 == 1)) | ((scan == 2) & (a1 == 2) & (a2 == 3))
    u[hole] = np.nan
    data["UVW"] = (ud, u)
    return data


@pytest.fixture(scope="module")
def sim_ms(tmp_path_factory):
    sim = pytest.importorskip("xarray_ms.testing.simulator")
    path = str(tmp_path_factory.mktemp("gridrows") / "gridrows.ms")
    sim.MSStructureSimulator(
        ntime=NTIME, time_chunks=NTIME, dump_rate=DUMP, time_start=T0,
        nfield=2, nantenna=4, auto_corrs=False,
        data_description=[(4, ["XX", "YY"])],
        simulate_data=True, transform_data=_transform).simulate_ms(path)
    return path


@pytest.fixture(scope="module")
def sim_ps(sim_ms, tmp_path_factory):
    out = str(tmp_path_factory.mktemp("gridrowsps") / "gridrows.ps.zarr")
    dt = xr.open_datatree(sim_ms, engine="xarray-ms:msv2",
                          partition_schema=["FIELD_ID"])
    dt.to_zarr(out, mode="w", compute=True)
    return out


@pytest.fixture(params=["msv2", "msv4"])
def opened(request, sim_ms, sim_ps):
    """``(meta, reader)`` as the plotter has them; a fresh open per test, so
    no answer is cached from another test."""
    from cubevis.toolbox.visplot.visibility_plotter import open_ms, open_ps
    meta, reader, _ctx = (open_ms(sim_ms) if request.param == "msv2"
                          else open_ps(sim_ps))
    yield meta, reader
    reader.close()


def _grid(meta, reader, iterate_by, sel=None) -> VisGridSource:
    """A grid source over *reader*, without a plotter or a template: only
    what ``_iteration_values`` reads."""
    g = VisGridSource.__new__(VisGridSource)
    g._p = types.SimpleNamespace(_reader=reader, _meta=meta)
    g._selection = sel if sel is not None else SelectionSpec()
    g._iterate_by = iterate_by
    return g


def _cells(meta, reader, iterate_by, sel=None) -> list:
    """Each cell's labels, per axis, outer first."""
    return _grid(meta, reader, iterate_by, sel)._iteration_values()[2]


def _split_bl(label: str):
    # "ANTENNA-0-ANTENNA-1" -> ("ANTENNA-0", "ANTENNA-1")
    parts = label.split("-")
    half = len(parts) // 2
    return "-".join(parts[:half]), "-".join(parts[half:])


# ---------------------------------------------------------------------------
# The bug: the cells do not depend on the order of the axes
# ---------------------------------------------------------------------------

class TestAxisOrder:

    @pytest.mark.parametrize("other", ["field", "scan"])
    def test_same_cells_either_order(self, opened, other):
        meta, reader = opened
        outer = {tuple(c) for c in _cells(meta, reader, f"baseline,{other}")}
        inner = {tuple(reversed(c)) for c in _cells(meta, reader, f"{other},baseline")}
        assert outer == inner

    @pytest.mark.parametrize("other,expected", [("field", 11), ("scan", 21)])
    def test_no_cell_without_rows(self, opened, other, expected):
        meta, reader = opened
        cells = _cells(meta, reader, f"baseline,{other}")
        assert len(cells) == expected
        for bl, o in cells:
            assert (*_split_bl(bl), o) not in NO_ROWS, (bl, o)


# ---------------------------------------------------------------------------
# Concern 1: the user's choice on the iterated axis is kept
# ---------------------------------------------------------------------------

class TestTickedValuesKept:

    def test_ticked_field(self, opened):
        meta, reader = opened
        sel = SelectionSpec(field_names=["FIELD-1"])
        assert _cells(meta, reader, "field", sel) == [("FIELD-1",)]

    def test_ticked_scans(self, opened):
        meta, reader = opened
        sel = SelectionSpec(scan=["11", "12"])
        assert _cells(meta, reader, "scan", sel) == [("scan 11",), ("scan 12",)]

    def test_ticked_scan_as_inner_axis(self, opened):
        meta, reader = opened
        sel = SelectionSpec(scan=["2"])
        cells = _cells(meta, reader, "baseline,scan", sel)
        assert {o for _bl, o in cells} == {"scan 2"}
        assert len(cells) == 5          # 6 baselines, one without rows in scan 2

    def test_ticked_field_with_no_rows_for_a_baseline(self, opened):
        # Field x Baseline with FIELD-1 ticked: 5 cells, not FIELD-0's 6 too.
        meta, reader = opened
        sel = SelectionSpec(field_names=["FIELD-1"])
        cells = _cells(meta, reader, "field,baseline", sel)
        assert {f for f, _bl in cells} == {"FIELD-1"}
        assert len(cells) == 5


# ---------------------------------------------------------------------------
# Concerns 1 and 5 for SPW (and order), against a stub reader
# ---------------------------------------------------------------------------

def _stub_meta():
    ns = types.SimpleNamespace
    return ns(
        fields=[ns(name="F0"), ns(name="F1"), ns(name="F2")],
        spws=[ns(spw_id=0), ns(spw_id=1), ns(spw_id=2), ns(spw_id=3)],
        scans=[ns(name="1", field_name="F0"), ns(name="2", field_name="F1"),
               ns(name="3", field_name="F2")],
        baselines=[], antennas=[])


class _StubReader:
    """Answers ``values_with_rows`` from a fixed table, honouring the
    selection's filters on the *other* axes only (as the PR's reader does);
    the order is deliberately not the metadata's."""

    HAS = {"spw": [3, 1, 2], "field": ["F2", "F0"], "scan": ["3", "1"]}

    def __init__(self, answer=None):
        self.answer = answer

    def values_with_rows(self, axis, selection=None):
        return self.HAS[axis] if self.answer is None else self.answer

    def baselines_with_rows(self, selection=None):
        return None


class TestStub:

    def test_ticked_spws(self):
        sel = SelectionSpec(spw=[1, 2])
        assert _cells(_stub_meta(), _StubReader(), "spw", sel) == [("SPW 1",), ("SPW 2",)]

    def test_ticked_spw_without_rows_is_dropped(self):
        sel = SelectionSpec(spw=[0, 1])
        assert _cells(_stub_meta(), _StubReader(), "spw", sel) == [("SPW 1",)]

    @pytest.mark.parametrize("by,expected", [
        ("spw", [("SPW 1",), ("SPW 2",), ("SPW 3",)]),
        ("field", [("F0",), ("F2",)]),
        ("scan", [("scan 1",), ("scan 3",)]),
    ])
    def test_metadata_order(self, by, expected):
        assert _cells(_stub_meta(), _StubReader(), by) == expected

    @pytest.mark.parametrize("by,sel,expected", [
        ("spw", SelectionSpec(), [("SPW 0",), ("SPW 1",), ("SPW 2",), ("SPW 3",)]),
        ("spw", SelectionSpec(spw=[2]), [("SPW 2",)]),
        ("field", SelectionSpec(field_names=["F1"]), [("F1",)]),
    ])
    def test_cannot_tell_keeps_the_old_lists(self, by, sel, expected):
        # None from the reader means "do not narrow" (as for baselines).
        reader = _StubReader()
        reader.values_with_rows = lambda axis, selection=None: None
        assert _cells(_stub_meta(), reader, by, sel) == expected


# ---------------------------------------------------------------------------
# Concern 3: cost
# ---------------------------------------------------------------------------

def _count_passes(reader):
    """Count the reads of every partition (``_iter_visibility_partitions``
    calls) the backend under *reader* makes from now on."""
    backend = getattr(reader, "_backend", reader)
    real = backend._iter_visibility_partitions
    n = [0]

    def counted(*a, **kw):
        n[0] += 1
        return real(*a, **kw)

    backend._iter_visibility_partitions = counted
    return n


class TestCost:

    def test_inner_axis_is_not_one_pass_per_outer_value(self, opened):
        # 6 baselines outer: the fields' presence must not be read 6 times.
        meta, reader = opened
        n = _count_passes(reader)
        _cells(meta, reader, "baseline,field")
        assert n[0] < 6, f"{n[0]} passes over the partitions for 6 baselines"

    @pytest.mark.parametrize("by", ["field", "scan", "baseline,field", "field,baseline"])
    def test_second_configure_reads_nothing(self, opened, by):
        meta, reader = opened
        _cells(meta, reader, by)
        n = _count_passes(reader)
        _cells(meta, reader, by)
        assert n[0] == 0, f"{n[0]} new passes for the same grid"


# ---------------------------------------------------------------------------
# The reader's answer (contract shared with scans_with_rows)
# ---------------------------------------------------------------------------

class TestReader:

    def test_nothing_matched_is_empty_not_unknown(self, opened):
        _meta, reader = opened
        sel = SelectionSpec(field_names=["NO-SUCH"])
        assert reader.values_with_rows("scan", sel) == []

    def test_scan_names_in_scan_order(self, opened):
        _meta, reader = opened
        out = reader.values_with_rows("scan", SelectionSpec())
        assert out == ["1", "2", "11", "12"]

    def test_narrowed_by_baseline(self, opened):
        _meta, reader = opened
        sel = SelectionSpec(baselines=[("ANTENNA-0", "ANTENNA-1")])
        assert reader.values_with_rows("field", sel) == ["FIELD-0"]


# ---------------------------------------------------------------------------
# Concern 2: the remote path (no kernel needed)
# ---------------------------------------------------------------------------

class TestRemote:

    def test_listed_as_a_data_method(self):
        from cubevis.toolbox.visplot.remote_reduction_context import (
            DATA_METHODS, REPEATABLE_METHODS)
        assert "values_with_rows" in DATA_METHODS
        assert "values_with_rows" in REPEATABLE_METHODS

    def test_context_forwards_it(self):
        from cubevis.toolbox.visplot.remote_reduction_context import RemoteReductionContext
        assert callable(getattr(RemoteReductionContext, "values_with_rows", None))
        ctx = RemoteReductionContext.__new__(RemoteReductionContext)
        calls = []

        def _call(method, **kw):
            calls.append((method, kw))
            return ["11", "12"]

        ctx._call = _call
        out = ctx.values_with_rows("scan", SelectionSpec(field_names=["FIELD-1"]))
        assert out == ["11", "12"]
        assert calls and calls[0][0] == "values_with_rows"

    def test_the_registration_answers_it(self):
        from cubevis.toolbox.visplot import remote_registrations as rr
        cls = next((c for c in vars(rr).values()
                    if isinstance(c, type) and "scans_with_rows" in vars(c)), None)
        assert cls is not None and "values_with_rows" in vars(cls)
        obj = cls.__new__(cls)
        obj._reader = types.SimpleNamespace(
            values_with_rows=lambda axis, sel: ["7", "3"] if axis == "scan" else None)
        assert obj.values_with_rows("scan", None) == ["7", "3"]
        assert obj.values_with_rows("field", None) is None


# ---------------------------------------------------------------------------
# SPW presence must follow the baseline (Baseline x SPW grid)
# ---------------------------------------------------------------------------

def _spw_part(spw, good):
    """One SPW's partition: two baselines, rows (finite UVW) only on *good*."""
    pairs = [("A", "B"), ("C", "D")]
    u = np.full((2, 2, 3), np.nan)
    for i, p in enumerate(pairs):
        if p == good:
            u[:, i, :] = 1.0
    ds = xr.Dataset(
        {"UVW": (("time", "baseline_id", "uvw_label"), u)},
        coords={"time": [0.0, 1.0],
                "baseline_antenna1_name": ("baseline_id", [p[0] for p in pairs]),
                "baseline_antenna2_name": ("baseline_id", [p[1] for p in pairs])})
    ds.attrs["spw"] = spw
    return ds


class _SpwBackend:
    """Just what ``XArrayReader.values_with_rows("spw", ...)`` reads: SPW 0
    has rows only on A-B, SPW 1 only on C-D."""

    def __init__(self):
        self.parts = [_spw_part(0, ("A", "B")), _spw_part(1, ("C", "D"))]

    def _iter_visibility_partitions(self, sel):
        return iter(self.parts)

    def _partition_spw_ident(self, ds):
        return ds.attrs["spw"], "id"

    def _apply_selection(self, ds, sel):
        if sel.baselines:
            want = {tuple(p) for p in sel.baselines}
            keep = [i for i in range(ds.sizes["baseline_id"])
                    if (str(ds.baseline_antenna1_name.values[i]),
                        str(ds.baseline_antenna2_name.values[i])) in want]
            ds = ds.isel(baseline_id=keep)
        return ds


class TestSpwFollowsBaseline:

    def _values(self, backend, sel):
        from cubevis.toolbox.visplot.data.reader import XArrayReader
        return XArrayReader.values_with_rows(backend, "spw", sel)

    def test_each_baseline_its_own_answer(self):
        b = _SpwBackend()
        assert self._values(b, SelectionSpec(baselines=[("A", "B")])) == [0]
        assert self._values(b, SelectionSpec(baselines=[("C", "D")])) == [1]

    def test_order_of_asking_does_not_matter(self):
        b = _SpwBackend()
        assert self._values(b, SelectionSpec(baselines=[("C", "D")])) == [1]
        assert self._values(b, SelectionSpec(baselines=[("A", "B")])) == [0]
        assert self._values(b, SelectionSpec()) == [0, 1]
