# vispanel's companion (2026-12-05): the picture saved with the notebook is
# drawn by the kernel (the panel's PNG export).  Want: after the cell runs, a
# companion with a picture, hidden while the panel lives (cv-hide-<key>);
# after a zoom and the idle wait, a new picture; saved, it is in the file.
# Then cell_display_open.py on the saved notebook: only the picture shows.
# Notebook: ENTRY=vispanel make_notebook.py.
import json, urllib.request
run_cell(0, timeout=240000)
pg.wait_for_function("() => window.Bokeh && Bokeh.index && Bokeh.index.roots.some(r => r.model.type.endsWith('Showable'))", timeout=120000)
time.sleep(4)
SNAP = """() => { const s = document.querySelector('.cubevis-snapshot'); const img = s && s.querySelector('img');
  return {snapshot: !!s, picture: !!img, src: img ? img.src.length + ':' + img.src.slice(-24) : null,
          shown: s ? getComputedStyle(s).display : null,
          hideRule: [...document.querySelectorAll('style[id^="cv-hide-"]')].length,
          caption: s ? (s.innerText || '').slice(0, 90) : null} }"""
first = pg.evaluate(SNAP)
print("STEP after run:", first)
r = pg.evaluate("""() => new Promise(resolve => {
  const root = Bokeh.index.roots.find(r => r.model.type.endsWith('Showable'));
  let fig = null; (function walk(v) { if (!fig && v.model.type === 'Figure') fig = v.model; for (const c of (v.child_views || [])) walk(c); })(root);
  const xr = fig.x_range; const mid = (xr.start + xr.end) / 2, half = (xr.end - xr.start) / 4;
  xr.setv({start: mid - half, end: mid + half});
  setTimeout(() => resolve([xr.start, xr.end]), 500);
})""")
print("STEP zoomed to:", r)
time.sleep(9)
second = pg.evaluate(SNAP)
print("STEP after zoom + idle:", second, "picture changed:", second["src"] != first["src"])
pg.evaluate("() => window.jupyterapp.commands.execute('docmanager:save')"); time.sleep(3)
nb = json.load(urllib.request.urlopen("http://127.0.0.1:8899/api/contents/t.ipynb"))["content"]
for o in nb["cells"][0]["outputs"]:
    d = o.get("data", {})
    if "application/vnd.cubevis.state+json" in d:
        st = d["application/vnd.cubevis.state+json"]
        print("STEP saved companion:", {"app": st.get("app"), "png_chars": len(d.get("image/png", "")),
              "text": d.get("text/plain"), "saved": st.get("saved")})
errs = [c for c in console if "PAGEERROR" in c or c.startswith("error")]
print("STEP page errors:", len(errs), [e[:140] for e in errs[:5]])
