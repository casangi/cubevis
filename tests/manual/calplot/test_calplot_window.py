"""calplot's window without a browser (slice C1b): what ``CalPlotter``
accepts, what its selection handler does, the cal-table detection, the
grid source's antenna subset, and the task's entry point.

Synthetic tables written as CASA tables (``write_caltab``: needs arcae, no
CASA); with ``CALTABLES``, the TL016B gain-fringe table too.  The window
in a browser: ``calplot_browser_check.py``.
"""
from __future__ import annotations

import os
import sys
import warnings

import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..", "..")))
pytest.importorskip("xarray")
pytest.importorskip("arcae")
pytest.importorskip("bokeh")
warnings.filterwarnings("ignore")

from cubevis.toolbox.calplot.cal_plotter import CalPlotter, _grid_shape        # noqa: E402
from cubevis.toolbox.calplot.grid_source import CalGridSource, default_views    # noqa: E402
from cubevis.toolbox.calplot.reader import CalTableReader                       # noqa: E402
from cubevis.toolbox.visplot.data_format import (CALTABLE, CALZARR,             # noqa: E402
                                                 caltable_type, check_caltable,
                                                 detect_data_format)
from cubevis.xarray.caltab import synthetic_caltab, write_caltab                # noqa: E402

CALTABLES = os.environ.get("CALTABLES")
GFF = os.path.join(CALTABLES, "tl016b", "tl016b.gff") if CALTABLES else ""


@pytest.fixture(scope="module")
def gtable(tmp_path_factory):
    p = str(tmp_path_factory.mktemp("cal") / "syn.G")
    write_caltab(synthetic_caltab("G", nant=7, seed=3), p)
    return p


@pytest.fixture(scope="module")
def ftable(tmp_path_factory):
    p = str(tmp_path_factory.mktemp("cal") / "syn.fringe")
    write_caltab(synthetic_caltab("Fringe", nant=5, seed=4), p)
    return p


# ---------------------------------------------------------------------- #
# Detection                                                                #
# ---------------------------------------------------------------------- #

def test_detection(gtable, tmp_path):
    assert caltable_type(gtable) == "G Jones"
    assert check_caltable(gtable) == CALTABLE
    assert check_caltable(gtable + "/") == CALTABLE
    with pytest.raises(ValueError, match=r"calplot\(caltable="):
        detect_data_format(gtable)
    z = tmp_path / "t.zarr"
    z.mkdir()
    (z / "zarr.json").write_text("{}")
    assert check_caltable(str(z)) == CALZARR
    ms = tmp_path / "a.ms"
    ms.mkdir()
    (ms / "table.dat").write_bytes(b"")
    (ms / "table.info").write_text("Type = Measurement Set\nSubType =\n")
    assert caltable_type(str(ms)) is None
    with pytest.raises(ValueError, match=r"visplot\(vis="):
        check_caltable(str(ms))
    (tmp_path / "c.tgz").write_bytes(b"x")
    with pytest.raises(ValueError, match="archive"):
        check_caltable(str(tmp_path / "c.tgz"))
    with pytest.raises(FileNotFoundError):
        check_caltable(str(tmp_path / "nope"))
    with pytest.raises(ValueError, match="empty"):
        check_caltable("")


# ---------------------------------------------------------------------- #
# The source: a subset of antennas, changed in place                      #
# ---------------------------------------------------------------------- #

def test_source_antenna_subset(gtable):
    r = CalTableReader.open(gtable)
    ants = list(r.info().antennas)
    s = CalGridSource(r, antennas=[3, 1])
    assert s.labels() == [ants[3], ants[1]]
    full = CalGridSource(r)
    a = s.render([0], None, (60, 40))[0]
    b = full.render([3], None, (60, 40))[0]
    assert a.spec.title == ants[3] and (a.image == b.image).all()
    assert s.probe(0, *a.viewport[0::2]).startswith(ants[3])
    with pytest.raises(ValueError):
        CalGridSource(r, antennas=[99])


def test_source_set(gtable):
    r = CalTableReader.open(gtable)
    views = default_views(r.info())
    s = CalGridSource(r)
    before = s.samples
    assert not s.set(antennas=None)                       # all already
    assert s.set(antennas=[2]) and s.samples is before    # no read again
    assert s.labels() == [r.info().antennas[2]]
    assert s.set(view=views[1]) and s.samples is not before
    assert s.view == views[1]
    ids = [w.id for w in r.info().spws]
    if len(ids) > 1:
        assert s.set(spw=[ids[1]]) and set(s.samples.spw) == {ids[1]}
        assert s.set(spw=ids) and s.spw is None           # every window: all
    assert s.set(theme="dark") and s.theme == "dark"
    assert not s.set(theme="dark")


# ---------------------------------------------------------------------- #
# The window's arguments and its selection handler                         #
# ---------------------------------------------------------------------- #

def test_grid_shape():
    assert _grid_shape(1) == (1, 1)
    assert _grid_shape(10) == (3, 4)
    assert _grid_shape(27) == (5, 6)
    assert _grid_shape(64) == (6, 6)


def test_arguments(ftable):
    p = CalPlotter(ftable)
    names = [v.name for v in p.views]
    assert p.source.view == p.views[0]
    assert CalPlotter(ftable, view=1).source.view == p.views[1]
    assert CalPlotter(ftable, view="rate").source.view.quantity == "rate"
    assert CalPlotter(ftable, view=names[2].upper()).source.view == p.views[2]
    with pytest.raises(ValueError, match="views 0 to"):
        CalPlotter(ftable, view=99)
    with pytest.raises(ValueError, match="Fringe table has"):
        CalPlotter(ftable, view="tsys")
    ants = list(p.info.antennas)
    q = CalPlotter(ftable, antenna=f"{ants[1]},{ants[0]}", spw=str(p.info.spws[0].id))
    assert q.source.antennas == [1, 0] and q.source.spw == [p.info.spws[0].id]
    assert CalPlotter(ftable, antenna=[2]).source.antennas == [2]
    with pytest.raises(ValueError, match="no antenna"):
        CalPlotter(ftable, antenna="XX")
    with pytest.raises(ValueError, match="no window"):
        CalPlotter(ftable, spw=[99])
    with pytest.raises(FileNotFoundError):
        CalPlotter(ftable + ".nope")


def test_select(ftable):
    p = CalPlotter(ftable)
    ants = list(p.info.antennas)
    r = p.select({"view": 1, "spw": [0], "antennas": [2]})
    assert r["n"] == 1 and p.source.view == p.views[1]
    assert ants[2] in r["status"] and p.views[1].name in r["status"]
    assert p.source.spw == [p.info.spws[0].id]
    r = p.select({"view": 0, "spw": [], "antennas": []})
    assert r["n"] == len(ants) and p.source.spw is None
    assert f"{len(ants)} antennas" in r["status"]
    r = p.select({"view": 0, "show_flagged": True})
    assert p.source.show_flagged and "flagged shown" in r["status"]
    assert "error" in p.select({"view": "x"})


def test_window_builds(ftable):
    from uuid import uuid4
    from cubevis import exe
    p = CalPlotter(ftable, theme="light")
    ac, task = p(exe.Context(exe.Mode.SYNC), uuid4())
    names = [d for _, _, d in ac.init_scripts]
    for want in ("grid view", "drawers", "calplot selection", "what is plotted (toolbar)",
                 "calplot keys", "theme at start"):
        assert want in names
    m = p._models
    assert m["view_rg"].labels == [v.name for v in p.views]
    assert m["ant_cbg"].labels == list(p.info.antennas)
    assert set(m["chips"]) == {"view", "spw", "antenna"}
    assert m["theme_btn"].active                         # light
    assert p.set_theme("dark") == {"status": "ok"} and p.source.theme == "dark"


def test_task_entry_point():
    import cubevis
    from cubevis.private.casatasks.calplot import calplot
    assert cubevis.calplot is calplot
    assert "caltable" in (calplot.__doc__ or "")


@pytest.mark.skipif(not (GFF and os.path.isdir(GFF)),
                    reason="set CALTABLES; $CALTABLES/tl016b from the TL016B tables")
def test_tl016b_status():
    p = CalPlotter(GFF)
    assert p.status_text().startswith("<b>tl016b.gff</b> \u00b7 Fringe \u00b7 Delay against time")
    assert p.select({"antennas": [0]})["n"] == 1
