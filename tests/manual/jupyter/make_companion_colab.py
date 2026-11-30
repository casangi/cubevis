"""Write ``companion-colab.ipynb`` (2026-11-30): does the notebook-state
design's companion output (``devel/notes/drs/review/notebook_state_design.md``)
work in Colab, as it does in JupyterLab?

    python tests/manual/jupyter/make_companion_colab.py

Kept as a script so the notebook is easy to review and regenerate; the
notebook is what Colab opens (see README.md in this directory).
"""
import os
import nbformat as nbf

BRANCH = "44-visplot-in-notebooks"
HERE = os.path.dirname(os.path.abspath(__file__))
OUT = os.path.join(HERE, "companion-colab.ipynb")
COLAB = (f"https://colab.research.google.com/github/casangi/cubevis/blob/{BRANCH}"
         "/tests/manual/jupyter/companion-colab.ipynb")

md, code = nbf.v4.new_markdown_cell, nbf.v4.new_code_cell

# Part A2: a listener and a poster in two cells' outputs (BroadcastChannel)
LISTENER = """display(HTML('''<div id="cv-bc-listen" style="font-family:monospace">listener: nothing yet</div>
<script>
(function () {
  const el = document.getElementById('cv-bc-listen');
  const ran = new Date().toISOString();
  el.innerText = 'listener: nothing yet (script ran ' + ran + ')';
  const bc = new BroadcastChannel('cubevis_companion_test');
  bc.onmessage = (e) => { el.innerText = 'listener: received ' + JSON.stringify(e.data) + ' (script ran ' + ran + ')'; };
})();
</script>'''))"""
POSTER = """display(HTML('''<div id="cv-bc-post" style="font-family:monospace">poster</div>
<script>
(function () {
  const el = document.getElementById('cv-bc-post');
  const bc = new BroadcastChannel('cubevis_companion_test');
  let n = 0;
  setInterval(() => { n += 1; bc.postMessage({from: 'poster', n: n}); el.innerText = 'poster: sent ' + n; }, 2000);
})();
</script>'''))"""

cells = [
md(f"""# Companion output -- Colab check

visplot and iclean will keep their state in the notebook through a *companion
output*: a second output beside the GUI that the kernel updates (by
`display_id`) with a snapshot image and the state as JSON, saved with the
notebook. In JupyterLab this works (`devel/notes/drs/review/notebook_state_design.md`,
"Prototype, 2026-11-30"). This notebook checks Colab, which differs: the
notebook is not a file the kernel can read, and outputs live in iframes.

Open it in Colab with
```
{COLAB}
```

**Part A** needs no install (a few seconds). **Part B** installs cubevis from
the `{BRANCH}` branch and runs an iclean GUI. Run the cells in order; a few
steps ask you to do something (save, reload) and to note what you see. The
last cell prints a summary: paste it back.
"""),
md("## Part A -- the companion output alone"),
code("""import base64, io, json, os, threading, time, sys
from IPython.display import display, update_display, HTML
import IPython

RESULTS = {}
MIME = 'application/vnd.cubevis.state+json'
IN_COLAB = 'google.colab' in sys.modules
RESULTS['in_colab'] = IN_COLAB

def png(color):
    # a small solid PNG without PIL: Colab has PIL, but keep Part A dependency-free
    import zlib, struct
    w, h = 160, 90
    rgb = {'red': (220, 40, 40), 'green': (40, 170, 60), 'blue': (40, 80, 220),
           'yellow': (230, 210, 30)}[color]
    raw = b''.join(b'\\x00' + bytes(rgb) * w for _ in range(h))
    def chunk(t, d):
        return struct.pack('>I', len(d)) + t + d + struct.pack('>I', zlib.crc32(t + d) & 0xffffffff)
    data = (b'\\x89PNG\\r\\n\\x1a\\n' + chunk(b'IHDR', struct.pack('>IIBBBBB', w, h, 8, 2, 0, 0, 0))
            + chunk(b'IDAT', zlib.compress(raw)) + chunk(b'IEND', b''))
    return base64.b64encode(data).decode()

def bundle(key, n, color):
    p = png(color)
    return {MIME: {'key': key, 'n': n, 'color': color}, 'image/png': p,
            'text/html': f'<div class="cubevis-snapshot"><img alt="snapshot {key} {n}" '
                         f'src="data:image/png;base64,{p}"/><span>snapshot {key} #{n} ({color})</span></div>',
            'text/plain': f'cubevis snapshot {key} {n}'}

# What the kernel can learn about the notebook and the running cell
parent = IPython.get_ipython().kernel.get_parent()
RESULTS['session_path'] = globals().get('__session__') or os.environ.get('JPY_SESSION_NAME')
RESULTS['parent_metadata_keys'] = sorted((parent.get('metadata') or {}).keys())
RESULTS['cell_id_in_request'] = (parent.get('metadata') or {}).get('cellId')
try:
    from google.colab import _message
    RESULTS['get_ipynb'] = 'available'
except Exception as e:
    _message = None
    RESULTS['get_ipynb'] = f'not available ({type(e).__name__})'
print(json.dumps(RESULTS, indent=1))"""),
md("""Next: a companion output (*red, #1*) and, in the same cell, a small script
that looks for it the way a GUI's script would (to hide it while the GUI is
live). It reports what it finds below itself and keeps watching."""),
code("""display(bundle('cv-a', 1, 'red'), raw=True, display_id='cv-a')
PROBE_SEEN = []
if IN_COLAB:
    from google.colab import output as colab_output
    colab_output.register_callback('cv_probe', lambda s: PROBE_SEEN.append(s))
display(HTML('''<div id="cv-probe" style="font-family:monospace">probe: waiting</div>
<script>
(function () {
  const me = document.getElementById('cv-probe');
  let last = null;
  function look() {
    const snaps = document.querySelectorAll('.cubevis-snapshot');
    const text = snaps.length ? [...snaps].map(s => s.innerText.trim()).join(' | ') : 'none found';
    me.innerText = 'probe: ' + snaps.length + ' snapshot(s) in this document: ' + text;
    if (text !== last) {
      last = text;
      try { google.colab.kernel.invokeFunction('cv_probe', [text], {}); } catch (e) {}
    }
  }
  look(); setInterval(look, 1000);
})();
</script>'''))"""),
md("Update it from a later cell: the snapshot above should turn **green, #2**."),
code("update_display(bundle('cv-a', 2, 'green'), raw=True, display_id='cv-a')"),
md("Update it from a thread, after this cell has finished: within ~3 s it should turn **blue, #3**."),
code("""threading.Thread(target=lambda: (time.sleep(3),
    update_display(bundle('cv-a', 3, 'blue'), raw=True, display_id='cv-a')), daemon=True).start()
print('started; wait ~3 s and look at the snapshot two cells up')"""),
code("""time.sleep(1)
RESULTS['probe_seen'] = list(PROBE_SEEN)
print('What the probe reported (Colab only):', json.dumps(PROBE_SEEN, indent=1))
print('Note what the snapshot shows now (want: blue, #3).')"""),
md("""### Reading the companion back

The kernel must find a companion again after the notebook is reopened. In
JupyterLab it reads the saved `.ipynb`. In Colab, try the page's copy of the
notebook (`get_ipynb`). The second cell below shows a companion and reads the
notebook *at its start*: **run it twice** -- the second run says whether a
re-run cell can still see the companion it showed before (the browser may
clear a cell's outputs as it starts)."""),
code("""def read_back(key):
    if _message is None:
        if RESULTS['session_path'] and os.path.exists(RESULTS['session_path']):
            nb = json.load(open(RESULTS['session_path']))
        else:
            return 'no way to read the notebook'
    else:
        try:
            nb = _message.blocking_request('get_ipynb', timeout_sec=30)['ipynb']
        except Exception as e:
            return f'get_ipynb failed: {type(e).__name__}: {e}'
    found = []
    for c in nb.get('cells', []):
        for o in c.get('outputs', []):
            d = o.get('data', {})
            if MIME in d and d[MIME].get('key') == key:
                found.append({'cell_meta': c.get('metadata', {}).get('id') or c.get('id'),
                              'state': d[MIME], 'mimes': sorted(d)})
    return found or 'not found'

RESULTS['read_back_cv_a'] = read_back('cv-a')
print(json.dumps(RESULTS['read_back_cv_a'], indent=1))"""),
code("""RERUN = globals().get('RERUN', 0) + 1
at_start = read_back('cv-rerun')
display(bundle('cv-rerun', RERUN, 'green' if RERUN % 2 else 'blue'), raw=True, display_id='cv-rerun')
RESULTS[f'rerun_{RERUN}_saw_own_companion_at_start'] = at_start
print(f'run {RERUN}: at the start, the companion of this cell was:', json.dumps(at_start))"""),
md("""### Save and reload (by hand)

1. Save the notebook (**File > Save a copy in Drive**; reopen that copy, or
   save in place if it is already yours).
2. **Reload the browser page** (the runtime keeps running).
3. Note: are the snapshots above still shown, with the last colours (blue #3,
   and the last re-run's)? Does the probe text say anything? Is the runtime
   still connected (variables kept: run the next cell)?"""),
code("""print('runtime kept its variables:', 'RESULTS' in globals())
RESULTS['after_reload_read_back_cv_a'] = read_back('cv-a')
print(json.dumps(RESULTS['after_reload_read_back_cv_a'], indent=1))"""),
md("""## Part A2 -- updating with the first cell's parent (Colab, 2026-11-30)

Part A showed that in Colab `update_display` from a later cell adds a new
output there, and from a thread (after its cell finished) does nothing. Colab
may route outputs by the *parent message* -- which cell's execute request they
answer. Here the kernel keeps the parent of the cell that showed the
companion and sends every later update *as that cell's*: the same
`update_display_data` message `update_display` sends, with that parent."""),
code("""ip = IPython.get_ipython()
def current_parent():
    try:
        return ip.kernel.get_parent('shell')
    except TypeError:
        return ip.kernel.get_parent()
def send_update(parent, data, display_id):
    k = ip.kernel
    k.session.send(k.iopub_socket, 'update_display_data',
                   {'data': data, 'metadata': {}, 'transient': {'display_id': display_id}},
                   parent=parent, ident=b'update_display_data')

CV_PARENT = current_parent()
display(bundle('cv-p', 1, 'red'), raw=True, display_id='cv-p')
print('kept the parent of this cell:', CV_PARENT['header']['msg_id'])"""),
md("From a later cell, sent as the cell above's: its snapshot should turn **green, #2** (and nothing new appear here)."),
code("""send_update(CV_PARENT, bundle('cv-p', 2, 'green'), 'cv-p')
print('sent')"""),
md("From a thread, ~3 s after this cell finishes: **blue, #3**. Then from a timer, ~20 s after: **yellow, #4** (wait, with no cell running)."),
code("""threading.Thread(target=lambda: (time.sleep(3),
    send_update(CV_PARENT, bundle('cv-p', 3, 'blue'), 'cv-p')), daemon=True).start()
threading.Timer(20, lambda: send_update(CV_PARENT, bundle('cv-p', 4, 'yellow'), 'cv-p')).start()
print('thread and timer started')"""),
md("""Note the colour of the *cv-p* snapshot now (want yellow #4). Then read it
back through the page (`get_ipynb`) -- does the page's notebook hold #4?"""),
code("""RESULTS['a2_read_back_cv_p'] = read_back('cv-p')
print(json.dumps(RESULTS['a2_read_back_cv_p'], indent=1))"""),
md("""### Broadcast between cells' outputs

Each Colab cell's outputs are in an iframe of their own. A listener here and a
poster in the next cell use a `BroadcastChannel` (as cubevis's Colab
transport does). The listener also prints when its script ran: after a page
reload, a new time means restored outputs run their scripts again."""),
code(LISTENER),
code(POSTER),
md("""Does the listener (one cell up) say *received*? Then, if you have not yet,
run Part A's **Reading the companion back** cells (the re-run cell twice),
save, reload the page, and note: the *cv-p* colour, the listener's
"script ran" time (changed?), and whether it receives again."""),
md(f"""## Part B -- beside a live iclean GUI

Installs cubevis from the `{BRANCH}` branch (a minute or two), fetches a small
MS (as `iclean-colab.ipynb` does), and shows an iclean GUI with a companion
beside it that is updated after every cycle -- from inside cubevis's comm
handler, as the real implementation will do. The branch's JS (unreleased) is
loaded with `CUBEVIS_JS_TAG`: the branch's latest commit, which must have
rebuilt bundles."""),
code(f"""!pip install -q casatasks bokeh==3.9 scipy regions "cubevis[notebook] @ git+https://github.com/casangi/cubevis@{BRANCH}"
import subprocess
sha = subprocess.run(['git', 'ls-remote', 'https://github.com/casangi/cubevis', 'refs/heads/{BRANCH}'],
                     capture_output=True, text=True).stdout.split()[0]
os.environ['CUBEVIS_JS_TAG'] = sha
RESULTS['js_tag'] = sha
print('CUBEVIS_JS_TAG =', sha)"""),
code("""import ssl, certifi, urllib.request, tarfile
os.makedirs(os.path.expanduser('~/.casa/data'), exist_ok=True)
ms_path = 'refim_point_withline.ms'
ms_url = 'https://casa.nrao.edu/download/devel/casavis/data/refim_point_withline-ms.tar.gz'
if not os.path.isdir(ms_path):
    ctx = ssl.create_default_context(cafile=certifi.where())
    tarfile.open(fileobj=urllib.request.urlopen(ms_url, context=ctx, timeout=400),
                 mode='r:gz').extractall(filter='data')
print('MS:', os.path.isdir(ms_path))"""),
code("""# The companion is updated after each cycle from cubevis's comm handler
from cubevis.imaging import LocalImagingSession
_orig = LocalImagingSession.arun_cycle
CYCLES = []
async def _cycle(self):
    r = await _orig(self)
    try:
        CYCLES.append(len(CYCLES) + 1)
        update_display(bundle('cv-b', len(CYCLES) + 1, 'yellow' if len(CYCLES) % 2 else 'green'),
                       raw=True, display_id='cv-b')
        RESULTS['update_from_comm_handler'] = 'ok'
    except Exception as e:
        RESULTS['update_from_comm_handler'] = f'{type(e).__name__}: {e}'
    return r
LocalImagingSession.arun_cycle = _cycle

from cubevis import iclean
!rm -rf test.*
ic = iclean.notebook(vis=ms_path, imagename='test', imsize=512, niter=50, cycleniter=10,
                     cell='12.0arcsec', specmode='cube', interpolation='nearest', nchan=5,
                     start='1.0GHz', width='0.2GHz', pblimit=-1e-05, deconvolver='hogbom',
                     threshold='0.001Jy', cyclefactor=3, scales=[0, 3, 10])"""),
md("""Show the GUI with its companion (red, #1). Then press the GUI's
**Continue** once or twice: after each cycle the companion should change
(yellow #2, green #3, ...) while the GUI keeps working."""),
code("""ic.show()
display(bundle('cv-b', 1, 'red'), raw=True, display_id='cv-b')"""),
md("""Then, by hand: save, **reload the page**, and note whether the GUI comes
back connected (its niter should be what was left, not 50) and whether the
companion shows its last colour. Run the next cell."""),
code("""RESULTS['cycles_run'] = len(CYCLES)
RESULTS['read_back_cv_b'] = read_back('cv-b')
print(json.dumps({k: RESULTS[k] for k in ('cycles_run', 'update_from_comm_handler', 'read_back_cv_b')
                  if k in RESULTS}, indent=1))"""),
md("""## Summary

Paste this output back, with what you saw at the manual steps: the colours
after the updates and after each reload (cv-a, cv-p, cv-b), the probe line,
the broadcast listener's line before and after a reload, and whether the GUI
came back connected after the reload."""),
code("print(json.dumps(RESULTS, indent=1, default=str))"),
]
nb = nbf.v4.new_notebook()
nb.cells = cells
nb.metadata["kernelspec"] = {"name": "python3", "display_name": "Python 3", "language": "python"}
nb.metadata["colab"] = {"provenance": []}
nbf.write(nb, OUT)
print("wrote", OUT)
print(COLAB)
