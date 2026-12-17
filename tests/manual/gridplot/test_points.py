"""``gridplot.points``: markers, lines and error bars drawn into a cell's
image (calplot C1a).

    pytest -q tests/manual/gridplot/test_points.py
"""
from __future__ import annotations

import subprocess
import sys

import numpy as np
import pytest

from cubevis.toolbox.gridplot.points import MARKERS, PointLayer, rasterize, rgba

VP = (0.0, 10.0, 0.0, 10.0)
SIZE = (11, 11)                                  # one pixel per unit


def _line(x, y, **kw):
    kw.setdefault("size", 0)
    return PointLayer(np.asarray(x, float), np.asarray(y, float), "#ff0000", **kw)


def test_imports_nothing_heavy():
    code = ("import sys, cubevis.toolbox.gridplot.points; "
            "print(','.join(m for m in ('bokeh', 'casatools', 'arcae', 'xarray') if m in sys.modules))")
    out = subprocess.run([sys.executable, "-c", code], capture_output=True, text=True, timeout=120)
    assert out.returncode == 0, out.stderr
    assert out.stdout.strip() == ""


def test_rgba_is_abgr():
    assert rgba("#1f77b4") == 0xFFB4771F
    assert rgba("#ff0000", 0.0) == 0x000000FF


def test_shape_transparent_and_row_zero_at_the_bottom():
    img = rasterize([_line([5], [0], line=False, size=0.5)], VP, (11, 7))
    assert img.shape == (7, 11) and img.dtype == np.uint32
    assert img[0, 5] == rgba("#ff0000") and (img != 0).sum() == 1     # y = 0 is row 0


def test_lines_every_pixel():
    img = rasterize([_line([0, 10], [0, 10])], VP, SIZE)
    assert all(img[i, i] for i in range(11))
    img = rasterize([_line([0, 10], [0, 3])], VP, SIZE)
    assert (img != 0).any(axis=0).all()                       # a shallow line: every column


@pytest.mark.parametrize("far", [10.0, 1e3, 1e12])
def test_lines_clipped_from_far_outside(far):
    img = rasterize([_line([-far, far], [5, 5])], VP, SIZE)
    assert (img[5] != 0).sum() == 11 and (img != 0).sum() == 11


def test_line_outside_draws_nothing():
    assert not rasterize([_line([-5, -1], [-5, 20])], VP, SIZE).any()


def test_breaks_and_nan_break_a_line():
    img = rasterize([_line([0, 5, 10], [0, 5, 10], breaks=np.array([False, False, True]))], VP, SIZE)
    assert [int(img[i, i] != 0) for i in range(11)] == [1] * 6 + [0] * 5
    img = rasterize([_line([0, 5, 10], [0, np.nan, 10])], VP, SIZE)
    assert not img.any()                                      # both segments touch the NaN


def test_error_bars():
    img = rasterize([_line([5], [5], err=np.array([2.0]), line=False)], VP, SIZE)
    assert list(np.nonzero(img[:, 5])[0]) == [3, 4, 5, 6, 7] and (img != 0).sum() == 5
    img = rasterize([_line([5], [5], err=np.array([np.nan]), line=False)], VP, SIZE)
    assert not img.any()


@pytest.mark.parametrize("marker", MARKERS)
def test_markers(marker):
    img = rasterize([_line([5], [5], line=False, size=2, marker=marker)], VP, SIZE)
    n = int((img != 0).sum())
    assert img[5, 5] and n == {"circle": 13, "square": 25, "cross": 9, "x": 9}[marker]


def test_later_layers_on_top():
    a = PointLayer(np.array([5.0]), np.array([5.0]), "#ff0000", size=1, line=False)
    b = PointLayer(np.array([5.0]), np.array([5.0]), "#0000ff", size=1, line=False)
    assert rasterize([a, b], VP, SIZE)[5, 5] == rgba("#0000ff")


def test_zero_width_viewport_does_not_fail():
    img = rasterize([_line([1, 2], [3, 3])], (3.0, 3.0, 3.0, 3.0), SIZE)
    assert img.shape == (11, 11)
