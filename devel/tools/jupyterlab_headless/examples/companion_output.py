# Companion output prototype (2026-11-30, notebook_state_design.md, the
# "(verify)" items).  Notebook from companion_nb.py.  STEP lines report:
# the snapshot shown in cell 1's output (data-n), whether the iclean GUI
# still works after each update, what the saved .ipynb holds, the same after
# a reload and in an untrusted copy, and what the kernel reads back.
import subprocess
NB = os.environ["NB"]                     # the notebook's path on disk

SNAP = r"""() => { const nb = window.jupyterapp.shell.currentWidget.content;
  const c = nb.widgets[1]; if (!c || !c.outputArea) return null;
  const s = c.outputArea.node.querySelectorAll('.cubevis-snapshot');
  const imgs = c.outputArea.node.querySelectorAll('img');
  return {snapshots: [...s].map(e => e.getAttribute('data-n')), imgs: imgs.length,
          bokeh_docs: (typeof Bokeh !== 'undefined') ? Bokeh.documents.length : 0} }"""
GUI = r"""() => { if (typeof Bokeh === 'undefined') return 'no Bokeh';
  const d = Bokeh.documents[Bokeh.documents.length - 1]; let r = {};
  for (const m of d._all_models.values()) {
    if (m.title === 'niter') r.niter = m.value;
    if (m.name === 'continue' && m.js_event_callbacks && m.js_event_callbacks['button_click']) {
      const v = Bokeh.index.find_one ? Bokeh.index.find_one(m) : null;
      r.continue_view = !!(v && v.el && v.el.isConnected) }
  } return r }"""
def snap(label): print("STEP", label, json.dumps(pg.evaluate(SNAP)), json.dumps(pg.evaluate(GUI)))
def saved():
    d = json.load(open(NB)); c = d["cells"][1]
    return [{"mimes": sorted(o.get("data", {}).keys()), "state": o.get("data", {}).get("application/vnd.cubevis.state+json"),
             "metadata": o.get("metadata")} for o in c.get("outputs", []) if o.get("output_type") == "display_data"
            and "application/vnd.cubevis.state+json" in o.get("data", {})]

print("STEP cell0:", run_cell(0, timeout=300000).strip().splitlines()[-1][:300])
run_cell(1, timeout=300000); time.sleep(12)
snap("cell1 shown (want ['1'])")
run_cell(2); time.sleep(1)
snap("updated from a later cell (want ['2'])")
run_cell(3); time.sleep(4)
snap("updated from a thread (want ['3'])")
print("STEP continue:", pg.evaluate("""() => { const d = Bokeh.documents[Bokeh.documents.length - 1];
  for (const m of d._all_models.values()) if (m.name === 'continue' && m.js_event_callbacks['button_click']) {
    const v = Bokeh.index.find_one(m); if (v) { v.click(); return 'clicked' } } return 'none' }"""))
time.sleep(30)
snap("updated from a comm handler (want ['4'], niter below 50)")
pg.evaluate("() => window.jupyterapp.commands.execute('docmanager:save')"); time.sleep(3)
print("STEP saved file:", json.dumps(saved()))
reload(); time.sleep(12)
snap("after reload (want ['4'], one img, GUI back)")
print("STEP readback:", run_cell(5).strip()[-500:])
# an untrusted copy: opened as another notebook, never run
cp = NB.replace(".ipynb", "_copy.ipynb"); subprocess.run(["cp", NB, cp])
pg.goto(URL.replace(os.path.basename(NB), os.path.basename(cp)) + "?reset")
pg.wait_for_function("() => window.jupyterapp && window.jupyterapp.shell.currentWidget && window.jupyterapp.shell.currentWidget.content && window.jupyterapp.shell.currentWidget.content.widgets.length > 1", timeout=60000)
time.sleep(6)
print("STEP untrusted copy:", json.dumps(pg.evaluate("""() => { const w = window.jupyterapp.shell.currentWidget;
  const c = w.content.widgets[1]; const n = c.outputArea.node;
  return {trusted: c.model.trusted, snapshots: [...n.querySelectorAll('.cubevis-snapshot')].map(e => e.getAttribute('data-n')),
          imgs: [...n.querySelectorAll('img')].map(i => (i.getAttribute('src') || '').slice(0, 22)),
          text: n.innerText.slice(0, 200)} }""")))
pg.screenshot(path=out + "_untrusted.png")
