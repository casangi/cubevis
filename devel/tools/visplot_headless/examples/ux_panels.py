# The panel and drawer touches of 2026-12-30, live (on sim.ms, raster and
# scatter side by side):
#   * the ⚙ under each panel opens and closes its settings column;
#   * colour bars are folded to one line; opened, they stay open after Plot;
#   * the Baseline table lists only the ticked antenna's baselines (Show all
#     lists every one again);
#   * the View drawer marks the view last chosen.
#
#   ./live.sh examples/ux_panels.py /tmp/ux ms=$CALTABLES/sim/sim.ms
MODELS = "[...Bokeh.documents[0]._all_models.values()]"


def js(code, arg=None):
    return pg.evaluate(code, arg) if arg is not None else pg.evaluate(code)


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)


def plot():
    js(f"""() => {{ const b = {MODELS}.find(m => m.label && String(m.label).startsWith('Plot ')
        && m.js_event_callbacks && m.js_event_callbacks['button_click']);
      for (const cb of b.js_event_callbacks['button_click']) cb.execute(b); }}""")
    pg.wait_for_timeout(6000)


pg.wait_for_timeout(5000)

# 1. the ⚙ under the panels
n_btn = js(f"() => {MODELS}.filter(m => m.label === '\\u2699' && m.visible).length")
check(n_btn >= 2, f"a visible ⚙ under each panel ({n_btn})")
open0 = js(f"() => {MODELS}.filter(m => (m.css_classes || []).includes('cv-gear') && m.visible).length")
js(f"""() => {{ const b = {MODELS}.find(m => m.label === '\\u2699' && m.visible);
  for (const cb of b.js_event_callbacks['button_click']) cb.execute(b); }}""")
pg.wait_for_timeout(500)
open1 = js(f"() => {MODELS}.filter(m => (m.css_classes || []).includes('cv-gear') && m.visible).length")
check(open1 == open0 + 1, f"the ⚙ opens a settings column ({open0} -> {open1})")
js(f"""() => {{ const b = {MODELS}.find(m => m.label === '\\u2699' && m.visible);
  for (const cb of b.js_event_callbacks['button_click']) cb.execute(b); }}""")
pg.wait_for_timeout(500)
open2 = js(f"() => {MODELS}.filter(m => (m.css_classes || []).includes('cv-gear') && m.visible).length")
check(open2 == open0, "and closes it")
pg.screenshot(path=out + "_1_gear.png")

# 2. folded colour bars
def cb_state():
    return js(f"""() => {{
      const out = [];
      for (const m of {MODELS}) {{
        if (typeof m.text !== 'string' || !m.text.includes("class='cv-cb'")) continue;
        for (const v of Bokeh.index.find_all_by_id(m.id)) {{
          const d = (v.shadow_el || v.el).querySelector('details.cv-cb');
          if (d) out.push({{id: m.id, open: d.open, h: (v.el.getBoundingClientRect().height)}});
        }}
      }}
      return out; }}""")
st = cb_state()
check(bool(st) and all(not s["open"] for s in st), f"colour bars folded ({len(st)} views)")
check(all(s["h"] < 50 for s in st if s["h"] > 0), "folded is one line high: "
      + ", ".join(str(round(s["h"])) for s in st if s["h"] > 0))
first = st[0]["id"] if st else None
if first:
    js("""(id) => { for (const v of Bokeh.index.find_all_by_id(id)) {
        const d = (v.shadow_el || v.el).querySelector('details.cv-cb');
        if (d && v.el.getBoundingClientRect().height > 0) { d.querySelector('summary').click(); break; } } }""", first)
    pg.wait_for_timeout(500)
    check(js("(id) => !!(window.__cvCbOpen || {})[id]", first), "opening it is remembered")
    pg.screenshot(path=out + "_2_colorbar_open.png")
    plot()
    st2 = [s for s in cb_state() if s["id"] == first]
    check(bool(st2) and all(s["open"] for s in st2), "still open after Plot (every view)")
    # a new text (as a Plot with another scale sends) redraws it: open again
    js(f"""(id) => {{ const m = {MODELS}.find(x => x.id === id);
        m.text = m.text.replace('</summary>', ' </summary>'); }}""", first)
    pg.wait_for_timeout(1000)
    st3 = [s for s in cb_state() if s["id"] == first]
    check(bool(st3) and all(s["open"] for s in st3), "and after a new text")

# 3. the Baseline table follows the antenna ticks
info = js(f"""() => {{
  const ant = {MODELS}.find(m => m.data && m.data.name && !m.data.ant1 && Array.from(m.data.name).includes('W04'));
  const bl  = {MODELS}.find(m => m.data && m.data.ant1);
  const flt = {MODELS}.find(m => m.type === 'IndexFilter' || (m.indices !== undefined && m.constructor.name === 'IndexFilter'));
  const i = ant.data.name.indexOf('W04');
  ant.selected.indices = [i];
  return 0; }}""")
pg.wait_for_timeout(500)   # Bokeh runs the callbacks after the change returns
info = js(f"""() => {{
  const bl  = {MODELS}.find(m => m.data && m.data.ant1);
  const flt = {MODELS}.find(m => m.constructor.name === 'IndexFilter');
  const n = bl.data.name.length, k = flt.indices.length;
  const allw = flt.indices.every(j => bl.data.ant1[j] === 'W04' || bl.data.ant2[j] === 'W04');
  const note = {MODELS}.find(m => typeof m.text === 'string' && m.text.includes(' of ' + n + ' baselines'));
  return {{n, k, allw, note: note ? note.text : ''}}; }}""")
check(info["k"] == 9 and info["allw"], f"W04 ticked: {info['k']} of {info['n']} baselines listed, all with W04")
check("with W04" in info["note"], f"the note says so: {info['note'][:70]}")
js(f"() => {{ {MODELS}.find(m => m.label === 'Show all baselines').active = true; }}")
pg.wait_for_timeout(500)
k_all = js(f"() => {MODELS}.find(m => m.constructor.name === 'IndexFilter').indices.length")
js(f"() => {{ {MODELS}.find(m => m.label === 'Show all baselines').active = false; }}")
pg.wait_for_timeout(300)
check(k_all == info["n"], f"Show all lists every baseline ({k_all})")
pg.screenshot(path=out + "_3_baselines.png")
js(f"""() => {{ const ant = {MODELS}.find(m => m.data && m.data.name && !m.data.ant1 && Array.from(m.data.name).includes('W04'));
  ant.selected.indices = []; }}""")

# 4. the View drawer marks the view chosen
js(f"""() => {{ const b = {MODELS}.find(m => m.label === 'Time series' && m.js_event_callbacks
    && m.js_event_callbacks['button_click']);
  for (const cb of b.js_event_callbacks['button_click']) cb.execute(b); }}""")
pg.wait_for_timeout(6000)
types = js(f"""() => {MODELS}.filter(m => ['Time series', 'Spectrum'].includes(m.label))
    .map(m => [m.label, m.button_type])""")
check(["Time series", "primary"] in types and ["Spectrum", "default"] in types,
      f"Time series marked, Spectrum not: {types}")
pg.screenshot(path=out + "_4_view.png")
