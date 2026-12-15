# A saved notebook (cell_display.py's) opened with a fresh kernel, the cell
# not run (2026-12-02): want the companion's picture shown and the GUI's
# output hidden (display none), not the greyed-out "No active session" GUI.
time.sleep(14)
print("STEP outputs (height, display, text):", pg.evaluate("""() => [...document.querySelectorAll('.jp-OutputArea-child')].map(o => {
  const r = o.getBoundingClientRect(); const cs = getComputedStyle(o);
  return [Math.round(r.height), cs.display, (o.innerText||'').replace(/\\s+/g,' ').slice(0,90)] })"""))
pg.evaluate("() => { const o = document.querySelector('.cubevis-snapshot'); if (o) o.scrollIntoView() }"); time.sleep(1)
pg.screenshot(path=out + "_open.png")
