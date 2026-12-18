"""calplot C1d1: quantities derived by ``CalTableReader.read`` -- relative
to another antenna (``refant=``), the receptors' ratio or difference
(``receptor_pair=``), phase unwrapped (``unwrap=``) -- and the grid and
panel that show them.

Synthetic tables with known gains (no CASA).  With CASA (casatasks) and
``CALTABLES`` (``$CALTABLES/sim`` from ``make_caltables.py``): the C1d
exit test, a phase taken relative to another antenna against the table
``gaincal`` solves with that antenna as its reference.
"""
from __future__ import annotations

import os
import shutil
import sys
import warnings

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..", "..")))
pytest.importorskip("xarray")
warnings.filterwarnings("ignore")

from cubevis.toolbox.calplot.reader import CalTableReader                      # noqa: E402
from cubevis.xarray.caltab import synthetic_caltab                             # noqa: E402

CALTABLES = os.environ.get("CALTABLES")
SIM = os.path.join(CALTABLES, "sim") if CALTABLES else ""


def _gains(phase, amp=None, nant=3, ntime=20, flag=None):
    """A G table whose gains are exp(i phase) (radians), phase shaped
    (ntime, nant, 2)."""
    tree = synthetic_caltab("G", nant=nant, ntime=ntime, nscan=1, nspw=1, flag_fraction=0.0)
    node = tree["spw_0"]
    g = node["CALPARAM_GAIN"].copy()
    a = np.ones_like(phase) if amp is None else amp
    g.values[0, :, :, 0, :] = (a * np.exp(1j * phase)).astype(np.complex64)
    node["CALPARAM_GAIN"] = g
    if flag is not None:
        f = node["FLAG"].copy()
        f.values[0, :, :, 0, :] = flag
        node["FLAG"] = f
    return CalTableReader.open(tree)


def _at(s, ant, rec=0):
    m = (s.antenna == ant) & (s.receptor == rec)
    order = np.argsort(s.time[m])
    return s.y[m][order], s.flag[m][order]


# ---------------------------------------------------------------------- #
# refant=                                                                  #
# ---------------------------------------------------------------------- #

def test_refant_is_the_difference_wrapped():
    rng = np.random.default_rng(1)
    ph = rng.uniform(-np.pi, np.pi, (20, 3, 2))
    r = _gains(ph)
    s = r.read("phase", refant=2)
    for a in range(3):
        y, _ = _at(s, a)
        want = np.angle(np.exp(1j * (ph[:, a, 0] - ph[:, 2, 0])))
        assert np.allclose(y, want, atol=1e-5)
    assert np.all(_at(s, 2)[0] == 0) and s.label.endswith("\u2212 " + r.info().antennas[2])
    assert np.all(s.refant == 2)
    assert np.allclose(r.read("phase", refant=r.info().antennas[2]).y, s.y)


def test_refant_flags_and_gaps():
    ph = np.zeros((20, 3, 2))
    flag = np.zeros((20, 3, 2), bool)
    flag[5, 2, :] = True                                 # the reference flagged at time 5
    tree_r = _gains(ph, flag=flag)
    s = tree_r.read("phase", refant=2)
    assert len(s) == 20 * 3 * 2 and s.flag[s.time == np.unique(s.time)[5]].all()
    # no reference solution at a time: no entry there
    tree = synthetic_caltab("G", nant=3, ntime=20, nscan=1, nspw=1)
    row = tree["spw_0"]["SOURCE_ROW"].copy()
    row[7, 2] = -1
    tree["spw_0"]["SOURCE_ROW"] = row
    r = CalTableReader.open(tree)
    s = r.read("phase", refant=2)
    t7 = np.unique(r.read("phase").time)[7]
    assert not (s.time == t7).any() and len(s) == 19 * 3 * 2 - 0 * 2


def test_refant_refused_for_amplitude():
    r = _gains(np.zeros((20, 3, 2)))
    with pytest.raises(ValueError, match="does not depend on the reference"):
        r.read("amplitude", refant=0)
    with pytest.raises(ValueError, match="no antenna"):
        r.read("phase", refant="XX")


def test_refant_fringe_delay():
    r = CalTableReader.open(synthetic_caltab("Fringe", nant=4, seed=3))
    s = r.read("delay")
    t = r.read("delay", refant=1)
    for a in range(4):
        m0 = (s.antenna == a)
        m1 = (s.antenna == 1)
        # same windows, times and receptors in the same order
        assert np.allclose(_at(t, a)[0], _at(s, a)[0] - _at(s, 1)[0])
    assert t.units == s.units and t.label.endswith("\u2212 " + r.info().antennas[1])
    del m0, m1


# ---------------------------------------------------------------------- #
# receptor_pair=                                                           #
# ---------------------------------------------------------------------- #

def test_receptor_ratio_and_difference():
    rng = np.random.default_rng(2)
    ph = rng.uniform(-np.pi, np.pi, (20, 3, 2))
    amp = rng.uniform(0.5, 1.5, (20, 3, 2))
    r = _gains(ph, amp)
    a = r.read("amplitude", receptor_pair=True)
    names = list(r.info().polarization or r.info().receptors)
    assert a.receptors == (f"{names[0]}/{names[1]}",) and a.units == "" and len(a) == 60
    assert np.allclose(_at(a, 1)[0], amp[:, 1, 0] / amp[:, 1, 1], rtol=1e-5)
    p = r.read("phase", receptor_pair=True)
    assert np.allclose(_at(p, 0)[0], np.angle(np.exp(1j * (ph[:, 0, 0] - ph[:, 0, 1]))),
                       atol=1e-5)
    assert "difference" in p.label and "ratio" in a.label
    one = CalTableReader.open(synthetic_caltab("T", nant=3))
    with pytest.raises(ValueError, match="one receptor"):
        one.read("amplitude", receptor_pair=True)


# ---------------------------------------------------------------------- #
# unwrap=                                                                  #
# ---------------------------------------------------------------------- #

def test_unwrap_along_time():
    ramp = np.linspace(0, 6 * np.pi, 20)                 # three turns
    ph = np.repeat(ramp[:, None, None], 3, 1).repeat(2, 2)
    flag = np.zeros((20, 3, 2), bool)
    flag[9, 0, 0] = True
    r = _gains(np.angle(np.exp(1j * ph)), flag=flag)
    u = r.read("phase", unwrap="time")
    y, f = _at(u, 1)
    assert np.allclose(y - y[0], ramp - ramp[0], atol=1e-5)
    y0, f0 = _at(u, 0)
    assert f0[9] and np.allclose(y0[~f0] - y0[0], (ramp - ramp[0])[~f0], atol=1e-5)
    with pytest.raises(ValueError, match="not a phase"):
        r.read("amplitude", unwrap="time")


# ---------------------------------------------------------------------- #
# The grid and the panel use them                                          #
# ---------------------------------------------------------------------- #

def test_grid_and_panel_with_options():
    from cubevis.toolbox.calplot.grid_source import CalGridSource, CalView
    from cubevis.toolbox.calplot.panel import panel_data
    rng = np.random.default_rng(4)
    r = _gains(rng.uniform(-np.pi, np.pi, (20, 3, 2)), rng.uniform(0.5, 1.5, (20, 3, 2)))
    src = CalGridSource(r, CalView("phase"))
    assert src.set(refant=1) and src.samples.label.endswith("\u2212 " + r.info().antennas[1])
    assert src.axis_names()[1].startswith("Gain phase \u2212")
    assert src.set(receptor_pair=True) and src.labels_receptors() == [src.samples.receptors[0]]
    assert src.set(phase="unwrapped")
    src.set(view=CalView("amplitude"))                    # refant does not apply: not used
    assert src.samples.receptors and "ratio" in src.samples.label
    assert src.options_note() == ("relative to an antenna: phase-like quantities only; "
                                  "unwrapped: phase only")
    d = panel_data(r, CalView("amplitude"), receptor_pair=True)
    assert [n for n, _ in d["legend"]] == [d["y_label"].split()[-1]] and d["n"] == 60
    d = panel_data(r, CalView("phase"), refant=0, phase="unwrapped")
    assert d["y_range"] != [-190.0, 190.0]


# ---------------------------------------------------------------------- #
# Against gaincal (the C1d exit test)                                      #
# ---------------------------------------------------------------------- #

@pytest.mark.skipif(not (SIM and os.path.isdir(os.path.join(SIM, "sim.ms"))),
                    reason="set CALTABLES; $CALTABLES/sim from make_caltables.py")
def test_refant_matches_gaincal(tmp_path):
    ct = pytest.importorskip("casatasks")
    ms = str(tmp_path / "sim.ms")
    shutil.copytree(os.path.join(SIM, "sim.ms"), ms)
    pre = [os.path.join(SIM, "sim.K"), os.path.join(SIM, "sim.B")]
    tabs = {}
    for ref in ("0", "3"):
        tabs[ref] = str(tmp_path / f"ref{ref}.G")
        ct.gaincal(vis=ms, caltable=tabs[ref], gaintype="G", calmode="ap", solint="2min",
                   refant=ref, refantmode="strict", gaintable=pre)
    a = CalTableReader.open(tabs["0"])
    b = CalTableReader.open(tabs["3"])
    ref = a.info().antennas[3]
    moved = a.read("phase", refant=ref)
    solved = b.read("phase")
    key = lambda s: np.stack([s.antenna, s.spw, s.time_index, s.receptor], 1)    # noqa: E731
    from cubevis.toolbox.calplot.reader import _match
    j = _match(key(moved), key(solved))
    ok = (j >= 0) & ~moved.flag
    ok[ok] &= ~solved.flag[j[ok]]
    assert ok.sum() > 0.9 * len(moved)
    d = np.degrees(np.angle(np.exp(1j * (moved.y[ok] - solved.y[j[ok]]))))
    # measured 2026-12-18: 0.00008 deg at most (W08 as the reference, 800 solutions)
    assert np.abs(d).max() < 0.01, f"largest difference {np.abs(d).max():.3f} deg"


# ---------------------------------------------------------------------- #
# The window: arguments, selection, status                                 #
# ---------------------------------------------------------------------- #

def test_window_options(tmp_path):
    pytest.importorskip("arcae")
    pytest.importorskip("bokeh")
    from cubevis.toolbox.calplot.cal_plotter import CalPlotter
    from cubevis.xarray.caltab import write_caltab
    g = str(tmp_path / "x.G")
    write_caltab(synthetic_caltab("G", nant=5, seed=7), g)
    p = CalPlotter(g, refant=2, receptor_pair=True, unwrap=True)
    ants = list(p.info.antennas)
    names = list(p.info.polarization or p.info.receptors)
    assert p.source.refant == 2 and p.source.receptor_pair and p.source.phase == "unwrapped"
    st = p.status_text()
    assert f"relative to {ants[2]}" in st and f"{names[0]}/{names[1]}" in st and "unwrapped" in st
    assert CalPlotter(g, refant=ants[3]).source.refant == 3
    r = p.select({"view": 1, "refant": 2, "pair": True, "phase": "unwrapped"})   # amplitude
    assert "phase-like quantities only" in r["status"] and "ratio" in p.source.samples.label
    r = p.select({"view": 0, "refant": -1, "pair": False, "phase": "wrapped"})
    assert p.source.refant is None and not p.source.receptor_pair and "relative" not in r["status"]
    r = p.select({"view": 0, "antennas": [1], "drill": True, "refant": 1})
    a, b = r["panels"]
    assert all(y == 0 for y in a["pts"]["y"])                 # itself as the reference: 0
    assert "\u2212" not in b["y_label"]                       # amplitude below: not relative
    t = str(tmp_path / "x.T")
    write_caltab(synthetic_caltab("T", nant=3), t)
    with pytest.raises(ValueError, match="one receptor"):
        CalPlotter(t, receptor_pair=True)


# ---------------------------------------------------------------------- #
# Cells: badges, outlines, worst first; solutions in order (C1d2)          #
# ---------------------------------------------------------------------- #

def test_cell_statistic_and_outliers():
    from cubevis.toolbox.calplot.grid_source import cell_statistic, outliers
    g = np.zeros((4, 1))
    assert cell_statistic("flagged", np.ones(4), np.array([1, 0, 0, 0], bool), g, False) == 25.0
    assert np.isclose(cell_statistic("spread", np.array([1.0, 3.0, 1.0, 3.0]),
                                     np.zeros(4, bool), g, False), 1.0)
    # phase about its circular mean: 179 and -179 are 1 degree from 180
    assert np.isclose(cell_statistic("spread", np.array([179.0, -179.0]), np.zeros(2, bool),
                                     np.zeros((2, 1)), True), 1.0)
    assert cell_statistic("snr", np.array([5.0, 7.0, 100.0]), np.array([0, 0, 1], bool),
                          np.zeros((3, 1)), False) == 6.0
    assert np.isnan(cell_statistic("spread", np.ones(1), np.zeros(1, bool), np.zeros((1, 1)),
                                   False))
    # noise: successive differences / sqrt 2, in x order; a drift hardly counts
    x = np.arange(8.0)
    ramp = np.linspace(0, 70, 8)                              # 10 a step: no noise about it
    g8, f8 = np.zeros((8, 1)), np.zeros(8, bool)
    assert np.isclose(cell_statistic("noise", ramp, f8, g8, False, x), 10 / np.sqrt(2))
    assert cell_statistic("spread", ramp, f8, g8, False, x) > 20
    order = np.array([3, 0, 7, 1, 5, 2, 6, 4])                 # given out of order: sorted by x
    assert np.isclose(cell_statistic("noise", ramp[order], f8, g8, False, x[order]),
                      10 / np.sqrt(2))
    # phase around the circle: 179 then -179 is a step of 2
    assert np.isclose(cell_statistic("noise", np.array([179.0, -179.0]), np.zeros(2, bool),
                                     np.zeros((2, 1)), True, np.arange(2.0)), 2 / np.sqrt(2))
    v = {0: 1.0, 1: 1.1, 2: 0.9, 3: 1.05, 4: 5.0, 5: 0.2}
    assert outliers(v, "spread") == {4}                     # high is worse; 0.2 is not
    assert outliers({0: 30.0, 1: 31.0, 2: 29.0, 3: 2.0}, "snr") == {3}
    assert outliers({0: 0.0, 1: 0.0, 2: 0.0, 3: 2.0}, "flagged") == set()   # under 5 points
    assert outliers({0: 0.0, 1: 0.0, 2: 0.0, 3: 40.0}, "flagged") == {3}


def test_badges_order_and_outline():
    from cubevis.toolbox.calplot.grid_source import CalGridSource, CalView, OUTLIER_COLOR
    rng = np.random.default_rng(5)
    ph = rng.normal(0, 0.05, (20, 4, 2))
    ph[:, 2, :] += rng.normal(0, 1.0, (20, 2))                # antenna 2: noisy
    r = _gains(ph, nant=4)
    names = list(r.info().antennas)
    src = CalGridSource(r, CalView("phase"))
    assert src.badge(0) == "" and src.labels() == names
    src.set(stat="noise")
    assert src.badge(2).startswith("\u03c3 ") and src.badge(2).endswith("\u00b0")
    assert src.labels() == names                              # not reordered yet
    src.set(worst_first=True)
    assert src.labels()[0] == names[2]
    rp = src.render([0], None, (80, 60))[0]
    assert rp.spec.title == names[2] and rp.badge == src.badge(2)
    assert rp.outline == OUTLIER_COLOR and src.render([1], None, (80, 60))[0].outline is None
    src.set(antennas=[0, 1, 3])                               # the order is over those chosen
    assert set(src.labels()) == {names[0], names[1], names[3]}
    src.set(stat="flagged")
    assert src.badge(0) == "0% flagged"
    src.set(stat=None)
    assert src.badge(0) == "" and src.labels() == [names[0], names[1], names[3]]


def test_solutions_in_order():
    from cubevis.toolbox.calplot.grid_source import CalGridSource, CalView, scan_changes
    from cubevis.toolbox.calplot.panel import panel_data
    tree = synthetic_caltab("G", nant=3, ntime=12, nscan=3, nspw=1, flag_fraction=0.0)
    r = CalTableReader.open(tree)
    s = r.read("phase")
    every = np.unique(s.time)
    assert len(every) == 12
    lines = scan_changes(s, every)
    assert len(lines) == 2 and all(float(x) % 1 == 0.5 for x in lines)
    src = CalGridSource(r, CalView("phase"), time_axis="index")
    assert src.axis_names()[0].startswith("Solution") and src.extent()[0] < 0 < 11 < src.extent()[1]
    assert set(np.unique(src._x)) == set(range(12))
    assert src.render([0], None, (120, 60))[0].spec.x_is_time is False
    import re
    assert re.search(r" \d{2}:\d{2}:\d{2} ", src.probe(0, 5.0, float(src._y[src._cell(0)][5])))
    d = panel_data(r, CalView("phase"), antennas=[0], time_axis="index")
    assert d["x_kind"] == "index" and d["x_label"].startswith("Solution")
    assert sum(1 for c in d["lines"]["color"] if c == "#7f7f7f") == 2
    assert sorted(set(d["pts"]["x"])) == list(range(12))


def test_window_cells_options(tmp_path):
    pytest.importorskip("arcae")
    pytest.importorskip("bokeh")
    from cubevis.toolbox.calplot.cal_plotter import CalPlotter
    from cubevis.xarray.caltab import write_caltab
    g = str(tmp_path / "y.G")
    write_caltab(synthetic_caltab("G", nant=5, seed=8), g)
    p = CalPlotter(g, badge="noise", worst_first=True, time_axis="index")
    st = p.status_text()
    assert "badges: noise, worst first" in st and "solutions in order" in st
    with pytest.raises(ValueError, match="by which statistic"):
        CalPlotter(g, worst_first=True)
    with pytest.raises(ValueError, match="badge="):
        CalPlotter(g, badge="rms")
    r = p.select({"view": 0, "stat": "flagged", "worst": False, "time_axis": "clock"})
    assert "badges: % flagged" in r["status"] and "solutions in order" not in r["status"]
    r = p.select({"view": 0, "stat": "", "worst": False})
    assert "badges" not in r["status"] and p.source.stat is None
