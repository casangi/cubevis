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
times its median step) -- a scan change, a gap in the solutions.

No Bokeh; the reader is the only way to the data.
"""
from __future__ import annotations

from dataclasses import dataclass
from typing import Optional, Sequence, Tuple

import numpy as np

from ..gridplot.panel_spec import ColorBand, PanelSpec, RenderedPanel
from ..gridplot.points import PointLayer, rasterize

__all__ = ["CalView", "CalGridSource", "default_views", "FLAGGED_COLOR"]

#: flagged solutions, when shown (visplot's default for flagged data)
FLAGGED_COLOR = "#7f849c"

Viewport = Tuple[float, float, float, float]


@dataclass(frozen=True)
class CalView:
    """What each cell shows: *quantity* (a ``read`` quantity) against *x*
    ("time" or "frequency"), colored by *color_by* ("receptor" or "spw")."""
    quantity: str
    x: str = "time"
    color_by: str = "receptor"
    lines: bool = True
    errors: bool = True

    @property
    def name(self) -> str:
        q = _QUANTITY_NAMES.get(self.quantity, self.quantity.replace('_', ' ').capitalize())
        return f"{q} against {self.x}"


#: quantities whose names are not their capitalized identifiers
_QUANTITY_NAMES = {"snr": "SNR", "tsys": "Tsys", "disp_delay": "Dispersive delay"}


def default_views(info) -> list:
    """The views of a table of *info*'s type, the default first
    (proposal 3.4; C1a: the grids by antenna)."""
    have = {q.name for q in info.quantities}
    chans = any(w.nchan > 1 for w in info.spws)
    t = info.caltype
    if t in ("G", "T"):
        views = [CalView("phase"), CalView("amplitude")]
    elif t == "B":
        views = [CalView("amplitude", "frequency"), CalView("phase", "frequency")]
    elif t == "K":
        views = [CalView("delay")]
    elif t == "Fringe":
        views = [CalView("delay"), CalView("rate"), CalView("phase"), CalView("disp_delay")]
    elif t == "Tsys":
        views = [CalView("tsys")] + ([CalView("tsys", "frequency")] if chans else [])
    elif t == "Accor":
        views = [CalView("amplitude")]
    else:
        views = [CalView(info.quantities[0].name)] if info.quantities else []
    views = [v for v in views if v.quantity in have]
    views.append(CalView("snr", "frequency" if t == "B" else "time", errors=False))
    return views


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
                 show_flagged: bool = False, theme: str = "light", marker: float = 2.5) -> None:
        self.reader = reader
        self.info = reader.info()
        self.view = view or default_views(self.info)[0]
        self.spw = spw
        self.antennas = self._antenna_list(antennas)
        self.show_flagged = bool(show_flagged)
        self.theme = "dark" if theme == "dark" else "light"
        self.marker = float(marker)
        self._load()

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
            show_flagged: Optional[bool] = None, theme: Optional[str] = None) -> bool:
        """Change what the cells show (calplot's selection and view).
        Arguments left out stay as they are; ``spw=None`` and
        ``antennas=None`` (or empty) mean all.  The solutions are read
        again only when the view, the windows or the theme change.
        Returns whether anything changed."""
        reload = False
        changed = False
        if view is not None and view != self.view:
            self.view, reload = view, True
        if spw is not ...:
            spw = None if spw is None or len(spw) == 0 else sorted(int(w) for w in spw)
            if spw is not None and len(spw) == len(self.info.spws):
                spw = None
            if spw != (None if self.spw is None else sorted(self.spw)):
                self.spw, reload = spw, True
        if antennas is not ...:
            ants = self._antenna_list(antennas)
            if ants != self.antennas:
                self.antennas, changed = ants, True
        if show_flagged is not None and bool(show_flagged) != self.show_flagged:
            self.show_flagged, reload = bool(show_flagged), True
        if theme is not None:
            theme = "dark" if theme == "dark" else "light"
            if theme != self.theme:
                self.theme, reload = theme, True
        if reload:
            self._load()
        return reload or changed

    # ---- data -------------------------------------------------------------------------------

    def _load(self) -> None:
        v = self.view
        s = self.reader.read(v.quantity, spw=self.spw)
        self._units, conv = _display(v.quantity, s.units)
        self._label = s.label
        y = conv(s.y, s).astype(np.float64)
        err = None
        if v.errors and s.error is not None and _varies(s.error[~s.flag]):
            err = np.abs(conv(s.error, s).astype(np.float64))
        self.samples, self._y, self._err = s, y, err
        x = s.time if v.x == "time" else s.frequency
        self._x = x.astype(np.float64)
        if v.color_by == "spw":
            keys, names = s.spw, [f"spw {w.id}" for w in self.info.spws]
            ids = [w.id for w in self.info.spws]
            self._key = np.array([ids.index(k) for k in keys], dtype=np.int64)
        else:
            self._key, names = s.receptor, list(self.info.polarization or self.info.receptors)
        self._categories = tuple(names)
        from ..gridplot.palettes import categorical_cmap
        pal = categorical_cmap(theme=self.theme, n=2 * max(1, len(names)))
        self._colors = tuple(pal[2 * i] for i in range(len(names)))   # the dark half of each pair
        shown = np.ones(len(s), bool) if self.show_flagged else ~s.flag
        self._extent = self._full_extent(shown)

    def _full_extent(self, shown) -> Viewport:
        x, y = self._x[shown], self._y[shown]
        if x.size == 0:
            x, y = self._x, self._y
        if x.size == 0:
            return (0.0, 1.0, 0.0, 1.0)
        x0, x1 = float(np.nanmin(x)), float(np.nanmax(x))
        if self._units == "deg" and self.view.quantity == "phase":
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
        if self.view.x == "time":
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
                if v.x == "time" and x.size > 2:
                    dt = np.diff(x)
                    step = np.median(dt[dt > 0]) if (dt > 0).any() else 0.0
                    breaks = np.concatenate([[False], dt > 3 * step]) if step > 0 else None
                err = None if self._err is None else self._err[sel]
                layers.append(PointLayer(x, y, color, err=err, breaks=breaks,
                                         size=self.marker, line=v.lines))
        if self.show_flagged:
            f = cell & s.flag
            if f.any():
                layers.insert(0, PointLayer(self._x[f], self._y[f], FLAGGED_COLOR, marker="x",
                                            size=self.marker + 0.5, line=False))
        return layers

    def _spec(self, a: int, vp: Viewport, status: str, note: Optional[str]) -> PanelSpec:
        x0, x1, y0, y1 = vp
        title = self.info.antennas[a] if 0 <= a < len(self.info.antennas) else ""
        band = ColorBand(label=self.view.color_by.capitalize(), cmap=(), scaling="linear",
                         kind="categorical", categories=self._categories,
                         category_colors=dict(zip(self._categories, self._colors)))
        is_time = self.view.x == "time"
        return PanelSpec(kind="scatter", title=title, x_label="Time" if is_time else "Frequency",
                         y_label=self._label, x_range=(x0, x1), y_range=(y0, y1),
                         x_is_time=is_time, y_is_time=False, agg_n_x=0, agg_n_y=0,
                         color_mode="category", bands=(band,), status=status, note=note,
                         theme=self.theme, x_unit="s" if is_time else "Hz",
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
            if n == 0:
                vp = viewport or self._extent
                out.append(RenderedPanel(spec=self._spec(i, vp, "empty", "no solutions")))
                continue
            if nflag == n and not self.show_flagged:
                vp = viewport or self._extent
                out.append(RenderedPanel(spec=self._spec(i, vp, "empty", "all flagged")))
                continue
            vp = viewport or self._cell_extent(cell)
            img = rasterize(self._layers(cell), vp, size)
            out.append(RenderedPanel(spec=self._spec(i, vp, "ok", None), image=img, viewport=vp,
                                     own_scale=viewport is None))
        return out

    def _cell_extent(self, cell) -> Viewport:
        shown = cell if self.show_flagged else cell & ~self.samples.flag
        return self._full_extent(shown)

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
        parts = [name, self._categories[int(self._key[k])] if self.view.color_by == "receptor"
                 else f"{self.info.receptors[int(s.receptor[k])]}",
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
