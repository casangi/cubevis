# jupyter_bokeh (Bokeh as an ipywidget) on reload and reopen (2026-11-30), for
# comparison with cubevis's notebook state (notebook_state_design.md, "Other
# tools").  Notebook: cell 0 `output_notebook()`; cell 1 a Slider (title 's')
# and a figure in `BokehModel(column(s, p))`; cell 2 prints s.value; cell 3
# sets s.value = 7; cell 4 prints s.value.  BokehJS must load in its own cell
# first, or the widget fails with "Could not create a view for model".
VAL = """() => { if (typeof Bokeh === 'undefined') return 'no Bokeh';
  for (const d of Bokeh.documents) for (const m of d._all_models.values()) if (m.title === 's' && m.value !== undefined) return m.value;
  return 'no slider' }"""
SETB = """(v) => { for (const d of Bokeh.documents) for (const m of d._all_models.values()) if (m.title === 's' && m.value !== undefined) { m.value = v; return 'set' } return 'none' }"""
OUT = """() => window.jupyterapp.shell.currentWidget.content.widgets[1].outputArea.node.innerText.slice(0, 300).replace(/\\n/g, ' | ')"""
run_cell(0, timeout=120000); time.sleep(4)
run_cell(1, timeout=120000); time.sleep(6)
print("STEP shown, browser value:", pg.evaluate(VAL), "| output text:", pg.evaluate(OUT))
print("STEP browser set 3:", pg.evaluate(SETB, 3)); time.sleep(2)
print("STEP python sees:", run_cell(2).strip())
run_cell(3); time.sleep(2)
print("STEP python set 7, browser value:", pg.evaluate(VAL))
pg.evaluate("() => window.jupyterapp.commands.execute('docmanager:save')"); time.sleep(3)
saved0 = json.load(open(os.environ["NB"]))
print("STEP saved before reload: output mimes", [sorted(x.get("data", {}).keys()) for x in saved0["cells"][1].get("outputs", [])],
      "| metadata.widgets:", json.dumps(saved0.get("metadata", {}).get("widgets", {}))[:160])
nc = len(console)
reload(); time.sleep(20)
print("STEP after reload (kernel alive), browser value:", pg.evaluate(VAL), "| output:", pg.evaluate(OUT))
print("STEP console after reload:", [c.splitlines()[0][:160] for c in console[nc:] if 'rror' in c or 'idget' in c or 'Bokeh' in c][:8])
print("STEP python sees:", run_cell(4).strip())
try:
    print("STEP browser set 5:", pg.evaluate(SETB, 5)); time.sleep(2)
except Exception as e:
    print("STEP browser set 5: failed", str(e)[:80])
pg.evaluate("() => window.jupyterapp.commands.execute('docmanager:save')"); time.sleep(3)
saved = json.load(open(os.environ["NB"]))
o = saved["cells"][1].get("outputs", [])
print("STEP saved output mimes:", [sorted(x.get("data", {}).keys()) for x in o],
      "| notebook metadata widgets:", "widgets" in saved.get("metadata", {}),
      json.dumps(saved.get("metadata", {}).get("widgets", {}))[:200])
pg.evaluate("() => window.jupyterapp.commands.execute('kernelmenu:shutdown')"); time.sleep(4)
reload(); time.sleep(8)
try:
    v = pg.evaluate(VAL)
except Exception as e:
    v = str(e)[:60]
print("STEP reopened, kernel stopped, browser value:", v, "| output:", pg.evaluate(OUT))
pg.screenshot(path=out + "_nokernel.png")
