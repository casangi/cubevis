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
few while it grows (slice C1b, 2026-12-17).  ``plotfile=``, remote kernels
and Open cal table… come in C1e.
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
        "dark" (default) or "light".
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

    Returns
    -------
    None, when the window is closed.
    """

    def __call__(self, caltable: str, view=None, spw=None, antenna=None,
                 show_flagged: bool = False, theme: Optional[str] = None,
                 gridrows: Optional[int] = None, gridcols: Optional[int] = None,
                 refant=None, receptor_pair: bool = False, unwrap: bool = False,
                 badge: Optional[str] = None, worst_first: bool = False,
                 time_axis: str = "clock"):
        from cubevis import exe
        from cubevis.toolbox.calplot.cal_plotter import CalPlotter
        app = CalPlotter(caltable, view=view, spw=spw, antenna=antenna,
                         show_flagged=show_flagged, theme=theme or "dark",
                         gridrows=gridrows, gridcols=gridcols, owns_window=True,
                         refant=refant, receptor_pair=receptor_pair, unwrap=unwrap,
                         badge=badge, worst_first=worst_first, time_axis=time_axis)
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
                 time_axis: str = "clock"):
        """The same window in a notebook cell (return it as the cell's
        value, or ``display`` it)."""
        from cubevis.toolbox.calplot.cal_plotter import CalPlotter
        return CalPlotter(caltable, view=view, spw=spw, antenna=antenna,
                          show_flagged=show_flagged, theme=theme or "dark",
                          gridrows=gridrows, gridcols=gridcols, owns_window=False,
                          refant=refant, receptor_pair=receptor_pair, unwrap=unwrap,
                          badge=badge, worst_first=worst_first, time_axis=time_axis).show()


calplot = _calplot()
calplot.__doc__ = _calplot.__doc__
