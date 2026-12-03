# visplot's GUI in a cell (spin-off issue 2, 2026-12-02): VW=<px> sets the
# window width.  Reports the output area against the GUI's right edge and any
# button past it (want none; the GUI takes the cell's width), the bridge
# widget's saved text/plain (want ''), and page errors.  Run cell_display_open.py
# next, on the notebook this one saved, to see it opened with no plotter.
import json, urllib.request
VW = int(os.environ.get("VW", "1600"))
pg.set_viewport_size({"width": VW, "height": 1100})
run_cell(0, timeout=180000)
time.sleep(8)
print(f"STEP VW={VW}:", pg.evaluate("""() => {
  const area = document.querySelector('.jp-OutputArea-executeResult .jp-OutputArea-output').getBoundingClientRect();
  const out = []; let maxr = 0;
  function walk(v) { const r = v.el.getBoundingClientRect(); if (r.width) maxr = Math.max(maxr, r.right);
    if ((v.model.type === 'Button' || v.model.type === 'Toggle') && r.right > area.right + 1) out.push(String(v.model.label).slice(0,10));
    for (const c of (v.child_views || [])) walk(c); }
  const root = Bokeh.index.roots.find(r => r.model.type.endsWith('Showable')); walk(root);
  return {area: [Math.round(area.left), Math.round(area.right)], maxRight: Math.round(maxr), clipped: out,
          sizing: root.model.sizing_mode, h: Math.round(root.el.getBoundingClientRect().height)} }"""))
pg.screenshot(path=out + f"_{VW}.png")
pg.evaluate("() => window.jupyterapp.commands.execute('docmanager:save')"); time.sleep(3)
nb = json.load(urllib.request.urlopen("http://127.0.0.1:8899/api/contents/t.ipynb"))["content"]
for i, o in enumerate(nb["cells"][0]["outputs"]):
    d = o.get("data", {})
    if "application/vnd.jupyter.widget-view+json" in d:
        print("STEP bridge text/plain:", repr(d.get("text/plain")))
errs = [c for c in console if "PAGEERROR" in c or c.startswith("error")]
print("STEP page ERRORS:", len(errs), [e[:140] for e in errs[:5]])
