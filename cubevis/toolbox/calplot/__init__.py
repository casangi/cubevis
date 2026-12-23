"""``cubevis.toolbox.calplot`` -- plotting calibration tables.

The application, ``cubevis.calplot(caltable=...)``, is being built in
stages (C1 and C2, ``devel/notes/drs/calplot/calplot_c1_proposal.md``).
Its window is ``cal_plotter.CalPlotter`` (C1b): the shared window of
``cubevis.toolbox.window`` around a grid of antennas
(``grid_source.CalGridSource``, C1a).  What it stands on:

``CalTableReader``
    A calibration table as calplot uses one: what it is (``info``), its
    solutions by selection as flat arrays (``read``), a delay table as the
    phase it applies (``evaluate``), and flags set by selection and written
    back (``set_flags``, ``commit_flags``)::

        from cubevis.toolbox.calplot import CalTableReader
        reader = CalTableReader.open("cal.G")
        s = reader.read("phase", antenna="ea05")

    It reads CASA calibration tables (with arcae: no CASA needed), and
    trees saved to Zarr; the data layer is ``cubevis.xarray.caltab``.

``flags`` (C2a)
    Flag operations on solutions (``CalFlagDelta``, ``CalFlagDB``) and how
    a box or a click on a plot becomes one.  The reader applies the
    pending list (``apply_flag_deltas``) and writes it through the
    ``FlagCommitter`` methods of ``cubevis.toolbox.flagging``.

Nothing here imports Bokeh or CASA.
"""
from __future__ import annotations

__all__ = ["CalTableReader", "CalInfo", "CalSamples", "QuantityInfo", "SpwInfo"]


def __getattr__(name):
    if name in __all__:
        from . import reader
        return getattr(reader, name)
    raise AttributeError(f"module {__name__!r} has no attribute {name!r}")
