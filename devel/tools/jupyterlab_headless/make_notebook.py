"""Write t.ipynb: one cell that opens visplot (or vispanel, iclean) on $MS (see README.md).

    python make_notebook.py DIR

The cell is what users are told to write (``visplot.notebook(...)``, the
generated notebook layer); ENTRY=class makes it construct VisibilityPlotter
directly instead; ENTRY=vispanel writes ``vispanel.notebook(...)`` (one
panel); VPKW adds further arguments (visplot's or vispanel's, e.g.
VPKW="kernel_name='python3'"); ENTRY=iclean writes
``iclean.notebook(vis=$MS, ...)`` (images ``ic.*`` beside the MS, removed
first; ICKW replaces the default arguments after ``vis``).
"""
import os, sys
import nbformat as nbf

d = sys.argv[1] if len(sys.argv) > 1 else "."
ms = os.environ.get("MS")
if not ms:
    sys.exit("set MS to a measurement set")
nb = nbf.v4.new_notebook()
nb.cells = [nbf.v4.new_code_cell(
    "import cubevis.bokeh.state._initialize as _ini\n"
    "# Load scripts from their CDN URLs, which drive.py answers with local copies\n"
    "# (a page served over http may not load file:// scripts).  have_network is\n"
    "# forced because a sandbox may block cubevis's connectivity check.\n"
    "_ini.have_network = lambda: True\n"
    "_ini.set_js_loading(\"network\")\n"
    + ("from cubevis.toolbox.visplot import VisibilityPlotter\n"
       f"vp = VisibilityPlotter(ms={ms!r})\n"
       if os.environ.get("ENTRY") == "class" else
       # ENTRY=vispanel (2026-12-03): one panel; VPKW adds its arguments,
       # e.g. VPKW="kind='scatter', scatter_x='uvdist'"
       "from cubevis import vispanel\n"
       f"vp = vispanel.notebook(ms={ms!r}"
       + (", " + os.environ["VPKW"] if os.environ.get("VPKW") else "") + ")\n"
       if os.environ.get("ENTRY") == "vispanel" else
       # ENTRY=iclean (2026-12-06): the iclean GUI in the cell
       "import os\n"
       f"os.chdir(os.path.dirname({ms!r})); os.system('rm -rf ic.*')\n"
       "from cubevis import iclean\n"
       f"vp = iclean.notebook(vis={ms!r}, "
       + os.environ.get("ICKW", "imagename='ic', imsize=128, cell='10arcsec', niter=400, "
                                 "mask='circle[[64pix,64pix],20pix]'") + ")\n"
       if os.environ.get("ENTRY") == "iclean" else
       "from cubevis import visplot\n"
       f"vp = visplot.notebook(ms={ms!r}"
       + (", " + os.environ["VPKW"] if os.environ.get("VPKW") else "") + ")\n")
    + "vp.show()")]
nb.metadata["kernelspec"] = {"name": "python3", "display_name": "Python 3", "language": "python"}
nbf.write(nb, os.path.join(d, "t.ipynb"))
