# In a Jupyter notebook

`visplot`, `vispanel` and `iclean` each show their window in a notebook
cell with `.notebook(...)`, which takes the same arguments as the task and
returns the application; its `show()` displays it:

```python
from cubevis import visplot

vp = visplot.notebook(vis="twhya_calibrated.ms")
vp.show()
```

| Tool | In the cell | In a browser tab, from a cell |
|---|---|---|
| `visplot` | `vp = visplot.notebook(...)`, `vp.show()` | `visplot(...)` |
| `vispanel` | `vp = vispanel.notebook(...)`, `vp.show()` | `vispanel(...)` |
| `iclean` | `ic = iclean.notebook(...)`, `ic.show()` | `iclean(...)` |

The sample notebooks at the end of this page walk through each one.

## Before you start

Add the `notebook` extra to the application's:

```console
pip install "cubevis[visplot,notebook]"          # visplot and vispanel
pip install "cubevis[iclean,notebook]"           # iclean
```

This has been checked in JupyterLab 4. Classic Notebook 7 and VS Code are
expected to work but have not been tried; Colab is described
[below](#in-colab).

## In the cell, or in a browser tab

Making the application and showing it in separate cells, as the sample
notebooks do, keeps the steps clear: the first cell reads the data, the
second shows the window, and later cells can use the application (export
a plot, get iclean's result).

Calling the task itself from a cell -- `visplot(...)`, `vispanel(...)`,
`iclean(...)` -- opens the window in a browser tab instead, as it does from
`ipython`. The cell then runs until the tab is closed (for `iclean`, until
you stop it there), and `iclean` returns its result. This needs a browser
on the computer the notebook's Python runs on: it works with JupyterLab on
your own computer, but not with a notebook server elsewhere (a JupyterHub,
Colab), where `.notebook(...)` is the way.

## When you are done

- **visplot and vispanel:** `vp.close()` releases the data and parks the
  window: it is replaced by a picture of its last view, as in a saved
  notebook. Running the cell again starts a new one.
- **iclean:** the **Stop** button ends interactive clean and parks the
  window the same way. Its result is then available from Python:

  ```python
  ic.get_result()
  ```

  (`get_result` returns `None` while interactive clean is still running;
  give it a `timeout` in seconds to wait that long.)

If the kernel is restarted or shut down while a window is showing, the
window is parked too.

## What is saved with the notebook

Each window keeps a second output just above it: a picture of what it
shows, brought up to date a moment after each change, and hidden while the
window runs. When the notebook is saved and opened again later -- without a
kernel, with a new one, on GitHub or in nbviewer -- that picture is what
shows, with *run the cell to work with it again*.

**Reloading the page while the kernel still runs** brings the window back
as it was when it last talked to Python. If the notebook was not saved
since the window was shown, the page has no window to bring back:
`vp.show(redisplay=True)` (or `ic.show(redisplay=True)`) shows the running
session again.

**Running the cell again in a new kernel:** `visplot` and `vispanel` come
back to the view the picture shows -- the plot, the layout, the zoom --
provided the call and the data are the same; if either changed, they start
fresh and the cell says why. `iclean` always starts fresh.

## Your defaults

The preferences each tool reads from `~/.config/cubevis/prefs.json` apply
in a notebook as everywhere, and the **Save my defaults…** buttons work the
same: see [Saving your defaults](visplot_starting.md#saving-your-defaults)
and, for `iclean`, [its display defaults](iclean_starting.md#your-display-defaults).

## Data on another computer

`kernel_name=` works in a notebook as from `ipython`: the data access (and
for `iclean`, `tclean`) runs on the other computer, and the window, and the
picture saved with the notebook, in the notebook's own kernel. When the
notebook itself runs on the computer with the data, `kernel_name` is not
needed. See [In a notebook](remote_kernels.md#in-a-notebook) in
[](remote_kernels.md).

## In Colab

`iclean` runs in Colab: the `iclean` sample notebook installs what it needs
and fetches its data. `visplot` and `vispanel` have not been tried in Colab
yet.

What Colab does not do is keep a picture of the window with the notebook:
a Colab kernel can write a cell's output only while that cell runs, so the
picture cannot follow the window, and a saved Colab notebook shows the
window disabled ("No active session") where it was. Restoring a view when
a cell is run again, and parking the window when the kernel restarts, are
not available there either.

## Sample notebooks

Each runs the happy path: install (in Colab), fetch the sample data, show
the window in the notebook, and the same in a browser tab. Each page opens
in Colab with the link at its top, or can be downloaded and run in
JupyterLab.

```{toctree}
:maxdepth: 1

../notebooks/visplot
../notebooks/vispanel
../notebooks/iclean
```
