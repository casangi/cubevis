########################################################################
#
# Copyright (C) 2026
# Associated Universities, Inc. Washington DC, USA.
#
# This script is free software; you can redistribute it and/or modify it
# under the terms of the GNU Library General Public License as published by
# the Free Software Foundation; either version 2 of the License, or (at your
# option) any later version.
#
# This library is distributed in the hope that it will be useful, but WITHOUT
# ANY WARRANTY; without even the implied warranty of MERCHANTABILITY or
# FITNESS FOR A PARTICULAR PURPOSE.  See the GNU Library General Public
# License for more details.
#
# You should have received a copy of the GNU Library General Public License
# along with this library; if not, write to the Free Software Foundation,
# Inc., 675 Massachusetts Ave, Cambridge, MA 02139, USA.
#
# Correspondence concerning AIPS++ should be adressed as follows:
#        Internet email: casa-feedback@nrao.edu.
#        Postal address: AIPS++ Project Office
#                        National Radio Astronomy Observatory
#                        520 Edgemont Road
#                        Charlottesville, VA 22903-2475 USA
#
########################################################################
"""The ``calplot`` task: a calibration table in its own browser tab.

Written by hand, not by ``scripts/sync_layers`` (visplot's task is
generated from ``VisibilityPlotter``'s signature); calplot's arguments are
few while it grows (slice C1b, 2026-12-17).  ``plotfile=`` (C1e1,
2026-12-18) writes PNG files instead of opening the window; ``kernel_name=``
(C1e3) reads the table on a remote kernel's host; Open cal table… comes in
C1e4.
"""
from __future__ import annotations

from typing import Optional
from uuid import uuid4


class _calplot:
    r"""
    Plot a calibration table: one small plot per antenna.

    The table opens to its type's first view (G and T: phase against
    time; B: amplitude against frequency; K: delay; Fringe: delay against
    time; Tsys: Tsys against time), with the other views of its type in
    the View drawer and on the toolbar (Quantity ◀ ▶).  ◀ ▶ beside Ant and
    SPW step one antenna or window at a time; the Data drawer ticks
    several.  Reads CASA tables without CASA (arcae).

    Parameters
    ----------
    caltable : str
        A CASA calibration table (G, T, B, K, Fringe, Tsys, Accor, ...),
        or a Zarr store of one written by ``cubevis.xarray.caltab``.
    view : int | str | None
        Which view opens: its index among the type's views, its name
        ("Rate against time") or its quantity ("rate").  Default: the
        type's first.
    spw : str | list | None
        Spectral windows shown, by id ("0,2" or [0, 2]).  Default all.
    antenna : str | list | None
        Antennas shown, by name or index ("BR,FD" or ["BR", "FD"]).
        Default all.
    show_flagged : bool
        Draw flagged solutions, as gray crosses.  Default False.
    theme : str | None
        "dark" or "light".  Default: the preference (Save my defaults…),
        else dark.
    gridrows, gridcols : int | None
        The grid's shape; default about square for the table's antennas
        (at most 6 x 6; more antennas are paged).
    refant : str | int | None
        Show phase, delay and rate relative to this antenna, as if the
        table had been solved with it as the reference.  Default: as
        solved.
    receptor_pair : bool
        The two receptors as one: amplitude (and Tsys, SNR) as their
        ratio, phase (and delay, rate) as their difference.
    unwrap : bool
        Phase unwrapped along time (frequency for B) instead of in ±180°.
    badge : str | None
        A statistic in each cell's corner: "noise" (from one solution to
        the next: smooth drifts and bandpass shapes leave it alone),
        "spread" (about each line's mean: they count), "flagged" (% of
        solutions), "snr" (median).  A cell far beyond the others on the worse side
        is outlined.
    worst_first : bool
        Order the cells by the badge's statistic, worst first (needs
        badge=).
    time_axis : str
        "clock" (default), or "index": time views against each solution
        time's place in the table, without the empty time between scans,
        the scan changes marked.
    plotfile : str | None
        Write PNG files instead of opening the window, and return their
        paths.  A template: ``{antenna}`` puts one antenna on each page
        and its name in the file name, ``{spw}`` gives each window pages
        of its own, ``{page}`` numbers them (``01``; ``{page:03d}``).
        Without ``{page}`` or ``{antenna}``, several pages are named
        ``<name>-pageNN.png``.  ``{table}`` is the table's file name and
        ``{view}`` the view, short (``delay-time``); a folder in the pattern
        is made.  Example: ``"{table}-plots/{antenna}-spw{spw}.png"``.
    exprange : str
        Which pages plotfile writes: "all" (default), "current" (the
        first), or numbers ("1-3,5").  With ``{antenna}`` a page is an
        antenna.
    dpi : int
        The PNGs' resolution for labels and lines (default 100); the
        plotted pixels stay as the window draws them.
    kernel_name : str | None
        Read the table on the host of this Jupyter kernel (``jupyter
        kernelspec list``; the kernels ``python -m cubevis.setup`` made),
        caltable then being a path there.  The window and any PNG files
        stay on this computer.  Default: read here.
    prefs : str | dict | bool | None
        The preferences: None (your file, ``~/.config/cubevis/prefs.json``,
        then ``$CUBEVIS_PREFS``), a file, a dict, or False (the built-in
        defaults only).  calplot's are its theme and Save PNG…'s pattern.

    Returns
    -------
    None, when the window is closed; with plotfile, the path written (or
    a list of paths).
    """

    def __call__(self, caltable: str, view=None, spw=None, antenna=None,
                 show_flagged: bool = False, theme: Optional[str] = None,
                 gridrows: Optional[int] = None, gridcols: Optional[int] = None,
                 refant=None, receptor_pair: bool = False, unwrap: bool = False,
                 badge: Optional[str] = None, worst_first: bool = False,
                 time_axis: str = "clock", plotfile: Optional[str] = None,
                 exprange: str = "all", dpi: int = 100, prefs=None,
                 kernel_name: Optional[str] = None):
        from cubevis import exe
        from cubevis.toolbox.calplot.cal_plotter import CalPlotter
        app = CalPlotter(caltable, view=view, spw=spw, antenna=antenna,
                         show_flagged=show_flagged, theme=theme, prefs=prefs,
                         kernel_name=kernel_name,
                         gridrows=gridrows, gridcols=gridcols, owns_window=True,
                         refant=refant, receptor_pair=receptor_pair, unwrap=unwrap,
                         badge=badge, worst_first=worst_first, time_axis=time_axis)
        if plotfile:
            try:
                return app.export_png(plotfile, exprange=exprange, dpi=dpi)
            finally:
                app.close()
        task_id = uuid4()
        context = exe.Context(exe.Mode.SYNC)
        bokeh_ui, exec_task = app(context, task_id)
        bokeh_ui.show()
        return context.execute(exec_task, task_id)

    def notebook(self, caltable: str, view=None, spw=None, antenna=None,
                 show_flagged: bool = False, theme: Optional[str] = None,
                 gridrows: Optional[int] = None, gridcols: Optional[int] = None,
                 refant=None, receptor_pair: bool = False, unwrap: bool = False,
                 badge: Optional[str] = None, worst_first: bool = False,
                 time_axis: str = "clock", plotfile: Optional[str] = None,
                 exprange: str = "all", dpi: int = 100, prefs=None,
                 kernel_name: Optional[str] = None):
        """The same window in a notebook cell (return it as the cell's
        value, or ``display`` it); with plotfile, the files' paths."""
        from cubevis.toolbox.calplot.cal_plotter import CalPlotter
        app = CalPlotter(caltable, view=view, spw=spw, antenna=antenna,
                          show_flagged=show_flagged, theme=theme, prefs=prefs,
                          kernel_name=kernel_name,
                          gridrows=gridrows, gridcols=gridcols, owns_window=False,
                          refant=refant, receptor_pair=receptor_pair, unwrap=unwrap,
                          badge=badge, worst_first=worst_first, time_axis=time_axis)
        if plotfile:
            try:
                return app.export_png(plotfile, exprange=exprange, dpi=dpi)
            finally:
                app.close()
        return app.show()


calplot = _calplot()
calplot.__doc__ = _calplot.__doc__
