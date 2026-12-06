# vispanel's gear (step 4, 2026-12-05): open it, Apply a new raster quantity,
# a raster axes conflict (refused in the page, nothing sent), switch to
# Scatter and Apply, then Save my defaults (the panel group only).  Each step
# reports whether the kernel answered, what the status line says, which kind
# is shown, and whether the companion's picture followed.
# Notebook: ENTRY=vispanel make_notebook.py.
import json, os
run_cell(0, timeout=240000)
pg.wait_for_function("() => window.Bokeh && Bokeh.index && Bokeh.index.roots.some(r => r.model.type.endsWith('Showable'))", timeout=120000)
time.sleep(5)

pg.evaluate("""() => {
  window.__imgN = 0; window.__ptN = 0;
  for (const d of Bokeh.documents) for (const m of d._all_models.values()) {
    if (m.data && m.data.image) m.change.connect(() => window.__imgN++);
    else if (m.data && m.type === 'ColumnDataSource') m.change.connect(() => window.__ptN++);
  }
}""")

ALL = "[...Bokeh.documents[0]._all_models.values()]"

def setsel(title, v):
    return pg.evaluate("([t, v]) => { let n = 0; for (const m of " + ALL + ") if (m.title === t && m.options) { m.value = v; n++; } return n; }", [title, v])

def press(label):
    return pg.evaluate("(l) => { for (const m of " + ALL + ") if (m.label === l && m.js_event_callbacks['button_click']) { for (const cb of m.js_event_callbacks['button_click']) cb.execute(m); return true } return false }", label)

def state():
    return pg.evaluate("""() => {
      const all = """ + ALL + """;
      const st = all.find(m => m.type === 'Div' && (m.css_classes || []).length === 0 && m.height === 22) || null;
      const figs = all.filter(m => m.type === 'Figure');
      const gear = all.find(m => m.type === 'Column' && m.width === 330);
      const sw = all.find(m => m.type === 'RadioButtonGroup' && (m.labels || []).join() === 'Raster,Scatter');
      const snap = document.querySelector('.cubevis-snapshot img');
      return {busy: window.__cvBusyN || 0, images: window.__imgN, points: window.__ptN,
              gear_open: gear ? gear.visible : null, switch: sw ? sw.active : null,
              figs: figs.map(f => (f.title && f.title.text || '').slice(0, 50) + (f.visible ? '' : ' [hidden]')),
              layouts_visible: all.filter(m => m.type === 'Column' && m.children && m.children.some(c => c.type === 'Figure')).map(c => c.visible),
              status: st ? String(st.text).replace(/<[^>]+>/g, '').slice(0, 140) : null,
              snap: snap ? snap.src.length + ':' + snap.src.slice(-16) : null}
    }""")

def settle(what, timeout=40):
    t0 = time.time(); time.sleep(1)
    while time.time() - t0 < timeout and pg.evaluate("() => (window.__cvBusyN || 0)") != 0:
        time.sleep(0.5)
    s = state(); print(f"STEP {what} ({time.time() - t0:.1f} s):", s); return s

s0 = state(); print("STEP start:", s0)
# 2026-12-06: the gear is a toolbar tool -- click the visible one in the page
# The toolbar shows while the pointer is over the plot (autohide): hover the
# shown figure, then click the tool where it is, as a person would.
loc = pg.locator('[title^="Configure this panel"]')   # pierces shadow roots
how = "not found"
for i in range(loc.count()):
    bb = loc.nth(i).bounding_box()
    if bb and bb["width"] > 0:
        pg.mouse.move(bb["x"] - 300, bb["y"]); time.sleep(0.5)      # over the plot
        pg.mouse.click(bb["x"] + bb["width"] / 2, bb["y"] + bb["height"] / 2)
        how = f"toolbar click at {int(bb['x'])},{int(bb['y'])}"
        break
time.sleep(0.5)
print("STEP gear opened:", how, state()["gear_open"])
pg.screenshot(path=out + "_gear.png")

# Apply orange while unapplied: what Apply would send vs what it last sent
SW = ALL + ".find(m => m.type === 'RadioButtonGroup' && (m.labels || []).join() === 'Raster,Scatter')"
def apply_type():
    return pg.evaluate("() => " + ALL + ".find(m => m.label === 'Apply').button_type")
def kind(n):
    pg.evaluate("(n) => { " + SW + ".active = n }", n)
def setnth(title, i, v):          # the i-th widget titled so (0 raster, 1 scatter)
    return pg.evaluate("([t, i, v]) => { const ms = " + ALL + ".filter(m => m.title === t && m.options);"
                       " const o = ms[i].options.map(x => Array.isArray(x) ? x[0] : x);"
                       " ms[i].value = (v === null) ? o.find(x => x !== ms[i].value) : v; return ms.length }", [title, i, v])
print("STEP pending at load:", apply_type())
kind(1); print("STEP pending switch to other kind:", apply_type())
setnth("Time gaps", 1, None); print("STEP pending change other kind's gaps:", apply_type())
kind(0); print("STEP pending switch back:", apply_type())
print("STEP set quantity:", setsel("Raster quantity", "PHASE"), apply_type())
pg.screenshot(path=out + "_pending.png")
press("Apply"); s1 = settle("apply PHASE")
print("STEP pending after apply:", apply_type())
setsel("Raster quantity", "AMPLITUDE"); print("STEP pending changed back to amplitude:", apply_type())
setsel("Raster quantity", "PHASE"); print("STEP pending undo to applied:", apply_type())
print("STEP image changed:", s1["images"] > s0["images"])
time.sleep(9); s1b = state(); print("STEP companion followed:", s1b["snap"] != s0["snap"])

y = pg.evaluate("() => " + ALL + ".find(m => m.title === 'Raster Y axis').value")
setsel("Raster X axis", y); press("Apply"); s2 = settle("apply conflicting axes", timeout=5)
print("STEP conflict refused (no new image):", s2["images"] == s1b["images"])
setsel("Raster X axis", "CHANNEL" if y != "CHANNEL" else "TIME")

pg.evaluate("() => { " + ALL + ".find(m => m.type === 'RadioButtonGroup' && (m.labels || []).join() === 'Raster,Scatter').active = 1 }")
press("Apply"); s3 = settle("apply Scatter")
time.sleep(9); s3b = state(); print("STEP companion followed scatter:", s3b["snap"] != s1b["snap"])

path = out + "_prefs.json"
if os.path.exists(path): os.remove(path)
print("STEP set time gaps closed:", setsel("Time gaps", "closed"))
press("Save my defaults…"); time.sleep(0.3)
pg.evaluate("(p) => { " + ALL + ".find(m => m.type === 'TextInput' && m.title === 'Save to').value = p }", path)
press("Save"); time.sleep(3)
print("STEP save status:", state()["status"])
print("STEP saved file:", open(path).read() if os.path.exists(path) else None)

errs = [c for c in console if "PAGEERROR" in c or c.startswith("error")]
print("STEP page errors:", len(errs), [e[:160] for e in errs[:5]])
