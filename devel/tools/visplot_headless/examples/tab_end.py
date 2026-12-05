# A tab whose Python ends (2026-12-04): run with live.sh and SIG=INT (the
# Ctrl-C a user gives; serve.py puts Python's SIGINT handler back, which a
# background job loses), KILL (a crash) or TERM.  Want, for INT: the
# CommMgr 'stopped' and the "Session ended" notice within ~3 s, and after
# "Keep viewing" a thin strip; for KILL: still 'initializing' (it keeps
# retrying -- sleep looks the same) with the "Lost connection" strip after
# ~7 s.  E.g.
#   SIG=INT APP=panel ./live.sh examples/tab_end.py /tmp/te ms=/path/to.ms
import signal, subprocess
def state():
    return pg.evaluate("""() => ({
      mgrs: (window.__cvCommMgrs || []).map(m => m.state),
      veil: [...document.querySelectorAll('.cv-superseded')].map(v => v.innerText.replace(/\\s+/g, ' ')),
      strip: [...document.querySelectorAll('.cv-strip')].map(v => v.innerText)})""")
print("STEP before:", state())
pid = int(subprocess.check_output(["pgrep", "-f", "python -u serve.py"]).split()[0])
sig = getattr(signal, "SIG" + os.environ.get("SIG", "INT"))
os.kill(pid, sig)
prev = 0
for t in (3, 6, 9, 15):
    time.sleep(t - prev)
    prev = t
    print(f"STEP +{t}s:", state())
pg.screenshot(path=out + "_end.png")
btn = pg.query_selector('.cv-superseded button')
if btn:
    btn.click(); time.sleep(1)
    print("STEP after Keep viewing:", state())
    pg.screenshot(path=out + "_kept.png")
