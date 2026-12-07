# iclean's companion output (notebook_state_design.md, case B, 2026-12-06):
# iclean.notebook(...).show() puts a picture output before the GUI, which
# the page keeps current (the shown image tab's figures, 1.5 s after each
# exchange with the kernel).  Checked: a first picture arrives and is hidden
# while the GUI runs; a channel change and a clean cycle update it; the saved
# .ipynb holds it; after a reload with the kernel alive it stays hidden;
# with the kernel restarted (no iclean) it shows, with the dead GUI hidden.
# Notebook: ENTRY=iclean make_notebook.py (cell 0 makes and shows `vp`).
import base64
import urllib.request
NB = os.environ.get("NB", "/tmp/jl/t.ipynb")

COMP = r"""() => { const w = window.jupyterapp.shell.currentWidget; const c = w.content.widgets[0];
  const n = c.outputArea.node; const s = [...n.querySelectorAll('.cubevis-snapshot')];
  const kids = [...n.querySelectorAll('.jp-OutputArea-child')];
  return {outputs: c.outputArea.model.length,
          hidden_outputs: kids.filter(k => getComputedStyle(k).display === 'none').length,
          snapshots: s.map(e => ({classes: e.className, shown: e.offsetParent !== null && getComputedStyle(e).display !== 'none',
                                  img: (e.querySelector('img') || {}).naturalWidth || 0,
                                  caption: (e.innerText || '').slice(0, 90)}))} }"""
def comp(label):
    try:
        r = pg.evaluate(COMP); print("STEP", label, json.dumps(r)); return r
    except Exception as e:
        print("STEP", label, "ERR", e); return None

def saved():
    d = json.load(open(NB)); c = d["cells"][0]
    for o in c.get("outputs", []):
        data = o.get("data", {})
        if "application/vnd.cubevis.state+json" in data:
            return {"mimes": sorted(data), "state": data["application/vnd.cubevis.state+json"],
                    "png": data.get("image/png", "")}
    return None

def save():
    pg.evaluate("() => window.jupyterapp.commands.execute('docmanager:save')"); time.sleep(3)

DOC = "Bokeh.documents[Bokeh.documents.length - 1]"

run_cell(0, timeout=300000)
time.sleep(12)
comp("first display (want one snapshot, hidden)")
save(); s0 = saved()
print("STEP first picture saved:", bool(s0 and s0["png"]), s0 and s0["state"])

# another channel (the slider: the channel's image comes from the kernel)
ch = pg.evaluate("() => { for (const m of " + DOC + "._all_models.values()) if (m.type === 'Slider' && m.end > 0) { m.value = Math.min(m.end, 3); return m.value } return null }")
time.sleep(6); save(); s1 = saved()
print("STEP channel", ch, "picture changed:", bool(s1 and s0 and s1["png"] != s0["png"]))

# one cycle (Continue), as reload_state.py runs one
pg.evaluate("() => { for (const m of " + DOC + "._all_models.values()) { if (m.title === 'niter') m.value = '400'; if (m.title === 'cycleniter') m.value = '15' } }")
clicked = pg.evaluate("""() => { const d = """ + DOC + """;
  for (const m of d._all_models.values()) if (m.name === 'continue' && m.js_event_callbacks['button_click']) {
    const v = Bokeh.index.find_one ? Bokeh.index.find_one(m) : null;
    if (v) { v.click(); return 'clicked' } return 'no view' } }""")
time.sleep(30); save(); s2 = saved()
print("STEP continue clicked:", clicked, "picture changed after cycle:", bool(s2 and s1 and s2["png"] != s1["png"]))
if s2 and s2["png"]:
    open(out + "_companion.png", "wb").write(base64.b64decode(s2["png"]))

reload(); time.sleep(20)
comp("after reload, kernel alive (want hidden)")

kid = pg.evaluate("() => window.jupyterapp.shell.currentWidget.sessionContext.session.kernel.id")
base = URL.split("/lab")[0]
urllib.request.urlopen(urllib.request.Request(f"{base}/api/kernels/{kid}/restart", method="POST", data=b""), timeout=60)
time.sleep(5)
reload(); time.sleep(20)
comp("kernel restarted, page reloaded (want the picture shown, the GUI hidden)")
pg.screenshot(path=out + "_restarted.png", full_page=True)
print("STEP page errors:", [c.splitlines()[0] for c in console if "PAGEERROR" in c][:4])
print("STEP warnings:", [c.splitlines()[0][:160] for c in console if "[iclean]" in c][:6])
