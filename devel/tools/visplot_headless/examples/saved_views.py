# Saved views (V, 2026-12-31), live: the View menu's Saved views entries;
# Save view... to a path and with the path blank; Open view... of a view on
# another MS (a new tab beside this one) and on this tab's MS (a new tab that
# replaces this one: this tab's data close and its page is parked).
#   cp -r $MS /tmp/vw_second.ms   (SECOND, a second MS)
#   ./live.sh examples/saved_views.py /tmp/sv ms=$MS layout=one kind=scatter scatter_x=CHANNEL
import json
import subprocess
URLF = os.path.join(HERE, "url.txt")
first_url = open(URLF).read().strip()
SECOND = os.environ.get("SECOND", "/tmp/vw_second.ms")
DIR = os.environ.get("VIEWDIR", "/tmp/vw_live")
os.makedirs(DIR, exist_ok=True)
for f in os.listdir(DIR):
    if f.endswith(".view.json"):
        os.remove(os.path.join(DIR, f))
MODELS = "[...Bokeh.documents[0]._all_models.values()]"


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)


def click(p, label):
    return p.evaluate("""(label) => { for (const m of Bokeh.documents[0]._all_models.values())
        if (m.label === label && m.js_event_callbacks) { for (const cb of (m.js_event_callbacks['button_click']||[])) cb.execute(m); return true; } return false; }""", label)


def go(p, key):
    """Press the Save / Open button of the *key* row (save_view, open_view)."""
    return p.evaluate("""(key) => { for (const m of Bokeh.documents[0]._all_models.values()) {
        const cbs = (m.js_event_callbacks || {})['button_click'] || [];
        for (const cb of cbs) if (cb.args && cb.args.key === key && cb.args.go_btn) { cb.execute(m); return true; } }
        return false; }""", key)


def set_input(p, placeholder_start, v):
    return p.evaluate("""([ph, v]) => { for (const m of Bokeh.documents[0]._all_models.values())
        if (typeof m.placeholder === 'string' && m.placeholder.startsWith(ph)) { m.value = v; return true; } return false; }""",
        [placeholder_start, v])


def reply(p, timeout=60):
    p.evaluate("() => { window.__cvViewReply = undefined; }")
    return None


def wait_reply(p, timeout=90):
    for _ in range(timeout * 10):
        r = p.evaluate("() => window.__cvViewReply")
        if r is not None:
            return r
        p.wait_for_timeout(100)
    return None


pg.wait_for_timeout(1500)
# 1. the View menu lists the two entries under Saved views
items = pg.evaluate("""() => { const m = (window.__cvViewMenuFor || {}); const k = Object.keys(m)[0];
    if (!k) return null; m[k].toggle(); const box = document.querySelector('.cv-view-menu');
    const t = box ? [...box.children].map(c => c.textContent) : null; m[k].close(); return t; }""")
i = items.index("Saved views") if items and "Saved views" in items else -1
check(i >= 0 and items[i + 1:i + 3] == ["Save view\u2026", "Open view\u2026"],
      f"the View menu's Saved views: {items[i:i + 3] if i >= 0 else items}")

# 2. Save view to a path (from the menu: it opens the View drawer and the row)
pg.evaluate("""() => { const m = window.__cvViewMenuFor; const k = Object.keys(m)[0];
    m[k].toggle(); const box = document.querySelector('.cv-view-menu');
    const it = [...box.children].find(c => c.textContent === 'Save view\u2026'); it.click(); }""")
pg.wait_for_timeout(600)
row_open = pg.evaluate(f"() => {MODELS}.some(m => m.title === 'Save to' && m.placeholder && m.placeholder.startsWith('blank') && true)")
drawer = pg.evaluate(f"() => {MODELS}.filter(m => m.tags && m.tags.includes('drawer')).map(m => m.text)[0]")
check(drawer == "View", f"Save view… from the menu opens the View drawer ({drawer!r})")
pv = os.path.join(DIR, "mine.view.json")
reply(pg); set_input(pg, "blank: named", pv); go(pg, "save_view")
r = wait_reply(pg)
check(r and r.get("status") == "ok" and os.path.exists(pv), f"Save view writes {pv}: {r and r.get('message')}")
view = json.load(open(pv))
check(view.get("format") == "cubevis-visplot-view" and view["args"].get("layout") == "one"
      and view["args"]["panels"][0].get("scatter_x") == "CHANNEL",
      f"the file holds the view (layout {view['args'].get('layout')}, "
      f"x {view['args']['panels'][0].get('scatter_x')})")
pg.screenshot(path=out + "_1_saved.png")

# 2b. the browser (Darrell, 2027-01-01): Save view... opens on the folder
# last used, the default name filled in, the views there listed (with a
# label); picking one fills the path and says it is replaced
def browser(p, key):
    return p.evaluate("""(key) => { const B = window.__cvViewBrowser || {}; const me = B[key];
        if (!me) return null;
        const m = [...Bokeh.documents[0]._all_models.values()].find(x => x.js_property_callbacks
            && (x.js_property_callbacks['change:value'] || []).some(cb => cb.args && cb.args.key === key)
            && Array.isArray(x.options));
        return {dir: me.dir, options: m ? m.options.map(o => o[1]) : null}; }""", key)


click(pg, "Save view\u2026"); pg.wait_for_timeout(1500)
bs = browser(pg, "save_view")
path_now = pg.evaluate(f"() => {MODELS}.find(m => typeof m.placeholder === 'string' && m.placeholder.startsWith('blank: named')).value")
check(bs and bs["dir"] == os.path.realpath(DIR) or (bs and bs["dir"] == DIR),
      f"Save view… opens on the folder last used ({bs and bs['dir']})")
check(path_now.startswith(DIR) and path_now.endswith(".view.json") and "mine" not in path_now,
      f"the default name filled in: {path_now}")
lab = [o for o in (bs["options"] if bs else []) if "mine.view.json" in o]
check(lab and "sim.ms" in lab[0] and "one" in lab[0], f"the saved view listed with a label: {lab}")
pg.evaluate("([key, v]) => window.__cvViewBrowser[key].pick(v)", ["save_view", "view|" + pv])
pg.wait_for_timeout(300)
path_now = pg.evaluate(f"() => {MODELS}.find(m => typeof m.placeholder === 'string' && m.placeholder.startsWith('blank: named')).value")
note = pg.evaluate(f"() => {MODELS}.filter(m => typeof m.text === 'string' && m.text.includes('Saving replaces')).length")
check(path_now == pv and note == 1, "picking a view fills the path and says it is replaced")
pg.screenshot(path=out + "_1b_browser.png")
# a name typed: checked against the list; .view.json added, in the folder shown
def typed(v):
    pg.evaluate(f"""(v) => {{ const m = {MODELS}.find(m => typeof m.placeholder === 'string'
        && m.placeholder.startsWith('blank: named')); m.value = v; m.value_input = v; }}""", v)
    pg.wait_for_timeout(300)
    return pg.evaluate(f"() => ({MODELS}.find(m => typeof m.text === 'string' && /Saving replaces|Saves as/.test(m.text)) || {{}}).text || ''")
check("Saving replaces mine.view.json" in typed("mine"), "typing a listed view's name says it is replaced")
check("Saves as step-2.view.json" in typed("step-2"), "typing a bare name says the name it saves as")
reply(pg); go(pg, "save_view")
r = wait_reply(pg)
st2 = os.path.join(DIR, "step-2.view.json")
check(r and r.get("path") == st2 and os.path.exists(st2), f"a bare name: in the folder shown, with .view.json ({r and r.get('path')})")
if os.path.exists(st2):
    os.remove(st2)
# Light / Dark under Time labels, above Save my defaults... (2027-01-02)
ys = pg.evaluate("""() => { const y = (re) => { const walk = (root) => {
            for (const e of root.querySelectorAll('*')) {
                if (e.tagName === 'BUTTON' && re.test(e.textContent.trim())) return e.getBoundingClientRect().top;
                if (e.shadowRoot) { const t = walk(e.shadowRoot); if (t !== null) return t; } }
            return null; };
        return walk(document); };
    return [y(/^(\u2600 Light|\ud83c\udf19 Dark)$/), y(/^Save my defaults/), y(/^Save view/)]; }""")
check(ys[0] is not None and ys[1] is not None and ys[0] < ys[1] < ys[2], f"Light/Dark above Save my defaults… and Save view… ({ys})")
click(pg, "Save view\u2026"); pg.wait_for_timeout(300)        # closes the row

# 3. blank: the default name in the folder the browser shows
click(pg, "Save view\u2026"); pg.wait_for_timeout(300)
reply(pg); set_input(pg, "blank: named", ""); go(pg, "save_view")
r = wait_reply(pg)
check(r and r.get("status") == "ok" and r.get("path", "").startswith(DIR)
      and r["path"].endswith(".view.json") and os.path.exists(r["path"]),
      f"a blank path: the default name in the folder shown: {r and r.get('path')}")
if r and r.get("path") and os.path.exists(r["path"]):
    os.remove(r["path"])

# 4. a view on another MS: a new tab beside this one
other = dict(view)
other["args"] = dict(view["args"], ms=SECOND)
other["args"]["panels"] = [dict(view["args"]["panels"][0], scatter_y="AMPLITUDE")] + view["args"]["panels"][1:]
po = os.path.join(DIR, "other.view.json")
json.dump(other, open(po, "w"))
click(pg, "Open view\u2026"); pg.wait_for_timeout(1500)
bo = browser(pg, "open_view")
check(bo and any("other.view.json" in o for o in bo["options"])
      and any("mine.view.json" in o for o in bo["options"]),
      f"Open view… lists the saved views: {bo and bo['options']}")
pg.evaluate("([key, v]) => window.__cvViewBrowser[key].pick(v)", ["open_view", "view|" + po])
pg.wait_for_timeout(300)
filled = pg.evaluate(f"() => {MODELS}.find(m => typeof m.placeholder === 'string' && m.placeholder.startsWith('path of a .view')).value")
check(filled == po, f"picking a view fills the path ({filled})")
pg.screenshot(path=out + "_2a_open_browser.png")
reply(pg); go(pg, "open_view")
r = wait_reply(pg, 120)
check(r and r.get("status") == "ok" and not r.get("retired"),
      f"another MS opens beside this tab: {r and r.get('message')}")
second_url = open(URLF).read().strip()
check(second_url != first_url, "a new tab's page")
pg2 = b.new_page(viewport={"width": 1700, "height": 1100})
pg2.goto(second_url); pg2.wait_for_timeout(8000)
st = pg2.evaluate(f"() => {MODELS}.filter(m => typeof m.text === 'string' && m.text.includes('Layout:')).map(m => m.text)[0] || ''")
titles = pg2.evaluate(f"() => {MODELS}.filter(m => m.type === 'Title' || (m.text && typeof m.text === 'string' && m.text.includes('Amplitude'))).map(m => String(m.text).slice(0, 80))")
check("vw_second" in st and "One" in st, f"its page: {st[:90]!r}")
check(any("Amplitude" in t for t in titles), "its panel draws the view's Y axis (Amplitude)")
pg2.screenshot(path=out + "_2_other.png")
pg2.close(); pg.wait_for_timeout(4000)

# 5. the view on this tab's MS: a new tab that replaces this one
click(pg, "Open view\u2026"); pg.wait_for_timeout(300)
reply(pg); set_input(pg, "path of a .view", pv); go(pg, "open_view")
r = wait_reply(pg, 120)
check(r and r.get("status") == "ok" and r.get("retired"),
      f"this tab's MS: a tab that replaces this one: {r and r.get('message')}")
pg.wait_for_timeout(3000)
third_url = open(URLF).read().strip()
pg3 = b.new_page(viewport={"width": 1700, "height": 1100})
pg3.goto(third_url); pg3.wait_for_timeout(8000)
st3 = pg3.evaluate(f"() => {MODELS}.filter(m => typeof m.text === 'string' && m.text.includes('Layout:')).map(m => m.text)[0] || ''")
check("One" in st3, f"the replacing tab: {st3[:90]!r}")
pg3.screenshot(path=out + "_3_replaced.png")
pg.screenshot(path=out + "_3_old_tab.png")
pg3.close(); pg.close(); time.sleep(6)
alive = subprocess.run(["pgrep", "-f", "serve.py"], capture_output=True, text=True).stdout.strip()
print("server after the tabs closed:", "running" if alive else "ENDED")
