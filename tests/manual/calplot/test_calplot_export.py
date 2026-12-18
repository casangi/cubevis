"""calplot's PNG pages, with no window (slice C1e1, 2026-12-18).

``calplot(caltable, plotfile=...)`` and ``CalPlotter.export_png``
(``toolbox/calplot/export.py``): the file names a template gives
(``{antenna}``, ``{spw}``, ``{page}``, ``{value}``), the pages
``exprange`` picks, that a grid page is the window's Save PNG of the same
page (the same function writes both: ``gridplot.grid_view.write_page``),
that a one-plot view draws every solution ``panel_data`` gives, and that
badges and outlines reach the PNG.  Synthetic tables (arcae, no CASA);
with ``CALTABLES``, the TL016B bandpass too.

The window's Save PNG in a browser against the same page written here:
``calplot_browser_check.py`` (step "pngs").

Run:  python -m pytest test_calplot_export.py -q
"""
from __future__ import annotations

import os
import sys
import warnings

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, os.path.abspath(os.path.join(HERE, "..", "..", "..")))
pytest.importorskip("xarray")
pytest.importorskip("arcae")
pytest.importorskip("matplotlib")
warnings.filterwarnings("ignore")

from PIL import Image                                                         # noqa: E402

from cubevis.toolbox.calplot.cal_plotter import CalPlotter                    # noqa: E402
from cubevis.toolbox.calplot.export import _Namer, panel_png                  # noqa: E402
from cubevis.toolbox.calplot.panel import panel_data                          # noqa: E402
from cubevis.xarray.caltab import synthetic_caltab, write_caltab              # noqa: E402

CALTABLES = os.environ.get("CALTABLES")


@pytest.fixture(scope="module")
def gtable(tmp_path_factory):
    p = str(tmp_path_factory.mktemp("cal") / "syn.G")
    write_caltab(synthetic_caltab("G", nant=7, seed=3), p)
    return p


@pytest.fixture(scope="module")
def ktable(tmp_path_factory):
    p = str(tmp_path_factory.mktemp("cal") / "syn.K")
    write_caltab(synthetic_caltab("K", nant=6, seed=5), p)
    return p


def _pixels(path):
    return np.asarray(Image.open(path).convert("RGBA"))


# ---------------------------------------------------------------------- #
# names                                                                    #
# ---------------------------------------------------------------------- #

def test_names(tmp_path):
    n = _Namer(str(tmp_path / "a"))
    assert n.template.endswith("a.png")                     # .png added
    assert n(page=1, n_files=1, antenna="BR", spw="all").endswith("a.png")
    assert n(page=3, n_files=4, antenna="BR", spw="all").endswith("a_page03.png")
    n = _Namer(str(tmp_path / "p{page}.png"))
    assert n(page=3, n_files=4, antenna="x", spw="0").endswith("p03.png")
    n = _Namer(str(tmp_path / "p{page:03d}.png"))
    assert n(page=3, n_files=4, antenna="x", spw="0").endswith("p003.png")
    n = _Namer(str(tmp_path / "bp.{antenna}.spw{spw}.png"))
    assert n(page=2, n_files=9, antenna="W 08/a", spw="1").endswith("bp.W_08_a.spw1.png")
    n = _Namer(str(tmp_path / "s{spw}.png"))                 # several pages, one window
    assert n(page=2, n_files=2, antenna="x", spw="1").endswith("s1_page02.png")
    with pytest.raises(ValueError, match=r"no field \{ant\}|no field ant"):
        _Namer(str(tmp_path / "{ant}.png"))
    with pytest.raises(ValueError, match="empty"):
        _Namer("  ")


# ---------------------------------------------------------------------- #
# grid pages                                                               #
# ---------------------------------------------------------------------- #

def test_grid_pages_and_exprange(gtable, tmp_path):
    c = CalPlotter(gtable, gridrows=2, gridcols=2)           # 7 antennas: 2 pages
    out = c.export_png(str(tmp_path / "g.png"))
    assert [os.path.basename(p) for p in out] == ["g_page01.png", "g_page02.png"]
    one = c.export_png(str(tmp_path / "c.png"), exprange="current")
    assert isinstance(one, str) and os.path.basename(one) == "c.png"
    two = c.export_png(str(tmp_path / "e{page}.png"), exprange="2-5")   # 3-5 skipped
    assert os.path.basename(two) == "e02.png"
    with pytest.raises(ValueError, match="no page of 2"):
        c.export_png(str(tmp_path / "x.png"), exprange="3")
    with pytest.raises(ValueError, match="dpi"):
        c.export_png(str(tmp_path / "x.png"), dpi=0)


def test_one_antenna_per_page_and_window_per_file(gtable, tmp_path):
    c = CalPlotter(gtable)
    spws = [w.id for w in c.info.spws]
    names = list(c.info.antennas)
    out = c.export_png(str(tmp_path / "a.{antenna}.spw{spw}.png"), exprange="1-2")
    assert [os.path.basename(p) for p in out] == [
        f"a.{a}.spw{w}.png" for w in spws for a in names[:2]]
    assert c.source.spw is None                               # the selection is back
    # a window selected: only it
    c = CalPlotter(gtable, spw=[spws[-1]])
    out = c.export_png(str(tmp_path / "b{spw}.png"))
    assert os.path.basename(out) == f"b{spws[-1]}.png"
    assert c.source.spw == [spws[-1]]


def test_order_follows_the_badge(gtable, tmp_path):
    c = CalPlotter(gtable, badge="noise", worst_first=True)
    out = c.export_png(str(tmp_path / "w.{antenna}.png"), exprange="1")
    worst = c.info.antennas[c.source._ant(0)]
    assert os.path.basename(out) == f"w.{worst}.png"


def test_grid_page_is_the_windows_save(gtable, tmp_path):
    """The headless page and the window's Save PNG of the same page, at
    the same cell size: the same pixels (one function writes both)."""
    pytest.importorskip("bokeh")
    c = CalPlotter(gtable, gridrows=2, gridcols=4, badge="spread")
    c._build()
    rows, cols = 2, 4
    w, h = c.view.frame_for(rows, cols)
    saved = c.view.save({"rows": rows, "cols": cols, "page": 0, "common": True,
                         "w": w, "h": h}, path=str(tmp_path / "saved.png"))["path"]
    head = c.export_png(str(tmp_path / "head.png"), exprange="current", size=(w, h))
    a, b = _pixels(saved), _pixels(head)
    assert a.shape == b.shape and np.array_equal(a, b)


def test_badges_and_outlines_in_the_png(gtable, tmp_path):
    import dataclasses
    from cubevis.toolbox.gridplot.png_export import export_png
    c = CalPlotter(gtable)
    rp = c.source.render([0], c.source.extent(), (200, 140))[0]
    rp = dataclasses.replace(rp, badge="", outline=None)
    plain = export_png([rp], str(tmp_path / "plain.png"), theme="dark")
    marked = export_png([dataclasses.replace(rp, badge="\u03c3 9.7\u00b0", outline="#00ff66")],
                        str(tmp_path / "marked.png"), theme="dark")
    p, m = _pixels(plain), _pixels(marked)
    mark = np.all(np.abs(m[..., :3].astype(int) - [0, 255, 102]) < 30, axis=-1)
    assert mark.sum() > 100 and not np.all(np.abs(p[..., :3].astype(int) - [0, 255, 102])
                                             < 30, axis=-1).any()
    assert p.shape == m.shape and (p != m).any(axis=-1).sum() > mark.sum()   # + the badge


# ---------------------------------------------------------------------- #
# one plot                                                                 #
# ---------------------------------------------------------------------- #

def test_one_plot_view(ktable, tmp_path):
    c = CalPlotter(ktable)                                   # K: delay by antenna, one plot
    assert c.shown.layout == "one"
    out = c.export_png(str(tmp_path / "k.png"))
    assert isinstance(out, str) and Image.open(out).size[0] == 1100
    per = c.export_png(str(tmp_path / "k.{antenna}.png"))    # one antenna each
    assert [os.path.basename(p) for p in per] == [f"k.{a}.png" for a in c.info.antennas]
    with pytest.raises(ValueError, match="no page of 1"):
        c.export_png(str(tmp_path / "k2.png"), exprange="2")


def test_panel_png_draws_every_solution(gtable, tmp_path, monkeypatch):
    """Every point ``panel_data`` gives is drawn, flagged ones as x."""
    import matplotlib.axes
    c = CalPlotter(gtable, show_flagged=True)
    view = [v for v in c.views if v.layout == "one"][0]
    d = panel_data(c.reader, view, show_flagged=True, theme="dark")
    drawn = {"o": 0, "x": 0}
    real = matplotlib.axes.Axes.scatter

    def count(self, x, y, *a, marker=None, **k):
        drawn[marker] += len(x)
        return real(self, x, y, *a, marker=marker, **k)
    monkeypatch.setattr(matplotlib.axes.Axes, "scatter", count)
    panel_png([d], str(tmp_path / "o.png"), theme="dark", footer="<b>t</b> \u00b7 x")
    n_flag = sum(1 for m in d["pts"]["marker"] if m == "x")
    assert drawn["o"] + drawn["x"] == d["n"] > 0 and drawn["x"] == n_flag


# ---------------------------------------------------------------------- #
# the task                                                                 #
# ---------------------------------------------------------------------- #

def test_task_writes_without_a_window(gtable, tmp_path, monkeypatch):
    # the tasks' package loads every task (iclean: astropy, Bokeh), which a
    # bare CASA environment without cubevis's dependencies lacks
    try:
        from cubevis.private.casatasks.calplot import calplot
    except ImportError as exc:
        pytest.skip(f"the tasks need cubevis's dependencies: {exc}")

    def no_window(*a, **k):
        raise AssertionError("a window was opened")
    monkeypatch.setattr(CalPlotter, "_build", no_window)
    out = calplot(gtable, plotfile=str(tmp_path / "t.png"), exprange="current", dpi=150)
    assert os.path.basename(out) == "t.png" and os.path.getsize(out) > 0
    out = calplot.notebook(gtable, plotfile=str(tmp_path / "n.png"), exprange="current")
    assert os.path.basename(out) == "n.png"


@pytest.mark.skipif(not CALTABLES, reason="CALTABLES not set")
def test_tl016b_bandpass_per_antenna_and_window(tmp_path):
    bp = os.path.join(CALTABLES, "tl016b", "tl016b.bpass")
    c = CalPlotter(bp, badge="noise")
    out = c.export_png(str(tmp_path / "bp.{antenna}.spw{spw}.png"), exprange="1")
    assert len(out) == len(c.info.spws)
    sizes = {Image.open(p).size[0] for p in out}
    assert len(sizes) == 1                       # an all-flagged window: the same width
