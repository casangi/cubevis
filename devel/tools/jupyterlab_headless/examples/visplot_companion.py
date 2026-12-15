# visplot's companion output (notebook_state_design.md, case B, 2026-11-30):
# show() puts a second output before the GUI; the page sends a picture of its
# plots with its snapshots and the kernel puts it there.  Checked: the
# picture arrives (first display, and after a Plot), it is hidden while the
# GUI runs, the saved .ipynb holds it, after a reload with the plotter alive
# it stays hidden, and with the kernel restarted (no plotter) it shows.
# Needs make_notebook.py's notebook (cell 0 makes and shows `vp`).
NB = os.environ.get("NB", "/tmp/jl/t.ipynb")

COMP = r"""() => { const w = window.jupyterapp.shell.currentWidget; const c = w.content.widgets[0];
  const n = c.outputArea.node; const s = [...n.querySelectorAll('.cubevis-snapshot')];
  return {outputs: c.outputArea.model.length,
          snapshots: s.map(e => ({classes: e.className, shown: e.offsetParent !== null && getComputedStyle(e).display !== 'none',
                                  img: (e.querySelector('img') || {}).naturalWidth || 0,
                                  caption: (e.innerText || '').slice(0, 90)}))} }"""
def comp(label):
    try: print("STEP", label, json.dumps(pg.evaluate(COMP)))
    except Exception as e: print("STEP", label, "ERR", e)

def saved():
    d = json.load(open(NB)); c = d["cells"][0]
    out = []
    for o in c.get("outputs", []):
        data = o.get("data", {})
        if "application/vnd.cubevis.state+json" in data:
            out.append({"mimes": sorted(data), "state": data["application/vnd.cubevis.state+json"],
                        "png_bytes": len(data.get("image/png", "")) * 3 // 4})
    return out

def settle(timeout=40):
    t0 = time.time(); time.sleep(1.5)
    while time.time() - t0 < timeout and pg.evaluate("() => (window.__cvBusyN || 0)") != 0:
        time.sleep(0.5)

def press_plot():
    return pg.evaluate("""() => { const d = Bokeh.documents[Bokeh.documents.length - 1];
        for (const m of d._all_models.values()) if (m.type === 'Button' && /^Plot/.test(m.label || '')) {
          for (const cb of m.js_event_callbacks['button_click']) cb.execute(m); return true } return false }""")

run_cell(0, timeout=180000)
time.sleep(10)
comp("first display (want one snapshot with a picture, hidden)")
pg.evaluate("""() => { const d = Bokeh.documents[Bokeh.documents.length - 1];
  for (const m of d._all_models.values()) if (m.type === 'Select' && m.title === 'Raster quantity') { m.value = 'PHASE'; return } }""")
press_plot(); settle(); time.sleep(4)
comp("after Plot with Phase (picture updated, hidden)")
pg.evaluate("() => window.jupyterapp.commands.execute('docmanager:save')"); time.sleep(3)
print("STEP saved:", json.dumps(saved()))
# the picture itself, as saved
import base64
for o in json.load(open(NB))["cells"][0]["outputs"]:
    if "image/png" in o.get("data", {}):
        open(out + "_companion.png", "wb").write(base64.b64decode(o["data"]["image/png"]))
reload(); time.sleep(20)
comp("after reload, plotter alive (want hidden)")
# a new kernel: no plotter -- the saved picture should show on a page load
# (restarted through the server's API: the menu command waits on a dialog)
import urllib.request
kid = pg.evaluate("() => window.jupyterapp.shell.currentWidget.sessionContext.session.kernel.id")
base = URL.split("/lab")[0]
urllib.request.urlopen(urllib.request.Request(f"{base}/api/kernels/{kid}/restart", method="POST", data=b""), timeout=60)
time.sleep(5)
reload(); time.sleep(20)
comp("kernel restarted, page reloaded, cell not run (want the picture shown)")
pg.screenshot(path=out + "_restarted.png", full_page=True)
print("STEP page errors:", [c.splitlines()[0] for c in console if "PAGEERROR" in c][:4])
print("STEP warnings:", [c.splitlines()[0][:160] for c in console if "[visplot]" in c][:6])
