"""Write the documentation's sample notebooks (docs/source/notebooks/*.ipynb).

    python docs/source/notebooks/make_notebooks.py docs/source/notebooks

The notebooks are generated so that their wording and steps can be kept in
step with the user guide; edit this file, then regenerate (needs nbformat).
They are shown in the documentation as written (myst-nb, not executed), with
"Open in Colab" at the top of each page (conf.py, _colab_link).
"""
import sys
import nbformat as nbf

out = sys.argv[1]
md, code = nbf.v4.new_markdown_cell, nbf.v4.new_code_cell

def fetch(ms, url):
    return code(f'''import os, ssl, tarfile, urllib.request

ms_path = "{ms}"
ms_url = "{url}"
if not os.path.isdir(ms_path):
    try:
        import certifi
        context = ssl.create_default_context(cafile=certifi.where())
    except ImportError:
        context = ssl.create_default_context()
    with urllib.request.urlopen(ms_url, context=context, timeout=600) as stream:
        with tarfile.open(fileobj=stream, mode="r|gz") as tar:
            tar.extractall(filter="data")
print(ms_path, "is here" if os.path.isdir(ms_path) else "was not found after the download")''')

def install(extras):
    return code(f'''import sys

if "google.colab" in sys.modules:       # elsewhere your environment has it
    %pip install --quiet "cubevis[{extras}]"''')

def write(name, cells):
    nb = nbf.v4.new_notebook()
    nb.cells = cells
    nb.metadata["kernelspec"] = {"name": "python3", "display_name": "Python 3", "language": "python"}
    nb.metadata["language_info"] = {"name": "python"}
    nbf.write(nb, f"{out}/{name}.ipynb")

TWHYA = ("twhya_calibrated.ms",
         "https://casa.nrao.edu/download/devel/casavis/data/twhya_calibrated.ms.tar.gz")

# ---------------------------------------------------------------- visplot
write("visplot", [
    md("""# visplot in a notebook

`visplot` inspects and flags visibility data. This notebook shows it in a
notebook cell, then in a browser tab, on the TW Hya data of the CASA
tutorials -- the happy path only; [Starting visplot](https://casangi.github.io/cubevis/applications/visplot_starting.html)
and [In a Jupyter notebook](https://casangi.github.io/cubevis/applications/notebooks.html) say more.

It runs in JupyterLab on your own computer, in an environment with
`cubevis[visplot,notebook]` (see [Installing](https://casangi.github.io/cubevis/applications/installing.html)).
In Colab the first cell installs that; `visplot` has not been tried in
Colab yet."""),
    md("## Setting up"),
    install("visplot,notebook"),
    md("The sample data, a measurement set (MSv2), downloaded once:"),
    fetch(*TWHYA),
    md("""## In the notebook

`visplot.notebook(...)` takes the same arguments as `visplot(...)` and
returns the plotter; `show()` displays its window in the cell."""),
    code('''from cubevis import visplot

vp = visplot.notebook(vis=ms_path)'''),
    code("vp.show()"),
    md("""In the window, the sidebar on the left selects the data; **Plot ▶**
draws it (it turns orange while a change is not drawn yet), and the
toolbar's presets set both panels to a view that is useful for one job
(*vplot*, *radplot*, *Waterfall*, ...). The gear in a panel's toolbar opens
that panel's settings; **?** opens the help for the control under the
pointer.

Just above the window, hidden while it runs, the notebook keeps a picture
of what it shows. When the notebook is saved and opened again later, that
picture is what shows."""),
    md("""## When you are done

`close()` releases the data; the window is replaced by the picture of its
last view."""),
    code("vp.close()"),
    md("""## In a browser tab

Called as a task, `visplot(...)` opens its window in a browser tab instead,
and the cell runs until the tab is closed. This needs a browser on the
computer the notebook's Python runs on -- JupyterLab on your own computer,
not Colab."""),
    code("visplot(vis=ms_path)"),
    md("""## A plot as a file

With `plotfile`, `visplot` writes a PNG instead of opening a window, and
returns its path:"""),
    code('''from IPython.display import Image

Image(visplot(vis=ms_path, preset="radplot", plotfile="twhya_radplot.png"))'''),
    md("""## Data on another computer?

With the data on another computer, `visplot` can read it there while its
window stays here: set up a kernel on that computer once, then add
`kernel_name=` to the call. See
[In a notebook](https://casangi.github.io/cubevis/applications/remote_kernels.html#in-a-notebook) in *Setting up remote execution*."""),
])

# ---------------------------------------------------------------- vispanel
write("vispanel", [
    md("""# vispanel in a notebook

`vispanel` is one plot panel of `visplot` on its own: a raster or a scatter
plot of visibility data, for a quick look. This notebook shows it in a
notebook cell, then in a browser tab, on the TW Hya data of the CASA
tutorials -- the happy path only; [Starting vispanel](https://casangi.github.io/cubevis/applications/vispanel_starting.html)
and [In a Jupyter notebook](https://casangi.github.io/cubevis/applications/notebooks.html) say more.

It runs in JupyterLab on your own computer, in an environment with
`cubevis[visplot,notebook]` (`vispanel` comes with `visplot`; see
[Installing](https://casangi.github.io/cubevis/applications/installing.html)). In Colab the first cell
installs that; `vispanel` has not been tried in Colab yet."""),
    md("## Setting up"),
    install("visplot,notebook"),
    md("The sample data, a measurement set (MSv2), downloaded once:"),
    fetch(*TWHYA),
    md("""## In the notebook

`vispanel.notebook(...)` takes the same arguments as `vispanel(...)` and
returns the panel; `show()` displays it in the cell. By default it is a
raster of amplitude, time against frequency."""),
    code('''from cubevis import vispanel

vp = vispanel.notebook(vis=ms_path)'''),
    code("vp.show()"),
    md("""Pan and zoom with the toolbar's tools (it shows while the pointer is over
the plot). The gear among them opens the panel's settings: a **Raster /
Scatter** switch, the axes, the quantity, scaling and averaging. **Apply**
draws them; it is orange while a change is not drawn yet.

Just above the panel, hidden while it runs, the notebook keeps a picture of
what it shows. When the notebook is saved and opened again later, that
picture is what shows."""),
    md("""`export()` writes the panel as it is now -- after any zooming or
**Apply** -- to a PNG, and returns its path:"""),
    code('''from IPython.display import Image

Image(vp.export("twhya_panel.png"))'''),
    md("""## When you are done

`close()` releases the data; the panel is replaced by the picture of its
last view."""),
    code("vp.close()"),
    md("""## In a browser tab

Called as a task, `vispanel(...)` opens the panel in a browser tab instead,
and the cell runs until the tab is closed. This needs a browser on the
computer the notebook's Python runs on -- JupyterLab on your own computer,
not Colab. Here, a scatter plot (amplitude against UV distance):"""),
    code('vispanel(vis=ms_path, kind="scatter")'),
    md("""## A plot as a file

With `plotfile`, `vispanel` writes a PNG with no window at all:"""),
    code('Image(vispanel(vis=ms_path, kind="scatter", plotfile="twhya_amp_uvdist.png"))'),
    md("""## Data on another computer?

With the data on another computer, `vispanel` can read it there while its
window stays here: set up a kernel on that computer once, then add
`kernel_name=` to the call. See
[In a notebook](https://casangi.github.io/cubevis/applications/remote_kernels.html#in-a-notebook) in *Setting up remote execution*."""),
])

# ---------------------------------------------------------------- iclean
ARGS = '''vis=ms_path, imagename='test',
                      imsize=512, cell='12.0arcsec', niter=50, cycleniter=10,
                      specmode='cube', interpolation='nearest',
                      nchan=5, start='1.0GHz', width='0.2GHz', pblimit=-1e-05,
                      deconvolver='hogbom', threshold='0.001Jy', cyclefactor=3'''
write("iclean", [
    md("""# iclean in a notebook

`iclean` is interactive clean: it runs CASA's `tclean` one cycle at a time
and shows the residual image, the mask and the convergence, so that you can
change the mask and the iteration settings between cycles. This notebook
shows it in a notebook cell, then in a browser tab, on a small simulated
data set -- the happy path only; [Starting iclean](https://casangi.github.io/cubevis/applications/iclean_starting.html)
and [In a Jupyter notebook](https://casangi.github.io/cubevis/applications/notebooks.html) say more.

It runs in Colab, and in JupyterLab in an environment with
`cubevis[iclean,notebook]` (see [Installing](https://casangi.github.io/cubevis/applications/installing.html));
in Colab the first cells install that."""),
    md("## Setting up"),
    install("iclean,notebook"),
    md("CASA keeps its reference data in `~/.casa/data`; the directory has to exist:"),
    code('''import os

os.makedirs(os.path.expanduser("~/.casa/data"), exist_ok=True)'''),
    md("The sample data, a small simulated measurement set (a point source with a spectral line), downloaded once:"),
    fetch("refim_point_withline.ms",
          "https://casa.nrao.edu/download/devel/casavis/data/refim_point_withline-ms.tar.gz"),
    md("""`iclean` writes its images next to the notebook, named after
`imagename`, and carries on from images it finds there. To start from
scratch each time, remove them first:"""),
    code('''import shutil, glob

for path in glob.glob("test.*"):
    shutil.rmtree(path, ignore_errors=True)'''),
    md("""## In the notebook

`iclean.notebook(...)` takes `tclean`'s parameters and returns the
application; `show()` displays its window in the cell. It makes the first
residual image before it returns."""),
    code(f'''from cubevis import iclean

ic = iclean.notebook( {ARGS} )'''),
    code("ic.show( )"),
    md("""In the window:

1. Draw a mask around the source on the residual image with the region
   tools in the image's toolbar: the mask is where clean may take flux
   from. (The help button at the top left describes every tool.)
2. **Continue** runs one set of iterations, then shows the new residual and
   the convergence plot; **Finish** runs until a stopping criterion is
   reached. The iteration settings beside the image can be changed between
   cycles. (Each button names itself when the pointer is over it.)
3. **Stop**, the red button, ends interactive clean. The window is then
   replaced by a picture of its last view -- the picture a saved notebook
   shows where the window was.

The result is then available from Python (`None` while interactive clean is
still running):"""),
    code("ic.get_result( )"),
    md("""## In a browser tab

Called as a task, `iclean(...)` opens its window in a browser tab instead;
the cell runs until you press **Stop** there, and returns the result. This
needs a browser on the computer the notebook's Python runs on -- JupyterLab
on your own computer, not Colab."""),
    code(f'''for path in glob.glob("test.*"):
    shutil.rmtree(path, ignore_errors=True)

result = iclean( {ARGS.replace(chr(10)+"                      ", chr(10)+"                 ")} )
result'''),
    md("""## Data on another computer?

With the data on another computer, `iclean` can read it there while its
window stays here: set up a kernel on that computer once, then add
`kernel_name=` to the call (paths, and the images, are then on that computer). See
[In a notebook](https://casangi.github.io/cubevis/applications/remote_kernels.html#in-a-notebook) in *Setting up remote execution*."""),
])
