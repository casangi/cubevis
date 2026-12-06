# vp.close() parks the GUI (2026-12-06): disabled ("Session closed"), the
# companion's picture in its place.  Plots Phase and closes at once (inside
# the 1.5 s before the page's next snapshot): the page sends its pending
# picture first (flushPicture), so the saved picture is the Phase plot.
# make_notebook.py's notebook (visplot; ENTRY=vispanel works too).
DOC = "Bokeh.documents[Bokeh.documents.length - 1]"
COMP = r"""() => { const w = window.jupyterapp.shell.currentWidget; const c = w.content.widgets[0];
  const n = c.outputArea.node; const s = [...n.querySelectorAll('.cubevis-snapshot')];
  const kids = [...n.querySelectorAll('.jp-OutputArea-child')];
  const sh = [...""" + DOC + r"""._all_models.values()].find(m => m.type.endsWith('Showable'));
  return {disabled: sh ? sh.disabled : null, message: sh ? sh.disabled_message : null,
          hidden_outputs: kids.filter(k => getComputedStyle(k).display === 'none').length,
          snapshots: s.map(e => ({shown: e.offsetParent !== null && getComputedStyle(e).display !== 'none',
                                  img: (e.querySelector('img') || {}).naturalWidth || 0}))} }"""
NB = os.environ.get("NB", "/tmp/jl/t.ipynb")
def saved_png():
    for o in json.load(open(NB))["cells"][0].get("outputs", []):
        if "application/vnd.cubevis.state+json" in o.get("data", {}):
            return o["data"].get("image/png")
def save():
    pg.evaluate("() => window.jupyterapp.commands.execute('docmanager:save')"); time.sleep(3)
run_cell(0, timeout=180000); time.sleep(12); save(); before = saved_png()
pg.evaluate("""() => { const d = Bokeh.documents[Bokeh.documents.length - 1];
  for (const m of d._all_models.values()) if (m.type === 'Select' && m.title === 'Raster quantity') m.value = 'PHASE';
  for (const m of d._all_models.values()) if (m.type === 'Button' && /^Plot/.test(m.label || '')) { for (const cb of m.js_event_callbacks['button_click']) cb.execute(m); break } }""")
t0 = time.time()
while pg.evaluate("() => (window.__cvBusyN || 0)") != 0 and time.time() - t0 < 30: time.sleep(0.1)
i = add_cell("vp.close()")             # within 1.5 s of the Plot's answer
run_cell(i, timeout=60000)
print("STEP closed", round(time.time() - t0, 1), "s after Plot was pressed")
time.sleep(5); save(); after = saved_png()
print("STEP picture changed by close (the Phase plot):", bool(before and after and before != after))
import base64; open(out + "_closed.png", "wb").write(base64.b64decode(after))

print("STEP after close (want disabled, Session closed, the GUI hidden, the picture shown)", json.dumps(pg.evaluate(COMP)))
print("STEP page errors:", [c.splitlines()[0] for c in console if "PAGEERROR" in c][:4])
