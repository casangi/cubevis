"""Write the notebook for companion_output.py (prototype, 2026-11-30).

    python companion_nb.py OUT.ipynb MS

Cell 0: an iclean notebook GUI's setup and the companion helpers: bundle(n,
color) is a companion output -- application/vnd.cubevis.state+json (the
state), image/png and text/html (a snapshot), text/plain.  Cell 1 shows the
GUI and, beside it, the companion with display_id "cv-1".  Cells 2-4 update
the companion from a later cell, from a thread, and from a cubevis comm
handler (a patched arun_cycle, run by the GUI's Continue).  Cell 5 reads the
saved notebook from disk and finds the companion of cell 1.
"""
import sys
import nbformat as nbf

out, ms = sys.argv[1], sys.argv[2]
nb = nbf.v4.new_notebook()
nb.cells = [
    nbf.v4.new_code_cell(f"""import base64, io, json, os, threading, time
from IPython.display import display, update_display
from PIL import Image
import IPython
os.chdir(os.path.dirname({ms!r})); os.system('rm -rf cv.*')
import cubevis.bokeh.state._initialize as _ini
_ini.have_network = lambda: True
_ini.set_js_loading('network')

MIME = 'application/vnd.cubevis.state+json'
def png(color):
    b = io.BytesIO(); Image.new('RGB', (160, 90), color).save(b, 'PNG')
    return base64.b64encode(b.getvalue()).decode()
def bundle(n, color):
    p = png(color)
    return {{MIME: {{'n': n, 'color': color}}, 'image/png': p,
            'text/html': f'<div class="cubevis-snapshot" data-n="{{n}}"><img alt="snapshot {{n}}" src="data:image/png;base64,{{p}}"/></div>',
            'text/plain': f'cubevis snapshot {{n}}'}}
def cell_id():
    return IPython.get_ipython().kernel.get_parent().get('metadata', {{}}).get('cellId')
print(json.dumps({{'__session__': globals().get('__session__'),
                  'JPY_SESSION_NAME': os.environ.get('JPY_SESSION_NAME'), 'cellId': cell_id()}}))

# update from a cubevis comm handler: after each iclean cycle (CommMgr's loop)
from cubevis.imaging import LocalImagingSession
_orig = LocalImagingSession.arun_cycle
async def _cycle(self):
    r = await _orig(self)
    update_display(bundle(4, 'yellow'), raw=True, display_id='cv-1')
    return r
LocalImagingSession.arun_cycle = _cycle

from cubevis import iclean
ic = iclean.notebook(vis={ms!r}, imagename='cv', imsize=128, cell='12arcsec', specmode='cube',
                     niter=50, cycleniter=10, mask='circle[[64pix,64pix],20pix]')"""),
    nbf.v4.new_code_cell("""CELL1 = cell_id()
ic.show()
display(bundle(1, 'red'), raw=True, display_id='cv-1', metadata={MIME: {'key': 'ic-1'}})
print('cell1', CELL1)"""),
    nbf.v4.new_code_cell("update_display(bundle(2, 'green'), raw=True, display_id='cv-1')"),
    nbf.v4.new_code_cell("""threading.Thread(target=lambda: (time.sleep(2),
    update_display(bundle(3, 'blue'), raw=True, display_id='cv-1')), daemon=True).start()"""),
    nbf.v4.new_code_cell("print('cycle from the GUI updates the companion')"),
    nbf.v4.new_code_cell("""path = globals().get('__session__') or os.environ.get('JPY_SESSION_NAME')
saved = json.load(open(path))
found = None
for c in saved['cells']:
    if c.get('id') == CELL1:
        for o in c.get('outputs', []):
            if MIME in o.get('data', {}):
                found = {'state': o['data'][MIME], 'metadata': o.get('metadata'),
                         'has_png': 'image/png' in o['data'], 'transient': o.get('transient')}
print('READBACK', json.dumps({'path': path, 'cell1': CELL1, 'found': found}))"""),
]
nb.metadata["kernelspec"] = {"name": "python3", "display_name": "Python 3", "language": "python"}
nbf.write(nb, out)
