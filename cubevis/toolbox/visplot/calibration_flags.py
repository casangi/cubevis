"""calibration_flags.py
=======================
Data flagged by their calibration solutions (stage A1c, 2026-12-29).

``applycal`` (``applymode='calflag'``, CASA's default and what the scratch
copy uses) flags every sample whose solution is flagged or missing.  In
the scratch MS those flags are mixed with the user's own: its FLAG column
is the user's MS's FLAG *or* the solutions' flags.  visplot keeps them
apart:

* the user's flags are the user's MS's, and they are what visplot shows
  as flagged, what an Unflag box aims at and what a Write writes;
* the samples flagged only by their solutions (:class:`SolutionFlags`)
  are never data, never written to the MS and never unflagged here --
  they change when the solutions change (calplot) -- and with "Show
  flagged data" on they are drawn in a color of their own
  (``flag_view="calflag"``).

:func:`solution_flags` finds them once, when a scratch MS is made: it
reads the FLAG of the scratch MS's flagged rows and of the same rows of
the user's MS (rows matched by time, antenna names and window -- the
scratch copy may renumber), and keeps the differences.  They are usually
few, so they are kept sparsely, a row at a time.

Reading is arcae's (no CASA).
"""
from __future__ import annotations

import logging
import os
from dataclasses import dataclass, field
from typing import Optional

import numpy as np

log = logging.getLogger(__name__)

#: rows read at a time
CHUNK = 200_000
#: times within this (s) are the same integration
TIME_TOL = 1e-3
#: MJD seconds (the MS's TIME) less Unix seconds (xarray-ms's time)
MJD_UNIX = 3506716800.0


@dataclass
class _Window:
    """The solution flags of one spectral window of the scratch MS."""
    freqs: np.ndarray                      # its channels' frequencies (Hz)
    corrs: list                            # its correlations, in FLAG order
    times: np.ndarray = field(default_factory=lambda: np.zeros(0))
    ant1: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=object))
    ant2: np.ndarray = field(default_factory=lambda: np.zeros(0, dtype=object))
    flags: np.ndarray = field(default_factory=lambda: np.zeros((0, 0, 0), bool))


class SolutionFlags:
    """The samples of a scratch MS flagged only by their solutions."""

    def __init__(self, windows: Optional[dict] = None) -> None:
        self.windows: dict = windows or {}            # {spw id: _Window}

    @property
    def nsamples(self) -> int:
        return int(sum(int(w.flags.sum()) for w in self.windows.values()))

    def __bool__(self) -> bool:
        return any(w.flags.size and w.flags.any() for w in self.windows.values())

    def _window_of(self, freqs: np.ndarray):
        """The window whose channels *freqs* (a partition's, maybe a part
        of them) are, and their channel numbers; or (None, None)."""
        if freqs.size == 0:
            return None, None
        for w in self.windows.values():
            if not w.flags.size:
                continue
            idx = np.searchsorted(w.freqs, freqs) if np.all(np.diff(w.freqs) > 0) else None
            if idx is None:
                order = np.argsort(w.freqs)
                pos = np.clip(np.searchsorted(w.freqs[order], freqs), 0, len(order) - 1)
                idx = order[pos]
            idx = np.clip(idx, 0, len(w.freqs) - 1)
            if np.allclose(w.freqs[idx], freqs, rtol=1e-9, atol=1.0):
                return w, idx
        return None, None

    def mask_for(self, ds, bdim: str = "baseline_id"):
        """A boolean DataArray shaped as *ds*'s FLAG: True where the sample
        is flagged by its solution only; None when none of *ds* is."""
        if not self:
            return None
        import xarray as xr
        try:
            freqs = np.asarray(ds.coords["frequency"].values, dtype=np.float64)
        except KeyError:
            return None
        w, chans = self._window_of(freqs)
        if w is None:
            return None
        times = np.asarray(ds.coords["time"].values, dtype=np.float64)
        order = np.argsort(times)
        st = times[order]
        wt = _as_ds_time(w.times, ds)
        pos = np.clip(np.searchsorted(st, wt), 0, max(len(st) - 1, 0))
        ok = np.abs(st[pos] - wt) <= TIME_TOL if len(st) else np.zeros(len(wt), bool)
        if not ok.any():
            return None
        try:
            a1 = [str(a) for a in ds.coords["baseline_antenna1_name"].values]
            a2 = [str(a) for a in ds.coords["baseline_antenna2_name"].values]
        except KeyError:
            return None
        bl = {(x, y): i for i, (x, y) in enumerate(zip(a1, a2))}
        pols = [str(p) for p in ds.coords["polarization"].values]
        pidx = [w.corrs.index(p) if p in w.corrs else -1 for p in pols]
        flag = ds["FLAG"]
        dims = list(flag.dims)
        shape = [flag.sizes[d] for d in dims]
        out = np.zeros((len(times), len(a1), len(freqs), len(pols)), dtype=bool)
        hit = False
        for k in np.nonzero(ok)[0]:
            b = bl.get((w.ant1[k], w.ant2[k]))
            if b is None:
                b = bl.get((w.ant2[k], w.ant1[k]))
            if b is None:
                continue
            row = w.flags[k][chans]                       # (chan, corr)
            for j, pj in enumerate(pidx):
                if pj >= 0:
                    out[order[pos[k]], b, :, j] |= row[:, pj]
            hit = True
        if not hit or not out.any():
            return None
        canon = ("time", bdim, "frequency", "polarization")
        arr = xr.DataArray(out, dims=canon, coords={d: flag.coords[d] for d in canon
                                                     if d in flag.coords})
        arr = arr.transpose(*dims)
        assert list(arr.shape) == shape
        return arr


def _as_ds_time(mjd_s: np.ndarray, ds) -> np.ndarray:
    """MS times (MJD seconds) in *ds*'s time coordinate's scale: xarray-ms
    gives Unix seconds (``format: unix``)."""
    fmt = str(ds.coords["time"].attrs.get("format", "")).lower()
    if fmt == "unix" or (not fmt and ds.sizes.get("time", 0)
                         and float(ds.coords["time"].values[0]) < 4e9 < float(mjd_s[0])):
        return mjd_s - MJD_UNIX
    return mjd_s


# ---------------------------------------------------------------------- #
# Finding them                                                             #
# ---------------------------------------------------------------------- #

def _sub(path, name, cols):
    from cubevis.xarray import _arcae_util as au
    t = au.open_table(f"{path}::{name}")
    try:
        return {c: (t.getcol(c) if c != "CHAN_FREQ" and c != "CORR_TYPE"
                    else [np.asarray(x) for x in _ragged(t, c)]) for c in cols}
    finally:
        t.close()


def _ragged(t, col):
    """A column whose cells may differ in size (CHAN_FREQ), a row at a time."""
    n = t.nrow()
    return [np.asarray(t.getcol(col, index=(np.array([i], dtype=np.int64),)))[0]
            for i in range(n)]


#: CASA's Stokes enumeration, for CORR_TYPE (the ones visibilities use)
_STOKES = {1: "I", 2: "Q", 3: "U", 4: "V", 5: "RR", 6: "RL", 7: "LR", 8: "LL",
           9: "XX", 10: "XY", 11: "YX", 12: "YY"}


def _layout(path):
    """Per DATA_DESC_ID: (spw id, chan freqs, correlations); and antenna names."""
    dd = _sub(path, "DATA_DESCRIPTION", ["SPECTRAL_WINDOW_ID", "POLARIZATION_ID"])
    spw = _sub(path, "SPECTRAL_WINDOW", ["CHAN_FREQ"])
    pol = _sub(path, "POLARIZATION", ["CORR_TYPE"])
    ant = _sub(path, "ANTENNA", ["NAME"])
    out = {}
    for d, (s, p) in enumerate(zip(np.asarray(dd["SPECTRAL_WINDOW_ID"]),
                                   np.asarray(dd["POLARIZATION_ID"]))):
        out[d] = (int(s), np.asarray(spw["CHAN_FREQ"][int(s)], dtype=np.float64),
                  [_STOKES.get(int(c), str(int(c))) for c in pol["CORR_TYPE"][int(p)]])
    return out, [str(n) for n in ant["NAME"]]


def _keys(t, rows):
    """TIME, ANTENNA1, ANTENNA2 and DATA_DESC_ID of *rows*."""
    from cubevis.xarray import _arcae_util as au
    tm = np.asarray(au.getcol_rows(t, "TIME", rows), dtype=np.float64)
    a1 = np.asarray(au.getcol_rows(t, "ANTENNA1", rows))
    a2 = np.asarray(au.getcol_rows(t, "ANTENNA2", rows))
    dd = np.asarray(au.getcol_rows(t, "DATA_DESC_ID", rows))
    return tm, a1, a2, dd


def solution_flags(base_ms: str, scratch_ms: str, chunk: int = CHUNK) -> SolutionFlags:
    """The samples of *scratch_ms* (a calibrated copy of part of
    *base_ms*) flagged there but not in *base_ms*: flagged by their
    solutions.  Empty when there are none or they cannot be read."""
    from cubevis.xarray import _arcae_util as au
    try:
        s_layout, s_names = _layout(scratch_ms)
        b_layout, b_names = _layout(base_ms)
    except Exception:                                       # noqa: BLE001
        log.debug("visplot: cannot read the layouts of %s / %s", base_ms, scratch_ms,
                  exc_info=True)
        return SolutionFlags()
    # a scratch window is a base window with the same channels
    def same(fa, fb):
        return fa.size == fb.size and np.allclose(fa, fb, rtol=1e-9, atol=1.0)
    dd_s2b = {}
    for ds_, (sw, sf, sc) in s_layout.items():
        for db, (bw, bf, bc) in b_layout.items():
            if same(sf, bf) and all(c in bc for c in sc):
                dd_s2b[ds_] = db
                break
    windows: dict = {}
    cand = []                       # (time, ant1 name, ant2 name, scratch dd, scratch FLAG)
    st = au.open_table(scratch_ms)
    try:
        dd_all = np.asarray(st.getcol("DATA_DESC_ID"))
        for d in np.unique(dd_all):
            rows_d = np.nonzero(dd_all == d)[0]
            for i in range(0, len(rows_d), chunk):
                rows = rows_d[i:i + chunk]
                f = au.as_bool(au.getcol_rows(st, "FLAG", rows))      # (row, chan, corr)
                anyf = f.reshape(len(rows), -1).any(axis=1)
                if not anyf.any():
                    continue
                r = rows[anyf]
                fr = f[anyf]                     # once: not a copy a row
                tm, a1, a2, _dd = _keys(st, r)
                for k in range(len(r)):
                    cand.append((tm[k], s_names[a1[k]], s_names[a2[k]], int(d), fr[k]))
    finally:
        st.close()
    if not cand:
        return SolutionFlags()
    # the same rows of the user's MS
    want = {}
    for idx, (tm, a1, a2, d, _f) in enumerate(cand):
        db = dd_s2b.get(d)
        if db is None:
            continue
        want.setdefault((round(tm, 3), a1, a2, db), []).append(idx)
    bt = au.open_table(base_ms)
    base_flag = {}
    want_times = np.unique(np.asarray([k[0] for k in want], dtype=np.float64))
    try:
        n = bt.nrow()
        for i in range(0, n, chunk):
            rows = np.arange(i, min(n, i + chunk), dtype=np.int64)
            tm = np.round(np.asarray(au.getcol_rows(bt, "TIME", rows), dtype=np.float64), 3)
            near = np.isin(tm, want_times)          # most rows are other times
            if not near.any():
                continue
            rows = rows[near]
            tm, a1, a2, dd = _keys(bt, rows)
            hits = [k for k in range(len(rows))
                    if (round(float(tm[k]), 3), b_names[a1[k]], b_names[a2[k]], int(dd[k])) in want]
            if not hits:
                continue
            hr = rows[hits]
            # FLAG a window at a time (cells differ in shape between windows)
            for d in np.unique(dd[hits]):
                sel = hr[dd[hits] == d]
                fl = au.as_bool(au.getcol_rows(bt, "FLAG", sel))
                for rr, ff in zip(sel, fl):
                    k = rows.searchsorted(rr)
                    base_flag[(round(float(tm[k]), 3), b_names[a1[k]], b_names[a2[k]],
                               int(dd[k]))] = ff
    finally:
        bt.close()
    acc: dict = {}
    for (tm, a1, a2, d, sf) in cand:
        db = dd_s2b.get(d)
        bf = base_flag.get((round(tm, 3), a1, a2, db)) if db is not None else None
        sw, sfreq, scorr = s_layout[d]
        if bf is None:
            continue                              # not found: left as the user's
        bcorr = b_layout[db][2]
        bf_s = bf[:, [bcorr.index(c) for c in scorr]]
        cal = sf & ~bf_s
        if not cal.any():
            continue
        acc.setdefault(sw, ([], [], [], [], sfreq, scorr))
        T, A1, A2, F, _, _ = acc[sw]
        T.append(tm)
        A1.append(a1)
        A2.append(a2)
        F.append(cal)
    for sw, (T, A1, A2, F, sfreq, scorr) in acc.items():
        windows[sw] = _Window(freqs=sfreq, corrs=list(scorr), times=np.asarray(T, float),
                              ant1=np.asarray(A1, dtype=object),
                              ant2=np.asarray(A2, dtype=object),
                              flags=np.asarray(F, dtype=bool))
    out = SolutionFlags(windows)
    log.info("visplot on the fly: %d sample(s) flagged by their solutions in %s",
             out.nsamples, os.path.basename(scratch_ms))
    return out
