"""
uv coverage: mirror points and the window-level read (uvcoverage slice 2,
2026-12).

Two things a scatter of V against U needs that no other scatter does.

**Mirror points.**  A visibility measured at (u, v) also gives the one at
(-u, -v) (its complex conjugate), and imaging uses both: AstroVIPER's
weight gridder adds every weight at a sample's cell and at its conjugate
cell.  So the coverage the imager works with is symmetric, and a uv plot
draws each point twice by default (``SelectionSpec.uv_mirror``; AIPS
UVPLT and Miriad ``uvplt axis=uc,vc`` do; plotms and difmap draw only the
measured half).  A mirror point is the SAME visibility, not another one:
it is appended at render time (``mirror_frame``), after every cache, and
the flag and probe paths test a box against (x, y) and (-x, -y) of the
same sample (``box_hit``) -- so a box drawn round a mirror point flags the
visibility it mirrors, and counts never double.

**The window-level read.**  The per-sample scatter frames hold one row per
time x baseline x channel x correlation: for a whole VLBA session (10
stations, ~2,700 integrations, 4 x 128 channels) ~62 M rows per
correlation, which the scatter memory guard refuses, although a uv plot
with each window's channels averaged draws ~0.5 M points.  When every
axis of the panel is a uv-plane axis, channels are averaged over each
whole window and time is not averaged (``window_mode``), the frames are
built at window level instead (``XArrayReader._uv_window_frames``): one
row per integration, baseline and window, from UVW and the flags only (no
visibility read).

* Position: at the mean frequency of the window's *selected* channels, so
  flagging moves no point (difmap draws one point per IF at the mean of
  the selected channels).
* Drawn when any of its channels is drawn in the current flag view
  (``XArrayReader._flag_mask``): "effective" hides a point once all its
  channels are flagged; "flagged" (Show flagged data) draws it while any
  channel is flagged; pending and proposal overlays alike.
* Flag boxes and InfoTool take the general (MS) path, where
  ``flag_engine._scatter_layer_masks`` tests each window's position and
  spreads the hit over the window's channels: Flag takes the window's
  unflagged channels, Unflag its flagged ones.
"""
from __future__ import annotations

from typing import Iterable

import numpy as np

from ..axes import Axis, UV_PLANE_AXES

_C = 299_792_458.0


def uv_pair(xaxis, y_axes: Iterable) -> bool:
    """Is every axis of the panel a uv-plane axis (X and every layer's Y)?"""
    ys = list(y_axes)
    return xaxis in UV_PLANE_AXES and bool(ys) and all(y in UV_PLANE_AXES for y in ys)


def mirror_on(xaxis, y_axes: Iterable, selection) -> bool:
    """Draw the mirror points: a uv pair and ``selection.uv_mirror``."""
    return uv_pair(xaxis, y_axes) and bool(getattr(selection, "uv_mirror", True))


def window_mode(xaxis, y_axes: Iterable, selection) -> bool:
    """Build the frames at window level (see the module docstring)."""
    if not uv_pair(xaxis, y_axes):
        return False
    from ._scatter_average import normalize_avg_chan, normalize_avg_time
    try:
        ac = normalize_avg_chan(getattr(selection, "avg_chan", "off"))
        at = normalize_avg_time(getattr(selection, "avg_time", "off"))
    except (TypeError, ValueError):
        return False
    return ac == "all" and at == "off"


def box_hit(x, y, xr_, yr_, mirror: bool) -> np.ndarray:
    """Samples whose drawn (x, y) -- or, with *mirror*, (-x, -y) -- lies in
    the box ``xr_ x yr_``."""
    x = np.asarray(x, dtype=np.float64)
    y = np.asarray(y, dtype=np.float64)
    with np.errstate(invalid="ignore"):
        ok = np.isfinite(x) & np.isfinite(y)
        m = (x >= xr_[0]) & (x <= xr_[1]) & (y >= yr_[0]) & (y <= yr_[1])
        if mirror:
            m |= (-x >= xr_[0]) & (-x <= xr_[1]) & (-y >= yr_[0]) & (-y <= yr_[1])
    return ok & m


def mirror_frame(df):
    """*df* with its mirror points appended (x, y negated, every other
    column -- identity, colors -- the same).  A new frame: the cached one
    is never written into."""
    import pandas as pd
    if df is None or len(df) == 0 or "x" not in df.columns or "y" not in df.columns:
        return df
    mirror = df.assign(x=-df["x"].to_numpy(), y=-df["y"].to_numpy())
    out = pd.concat([df, mirror], ignore_index=True, copy=False)
    out.attrs = {}
    return out


def window_values(backend, ds, axis: Axis, bdim: str) -> np.ndarray:
    """U or V of each (time, baseline) of partition *ds* at the mean
    frequency of its selected channels: metres for ``Axis.U`` / ``V``,
    wavelengths for ``Axis.U_LAMBDA`` / ``V_LAMBDA``."""
    metres = Axis.U if axis in (Axis.U, Axis.U_LAMBDA) else Axis.V
    v = backend._uv_plane(ds, metres)
    v = np.asarray(v.transpose("time", bdim).values, dtype=np.float64)
    if axis in (Axis.U_LAMBDA, Axis.V_LAMBDA):
        v = v * (window_frequency(ds) / _C)
    return v


def window_frequency(ds) -> float:
    """Mean frequency of the selected channels of partition *ds* (Hz)."""
    return float(np.mean(np.asarray(ds.coords["frequency"].values, dtype=np.float64)))


def equal_scale_ranges(x_range, y_range, width: int, height: int):
    """Ranges for a uv plot: centred on (0, 0), covering *x_range* and
    *y_range* (and their mirror), with one unit the same number of pixels
    on both axes of a *width* x *height* frame."""
    r = max(abs(float(v)) for v in (*x_range, *y_range))
    if not np.isfinite(r) or r <= 0:
        r = 1.0
    r *= 1.02                                   # a margin round the outermost track
    w, h = max(int(width or 1), 1), max(int(height or 1), 1)
    hx, hy = r * w / min(w, h), r * h / min(w, h)
    return (-hx, hx), (-hy, hy)
