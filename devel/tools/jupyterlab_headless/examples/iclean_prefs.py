# iclean's preferences (2026-12-06): the "iclean" group of the preference
# file -- image colormap and channel vs mask statistics.  ENTRY=iclean with
# ICKW adding prefs=PREFS (a file this script writes first, so run
# make_notebook.py after setting PREFS): the GUI starts with Viridis and Mask
# Statistics; then "Save my defaults..." (Colormap tab) to another file
# writes the iclean group.
PREFS = os.environ.get("PREFS", "/tmp/iclean_prefs_test.json")
SAVED = PREFS + ".saved.json"
for f in (SAVED,):
    if os.path.exists(f): os.remove(f)
DOC = "Bokeh.documents[Bokeh.documents.length - 1]"
ALL = "[..." + DOC + "._all_models.values()]"
run_cell(0, timeout=300000); time.sleep(12)
print("STEP started with:", json.dumps(pg.evaluate("""() => { const all = """ + ALL + """;
  const pal = all.find(m => m.type === 'Dropdown' && (m.menu || []).includes('Viridis'));
  const st = all.find(m => m.type === 'Dropdown' && (m.menu || []).includes('Mask Statistics'));
  const img = all.find(m => m.type === 'GlyphRenderer' && m.glyph && m.glyph.type === 'Image');
  return {palette: pal && pal.label, statistics: st && st.label,
          mapper0: img ? img.glyph.color_mapper.palette[0] : null} }""")))
# the GUI itself (the log output above it hidden): the image in Viridis
pg.evaluate("""() => { const c = window.jupyterapp.shell.currentWidget.content.widgets[0];
  for (const k of c.outputArea.node.querySelectorAll('.jp-OutputArea-child'))
    if (!k.querySelector('.bk-root, [class*=bk-]')) k.style.display = 'none';
  c.inputArea && (c.inputArea.node.style.display = 'none') }""")
time.sleep(1); pg.screenshot(path=out + "_gui.png")
# the Colormap tab, with Save my defaults... open
pg.evaluate("() => { for (const m of " + ALL + ") if (m.type === 'Tabs' && m.tabs.some(t => t.title === 'Colormap')) m.active = m.tabs.findIndex(t => t.title === 'Colormap') }")
time.sleep(1)
pg.evaluate("""() => { const b = """ + ALL + """.find(m => m.type === 'Button' && m.label === 'Save my defaults\u2026');
  const v = Bokeh.index.find_one(b); if (v) v.click() }""")
time.sleep(1); pg.screenshot(path=out + "_colormap_tab.png")
# the Statistics tab: the same Save my defaults... (shared models), already open
pg.evaluate("() => { for (const m of " + ALL + ") if (m.type === 'Tabs' && m.tabs.some(t => t.title === 'Statistics')) m.active = m.tabs.findIndex(t => t.title === 'Statistics') }")
time.sleep(1); pg.screenshot(path=out + "_statistics_tab.png")
print("STEP Save my defaults... buttons (models, views shown):", pg.evaluate("""() => {
  const bs = """ + ALL + """.filter(m => m.type === 'Button' && m.label === 'Save my defaults\u2026');
  let shown = 0;
  (function walk(v) { if (!v) return; if (bs.includes(v.model) && v.el && v.el.offsetParent !== null) shown++;
                      for (const c of (v.child_views || [])) walk(c) })(Bokeh.index.roots.find(r => r.model.type.endsWith('Showable')));
  return [bs.length, shown] }"""))
# Save my defaults... to another file
pg.evaluate("(p) => { const all = " + ALL + "; for (const m of all) if (m.type === 'TextInput' && m.title === 'Save to') m.value = p }", SAVED)
clicked = pg.evaluate("""() => { const all = """ + ALL + """;
  const b = all.find(m => m.type === 'Button' && m.label === 'Save');
  const v = b && Bokeh.index.find_one ? Bokeh.index.find_one(b) : null;
  if (v) { v.click(); return 'clicked' } return v === null ? 'no view (tab not shown)' : 'no button' }""")
if clicked != 'clicked':                 # the Colormap tab is not shown: run its callback
    clicked = pg.evaluate("""() => { const all = """ + ALL + """;
      const b = all.find(m => m.type === 'Button' && m.label === 'Save');
      for (const cb of b.js_event_callbacks['button_click']) cb.execute(b, {origin: b}); return 'executed' }""")
time.sleep(3)
print("STEP save:", clicked, json.dumps(pg.evaluate("""() => { const all = """ + ALL + """;
  return all.filter(m => m.type === 'Div' && /Saved|Not saved/.test(m.text || '')).map(m => m.text) }""")))
print("STEP saved file:", open(SAVED).read() if os.path.exists(SAVED) else None)
print("STEP page errors:", [c.splitlines()[0] for c in console if "PAGEERROR" in c][:4])
