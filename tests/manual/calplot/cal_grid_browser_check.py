"""calplot C1a live in a browser: a calibration table as a grid of antennas
(``CalGridSource`` in a ``GridApp``), served as the applications are
(``cubevis.exe``, the page from a file, a websocket to Python), driven by
Playwright.

    python tests/manual/calplot/cal_grid_browser_check.py TABLE [TABLE ...]
        [--view N] [--chrome PATH] [--out DIR]

For each table, its default view (``--view``: another of
``grid_views``), one line per check (PASS/FAIL), and screenshots in
DIR:

    cells        one cell per antenna, titled by its name; every antenna
                 with solutions drawn, the rest noted
    y axis       the quantity and its unit on the Y axis ("Delay (ns)")
    probe        the cursor over a cell names that antenna, a receptor,
                 a window and a value in the axis's unit
    per cell     per-cell scale draws every cell again at its own range
    save         Save PNG downloads the page
    console      no errors in the browser console

Needs playwright and Chrome/Chromium (``--chrome``: an executable or a
macOS ``.app``; without it, the installed Google Chrome) and arcae for a
CASA table.
"""
from __future__ import annotations

import argparse
import math
import os
import subprocess
import sys
import tempfile
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))

SERVE = r"""
import os, sys, warnings
warnings.filterwarnings("ignore")
sys.path.insert(0, {root!r})
from uuid import uuid4
from cubevis import exe
from cubevis.toolbox.gridplot.grid_app import GridApp
from cubevis.toolbox.calplot.reader import CalTableReader
from cubevis.toolbox.calplot.grid_source import CalGridSource, grid_views
r = CalTableReader.open({table!r})
src = CalGridSource(r, grid_views(r.info())[{view}])
app = GridApp(src, rows={rows}, cols={cols}, pool=(6, 6), title="calplot grid check")
ctx = exe.Context(exe.Mode.SYNC)
ui, task = app(ctx, uuid4())
ui.show()
print("SERVING", flush=True)
ctx.execute(task, uuid4())
"""


def chrome_exe(chrome):
    if not chrome:
        return None
    chrome = chrome.rstrip("/")
    if chrome.endswith(".app"):
        name = os.path.basename(chrome)[:-4]
        return os.path.join(chrome, "Contents", "MacOS", name)
    return chrome


def check_table(table, view, a, check) -> None:
    sys.path.insert(0, ROOT)
    from cubevis.toolbox.calplot.reader import CalTableReader
    from cubevis.toolbox.calplot.grid_source import CalGridSource, grid_views
    r = CalTableReader.open(table)
    src = CalGridSource(r, grid_views(r.info())[view])
    labels = list(src.labels())
    xname, yname = src.axis_names()
    n = len(labels)
    cols = min(4, n)
    rows = math.ceil(n / cols)
    name = os.path.basename(table.rstrip("/"))
    out = os.path.join(a.out, name)
    os.makedirs(out, exist_ok=True)
    url_file = os.path.join(out, "url.txt")
    if os.path.exists(url_file):
        os.unlink(url_file)
    rec = os.path.join(out, "record_url.sh")
    with open(rec, "w") as f:
        f.write(f'#!/bin/sh\necho "$1" > {url_file}\n')
    os.chmod(rec, 0o755)
    log = open(os.path.join(out, "serve.log"), "w")
    srv = subprocess.Popen([sys.executable, "-c", SERVE.format(root=ROOT, table=table, view=view,
                                                              rows=rows, cols=cols)],
                           env={**os.environ, "BROWSER": rec}, stdout=log, stderr=subprocess.STDOUT)
    print(f"== {name}: {src.view.name} ({xname} / {yname}), {n} antennas", flush=True)
    try:
        t0 = time.time()
        while not os.path.exists(url_file):
            if srv.poll() is not None or time.time() - t0 > 120:
                print(open(os.path.join(out, "serve.log")).read()[-3000:])
                raise SystemExit("server did not start")
            time.sleep(0.2)
        url = open(url_file).read().strip()
        from playwright.sync_api import sync_playwright
        with sync_playwright() as p:
            kw = {"executable_path": chrome_exe(a.chrome)} if a.chrome else {"channel": "chrome"}
            b = p.chromium.launch(args=["--no-sandbox", "--allow-file-access-from-files"], **kw)
            ctx = b.new_context(viewport={"width": 1500, "height": 1150}, accept_downloads=True)
            pg = ctx.new_page()
            errs = []
            pg.on("console", lambda m: errs.append(m.text[:200]) if m.type == "error" else None)
            pg.on("pageerror", lambda e: errs.append(str(e)[:200]))
            pg.goto(url)
            pg.wait_for_function("window.__cvGrid && Object.keys(window.__cvGrid).length > 0",
                                 timeout=60000)

            def wait_drawn():
                pg.wait_for_function(
                    "(() => { const t = [...Bokeh.documents[0]._all_models.values()]"
                    ".filter(m => m.type === 'Div').map(d => d.text);"
                    " return t.some(x => x.startsWith('drawn in')); })()", timeout=60000)
                pg.wait_for_timeout(300)

            def set_status_marker():
                pg.evaluate("""() => { for (const d of Bokeh.documents[0]._all_models.values())
                    if (d.type === 'Div' && d.text.startsWith('drawn in')) d.text = ''; }""")

            def cells():
                return pg.evaluate("""() => {
                    const g = [...Bokeh.documents[0]._all_models.values()].find(m => m.type === 'GridPlot');
                    return g.children.map(([f, r, c]) => {
                        const rr = f.renderers.find(x => x.data_source);
                        const im = rr.data_source.data.image[0];
                        return [r, c, f.title.text, im ? (im.length || 0) : 0,
                                f.left.filter(x => x.visible).map(x => x.axis_label || '').join('|')]; }); }""")

            def cell_xy(slot_r, slot_c, fx=0.5, fy=0.5):
                return pg.evaluate("""([r, c, fx, fy]) => {
                    const g = [...Bokeh.documents[0]._all_models.values()].find(m => m.type === 'GridPlot');
                    const f = g.children.find(([f, rr, cc]) => rr === r && cc === c)[0];
                    const v = Bokeh.index.find_one_by_id(f.id);
                    const rc = v.el.getBoundingClientRect(), fb = v.frame.bbox;
                    return [rc.left + fb.left + fb.width * fx, rc.top + fb.top + fb.height * fy]; }""",
                                   [slot_r, slot_c, fx, fy])

            def click_button(label):
                pg.evaluate("""(l) => { const b = [...Bokeh.documents[0]._all_models.values()]
                    .find(m => m.type === 'Button' && m.label === l);
                    for (const cb of b.js_event_callbacks['button_click']) cb.execute(b); }""", label)

            def select(title, value):
                pg.evaluate("""([t, v]) => { const s = [...Bokeh.documents[0]._all_models.values()]
                    .find(m => m.type === 'Select' && m.title === t); s.value = v; }""", [title, value])

            wait_drawn()
            pg.screenshot(path=os.path.join(out, "page1.png"))
            # a cell's title is its antenna, with a note when it is empty
            # ("W04 (all flagged)")
            cs = [[r_, c_, t.split(" (")[0], *rest] for r_, c_, t, *rest in sorted(cells())]
            titles = [c[2] for c in cs]
            empty = {labels[i] for i, rp in enumerate(src.render(range(n), src.extent(), (40, 30)))
                     if rp.image is None}
            drawn = all((c[3] > 1) == (c[2] not in empty) for c in cs[:n])
            check("cells", titles[:n] == labels and all(t.strip() == "" for t in titles[n:]) and drawn,
                  f"{titles[:n]}" + (f"; noted: {sorted(empty)}" if empty else ""))
            # the axis names are the grid's own models (a Title, an axis
            # label or a Div): any of them showing the name
            found = pg.evaluate("""(n) => [...Bokeh.documents[0]._all_models.values()].some(m =>
                ['text', 'axis_label'].some(k => typeof m[k] === 'string' && m[k].includes(n)))""",
                                yname)
            check("y axis", found, f"{yname!r}")

            # a cell with something drawn in it
            live = [c for c in cs[:n] if c[2] not in empty]
            pr, pc, plabel = (live[1] if len(live) > 1 else live[0])[:3]
            x, y = cell_xy(pr, pc, 0.45, 0.5)
            pg.mouse.move(x - 5, y)
            pg.mouse.move(x, y, steps=3)
            pg.wait_for_timeout(600)
            text = pg.evaluate("""(a) => [...Bokeh.documents[0]._all_models.values()]
                .filter(m => m.type === 'Div').map(d => d.text).find(t => t.startsWith(a + ' '))""",
                               plabel)
            unit = yname.rsplit("(", 1)[-1].rstrip(")") if "(" in yname else ""
            ok = bool(text) and " spw " in text and (not unit or unit.split()[-1][-1:] in text)
            check("probe", ok, f"{text!r}")

            set_status_marker(); select("Scale", "per cell"); wait_drawn()
            cs2 = [[r_, c_, t.split(" (")[0], *rest] for r_, c_, t, *rest in sorted(cells())]
            check("per cell", all((c[3] > 1) == (c[2] not in empty) for c in cs2[:n]),
                  "every cell drawn at its own range")
            pg.screenshot(path=os.path.join(out, "per_cell.png"))
            set_status_marker(); select("Scale", "common"); wait_drawn()

            with pg.expect_download(timeout=60000) as dl:
                click_button("Save PNG")
            path = os.path.join(out, dl.value.suggested_filename)
            dl.value.save_as(path)
            ok = os.path.getsize(path) > 10000 and open(path, "rb").read(8) == b"\x89PNG\r\n\x1a\n"
            check("save", ok, f"{dl.value.suggested_filename}, {os.path.getsize(path) // 1024} KB")
            check("console", not errs, "; ".join(errs[:3]))
            b.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except Exception:
            srv.kill()
        log.close()


def main() -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("tables", nargs="+")
    ap.add_argument("--view", type=int, default=0)
    ap.add_argument("--chrome", default=os.environ.get("CHROME"))
    ap.add_argument("--out", default=os.path.join(tempfile.gettempdir(), "cal_grid_check"))
    a = ap.parse_args()
    import importlib.util
    if importlib.util.find_spec("playwright") is None:
        print("playwright is not installed: nothing run")
        return 5                                   # pytest's "no tests ran"
    missing = [t for t in a.tables if not os.path.exists(t)]
    if missing:
        print(f"no such table: {', '.join(missing)}; nothing run")
        return 5
    results = []

    def check(name, ok, detail=""):
        results.append(ok)
        print(f"{'PASS' if ok else 'FAIL'}  {name:10s} {detail}", flush=True)

    for t in a.tables:
        check_table(os.path.abspath(t), a.view, a, check)
    n_fail = results.count(False)
    print(f"{len(results) - n_fail} of {len(results)} passed; screenshots in {a.out}")
    return 1 if n_fail else 0


if __name__ == "__main__":
    sys.exit(main())
