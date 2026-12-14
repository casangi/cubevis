#!/usr/bin/env python3
"""Time visplot as a user sees it: a live GUI in headless Chromium.

The companion of ``run_suite.py``, for speed instead of correctness.  The
setup (data sets, cases, repeats, window size) lives in a TOML file::

    python run_bench.py --init                # write visplot-bench.toml here; edit it
    python run_bench.py                       # run every case it names
    python run_bench.py -k waterfall -k uv    # only cases whose names contain these
    python run_bench.py --repeat 1            # a quick pass
    python run_bench.py --list                # what would run, and with what

What is measured.  Each case starts visplot the way the task does
(``devel/tools/visplot_headless/serve.py``: browser GUI, websocket
transport, live kernel), opens it in headless Chromium, and runs a list of
actions -- Plot, a preset button, a step, a zoom.  An action's time runs
from the click (or key) until the page is quiet: the busy indicator off
and no image updated for ``quiet_ms``.  The end time is the last image
update or the last busy-off, whichever is later, so the quiet wait itself
is not counted.  That is the time a user waits, transport, comm round
trips, the redraws that follow a Plot, and the browser's own drawing
included -- unlike a headless PNG export, which times the computation
alone.

Also recorded for each case:

* ``startup``: launching the server until its page URL exists (imports,
  opening the data, the first render in Python);
* ``load``: opening the page until it is first quiet (the first images);
* from the server log: the ``visplot timing:`` lines, the longest "event
  loop blocked" time with what was running (issue #45; logged from 1 s),
  and any traceback;
* the server's peak resident memory, and its memory after each action
  (its own; not a remote kernel's), to see what a session keeps;
* a screenshot after every action (``screenshots = true``), to check
  that the view timed is the view meant.

Each case runs ``repeat`` times, each in a fresh server and browser, so
every repeat is a cold start; repeat an action inside ``actions`` (e.g.
``"plot", "plot"``) to time it warm as well.  Medians are reported.

Each run writes ``<outdir>/<stamp>/``: per case and repeat a directory
with ``serve.log`` and the screenshots, ``results.json`` (every sample),
and ``summary.txt``.  The summary ends with the medians compared with the
previous run in the same outdir, marking changes beyond ``flag_change``.

Needs Python >= 3.11 (tomllib), Playwright with Chromium (``chrome`` in
the setup, or ``CHROME``, to use an installed browser instead), and
cubevis importable from this checkout.
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import signal
import statistics
import subprocess
import sys
import time
from datetime import datetime
from pathlib import Path

HERE = Path(__file__).resolve().parent
ROOT = HERE.parents[2]                       # tests/manual/visplot -> repo root
SERVE = ROOT / "devel" / "tools" / "visplot_headless" / "serve.py"
CONFIG_NAMES = ("visplot-bench.toml",)
USER_CONFIG = Path.home() / ".config" / "cubevis" / "visplot-bench.toml"

TEMPLATE = '''\
# visplot benchmarks: the setup run_bench.py runs them with.
# Relative paths are relative to this file.  Edit, then: python run_bench.py

[data]
# Named data sets the cases refer to.  A case whose data does not exist is
# skipped (and says so).
vlba  = "tl016b_sub.ms"                           # HRS-like: few antennas, long baselines
twhya = "sis14_twhya_calibrated_flagged.ms"       # ALMA; use one field (8 GB is not enough for all)
ngvla = "ngvla_small.ms"                          # python make_ngvla_ms.py --size small ngvla_small.ms

[env]
# Passed to the visplot server as is.
CUBEVIS_VISPLOT_FRAME_CACHE_MB = "4096"

[run]
outdir = "~/visplot-bench-runs"
repeat = 3                   # fresh server + browser each time: cold starts
viewport = [1700, 1100]      # browser window (px); render size follows it
quiet_ms = 1500              # an action is over after this long with nothing happening
idle_ms = 4000               # ... or, if nothing happened at all, after this long
action_timeout = 600         # seconds for one action
startup_timeout = 600        # seconds for the server to serve its page
screenshots = true           # one per action
flag_change = 0.20           # mark medians that moved by more than this since the last run
chrome = ""                  # a browser executable; empty: Playwright's (or $CHROME)
python = ""                  # the server's interpreter; empty: the one running this
serve = ""                   # empty: devel/tools/visplot_headless/serve.py

# Cases.  "args" go to VisibilityPlotter (and the visplot task) as is: ms
# comes from "data"; field, preset, layout, kind, kernel_name, ... as you
# would type them.  Actions, in order:
#   "plot"            Plot (the Enter key)
#   "reload"          Reload
#   "preset:NAME"     a preset button: vplot radplot waterfall zscore
#                     phaserms-time phaserms-freq phaserms-uvdist
#                     phase-waterfall waterfall-all antmatrix uvcoverage
#                     spectrum timeseries
#   "next:AXIS"       a step: baseline, antenna, spw or field (prev:AXIS back)
#   "zoom:F"          every visible plot to the middle fraction F of its range
#   "wait:S"          wait S seconds (not timed)

[[case]]
name = "vlba-waterfall"
data = "vlba"
args = { field = "4C39.25", preset = "waterfall" }
actions = ["plot", "plot", "next:baseline", "next:baseline", "zoom:0.25"]

[[case]]
name = "vlba-presets"
data = "vlba"
args = { field = "4C39.25" }
actions = ["preset:waterfall-all", "preset:phaserms-time", "preset:phaserms-freq",
           "preset:antmatrix", "preset:uvcoverage", "preset:spectrum",
           "next:baseline", "preset:timeseries", "next:baseline"]

# ngVLA-shaped (make_ngvla_ms.py): 22 791 baselines.  "small" is ~3x TW
# Hya's samples; "medium" (875 M samples) does not fit a scatter of
# everything in a laptop's memory -- worth timing, to see what a user meets.
[[case]]
name = "ngvla-default"
data = "ngvla"
args = {}
actions = ["plot", "plot", "zoom:0.25", "next:baseline", "next:baseline"]

[[case]]
name = "ngvla-presets"
data = "ngvla"
args = { field = "NGVLA_TARGET" }
actions = ["preset:waterfall-all", "preset:uvcoverage", "preset:antmatrix",
           "preset:phaserms-time", "preset:radplot", "next:field"]

[[case]]
name = "twhya-presets"
data = "twhya"
args = { field = "3c279" }
actions = ["plot", "preset:vplot", "preset:radplot", "preset:waterfall-all",
           "preset:uvcoverage", "zoom:0.25"]
'''

DEFAULT_RUN = {"outdir": "~/visplot-bench-runs", "repeat": 3, "viewport": [1700, 1100],
               "quiet_ms": 1500, "idle_ms": 4000, "action_timeout": 600,
               "startup_timeout": 600, "screenshots": True, "flag_change": 0.20,
               "chrome": "", "python": "", "serve": ""}


# --------------------------------------------------------------------------- #
# Configuration                                                                #
# --------------------------------------------------------------------------- #

def find_config(given: str | None) -> Path | None:
    if given:
        return Path(given).expanduser().resolve()
    for d in (Path.cwd(), HERE):
        for n in CONFIG_NAMES:
            if (d / n).is_file():
                return (d / n).resolve()
    return USER_CONFIG if USER_CONFIG.is_file() else None


def _path_near(cfg_path: Path, v: str) -> str:
    """A relative path that names something next to the config: absolute."""
    if v and not os.path.isabs(v) and not v.startswith("~"):
        cand = cfg_path.parent / v
        if cand.exists():
            return str(cand.resolve())
    return os.path.expanduser(v)


def load_config(path: Path) -> dict:
    import tomllib
    with open(path, "rb") as fh:
        cfg = tomllib.load(fh)
    run = dict(DEFAULT_RUN)
    run.update(cfg.get("run", {}))
    env = {k: _path_near(path, str(v)) for k, v in (cfg.get("env") or {}).items()}
    data = {k: _path_near(path, str(v)) for k, v in (cfg.get("data") or {}).items()}
    cases = []
    for c in cfg.get("case", []):
        if "name" not in c:
            raise SystemExit(f"{path}: a [[case]] without a name")
        cases.append({"name": c["name"], "data": c.get("data"),
                      "args": dict(c.get("args") or {}),
                      "actions": list(c.get("actions") or ["plot"]),
                      "env": {k: str(v) for k, v in (c.get("env") or {}).items()}})
    return {"run": run, "env": env, "data": data, "cases": cases, "path": path}


def case_args(case: dict, data: dict) -> tuple[list[str], str | None]:
    """``(["key=value", ...], why_skipped)`` for serve.py."""
    args = dict(case["args"])
    if case["data"]:
        p = data.get(case["data"])
        if p is None:
            return [], f"no data set named {case['data']!r} in [data]"
        # A remote kernel reads the path on its own host: not checked here.
        if not args.get("kernel_name") and not os.path.exists(p):
            return [], f"{case['data']} = {p} does not exist"
        args.setdefault("ms", p)
    out = []
    for k, v in args.items():
        if isinstance(v, bool):
            v = "True" if v else "False"
        out.append(f"{k}={v}")
    return out, None


# --------------------------------------------------------------------------- #
# The page: hooks and actions                                                  #
# --------------------------------------------------------------------------- #

# Installed before the page's own scripts run.  The app defines
# window.__cvSetBusy as "window.__cvSetBusy || function ...", so it must not
# be defined here; instead the assignment is trapped and the function
# wrapped.  Every busy call and image update goes to window.__bench.ev as
# [ms since navigation, kind, busy count].
INIT_JS = r"""
(() => {
  const B = window.__bench = {ev: [], hooked: new Set()};
  const now = () => performance.now();
  let inner = null;
  Object.defineProperty(window, '__cvSetBusy', {
    configurable: true,
    get() { return inner; },
    set(f) {
      if (typeof f !== 'function' || f.__benchWrapped) { inner = f; return; }
      const w = function(on) {
        const r = f.apply(this, arguments);
        B.ev.push([now(), on ? 'busy+' : 'busy-', window.__cvBusyN || 0]);
        return r;
      };
      w.__benchWrapped = true;
      inner = w;
    }
  });
  B.hookImages = function() {
    if (!window.Bokeh || !Bokeh.documents || !Bokeh.documents.length) return 0;
    let n = 0;
    for (const doc of Bokeh.documents)
      for (const m of doc._all_models.values()) {
        if (B.hooked.has(m.id) || !m.data || !('image' in m.data)) continue;
        B.hooked.add(m.id); n++;
        m.change.connect(() => B.ev.push([now(), 'image', window.__cvBusyN || 0]));
        if (m.properties && m.properties.data)
          m.properties.data.change.connect(() => B.ev.push([now(), 'image', window.__cvBusyN || 0]));
        if (m.streaming) m.streaming.connect(() => B.ev.push([now(), 'image', window.__cvBusyN || 0]));
        if (m.patching) m.patching.connect(() => B.ev.push([now(), 'image', window.__cvBusyN || 0]));
      }
    return n;
  };
  B.state = function(since) {
    B.hookImages();
    let last = null, n = 0, busy = false;
    for (const e of B.ev) if (e[0] >= since) { last = e[0]; n++; if (e[1] === 'busy+') busy = true; }
    const ov = !!document.getElementById('__cv_busy_overlay');
    const images = B.ev.filter(e => e[0] >= since && e[1] === 'image').length;
    return {now: now(), last: last, n: n, busyN: window.__cvBusyN || 0, overlay: ov,
            sawBusy: busy, images: images};
  };
})();
"""

FIND_BUTTON_JS = r"""
([label, width]) => {
  for (const doc of Bokeh.documents)
    for (const m of doc._all_models.values())
      if (m.type === 'Button' || (m.constructor && m.constructor.__name__ === 'Button')) {
        if (String(m.label) !== label) continue;
        if (width != null && m.width !== width) continue;
        return m.id;
      }
  return null;
}
"""

PRESS_JS = r"""
(id) => {
  for (const doc of Bokeh.documents) {
    const b = doc.get_model_by_id(id);
    if (!b) continue;
    if (b.disabled) return 'disabled';
    for (const cb of (b.js_event_callbacks['button_click'] || [])) cb.execute(b);
    return 'ok';
  }
  return 'missing';
}
"""

# Shrink every visible figure's ranges to their middle fraction.  Setting
# end first and start last: the panels re-render on a change of start.
ZOOM_JS = r"""
(f) => {
  // The figures on screen: walk the view tree from the roots (hidden
  // figures have views too, with an empty box).
  const figs = new Map(), seen = new Set();
  const walk = (v) => {
    if (!v || seen.has(v)) return;
    seen.add(v);
    if (v.model && v.model.x_range && v.model.y_range && v.frame && v.el) {
      const r = v.el.getBoundingClientRect();
      if (r.width > 0 && r.height > 0) figs.set(v.model.id, v.model);
    }
    let kids = [];
    try { kids = v.children ? [...v.children()] : (v.child_views || []); }
    catch (e) { kids = v.child_views || []; }
    for (const c of kids) walk(c);
  };
  const roots = typeof Bokeh.index.roots === 'function' ? Bokeh.index.roots() : (Bokeh.index.roots || []);
  for (const r of roots) walk(r);
  const done = new Set();
  for (const m of figs.values())
    for (const rg of [m.x_range, m.y_range]) {
      if (done.has(rg.id) || rg.start == null || rg.end == null) continue;
      done.add(rg.id);
      const c = (rg.start + rg.end) / 2, h = (rg.end - rg.start) * f / 2;
      rg.end = c + h; rg.start = c - h;
    }
  return figs.size;
}
"""

PRESET_LABELS = None       # read from visibility_plotter.py on first use


def preset_labels() -> dict:
    """``{preset name: button label}`` from ``_PRESET_BUTTONS``, read from
    the source (importing it here would pull in bokeh and the backends)."""
    global PRESET_LABELS
    if PRESET_LABELS is None:
        import ast
        src = (ROOT / "cubevis" / "toolbox" / "visplot" / "visibility_plotter.py").read_text()
        tree = ast.parse(src)
        PRESET_LABELS = {}
        for node in tree.body:
            if (isinstance(node, ast.Assign) and len(node.targets) == 1
                    and getattr(node.targets[0], "id", None) == "_PRESET_BUTTONS"):
                for elt in node.value.elts:
                    name, label = ast.literal_eval(elt.elts[0]), ast.literal_eval(elt.elts[1])
                    PRESET_LABELS[name] = label
    return PRESET_LABELS


KEYS = {("next", "baseline"): "ArrowRight", ("prev", "baseline"): "ArrowLeft",
        ("next", "antenna"): "Shift+ArrowRight", ("prev", "antenna"): "Shift+ArrowLeft",
        ("next", "spw"): "]", ("prev", "spw"): "[",
        ("next", "field"): "}", ("prev", "field"): "{"}


class ActionError(Exception):
    pass


def _key(pg, key):
    # The app's keys act when no text field has the focus (owns_window).
    pg.evaluate("() => { const a = document.activeElement; if (a && a.blur) a.blur(); }")
    pg.keyboard.press(key)


def start_action(pg, action: str):
    """Start *action* on the page.  Returns None, or a note."""
    verb, _, arg = action.partition(":")
    if verb == "plot":
        _key(pg, "Enter")
    elif verb == "reload":
        bid = pg.evaluate(FIND_BUTTON_JS, ["Reload ↺", None])
        if not bid:
            raise ActionError("no Reload button")
        pg.evaluate(PRESS_JS, bid)
    elif verb == "preset":
        label = preset_labels().get(arg)
        if label is None:
            raise ActionError(f"unknown preset {arg!r} (known: {', '.join(preset_labels())})")
        bid = pg.evaluate(FIND_BUTTON_JS, [label, None])
        if not bid:
            raise ActionError(f"no button labelled {label!r} on the page")
        r = pg.evaluate(PRESS_JS, bid)
        if r != "ok":
            raise ActionError(f"preset {arg}: button {r}")
    elif verb in ("next", "prev"):
        key = KEYS.get((verb, arg))
        if key is None:
            raise ActionError(f"no step {action!r} (axes: baseline, antenna, spw, field)")
        _key(pg, key)
    elif verb == "zoom":
        n = pg.evaluate(ZOOM_JS, float(arg or 0.5))
        if not n:
            raise ActionError("no visible plot to zoom")
        return f"{n} plots"
    else:
        raise ActionError(f"unknown action {action!r}")
    return None


def wait_quiet(pg, since: float, run: dict) -> dict:
    """Poll until the page is quiet after *since* (page ms).  Returns
    ``{seconds, images, busy, status}``."""
    quiet, idle = run["quiet_ms"], run["idle_ms"]
    deadline = time.monotonic() + run["action_timeout"]
    while True:
        s = pg.evaluate("(t) => window.__bench.state(t)", since)
        busy_now = s["busyN"] > 0 or s["overlay"]
        if s["last"] is None:
            if not busy_now and s["now"] - since >= idle:
                return {"seconds": 0.0, "images": 0, "busy": False, "status": "no activity"}
        elif not busy_now and s["now"] - s["last"] >= quiet:
            return {"seconds": round((s["last"] - since) / 1000.0, 3), "images": s["images"],
                    "busy": s["sawBusy"], "status": "ok"}
        if time.monotonic() > deadline:
            return {"seconds": round((s["now"] - since) / 1000.0, 3), "images": s["images"],
                    "busy": s["sawBusy"], "status": "TIMEOUT"}
        time.sleep(0.1)


# --------------------------------------------------------------------------- #
# One case, once                                                               #
# --------------------------------------------------------------------------- #

def start_server(case_dir: Path, args: list[str], env_over: dict, run: dict):
    url_file = case_dir / "url.txt"
    url_file.unlink(missing_ok=True)
    rec = case_dir / "record_url.sh"
    rec.write_text(f'#!/bin/sh\necho "$1" > {shlex.quote(str(url_file))}\n')
    rec.chmod(0o755)
    env = dict(os.environ)
    env.update({"BROWSER": str(rec), "BOKEH_RESOURCES": "inline",
                "CUBEVIS_SRC": str(ROOT / "cubevis"), "CUBEVIS_ROOT": str(ROOT),
                # "event loop blocked" from 1 s is logged at DEBUG (HB-1, #45)
                "CVDEBUG": ",".join(filter(None, [env.get("CVDEBUG"),
                                                  "cubevis.bokeh.transport._comm_mgr"]))})
    env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(ROOT), env.get("PYTHONPATH")]))
    env.update(env_over)
    serve = Path(os.path.expanduser(run["serve"])) if run["serve"] else SERVE
    # The page must open in the benchmark's browser, never the user's.
    # BROWSER alone is not enough: on macOS a real tab opened (2026-12-13),
    # and closing it ended the session.  So webbrowser.open itself is
    # replaced, in the server, by writing the URL down; BROWSER stays set
    # for the "no display" check on Linux.
    launcher = (
        "import runpy, sys, webbrowser\n"
        "def _record(url, *a, **k):\n"
        f"    open({str(url_file)!r}, 'w').write(url)\n"
        "    return True\n"
        "webbrowser.open = webbrowser.open_new = webbrowser.open_new_tab = _record\n"
        "sys.argv = sys.argv[1:]\n"
        "runpy.run_path(sys.argv[0], run_name='__main__')\n")
    cmd = [run["python"] or sys.executable, "-u", "-c", launcher, str(serve), *args]
    log = open(case_dir / "serve.log", "w")
    shown = [c if c != launcher else "<launcher: webbrowser.open writes url.txt>" for c in cmd]
    log.write("$ " + " ".join(shlex.quote(c) for c in shown) + "\n\n")
    log.flush()
    t0 = time.monotonic()
    proc = subprocess.Popen(cmd, cwd=case_dir, env=env, stdout=log, stderr=subprocess.STDOUT,
                            start_new_session=True)
    deadline = t0 + run["startup_timeout"]
    while time.monotonic() < deadline:
        if url_file.exists() and url_file.read_text().strip():
            return proc, log, url_file.read_text().strip(), round(time.monotonic() - t0, 2)
        if server_exited(proc):
            break
        time.sleep(0.2)
    stop_server(proc, log)
    return None, None, None, round(time.monotonic() - t0, 2)


def server_exited(proc) -> bool:
    """Reap *proc* if it has ended, keeping its peak resident memory (MiB)
    in ``proc.peak_mb``: ``wait4``'s ``ru_maxrss`` (bytes on macOS, KiB
    on Linux).  Used instead of ``Popen.poll``, which would reap it
    without the usage."""
    if proc.returncode is not None:
        return True
    try:
        pid, status, ru = os.wait4(proc.pid, os.WNOHANG)
    except ChildProcessError:
        return True
    if not pid:
        return False
    proc.returncode = os.waitstatus_to_exitcode(status)
    unit = 1 if sys.platform == "darwin" else 1024
    proc.peak_mb = round(ru.ru_maxrss * unit / 2 ** 20) if ru.ru_maxrss else None
    return True


def stop_server(proc, log):
    """Stop the server (SIGINT, then SIGKILL after 10 s) and reap it.
    Returns its peak resident memory in MiB, or None.  A remote kernel's
    memory is not the server's and is not counted."""
    if proc is not None:
        if proc.returncode is None:
            try:
                os.killpg(proc.pid, signal.SIGINT)
            except (ProcessLookupError, PermissionError):
                pass
        deadline = time.monotonic() + 10
        while not server_exited(proc):
            if time.monotonic() > deadline:
                try:
                    os.killpg(proc.pid, signal.SIGKILL)
                except (ProcessLookupError, PermissionError):
                    pass
                deadline = time.monotonic() + 3600
            time.sleep(0.1)
    if log:
        log.close()
    return getattr(proc, "peak_mb", None)


_TIMING = re.compile(r"visplot timing: (.*)")
_BLOCKED = re.compile(r"event loop blocked for ([\d.]+) s(.*)")


def read_server_log(path: Path, upto: int | None = None) -> dict:
    """The timing lines, event-loop stalls and tracebacks in the first
    *upto* bytes of the server log (all of it if None)."""
    text = path.read_text(errors="ignore") if path.exists() else ""
    if upto is not None:
        text = text.encode(errors="ignore")[:upto].decode(errors="ignore")
    timing = [m.group(1).strip() for m in _TIMING.finditer(text)]
    blocked = sorted(((float(m.group(1)), m.group(2).strip()) for m in _BLOCKED.finditer(text)),
                     reverse=True)
    return {"timing_lines": timing,
            "loop_blocked_max": blocked[0][0] if blocked else 0.0,
            "loop_blocked": [f"{s:.1f} s {w}".strip() for s, w in blocked[:5]],
            "tracebacks": text.count("Traceback (most recent call last)")}


def rss_gib(pid: int):
    """The server's resident memory now (GiB), from ``ps`` (KiB on Linux
    and macOS), or None."""
    try:
        out = subprocess.run(["ps", "-o", "rss=", "-p", str(pid)], capture_output=True,
                             text=True, timeout=5).stdout.strip()
        return round(int(out) / 2 ** 20, 2) if out and int(out) > 0 else None   # 0: a zombie
    except (OSError, ValueError, subprocess.SubprocessError):
        return None


def run_case_once(case: dict, args: list[str], env_over: dict, run: dict, case_dir: Path,
                  pw) -> dict:
    case_dir.mkdir(parents=True, exist_ok=True)
    rec = {"case": case["name"], "dir": str(case_dir), "samples": [], "error": None}
    proc, log, url, startup = start_server(case_dir, args, env_over, run)
    rec["startup"] = startup
    if proc is None:
        rec["error"] = (f"the server ended after {startup:.0f} s without serving its page "
                        f"(see serve.log)" if startup < run["startup_timeout"] else
                        f"the server did not serve its page in {startup:.0f} s (see serve.log)")
        rec.update(read_server_log(case_dir / "serve.log"))
        return rec
    browser = None
    try:
        chrome = run["chrome"] or os.environ.get("CHROME") or None
        browser = pw.chromium.launch(executable_path=chrome)
        vw, vh = run["viewport"]
        pg = browser.new_page(viewport={"width": int(vw), "height": int(vh)})
        console = []
        pg.on("console", lambda m: console.append(f"{m.type}: {m.text[:300]}"))
        pg.on("pageerror", lambda e: console.append(f"PAGEERROR: {str(e)[:400]}"))
        pg.add_init_script(INIT_JS)
        pg.goto(url)
        pg.wait_for_function("() => window.Bokeh && Bokeh.documents && Bokeh.documents.length > 0",
                             timeout=run["startup_timeout"] * 1000)
        # The first images come with the document; anything the page asks
        # for afterwards (redraws at the real figure size) follows.  Timed
        # from navigation start (page time 0) to the later of the document
        # and the last of that activity.
        ready = pg.evaluate("() => performance.now()") / 1000.0
        q = wait_quiet(pg, 0.0, run)
        rec["load"] = round(max(ready, q["seconds"]), 3)
        rec["load_status"] = "ok" if q["status"] == "no activity" else q["status"]
        rec["load_rss_gib"] = rss_gib(proc.pid)
        if run["screenshots"]:
            pg.screenshot(path=str(case_dir / "00_load.png"))
        for i, action in enumerate(case["actions"], 1):
            verb, _, arg = action.partition(":")
            if verb == "wait":
                time.sleep(float(arg or 1))
                continue
            since = pg.evaluate("() => performance.now()")
            sample = {"i": i, "action": action}
            try:
                note = start_action(pg, action)
                if note:
                    sample["note"] = note
                sample.update(wait_quiet(pg, since, run))
            except ActionError as exc:
                sample.update({"seconds": None, "status": f"ERROR: {exc}"})
            sample["rss_gib"] = rss_gib(proc.pid)        # after the action: memory kept
            if server_exited(proc):
                sample["status"] = f"SERVER EXITED ({proc.returncode})"
            rec["samples"].append(sample)
            if run["screenshots"]:
                safe = re.sub(r"[^A-Za-z0-9_.-]+", "_", action)
                pg.screenshot(path=str(case_dir / f"{i:02d}_{safe}.png"))
            if sample["status"] == "TIMEOUT" or sample["status"].startswith("SERVER EXITED"):
                break                     # later times would mislead
        bad = [c for c in console if "PAGEERROR" in c or c.lower().startswith("error")]
        rec["page_errors"] = bad[:20]
    except Exception as exc:              # the browser side failed: keep what was measured
        rec["error"] = f"{type(exc).__name__}: {exc}"
    finally:
        if browser is not None:
            try:
                browser.close()
            except Exception:
                pass
        # What the server logged while it was measured; the stop below
        # (SIGINT) adds the KeyboardInterrupt tracebacks of a normal end.
        log.flush()
        measured = (case_dir / "serve.log").stat().st_size
        rec["peak_mb"] = stop_server(proc, log)
    rec.update(read_server_log(case_dir / "serve.log", measured))
    return rec


# --------------------------------------------------------------------------- #
# Reporting                                                                    #
# --------------------------------------------------------------------------- #

def medians(records: list[dict]) -> dict:
    """``{case: {key: {median, min, max, n, bad}}}``; keys are "startup",
    "load", and "<i>:<action>" (the i-th action, so repeated actions are
    told apart)."""
    out: dict = {}
    for r in records:
        per = out.setdefault(r["case"], {})
        vals = [("startup", r.get("startup") if not r.get("error") else None, "ok"),
                ("load", r.get("load"), r.get("load_status", "ok")),
                ("peak_gib", round(r["peak_mb"] / 1024, 2) if r.get("peak_mb") else None, "ok")]
        vals += [(f"{s['i']}:{s['action']}", s.get("seconds"), s["status"])
                 for s in r["samples"]]
        mem = {"load": r.get("load_rss_gib")}
        mem.update({f"{s['i']}:{s['action']}": s.get("rss_gib") for s in r["samples"]})
        for key, v, status in vals:
            e = per.setdefault(key, {"values": [], "bad": [], "rss": []})
            if v is not None and status == "ok":
                e["values"].append(v)
            elif status != "ok":
                e["bad"].append(status)
            if mem.get(key) is not None:
                e["rss"].append(mem[key])
    for per in out.values():
        for e in per.values():
            v = e.pop("values")
            rss = e.pop("rss")
            e.update({"n": len(v), "median": round(statistics.median(v), 3) if v else None,
                      "min": min(v) if v else None, "max": max(v) if v else None,
                      "rss_gib": round(statistics.median(rss), 2) if rss else None})
    return out


def previous_results(base: Path, current: Path) -> dict | None:
    runs = sorted(p for p in base.glob("*/results.json") if p.parent != current)
    if not runs:
        return None
    try:
        return json.loads(runs[-1].read_text())
    except (OSError, ValueError):
        return None


def summary_lines(meds: dict, records: list[dict], prev: dict | None, flag: float) -> list[str]:
    before = (prev or {}).get("medians", {})
    lines = []
    for case, per in meds.items():
        recs = [r for r in records if r["case"] == case]
        lines.append(f"{case}")
        for key, e in per.items():
            m = e["median"]
            if key == "peak_gib" and m is None:
                continue                           # not measured (e.g. a remote kernel)
            unit = "GiB" if key == "peak_gib" else "s  "
            txt = "      -" if m is None else f"{m:7.2f}"
            rng = "" if m is None or e["n"] < 2 else f"  [{e['min']:.2f} .. {e['max']:.2f}]"
            was = before.get(case, {}).get(key, {}).get("median")
            cmp = ""
            if was and m is not None:
                ch = (m - was) / was
                cmp = f"  was {was:.2f} ({ch:+.0%})" + ("  <<" if abs(ch) > flag else "")
            bad = f"  {', '.join(sorted(set(e['bad'])))}" if e["bad"] else ""
            held = f"  ({e['rss_gib']:.1f} GiB after)" if e.get("rss_gib") is not None else ""
            lines.append(f"  {txt} {unit} {key}{held}{rng}{cmp}{bad}")
        worst = max((r.get("loop_blocked_max", 0.0) for r in recs), default=0.0)
        if worst:
            what = next((r["loop_blocked"][0] for r in recs
                         if r.get("loop_blocked_max") == worst and r.get("loop_blocked")), "")
            lines.append(f"  event loop blocked up to {worst:.1f} s  ({what})")
        tb = sum(r.get("tracebacks", 0) for r in recs)
        if tb:
            lines.append(f"  ** {tb} traceback(s) in serve.log")
        for r in recs:
            if r.get("error"):
                lines.append(f"  ** {Path(r['dir']).name}: {r['error']}")
            for p in r.get("page_errors", [])[:3]:
                lines.append(f"  ** {Path(r['dir']).name}: {p}")
    if prev:
        lines.append(f"(compared with {prev.get('stamp', '?')}; << marks a change over {flag:.0%})")
    else:
        lines.append("(no earlier run in this outdir to compare with)")
    return lines


def git_describe() -> str:
    try:
        return subprocess.run(["git", "-C", str(ROOT), "describe", "--always", "--dirty", "--all"],
                              capture_output=True, text=True, timeout=10).stdout.strip()
    except (OSError, subprocess.SubprocessError):
        return "?"


# --------------------------------------------------------------------------- #
# Main                                                                         #
# --------------------------------------------------------------------------- #

def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0],
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("-c", "--config", help="the setup (default: ./visplot-bench.toml, "
                    f"then this directory's, then {USER_CONFIG})")
    ap.add_argument("--init", action="store_true", help="write a setup to edit, and stop")
    ap.add_argument("-k", action="append", default=[], metavar="TEXT",
                    help="only cases whose names contain TEXT (repeatable)")
    ap.add_argument("--repeat", type=int, help="override [run] repeat")
    ap.add_argument("--list", action="store_true", help="show what would run, and stop")
    args = ap.parse_args(argv)

    if args.init:
        dest = Path(args.config).expanduser() if args.config else Path.cwd() / CONFIG_NAMES[0]
        if dest.exists():
            print(f"{dest} exists; not overwritten")
            return 1
        dest.parent.mkdir(parents=True, exist_ok=True)
        dest.write_text(TEMPLATE)
        print(f"wrote {dest}: edit it, then run python {Path(__file__).name}")
        return 0

    cfg_path = find_config(args.config)
    if cfg_path is None or not cfg_path.is_file():
        print("no setup found: python run_bench.py --init writes one to edit")
        return 2
    cfg = load_config(cfg_path)
    run, env, data = cfg["run"], cfg["env"], cfg["data"]
    if args.repeat is not None:
        run["repeat"] = args.repeat
    cases = [c for c in cfg["cases"] if not args.k or any(k in c["name"] for k in args.k)]

    print(f"setup: {cfg_path}")
    for k, v in data.items():
        print(f"  data {k} = {v}" + ("" if os.path.exists(v) else "   ** does not exist"))
    for k, v in env.items():
        print(f"  {k}={v}")
    plan = []
    for c in cases:
        a, why = case_args(c, data)
        plan.append((c, a, why))
        print(f"{c['name']}: " + (f"SKIP ({why})" if why else
                                  f"{' '.join(a)}\n    {', '.join(c['actions'])}"))
    if args.list:
        print(f"{sum(1 for p in plan if not p[2])} cases x {run['repeat']} repeats")
        return 0
    todo = [p for p in plan if not p[2]]
    if not todo:
        print("nothing to run")
        return 2

    try:
        from playwright.sync_api import sync_playwright
    except ImportError:
        print("Playwright is needed: pip install playwright (then playwright install chromium, "
              "or set chrome = ... in the setup)")
        return 2

    stamp = datetime.now().strftime("%Y%m%d-%H%M%S")
    # Absolute: the server runs in its case directory, and paths given to it
    # (where to write the page's URL) must not depend on its cwd.  A
    # relative outdir is relative to the setup file, like the data paths.
    base = Path(os.path.expanduser(run["outdir"]))
    if not base.is_absolute():
        base = cfg_path.parent / base
    base = base.resolve()
    out = base / stamp
    out.mkdir(parents=True, exist_ok=True)
    (out / "setup.toml").write_text(cfg_path.read_text())
    commit = git_describe()
    print(f"\ncubevis: {commit}\nresults: {out}\n")

    records = []
    n_runs = len(todo) * run["repeat"]
    k = 0
    with sync_playwright() as pw:
        for rep in range(1, run["repeat"] + 1):          # case by case within a repeat:
            for c, a, _ in todo:                         # drift over time spreads evenly
                k += 1
                print(f"[{k}/{n_runs}] {c['name']} #{rep} ...", end=" ", flush=True)
                t0 = time.monotonic()
                r = run_case_once(c, a, {**env, **c["env"]}, run, out / c["name"] / f"r{rep}", pw)
                r["repeat"] = rep
                records.append(r)
                acts = [s.get("seconds") for s in r["samples"]]
                acts_txt = " ".join("-" if s is None else f"{s:.1f}" for s in acts)
                mem = f", peak {r['peak_mb'] / 1024:.1f} GiB" if r.get("peak_mb") else ""
                print(f"{'ERROR' if r.get('error') else 'ok'}  startup {r.get('startup', 0):.1f}"
                      f"  load {r.get('load') or 0:.1f}  actions {acts_txt}"
                      f"  ({time.monotonic() - t0:.0f} s{mem})", flush=True)
                if r.get("error"):                   # say why now, not only in the summary
                    print("    " + str(r["error"]).strip().splitlines()[0][:300], flush=True)
                # Written as it goes: a run stopped part way still has its results.
                (out / "results.json").write_text(json.dumps(
                    {"stamp": stamp, "setup": str(cfg_path), "commit": commit, "run": run,
                     "records": records, "medians": medians(records)}, indent=1))

    meds = medians(records)
    lines = [f"visplot benchmark {stamp}   cubevis {commit}",
             f"viewport {run['viewport'][0]}x{run['viewport'][1]}, {run['repeat']} repeats, "
             f"medians in seconds", ""]
    lines += summary_lines(meds, records, previous_results(base, out), float(run["flag_change"]))
    lines.append("DONE")
    (out / "summary.txt").write_text("\n".join(lines) + "\n")
    print("\n" + "\n".join(lines))
    return 1 if any(r.get("error") for r in records) else 0


if __name__ == "__main__":
    sys.exit(main())
