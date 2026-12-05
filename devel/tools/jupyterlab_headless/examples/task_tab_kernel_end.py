# A task's browser tab when its kernel ends (2026-12-04).  vispanel(...) run
# in a notebook cell opens its panel in a tab served from the kernel; when
# the kernel shuts down (KERNEL_END=shutdown, the default) or restarts
# (KERNEL_END=restart), Python's atexit hook (CommMgr._watch_exit) tells the
# tab the session ended: want the "Session ended" notice, the CommMgr
# stopped, no reconnecting.  Before, the tab retried for ever with no sign.
# Needs a notebook whose cell 0 is:
#     import os, webbrowser
#     os.environ['BROWSER'] = 'true'      # no display: the task's guard
#     _opened = []
#     webbrowser.open = lambda url, *a, **k: _opened.append(url) or True
#     from cubevis import vispanel
#     vispanel(ms='/path/to.ms')
#     import time; time.sleep(3)
#     print('OPENED', _opened)
import json, re, urllib.request
o = run_cell(0, timeout=300000)
print("STEP cell 0:", o.strip().splitlines()[-1][:200] if o.strip() else repr(o))
url = re.search(r"OPENED \['([^']+)'\]", o).group(1)
tab = ctx.new_page()
tab.on("console", lambda m: console.append(f"TAB {m.type}: {m.text}"))
tab.on("pageerror", lambda e: console.append(f"TAB PAGEERROR: {e}"))
tab.goto(url)
tab.wait_for_function("() => (window.__cvCommMgrs || []).some(m => m.state === 'running')", timeout=60000)
STATE = """() => ({mgrs: (window.__cvCommMgrs || []).map(m => m.state),
  veil: [...document.querySelectorAll('.cv-superseded')].map(v => v.innerText.replace(/\\s+/g, ' ').slice(0, 60)),
  strip: [...document.querySelectorAll('.cv-strip')].map(v => v.innerText)})"""
print("STEP tab before:", tab.evaluate(STATE))
kid = pg.evaluate("() => window.jupyterapp.shell.currentWidget.sessionContext.session.kernel.id")
how = os.environ.get("KERNEL_END", "shutdown")
req = urllib.request.Request(f"http://127.0.0.1:8899/api/kernels/{kid}" + ("/restart" if how == "restart" else ""),
                             method="POST" if how == "restart" else "DELETE")
t0 = time.time(); urllib.request.urlopen(req, timeout=60)
print(f"STEP kernel {how} took {time.time() - t0:.1f} s")
for t in (2, 6, 12):
    time.sleep(t - (time.time() - t0) if t > time.time() - t0 else 0)
    print(f"STEP tab +{t}s:", tab.evaluate(STATE))
tab.screenshot(path=out + "_tab.png")
print("STEP tab errors:", [c.splitlines()[0][:160] for c in console if "TAB PAGEERROR" in c][:4])
