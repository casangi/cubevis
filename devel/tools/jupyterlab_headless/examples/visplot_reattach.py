# visplot comes back as it was after a page reload (spin-off issue 1, case A,
# 2026-11-30).  Panel A: Plot with Phase, a live color-scaling change, a zoom;
# the layout set to Over / Under; then, after the page's snapshot has gone to
# the kernel, an edit that is never sent (Panel A's raster Y axis).  Saved,
# reloaded: the page should show Phase, the scaling, the zoom and the layout
# (with Panel A's image drawn), and not the unsent edit; Plot stays green.
# MODE=unsaved: reload without saving (no GUI comes back), then
# vp.show(redisplay=True), which should come back the same way.
# Needs make_notebook.py's notebook (cell 0 makes and shows `vp`).
MODE = os.environ.get("MODE", "saved")
STATE = r"""() => {
  const d = Bokeh.documents[Bokeh.documents.length - 1]; const r = {};
  const first = (pred) => { for (const m of d._all_models.values()) if (pred(m)) return m; return null; };
  const sel = (t) => { const m = first(x => x.type === 'Select' && x.title === t); return m ? m.value : null; };
  const lay = first(m => m.type === 'RadioButtonGroup' && (m.labels || []).join('|') === 'One|Side by Side|Over / Under|Grid');
  r.layout = lay ? lay.active : null;
  r.quantity = sel('Raster quantity');
  r.scaling = sel('Color scaling');
  r.y_axis = sel('Raster Y axis');
  const fig = first(m => m.type === 'Figure' && m.title && /Time vs Channel|Amplitude|Phase/.test(m.title.text || '') && m.x_range.type === 'Range1d'
                         && m.renderers.some(g => g.glyph && g.glyph.type === 'ImageRGBA'));
  if (fig) {
    r.title = fig.title.text;
    r.x = [fig.x_range.start, fig.x_range.end, fig.x_range.reset_start, fig.x_range.reset_end].map(v => +(+v).toFixed(3));
    const g = fig.renderers.find(g => g.glyph && g.glyph.type === 'ImageRGBA');
    const im = g.data_source.data.image[0];
    r.image = im ? (im.shape ? im.shape.join('x') : (im.length + '')) : null;
    r.image_x = [g.data_source.data.x[0], g.data_source.data.dw[0]].map(v => +(+v).toFixed(3));
  }
  const pb = first(m => m.type === 'Button' && /^Plot/.test(m.label || ''));
  r.plot_btn = pb ? pb.button_type : null;
  r.busy = window.__cvBusyN || 0;
  return r;
}"""
def state(label):
    try: print("STEP", label, json.dumps(pg.evaluate(STATE)))
    except Exception as e: print("STEP", label, "ERR", e)

def settle(timeout=40):
    t0 = time.time(); time.sleep(1.5)
    while time.time() - t0 < timeout and pg.evaluate("() => (window.__cvBusyN || 0)") != 0:
        time.sleep(0.5)

def setsel(title, v):
    return pg.evaluate("""([t, v]) => { const d = Bokeh.documents[Bokeh.documents.length - 1];
        for (const m of d._all_models.values()) if (m.type === 'Select' && m.title === t) { m.value = v; return true } return false }""", [title, v])

def press_plot():
    return pg.evaluate("""() => { const d = Bokeh.documents[Bokeh.documents.length - 1];
        for (const m of d._all_models.values()) if (m.type === 'Button' && /^Plot/.test(m.label || '')) {
          for (const cb of m.js_event_callbacks['button_click']) cb.execute(m); return true } return false }""")

run_cell(0, timeout=180000)
time.sleep(8)
state("initial")
setsel("Raster quantity", "PHASE"); press_plot(); settle()
state("after Plot with Phase")
setsel("Color scaling", "sqrt"); settle()
pg.evaluate("""() => { const d = Bokeh.documents[Bokeh.documents.length - 1];
  for (const m of d._all_models.values()) if (m.type === 'Figure' && m.title && /Phase/.test(m.title.text || '') && m.x_range.type === 'Range1d') {
    const a = m.x_range.reset_start, b = m.x_range.reset_end; m.x_range.setv({start: a + (b - a) * 0.25, end: a + (b - a) * 0.5}); return } }""")
settle()
pg.evaluate("""() => { const d = Bokeh.documents[Bokeh.documents.length - 1];
  for (const m of d._all_models.values()) if (m.type === 'RadioButtonGroup' && (m.labels || []).join('|') === 'One|Side by Side|Over / Under|Grid') { m.active = 2; return } }""")
settle()
time.sleep(4)                      # the snapshot goes 1.5 s after the last answer
setsel("Raster Y axis", "BASELINE")  # never sent: lost by design
time.sleep(1)
state("before reload")
pg.screenshot(path=out + "_before.png")
if MODE == "saved":
    pg.evaluate("() => window.jupyterapp.commands.execute('docmanager:save')")
    time.sleep(2)
reload()
time.sleep(25)
if MODE != "saved":
    run_cell(add_cell("vp.show(redisplay=True)"), timeout=120000)
    time.sleep(15)
settle()
state("after reload (want Phase, sqrt, the zoom, layout 2, Y axis TIME, Plot green)")
print("STEP page errors:", [c.splitlines()[0] for c in console if "PAGEERROR" in c][:4])
print("STEP restore warnings:", [c.splitlines()[0][:160] for c in console if "[visplot] restor" in c or "redrawing the panels" in c][:6])
pg.screenshot(path=out + "_after.png")
i = add_cell("import json; print(len(json.dumps(vp._page_snapshot)), len(vp._page_snapshot['models']))")
print("STEP snapshot size (bytes, models):", run_cell(i, timeout=60000).strip()[-40:])
print("STEP snapshots sent:", sum(1 for c in console if "page snapshot" in c))
