# Output View (JupyterLab's "Create New View for Cell Output"), spin-off
# issue 2 / review JC-1, 2026-12-02.  A: a view opened after the cell ran --
# both page CommMgrs get replies.  B: the notebook saved and loaded again
# without ?reset, so JupyterLab restores the notebook and the view at the
# same moment: the BokehJS loader runs twice (one run never finished
# loading), and only one copy gets replies (both say 'running').
# Issue 2: Output View sharing the comm.  (a) a view opened later; (b) a page
# load that restores the notebook and its Output View at the same moment.
run_cell(0, timeout=180000)
time.sleep(6)
LABEL = """() => { (window.__cvCommMgrs || []).forEach((m, i) => {
    for (const c of m.comms.values()) c.register('__whoami__', () => ({view: i})) }) }"""
PROBE = """() => new Promise(resolve => {
    const out = {};
    (window.__cvCommMgrs || []).forEach((m, i) => {
        const comm = [...m.comms.values()][0];
        if (!comm) { out['view' + i] = 'no comm'; return }
        comm.send('__probe__', {view: i}, r => { out['view' + i] = r && (r.error ? 'answered' : r) });
    });
    setTimeout(() => resolve({states: (window.__cvCommMgrs||[]).map(m => m.state), replies: out}), 5000);
})"""
def views(label):
    print("STEP", label, "roots:", pg.evaluate("() => Bokeh.index.roots.filter(r => r.model.type.endsWith('Showable')).map(r => [Math.round(r.el.getBoundingClientRect().width), r.model.disabled])"))
    print("STEP", label, "probe:", pg.evaluate(PROBE))

views("A one view")
pg.evaluate("""() => { const nb = window.jupyterapp.shell.currentWidget.content; nb.activeCellIndex = 0;
               return window.jupyterapp.commands.execute('notebook:create-output-view') }""")
time.sleep(10)
views("A two views")
pg.screenshot(path=out + "_A.png")

# (b) save, load without ?reset so the workspace (with the view) is restored
pg.evaluate("() => window.jupyterapp.commands.execute('docmanager:save')"); time.sleep(2)
pg.goto(URL.split("?")[0])
pg.wait_for_function("() => window.jupyterapp && window.jupyterapp.shell.currentWidget", timeout=60000)
reqs = []
pg.on("requestfinished", lambda r: reqs.append(("ok", r.url.split("/")[-1])) if r.url.endswith(".js") and ("cdn" in r.url) else None)
pg.on("requestfailed", lambda r: reqs.append(("FAIL", r.url.split("/")[-1], r.failure)) if r.url.endswith(".js") else None)
t0 = time.time(); got = False
while time.time() - t0 < 90:
    if pg.evaluate("() => typeof window.Bokeh !== 'undefined' && !!Bokeh.index"):
        got = True; break
    time.sleep(1)
print(f"STEP B Bokeh defined: {got} after {time.time()-t0:.0f} s; script fetches:", reqs)
print("STEP B loader state:", pg.evaluate("() => ({loading: window._bokeh_is_loading, failed: window._bokeh_failed_load, cbs: (window._bokeh_onload_callbacks||[]).length, ts: window._bokeh_timeout})"))
if not got:
    pg.screenshot(path=out + "_B.png"); raise SystemExit
time.sleep(8)
print("STEP B widgets:", pg.evaluate("() => [...window.jupyterapp.shell.widgets('main')].map(w => w.title.label)"))
views("B restored")
pg.screenshot(path=out + "_B.png")
errs = [c for c in console if "PAGEERROR" in c or c.startswith("error")]
print("STEP page errors:", len(errs), [e[:160] for e in errs[:8]])
