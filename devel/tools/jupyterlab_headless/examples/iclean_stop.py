# iclean's Stop shows the companion's picture in the GUI's place (2026-12-06):
# rather than the GUI greyed out under "Interaction Complete", the cell shows
# what a saved notebook opened later shows.  Changes the channel (the picture
# follows 1.5 s later), changes it again and presses Stop at once (inside the
# 1.5 s): the last picture is the one Stop takes, of the new channel.
# Checked: the GUI's output hidden, the picture shown, the saved picture is
# the one taken at Stop.  Notebook: ENTRY=iclean (a cube: ICKW with
# specmode='cube').
import base64
NB = os.environ.get("NB", "/tmp/jl/t.ipynb")
DOC = "Bokeh.documents[Bokeh.documents.length - 1]"

COMP = r"""() => { const w = window.jupyterapp.shell.currentWidget; const c = w.content.widgets[0];
  const n = c.outputArea.node; const s = [...n.querySelectorAll('.cubevis-snapshot')];
  const kids = [...n.querySelectorAll('.jp-OutputArea-child')];
  const sh = [...""" + DOC + r"""._all_models.values()].find(m => m.type.endsWith('Showable'));
  return {disabled: sh ? sh.disabled : null, message: sh ? sh.disabled_message : null,
          hidden_outputs: kids.filter(k => getComputedStyle(k).display === 'none').length,
          snapshots: s.map(e => ({shown: e.offsetParent !== null && getComputedStyle(e).display !== 'none',
                                  img: (e.querySelector('img') || {}).naturalWidth || 0,
                                  src: ((e.querySelector('img') || {}).src || '').length,
                                  caption: (e.innerText || '').slice(0, 90)}))} }"""
def comp(label):
    r = pg.evaluate(COMP); print("STEP", label, json.dumps(r)); return r

def saved_png():
    for o in json.load(open(NB))["cells"][0].get("outputs", []):
        if "application/vnd.cubevis.state+json" in o.get("data", {}):
            return o["data"].get("image/png")
    return None

def save():
    pg.evaluate("() => window.jupyterapp.commands.execute('docmanager:save')"); time.sleep(3)

def slider(v):
    return pg.evaluate("(v) => { for (const m of " + DOC + "._all_models.values()) if (m.type === 'Slider' && m.end > 0) { m.value = Math.min(m.end, v); return m.value } return null }", v)

run_cell(0, timeout=300000)
time.sleep(12)
print("STEP channel", slider(2)); time.sleep(6); save(); before = saved_png()
comp("running (want the picture hidden)")
print("STEP channel", slider(5))
time.sleep(0.3)                     # inside the 1.5 s: only Stop's picture can have it
pg.on("dialog", lambda d: d.accept())       # Stop's "Are you sure...?"
print("STEP stop:", pg.evaluate("""() => { const d = """ + DOC + """;
  for (const m of d._all_models.values()) if (m.name === 'stop' && m.js_event_callbacks['button_click']) {
    const v = Bokeh.index.find_one ? Bokeh.index.find_one(m) : null;
    if (v) { v.click(); return 'clicked' } return 'no view' } }"""))
time.sleep(8)
after_stop = comp("after Stop (want disabled, the GUI's output hidden, the picture shown)")
save(); after = saved_png()
print("STEP saved picture changed at Stop:", bool(before and after and before != after))
if after:
    open(out + "_stop.png", "wb").write(base64.b64decode(after))
pg.screenshot(path=out + "_after_stop.png", full_page=False)
print("STEP page errors:", [c.splitlines()[0] for c in console if "PAGEERROR" in c][:4])
print("STEP warnings:", [c.splitlines()[0][:160] for c in console if "[iclean]" in c][:6])
