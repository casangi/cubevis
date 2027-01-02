# Revert (V, 2026-12-31), live: each gear column's Revert puts the controls
# back to what the last Plot drew (both panels and the Data drawer), is
# enabled only while Plot is pending, and after a Plot returns to the plotted
# values, not the first ones.
#   ./live.sh examples/revert.py /tmp/rv ms=$MS
MODELS = "[...Bokeh.documents[0]._all_models.values()]"
def js(code, arg=None): return pg.evaluate(code, arg)
def check(c, w): print(("ok   " if c else "FAIL ") + w)
pg.wait_for_timeout(2500)
SAT = MODELS + ".find(m => m.title === 'Average over time')"
FIELD = MODELS + ".find(m => m.title === 'Field' || (m.options && m.options.some && m.title && m.title.startsWith('Field')))"
REV = MODELS + ".filter(m => m.tags && m.tags.includes('gear-revert'))"
state = lambda: js(f"() => [{SAT}.value, {MODELS}.find(m => m.label === 'Plot \u25b6').button_type, {REV}.map(b => b.disabled)]")
check(state()[2] == [True, True], f"start: Revert disabled {state()}")
js(f"() => {{ {SAT}.value = '30'; }}"); pg.wait_for_timeout(300)
s = state(); check(s[0] == '30' and s[1] == 'warning' and s[2] == [False, False], f"changed: pending, Revert enabled {s}")
js(f"() => {{ {REV}[0].js_event_callbacks['button_click'][0].execute({REV}[0]); }}"); pg.wait_for_timeout(500)
s = state(); check(s[0] == 'off' and s[1] == 'success' and s[2] == [True, True], f"after Revert: back to off, green {s}")
# plot a change, then change again and revert: back to the plotted value
js(f"() => {{ {SAT}.value = '60'; }}"); pg.wait_for_timeout(200)
js(f"""() => {{ const b = {MODELS}.find(m => m.label === 'Plot \u25b6'); for (const cb of b.js_event_callbacks['button_click']) cb.execute(b); }}""")
for _ in range(100):
    pg.wait_for_timeout(200)
    if state()[1] == 'success': break
s = state(); check(s[0] == '60' and s[1] == 'success', f"after Plot: 60 drawn {s}")
js(f"() => {{ {SAT}.value = '300'; }}"); pg.wait_for_timeout(200)
js(f"() => {{ {REV}[1].js_event_callbacks['button_click'][0].execute({REV}[1]); }}"); pg.wait_for_timeout(500)
s = state(); check(s[0] == '60' and s[1] == 'success', f"Revert after a Plot: back to 60 {s}")
# a Data drawer control (the correlation checkboxes) and a Custom… value
CBG = MODELS + ".find(m => Array.isArray(m.active) && Array.isArray(m.labels) && m.labels.includes('RR'))"
before = js(f"() => {CBG}.active.slice()")
js(f"() => {{ {CBG}.active = [0]; }}"); pg.wait_for_timeout(200)
js(f"() => {{ {REV}[0].js_event_callbacks['button_click'][0].execute({REV}[0]); }}"); pg.wait_for_timeout(500)
check(js(f"() => {CBG}.active.slice()") == before, f"the Data drawer's correlations back too ({before})")
pg.screenshot(path=out + "_revert.png")
