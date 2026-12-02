# visplot's view restored when its cell is run again in a new kernel
# (notebook_state_design.md, case C, 2026-12-01).  Plot with Phase, Over /
# Under, a zoom, then Panel A's raster Y axis staged (not plotted) and a live
# color scaling sent after it; saved; the kernel restarted, the page reloaded
# and the cell run again: the view should come back -- Phase plotted, the
# layout, the zoom, the scaling, and the Y axis still staged (Plot orange).
# Then the cell is edited (another argument) and run again: no restore, and
# the cell says why.
# Needs make_notebook.py's notebook (cell 0: visplot.notebook(...); vp.show()).
import urllib.request
STATE = r"""() => {
  const d = Bokeh.documents[Bokeh.documents.length - 1]; const r = {};
  const first = (pred) => { for (const m of d._all_models.values()) if (pred(m)) return m; return null; };
  const sel = (t) => { const m = first(x => x.type === 'Select' && x.title === t); return m ? m.value : null; };
  const lay = first(m => m.type === 'RadioButtonGroup' && (m.labels || []).join('|') === 'One|Side by Side|Over / Under|Grid');
  r.layout = lay ? lay.active : null;
  r.quantity = sel('Raster quantity');
  r.scaling = sel('Color scaling');
  r.y_axis = sel('Raster Y axis');
  const fig = first(m => m.type === 'Figure' && m.title && /Time vs Channel/.test(m.title.text || '') && m.x_range.type === 'Range1d'
                         && m.renderers.some(g => g.glyph && g.glyph.type === 'ImageRGBA'));
  if (fig) {
    r.title = fig.title.text;
    r.x = [fig.x_range.start, fig.x_range.end, fig.x_range.reset_start, fig.x_range.reset_end].map(v => +(+v).toFixed(3));
  }
  const pb = first(m => m.type === 'Button' && /^Plot/.test(m.label || ''));
  r.plot_btn = pb ? pb.button_type : null;
  r.busy = window.__cvBusyN || 0;
  return r;
}"""
def state(label):
    try: print("STEP", label, json.dumps(pg.evaluate(STATE)))
    except Exception as e: print("STEP", label, "ERR", e)

def settle(timeout=60):
    t0 = time.time(); time.sleep(1.5)
    while time.time() - t0 < timeout and pg.evaluate("() => (window.Bokeh ? (window.__cvBusyN || 0) : 0)") != 0:
        time.sleep(0.5)

def setsel(title, v):
    return pg.evaluate("""([t, v]) => { const d = Bokeh.documents[Bokeh.documents.length - 1];
        for (const m of d._all_models.values()) if (m.type === 'Select' && m.title === t) { m.value = v; return true } return false }""", [title, v])

def press_plot():
    return pg.evaluate("""() => { const d = Bokeh.documents[Bokeh.documents.length - 1];
        for (const m of d._all_models.values()) if (m.type === 'Button' && /^Plot/.test(m.label || '')) {
          for (const cb of m.js_event_callbacks['button_click']) cb.execute(m); return true } return false }""")

def restart_kernel():
    kid = pg.evaluate("() => window.jupyterapp.shell.currentWidget.sessionContext.session.kernel.id")
    base = URL.split("/lab")[0]
    urllib.request.urlopen(urllib.request.Request(f"{base}/api/kernels/{kid}/restart", method="POST", data=b""), timeout=60)
    time.sleep(5)

def save():
    pg.evaluate("() => window.jupyterapp.commands.execute('docmanager:save')"); time.sleep(3)

run_cell(0, timeout=180000)
time.sleep(8)
setsel("Raster quantity", "PHASE"); press_plot(); settle()
pg.evaluate("""() => { const d = Bokeh.documents[Bokeh.documents.length - 1];
  for (const m of d._all_models.values()) if (m.type === 'RadioButtonGroup' && (m.labels || []).join('|') === 'One|Side by Side|Over / Under|Grid') { m.active = 2; return } }""")
settle()
pg.evaluate("""() => { const d = Bokeh.documents[Bokeh.documents.length - 1];
  for (const m of d._all_models.values()) if (m.type === 'Figure' && m.title && /Phase/.test(m.title.text || '') && m.x_range.type === 'Range1d') {
    const a = m.x_range.reset_start, b = m.x_range.reset_end; m.x_range.setv({start: a + (b - a) * 0.25, end: a + (b - a) * 0.5}); return } }""")
settle()
setsel("Raster Y axis", "BASELINE")       # staged
setsel("Color scaling", "log"); settle()  # live, sent after it
time.sleep(4)
state("before")
save()
restart_kernel()
reload(); time.sleep(10)
run_cell(0, timeout=180000)
time.sleep(10); settle(90); time.sleep(3)
state("cell run again (want Phase, layout 2, the zoom, log, Y axis BASELINE staged: Plot warning)")
print("STEP cell says:", [l for l in cell_output(0).splitlines() if "saved view" in l])
pg.screenshot(path=out + "_rerun.png")
# the call changed: no restore, and why
save()
restart_kernel()
reload(); time.sleep(10)
pg.evaluate("""() => { const c = window.jupyterapp.shell.currentWidget.content.widgets[0];
  c.model.sharedModel.setSource(c.model.sharedModel.getSource().replace("visplot.notebook(ms=", "visplot.notebook(theme='light', ms=")) }""")
run_cell(0, timeout=180000)
time.sleep(10); settle(90)
state("call changed (want first view: AMPLITUDE, layout 1)")
print("STEP cell says:", [l for l in cell_output(0).splitlines() if "saved view" in l])
print("STEP page errors:", [c.splitlines()[0] for c in console if "PAGEERROR" in c][:4])
print("STEP warnings:", [c.splitlines()[0][:160] for c in console if "[visplot]" in c][:6])
