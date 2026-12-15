# Open MS... (issue #49): a bad path, the MS already open, then a second MS
# from the sidebar; its tab loaded and plotted; the first tab closed while the
# second works; the server ending with the last tab.
#   ./live.sh examples/open_ms.py /tmp/om ms=/tmp/ci.ms            (SECOND=<another MS>)
#   ./live.sh examples/open_ms.py /tmp/om vis=/tmp/ci.ms kernel_name=python3
# (cp -r /tmp/ci.ms /tmp/ci2.ms for the default SECOND)
import subprocess
URLF = os.path.join(HERE, "url.txt")
first_url = open(URLF).read().strip()
pg.screenshot(path=out + "_a0.png")
def click_label(label):
    pg.evaluate("""(label) => { for (const m of Bokeh.documents[0]._all_models.values())
        if (m.label === label && m.js_event_callbacks) { for (const cb of (m.js_event_callbacks['button_click']||[])) cb.execute(m); return true; } return false; }""", label)
def notify():
    return pg.evaluate("""() => { const o=[]; for (const m of Bokeh.documents[0]._all_models.values())
        if (m.text && typeof m.text === 'string' && /^(✓|⚠|Opening)/.test(m.text)) o.push(m.text.slice(0,200)); return o; }""")
def set_path(v):
    pg.evaluate("""(v) => { for (const m of Bokeh.documents[0]._all_models.values())
        if (m.title === 'Open in a new tab') m.value = v; }""", v)
def list_state():
    return pg.evaluate("""() => { let o = null, d = null; for (const m of Bokeh.documents[0]._all_models.values()) {
        if (m.options && Array.isArray(m.value) && m.size) o = m.options.map(x => x[1]);
        if (typeof m.text === 'string' && m.text.startsWith('<b>/')) d = m.text; }
        return {dir: d, options: o}; }""")
def pick(prefix):
    pg.evaluate("""(prefix) => { for (const m of Bokeh.documents[0]._all_models.values())
        if (m.options && Array.isArray(m.value) && m.size) { const o = m.options.find(x => x[0].startsWith(prefix));
            if (o) m.value = [o[0]]; } }""", prefix)
def path_value():
    return pg.evaluate("""() => { for (const m of Bokeh.documents[0]._all_models.values())
        if (m.title === 'Open in a new tab') return m.value; }""")
# 1. button opens the row, and the browser lists the data's folder
click_label("Open MS\u2026"); pg.wait_for_timeout(2500)
st = list_state(); print("BROWSER START:", st["dir"], (st["options"] or [])[:6])
pg.screenshot(path=out + "_a1_row.png")
# a folder: listed; an MS in it: fills the path; typing a folder and Open
# lists it instead (BROWSE: a folder holding an MSv2 and a sub-folder "sub")
BROWSE = os.environ.get("BROWSE", "/tmp/browse")
if os.path.isdir(BROWSE):
    pick("dir|" + BROWSE); pg.wait_for_timeout(2500)
    st = list_state(); print("BROWSER IN FOLDER:", st["dir"], st["options"])
    pick("msv2|"); pg.wait_for_timeout(500); print("PATH FILLED:", path_value())
    pg.screenshot(path=out + "_a1b_browse.png")
    set_path(BROWSE + "/sub"); click_label("Open"); pg.wait_for_timeout(2500)
    print("OPEN ON A FOLDER:", list_state()["dir"], notify())
# 2. a bad path
set_path("/tmp/no_such.ms"); click_label("Open"); pg.wait_for_timeout(6000)
print("BAD PATH:", notify())
# 3. the MS already open
set_path("/tmp/ci.ms/"); click_label("Open"); pg.wait_for_timeout(2000)
print("SAME MS:", notify())
# 4. the second MS
set_path(os.environ.get("SECOND", "/tmp/ci2.ms")); click_label("Open")
for i in range(60):
    pg.wait_for_timeout(1000)
    n = notify()
    if any(t.startswith("✓") or t.startswith("⚠") for t in n): break
print("SECOND:", notify())
pg.screenshot(path=out + "_a2_after.png")
second_url = open(URLF).read().strip()
print("NEW URL:", second_url != first_url)
pg2 = b.new_page(viewport={"width": 1700, "height": 1100})
pg2.on("console", lambda m: msgs.append("B " + m.type + ": " + m.text[:300]))
pg2.goto(second_url); pg2.wait_for_timeout(8000)
pg2.screenshot(path=out + "_b0.png")
print("B title:", pg2.title())
# A still answers: press Plot in A
click_label("Plot ▶"); pg.wait_for_timeout(3000)
pg.screenshot(path=out + "_a3_plot.png")
# close A's tab: the server must keep serving B
pg.close(); pg2.wait_for_timeout(3000)
alive = subprocess.run(["pgrep", "-f", "serve.py"], capture_output=True, text=True).stdout.strip()
print("server after A closed:", "running" if alive else "ENDED")
click_label2 = lambda label: pg2.evaluate("""(label) => { for (const m of Bokeh.documents[0]._all_models.values())
        if (m.label === label && m.js_event_callbacks) { for (const cb of (m.js_event_callbacks['button_click']||[])) cb.execute(m); return true; } return false; }""", label)
click_label2("Plot ▶"); pg2.wait_for_timeout(3000)
pg2.screenshot(path=out + "_b1_plot_after_a_closed.png")
pg2.close(); time.sleep(6)
alive = subprocess.run(["pgrep", "-f", "serve.py"], capture_output=True, text=True).stdout.strip()
print("server after B closed:", "running" if alive else "ENDED")
