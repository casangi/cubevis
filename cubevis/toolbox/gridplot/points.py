"""points.py -- markers, lines and error bars drawn into a cell's RGBA image.

The grid's cells are images made on the Python side (plan decision 1,
2026-11-10): what makes 64 cells cheap, and the PNG pages the same as the
screen.  visplot's cells come from Datashader, which shades density; a
calibration table's cells need what it does not draw -- **markers of a
fixed size, lines joining solutions in time order (broken at gaps), and
error bars** -- for tens to thousands of points, where density shading
adds nothing (``devel/notes/drs/calplot/calplot_c1_proposal.md`` 4.2).

``rasterize(layers, viewport, size)`` draws them: each ``PointLayer`` in
one color, in order (lines, then error bars, then markers, so a later
layer's markers sit on top of an earlier one's).  The image is the grid's:
``(height, width)`` ``uint32`` RGBA (ABGR byte order, as Bokeh's
``image_rgba`` reads it), row 0 at the bottom, transparent where nothing
is drawn.  Plain numpy, no antialiasing: one pixel wide lines and stamped
markers, drawn exactly where the cell's axes say.

Nothing here imports Bokeh or a data backend.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

import numpy as np

__all__ = ["PointLayer", "rasterize", "rgba", "MARKERS"]

#: (x0, x1, y0, y1), data coordinates
Viewport = Tuple[float, float, float, float]

MARKERS = ("circle", "square", "cross", "x")


def rgba(color: str, alpha: float = 1.0) -> int:
    """``"#rrggbb"`` as the image's uint32 (ABGR)."""
    c = color.lstrip("#")
    r, g, b = int(c[0:2], 16), int(c[2:4], 16), int(c[4:6], 16)
    a = int(round(max(0.0, min(1.0, alpha)) * 255))
    return (a << 24) | (b << 16) | (g << 8) | r


@dataclass
class PointLayer:
    """Points of one color.

    ``x``, ``y``: data coordinates (NaN: not drawn, and a line breaks
    there).  ``err``: half-length of a vertical error bar per point (NaN
    or None: none).  ``breaks``: True at *i* where the line from point
    *i - 1* to *i* is not drawn (a gap); lines join points in the order
    given.  ``marker``: one of ``MARKERS``; ``size``: its radius, px
    (0: no marker).  ``line``: join the points.
    """
    x: np.ndarray
    y: np.ndarray
    color: str
    err: Optional[np.ndarray] = None
    breaks: Optional[np.ndarray] = None
    marker: str = "circle"
    size: float = 2.5
    line: bool = True


def _stamp(marker: str, size: float) -> Tuple[np.ndarray, np.ndarray]:
    """Pixel offsets (dx, dy) of a marker."""
    r = max(0.0, float(size))
    n = int(np.ceil(r))
    dy, dx = np.mgrid[-n:n + 1, -n:n + 1]
    if marker == "square":
        keep = (np.abs(dx) <= r) & (np.abs(dy) <= r)
    elif marker == "cross":
        keep = ((dx == 0) | (dy == 0)) & (np.maximum(np.abs(dx), np.abs(dy)) <= r)
    elif marker == "x":
        keep = (np.abs(dx) == np.abs(dy)) & (np.abs(dx) <= r)
    else:
        keep = dx * dx + dy * dy <= r * r + 0.5
    return dx[keep].astype(np.int64), dy[keep].astype(np.int64)


def _clip(ax, ay, bx, by, w, h):
    """Segments a -> b (pixel coordinates) clipped to the image
    (Liang-Barsky, all at once): the clipped ends and which survive."""
    dx, dy = bx - ax, by - ay
    t0 = np.zeros_like(ax)
    t1 = np.ones_like(ax)
    keep = np.ones(ax.shape, bool)
    lo = -0.5
    for p, q in ((-dx, ax - lo), (dx, (w - 0.5) - ax), (-dy, ay - lo), (dy, (h - 0.5) - ay)):
        par = p == 0
        keep &= ~(par & (q < 0))
        with np.errstate(divide="ignore", invalid="ignore"):
            r = np.where(par, 0.0, q / np.where(par, 1.0, p))
        t0 = np.where(~par & (p < 0), np.maximum(t0, r), t0)
        t1 = np.where(~par & (p > 0), np.minimum(t1, r), t1)
    keep &= t0 <= t1
    return ax + t0 * dx, ay + t0 * dy, ax + t1 * dx, ay + t1 * dy, keep


def _pixel(v):
    """The pixel a coordinate falls in (halves up: ``np.rint`` rounds them
    to even, which skips every other pixel of a line sampled on them)."""
    return np.floor(np.asarray(v) + 0.5).astype(np.int64)


def _segments(img, ax, ay, bx, by, value):
    """One-pixel lines a -> b into *img* (pixel coordinates)."""
    h, w = img.shape
    ok = np.isfinite(ax) & np.isfinite(ay) & np.isfinite(bx) & np.isfinite(by)
    ax, ay, bx, by = ax[ok], ay[ok], bx[ok], by[ok]
    if ax.size == 0:
        return
    ax, ay, bx, by, keep = _clip(ax, ay, bx, by, w, h)
    ax, ay, bx, by = ax[keep], ay[keep], bx[keep], by[keep]
    if ax.size == 0:
        return
    n = (np.ceil(np.maximum(np.abs(bx - ax), np.abs(by - ay))).astype(np.int64) + 1)
    seg = np.repeat(np.arange(ax.size), n)
    start = np.repeat(np.cumsum(n) - n, n)
    k = np.arange(seg.size) - start
    t = k / np.maximum(n[seg] - 1, 1)
    px = _pixel(ax[seg] + t * (bx[seg] - ax[seg]))
    py = _pixel(ay[seg] + t * (by[seg] - ay[seg]))
    inside = (px >= 0) & (px < w) & (py >= 0) & (py < h)
    img[py[inside], px[inside]] = value


def rasterize(layers: Sequence[PointLayer], viewport: Viewport,
              size: Tuple[int, int]) -> np.ndarray:
    """*layers* drawn over *viewport* into a ``size`` (width, height)
    image; see the module docstring."""
    w, h = max(1, int(size[0])), max(1, int(size[1]))
    img = np.zeros((h, w), np.uint32)
    x0, x1, y0, y1 = (float(v) for v in viewport)
    sx = (w - 1) / (x1 - x0) if x1 != x0 else 0.0
    sy = (h - 1) / (y1 - y0) if y1 != y0 else 0.0

    def px(x):
        return (np.asarray(x, np.float64) - x0) * sx

    def py(y):
        return (np.asarray(y, np.float64) - y0) * sy

    for layer in layers:
        value = np.uint32(rgba(layer.color))
        x, y = px(layer.x), py(layer.y)
        if layer.line and x.size > 1:
            joined = np.ones(x.size - 1, bool)
            if layer.breaks is not None:
                joined &= ~np.asarray(layer.breaks, bool)[1:]
            _segments(img, x[:-1][joined], y[:-1][joined], x[1:][joined], y[1:][joined], value)
        if layer.err is not None:
            e = np.abs(np.asarray(layer.err, np.float64)) * abs(sy)
            has = np.isfinite(e) & (e > 0)
            _segments(img, x[has], y[has] - e[has], x[has], y[has] + e[has], value)
        if layer.size > 0 and x.size:
            ok = np.isfinite(x) & np.isfinite(y)
            cx, cy = _pixel(x[ok]), _pixel(y[ok])
            dx, dy = _stamp(layer.marker, layer.size)
            qx = (cx[:, None] + dx[None, :]).ravel()
            qy = (cy[:, None] + dy[None, :]).ravel()
            inside = (qx >= 0) & (qx < w) & (qy >= 0) & (qy < h)
            img[qy[inside], qx[inside]] = value
    return img
