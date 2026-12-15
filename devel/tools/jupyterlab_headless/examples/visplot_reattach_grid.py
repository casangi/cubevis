# visplot reattach in the Grid layout (spin-off issue 1, case A, 2026-11-30):
# Grid, Plot, page 2, the Light theme and Elapsed time labels, Panel B's
# scatter scaling changed first (in Side by Side).  Saved and reloaded: the
# page should come back in Grid on page 2, Light, Elapsed, with the scaling.
# Needs make_notebook.py's notebook (cell 0 makes and shows `vp`).
STATE = r"""() => {
  const d = Bokeh.documents[Bokeh.documents.length - 1]; const r = {};
  const first = (pred) => { for (const m of d._all_models.values()) if (pred(m)) return m; return null; };
  const rbg = (labels) => { const m = first(x => x.type === 'RadioButtonGroup' && (x.labels || []).join('|') === labels); return m ? m.active : null; };
  r.layout = rbg('One|Side by Side|Over / Under|Grid');
  r.time_labels = rbg('UTC|Elapsed');
  const t = first(m => m.type === 'Toggle'); r.theme_toggle = t ? [t.active, t.label] : null;
  const sc = first(m => m.type === 'Select' && /^Color scaling — /.test(m.title || '')); r.scatter_scaling = sc ? sc.value : null;
  const G = window.__cvGrid ? Object.values(window.__cvGrid).sort((a, b) => b.state().nCells - a.state().nCells)[0] : null;
  if (G) { const s = G.state(); r.grid = {page: s.page, nPages: s.nPages, nCells: s.nCells, playing: !!s.playing}; }
  r.busy = window.__cvBusyN || 0;
  return r;
}"""
def state(label):
    try: print("STEP", label, json.dumps(pg.evaluate(STATE)))
    except Exception as e: print("STEP", label, "ERR", e)

def settle(timeout=60):
    t0 = time.time(); time.sleep(1.5)
    while time.time() - t0 < timeout and pg.evaluate("() => (window.__cvBusyN || 0)") != 0:
        time.sleep(0.5)

def setsel_re(pattern, v):
    return pg.evaluate("""([p, v]) => { const d = Bokeh.documents[Bokeh.documents.length - 1];
        for (const m of d._all_models.values()) if (m.type === 'Select' && new RegExp(p).test(m.title || '')) { m.value = v; return true } return false }""", [pattern, v])

def set_rbg(labels, i):
    return pg.evaluate("""([l, i]) => { const d = Bokeh.documents[Bokeh.documents.length - 1];
        for (const m of d._all_models.values()) if (m.type === 'RadioButtonGroup' && (m.labels || []).join('|') === l) { m.active = i; return true } return false }""", [labels, i])

def press_plot():
    return pg.evaluate("""() => { const d = Bokeh.documents[Bokeh.documents.length - 1];
        for (const m of d._all_models.values()) if (m.type === 'Button' && /^Plot/.test(m.label || '')) {
          for (const cb of m.js_event_callbacks['button_click']) cb.execute(m); return true } return false }""")

run_cell(0, timeout=180000)
time.sleep(8)
state("initial")
setsel_re("^Color scaling — ", "sqrt"); settle()
set_rbg("One|Side by Side|Over / Under|Grid", 3); settle()
setsel_re("^Rows$", "1"); setsel_re("^Cols$", "2"); settle()
press_plot(); settle(90)
state("Grid drawn")
pg.evaluate("() => Object.values(window.__cvGrid).sort((a, b) => b.state().nCells - a.state().nCells)[0].go(1)"); settle()
pg.evaluate("() => { const d = Bokeh.documents[Bokeh.documents.length - 1]; for (const m of d._all_models.values()) if (m.type === 'Toggle') { m.active = !m.active; return } }")
settle()
set_rbg("UTC|Elapsed", 1); settle()
time.sleep(4)
state("before reload")
pg.screenshot(path=out + "_before.png")
pg.evaluate("() => window.jupyterapp.commands.execute('docmanager:save')")
time.sleep(2)
reload()
time.sleep(25)
settle(60)
time.sleep(3)
state("after reload (want layout 3, page 1, light, Elapsed, sqrt)")
print("STEP page errors:", [c.splitlines()[0] for c in console if "PAGEERROR" in c][:4])
print("STEP restore warnings:", [c.splitlines()[0][:160] for c in console if "[visplot] restor" in c or "redrawing the panels" in c or "grid page" in c][:6])
pg.screenshot(path=out + "_after.png")
