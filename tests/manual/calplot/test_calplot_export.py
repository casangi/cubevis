"""calplot's PNG pages, with no window (slice C1e1, 2026-12-18), and the
window's Save PNG… and Save my defaults… (C1e2, the same day).

``calplot(caltable, plotfile=...)`` and ``CalPlotter.export_png``
(``toolbox/calplot/export.py``): the file names a template gives
(``{antenna}``, ``{spw}``, ``{page}``, ``{value}``), the pages
``exprange`` picks, that a grid page is the window's Save PNG of the same
page (the same function writes both: ``gridplot.grid_view.write_page``),
that a one-plot view draws every solution ``panel_data`` gives, that
badges and outlines reach the PNG; C1e2: ``{table}`` and ``{view}``, the
heading, ``CalPlotter.save_png`` (the window's Save PNG…: this page or
all, the window's shape), and the ``calplot`` preferences (theme, PNG
pattern) saved and read back.  Synthetic tables (arcae, no CASA);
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
    assert n(page=3, n_files=4, antenna="BR", spw="all").endswith("a-page03.png")
    n = _Namer(str(tmp_path / "p{page}.png"))
    assert n(page=3, n_files=4, antenna="x", spw="0").endswith("p03.png")
    n = _Namer(str(tmp_path / "p{page:03d}.png"))
    assert n(page=3, n_files=4, antenna="x", spw="0").endswith("p003.png")
    n = _Namer(str(tmp_path / "bp.{antenna}.spw{spw}.png"))
    assert n(page=2, n_files=9, antenna="W 08/a", spw="1").endswith("bp.W_08_a.spw1.png")
    n = _Namer(str(tmp_path / "s{spw}.png"))                 # several pages, one window
    assert n(page=2, n_files=2, antenna="x", spw="1").endswith("s1-page02.png")
    n = _Namer(str(tmp_path / "{table}-plots/{view}-page{page}.png"))
    assert n(page=1, n_files=1, antenna="x", spw="0", table="tl016b.bpass",
             view="amplitude-frequency").endswith("tl016b.bpass-plots/amplitude-frequency-page01.png")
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
    assert [os.path.basename(p) for p in out] == ["g-page01.png", "g-page02.png"]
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
    """The window's Save PNG… of a page and ``plotfile=`` of the same page,
    at the same cell size and shape: the same pixels (one function writes
    both).  In a browser, against the window as it is drawn:
    ``calplot_browser_check.py``, step "pngs"."""
    c = CalPlotter(gtable, gridrows=2, gridcols=4, badge="spread")
    saved = c.save_png({"pattern": str(tmp_path / "saved.png"), "scope": "page", "page": 0,
                        "rows": 2, "cols": 4, "w": 240, "h": 170, "common": True})["paths"][0]
    head = CalPlotter(gtable, gridrows=2, gridcols=4, badge="spread").export_png(
        str(tmp_path / "head.png"), exprange="current", size=(240, 170))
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


# ---------------------------------------------------------------------- #
# C1e2: {table}, {view}, the heading                                       #
# ---------------------------------------------------------------------- #

def test_default_pattern_and_view_slugs(gtable, tmp_path, monkeypatch):
    from cubevis.toolbox.calplot.export import DEFAULT_PATTERN, view_slug
    from cubevis.toolbox.window.prefs import PNG_FIELDS, PREFS
    from cubevis.toolbox.calplot.export import FIELDS
    assert PREFS["calplot"]["png"].default == DEFAULT_PATTERN
    assert tuple(PNG_FIELDS) == tuple(FIELDS)                 # prefs.py keeps a copy
    assert view_slug("Phase against time, antennas overlaid") == "phase-time-overlaid"
    assert view_slug("Delay by antenna") == "delay-antenna"
    monkeypatch.chdir(tmp_path)                               # relative: from the cwd
    c = CalPlotter(gtable, gridrows=2, gridcols=2)
    out = c.export_png(c.png_pattern)
    want = os.path.join(str(tmp_path), "syn.G-plots", view_slug(c.shown.name) + "-page01.png")
    assert out[0] == want and os.path.exists(want)
    # another view: other names, nothing written over
    c2 = CalPlotter(gtable, view=1, gridrows=2, gridcols=2)
    out2 = c2.export_png(c2.png_pattern)
    assert not set(out) & set(out2)


def test_heading(gtable, ktable, tmp_path):
    from cubevis.toolbox.calplot.export import heading
    from cubevis.toolbox.gridplot.png_export import _HEADING_PT
    c = CalPlotter(gtable, spw=[0])
    h = heading(c, spw=0, antenna="A1", page=(2, 3))
    assert h.startswith("syn.G \u2014 G \u00b7 " + c.shown.name) and h.endswith(
        "spw 0 \u00b7 A1 \u00b7 page 2 of 3")
    assert heading(c, page=(1, 1)) == f"syn.G \u2014 G \u00b7 {c.shown.name}"
    # the heading's band: the picture is that much taller, nothing else moves
    from cubevis.toolbox.gridplot.png_export import export_png
    rp = c.source.render([0], c.source.extent(), (200, 140))[0]
    a = export_png([rp], str(tmp_path / "a.png"), theme="dark")
    b = export_png([rp], str(tmp_path / "b.png"), theme="dark", heading="syn.G \u2014 G")
    pa, pb = _pixels(a), _pixels(b)
    band = round(_HEADING_PT * 100 / 72.0)                   # dpi 100
    assert pb.shape[0] - pa.shape[0] == band and pb.shape[1] == pa.shape[1]
    assert np.array_equal(pa, pb[band:])                     # the rest, pixel for pixel
    k = CalPlotter(ktable).export_png(str(tmp_path / "k.png"))
    assert Image.open(k).size[1] > 640                        # one plot: heading and footer


# ---------------------------------------------------------------------- #
# C1e2: the window's Save PNG…                                             #
# ---------------------------------------------------------------------- #

def test_save_png_page_and_all(gtable, tmp_path):
    c = CalPlotter(gtable)                                    # 7 antennas
    base = {"pattern": str(tmp_path / "w-{page}.png"), "rows": 2, "cols": 2,
            "w": 200, "h": 140, "common": True, "viewport": None}
    r = c.save_png(dict(base, scope="page", page=1))          # the second page
    assert r["status"] == "ok" and [os.path.basename(p) for p in r["paths"]] == ["w-02.png"]
    assert r["message"] == "Saved " + r["paths"][0]
    r = c.save_png(dict(base, scope="all", page=0))
    assert [os.path.basename(p) for p in r["paths"]] == ["w-01.png", "w-02.png"]
    assert r["message"].startswith(f"Saved 2 files in {tmp_path}")
    # {antenna}, this page: a file for each antenna on it
    r = c.save_png(dict(base, scope="page", page=1, pattern=str(tmp_path / "a-{antenna}.png")))
    assert [os.path.basename(p) for p in r["paths"]] == [
        f"a-{a}.png" for a in c.info.antennas[4:7]]
    assert c.png_pattern.endswith("a-{antenna}.png")          # the field, as last used
    r = c.save_png(dict(base, pattern=str(tmp_path / "{nope}.png")))
    assert r["status"] == "error" and "no field" in r["message"] and r["paths"] == []


def test_save_png_of_an_opened_cell(gtable, tmp_path):
    c = CalPlotter(gtable)
    c.select({"drill": True, "antennas": [2]})
    r = c.save_png({"pattern": str(tmp_path / "cell.png"), "scope": "page"})
    assert r["status"] == "ok"
    pix = _pixels(r["paths"][0])
    assert pix.shape[1] == 1100                              # one plot, the panel's size


# ---------------------------------------------------------------------- #
# C1e2: Save my defaults…                                                   #
# ---------------------------------------------------------------------- #

def test_save_my_defaults(gtable, tmp_path):
    import json
    from cubevis.toolbox.window.prefs import PrefError
    f = tmp_path / "p.json"
    c = CalPlotter(gtable, theme="light", prefs=False)
    assert c.png_pattern == "{table}-plots/{view}-page{page}.png"
    written = c.save_prefs(str(f), png="out/{table}-{antenna}.png")
    data = json.loads(f.read_text())
    assert written == str(f) and data["calplot"] == {"theme": "light",
                                                     "png": "out/{table}-{antenna}.png"}
    assert "app" not in data                                 # only calplot's group
    # read back: the theme and the pattern; an argument still wins
    d = CalPlotter(gtable, prefs=str(f))
    assert d._theme == "light" and d.png_pattern == "out/{table}-{antenna}.png"
    assert CalPlotter(gtable, prefs=str(f), theme="dark")._theme == "dark"
    # what equals the layer below is not written
    e = CalPlotter(gtable, prefs=False)
    e.save_prefs(str(tmp_path / "q.json"))
    q = json.loads((tmp_path / "q.json").read_text())
    assert "calplot" not in q
    with pytest.raises(PrefError, match="no field"):
        e.save_prefs(str(tmp_path / "r.json"), png="{tabl}.png")
    # A1a: the Flag reaches in use are saved too, and are the next default
    g = CalPlotter(gtable, prefs=False, flag_reach="channels,receptors")
    g.save_prefs(str(tmp_path / "s.json"))
    assert json.loads((tmp_path / "s.json").read_text())["calplot"]["flag_reach"] == \
        ["receptors", "channels"]
    assert CalPlotter(gtable, prefs=str(tmp_path / "s.json")).flags.reach == \
        ("receptors", "channels")
    assert CalPlotter(gtable, prefs=str(tmp_path / "s.json"), flag_reach="").flags.reach == ()
    with pytest.raises(PrefError, match="directory"):
        e.save_prefs(str(tmp_path))


def test_save_my_defaults_handler(gtable, tmp_path):
    import asyncio
    c = CalPlotter(gtable, prefs=False)
    r = asyncio.run(c._handle_save_prefs({"path": str(tmp_path / "x.json"),
                                          "png": "{table}.png"}))
    assert r["status"] == "ok" and r["path"] == str(tmp_path / "x.json")
    assert "prefs=" in r["message"]                          # not a file read unnamed
    assert c.png_pattern == "{table}.png"
    r = asyncio.run(c._handle_save_prefs({"path": str(tmp_path), "png": None}))
    assert r["status"] == "error" and "directory" in r["message"]
