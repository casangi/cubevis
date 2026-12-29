"""``CalTableReader``: the one thing calplot asks about a calibration table.

    reader = CalTableReader.open("tl016b.gff")
    info = reader.info()                    # what it is, and what can be asked of it
    s = reader.read("delay", antenna=["BR", "KP"], spw=[1])
    s.time, s.y, s.flag, s.antenna          # one entry per solution: plain arrays

Everything above this class -- the grid cells, the controls, the flag
list -- sees only ``CalInfo`` and ``CalSamples``: names, numbers and
flat arrays.  It never sees the tree a table is read into, and so it
does not depend on how that tree is arranged.  That is what keeps
calplot independent of the reader (plan section 9.6): when xradio's
calibration layout settles, what changes is how this class walks the
data, not what it returns.

It is thin on purpose.  The data come from ``cubevis.xarray.caltab``
(a CASA table read with arcae, a synthetic table, or a tree saved to
Zarr); this class adds

* **selection** -- antenna, window, field, scan, receptor, time,
  channel -- by the names a person uses;
* **quantities** -- amplitude and phase of a complex gain, or a
  parameter by name -- with their units;
* **evaluation** -- a K table's delays as the phase they apply across
  the band (plan section 9.4, item 1);
* **derived quantities** (slice C1d) -- a phase-like quantity relative to
  another antenna (``refant=``), the two receptors' ratio or difference
  (``receptor_pair=``), phase unwrapped along time or frequency
  (``unwrap=``);
* **flags** -- set by the same selection, then written with
  ``cubevis.xarray.caltab.commit_flags``.

No Bokeh, no CASA.  xarray is imported when a table is opened.
"""
from __future__ import annotations

import logging
import os
import time
import warnings
from dataclasses import dataclass, replace
from typing import Any, Optional, Sequence, Union

import numpy as np

from ...xarray.caltab import _schema as S

Names = Union[None, str, int, Sequence[Union[str, int]]]
Range = Optional[tuple[float, float]]

#: quantities of a complex parameter: name -> (function, units or None for the parameter's own)
#: quantities that are differences between antennas, and so can be taken
#: relative to another antenna after the fact (phase, and the slopes of
#: phase: delay, rate, dispersive delay)
REREFERENCED = ("phase", "delay", "rate", "disp_delay")
#: quantities whose two receptors are compared as a ratio; others by
#: their difference (phase, delay, rate, real, imag, ...)
RATIO = ("amplitude", "tsys", "snr")

_COMPLEX = {
    "amplitude": (np.abs, None),
    "phase": (np.angle, "rad"),
    "real": (np.real, None),
    "imag": (np.imag, None),
}

#: what ``evaluate`` offers, by ``caltype``
_EVALUATIONS = {"K": ("phase",)}


@dataclass(frozen=True)
class QuantityInfo:
    """Something ``read`` can return."""
    name: str                      # what to ask for: "amplitude", "delay", "snr" ...
    label: str                     # for an axis: "Gain amplitude"
    units: str                     # "" when there are none, or none are known
    parameter: str                 # the stored parameter it comes from ("GAIN"); "" for snr


@dataclass(frozen=True)
class SpwInfo:
    id: int
    name: str
    nchan: int
    frequency: tuple[float, float]     # first and last channel, Hz
    bandwidth: float                   # Hz: the channels' widths added up (0 if not known)
    ntime: int


@dataclass(frozen=True)
class CalInfo:
    """What a calibration table is.  Names are in the order of the numbers
    ``CalSamples`` uses for them."""
    source: str
    source_format: str
    caltype: str                       # "G", "B", "K", "Fringe", "Tsys" ... or CASA's subtype
    casa_subtype: str
    antennas: tuple[str, ...]
    receptors: tuple[str, ...]         # positional labels (pol_0, pol_1); for an unknown type, the
                                       # parameter numbers
    polarization: tuple[str, ...]      # what each receptor is ("R", "L"), when the data say and it is
                                       # the same for every antenna; else ()
    spws: tuple[SpwInfo, ...]
    fields: tuple[str, ...]
    scans: tuple[str, ...]
    time_range: tuple[float, float]    # Unix seconds
    reference_antenna: Optional[str]   # a name, None (there is none), or "varies"
    quantities: tuple[QuantityInfo, ...]
    evaluations: tuple[str, ...]       # what ``evaluate`` offers ("phase" for a K table)
    nsolutions: int                    # solutions (time x antenna x channel x receptor) with a row
    nflagged: int                      # of those, flagged
    can_write_flags: bool
    ragged: bool = False               # the antennas have their own solution times (a Tsys
                                       # table): most of a window's times have no row for a
                                       # given antenna, which is not a gap (see ``missing``)


@dataclass(frozen=True, eq=False)
class CalSamples:
    """Solutions as flat arrays: one entry per solution, all the same length.

    ``antenna``, ``receptor``, ``field`` and ``scan`` are numbers into the
    tuples of names; ``spw`` is the window's id.  Only solutions that
    exist are here: a time and antenna with no solution has no entry.
    """
    quantity: str
    label: str
    units: str
    y: np.ndarray
    flag: np.ndarray                   # bool
    time: np.ndarray                   # Unix seconds
    frequency: np.ndarray              # Hz
    channel: np.ndarray                # channel number in its window
    antenna: np.ndarray
    spw: np.ndarray
    receptor: np.ndarray
    field: np.ndarray
    scan: np.ndarray
    error: Optional[np.ndarray]        # the parameter's error, where it has a meaning; else None
    antennas: tuple[str, ...] = ()
    receptors: tuple[str, ...] = ()
    fields: tuple[str, ...] = ()
    scans: tuple[str, ...] = ()
    evaluated: bool = False            # from ``evaluate``: computed, not stored
    refant: Optional[np.ndarray] = None       # the solution's reference antenna: a number into
                                              # ``antennas``, -1 for none or one not in the table
    time_index: Optional[np.ndarray] = None   # the solution's time, as its place on its
                                              # window's time axis (solutions of one time
                                              # share it: a B table's solution intervals)
    pending: Optional[np.ndarray] = None      # bool: the flag is a change not yet written
                                              # (differs from the table's, C2)

    _COLUMNS = ("y", "flag", "time", "frequency", "channel", "antenna", "spw", "receptor",
                "field", "scan", "error", "refant", "time_index", "pending")

    def __len__(self) -> int:
        return int(self.y.shape[0])

    def where(self, mask) -> "CalSamples":
        """The entries where *mask* is true (a grid cell: ``s.where(s.antenna == 3)``)."""
        mask = np.asarray(mask, dtype=bool)
        return replace(self, **{c: getattr(self, c)[mask] for c in self._COLUMNS
                                if getattr(self, c) is not None})


@dataclass(frozen=True)
class _Selection:
    antenna: Names = None
    spw: Names = None
    field: Names = None
    scan: Names = None
    receptor: Names = None
    time: Range = None                 # (first, last), Unix seconds, inclusive
    channel: Range = None              # (first, last) channel numbers, inclusive
    frequency: Range = None            # (lowest, highest), Hz, inclusive


def _as_list(value: Names) -> Optional[list]:
    if value is None:
        return None
    if isinstance(value, (str, int, np.integer)):
        return [value]
    return list(value)


def _pick(value: Names, names: Sequence[str], what: str) -> Optional[np.ndarray]:
    """Numbers into *names* for a selection by name or by number; None: all."""
    wanted = _as_list(value)
    if wanted is None:
        return None
    out = []
    for v in wanted:
        if isinstance(v, (int, np.integer)) and not isinstance(v, bool):
            if not 0 <= int(v) < len(names):
                raise ValueError(f"{what} {int(v)}: there are {len(names)} (0 to {len(names) - 1})")
            out.append(int(v))
        elif str(v) in names:
            out.append(list(names).index(str(v)))
        else:
            raise ValueError(f"no {what} {v!r}; there are: {', '.join(names)}")
    return np.array(sorted(set(out)), dtype=np.int64)


def _match(a: np.ndarray, b: np.ndarray) -> np.ndarray:
    """For each row of the int array *a* (n x k), the row of *b* with the
    same values, or -1."""
    if len(a) == 0:
        return np.zeros(0, np.int64)
    if len(b) == 0:
        return np.full(len(a), -1, np.int64)
    both = np.concatenate([a, b])
    _, ids = np.unique(both, axis=0, return_inverse=True)
    ids = ids.ravel()
    ida, idb = ids[:len(a)], ids[len(a):]
    pos = np.full(int(ids.max()) + 1, -1, np.int64)
    pos[idb] = np.arange(len(b))
    return pos[ida]


def _wrap(v: np.ndarray) -> np.ndarray:
    """Radians to (-pi, pi]."""
    w = np.mod(v + np.pi, 2 * np.pi) - np.pi
    return np.where(w == -np.pi, np.pi, w)


def _either(a: Optional[np.ndarray], b: Optional[np.ndarray]) -> Optional[np.ndarray]:
    """``a | b`` of two optional bool columns."""
    if a is None or b is None:
        return a if b is None else b
    return a | b


def _rereference(s: "CalSamples", rs: "CalSamples", ref: int) -> "CalSamples":
    """*s* less the reference antenna's solutions *rs* (``read(refant=)``)."""
    key = lambda x: np.stack([x.spw, x.time_index, x.receptor, x.channel], 1)  # noqa: E731
    j = _match(key(s), key(rs))
    keep = j >= 0
    s = s.where(keep)
    j = j[keep]
    y = s.y - rs.y[j]
    if s.units == "rad":
        y = _wrap(y)
    err = None
    if s.error is not None and rs.error is not None:
        err = np.hypot(s.error, rs.error[j])
    label = f"{s.label} − {s.antennas[ref]}" if s.antennas else s.label
    pend = _either(s.pending, None if rs.pending is None else rs.pending[j])
    return replace(s, y=y, flag=s.flag | rs.flag[j], error=err, label=label,
                   refant=np.full(len(s), ref, np.int64), pending=pend)


def _pair_receptors(s: "CalSamples", info) -> "CalSamples":
    """The first receptor against the second (``read(receptor_pair=True)``)."""
    if len(info.receptors) < 2:
        raise ValueError("receptor_pair=: the table has one receptor")
    key = lambda x: np.stack([x.antenna, x.spw, x.time_index, x.channel], 1)  # noqa: E731
    a = s.where(s.receptor == 0)
    b = s.where(s.receptor == 1)
    j = _match(key(a), key(b))
    keep = j >= 0
    a = a.where(keep)
    j = j[keep]
    names = list(info.polarization or info.receptors)
    pair = f"{names[0]}/{names[1]}"
    # "Gain phase - W08" (refant=) becomes "Gain phase difference R/L - W08"
    base, minus, ref = a.label.partition(" \u2212 ")
    err = None
    if s.quantity in RATIO:
        with np.errstate(divide="ignore", invalid="ignore"):
            y = a.y / b.y[j]
            if a.error is not None and b.error is not None:
                err = np.abs(y) * np.hypot(a.error / a.y, b.error[j] / b.y[j])
        units = ""
        label = f"{base} ratio {pair}{minus}{ref}"
    else:
        y = a.y - b.y[j]
        if s.units == "rad":
            y = _wrap(y)
        if a.error is not None and b.error is not None:
            err = np.hypot(a.error, b.error[j])
        units = a.units
        label = f"{base} difference {pair}{minus}{ref}"
    pend = _either(a.pending, None if b.pending is None else b.pending[j])
    return replace(a, y=y, flag=a.flag | b.flag[j], error=err, units=units, label=label,
                   receptor=np.zeros(len(a), np.int64), receptors=(pair,), pending=pend)


def _unwrap(s: "CalSamples", along: str) -> "CalSamples":
    """Phase unwrapped along *along* (``read(unwrap=)``)."""
    if len(s) == 0:
        return s
    x = s.time if along == "time" else s.frequency
    other = s.channel if along == "time" else s.time_index
    groups = np.stack([s.antenna, s.spw, s.receptor, other], 1)
    _, inv = np.unique(groups, axis=0, return_inverse=True)
    inv = inv.ravel()
    y = s.y.copy()
    for g in range(int(inv.max()) + 1):
        idx = np.nonzero(inv == g)[0]
        idx = idx[np.argsort(x[idx], kind="stable")]
        good = ~s.flag[idx] & np.isfinite(s.y[idx])
        if good.sum() < 2:
            continue
        gi = idx[good]
        offset = np.unwrap(s.y[gi]) - s.y[gi]
        y[gi] += offset
        # a flagged solution moves with the unflagged one before it
        # (the first unflagged one's, before any)
        before = np.maximum(np.cumsum(good) - 1, 0)
        bad = ~good
        y[idx[bad]] += offset[before[bad]]
    return replace(s, y=y)


def _in_range(values: np.ndarray, rng: Range) -> np.ndarray:
    if rng is None:
        return np.ones(values.shape, dtype=bool)
    lo, hi = float(rng[0]), float(rng[1])
    return (values >= lo) & (values <= hi)


log = logging.getLogger(__name__)


def _no_elsewhere() -> dict:
    return {"solutions": 0, "conflicts": 0, "at": None, "conflict_list": []}


class CalTableReader:
    """A calibration table, as calplot uses one.  Make it with ``open``."""

    def __init__(self, tree, *, delay_unit: Optional[str] = None) -> None:
        if delay_unit not in (None, "ns", "s"):
            raise ValueError(f"delay_unit must be 'ns' or 's', not {delay_unit!r}")
        self._delay_unit = delay_unit
        self._delay_checked = delay_unit is not None
        self._tree = tree
        self._nodes = {int(n.attrs["spectral_window_id"]): n for n in tree.children.values()}
        if not self._nodes:
            raise ValueError("the calibration table has no spectral windows")
        self._info: Optional[CalInfo] = None
        first = next(iter(self._nodes.values())).dataset
        self._generic = S.RECEPTOR not in first.dims
        self._last = S.PARAMETER if self._generic else S.RECEPTOR
        # the flags as in the store: what pending flags are applied to
        # (``apply_flag_deltas``) and compared with (``pending``)
        self._stored = {s: np.array(n[S.FLAG].data, dtype=bool, copy=True)
                        for s, n in self._nodes.items()}
        self._flag_token = ""
        # the table written elsewhere while open (sharing.py, 2026-12-28)
        from .sharing import FlaggingMarker, store_stamp
        self._open_kwargs: dict = {}
        self._deltas: list = []                       # the pending list last applied
        self._store_stamp = store_stamp(self._source_path())
        self._checked_at = time.monotonic()
        self._elsewhere = _no_elsewhere()
        self._marker = FlaggingMarker(self._source_path())

    # ---- opening -----------------------------------------------------------------------

    @classmethod
    def open(cls, source, *, delay_unit: Optional[str] = None, **kwargs) -> "CalTableReader":
        """A reader for *source*: a CASA calibration table, a tree saved to
        Zarr, or a tree already in hand (``synthetic_caltab(...)``).

        *delay_unit*: what a **fringe** table's stored delays are in.
        CASA has stored them in ns; CAS-14723 changes that to s, and a
        table does not yet say which it holds.  ``None`` (default) takes
        ns and warns when the delays look 10^9 too small for that (below
        1e-15 s); ``"s"`` reads a table written after the change.  K
        tables are not affected.

        *kwargs* go to the opener (``spw=``, ``polarization_type=`` for a
        CASA table).
        """
        if hasattr(source, "children") and hasattr(source, "attrs"):         # a DataTree
            return cls(source, delay_unit=delay_unit)
        import xarray as xr
        from ...xarray import _arcae_util as au
        from ...xarray.caltab import open_caltab
        path = os.path.abspath(os.path.expanduser(str(source)))
        if au.is_table(path):
            reader = cls(open_caltab(path, **kwargs), delay_unit=delay_unit)  # NotACalTable if another kind
            reader._open_kwargs = dict(kwargs)
            return reader
        if os.path.isdir(path) and (os.path.exists(os.path.join(path, "zarr.json"))
                                    or os.path.exists(os.path.join(path, ".zgroup"))):
            tree = xr.open_datatree(path, engine="zarr").load()
            if tree.attrs.get("type") != S.TREE_TYPE:
                raise ValueError(f"{path}: a Zarr store, but not a calibration set")
            tree.attrs["source"], tree.attrs["source_format"] = path, "zarr"
            return cls(tree, delay_unit=delay_unit)
        raise ValueError(f"{path}: not a CASA calibration table or a calibration set in Zarr")

    def to_datatree(self):
        """The data as an ``xarray.DataTree`` (for saving or for other
        tools; calplot itself does not use it)."""
        return self._tree

    # ---- what it is ---------------------------------------------------------------------

    def _names(self, coord: str) -> tuple[str, ...]:
        """Every value of a per-time coordinate, over the windows, in order of first use."""
        seen: dict[str, None] = {}
        for s in sorted(self._nodes):
            ds = self._nodes[s].dataset
            times = (ds[S.SOURCE_ROW] >= 0).any(S.ANTENNA).values
            for v in ds[coord].values[times]:
                seen.setdefault(str(v))
        return tuple(seen)

    def _quantities(self) -> tuple[QuantityInfo, ...]:
        ds = next(iter(self._nodes.values())).dataset
        out: list[QuantityInfo] = []
        # the type's own order of parameters, not the store's (Zarr gives them back sorted)
        known = S.CAL_TYPES.get(str(self._tree.attrs.get("casa_subtype", "")))
        order = [f"{S.PARAM_PREFIX}_{p.name}" for p in known.params] if known else []
        names = sorted(ds.data_vars, key=lambda v: (order.index(v) if v in order else len(order), str(v)))
        for var in names:
            if var == S.PARAM_PREFIX:                                # the generic form: one per number
                out.append(QuantityInfo("value", str(ds[var].attrs.get("long_name", "Parameter")),
                                        str(ds[var].attrs.get("units", "")), ""))
            elif var.startswith(S.PARAM_PREFIX + "_"):
                name = var[len(S.PARAM_PREFIX) + 1:]
                long_name = str(ds[var].attrs.get("long_name", name.title()))
                units = str(ds[var].attrs.get("units", ""))
                if np.iscomplexobj(ds[var].values):
                    base = "Gain" if name == "GAIN" else long_name
                    for q, (_, q_units) in _COMPLEX.items():
                        own = "" if units == "dimensionless" else units
                        out.append(QuantityInfo(q, f"{base} {q}" if q in ("amplitude", "phase")
                                                else f"{base} ({q})", own if q_units is None else q_units,
                                                name))
                else:
                    out.append(QuantityInfo(name.lower(), long_name,
                                            "" if units == "dimensionless" else units, name))
        out.append(QuantityInfo("snr", "Signal to noise ratio", "", ""))
        return tuple(out)

    def info(self) -> CalInfo:
        """What the table is: its type, antennas, windows, fields, scans,
        and what ``read`` and ``evaluate`` can return."""
        if self._info is not None:
            return self._info
        tree = self._tree
        antennas: dict[str, None] = {}
        spws, t_lo, t_hi, nsol, nflag = [], np.inf, -np.inf, 0, 0
        slots = rows = 0
        refs: set[Optional[str]] = set()
        for s in sorted(self._nodes):
            ds = self._nodes[s].dataset
            for a in ds[S.ANTENNA].values:
                antennas.setdefault(str(a))
            freq = ds[S.FREQUENCY].values
            w = S.quantity_value(ds[S.FREQUENCY].attrs.get(S.CHANNEL_WIDTH))
            width = 0.0 if w is None else abs(w) * int(freq.size)
            spws.append(SpwInfo(s, str(ds.attrs.get("spectral_window_name", "")), int(freq.size),
                                (float(freq[0]), float(freq[-1])), width, int(ds.sizes[S.TIME])))
            t_lo, t_hi = min(t_lo, float(ds[S.TIME].values.min())), max(t_hi, float(ds[S.TIME].values.max()))
            solved = (ds[S.SOURCE_ROW] >= 0).values
            slots, rows = slots + solved.size, rows + int(solved.sum())
            flag = ds[S.FLAG].values[0][solved]
            nsol, nflag = nsol + int(flag.size), nflag + int(flag.sum())
            if S.REFERENCE_ANTENNA in ds:
                refs.add("varies")
            else:
                refs.add(ds.attrs.get("reference_antenna"))
        first = next(iter(self._nodes.values())).dataset
        last = first[self._last].values
        polarization: tuple[str, ...] = ()
        if S.POLARIZATION_TYPE in first.coords:
            types = first[S.POLARIZATION_TYPE].values
            if (types == types[:1]).all():                           # every antenna the same
                polarization = tuple(str(v) for v in types[0])
        reference = "varies" if "varies" in refs or len(refs) > 1 else next(iter(refs))
        from ...xarray.caltab._flags import COMMITTERS
        source, fmt = str(tree.attrs.get("source", "")), str(tree.attrs.get("source_format", ""))
        caltype = str(tree.attrs.get("caltype", ""))
        self._info = CalInfo(
            source=source, source_format=fmt, caltype=caltype,
            casa_subtype=str(tree.attrs.get("casa_subtype", "")),
            antennas=tuple(antennas), receptors=tuple(str(v) for v in last),
            polarization=polarization, spws=tuple(spws),
            fields=self._names("field_name"), scans=self._names("scan_name"),
            time_range=(t_lo, t_hi), reference_antenna=reference,
            quantities=self._quantities(), evaluations=_EVALUATIONS.get(caltype, ()),
            nsolutions=nsol, nflagged=nflag,
            can_write_flags=fmt in COMMITTERS and os.path.isdir(source),
            # a window's times are the union of every antenna's: when fewer
            # than two thirds of (time, antenna) have a row, the antennas
            # keep their own times (VLBA Tsys: about half)
            ragged=bool(slots) and rows < 2 * slots / 3)
        return self._info

    # ---- selection ------------------------------------------------------------------------

    def _masks(self, sel: _Selection):
        """For each selected window: (id, dataset, mask over (time, antenna, chan, last))."""
        info = self.info()
        spw_ids = [w.id for w in info.spws]
        wanted = _as_list(sel.spw)
        if wanted is not None:
            wanted = [int(v) for v in wanted]
            missing = [v for v in wanted if v not in spw_ids]
            if missing:
                raise ValueError(f"no spectral window {missing}; there are: {spw_ids}")
        ant = _pick(sel.antenna, info.antennas, "antenna")
        receptor = sel.receptor
        if receptor is not None and info.polarization:               # "R" as well as "pol_0"
            receptor = [info.receptors[info.polarization.index(v)] if isinstance(v, str)
                        and v in info.polarization else v for v in _as_list(receptor)]
        rec = _pick(receptor, info.receptors, "parameter" if self._generic else "receptor")
        fields = _as_list(sel.field)
        if fields is not None:
            fields = [info.fields[int(f)] if isinstance(f, (int, np.integer)) else str(f) for f in fields]
            unknown = [f for f in fields if f not in info.fields]
            if unknown:
                raise ValueError(f"no field {unknown}; there are: {', '.join(info.fields)}")
        scans = None if sel.scan is None else [str(v) for v in _as_list(sel.scan)]
        if scans is not None and [v for v in scans if v not in info.scans]:
            raise ValueError(f"no scan {[v for v in scans if v not in info.scans]}; "
                             f"there are: {', '.join(info.scans)}")
        for s in (spw_ids if wanted is None else wanted):
            ds = self._nodes[s].dataset
            t = _in_range(ds[S.TIME].values, sel.time)
            if fields is not None:
                t &= np.isin(ds.field_name.values.astype(str), fields)
            if scans is not None:
                t &= np.isin(ds.scan_name.values.astype(str), scans)
            names = ds[S.ANTENNA].values.astype(str)
            a_number = np.array([info.antennas.index(n) for n in names])
            a = np.ones(names.size, dtype=bool) if ant is None else np.isin(a_number, ant)
            nchan = ds.sizes[S.FREQUENCY]
            c = _in_range(np.arange(nchan), sel.channel) & _in_range(ds[S.FREQUENCY].values, sel.frequency)
            nlast = ds.sizes[self._last]
            r = np.ones(nlast, dtype=bool) if rec is None else np.isin(np.arange(nlast), rec)
            solved = (ds[S.SOURCE_ROW] >= 0).values
            mask = (solved[:, :, None, None] & t[:, None, None, None] & a[None, :, None, None]
                    & c[None, None, :, None] & r[None, None, None, :])
            yield s, ds, mask, a_number

    # ---- reading ----------------------------------------------------------------------------

    def _quantity(self, name: str) -> QuantityInfo:
        for q in self.info().quantities:
            if q.name == name:
                return q
        raise ValueError(f"no quantity {name!r} in a {self.info().caltype} table; there are: "
                         f"{', '.join(q.name for q in self.info().quantities)}")

    def _refants(self, ds, ti, ai) -> np.ndarray:
        """Each solution's reference antenna, as a number into the
        table's antennas (-1: none)."""
        names = self.info().antennas
        if S.REFERENCE_ANTENNA in ds:
            per = ds[S.REFERENCE_ANTENNA].values[ti, ai].astype(str)
            lut = {n: i for i, n in enumerate(names)}
            return np.array([lut.get(v, -1) for v in per], dtype=np.int64)
        ref = ds.attrs.get("reference_antenna")
        return np.full(ti.size, names.index(ref) if ref in names else -1, dtype=np.int64)

    def _columns(self, s: int, ds, idx, a_number) -> dict[str, np.ndarray]:
        info = self.info()
        ti, ai, ci, ri = idx
        return {
            "refant": self._refants(ds, ti, ai), "time_index": ti.astype(np.int64),
            "time": ds[S.TIME].values[ti], "frequency": ds[S.FREQUENCY].values[ci],
            "channel": ci.astype(np.int64), "antenna": a_number[ai].astype(np.int64),
            "spw": np.full(ti.size, s, dtype=np.int64), "receptor": ri.astype(np.int64),
            "field": np.array([info.fields.index(str(v)) for v in ds.field_name.values], dtype=np.int64)[ti]
            if ti.size else np.zeros(0, dtype=np.int64),
            "scan": np.array([info.scans.index(str(v)) for v in ds.scan_name.values], dtype=np.int64)[ti]
            if ti.size else np.zeros(0, dtype=np.int64),
        }

    def _samples(self, q: QuantityInfo, parts: list[dict[str, np.ndarray]], evaluated=False) -> CalSamples:
        info = self.info()
        def cat(key, dtype=None):
            arrays = [p[key] for p in parts]
            if not arrays:
                return np.zeros(0, dtype=dtype or np.float64)
            return np.concatenate(arrays)
        has_error = bool(parts) and all(p.get("error") is not None for p in parts)
        return CalSamples(
            quantity=q.name, label=q.label, units=q.units, y=cat("y"), flag=cat("flag", bool),
            time=cat("time"), frequency=cat("frequency"), channel=cat("channel", np.int64),
            antenna=cat("antenna", np.int64), spw=cat("spw", np.int64), receptor=cat("receptor", np.int64),
            field=cat("field", np.int64), scan=cat("scan", np.int64),
            error=cat("error") if has_error else None,
            antennas=info.antennas, receptors=info.receptors, fields=info.fields, scans=info.scans,
            evaluated=evaluated, refant=cat("refant", np.int64),
            time_index=cat("time_index", np.int64),
            pending=cat("pending", bool) if all("pending" in p for p in parts) else None)

    def read(self, quantity: str, *, antenna: Names = None, spw: Names = None, field: Names = None,
             scan: Names = None, receptor: Names = None, time: Range = None, channel: Range = None,
             frequency: Range = None, include_flagged: bool = True, refant: Names = None,
             receptor_pair: bool = False, unwrap: Optional[str] = None) -> CalSamples:
        """The solutions of a selection, as flat arrays.

        Parameters
        ----------
        quantity
            One of ``info().quantities``: ``"amplitude"``, ``"phase"``,
            ``"real"``, ``"imag"`` of a complex gain; a parameter by name
            (``"delay"``, ``"rate"``, ``"tsys"``); ``"snr"``; or
            ``"value"`` for a type the schema does not know.
        antenna, field, scan, receptor
            Names, or numbers into ``info()``'s tuples; one or several.
            Default: all.  A receptor may also be named by what it is
            (``"R"``), when ``info().polarization`` says.
        spw
            Spectral window id(s).
        time, frequency
            (first, last), inclusive: Unix seconds, Hz.
        channel
            (first, last) channel numbers, inclusive.
        include_flagged
            False leaves flagged solutions out; by default they are
            returned, with ``flag`` set.
        refant
            An antenna (name or number): each solution less that
            antenna's at the same window, time, receptor and channel --
            the table as if solved with it as the reference (LoSoTo's
            ``refAnt``).  For :data:`REREFERENCED` quantities only.
            Where it has no solution there is no entry; where it is
            flagged the entry is.  Phase is wrapped to (-pi, pi].
        receptor_pair
            The first receptor against the second, one entry per pair:
            their ratio for :data:`RATIO` quantities (amplitude, Tsys,
            SNR), else their difference (phase wrapped).  ``receptors``
            is then one name, "R/L" (the polarizations when known).
        unwrap
            "time" or "frequency": phase unwrapped along that axis, per
            antenna, window, receptor and channel (or solution time),
            over the unflagged solutions; a flagged one moves with the
            one before it.  For phase only.
        """
        s = self._read(quantity, antenna=antenna, spw=spw, field=field, scan=scan,
                       receptor=receptor, time=time, channel=channel, frequency=frequency,
                       include_flagged=include_flagged)
        if refant is not None:
            if s.quantity not in REREFERENCED:
                raise ValueError(f"refant=: {s.quantity} does not depend on the reference "
                                 f"antenna (only {', '.join(REREFERENCED)})")
            ref = _pick(refant, self.info().antennas, "antenna")
            if ref is None or len(ref) != 1:
                raise ValueError(f"refant={refant!r}: one antenna")
            rs = self._read(quantity, antenna=[int(ref[0])], spw=spw, field=field, scan=scan,
                            receptor=receptor, time=time, channel=channel,
                            frequency=frequency, include_flagged=True)
            s = _rereference(s, rs, int(ref[0]))
        if receptor_pair:
            s = _pair_receptors(s, self.info())
        if unwrap is not None:
            if unwrap not in ("time", "frequency"):
                raise ValueError(f"unwrap={unwrap!r}: 'time' or 'frequency'")
            if s.units != "rad":
                raise ValueError(f"unwrap=: {s.quantity} is not a phase")
            s = _unwrap(s, unwrap)
        return s

    def _read(self, quantity: str, *, antenna: Names = None, spw: Names = None,
              field: Names = None, scan: Names = None, receptor: Names = None,
              time: Range = None, channel: Range = None, frequency: Range = None,
              include_flagged: bool = True) -> CalSamples:
        q = self._quantity(quantity)
        sel = _Selection(antenna, spw, field, scan, receptor, time, channel, frequency)
        parts = []
        for s, ds, mask, a_number in self._masks(sel):
            flag_all = ds[S.FLAG].values[0]
            if not include_flagged:
                mask = mask & ~flag_all
            idx = np.nonzero(mask)
            part = self._columns(s, ds, idx, a_number)
            part["flag"] = flag_all[idx]
            part["pending"] = part["flag"] != self._stored[s][0][idx]
            if q.name == "snr":
                part["y"], part["error"] = ds[S.SNR].values[0][idx].astype(np.float64), None
            elif q.name == "value":
                part["y"] = ds[S.PARAM_PREFIX].values[0][idx].astype(np.float64)
                part["error"] = ds[S.ERROR_PREFIX].values[0][idx].astype(np.float64)
            else:
                values = ds[f"{S.PARAM_PREFIX}_{q.parameter}"].values[0][idx]
                if q.name in _COMPLEX and np.iscomplexobj(values):
                    part["y"], part["error"] = _COMPLEX[q.name][0](values).astype(np.float64), None
                else:
                    part["y"] = values.astype(np.float64)
                    part["error"] = ds[f"{S.ERROR_PREFIX}_{q.parameter}"].values[0][idx].astype(np.float64)
                    if q.parameter == "DELAY" and self.info().caltype == "Fringe":
                        f = self._fringe_delay_factor()
                        part["y"], part["error"] = part["y"] * f, part["error"] * f
            parts.append(part)
        return self._samples(q, parts)

    def _fringe_delay_factor(self) -> float:
        """What a fringe table's delays as read are multiplied by:
        1, or 10^9 for ``delay_unit="s"`` (the schema took them as ns).
        With no ``delay_unit``, warns once if they look stored in s."""
        if self._delay_unit == "s":
            return 1e9
        if not self._delay_checked:
            self._delay_checked = True
            vals = []
            for ds in (n.dataset for n in self._nodes.values()):
                v = ds[f"{S.PARAM_PREFIX}_DELAY"].values[0]
                ok = (ds[S.SOURCE_ROW] >= 0).values[:, :, None, None] & ~ds[S.FLAG].values[0] & (v != 0)
                vals.append(np.abs(v[ok]))
            vals = np.concatenate(vals) if vals else np.zeros(0)
            if vals.size and np.median(vals) < 1e-15:
                warnings.warn(f"{self.info().source}: the fringe delays are below 1e-15 s, as if "
                              "the table stored them in s (CAS-14723) where ns was taken; open "
                              "it with delay_unit='s' if so", stacklevel=3)
        return 1.0

    def missing(self, *, spw: Names = None) -> dict[str, int]:
        """How many of each antenna's solution times have no row: for
        each antenna, the times of its windows at which some antenna was
        solved but it was not.  A gap in a table where every antenna is
        solved together (G, B); in a ``ragged`` one (Tsys), mostly the
        other antennas' own times."""
        info = self.info()
        out = {a: 0 for a in info.antennas}
        ids = [w.id for w in info.spws] if spw is None else [int(v) for v in _as_list(spw)]
        for s in ids:
            ds = self._nodes[s].dataset
            solved = (ds[S.SOURCE_ROW] >= 0).values
            times = solved.any(axis=1)
            for k, a in enumerate(ds[S.ANTENNA].values.astype(str)):
                out[a] += int((times & ~solved[:, k]).sum())
        return out

    # ---- evaluation ---------------------------------------------------------------------------

    def evaluate(self, quantity: str = "phase", *, nfreq: int = 64,
                 frequencies: Optional[dict[int, Sequence[float]]] = None, wrap: bool = True,
                 **selection) -> CalSamples:
        """What a parameterised table does, where ``read`` gives what it stores.

        For a K (delay) table, ``"phase"``: the phase each delay applies
        across its window,

            phase = 2 pi x delay x (frequency - the table's frequency)

        with the delay in seconds.  CASA references the phase to the
        frequency the table gives the solution (the middle of the band it
        was solved over); checked against ``applycal`` on a simulated MS.

        Parameters
        ----------
        nfreq
            Frequencies per window, spread over the band the solution
            stands for (the channel's width).
        frequencies
            Instead: ``{spw id: frequencies in Hz}``, for example an MS's
            channels.
        wrap
            Phases in (-pi, pi] (default), or unwrapped.
        selection
            As ``read``'s: antenna, spw, field, scan, receptor, time.

        Each solution becomes one entry per frequency; ``channel`` numbers
        the frequencies, and ``evaluated`` is True.
        """
        info = self.info()
        if quantity not in info.evaluations:
            raise ValueError(f"a {info.caltype} table has nothing to evaluate as {quantity!r}"
                             + (f"; it offers: {', '.join(info.evaluations)}" if info.evaluations else ""))
        include_flagged = selection.pop("include_flagged", True)
        sel = _Selection(**selection)
        if sel.channel is not None or sel.frequency is not None:
            raise ValueError("evaluate takes nfreq= or frequencies=, not a channel or frequency selection")
        q = QuantityInfo("phase", "Phase from delay", "rad", "DELAY")
        to_seconds = {"ns": 1e-9, "s": 1.0}
        parts = []
        for s, ds, mask, a_number in self._masks(sel):
            delay = ds[f"{S.PARAM_PREFIX}_DELAY"]
            scale = to_seconds.get(str(delay.attrs.get("units", "ns")))
            if scale is None:
                raise ValueError(f"delay in {delay.attrs.get('units')!r}: units not known")
            if ds.sizes[S.FREQUENCY] != 1:
                raise ValueError("a delay per channel cannot be evaluated across a band")
            flag_all = ds[S.FLAG].values[0]
            if not include_flagged:
                mask = mask & ~flag_all
            ti, ai, ci, ri = np.nonzero(mask)
            f0 = float(ds[S.FREQUENCY].values[0])
            if frequencies is not None and s in frequencies:
                freq = np.asarray(frequencies[s], dtype=np.float64)
            else:
                width = abs(S.quantity_value(ds[S.FREQUENCY].attrs.get(S.CHANNEL_WIDTH)) or 0.0)
                if width <= 0:
                    raise ValueError(f"spectral window {s}: the band's width is not known; "
                                     "give frequencies={spw: [...]}")
                freq = f0 + np.linspace(-0.5, 0.5, int(nfreq)) * width
            tau = delay.values[0][ti, ai, ci, ri].astype(np.float64) * scale
            phase = 2 * np.pi * tau[:, None] * (freq[None, :] - f0)          # (solution, frequency)
            if wrap:
                phase = np.angle(np.exp(1j * phase))
            n, m = phase.shape
            rep = lambda v: np.repeat(v, m)                                   # noqa: E731
            part = {k: rep(v) for k, v in self._columns(s, ds, (ti, ai, ci, ri), a_number).items()}
            part["frequency"] = np.tile(freq, n)
            part["channel"] = np.tile(np.arange(m, dtype=np.int64), n)
            part["y"], part["flag"], part["error"] = phase.ravel(), rep(flag_all[ti, ai, ci, ri]), None
            part["pending"] = rep(flag_all[ti, ai, ci, ri] != self._stored[s][0][ti, ai, ci, ri])
            parts.append(part)
        return self._samples(q, parts, evaluated=True)

    # ---- flags -----------------------------------------------------------------------------------

    def set_flags(self, flagged: bool = True, *, antenna: Names = None, spw: Names = None,
                  field: Names = None, scan: Names = None, receptor: Names = None, time: Range = None,
                  channel: Range = None, frequency: Range = None) -> int:
        """Flag (or, with ``flagged=False``, unflag) the solutions of a
        selection, in memory; returns how many changed.

        Nothing is written until ``commit_flags``.  ``read`` shows the
        new flags at once.
        """
        sel = _Selection(antenna, spw, field, scan, receptor, time, channel, frequency)
        changed = 0
        for s, ds, mask, _ in self._masks(sel):
            values = self._nodes[s][S.FLAG].data                              # the tree's own array
            differ = mask & (values[0] != bool(flagged))
            changed += int(differ.sum())
            values[0][differ] = bool(flagged)
        self._info = None                                                     # nflagged has changed
        return changed

    def flag_changes(self) -> dict[str, Any]:
        """What ``commit_flags`` would write, without writing it."""
        from ...xarray.caltab import commit_flags
        return commit_flags(self._tree, dry_run=True)

    def commit_flags(self, **kwargs) -> dict[str, Any]:
        """Write the flags to the table (``cubevis.xarray.caltab.commit_flags``:
        checked, backed up, read back).  Returns its report.  What was
        written is then the table's (no longer pending)."""
        from ...xarray.caltab import commit_flags
        report = commit_flags(self._tree, **kwargs)
        if not kwargs.get("dry_run"):
            self._take_as_stored()
        return report

    def restore_flags(self, backup_path: str) -> dict[str, Any]:
        """Put back what a commit replaced, in the table and in this reader
        (pending changes are dropped)."""
        from ...xarray.caltab import restore_flags
        report = restore_flags(backup_path, self.info().source)
        self.reload_flags()
        return report

    def flag_backups(self) -> list[dict[str, Any]]:
        from ...xarray.caltab import list_flag_backups
        return list_flag_backups(self.info().source)

    def reload_flags(self) -> int:
        """Take the flags from the store again, dropping changes not yet
        committed; returns how many solutions' flags changed here."""
        info = self.info()
        fresh = CalTableReader.open(info.source)
        changed = 0
        for s, node in self._nodes.items():
            if s not in fresh._nodes:
                continue
            new = fresh._nodes[s].dataset[S.FLAG]
            if new.shape != node.dataset[S.FLAG].shape:
                raise ValueError(f"{info.source} has changed since it was read; open it again")
            changed += int((new.values != node.dataset[S.FLAG].values).sum())
            node[S.FLAG].data[...] = new.values
        self._take_as_stored()
        return changed

    def _take_as_stored(self) -> None:
        """The flags here are now the store's: nothing is pending."""
        from .sharing import store_stamp
        for s, node in self._nodes.items():
            self._stored[s][...] = node[S.FLAG].data
        self._flag_token = ""
        self._deltas = []
        self._info = None
        self._store_stamp = store_stamp(self._source_path())
        self._checked_at = time.monotonic()

    # ---- the table written elsewhere (sharing.py, 2026-12-28) -------------------------------

    #: seconds between looks at whether the table was written elsewhere
    STORE_CHECK_SECONDS = 1.0
    #: conflicts described one by one (``flag_sharing``), at most
    CONFLICTS_LISTED = 20

    def _source_path(self) -> Optional[str]:
        src = self._tree.attrs.get("source")
        if not src or str(src).startswith("synthetic:"):
            return None
        return str(src)

    def check_store(self, force: bool = False) -> bool:
        """Was the table written elsewhere since its flags were taken here?
        If so, take them again and apply the pending list on top: the
        pending flags are then against the table as it is, and a Write
        keeps what was written elsewhere except where this list's own
        operations change it.  Looked at most once a
        ``STORE_CHECK_SECONDS`` unless *force*.  Returns whether the
        table had changed (the pending list is then applied)."""
        from .sharing import store_stamp
        now = time.monotonic()
        if not force and now - self._checked_at < self.STORE_CHECK_SECONDS:
            return False
        self._checked_at = now
        path = self._source_path()
        stamp = store_stamp(path)
        if stamp is None or stamp == self._store_stamp:
            return False
        fresh = CalTableReader.open(path, delay_unit=self._delay_unit, **self._open_kwargs)
        fresh._marker = None
        old_stored = {s: a.copy() for s, a in self._stored.items()}
        for s in self._nodes:
            if s not in fresh._nodes or fresh._stored[s].shape != self._stored[s].shape:
                raise ValueError(f"{path} has changed since it was read (not only its flags); "
                                 "open it again")
        for s in self._nodes:
            self._stored[s][...] = fresh._stored[s]
        self._replay()
        n = conflicts = 0
        listed = list(self._elsewhere["conflict_list"])
        for s, node in self._nodes.items():
            was, now_s = old_stored[s][0], self._stored[s][0]
            changed = was != now_s
            n += int(changed.sum())
            here = np.asarray(node[S.FLAG].data[0], bool)
            mine = changed & (here != now_s)
            conflicts += int(mine.sum())
            if mine.any() and len(listed) < self.CONFLICTS_LISTED:
                ds = node.dataset
                for idx in zip(*np.nonzero(mine)):
                    if len(listed) >= self.CONFLICTS_LISTED:
                        break
                    item = {"spw": int(s), "antenna": str(ds[S.ANTENNA].values[idx[1]]),
                            "time": float(ds[S.TIME].values[idx[0]]),
                            "flag_here": bool(here[idx])}
                    if S.RECEPTOR in ds.dims:
                        item["receptor"] = str(ds[S.RECEPTOR].values[idx[-1]])
                    if item not in listed:
                        listed.append(item)
        e = self._elsewhere
        e["solutions"] += n
        e["conflicts"] += conflicts
        e["at"] = time.time()
        e["conflict_list"] = listed
        self._store_stamp = stamp
        self._info = None
        log.info("calplot: %s was written elsewhere (%d flag(s) changed there); the pending "
                 "flags here are applied on top (%d where they differ)", path, n, conflicts)
        return True

    def flag_sharing(self) -> dict[str, Any]:
        """The table flagged elsewhere: ``others`` (windows with pending
        flags on it now: ``sharing.others``), ``solutions`` (flags changed
        by writes elsewhere since they were taken here), ``conflicts`` (of
        those, where this window's pending flags say otherwise: its Write
        would change them back), ``conflict_list`` (the first of those:
        spw, antenna, time, receptor, flag_here) and ``at`` (when a write
        elsewhere was last seen, UNIX s)."""
        self.check_store()
        out = {k: (list(v) if isinstance(v, list) else v) for k, v in self._elsewhere.items()}
        out["others"] = self._marker.others() if self._marker is not None else []
        return out

    def close(self) -> None:
        """Let go of this window's marker (``sharing``)."""
        if self._marker is not None:
            self._marker.release()

    # ---- pending flags (C2) ----------------------------------------------------------------

    def apply_flag_deltas(self, deltas: Sequence[Any] = (), token: str = "") -> dict[str, int]:
        """Make the flags here the store's with *deltas* applied in order
        (``CalFlagDelta`` objects or their dicts): the whole pending list,
        not a change to it, so sending it again does nothing new.
        *token* names this list (``flag_token``).  Returns
        ``pending_counts()``."""
        from .flags import CalFlagDelta
        self._deltas = [d if isinstance(d, CalFlagDelta) else CalFlagDelta.from_dict(d)
                        for d in deltas]
        if not self.check_store():                     # it applies the list when it changed
            self._replay()
        self._flag_token = str(token or "")
        if self._deltas:
            self._marker.hold()
        else:
            self._marker.release()
        return self.pending_counts()

    def _replay(self) -> None:
        """The flags here: the store's with the pending list applied."""
        for s, node in self._nodes.items():
            node[S.FLAG].data[...] = self._stored[s]
        for d in self._deltas:
            self._apply_points(d.points, d.flag)
        self._info = None

    @property
    def flag_token(self) -> str:
        """The *token* of the last ``apply_flag_deltas`` ("" after opening
        or a commit): a remote reader checks it to know its worker has
        the pending list."""
        return self._flag_token

    def pending_counts(self) -> dict[str, int]:
        """Solutions whose flag here differs from the store's:
        ``{"flagged", "unflagged"}``."""
        self.check_store()
        flagged = unflagged = 0
        for s, node in self._nodes.items():
            now, was = np.asarray(node[S.FLAG].data[0], bool), self._stored[s][0]
            flagged += int((now & ~was).sum())
            unflagged += int((~now & was).sum())
        return {"flagged": flagged, "unflagged": unflagged}

    def _apply_points(self, points, flagged: bool) -> int:
        """Set *flagged* on the solutions *points* name (``flags.Point``:
        time, antenna, spw, receptor, channel, each a value or ``"*"``).
        Returns how many changed.

        A point's time names an antenna's solution in a window when it is
        that antenna's nearest solution time there and close enough:
        within ``TIME_TOLERANCE``, or 0.4 of the antenna's shortest
        spacing between solutions in that window (one solution: half its
        interval, at least 30 s).  So a point taken in one window finds
        the same solution interval in another (TL016B's windows' times
        differ by a fraction of a second) and in another antenna (a Tsys
        table's antennas have times of their own), and never the
        neighbouring one.
        """
        from .flags import ANY, TIME_TOLERANCE
        if not points:
            return 0
        info = self.info()
        rec_names = list(info.receptors)
        changed = 0
        for s in sorted(self._nodes):
            pts = [p for p in points if p[2] == ANY or int(p[2]) == s]
            if not pts:
                continue
            ds = self._nodes[s].dataset
            times = ds[S.TIME].values.astype(np.float64)
            solved = (ds[S.SOURCE_ROW] >= 0).values                          # (time, antenna)
            interval = (ds[S.INTERVAL].values.astype(np.float64) if S.INTERVAL in ds
                        else np.zeros(solved.shape))
            ant_index = {str(n): i for i, n in enumerate(ds[S.ANTENNA].values.astype(str))}
            nchan, nlast = ds.sizes[S.FREQUENCY], ds.sizes[self._last]
            hit = np.zeros(self._stored[s].shape[1:], dtype=bool)          # (time, ant, chan, last)
            by_ant: dict[int, list] = {}
            for t, a, _w, r, c in pts:
                if r == ANY:
                    ri = -1
                elif str(r) in rec_names and rec_names.index(str(r)) < nlast:
                    ri = rec_names.index(str(r))
                else:
                    continue
                if c == ANY:
                    ci = -1
                elif 0 <= int(c) < nchan:
                    ci = int(c)
                else:
                    continue
                if a == ANY:
                    ants = range(solved.shape[1])
                elif str(a) in ant_index:
                    ants = (ant_index[str(a)],)
                else:
                    continue
                for ai in ants:
                    by_ant.setdefault(ai, []).append((t, ri, ci))
            for ai, items in by_ant.items():
                rows = np.nonzero(solved[:, ai])[0]
                if not rows.size:
                    continue
                tc = times[rows]
                if rows.size > 1:
                    tol = max(TIME_TOLERANCE, 0.4 * float(np.min(np.diff(tc))))
                else:
                    tol = max(TIME_TOLERANCE, 0.5 * float(interval[rows[0], ai]), 30.0)
                tq = np.array([np.nan if t == ANY else float(t) for t, _, _ in items])
                every = np.isnan(tq)
                j = np.clip(np.searchsorted(tc, np.where(every, tc[0], tq)), 1, rows.size - 1) \
                    if rows.size > 1 else np.zeros(len(items), np.int64)
                if rows.size > 1:
                    j = np.where(np.abs(tc[j - 1] - tq) <= np.abs(tc[j] - tq), j - 1, j)
                ok = every | (np.abs(tc[j] - tq) <= tol)
                for (t, ri, ci), jj, good, all_t in zip(items, j, ok, every):
                    if not good:
                        continue
                    ti = rows if all_t else rows[jj]
                    hit[ti, ai, slice(None) if ci < 0 else ci, slice(None) if ri < 0 else ri] = True
            values = self._nodes[s][S.FLAG].data[0]
            differ = hit & (values != bool(flagged))
            changed += int(differ.sum())
            values[differ] = bool(flagged)
        return changed

    # ---- FlagCommitter (toolbox/flagging/commit.py): the Export / commit menu ---------------

    def flag_commit_capabilities(self) -> dict[str, Any]:
        info = self.info()
        fmt = self._tree.attrs.get("source_format") or "?"
        source = str(info.source or "")
        ok = bool(info.can_write_flags) and not source.startswith("synthetic:")
        reason = "" if ok else (
            "the table was not read from a file" if source.startswith("synthetic:") or not source
            else f"flags cannot be written to a {fmt!r} source")
        return {"format": fmt, "write": ok, "write_reason": reason}

    def commit_pending_flags(self, deltas: Sequence[Any], **options) -> dict[str, Any]:
        """``FlagCommitter``: the store's flags with *deltas* applied, then
        written (``commit_flags``: backup, read back).  *options* go to
        ``commit_flags`` (``backup=``, ``verify=``, ``dry_run=``).

        The table is looked at first: written elsewhere since its flags
        were taken here, they are taken again and *deltas* applied on top
        (``check_store``), so the write keeps what was written there.  The
        report then says so: ``changed_elsewhere`` (flags changed there
        since they were taken here) and ``conflicts`` (of those, where
        *deltas* change them back)."""
        from .flags import CalFlagDelta
        self._deltas = [d if isinstance(d, CalFlagDelta) else CalFlagDelta.from_dict(d)
                        for d in deltas]
        if not self.check_store(force=True):
            self._replay()
        elsewhere = dict(self._elsewhere)
        rep = dict(self.commit_flags(**options))
        changes = int(rep.get("flagged", 0)) + int(rep.get("unflagged", 0))
        rep["values_written"] = rep.get("written", 0)
        rep["written"] = 0 if rep.get("dry_run") else changes
        rep["expected_changes"] = changes
        if "verified" not in rep and not rep.get("dry_run"):
            rep["verified"] = changes == 0           # nothing to write: the store already says it
        rep["changed_elsewhere"] = int(elsewhere["solutions"])
        rep["conflicts"] = int(elsewhere["conflicts"])
        if not rep.get("dry_run"):
            self._marker.release()
            self._elsewhere = _no_elsewhere()
        return rep

    def list_flag_backups(self) -> list[dict[str, Any]]:
        """``FlagCommitter``: the commit backups, newest first."""
        out = []
        for e in self.flag_backups():
            out.append({**e, "operations": None,
                        "summary": f"{e.get('flagged', 0)} flagged, "
                                   f"{e.get('unflagged', 0)} unflagged, {e.get('rows', 0)} row(s)"})
        return out

    def restore_flag_backup(self, backup_path: str) -> dict[str, Any]:
        """``FlagCommitter``: put back what a commit replaced."""
        return self.restore_flags(backup_path)
