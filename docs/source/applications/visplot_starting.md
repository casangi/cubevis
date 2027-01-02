# Starting visplot

`visplot` displays visibility data as rasters and scatter plots and flags
it interactively. It reads MSv2 measurement sets and MSv4 / Processing
Sets, and replaces CASA6's `plotms` and `msview` for this purpose.

```{task-doc} visplot
```

## Before you start

- An environment with `cubevis[visplot]`: see [](installing.md).
- An interactive Python or CASA6 session (`ipython`, or a `casa` prompt),
  or a Jupyter notebook.
- A measurement set (MSv2) or an MSv4 / Processing Set.

For a Jupyter notebook, add the `notebook` extra; see
[In a Jupyter notebook](#in-a-jupyter-notebook) below. One panel on its
own, without the sidebar, is [`vispanel`](vispanel_starting.md).
Calibration tables are plotted by `calplot`; how the two work together is
in [](visplot_and_calplot.md).

## Opening a data set

`visplot` is called as a CASA-style task:

```python
from cubevis import visplot

visplot(vis="twhya_selfcal_contsub_ms")
```

The call does everything: it opens the data, builds the window, shows it
in your web browser and runs until the window is closed. Nothing is
plotted until **Plot ▶** is pressed, so the selection can be narrowed
first.

:::{note}
A screenshot of the window as it first opens will be added here when the
layout is final.
:::

The arguments that say which data to open:

```{task-params} visplot
:only: vis, ms, ps, kernel_name, backend
```

### Data on another computer

When the data is on another computer, name a kernel that was set up there
and give the path as it is on that computer:

```python
visplot(vis="sis14_twhya_calibrated_flagged.ms", kernel_name="cvpost106-visplot")
```

The window runs on your computer and the data access on the other one.
Setting up the kernel is described in [](remote_kernels.md).

## Selecting data

The selection arguments use CASA's selection syntax and set what the
sidebar's *Data selection* controls start with. Everything can be changed
in the window afterwards.

```python
visplot(
    vis         = "twhya_selfcal_contsub_ms",
    field       = "5",
    spw         = "0",
    correlation = "XX,YY",
    datacolumn  = "data",
)
```

Text that does not parse, or that matches nothing in the data, is refused
with a message saying what is accepted.

```{task-params} visplot
:only: field, spw, antenna, scan, timerange, uvrange, autocorr, correlation, datacolumn, time_range, freq_range, uvdist_range
```

## Choosing what is plotted

The window holds one or two panels, each a raster or a scatter plot, or
a grid of plots: one plot repeated for each baseline, antenna, spectral
window, field, scan or correlation in the selection, page by page, as
`plotms`'s `iteraxis` does. A *preset* sets both panels at once to a view
that is useful for one job; the same presets are buttons in the window's
toolbar.

```python
visplot(vis="twhya_selfcal_contsub_ms", field="5", preset="radplot")
visplot(vis="twhya_selfcal_contsub_ms", field="5", layout="grid",
        iterate_by="baseline", gridrows=3, gridcols=4)
```

```{task-params} visplot
:only: preset, layout, kind, panels, raster_y, raster_x, raster_qty, scatter_x, scatter_y, iterate_by, gridrows, gridcols, gridcolor, grid_panel, pin_layout, time_labels
```

What each view is for, and the order in which they are useful on a new
observation, is described in [](visplot.rst). A list of everything `visplot` can do,
one capability per page, is in [](capabilities/index.md).

## Writing a plot to a file

With `plotfile`, `visplot` writes a PNG instead of opening the window and
returns the file's path:

```python
path = visplot(vis="twhya_selfcal_contsub_ms", field="5",
               preset="radplot", plotfile="twhya_radplot.png")
```

```{task-params} visplot
:only: plotfile, exprange, row_height, column_width, theme
```

## In a Jupyter notebook

`visplot.notebook(...)` takes the same arguments and returns the plotter;
`show()` displays the window in the cell:

```python
vp = visplot.notebook(vis="twhya_calibrated.ms")
vp.show()
```

`vp.close()` parks it when you are done. The picture saved with the
notebook, reattaching after a reload, restoring the view when the cell is
run again, and calling `visplot(...)` from a cell to use a browser tab are
described in [](notebooks.md), with a sample notebook.

## Saving your defaults

How you like `visplot` to look and start -- the theme, the layout, the
grid's size, time labels and gaps, colormaps, how pending flags are shown
-- can be saved as your defaults, so that every later session starts that
way. Defaults never change what data is read or how it is computed.

**Save my defaults…**, in the sidebar's *Panels* section, saves what the window
shows now. Its *Save to* field starts at the preference file in use; only
what differs from the built-in defaults (or, for another file, from your
own file) is written, so later changes to the built-in defaults still
reach what you never chose. From Python, `vp.save_prefs()` does the same.

The preference file is `~/.config/cubevis/prefs.json` (under
`$XDG_CONFIG_HOME` when that is set). It is read whenever `visplot`,
`vispanel` or `iclean` starts; nothing else is looked for. Another file is
used only when it is named:

```python
visplot(vis="twhya_calibrated.ms", prefs="~/my_visplot_prefs.json")   # over your file
visplot(vis="twhya_calibrated.ms", prefs=False)                       # built-in defaults only
```

or with the `CUBEVIS_PREFS` environment variable (`none` for the built-in
defaults only). An argument given in the call always wins over a default.
A value in the file that is not valid is reported and ignored: a
preference file never stops `visplot` from starting.

```{task-params} visplot
:only: prefs
```

## Saving and opening views

A *view* is everything that makes what you see: the data set, the
selection, the layout, each panel's settings (axes, averaging, colour
scaling, colour by axis) and the calibration applied on the fly. It is
saved as a small JSON file (`.view.json`), to open again later or to send
to a colleague working on the same measurement set.

- **Save view…**, in the View drawer's *Saved views* section or the View
  menu, writes what the last **Plot ▶** drew. Below the path, a list shows
  the folder it goes to (first the working directory, then the one last
  used) and the views already saved there, each with its data set, layout
  and date: a folder opens on a click, and a view's name fills the path to
  replace it. Leave the path blank for a name made from the data set and
  the time, in that folder. A name without a folder (`step-2`) is saved in
  that folder too, and every view's name ends in `.view.json`
  (`step-2.view.json`), which is how the list finds views; the page says
  when a name will replace a view already there. A view saved without that
  ending still opens by typing its path.
- **Open view…** opens a saved view in a new tab, set up and plotted as it
  was saved. Its list shows the saved views in a folder; a double click
  opens one. A view of this tab's data set opens in a tab that replaces
  this one, because one data set is open in one tab at a time (so that
  pending flags have one owner): write or discard pending flags first.
  *On this tab's data set* uses the view's layout and settings on this
  tab's data instead; selections that this data set does not have are left
  out, and the page says so.

From Python, `vp.save_view()` writes one, and `view=` starts from one.
Arguments given with `view=` win over the file's; `panels=` changes only
the keys it names:

```python
visplot(view="bandpass_check.view.json")
visplot(view="bandpass_check.view.json", field="J1822-0938",
        panels=[dict(scatter_y="AMPLITUDE")])
```

An argument counts as given when its value differs from its default, as
with CASA's `inp`: `theme=None` does not override a view's theme.

A pipeline can write a view beside each PNG, so the layout behind a plot
can be opened and explored later:

```python
visplot(vis="obs.ms", preset="vplot", plotfile="vplot.png", viewfile=True)
# writes vplot.png and vplot.view.json
```

A view does not hold the zoom or pending flags. In the Grid layout it
opens at the first page.

```{task-params} visplot
:only: view, viewfile
```

Each panel's settings column has **Revert** beside "Changes apply when you
press Plot ▶": it puts every control, in both panels and the Data drawer,
back to what the last **Plot ▶** drew. It is available while Plot ▶ is
orange (changes not yet plotted).

## From the CASA shell

`visplot` is also generated as a CASA task and for the CASA shell's
`inp` / `go` interface, with the same parameters and descriptions as
above.

:::{note}
Instructions for the `inp` / `go` interface will be added here.
:::

## All other parameters

The remaining parameters set the initial state of controls that are in
the window: how raster cells are averaged, the statistics windows, color
maps and flagging. They are listed here for reference; most sessions do
not need them.

```{task-params} visplot
:all:
```
