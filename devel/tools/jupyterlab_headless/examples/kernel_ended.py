# The kernel going away ends the GUI in its cell (2026-12-06): the notebook
# bridge watches the kernel connection and fires cubevis-kernel-ended; the
# page disables the GUI ("Session ended") and the companion's picture takes
# its place.  HOW=rest (default: POST .../restart, seen as status "starting"),
# ui (kernel.restart() from the page: "restarting") or shutdown (DELETE).
# Any make_notebook.py notebook (visplot, ENTRY=vispanel, ENTRY=iclean).
import urllib.request
HOW = os.environ.get("HOW", "rest")
DOC = "Bokeh.documents[Bokeh.documents.length - 1]"
COMP = r"""() => { const w = window.jupyterapp.shell.currentWidget; const c = w.content.widgets[0];
  const n = c.outputArea.node; const s = [...n.querySelectorAll('.cubevis-snapshot')];
  const kids = [...n.querySelectorAll('.jp-OutputArea-child')];
  const sh = [...""" + DOC + r"""._all_models.values()].find(m => m.type.endsWith('Showable'));
  return {disabled: sh ? sh.disabled : null, message: sh ? sh.disabled_message : null,
          hidden_outputs: kids.filter(k => getComputedStyle(k).display === 'none').length,
          snapshots: s.map(e => ({shown: e.offsetParent !== null && getComputedStyle(e).display !== 'none',
                                  img: (e.querySelector('img') || {}).naturalWidth || 0}))} }"""
run_cell(0, timeout=300000); time.sleep(12)
print("STEP running", json.dumps(pg.evaluate(COMP)))
kid = pg.evaluate("() => window.jupyterapp.shell.currentWidget.sessionContext.session.kernel.id")
base = URL.split("/lab")[0]
if HOW == "ui":
    pg.evaluate("() => window.jupyterapp.shell.currentWidget.sessionContext.session.kernel.restart()")
elif HOW == "shutdown":
    urllib.request.urlopen(urllib.request.Request(f"{base}/api/kernels/{kid}", method="DELETE"), timeout=60)
else:
    urllib.request.urlopen(urllib.request.Request(f"{base}/api/kernels/{kid}/restart", method="POST", data=b""), timeout=60)
time.sleep(12)
print(f"STEP after HOW={HOW} (want disabled, 'Session ended', the GUI hidden, the picture shown)", json.dumps(pg.evaluate(COMP)))
print("STEP page errors:", [c.splitlines()[0] for c in console if "PAGEERROR" in c][:4])
