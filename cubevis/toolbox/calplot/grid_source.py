"""grid_source.py -- a calibration table as a grid: one cell per antenna.

``CalGridSource`` is what calplot gives the grid view (``gridplot.
grid_view.GridView``; the ``GridSource`` protocol): the solutions of one
quantity of a ``CalTableReader``, one cell per antenna, drawn by
``gridplot.points.rasterize`` -- markers, lines joining the solutions in
order, error bars -- in a color per receptor or per spectral window
(``devel/notes/drs/calplot/calplot_c1_proposal.md``, slice C1a).

What a cell shows is a ``CalView``: a quantity against time or
frequency.  ``default_views(info)`` gives the views of a table's type
(section 3.4 of the proposal), the first being what a table opens to.

Units are the ones people read these tables in: phases in degrees,
delays in ns, rates in Hz (the axis says mHz; a rate is stored as s/s,
times the window's frequency), Tsys in K.

Error bars are drawn when the table's errors are errors: CASA writes one
value for every solution in many tables (1 for a fringe fit's phase,
delay and rate, 0.1 K for Tsys, 0 for a K table), which is not drawn.

Flagged solutions are hidden by default, and a line breaks where one was;
``show_flagged`` draws them as gray crosses.  A line also breaks where
the time to the next solution is much longer than usual (more than three
times its median step) -- a scan change -- and where the antenna has **no
solution** (slice C1c): a time of its window at which other antennas were
solved and it has no row.  The readout says so there.  In a ``ragged``
table (Tsys: each antenna has its own times) only the first rule holds.

Cells (C1d): a **badge** in each cell's corner gives a statistic of what
it shows (``stat``: the noise from one solution to the next, the spread
about each line's mean, the % flagged, the median SNR); a cell whose value is far beyond the median of the
cells, on the worse side, is **outlined**; ``worst_first`` orders the
cells by it (plan 9.4, items 7 and 8).  ``time_axis="index"`` draws time
views against each solution time's place in the table, so the empty
time between scans goes, with the scan changes marked.

Views (C1c) also say how they are laid out: ``layout="grid"``, one cell
per antenna, drawn here; or ``"one"``, one plot of the selected antennas
(K's delay against antenna, phases of all antennas overlaid), drawn with
Bokeh's own glyphs by ``panel.py``, which a cell also opens into.  A
view's ``also`` is a second quantity that panel shows below the first
(a gain's amplitude under its phase).

No Bokeh; the reader is the only way to the data.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

import numpy as np

from ..gridplot.panel_spec import ColorBand, PanelSpec, RenderedPanel
from ..gridplot.points import PointLayer, rasterize

__all__ = ["CalView", "CalGridSource", "default_views", "FLAGGED_COLOR", "PENDING_COLOR",
           "missing_times",
           "STATS", "TIME_AXES", "cell_statistic", "outliers", "solution_index", "scan_changes",
           "grid_views",
           "gap_breaks", "quantity_name"]

#: flagged solutions, when shown (visplot's default for flagged data)
FLAGGED_COLOR = "#7f849c"
#: flagged solutions not yet written, when shown (visplot's pending color, C2)
PENDING_COLOR = "#ff00ff"

Viewport = Tuple[float, float, float, float]


@dataclass(frozen=True)
class CalView:
    """What each cell shows: *quantity* (a ``read`` quantity) against *x*
    ("time", "frequency", or "antenna" in one plot), colored by *color_by*
    ("receptor", "spw", or "antenna" in one plot).  *layout*: "grid" (a
    cell per antenna) or "one" (one plot).  *also*: a second quantity the
    panel of one antenna shows below the first."""
    quantity: str
    x: str = "time"
    color_by: str = "receptor"
    lines: bool = True
    errors: bool = True
    layout: str = "grid"
    also: Optional[str] = None

    @property
    def name(self) -> str:
        q = quantity_name(self.quantity)
        if self.x == "antenna":
            return f"{q} by antenna"
        if self.color_by == "antenna":
            return f"{q} against {self.x}, antennas overlaid"
        return f"{q} against {self.x}"


def quantity_name(quantity: str) -> str:
    """A quantity as a view names it ("SNR", "Dispersive delay")."""
    return _QUANTITY_NAMES.get(quantity, quantity.replace("_", " ").capitalize())


#: quantities whose names are not their capitalized identifiers
_QUANTITY_NAMES = {"snr": "SNR", "tsys": "Tsys", "disp_delay": "Dispersive delay"}


def default_views(info) -> list:
    """The views of a table of *info*'s type, the default first
    (proposal section 3.4)."""
    have = {q.name for q in info.quantities}
    chans = any(w.nchan > 1 for w in info.spws)
    t = info.caltype
    one = dict(layout="one", color_by="antenna", errors=False)
    if t in ("G", "T"):
        views = [CalView("phase", also="amplitude"), CalView("amplitude"),
                 CalView("phase", **one), CalView("amplitude", **one)]
    elif t == "B":
        views = [CalView("amplitude", "frequency", also="phase"), CalView("phase", "frequency")]
    elif t == "K":
        views = [CalView("delay", "antenna", layout="one", lines=False), CalView("delay")]
    elif t == "Fringe":
        views = [CalView("delay"), CalView("rate"), CalView("phase"), CalView("disp_delay")]
    elif t == "Tsys":
        views = [CalView("tsys")] + ([CalView("tsys", "frequency")] if chans else [])
    elif t == "Accor":
        views = [CalView("amplitude")]
    else:
        # a type calplot does not know: each stored parameter against antenna
        stored = [q.name for q in info.quantities if q.name != "snr"]
        views = ([CalView(q, "antenna", layout="one", lines=False) for q in stored]
                 + [CalView(q) for q in stored])
    views = [v for v in views if v.quantity in have]
    if v_also_missing := [v for v in views if v.also and v.also not in have]:
        views = [CalView(v.quantity, v.x, v.color_by, v.lines, v.errors, v.layout)
                 if v in v_also_missing else v for v in views]
    if "snr" in have:
        views.append(CalView("snr", "frequency" if t == "B" else "time", errors=False))
    return views


PHASE_MODES = ("wrapped", "unwrapped")
#: what a badge may give: the noise from one solution to the next (RMS of
#: successive differences / sqrt 2; ignores drifts and shapes), the spread
#: about each line's mean (phase about its circular mean; includes them),
#: the % of solutions flagged, the median SNR
STATS = ("noise", "spread", "flagged", "snr")
#: which way is worse, per statistic
_WORSE_HIGH = {"noise": True, "spread": True, "flagged": True, "snr": False}
#: an outlier's outline
OUTLIER_COLOR = "#f08c00"
#: a scan change on a "solutions in order" axis
SCAN_LINE_COLOR = "#7f7f7f"
TIME_AXES = ("clock", "index")


def solution_index(times: np.ndarray, every: np.ndarray) -> np.ndarray:
    """Each of *times*' place among the sorted solution times *every*."""
    return np.searchsorted(every, times).astype(np.float64)


def scan_changes(s, every: np.ndarray) -> list:
    """Positions between solution times (k - 0.5) where the scan changes,
    for a "solutions in order" axis over the solution times *every*."""
    if len(every) < 2 or not len(s):
        return []
    k = np.searchsorted(every, s.time)
    scan_of = np.full(len(every), -1, np.int64)
    scan_of[k] = s.scan
    return [i - 0.5 for i in range(1, len(every))
            if scan_of[i] != scan_of[i - 1] and scan_of[i] >= 0 and scan_of[i - 1] >= 0]


def cell_statistic(stat: str, y: np.ndarray, flag: np.ndarray, groups: np.ndarray,
                   phase: bool, x: Optional[np.ndarray] = None) -> float:
    """*stat* over one cell's solutions, the unflagged ones, line by line
    (*groups*; ordered along *x*):

    * "noise" -- the RMS of the differences between successive solutions,
      divided by sqrt 2: the scatter of one solution about the next, which
      a smooth drift or a bandpass shape hardly changes (for white noise
      it is the noise's standard deviation);
    * "spread" -- the RMS about each line's mean: drifts and shapes
      included;
    * "flagged" -- the % flagged (all of them);
    * "snr" -- the median (*y* being SNR).

    *phase* (degrees): differences taken around the circle, the mean the
    circular mean.  NaN when there is nothing to say."""
    if not len(y):
        return float("nan")
    if stat == "flagged":
        return 100.0 * float(flag.mean())
    good = ~flag & np.isfinite(y)
    if stat == "snr":
        return float(np.median(y[good])) if good.any() else float("nan")
    dev = []
    _, inv = np.unique(groups[good], axis=0, return_inverse=True)
    inv = inv.ravel()
    yg = y[good]
    xg = None if x is None else x[good]
    for g in range(int(inv.max()) + 1 if inv.size else 0):
        v = yg[inv == g]
        if v.size < 2:
            continue
        if stat == "noise":
            if xg is not None:
                v = v[np.argsort(xg[inv == g], kind="stable")]
            d = np.diff(v)
            if phase:
                d = (d + 180.0) % 360.0 - 180.0
            dev.append(d / np.sqrt(2.0))
            continue
        if phase:
            c = np.degrees(np.angle(np.mean(np.exp(1j * np.radians(v)))))
            dev.append((v - c + 180.0) % 360.0 - 180.0)
        else:
            dev.append(v - v.mean())
    if not dev:
        return float("nan")
    d = np.concatenate(dev)
    return float(np.sqrt(np.mean(d * d)))


def outliers(values: dict, stat: str) -> set:
    """Keys of *values* (finite ones) far beyond their median on the worse
    side: more than three robust sigmas (1.4826 x the median absolute
    deviation), and more than 5 percentage points (flagged) or 10% of the
    median (the others)."""
    v = {k: x for k, x in values.items() if np.isfinite(x)}
    if len(v) < 3:
        return set()
    arr = np.array(list(v.values()))
    med = float(np.median(arr))
    sig = 1.4826 * float(np.median(np.abs(arr - med)))
    floor = 5.0 if stat == "flagged" else 0.1 * abs(med)
    sign = 1.0 if _WORSE_HIGH[stat] else -1.0
    return {k for k, x in v.items() if sign * (x - med) > max(3 * sig, floor)}


def read_options(info, view: "CalView", quantity: str, *, refant: Optional[int] = None,
                 receptor_pair: bool = False, phase: str = "wrapped") -> dict:
    """The ``CalTableReader.read`` arguments for the phase and receptor
    options (C1d), keeping only those that apply to *quantity*:
    ``refant`` to phase-like quantities, ``receptor_pair`` to a table
    with two receptors, ``unwrap`` (from *phase*) to phase drawn against
    time or frequency."""
    from .reader import REREFERENCED
    out: dict = {}
    if refant is not None and quantity in REREFERENCED:
        out["refant"] = int(refant)
    if receptor_pair and len(info.receptors) >= 2:
        out["receptor_pair"] = True
    units = next((q.units for q in info.quantities if q.name == quantity), "")
    if phase == "unwrapped" and units == "rad" and view.x in ("time", "frequency"):
        out["unwrap"] = view.x
    return out


def options_note(info, view: "CalView", quantity: str, *, refant: Optional[int] = None,
                 receptor_pair: bool = False, phase: str = "wrapped") -> str:
    """Why an option chosen does not change what *quantity* shows, or ""."""
    got = read_options(info, view, quantity, refant=refant, receptor_pair=receptor_pair,
                       phase=phase)
    notes = []
    if refant is not None and "refant" not in got:
        notes.append("relative to an antenna: phase-like quantities only")
    if receptor_pair and "receptor_pair" not in got:
        notes.append("receptor ratio: the table has one receptor")
    if phase == "unwrapped" and "unwrap" not in got:
        notes.append("unwrapped: phase only")
    return "; ".join(notes)


def receptor_names(s, info) -> list:
    """The receptors of samples *s* by what they are: the polarizations
    when known; a pair's one name ("R/L") after ``receptor_pair``."""
    if tuple(s.receptors) != tuple(info.receptors):
        return list(s.receptors)
    return list(info.polarization or info.receptors)


def grid_views(info) -> list:
    """The views of :func:`default_views` drawn as a grid (C1a's)."""
    return [v for v in default_views(info) if v.layout == "grid"]


def missing_times(samples, ragged: bool = False) -> dict:
    """``{(antenna, spw): times}``: the solution times of each window at
    which some antenna has a row and this one has none (no solution).
    Empty for a ``ragged`` table, where those are the other antennas' own
    times."""
    out: dict = {}
    if ragged or len(samples) == 0:
        return out
    for w in np.unique(samples.spw):
        in_w = samples.spw == w
        every = np.unique(samples.time[in_w])
        for a in np.unique(samples.antenna[in_w]):
            have = np.unique(samples.time[in_w & (samples.antenna == a)])
            miss = np.setdiff1d(every, have, assume_unique=True)
            if miss.size:
                out[(int(a), int(w))] = miss
    return out


def gap_breaks(t: np.ndarray, missing: Optional[np.ndarray]) -> Optional[np.ndarray]:
    """For solutions at sorted times *t*: True at *i* where the line from
    *i - 1* to *i* should not be drawn -- a step more than three times the
    median (a scan change), or a time in *missing* between them."""
    if t.size < 2:
        return None
    dt = np.diff(t)
    pos = dt[dt > 0]
    breaks = np.zeros(t.size, bool)
    if pos.size:
        breaks[1:] |= dt > 3 * float(np.median(pos))
    if missing is not None and missing.size:
        # a missing time strictly between t[i-1] and t[i]
        k = np.searchsorted(missing, t, side="left")          # first missing >= t[i]
        j = np.searchsorted(missing, t, side="right")         # first missing > t[i]
        breaks[1:] |= k[1:] > j[:-1]
    return breaks if breaks.any() else None


# quantity -> (display units, how a stored value becomes one)
def _display(quantity: str, units: str):
    if units == "rad":
        return "deg", lambda v, s: np.degrees(v)
    if quantity == "delay" and units == "s":
        return "ns", lambda v, s: v * 1e9
    if quantity == "rate" and units == "":
        return "Hz", lambda v, s: v * s.frequency                       # s/s x Hz
    return units, lambda v, s: v


def _varies(err: np.ndarray) -> bool:
    """Whether stored errors are errors: CASA fills the parameter error
    of many tables with one value for every solution (1 for a fringe
    table's phase, rate and delay; 0.1 K for Tsys; 0 for K), which an
    error bar would misrepresent."""
    e = err[np.isfinite(err)]
    return e.size > 1 and float(e.max()) > float(e.min())


class CalGridSource:
    """The cells of a calibration table, one per antenna.

    Parameters
    ----------
    reader : ``CalTableReader``
    view : ``CalView`` (default: the table type's first)
    spw : the windows to show (default all)
    antennas : the antennas to show, as indices into ``info.antennas``,
        one cell each in that order (default all)
    show_flagged : draw flagged solutions (gray crosses)
    theme : "light" or "dark" (the colors)
    marker : marker radius, px
    """

    def __init__(self, reader, view: Optional[CalView] = None, *, spw=None,
                 antennas: Optional[Sequence[int]] = None,
                 show_flagged: bool = False, theme: str = "light", marker: float = 2.5,
                 refant: Optional[int] = None, receptor_pair: bool = False,
                 phase: str = "wrapped", stat: Optional[str] = None,
                 worst_first: bool = False, time_axis: str = "clock") -> None:
        self.reader = reader
        self.info = reader.info()
        self.view = self._grid_view(view)
        self.spw = spw
        self.antennas = self._antenna_list(antennas)
        #: the phase and receptor options (C1d): see ``read_options``
        self.refant = None if refant is None else int(refant)
        self.receptor_pair = bool(receptor_pair)
        self.phase = phase if phase in PHASE_MODES else "wrapped"
        #: the cells' badges, order and time axis (C1d): see the module's notes
        self.stat = stat if stat in STATS else None
        self.worst_first = bool(worst_first)
        self.time_axis = time_axis if time_axis in TIME_AXES else "clock"
        self._selected = list(self.antennas)            # as chosen; antennas: as shown
        self.show_flagged = bool(show_flagged)
        self.theme = "dark" if theme == "dark" else "light"
        self.marker = float(marker)
        self._load()

    def _grid_view(self, view: Optional[CalView]) -> CalView:
        """*view*, or the type's first grid view; a "one" view is not a grid's."""
        if view is not None:
            if view.layout != "grid":
                raise ValueError(f"{view.name!r} is one plot, not a grid (calplot's panel)")
            return view
        for v in default_views(self.info):
            if v.layout == "grid":
                return v
        q = self.info.quantities[0].name if self.info.quantities else "snr"
        return CalView(q)

    def _antenna_list(self, antennas) -> list:
        n = len(self.info.antennas)
        if antennas is None or len(antennas) == 0:
            return list(range(n))
        out = [int(a) for a in antennas]
        bad = [a for a in out if not 0 <= a < n]
        if bad:
            raise ValueError(f"no antenna {bad[0]}: the table has {n}")
        return out

    def set(self, *, view: Optional[CalView] = None, spw=..., antennas=...,
            show_flagged: Optional[bool] = None, theme: Optional[str] = None,
            refant=..., receptor_pair: Optional[bool] = None,
            phase: Optional[str] = None, stat=..., worst_first: Optional[bool] = None,
            time_axis: Optional[str] = None) -> bool:
        """Change what the cells show (calplot's selection and view).
        Arguments left out stay as they are; ``spw=None`` and
        ``antennas=None`` (or empty) mean all.  The solutions are read
        again only when the view, the windows or the theme change.
        Returns whether anything changed."""
        reload = False
        changed = False
        if view is not None and view != self.view:
            self.view, reload = self._grid_view(view), True
        if spw is not ...:
            spw = None if spw is None or len(spw) == 0 else sorted(int(w) for w in spw)
            if spw is not None and len(spw) == len(self.info.spws):
                spw = None
            if spw != (None if self.spw is None else sorted(self.spw)):
                self.spw, reload = spw, True
        if antennas is not ...:
            ants = self._antenna_list(antennas)
            if ants != self._selected:
                self._selected, changed = ants, True
        if show_flagged is not None and bool(show_flagged) != self.show_flagged:
            self.show_flagged, reload = bool(show_flagged), True
        if refant is not ...:
            refant = None if refant is None or int(refant) < 0 else int(refant)
            if refant != self.refant:
                self.refant, reload = refant, True
        if receptor_pair is not None and bool(receptor_pair) != self.receptor_pair:
            self.receptor_pair, reload = bool(receptor_pair), True
        if phase is not None:
            phase = phase if phase in PHASE_MODES else "wrapped"
            if phase != self.phase:
                self.phase, reload = phase, True
        if time_axis is not None:
            time_axis = time_axis if time_axis in TIME_AXES else "clock"
            if time_axis != self.time_axis:
                self.time_axis, reload = time_axis, True
        if stat is not ...:
            stat = stat if stat in STATS else None
            if stat != self.stat:
                self.stat, changed = stat, True
        if worst_first is not None and bool(worst_first) != self.worst_first:
            self.worst_first, changed = bool(worst_first), True
        if theme is not None:
            theme = "dark" if theme == "dark" else "light"
            if theme != self.theme:
                self.theme, reload = theme, True
        if reload:
            self._load()
        elif changed:
            self._order()
        return reload or changed

    def reload(self) -> None:
        """Read the solutions again: their flags changed (C2)."""
        self._load()

    # ---- data -------------------------------------------------------------------------------

    def _options(self) -> dict:
        return dict(refant=self.refant, receptor_pair=self.receptor_pair, phase=self.phase)

    def options_note(self) -> str:
        """Why a phase or receptor option does not apply to the view, or ""."""
        return options_note(self.info, self.view, self.view.quantity, **self._options())

    def labels_receptors(self) -> list:
        """The receptors as drawn (a pair's name after ``receptor_pair``)."""
        return receptor_names(self.samples, self.info)

    def _load(self) -> None:
        v = self.view
        s = self.reader.read(v.quantity, spw=self.spw,
                             **read_options(self.info, v, v.quantity, **self._options()))
        self._units, conv = _display(v.quantity, s.units)
        self._label = s.label
        y = conv(s.y, s).astype(np.float64)
        err = None
        if v.errors and s.error is not None and _varies(s.error[~s.flag]):
            err = np.abs(conv(s.error, s).astype(np.float64))
        self.samples, self._y, self._err = s, y, err
        x = s.time if v.x == "time" else s.frequency
        self._x = x.astype(np.float64)
        #: a "solutions in order" axis: the table's solution times, and where
        #: the scan changes between them
        self._times = None
        self._scan_lines: list = []
        if v.x == "time" and self.time_axis == "index":
            self._times = np.unique(s.time)
            self._x = solution_index(s.time, self._times)
            self._scan_lines = scan_changes(s, self._times)
        if v.color_by == "spw":
            keys, names = s.spw, [f"spw {w.id}" for w in self.info.spws]
            ids = [w.id for w in self.info.spws]
            self._key = np.array([ids.index(k) for k in keys], dtype=np.int64)
        else:
            self._key, names = s.receptor, receptor_names(s, self.info)
        self._categories = tuple(names)
        from ..gridplot.palettes import categorical_cmap
        pal = categorical_cmap(theme=self.theme, n=2 * max(1, len(names)))
        self._colors = tuple(pal[2 * i] for i in range(len(names)))   # the dark half of each pair
        shown = np.ones(len(s), bool) if self.show_flagged else ~s.flag
        self._extent = self._full_extent(shown)
        self._missing = missing_times(s, self.info.ragged) if v.x == "time" else {}
        # the missing solutions where the x axis has them
        self._missing_x = ({k: solution_index(m, self._times) for k, m in self._missing.items()}
                           if self._times is not None else self._missing)
        self._order()

    # ---- the cells' statistic and order -----------------------------------------------------
    def _order(self) -> None:
        """The cells' statistic, outliers and order, for ``stat`` and
        ``worst_first`` over the antennas chosen."""
        self._stats: dict = {}
        self._outliers: set = set()
        if self.stat:
            s = self.samples
            if self.stat == "snr":
                q = [q.name for q in self.info.quantities]
                ys = (self.reader.read("snr", spw=self.spw) if "snr" in q else None)
            for a in self._selected:
                if self.stat == "snr":
                    if ys is None:
                        continue
                    m = ys.antenna == a
                    y, f, g = ys.y[m], ys.flag[m], np.zeros((int(m.sum()), 1))
                else:
                    m = s.antenna == a
                    y, f = self._y[m], s.flag[m]
                    other = s.channel[m] if self.view.x == "time" else s.time_index[m]
                    g = np.stack([s.spw[m], s.receptor[m], other], 1)
                phase = (self.view.quantity == "phase" and self._units == "deg"
                         and self.phase != "unwrapped")
                xs = None if self.stat == "snr" else self._x[m]
                self._stats[a] = cell_statistic(self.stat, y, f, g, phase, xs)
            self._outliers = outliers(self._stats, self.stat)
        ants = list(self._selected)
        if self.stat and self.worst_first:
            worse = _WORSE_HIGH[self.stat]
            fin = [a for a in ants if np.isfinite(self._stats.get(a, np.nan))]
            fin.sort(key=lambda a: self._stats[a], reverse=worse)
            ants = fin + [a for a in ants if a not in fin]
        self.antennas = ants

    def badge(self, ant: int) -> str:
        """The badge of antenna *ant*'s cell ("" with no ``stat``)."""
        v = self._stats.get(ant, np.nan) if self.stat else np.nan
        if not np.isfinite(v):
            return ""
        if self.stat == "flagged":
            return f"{v:.0f}% flagged" if v >= 1 or v == 0 else f"{v:.1f}% flagged"
        if self.stat == "snr":
            return f"SNR {v:.3g}"
        from ..gridplot.tick_format import si_scale
        sign = "\u03c3" if self.stat == "noise" else "\u00b1"     # noise; spread
        if self._units == "deg":
            return f"{sign} {v:.3g}\u00b0"
        shown, unit = si_scale(v, self._units) if self._units else (v, "")
        return f"{sign} {shown:.3g} {unit}".rstrip()

    def stat_note(self) -> str:
        """Why the statistic chosen says nothing here, or ""."""
        if self.stat == "snr" and "snr" not in [q.name for q in self.info.quantities]:
            return "this table has no SNR"
        return ""

    def _full_extent(self, shown) -> Viewport:
        x, y = self._x[shown], self._y[shown]
        if x.size == 0:
            x, y = self._x, self._y
        if x.size == 0:
            return (0.0, 1.0, 0.0, 1.0)
        x0, x1 = float(np.nanmin(x)), float(np.nanmax(x))
        if self._units == "deg" and self.view.quantity == "phase" and self.phase != "unwrapped":
            y0, y1 = -180.0, 180.0
        else:
            lo, hi = y, y
            if self._err is not None:
                e = self._err[shown] if x.size == int(shown.sum()) else self._err
                e = np.where(np.isfinite(e), e, 0)
                lo, hi = y - e, y + e
            y0, y1 = float(np.nanmin(lo)), float(np.nanmax(hi))
            if self.view.quantity in ("amplitude", "tsys", "snr") and y0 >= 0:
                y0 = 0.0 if y0 < 0.25 * y1 else y0
            dy = (y1 - y0) * 0.05 or max(abs(y1) * 0.05, 1.0)
            y0, y1 = y0 - (dy if y0 != 0.0 else 0.0), y1 + dy
        dx = (x1 - x0) * 0.02 or 1.0
        return (x0 - dx, x1 + dx, y0, y1)

    def _cell(self, ant: int):
        """The samples of antenna *ant* (a mask over ``samples``)."""
        return self.samples.antenna == ant

    def _ant(self, index: int) -> int:
        """The antenna of cell *index*, or -1."""
        return self.antennas[index] if 0 <= index < len(self.antennas) else -1

    # ---- GridSource -------------------------------------------------------------------------

    def labels(self) -> Sequence[str]:
        return [self.info.antennas[a] for a in self.antennas]

    def axis_names(self) -> Tuple[str, str]:
        """The axes' names, with the unit their ticks are in: the SI
        prefix the tick labels take from the extent (a rate in mHz)."""
        from ..gridplot.tick_format import si_prefix
        x0, x1, y0, y1 = self._extent
        if self.view.x == "time" and self._times is not None:
            x = "Solution, in time order (scan changes marked)"
        elif self.view.x == "time":
            x = "Time (UTC)"
        else:
            x = f"Frequency ({si_prefix(x0, x1, 'Hz')[1]})"
        unit = si_prefix(y0, y1, self._units)[1] if self._units else ""
        return x, (f"{self._label} ({unit})" if unit else self._label)

    def extent(self) -> Viewport:
        return self._extent

    def _layers(self, cell) -> list:
        s, v = self.samples, self.view
        layers = []
        hidden = s.flag                         # drawn apart, as crosses, when shown
        for k, color in enumerate(self._colors):
            m = cell & (self._key == k)
            if not m.any():
                continue
            # one line per (spw, receptor, channel) against time, or per
            # (spw, receptor, solution time) against frequency
            if v.x == "time":
                groups = np.stack([s.spw[m], s.receptor[m], s.channel[m]], 1)
            else:
                groups = np.stack([s.spw[m], s.receptor[m], s.time_index[m]], 1)
            idx = np.nonzero(m)[0]
            _, inverse = np.unique(groups, axis=0, return_inverse=True)
            for g in range(int(inverse.max()) + 1):
                sel = idx[inverse.ravel() == g]
                sel = sel[np.argsort(self._x[sel], kind="stable")]
                y = self._y[sel].copy()
                y[hidden[sel]] = np.nan                                  # a line breaks there
                x = self._x[sel]
                breaks = None
                if v.x == "time":
                    breaks = gap_breaks(s.time[sel], self._missing.get((int(s.antenna[sel[0]]),
                                                                        int(s.spw[sel[0]]))))
                err = None if self._err is None else self._err[sel]
                layers.append(PointLayer(x, y, color, err=err, breaks=breaks,
                                         size=self.marker, line=v.lines))
        if self._scan_lines:
            x0, x1, y0, y1 = self._extent
            span = (y1 - y0) or 1.0
            for b in self._scan_lines:
                layers.insert(0, PointLayer(np.array([b, b]), np.array([y0 - 50 * span,
                                                                          y1 + 50 * span]),
                                            SCAN_LINE_COLOR, size=0.0, line=True))
        if self.show_flagged:
            pend = s.pending if s.pending is not None else np.zeros(len(s), bool)
            for f, color in ((cell & s.flag & ~pend, FLAGGED_COLOR),
                             (cell & s.flag & pend, PENDING_COLOR)):     # not yet written
                if f.any():
                    layers.insert(0, PointLayer(self._x[f], self._y[f], color, marker="x",
                                                size=self.marker + 0.5, line=False))
        return layers

    def _spec(self, a: int, vp: Viewport, status: str, note: Optional[str]) -> PanelSpec:
        x0, x1, y0, y1 = vp
        title = self.info.antennas[a] if 0 <= a < len(self.info.antennas) else ""
        band = ColorBand(label=self.view.color_by.capitalize(), cmap=(), scaling="linear",
                         kind="categorical", categories=self._categories,
                         category_colors=dict(zip(self._categories, self._colors)))
        is_time = self.view.x == "time" and self._times is None
        return PanelSpec(kind="scatter", title=title,
                         x_label="Time" if is_time else ("Solution" if self.view.x == "time"
                                                         else "Frequency"),
                         y_label=self._label, x_range=(x0, x1), y_range=(y0, y1),
                         x_is_time=is_time, y_is_time=False, agg_n_x=0, agg_n_y=0,
                         color_mode="category", bands=(band,), status=status, note=note,
                         theme=self.theme,
                         x_unit="s" if is_time else ("" if self.view.x == "time" else "Hz"),
                         y_unit=self._units, time_labels="utc")

    def render(self, indices: Sequence[int], viewport: Optional[Viewport],
               size: Tuple[int, int]) -> Sequence[RenderedPanel]:
        out = []
        for index in indices:
            i = self._ant(index)
            if i < 0:
                out.append(RenderedPanel(spec=self._spec(i, viewport or self._extent, "empty",
                                                         "no such antenna")))
                continue
            cell = self._cell(i)
            n = int(cell.sum())
            nflag = int((cell & self.samples.flag).sum())
            mark = dict(badge=self.badge(i),
                        outline=OUTLIER_COLOR if i in self._outliers else None)
            if n == 0:
                vp = viewport or self._extent
                out.append(RenderedPanel(spec=self._spec(i, vp, "empty", "no solutions"), **mark))
                continue
            if nflag == n and not self.show_flagged:
                vp = viewport or self._extent
                out.append(RenderedPanel(spec=self._spec(i, vp, "empty", "all flagged"), **mark))
                continue
            vp = viewport or self._cell_extent(cell)
            img = rasterize(self._layers(cell), vp, size)
            out.append(RenderedPanel(spec=self._spec(i, vp, "ok", None), image=img, viewport=vp,
                                     own_scale=viewport is None, **mark))
        return out

    def _cell_extent(self, cell) -> Viewport:
        shown = cell if self.show_flagged else cell & ~self.samples.flag
        return self._full_extent(shown)

    def _gap_near(self, ant: int, x: float, within: float) -> str:
        """"<antenna>: no solution at <time>" when the time of the pointer is
        nearer a missing solution of *ant* than *within* (its nearest one)."""
        best = None
        for (a, w), miss in self._missing_x.items():
            if a != ant:
                continue
            i = int(np.argmin(np.abs(miss - x)))
            d = abs(float(miss[i]) - x)
            if d < within and (best is None or d < best[0]):
                best = (d, float(self._missing[(a, w)][i]), w)
        if best is None:
            return ""
        import datetime
        t = datetime.datetime.fromtimestamp(best[1], datetime.timezone.utc)
        return (f"{self.info.antennas[ant]}  spw {best[2]}  {t:%Y-%m-%d %H:%M:%S}  "
                "no solution")

    def probe(self, index: int, x: float, y: float) -> str:
        """The solution nearest (x, y) in cell *index*."""
        index = self._ant(index)
        if index < 0:
            return ""
        s = self.samples
        cell = self._cell(index)
        if not self.show_flagged:
            cell = cell & ~s.flag
        idx = np.nonzero(cell)[0]
        name = self.info.antennas[index]
        if idx.size == 0:
            return f"{name}: no solutions shown"
        x0, x1, y0, y1 = self._extent
        d = (((self._x[idx] - x) / ((x1 - x0) or 1.0)) ** 2
             + ((self._y[idx] - y) / ((y1 - y0) or 1.0)) ** 2)
        k = idx[int(np.nanargmin(d))]
        gap = self._gap_near(index, x, abs(float(self._x[k]) - x))
        if gap:
            return gap
        parts = [name, self._categories[int(self._key[k])] if self.view.color_by == "receptor"
                 else f"{receptor_names(s, self.info)[int(s.receptor[k])]}",
                 f"spw {int(s.spw[k])}"]
        if self.view.x == "time":
            import datetime
            t = datetime.datetime.fromtimestamp(float(s.time[k]), datetime.timezone.utc)
            parts.append(t.strftime("%Y-%m-%d %H:%M:%S"))
        else:
            parts.append(f"{s.frequency[k] / 1e9:.6f} GHz (ch {int(s.channel[k])})")
        value = float(self._y[k])
        if abs(value) < 1e-6 * max(abs(y0), abs(y1)):     # 0 to the axis's precision
            value = 0.0
        from ..gridplot.tick_format import si_scale
        shown_v, unit = si_scale(float(value), self._units) if self._units else (float(value), "")
        text = f"{self._label} {shown_v:.4g} {unit}".rstrip()
        if self._err is not None and np.isfinite(self._err[k]):
            text += f" \u00b1 {self._err[k] * (shown_v / value if value else 1):.2g}"
        parts.append(text)
        if s.scans:
            parts.append(f"scan {s.scans[int(s.scan[k])]}")
        if s.refant is not None and s.refant[k] >= 0 and s.refant[k] != index:
            parts.append(f"ref {self.info.antennas[int(s.refant[k])]}")
        if s.flag[k]:
            parts.append("(flagged)")
        return "  ".join(parts)
