# Data flagged by their calibration solutions (A1c, 2026-12-29), live: with
# sim-w08.G (every solution of W08 flagged; interactive.py --prepare makes
# it), "Show flagged data" draws W08's baselines in light blue on the
# calibrated column, and not on DATA; the Calibration drawer counts them.
#
#   D=<folder made by tests/manual/calibration/interactive.py --prepare> \
#   ./live.sh examples/solution_flags.py /tmp/sf ms=$D/sim.ms gaintable=$D/sim-w08.G \
#       datacolumn=onthefly flag_show_flagged=True
MODELS = "[...Bokeh.documents[0]._all_models.values()]"
LIGHT_BLUE = (0x74, 0xc7, 0xec)


def check(cond, what):
    print(("ok   " if cond else "FAIL ") + what)


def blue_pixels(path):
    """Light-blue pixels in the left (raster) panel; the scatter's own
    colour maps hold blues too."""
    from PIL import Image
    im = Image.open(path).convert("RGB").crop((110, 70, 835, 545))
    n = 0
    for r, g, b in im.getdata():
        if abs(r - LIGHT_BLUE[0]) < 30 and abs(g - LIGHT_BLUE[1]) < 30 and abs(b - LIGHT_BLUE[2]) < 30:
            n += 1
    return n


def plot():
    pg.evaluate(f"""() => {{ const b = {MODELS}.find(m => m.label && String(m.label).startsWith('Plot'));
      for (const cb of b.js_event_callbacks['button_click']) cb.execute(b); }}""")
    pg.wait_for_timeout(8000)


pg.wait_for_timeout(8000)
pg.screenshot(path=out + "_1_otf.png")
n_otf = blue_pixels(out + "_1_otf.png")
check(n_otf > 200, f"light blue on the calibrated column ({n_otf} pixels)")

pg.evaluate(f"""() => {{ const s = {MODELS}.find(m => m.title === 'Data column'); s.value = 'DATA'; }}""")
plot()
pg.screenshot(path=out + "_2_data.png")
n_data = blue_pixels(out + "_2_data.png")
check(n_data == 0, f"none on DATA ({n_data} pixels)")

pg.evaluate(f"""() => {{ const s = {MODELS}.find(m => m.title === 'Data column');
  s.value = 'CORRECTED (ON THE FLY)'; }}""")
plot()
st = pg.evaluate("""() => { const me = Object.values(window.__cvCalFor || {})[0];
  if (me) me.op({op: 'status'}); return !!me; }""")
pg.wait_for_timeout(2000)
txt = pg.evaluate(f"""() => {MODELS}.filter(m => typeof m.text === 'string'
  && m.text.includes('flagged by their solutions')).map(m => m.text)[0] || ''""")
check("184,320" in txt, "the Calibration drawer counts 184,320 samples")
