# Starting iclean

`iclean` is interactive clean: it runs CASA's image reconstruction,
`tclean`, one cycle at a time, and shows the residual image, the mask and
the convergence in a window where you can change the mask and the
iteration control between cycles.

`iclean` takes `tclean`'s parameters, and its documentation is `tclean`'s:

```{task-doc} iclean
```

## Before you start

- An environment with `cubevis[iclean]`, which brings in CASA6's
  `casatasks` and `casatools`, and `arcae` for reading the images: see
  [](installing.md).
- A calibrated measurement set.
- An interactive Python or CASA6 session, or a Jupyter notebook.

## Starting

`iclean` is called as `tclean` is. `vis` and `imagename` are required:

```python
from cubevis import iclean

iclean( vis='refim_twopoints_twochan.ms', imagename='test',
        imsize=100, cell='8.0arcsec',
        phasecenter="J2000 19:59:28.500 +40.44.01.50",
        niter=50, cycleniter=10, deconvolver='hogbom',
        specmode='mfs', spw='0:0' )
```

The call shows the window in your web browser and runs until you stop
interactive clean there, then returns its result. The images are written
as `tclean` writes them, named after `imagename`.

The measurement set of this example can be
[downloaded](https://casa.nrao.edu/download/devel/casavis/data/refim_twopoints_twochan-ms.tar.gz).

:::{note}
A screenshot of the window, and a tour of its controls, will be added
here when the layout is final.
:::

```{task-params} iclean
:only: vis, imagename
```

### In a Jupyter notebook

`iclean.notebook(...)` takes the same parameters and returns the
application; `show()` displays the window in the cell. It needs the
`notebook` extra as well: `pip install "cubevis[iclean,notebook]"`.

```python
ic = iclean.notebook( vis='refim_point_withline.ms', imagename='test',
                      imsize=512, cell='12.0arcsec', niter=50, cycleniter=10,
                      specmode='cube', interpolation='nearest',
                      nchan=5, start='1.0GHz', width='0.2GHz', pblimit=-1e-05,
                      deconvolver='hogbom', threshold='0.001Jy', cyclefactor=3 )
ic.show( )
```

When you press **Stop**, the window is replaced by a picture of its last
view, and the result is available from Python with `ic.get_result( )`. The
picture is also what a saved notebook shows where the window was. Running
`iclean(...)` itself in a cell opens the window in a browser tab instead,
when the notebook runs on your own computer. All of this, and Colab, is
described in [](notebooks.md), with a sample notebook.

### Data on another computer

When the data is on another computer, name a kernel that was set up there
and give `vis` and `imagename` as they are on that computer:

```python
iclean( vis="twhya.ms", imagename="twhya", ..., kernel_name="cvpost106-iclean" )
```

`tclean` and the image access then run on that computer and only the
window runs on yours, which needs no CASA. Setting up the kernel, and what
to know when using one, is described in [](remote_kernels.md).

```{task-params} iclean
:only: kernel_name, iclean_backend
```

## Your display defaults

Two things about how the image is shown can be saved as your defaults: the
**colormap**, and whether the **statistics** are those of the whole channel
or of the masked region (*Channel Statistics* / *Mask Statistics*). They
never change what is cleaned: the iteration and mask settings always come
from the call.

**Save my defaults…**, at the foot of the *Colormap* and *Statistics*
tabs, saves the colormap and statistics mode the window shows. Its *Save
to* field starts at the preference file in use. `iclean` shares the
preference file with `visplot` -- `~/.config/cubevis/prefs.json`, in a
group of its own -- and the same rules: only what differs from the
defaults is written, another file is read only when it is named, and a
value that is not valid is reported and ignored. See [Saving your
defaults](visplot_starting.md#saving-your-defaults) for the file itself.

```python
iclean( vis='twhya.ms', imagename='twhya', ..., prefs='~/my_prefs.json' )   # over your file
iclean( vis='twhya.ms', imagename='twhya', ..., prefs=False )               # built-in defaults only
```

```{task-params} iclean
:only: prefs
```

## The parameters used most

These are `tclean`'s descriptions. Each opens to the full text with
**more**.

### The image

```{task-params} iclean
:only: imsize, cell, phasecenter, stokes, specmode, deconvolver, weighting
```

### Iteration control

The values given here are what the window's controls start with; they can
be changed between cycles.

```{task-params} iclean
:only: niter, cycleniter, threshold, nsigma, gain, nmajor
```

### Masks

```{task-params} iclean
:only: usemask, mask
```

Every parameter is listed in [](iclean_parameters.md). The task pages of
`tclean` in [CASA Docs](https://casadocs.readthedocs.io) describe the
algorithms behind them.
