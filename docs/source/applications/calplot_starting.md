# Starting calplot

`calplot` plots calibration tables: one small plot per antenna, as AIPS
SNPLT and CASA's `plotms` do, with the views that suit each table type,
statistics that point at the antennas worth a look, and the reference
antenna changeable after the fact. It reads CASA calibration tables
without CASA.

*Updated 2026-12-18. This is the first version: PNG pages without the
window (`plotfile=`), remote kernels, opening another table from the
window, and flagging solutions come next.*

## Before you start

- An environment with `cubevis`: see [](installing.md). Reading CASA
  tables uses [arcae](https://github.com/ratt-ru/arcae) and xarray,
  installed with `cubevis[visplot]` (through xarray-ms). CASA itself is not needed.
- An interactive Python session (`ipython`, or a `casa` prompt), or a
  Jupyter notebook.
- A calibration table: G, T, B, K, Fringe (from `fringefit`), Tsys or
  Accor; a table of another type is shown parameter by parameter.

## Opening a table

```python
from cubevis import calplot

calplot(caltable="tl016b.gff")
```

The call reads the table, shows the window in your web browser, and
returns when the window is closed. The table opens with the first view of
its type (G and T: phase against time; B: amplitude against frequency; K:
delay by antenna; Fringe: delay against time; Tsys: Tsys against time),
one cell per antenna. Click a cell to open that antenna alone.

Given a measurement set, `calplot` says to use `visplot`, and `visplot`
given a calibration table says to use `calplot`.

## Arguments

| Argument | Default | What it does |
|---|---|---|
| `caltable` | (required) | The calibration table: a CASA table, or a Zarr store written by `cubevis.xarray.caltab` |
| `view` | the type's first | Which view opens: its number among the type's views, its name (`"Rate against time"`) or its quantity (`"rate"`): see {ref}`cp-views` |
| `spw` | all | Spectral windows, by id: `"0,2"` or `[0, 2]` |
| `antenna` | all | Antennas, by name or number: `"BR,FD"` or `["BR", "FD"]` |
| `show_flagged` | `False` | Draw flagged solutions, as gray crosses: see {ref}`cp-flagged` |
| `refant` | as solved | Show phase, delay and rate relative to this antenna: see {ref}`cp-refant` |
| `receptor_pair` | `False` | The two receptors as one, ratio or difference: see {ref}`cp-receptors` |
| `unwrap` | `False` | Phase unwrapped: see {ref}`cp-phase` |
| `badge` | none | A statistic in each cell's corner: `"noise"`, `"spread"`, `"flagged"` or `"snr"`: see {ref}`cp-badges` |
| `worst_first` | `False` | Order the cells by the badge's statistic (needs `badge`) |
| `time_axis` | `"clock"` | `"index"`: the solutions in order, without the time between scans: see {ref}`cp-time-axis` |
| `theme` | `"dark"` | `"dark"` or `"light"` |
| `gridrows`, `gridcols` | about square, at most 6 × 6 | The grid's shape: see {ref}`cp-grid` |

For example, a fringe table's delays relative to KP, the noisiest
antenna first:

```python
calplot(caltable="tl016b.gff", refant="KP", badge="noise", worst_first=True)
```

## In a Jupyter notebook

```python
from cubevis import calplot

calplot.notebook(caltable="tl016b.gff")
```

shows the same window in the notebook cell, and takes the same arguments.

## In the window

The rail at the left opens two drawers: **Data** (the table, the antennas
and windows) and **View** (the views, the time axis, badges, the phase
and receptor options, the grid's shape, Light / Dark). A drawer closes
when the pointer leaves it unless it is pinned.

Every control explains itself in the status area at the bottom of the
window while the pointer is over it. Where there is more to read, the
text carries a **ⓘ**: press **?** to open it, in [](calplot_help.md).
Pressing **?** with nothing marked lists the keys.
