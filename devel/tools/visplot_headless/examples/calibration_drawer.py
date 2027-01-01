# The Calibration drawer (A1b, 2026-12-29), live: choosing the on-the-fly
# column with no tables opens the drawer; Add (path and Enter / button),
# the browser, a row's controls (real clicks on the HTML in the Div), Plot
# applying the draft, the drawer's status after Plot, Save / Load, the
# text view, and the scratch line.
#
#   CAL=<folder with sim.ms, sim.K, sim.B, sim.G> \
#   ./live.sh examples/calibration_drawer.py /tmp/cal ms=$CAL/sim.ms
CAL = os.environ["CAL"]
MODELS = "[...Bokeh.documents[0]._all_models.values()]"


def js(code, arg=None):
    return pg.evaluate(code, arg)


def reply(n_before, timeout=60):
    """Wait for a drawer reply after *n_before* replies."""
    for _ in range(timeout * 10):
        n = js("() => window.__cvCalN || 0")
        if n > n_before:
            return js("() => window.__cvCalReply")
        pg.wait_for_timeout(100)
    raise RuntimeError("no reply from the Calibration drawer")


def op(msg):
    n = js("() => window.__cvCalN || 0")
    js("(m) => { const me = Object.values(window.__cvCalFor)[0]; me.op(m); }", msg)
    return reply(n)


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)


pg.wait_for_timeout(2000)
# count the replies (wrap apply)
js("""() => { const me = Object.values(window.__cvCalFor)[0];
  const ap = me.apply; me.apply = function (r) { window.__cvCalN = (window.__cvCalN || 0) + 1; ap(r); }; }""")

# 1. the column with nothing to apply opens the drawer
js(f"""() => {{ const s = {MODELS}.find(m => m.title === 'Data column');
  s.value = 'CORRECTED (ON THE FLY)'; }}""")
pg.wait_for_timeout(500)
title = js(f"""() => {MODELS}.filter(m => m.tags && m.tags.includes('drawer')).map(m => m.text)[0]""")
check(title == "Calibration", f"the column opens the Calibration drawer ({title!r})")
pg.screenshot(path=out + "_1_empty.png")

# 2. Add: the path and the button; the browser lists the folder
n = js("() => window.__cvCalN || 0")
js(f"""(p) => {{ const t = {MODELS}.find(m => m.placeholder === "a calibration table's path");
  t.value = p; const b = {MODELS}.find(m => m.label === 'Add');
  for (const cb of b.js_event_callbacks['button_click']) cb.execute(b); }}""", CAL + "/sim.G")
r = reply(n)
check(r.get("count") == 1 and "Added sim.G" in (r.get("message") or ""), f"Add: {r.get('message')}")
n = js("() => window.__cvCalN || 0")
js(f"""(p) => {{ const t = {MODELS}.find(m => m.placeholder === "a calibration table's path");
  t.value = p; const b = {MODELS}.find(m => m.label === 'Browse\u2026');
  for (const cb of b.js_event_callbacks['button_click']) cb.execute(b); }}""", CAL)
r = reply(n)
opts = js(f"""() => {MODELS}.filter(m => Array.isArray(m.options) && m.options.some(
    o => Array.isArray(o) && String(o[0]).startsWith('caltable|'))).map(m => m.options)[0] || []""")
check(any("sim.K" in o[1] for o in opts), f"the browser lists the tables ({len(opts)} entries)")
for t in ("sim.B", "sim.K"):
    op({"op": "add", "path": f"{CAL}/{t}"})

# 3. a row's own controls: real clicks on the HTML in the Div
LIST_ROOT = ("const d = Bokeh.index.find_one_by_id(" + MODELS + ".find(m => m.text && "
             "String(m.text).includes(\"class='cv-cal'\")).id); const root = d.shadow_el || d.el;")


def row_button(i, label):
    return js("([i, label]) => { " + LIST_ROOT + """
      const rows = root.querySelectorAll('.row');
      const b = [...rows[i].querySelectorAll('button')].find(x => x.textContent === label);
      if (!b) return false;
      b.click(); return true; }""", [i, label])


n = js("() => window.__cvCalN || 0")
check(row_button(2, "\u25b2"), "the ▲ of the third row is there")
r = reply(n)
n = js("() => window.__cvCalN || 0")
row_button(1, "\u25b2")
r = reply(n)
names = [ln.split("/")[-1].split("'")[0] for ln in (r.get("text") or "").splitlines()]
check(names == ["sim.K", "sim.G", "sim.B"], f"two clicks on ▲ move sim.K first: {names}")
op({"op": "move", "i": 2, "step": -1})
r = op({"op": "status"})
names = [ln.split("/")[-1].split("'")[0] for ln in (r.get("text") or "").splitlines()]
check(names == ["sim.K", "sim.B", "sim.G"], f"order after the moves: {names}")
check("Changed" in (r.get("status") or ""), "the status says the draft is not applied yet")
pg.screenshot(path=out + "_2_list.png")
# nothing of a row runs past the drawer (2026-12-31: long names and the
# four-column settings did, in the 260 px drawer)
past = js("() => { " + LIST_ROOT + """
  const edge = d.el.getBoundingClientRect().right;
  return [...root.querySelectorAll('.row *')].filter(
      e => e.getBoundingClientRect().right > edge + 0.5).length; }""")
check(past == 0, f"every row fits the drawer ({past} element(s) past its edge)")

# a select in a row (time interpolation of the first table)
n = js("() => window.__cvCalN || 0")
js("() => { " + LIST_ROOT + """
  const s = root.querySelector('.row select');
  s.value = 'nearest'; s.dispatchEvent(new Event('change')); }""")
r = reply(n)
check("tinterp='nearest'" in (r.get("text") or ""), "a row's select sets tinterp")
op({"op": "set", "i": 0, "key": "tinterp", "value": ""})

# 4. Plot applies the draft
js(f"""() => {{ const b = {MODELS}.find(m => m.label && m.label.startsWith('Plot'));
  for (const cb of b.js_event_callbacks['button_click']) cb.execute(b); }}""")
for _ in range(600):
    st = js("() => window.__cvCalReply && window.__cvCalReply.status")
    if st and "applied to" in st:
        break
    pg.wait_for_timeout(200)
r = js("() => window.__cvCalReply")
check("3 tables applied" in (r.get("status") or ""), f"after Plot: {r.get('status')}")
check("calibrated" in ((r.get("scratch") or {}).get("text") or ""), "the scratch line names the copy")
notes = js(f"""() => {MODELS}.filter(m => m.text && typeof m.text === 'string' && /^\u26a0/.test(m.text)).map(m => m.text)""")
check(not notes, f"no warning after Plot {notes[:1]}")
pg.wait_for_timeout(1500)
pg.screenshot(path=out + "_3_plotted.png")

# 5. Save, clear, Load; the text view
r = op({"op": "save", "path": out + ".callib"})
check(r.get("ok") is not False, f"Save: {r.get('message')}")
op({"op": "clear"})
r = op({"op": "load", "path": out + ".callib"})
check(r.get("count") == 3 and "Changed" not in (r.get("status") or ""),
      "Load gives back what is applied (nothing pending)")
r = op({"op": "text", "text": "caltable='%s/sim.G'\n" % CAL})
check(r.get("count") == 1, "Edit as text: one line, one table")
r = op({"op": "revert"})
check(r.get("count") == 3, "Revert: back to what is applied")
r = op({"op": "scratch", "limit_gb": 1.5})
check((r.get("scratch") or {}).get("limit_gb") == 1.5, "the size limit changes")
pg.screenshot(path=out + "_4_end.png")
