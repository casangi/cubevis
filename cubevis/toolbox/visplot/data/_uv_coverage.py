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
axis of the panel is a uv-plane axis and channels are averaged over each
whole window (``window_mode``), the frames are built at window level
instead (``XArrayReader._uv_window_frames``): one row per integration,
baseline and window, from UVW and the flags only (no visibility read).

* Time averaging (slice 3): with ``avg_time`` set, one row per time
  window (``time_bins``: as ``_scatter_average.group_rows`` makes them,
  never spanning two scans), baseline and spectral window, at the plain
  mean of the window's per-integration positions over ALL its
  integrations -- flagged ones included, so again flagging moves no
  point.  Drawn when any channel of any of its integrations is drawn;
  ``avg_n`` counts those channel samples.  Before slice 3 a time-averaged
  uv plot fell back to the per-sample read (43 GB on a VLBA session).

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
import pandas as pd

from ..axes import Axis, UV_PLANE_AXES

_C = 299_792_458.0


def window_time(selection):
    """``"off"``, ``"scan"`` or seconds: the time averaging of *selection*
    (``"off"`` when it cannot be read)."""
    from ._scatter_average import normalize_avg_time
    try:
        return normalize_avg_time(getattr(selection, "avg_time", "off"))
    except (TypeError, ValueError):
        return "off"


def time_segments(ds) -> np.ndarray:
    """A scan id per integration of *ds* (scan and field), or without
    scan information a gap-free run id -- ``_scatter_average._time_segments``
    at integration level."""
    from ._scatter_average import _codes, _pair
    t = np.asarray(ds.coords["time"].values, dtype=np.float64)
    if "scan_name" in ds.coords and ds.coords["scan_name"].dims == ("time",):
        seg = _codes(np.asarray(ds.coords["scan_name"].values).astype(str))
        if "field_name" in ds.coords and ds.coords["field_name"].dims == ("time",):
            seg = _pair(seg, _codes(np.asarray(ds.coords["field_name"].values).astype(str)))
        return seg
    if t.size < 2:
        return np.zeros(t.size, np.int64)
    order = np.argsort(t, kind="stable")
    d = np.diff(t[order])
    step = np.median(d[d > 0]) if (d > 0).any() else 0.0
    seg_sorted = np.concatenate([[0], np.cumsum(d > 1.5 * step)]) if step > 0 \
        else np.zeros(t.size, np.int64)
    seg = np.empty(t.size, np.int64)
    seg[order] = seg_sorted
    return seg


def time_bins(ds, avg_time) -> np.ndarray:
    """The time window (0..n-1) of each integration of *ds* for
    *avg_time* (``"scan"`` or seconds): windows of that length from the
    start of each scan, never spanning two (as ``group_rows``)."""
    t = np.asarray(ds.coords["time"].values, dtype=np.float64)
    seg = time_segments(ds)
    keys = [seg]
    if avg_time != "scan":
        t0 = pd.Series(t).groupby(seg).transform("min").to_numpy()
        keys.append(np.floor((t - t0) / float(avg_time) + 1e-9).astype(np.int64))
    frame = pd.DataFrame({f"k{i}": k for i, k in enumerate(keys)})
    return frame.groupby(list(frame.columns), sort=True).ngroup().to_numpy(np.int64)


def bin_mean(values: np.ndarray, bins: np.ndarray, n_bins: int) -> np.ndarray:
    """Mean over each time window of a ``(time, baseline)`` array, over
    its finite entries (NaN where a window has none)."""
    v = np.asarray(values, dtype=np.float64)
    ok = np.isfinite(v)
    tot = np.zeros((n_bins,) + v.shape[1:])
    cnt = np.zeros((n_bins,) + v.shape[1:])
    np.add.at(tot, bins, np.where(ok, v, 0.0))
    np.add.at(cnt, bins, ok.astype(np.float64))
    with np.errstate(invalid="ignore", divide="ignore"):
        return tot / cnt


def bin_sum(values: np.ndarray, bins: np.ndarray, n_bins: int) -> np.ndarray:
    v = np.asarray(values)
    out = np.zeros((n_bins,) + v.shape[1:], dtype=v.dtype)
    np.add.at(out, bins, v)
    return out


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
    # Any time averaging (slice 3): the windows are averaged over time
    # at window level too (time_bins / bin_mean).
    return ac == "all" and at is not None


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
