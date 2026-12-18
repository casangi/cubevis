"""calplot C1a: a calibration table as a grid of antennas -- the reader's
additions (reference antenna and time per solution, missing solutions,
ragged tables, the fringe delay's unit) and ``CalGridSource``.

    pytest -q tests/manual/calplot/test_cal_grid.py

Synthetic tables, so no CASA and no data; with ``CALTABLES``, also the
TL016B tables (``$CALTABLES/tl016b`` from caltables.tgz).  In a browser:
``tests/manual/calplot/cal_grid_browser_check.py``.
"""
from __future__ import annotations

import os
import warnings

import numpy as np
import pytest

warnings.filterwarnings("ignore", category=FutureWarning)
pytest.importorskip("xarray")

from cubevis.toolbox.calplot.reader import CalTableReader                          # noqa: E402
from cubevis.toolbox.calplot.grid_source import (CalGridSource, CalView,           # noqa: E402
                                                 FLAGGED_COLOR, default_views, grid_views)
from cubevis.toolbox.gridplot.grid_source import GridSource                         # noqa: E402
from cubevis.toolbox.gridplot.points import rgba                                     # noqa: E402
from cubevis.xarray.caltab import synthetic_caltab                                  # noqa: E402

CALTABLES = os.environ.get("CALTABLES")
REAL = os.path.join(CALTABLES, "tl016b") if CALTABLES else ""
need_real = pytest.mark.skipif(not (REAL and os.path.isdir(os.path.join(REAL, "tl016b.gff"))),
                               reason="set CALTABLES; $CALTABLES/tl016b from caltables.tgz")


def _reader(caltype="G", **kw):
    kw.setdefault("seed", 1)
    return CalTableReader.open(synthetic_caltab(caltype, **kw))


# --- the reader's additions ------------------------------------------------------------------

def test_no_future_warnings():
    with warnings.catch_warnings():
        warnings.simplefilter("error", FutureWarning)
        r = _reader("Fringe")
        r.info(), r.read("delay"), r.missing()


def test_reference_antenna_per_solution():
    r = _reader("G", nant=4, reference_antenna="A02")
    s = r.read("phase")
    assert (s.refant == 2).all() and s.refant.dtype == np.int64
    r = _reader("G", nant=4, reference_antenna="changing")
    s = r.read("phase")
    assert set(np.unique(s.refant)) == {0, 1} and r.info().reference_antenna == "varies"
    t0 = s.time[s.refant == 0].max()
    assert (s.time[s.refant == 1] > t0).all()                       # the first, then the second
    assert (_reader("K", nant=3).read("delay").refant == -1).all()  # K: none


def test_time_index():
    r = _reader("B", nant=3, ntime=4, nchan=8)
    s = r.read("amplitude")
    assert set(np.unique(s.time_index)) == {0, 1, 2, 3}
    for k in range(4):                                              # one solution time each
        assert np.unique(s.time[(s.time_index == k) & (s.spw == s.spw[0])]).size == 1
    assert len(s.where(s.time_index == 2)) == len(s) // 4


def test_missing_and_ragged():
    r = _reader("G", nant=5, ntime=10)
    assert sum(r.missing().values()) == 0 and not r.info().ragged
    r = _reader("Tsys", nant=5, ntime=40, missing_fraction=0.5)
    m = r.missing()
    assert set(m) == set(r.info().antennas) and sum(m.values()) > 0 and r.info().ragged
    assert r.missing(spw=[r.info().spws[0].id]).keys() == m.keys()


def test_fringe_delay_unit():
    r = _reader("Fringe")
    with warnings.catch_warnings():
        warnings.simplefilter("error")
        ns = r.read("delay").y                                       # ns taken: no warning
    s_tree = synthetic_caltab("Fringe", seed=1)
    as_s = CalTableReader.open(s_tree, delay_unit="s").read("delay").y
    assert np.allclose(as_s, ns * 1e9)
    # a table that stored s where ns was taken reads 1e-9 too small: a warning
    tree = synthetic_caltab("Fringe", seed=1)
    for node in tree.children.values():
        ds = node.dataset
        node["CALPARAM_DELAY"] = ds["CALPARAM_DELAY"] * 1e-9
    with pytest.warns(UserWarning, match="delay_unit='s'"):
        CalTableReader.open(tree).read("delay")
    with pytest.raises(ValueError):
        CalTableReader.open(synthetic_caltab("Fringe"), delay_unit="us")
    k = CalTableReader.open(synthetic_caltab("K", seed=1), delay_unit="s")
    assert np.allclose(k.read("delay").y, _reader("K").read("delay").y)   # K tables: not affected


def test_dispersive_delay_has_its_unit():
    units = {q.name: q.units for q in _reader("Fringe").info().quantities}
    assert units["disp_delay"] == "Hz"


# --- views ------------------------------------------------------------------------------------

@pytest.mark.parametrize("caltype, first", [
    ("G", CalView("phase", also="amplitude")), ("T", CalView("phase", also="amplitude")),
    ("B", CalView("amplitude", "frequency", also="phase")),
    ("K", CalView("delay", "antenna", layout="one", lines=False)),
    ("Fringe", CalView("delay")), ("Tsys", CalView("tsys")),
    ("Accor", CalView("amplitude"))])
def test_default_views(caltype, first):
    views = default_views(_reader(caltype).info())
    assert views[0] == first and views[-1].quantity == "snr"
    have = {q.name for q in _reader(caltype).info().quantities}
    assert all(v.quantity in have for v in views)


def test_views_of_an_unknown_type():
    info = _reader("Mystery").info()
    views = default_views(info)
    assert views[0].quantity == "value" and views[0].x == "antenna" and views[0].layout == "one"
    assert CalGridSource(_reader("Mystery")).view == CalView("value")   # a grid all the same


def test_grid_views_and_names():
    info = _reader("G").info()
    names = [v.name for v in default_views(info)]
    assert names == ["Phase against time", "Amplitude against time",
                     "Phase against time, antennas overlaid",
                     "Amplitude against time, antennas overlaid", "SNR against time"]
    assert [v.name for v in grid_views(info)] == ["Phase against time", "Amplitude against time",
                                                  "SNR against time"]
    assert default_views(_reader("K").info())[0].name == "Delay by antenna"
    with pytest.raises(ValueError, match="one plot"):
        CalGridSource(_reader("K"), default_views(_reader("K").info())[0])


# --- the grid source --------------------------------------------------------------------------

def test_is_a_grid_source():
    src = CalGridSource(_reader("G", nant=6))
    assert isinstance(src, GridSource)
    assert src.labels() == ["A00", "A01", "A02", "A03", "A04", "A05"]
    assert src.axis_names() == ("Time (UTC)", "Gain phase (deg)")
    assert src.extent()[2:] == (-180.0, 180.0)


def test_units():
    r = _reader("Fringe", nant=3)
    raw = {q: r.read(q) for q in ("delay", "rate", "phase")}
    d = CalGridSource(r, CalView("delay"))
    assert d.axis_names()[1] == "Delay (ns)" and np.allclose(d._y, raw["delay"].y * 1e9)
    rate = CalGridSource(r, CalView("rate"))
    assert np.allclose(rate._y, raw["rate"].y * raw["rate"].frequency)      # s/s x Hz
    assert rate.axis_names()[1].startswith("Rate (") and rate.axis_names()[1].endswith("Hz)")
    ph = CalGridSource(r, CalView("phase"))
    assert np.allclose(ph._y, np.degrees(raw["phase"].y))
    b = CalGridSource(_reader("B", nchan=16), CalView("amplitude", "frequency"))
    assert b.axis_names()[0] == "Frequency (GHz)"


def test_render():
    src = CalGridSource(_reader("G", nant=4))
    cells = src.render([0, 1, 9], None, (60, 40))
    assert [c.spec.title for c in cells[:2]] == ["A00", "A01"]
    assert cells[0].image.shape == (40, 60) and cells[0].image.any()
    assert cells[0].own_scale and cells[0].spec.x_is_time and cells[0].spec.time_labels == "utc"
    band = cells[0].spec.bands[0]
    assert band.kind == "categorical" and band.categories == ("pol_0", "pol_1")
    assert cells[2].image is None and cells[2].spec.note == "no such antenna"
    common = src.render([0], src.extent(), (60, 40))[0]
    assert common.viewport == src.extent() and not common.own_scale


def test_receptor_colors_and_polarization_names():
    r = _reader("G", nant=2, polarization_type=["R", "L"])
    src = CalGridSource(r)
    assert src._categories == ("R", "L") and len(set(src._colors)) == 2
    layers = src._layers(src._cell(1))
    assert {lay.color for lay in layers} == set(src._colors)
    img = src.render([1], src.extent(), (200, 100))[0].image
    assert rgba(src._colors[-1]) in img                        # the last receptor drawn on top


def test_lines_break_where_there_is_no_solution():
    tree = synthetic_caltab("G", nant=3, ntime=20, nscan=1, nspw=1)
    node = tree["spw_0"]
    row = node["SOURCE_ROW"].copy()
    row[10, 1] = -1                                                  # antenna 1, time 10: no row
    node["SOURCE_ROW"] = row
    src = CalGridSource(CalTableReader.open(tree))
    t = np.unique(src.samples.time)
    assert list(src._missing) == [(1, 0)] and src._missing[(1, 0)].tolist() == [t[10]]
    for ant, want in ((1, 1), (0, 0)):
        br = [lay.breaks for lay in src._layers(src._cell(ant))]
        assert all((b.sum() if b is not None else 0) == want for b in br)
    y = float(src._y[src._cell(1)][0])
    assert src.probe(1, float(t[10]), y).endswith("no solution")
    assert "no solution" not in src.probe(1, float(t[9]), y)
    assert "no solution" not in src.probe(0, float(t[10]), y)


def test_gap_breaks():
    from cubevis.toolbox.calplot.grid_source import gap_breaks
    t = np.arange(10.0)
    assert gap_breaks(t, None) is None
    assert gap_breaks(t, np.array([4.5])).nonzero()[0].tolist() == [5]
    assert gap_breaks(t, np.array([4.0])) is None                    # at a solution: not a gap
    assert gap_breaks(np.r_[t, 100.0], None).nonzero()[0].tolist() == [10]


def test_color_by_spw():
    src = CalGridSource(_reader("G", nspw=3), CalView("amplitude", color_by="spw"))
    assert src._categories == ("spw 0", "spw 1", "spw 2") and len(set(src._colors)) == 3


def test_flagged_hidden_or_shown():
    r = _reader("G", nant=3, ntime=30, flag_fraction=0.3)
    hidden = CalGridSource(r)
    shown = CalGridSource(r, show_flagged=True)
    a = hidden.render([1], hidden.extent(), (300, 150))[0].image
    b = shown.render([1], shown.extent(), (300, 150))[0].image
    flag = np.uint32(rgba(FLAGGED_COLOR))
    assert flag not in a and flag in b
    # the probe skips hidden ones
    s = hidden.samples
    cell = s.antenna == 1
    # a flagged solution with no other solution at the same place
    k = next(i for i in np.nonzero(cell & s.flag)[0]
             if ((s.time[cell] == s.time[i]) & (hidden._y[cell] == hidden._y[i])).sum() == 1)
    assert "(flagged)" not in hidden.probe(1, float(hidden._x[k]), float(hidden._y[k]))
    assert "(flagged)" in shown.probe(1, float(shown._x[k]), float(shown._y[k]))


def test_all_flagged_and_no_solutions_are_noted():
    tree = synthetic_caltab("G", nant=3, seed=1)
    for node in tree.children.values():
        flag = node.dataset["FLAG"].copy()
        flag.loc[{"antenna_name": "A01"}] = True
        node["FLAG"] = flag
        row = node.dataset["SOURCE_ROW"].copy()
        row.loc[{"antenna_name": "A02"}] = -1
        node["SOURCE_ROW"] = row
    src = CalGridSource(CalTableReader.open(tree))
    cells = src.render([0, 1, 2], None, (60, 40))
    assert cells[0].image is not None
    assert (cells[1].image, cells[1].spec.note) == (None, "all flagged")
    assert (cells[2].image, cells[2].spec.note) == (None, "no solutions")
    shown = CalGridSource(CalTableReader.open(tree), show_flagged=True)
    assert shown.render([1], None, (60, 40))[0].image is not None


def test_lines_break_at_gaps():
    src = CalGridSource(_reader("G", nant=1, ntime=20, nscan=2, nspw=1))
    layers = src._layers(src._cell(0))
    assert all(lay.breaks is None for lay in layers)                 # even spacing: no break
    x = src._x.copy()
    late = x > np.median(x)
    src._x = np.where(late, x + 3600.0, x)                           # an hour's gap
    br = [lay.breaks for lay in src._layers(src._cell(0)) if lay.breaks is not None]
    assert all(b.sum() == 1 for b in br)


def test_error_bars_only_when_errors_vary():
    r = _reader("Fringe", noise=0.01)
    s = r.read("delay")
    src = CalGridSource(r, CalView("delay"))
    varies = np.unique(s.error[~s.flag]).size > 1
    assert (src._err is not None) == varies
    tree = synthetic_caltab("Fringe", seed=1)
    for node in tree.children.values():
        node["CALERROR_DELAY"] = node.dataset["CALERROR_DELAY"] * 0 + 1e-9   # CASA's fill
    assert CalGridSource(CalTableReader.open(tree), CalView("delay"))._err is None


def test_probe():
    src = CalGridSource(_reader("Fringe", nant=3), CalView("delay"))
    s = src.samples
    k = np.nonzero((s.antenna == 2) & ~s.flag)[0][0]
    text = src.probe(2, float(src._x[k]), float(src._y[k]))
    assert text.startswith("A02  ") and " spw " in text and " ns" in text and "Delay" in text
    assert src.probe(7, 0.0, 0.0) == ""


# --- the TL016B tables ------------------------------------------------------------------------

@need_real
@pytest.mark.parametrize("table, view, yname", [
    ("tl016b.gff", 0, "Delay (ns)"), ("tl016b.gff", 1, "Rate (mHz)"),
    ("tl016b.bpass", 0, "Gain amplitude"), ("tl016b.tsys", 0, "System temperature (K)"),
    ("tl016b.accor", 0, "Gain amplitude"), ("tl016b.sbd", 0, "Delay (ns)")])
def test_real_tables(table, view, yname):
    r = CalTableReader.open(os.path.join(REAL, table))
    src = CalGridSource(r, grid_views(r.info())[view])
    assert src.axis_names()[1] == yname
    assert src._err is None                                          # CASA's fills, not errors
    cells = src.render(range(10), src.extent(), (120, 80))
    assert [c.spec.title for c in cells] == list(r.info().antennas)
    assert all(c.image is not None and c.image.any() for c in cells)


@need_real
def test_real_fringe_delays_in_ns():
    r = CalTableReader.open(os.path.join(REAL, "tl016b.gff"))
    src = CalGridSource(r)
    ok = ~src.samples.flag
    assert 0.01 < np.median(np.abs(src._y[ok & (src.samples.antenna != 1)])) < 2      # ns
    assert (src._y[src.samples.antenna == 1] == 0).all()                              # FD: reference
    assert r.info().ragged is False and CalTableReader.open(os.path.join(REAL, "tl016b.tsys")).info().ragged
