# A2 (2026-12-29), live: a table applied here is written "in calplot" (the
# flags changed on disk, then the window group told, as calplot's Write
# does; serve.py's GROUP_EVENT_FILE stands in for the calplot tab).  Idle,
# the page plots at once: W08's baselines turn light blue (Show flagged
# data).  With edits not yet plotted, it says to press Plot instead.
#
#   D=<folder made by tests/manual/calibration/interactive.py --prepare>
#   cp -r $D/sim.G $D/sim-a2.G
#   GROUP_EVENT_FILE=/tmp/a2.event D=$D ./live.sh examples/calibration_group.py /tmp/a2 \
#       ms=$D/sim.ms gaintable=$D/sim-a2.G datacolumn=onthefly flag_show_flagged=True
import sys
D = os.environ["D"]
TAB = D + "/sim-a2.G"
EVT = os.environ["GROUP_EVENT_FILE"]
ROOT = os.path.abspath(os.path.join(os.path.dirname(os.environ["STEPS"]), "..", "..", "..", ".."))
sys.path[:0] = [ROOT, os.path.join(ROOT, "tests", "manual", "calibration")]
import interactive                                       # noqa: E402  (_flag_solutions)
MODELS = "[...Bokeh.documents[0]._all_models.values()]"
LIGHT_BLUE = (0x74, 0xc7, 0xec)


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)


def blue_pixels(path):
    from PIL import Image
    im = Image.open(path).convert("RGB").crop((110, 70, 835, 545))
    return sum(1 for r, g, b in im.getdata()
               if abs(r - LIGHT_BLUE[0]) < 30 and abs(g - LIGHT_BLUE[1]) < 30 and abs(b - LIGHT_BLUE[2]) < 30)


def set_flags(flag):
    from cubevis.xarray import _arcae_util as au
    import numpy as np
    if flag:
        interactive._flag_solutions(TAB, "W08")
        return
    t = au.open_table(TAB, readonly=False)
    try:
        f = au.as_bool(t.getcol("FLAG"))
        f[:] = False
        t.putcol("FLAG", f)
    finally:
        t.close()


def written():
    n = pg.evaluate("() => (window.__cvCalChanged || {}).n || 0")
    with open(EVT, "w") as f:
        f.write(TAB)
    for _ in range(100):
        pg.wait_for_timeout(100)
        if pg.evaluate("() => (window.__cvCalChanged || {}).n || 0") > n:
            return pg.evaluate("() => window.__cvCalChanged")
    return None


def notify():
    return pg.evaluate(f"""() => {MODELS}.filter(m => typeof m.text === 'string'
      && m.text.includes('was written in calplot')).map(m => m.text)[0] || ''""")


pg.wait_for_timeout(4000)
pg.screenshot(path=out + "_1_before.png")
check(blue_pixels(out + "_1_before.png") == 0, "no light blue before")

# 1. idle: plotted at once
set_flags(True)
c = written()
check(c is not None and c.get("auto"), f"idle: the page plots by itself ({c})")
pg.wait_for_timeout(9000)
pg.screenshot(path=out + "_2_written.png")
n = blue_pixels(out + "_2_written.png")
check(n > 200, f"W08's data now light blue ({n} pixels)")
check("Drawn again with sim-a2.G" in pg.evaluate(f"""() => {MODELS}.filter(m => typeof m.text === 'string'
  && m.text.includes('Drawn again with')).map(m => m.text)[0] || ''"""), "the Plot's notice says why")

# 2. edits not yet plotted: a notice, and Plot marked
pg.evaluate(f"""() => {{ const b = {MODELS}.find(m => m.label && String(m.label).startsWith("Plot ")); b.button_type = "warning"; }}""")
set_flags(False)
c = written()
check(c is not None and not c.get("auto"), f"edits pending: not plotted by itself ({c})")
check("press Plot" in notify(), "the notice says to press Plot")
pg.wait_for_timeout(3000)
pg.screenshot(path=out + "_3_held.png")
check(blue_pixels(out + "_3_held.png") > 200, "still drawn as before")
pg.evaluate(f"""() => {{ const b = {MODELS}.find(m => m.label && String(m.label).startsWith('Plot'));
  for (const cb of b.js_event_callbacks['button_click']) cb.execute(b); }}""")
pg.wait_for_timeout(9000)
pg.screenshot(path=out + "_4_plotted.png")
check(blue_pixels(out + "_4_plotted.png") == 0, "after Plot: the light blue is gone")
