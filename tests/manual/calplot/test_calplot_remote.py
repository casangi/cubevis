"""calplot with the table on a remote kernel's host (slice C1e3, 2026-12-18).

``CalPlotter(caltable, kernel_name=...)`` / ``calplot(..., kernel_name=...)``
read the table through ``toolbox/calplot/remote.py``: a worker on the
kernel answers ``info`` and ``read``, everything else stays here.  Against
a kernel on this computer (``python3``, the checkout on its PYTHONPATH,
as the remote layer's own tests run it; ``CUBEVIS_TEST_KERNEL`` names
another):

* the wire: arrays packed and unpacked exactly (dtype, shape), ``CalInfo``
  and ``CalSamples`` round trips;
* the remote reader: the same ``info()`` and the same ``read()`` arrays as
  the local reader, options included (another reference antenna, the
  receptors' ratio, unwrapped phase); a measurement set refused with
  the local message; the kernel let go on ``close``;
* the exit test: the same PNG pages local and remote (a grid with badges,
  K's one plot, an overlaid view relative to another antenna), and the
  window's Save PNG… too.

The window in a browser with a remote table: ``calplot_browser_check.py
--kernel python3``.

Run:  python -m pytest test_calplot_remote.py -q
"""
from __future__ import annotations

import os
import sys
import warnings

import numpy as np
import pytest

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))
sys.path.insert(0, ROOT)
pytest.importorskip("xarray")
pytest.importorskip("arcae")
pytest.importorskip("matplotlib")
warnings.filterwarnings("ignore")

from PIL import Image                                                         # noqa: E402

from cubevis.toolbox.calplot import remote as R                               # noqa: E402
from cubevis.toolbox.calplot.reader import CalTableReader                     # noqa: E402
from cubevis.xarray.caltab import synthetic_caltab, write_caltab              # noqa: E402

KERNEL = os.environ.get("CUBEVIS_TEST_KERNEL", "python3")
CALTABLES = os.environ.get("CALTABLES")


def _have_kernel() -> bool:
    try:
        import jupyter_client  # noqa: F401
        from jupyter_client.kernelspec import KernelSpecManager
        return KERNEL in KernelSpecManager().find_kernel_specs()
    except Exception:
        return False


needs_kernel = pytest.mark.skipif(not _have_kernel(), reason=f"no Jupyter kernel {KERNEL!r}")


@pytest.fixture(scope="module", autouse=True)
def _kernel_sees_this_checkout():
    """The kernel imports this checkout's cubevis, as the remote layer's
    tests start theirs (a kernel inherits this process's environment)."""
    old = os.environ.get("PYTHONPATH")
    os.environ["PYTHONPATH"] = ROOT + (os.pathsep + old if old else "")
    yield
    if old is None:
        os.environ.pop("PYTHONPATH", None)
    else:
        os.environ["PYTHONPATH"] = old


@pytest.fixture(scope="module")
def tables(tmp_path_factory):
    d = tmp_path_factory.mktemp("cal")
    out = {}
    for kind, n, seed in (("G", 6, 3), ("K", 5, 5), ("B", 4, 7)):
        p = str(d / f"syn.{kind}")
        write_caltab(synthetic_caltab(kind, nant=n, seed=seed), p)
        out[kind] = p
    return out


@pytest.fixture(scope="module")
def remote_g(tables):
    if not _have_kernel():
        pytest.skip(f"no Jupyter kernel {KERNEL!r}")
    r = R.RemoteCalTableReader(tables["G"], KERNEL)
    yield r
    r.close()


def _same_samples(a, b):
    assert len(a) == len(b) and a.quantity == b.quantity and a.units == b.units
    assert (a.antennas, a.receptors, a.fields, a.scans) == (b.antennas, b.receptors,
                                                            b.fields, b.scans)
    for c in a._COLUMNS:
        x, y = getattr(a, c), getattr(b, c)
        if x is None or y is None:
            assert x is None and y is None, c
            continue
        assert x.dtype == y.dtype and x.shape == y.shape, c
        assert np.array_equal(x, y, equal_nan=True), c


# ---------------------------------------------------------------------- #
# the wire                                                                 #
# ---------------------------------------------------------------------- #

def test_pack():
    for a in (np.arange(7, dtype=np.int64), np.array([True, False]), np.zeros((2, 3), "f4"),
              np.array([np.nan, 1.5]), np.array([], dtype=np.float64)):
        b = R.unpack(R.pack(a))
        assert b.dtype == a.dtype and b.shape == a.shape and np.array_equal(a, b, equal_nan=True)
        b[...] = 0 if b.size else b                           # a writable copy
    assert R.unpack(R.pack(None)) is None
    with pytest.raises(TypeError):
        R.pack(np.array(["a", None], dtype=object))


def test_round_trips(tables):
    import json
    r = CalTableReader.open(tables["G"])
    info = r.info()
    assert R.info_from_wire(json.loads(json.dumps(R.info_to_wire(info)))) == info
    s = r.read("phase", refant=1)
    _same_samples(R.samples_from_wire(json.loads(json.dumps(R.samples_to_wire(s)))), s)


# ---------------------------------------------------------------------- #
# the remote reader                                                        #
# ---------------------------------------------------------------------- #

@needs_kernel
def test_remote_reader_matches_local(tables, remote_g):
    local = CalTableReader.open(tables["G"])
    assert remote_g.info() == local.info()
    assert remote_g.path == os.path.abspath(tables["G"]) and remote_g.host
    for q, kw in (("phase", {}), ("amplitude", {"spw": [0]}), ("phase", {"refant": 2}),
                  ("amplitude", {"receptor_pair": True}), ("phase", {"unwrap": "time"}),
                  ("phase", {"antenna": ["A1"], "time": (0.0, 2e9)})):
        if "antenna" in kw and kw["antenna"][0] not in local.info().antennas:
            kw = dict(kw, antenna=[local.info().antennas[1]])
        _same_samples(remote_g.read(q, **kw), local.read(q, **kw))


@needs_kernel
def test_remote_errors(tables, tmp_path):
    ms = tmp_path / "a.ms"
    ms.mkdir()
    (ms / "table.dat").write_bytes(b"")
    (ms / "table.info").write_text("Type = Measurement Set\nSubType =\n")
    with pytest.raises(ValueError, match=r"visplot\(vis=.*on kernel"):
        R.RemoteCalTableReader(str(ms), KERNEL)
    with pytest.raises(FileNotFoundError, match="no such file.*on kernel"):
        R.RemoteCalTableReader(str(tmp_path / "nothing.G"), KERNEL)


@needs_kernel
def test_close_lets_the_kernel_go(tables):
    r = R.RemoteCalTableReader(tables["K"], KERNEL)
    conn = r.connection
    r.close()
    r.close()                                                 # twice: nothing
    assert getattr(conn, "_closed", True)


# ---------------------------------------------------------------------- #
# the exit test: the same pictures                                          #
# ---------------------------------------------------------------------- #

def _pixels(path):
    return np.asarray(Image.open(path).convert("RGBA"))


@needs_kernel
@pytest.mark.parametrize("kind,kw", [
    ("G", dict(badge="noise", worst_first=True, gridrows=2, gridcols=2)),
    ("K", {}),                                                # one plot: delay by antenna
    ("G", dict(view=2, refant=1)),                            # overlaid, relative to an antenna
    ("B", dict(receptor_pair=True, show_flagged=True)),
])
def test_same_pages_local_and_remote(tables, tmp_path, kind, kw):
    from cubevis.toolbox.calplot.cal_plotter import CalPlotter
    a = CalPlotter(tables[kind], prefs=False, **kw).export_png(str(tmp_path / "l" / "p.png"))
    rp = CalPlotter(tables[kind], prefs=False, kernel_name=KERNEL, **kw)
    try:
        b = rp.export_png(str(tmp_path / "r" / "p.png"))
    finally:
        rp.close()
    a = [a] if isinstance(a, str) else a
    b = [b] if isinstance(b, str) else b
    assert len(a) == len(b)
    for x, y in zip(a, b):
        assert np.array_equal(_pixels(x), _pixels(y)), (x, y)


@needs_kernel
def test_window_save_png_remote(tables, tmp_path):
    from cubevis.toolbox.calplot.cal_plotter import CalPlotter
    msg = {"scope": "all", "rows": 2, "cols": 3, "w": 220, "h": 150, "common": True}
    a = CalPlotter(tables["G"], prefs=False).save_png(dict(msg, pattern=str(tmp_path / "l.png")))
    rp = CalPlotter(tables["G"], prefs=False, kernel_name=KERNEL)
    try:
        assert rp.kernel_name == KERNEL and rp._path == os.path.abspath(tables["G"])
        b = rp.save_png(dict(msg, pattern=str(tmp_path / "r.png")))
    finally:
        rp.close()
    assert a["status"] == b["status"] == "ok"
    assert np.array_equal(_pixels(a["paths"][0]), _pixels(b["paths"][0]))


@needs_kernel
@pytest.mark.skipif(not CALTABLES, reason="CALTABLES not set")
def test_tl016b_fringe_remote(tmp_path):
    from cubevis.toolbox.calplot.cal_plotter import CalPlotter
    gff = os.path.join(CALTABLES, "tl016b", "tl016b.gff")
    kw = dict(prefs=False, view="rate", refant="KP")
    a = CalPlotter(gff, **kw).export_png(str(tmp_path / "l.png"))
    rp = CalPlotter(gff, kernel_name=KERNEL, **kw)
    try:
        b = rp.export_png(str(tmp_path / "r.png"))
    finally:
        rp.close()
    assert np.array_equal(_pixels(a), _pixels(b))
