# Starting vispanel

`vispanel` is one plot panel of [`visplot`](visplot_starting.md) on its
own: a raster or a scatter plot of visibility data, with its colorbar, a
status line, panning, zooming and hover readout, and the panel's own
settings. It has no sidebar, no iteration or grid, and no flagging -- that
is `visplot`. It is meant for a quick look at one view, in a notebook cell
or a browser tab, and for writing that view to a PNG.

```{task-doc} vispanel
```

## Before you start

- An environment with `cubevis[visplot]` (`vispanel` comes with it): see
  [](installing.md). For a notebook, add the `notebook` extra.
- An interactive Python or CASA6 session, or a Jupyter notebook.
- A measurement set (MSv2) or an MSv4 / Processing Set.

## Opening a data set

`vispanel` is called as a CASA-style task, as `visplot` is:

```python
from cubevis import vispanel

vispanel(vis="twhya_calibrated.ms")
```

It opens the data, shows the panel in your web browser and runs until the
browser tab is closed. The panel is drawn straight away: by default a
raster of amplitude, time against frequency.

The data is chosen when the panel is made: `field`, `spw`, `antenna` and
the rest of `visplot`'s selection arguments. To look at other data, call it
again (in a notebook, run the cell again).

```{task-params} vispanel
:only: vis, ms, ps, kernel_name, field, spw, antenna, scan, timerange, uvrange, correlation, datacolumn
```

### Data on another computer

When the data is on another computer, name a kernel that was set up there
(one set up for `visplot` serves `vispanel` too) and give the path as it is
on that computer:

```python
vispanel(vis="sis14_twhya_calibrated_flagged.ms", kernel_name="cvpost106-visplot")
```

The panel runs on your computer and the data access on the other one; a
PNG it writes is written on your computer. See [](remote_kernels.md).

## Choosing the plot

`kind` picks a raster or a scatter panel; the axes and quantity are
`visplot`'s arguments, and a preset that names one panel's view
(`"vplot"`, `"waterfall"`, ...) sets them at once.

```python
vispanel(vis="twhya_calibrated.ms", kind="scatter")          # amplitude vs UV distance
vispanel(vis="twhya_calibrated.ms", preset="waterfall")
```

```{task-params} vispanel
:only: kind, preset, raster_y, raster_x, raster_qty, scatter_x, scatter_y, height
```

### Changing it in the panel

The gear in the panel's toolbar (it shows while the pointer is over the
plot) opens the panel's settings beside it: a **Raster / Scatter** switch,
the axes and quantity, scaling, averaging and gaps -- the same settings as
a panel's gear in `visplot`, built by the same code. **Plot ▶** draws them; it turns orange while a
change is not drawn yet, and green again once it is (or when the change is
undone). The data selection is not among them: it is fixed when the panel
is made.

**Save my defaults…** at the foot of the settings saves the panel's
display defaults (gaps, time labels and the like) to your preference file,
as `visplot`'s button does: see [Saving your
defaults](visplot_starting.md#saving-your-defaults).

## Writing the plot to a file

With `plotfile`, `vispanel` writes a PNG instead of showing the panel, and
returns the file's path -- no browser, no window:

```python
path = vispanel(vis="twhya_calibrated.ms", kind="scatter", plotfile="twhya_amp_uvdist.png")
```

In a notebook, a panel already shown can also write what it shows now,
after any zooming, with `export()`; see [](notebooks.md).

```{task-params} vispanel
:only: plotfile, theme
```

## In a Jupyter notebook

`vispanel.notebook(...)` takes the same arguments and returns the panel;
`show()` displays it in the cell:

```python
vp = vispanel.notebook(vis="twhya_calibrated.ms")
vp.show()
```

What a notebook adds -- the picture saved with it, reattaching after a
reload, and parking the panel with `vp.close()` -- is described in
[](notebooks.md), with a sample notebook.

## All other parameters

```{task-params} vispanel
:all:
```
