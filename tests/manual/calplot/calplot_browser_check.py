"""calplot C1b live in a browser (and C1e: Save PNG… against plotfile=, Save my defaults…, Open…): the window (``CalPlotter``) on a table,
served as the task serves it (``cubevis.exe``, the page from a file, a
websocket to Python), driven by Playwright.

    python tests/manual/calplot/calplot_browser_check.py TABLE [TABLE ...]
        [--chrome PATH] [--out DIR]

For each table, one line per check (PASS/FAIL), and screenshots in DIR:

    opens        the type's default view, one cell per antenna, painted on
                 the screen (not only sent: a screenshot of a cell holds
                 the data's colors); the chips
                 say Quantity <view>, SPW all, Ant all.  A type whose first
                 view is one plot (K: delay by antenna) opens to that
                 plot, and the checks below go on from its first grid view
    ant ▶        the toolbar's Ant ▶: the first antenna as a cell opened
                 (one plot, not a grid of one cell): its Flag and Unflag
                 in the toolbar, the click tool not, ◀ Grid shown, its
                 name on the chip and in the status line; ▶ again the
                 second, ◀ back to the first; Esc back to every antenna
    key A        all antennas and windows again
    key →        the next antenna (the keys act on the window), opened
    quantity ▶   the next view of the type: its quantity on the Y axis
                 (a grid), or its plot (one plot)
    cell         a click on a cell opens that antenna alone in one plot
                 (and the view's second quantity below it, if it has one);
                 Ant ▶ steps it there; Esc goes back to the grid, painted
    flag         C2b, in a cell opened: Flag chosen in the plot's toolbar
                 shows the flag bar; a box dragged over a solution and a
                 click on another flag them (pending, gone from the plot);
                 U undoes, Shift+U redoes; Show flagged draws pending flags
                 magenta; Write flags asks first, and Reject writes nothing;
                 Describe pending flags opens a page with both operations
                 and the Python repeating them;
                 Clear empties the list.  The table is not written.
    spw ▶        one window: the status line says which
    options      the View drawer's phase options (C1d): relative to another
                 antenna (the Y axis says so, or the status line says the
                 view's quantity does not depend on it), then the
                 receptors' ratio or difference; the cells painted
    cells        badges (noise), worst first: the first cell is the
                 antenna Python finds worst, with its badge in the corner;
                 the outlined cells are Python's outliers; then "solutions
                 in order" on the time axis; the cells painted (C1d)
    help         the pointer over the Badge control shows its help in the
                 status area, with its \u24d8; ? opens help/cp-badges.html; the
                 Help button help/cp-help.html (window.open recorded, not
                 followed)
    drawer       the Data drawer opens from the rail
    light        Light / Dark: a light page, the cells drawn again; back
    console      no errors in the browser console

Needs playwright and Chrome/Chromium (``--chrome``: an executable or a
macOS ``.app``; without it, the installed Google Chrome) and arcae for a
CASA table.  Exit status 0 if every check passed, 1 if one failed, 5 if
nothing ran (no playwright, a table missing).
"""
from __future__ import annotations

import argparse
import importlib.util
import os
import re
import subprocess
import sys
import time

HERE = os.path.dirname(os.path.abspath(__file__))
ROOT = os.path.abspath(os.path.join(HERE, "..", "..", ".."))

SERVE = r"""
import sys, warnings
warnings.filterwarnings("ignore")
sys.path.insert(0, {root!r})
from cubevis import calplot
print("SERVING", flush=True)
calplot({table!r}, kernel_name={kernel!r})
"""


def chrome_exe(chrome):
    if not chrome:
        return None
    chrome = chrome.rstrip("/")
    if chrome.endswith(".app"):
        name = os.path.basename(chrome)[:-4]
        return os.path.join(chrome, "Contents", "MacOS", name)
    return chrome


MODELS = "[...Bokeh.documents[0]._all_models.values()]"


def check_table(table, a, check) -> None:
    sys.path.insert(0, ROOT)
    from cubevis.toolbox.calplot.reader import CalTableReader
    from cubevis.toolbox.calplot.grid_source import CalGridSource, default_views
    r = CalTableReader.open(table)
    info = r.info()
    views = default_views(info)
    ants = list(info.antennas)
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
    srv = subprocess.Popen([sys.executable, "-c", SERVE.format(root=ROOT, table=table, kernel=a.kernel)],
                           env={**os.environ, "BROWSER": rec, "CUBEVIS_PREFS": "none",
                                "XDG_CONFIG_HOME": os.path.join(out, "config"),
                                # a kernel (--kernel) imports this checkout
                                "PYTHONPATH": ROOT + (os.pathsep + os.environ["PYTHONPATH"]
                                                      if os.environ.get("PYTHONPATH") else "")},
                           stdout=log,
                           stderr=subprocess.STDOUT)
    print(f"== {name}: {info.caltype}, {len(ants)} antennas, {len(info.spws)} windows, "
          f"views {[v.name for v in views]}", flush=True)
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
            ctx = b.new_context(viewport={"width": 1500, "height": 1000})
            pg = ctx.new_page()
            errs = []
            pg.on("console", lambda m: errs.append(m.text[:200]) if m.type == "error" else None)
            pg.on("pageerror", lambda e: errs.append(str(e)[:200]))
            # the busy indicator's comings and goings, from the start (2026-12-20)
            pg.add_init_script("""
                window.__busyLog = [];
                new MutationObserver((ms) => { for (const m of ms) {
                    for (const n of m.addedNodes) if (n.id === '__cv_busy_overlay') window.__busyLog.push('up');
                    for (const n of m.removedNodes) if (n.id === '__cv_busy_overlay') window.__busyLog.push('down');
                } }).observe(document, {childList: true, subtree: true});""")
            pg.goto(url)
            pg.wait_for_function("window.__cvGrid && Object.keys(window.__cvGrid).length > 0 "
                                 "&& window.__cvCalplot", timeout=60000)

            def mark():
                pg.evaluate(f"""() => {{ for (const d of {MODELS})
                    if (d.type === 'Div' && d.text.startsWith('drawn in')) d.text = ''; }}""")

            def wait_panel():
                pg.wait_for_function("(() => { const C = Object.values(window.__cvCalplot || {})[0];"
                                     " return C && C.mode === 'panel' && !window.__cvCalBusy; })()",
                                     timeout=60000)
                pg.wait_for_timeout(300)

            def busy():
                pg.evaluate("() => { window.__cvCalBusy = true; }")

            def panel(i=0):
                """Panel figure *i*: [visible, tips]."""
                return pg.evaluate(f"""(i) => {{
                    const fs = {MODELS}.filter(m => m.type === 'Figure' && m.toolbar.tools.some(t =>
                        t.type === 'HoverTool' && t.tooltips === '@tip{{safe}}'));
                    const f = fs[i]; if (!f) return [false, []];
                    const sc = f.renderers.find(x => x.data_source && 'tip' in x.data_source.data);
                    return [f.visible, [...sc.data_source.data.tip]]; }}""", i)

            def click_cell(label):
                xy = pg.evaluate(f"""(n) => {{
                    const g = {MODELS}.find(m => m.type === 'GridPlot');
                    const f = g.children.map(c => c[0]).find(f => f.title.text.split(' (')[0] === n);
                    const r = Bokeh.index.find_one_by_id(f.id).el.getBoundingClientRect();
                    return [r.left + r.width / 2, r.top + r.height / 2]; }}""", label)
                pg.mouse.click(*xy)

            def painted(label):
                """Distinct colors in a screenshot of the cell of *label*: a
                blank cell has a handful, a drawn one hundreds."""
                box = pg.evaluate(f"""(n) => {{
                    const g = {MODELS}.find(m => m.type === 'GridPlot');
                    const f = g.children.map(c => c[0]).find(f => f.title.text.split(' (')[0] === n);
                    const r = Bokeh.index.find_one_by_id(f.id).el.getBoundingClientRect();
                    return {{x: r.left, y: r.top, width: r.width, height: r.height}}; }}""", label)
                from io import BytesIO
                from PIL import Image
                # a while: a cell being drawn again (a busy server: tabs that
                # Open… opened run beside this one) is blank for a moment
                n = 0
                for _ in range(20):
                    im = Image.open(BytesIO(pg.screenshot(clip=box))).convert("RGB")
                    n = len(im.getcolors(1 << 20) or [])
                    if n > 20:
                        break
                    pg.wait_for_timeout(250)
                return n

            def set_view(i):
                pg.evaluate(f"""(i) => {{ const g = {MODELS}.find(m => m.type === 'RadioGroup');
                    g.active = i; }}""", i)

            def wait_drawn():
                pg.wait_for_function(
                    f"(() => {MODELS}.filter(m => m.type === 'Div')"
                    ".some(d => d.text.startsWith('drawn in')))()", timeout=60000)
                pg.wait_for_timeout(300)
                # and the busy indicator down: until then it takes the clicks
                pg.wait_for_function("!document.getElementById('__cv_busy_overlay')",
                                     timeout=60000)

            def titles():
                return pg.evaluate(f"""() => {{
                    const g = {MODELS}.find(m => m.type === 'GridPlot');
                    return g.children.map(([f, r, c]) => [r, c, f.title.text,
                        (f.renderers.find(x => x.data_source).data_source.data.image[0] || []).length || 0])
                        .sort((a, b) => a[0] - b[0] || a[1] - b[1]); }}""")

            def shown():
                # a cell's title is its antenna, with a note ("W04 (all flagged)")
                return [t[2].split(" (")[0] for t in titles() if t[2].strip()]

            def chip(key_name):
                return pg.evaluate(f"""(n) => {{ const d = {MODELS}.find(m => m.type === 'Div'
                    && (m.tags || [])[0] === n); return d ? d.text.replace(/<[^>]*>/g, '') : null; }}""",
                                   key_name)

            def status():
                return pg.evaluate(f"""(n) => {{ const d = {MODELS}.find(m => m.type === 'Div'
                    && m.text.startsWith('<b>' + n)); return d ? d.text.replace(/<[^>]*>/g, '') : ''; }}""",
                                   name)

            def has_text(t):
                return pg.evaluate(f"""(t) => {MODELS}.some(m =>
                    ['text', 'axis_label'].some(k => typeof m[k] === 'string' && m[k].includes(t)))""", t)

            def click_model(find_js):
                # as a person would: not while the busy indicator is up
                pg.wait_for_function("!document.getElementById('__cv_busy_overlay')",
                                     timeout=120000)
                box = pg.evaluate(f"""() => {{ const m = {MODELS}.find({find_js});
                    const v = Bokeh.index.find_one_by_id(m.id);
                    v.el.scrollIntoView({{block: 'center'}});
                    const r = v.el.getBoundingClientRect();
                    return [r.left + r.width / 2, r.top + r.height / 2]; }}""")
                pg.mouse.click(*box)
                pg.wait_for_timeout(300)

            # a CustomJS's args (a Map in BokehJS, or a plain object)
            ARGS = "const A = (cb) => (cb.args instanceof Map ? Object.fromEntries(cb.args) : (cb.args || {}));"

            def click_toolbar_for(own_js, arg):
                """Click, as a person would, the toolbar button that runs the
                drawer button *own_js* finds (``ms``, ``arg``, ``A``)."""
                xy = pg.evaluate(f"""(arg) => {{ {ARGS}
                    const ms = {MODELS};
                    const cbs = (m) => (m.js_event_callbacks.button_click || m.js_event_callbacks.get?.('button_click') || []);
                    const own = {own_js};
                    const tb = ms.find(m => m.type === 'Button' && cbs(m).some(cb => A(cb).src === own));
                    const v = Bokeh.index.find_one_by_id(tb.id);
                    const r = v.el.getBoundingClientRect();
                    return [r.left + r.width / 2, r.top + r.height / 2]; }}""", arg)
                pg.mouse.click(*xy)

            def toolbar_btn(cbg_labels, d):
                """The toolbar's ◀ (d=-1) or ▶ (d=1) of the stepper whose
                drawer list has *cbg_labels*."""
                click_toolbar_for("""(() => { const [labels, d] = arg;
                    const cbg = ms.find(m => m.type === 'CheckboxGroup'
                        && JSON.stringify(m.labels) === JSON.stringify(labels));
                    return ms.find(m => m.type === 'Button' && cbs(m).some(cb =>
                        A(cb).cbg === cbg && A(cb).d === d)); })()""", [cbg_labels, d])

            def view_btn(d):
                click_toolbar_for("""ms.find(m => m.type === 'Button' && cbs(m).some(cb =>
                    (cb.code || '').includes('C.stepView(' + arg + ')')))""", d)

            gi = next(i for i, v in enumerate(views) if v.layout == "grid")
            chips_ok = lambda v: ((chip("Quantity") or "").endswith(v.name)       # noqa: E731
                                  and (chip("SPW") or "").endswith("all")
                                  and (chip("Ant") or "").endswith("all"))
            if views[0].layout != "grid":
                wait_panel()
                pg.screenshot(path=os.path.join(out, "opens.png"))
                vis, tips = panel(0)
                seen = sorted({t.split()[0] for t in tips})
                ok = vis and seen == sorted(ants) and chips_ok(views[0])
                check("opens", ok, f"one plot: {len(tips)} solutions of {seen}; "
                                   f"chip {chip('Quantity')!r}")
                mark(); set_view(gi); wait_drawn()
            else:
                wait_drawn()
                pg.screenshot(path=os.path.join(out, "opens.png"))
            gv = views[gi]
            src = CalGridSource(r, gv)
            yname0 = src.axis_names()[1]
            s_g = r.read(gv.quantity)
            live = [a for a in range(len(ants)) if (~s_g.flag[s_g.antenna == a]).any()]
            colors = painted(ants[live[0]])
            ok = shown() == ants and has_text(yname0) and chips_ok(gv) and colors > 20
            check("opens" if views[0].layout == "grid" else "grid", ok,
                  f"{shown()}; {yname0!r}; {ants[live[0]]} painted ({colors} colors); "
                  f"chips {chip('Quantity')!r} {chip('SPW')!r} {chip('Ant')!r}")

            def opened_on():
                """The antenna the opened cell shows, with its state: [name or
                None, drilled, ◀ Grid shown, the toolbar's tools shown]."""
                vis, tips = panel(0)
                st = pg.evaluate(f"""() => {{ const C = Object.values(window.__cvCalplot)[0];
                    const f = {MODELS}.filter(m => m.type === 'Figure' && m.toolbar.tools.some(t =>
                        t.type === 'HoverTool' && t.tooltips === '@tip{{safe}}'))[0];
                    const back = {MODELS}.find(m => m.type === 'Button' && m.label === '\u25c0 Grid');
                    return [C.mode === 'panel' && C.drill, back ? back.visible : null,
                            f.toolbar.tools.filter(t => t.visible !== false).map(t =>
                                t.at_pixel_res !== undefined ? (t.flag ? 'Flag' : 'Unflag')
                                : t.type)]; }}""")
                names = {t.split(" ")[0] for t in tips}
                name = next(iter(names)) if vis and len(names) == 1 else None
                return [name] + st

            pg.mouse.move(700, 500)
            busy(); toolbar_btn(ants, 1); wait_panel()
            one = opened_on()
            busy(); toolbar_btn(ants, 1); wait_panel()
            two = opened_on()
            busy(); toolbar_btn(ants, -1); wait_panel()
            back = opened_on()
            pg.screenshot(path=os.path.join(out, "one_antenna.png"))
            tools = one[3]
            # an antenna with no solution unflagged is drawn empty: no name to read
            def same(got, a):
                return got[0] == ants[a] or (got[0] is None and a not in live)
            ok = (same(one, 0) and same(two, 1) and same(back, 0)
                  and one[1] and one[2] and "Flag" in tools and "Unflag" in tools
                  and "TapTool" not in tools
                  and (chip("Ant") or "").endswith(ants[0]) and ants[0] in status())
            mark(); pg.keyboard.press("Escape"); wait_drawn()
            esc = shown()
            ok = ok and esc == ants
            check("ant \u25b6", ok, f"{one[0]} {two[0]} {back[0]} opened {one[1]}, "
                  f"\u25c0 Grid {one[2]}, tools {tools}; chip {chip('Ant')!r}; "
                  f"Esc: {len(esc)} cells")

            pg.mouse.move(700, 500)
            busy(); toolbar_btn(ants, 1); wait_panel()
            mark(); pg.keyboard.press("a"); wait_drawn()
            check("key A", shown() == ants and (chip("Ant") or "").endswith("all"),
                  f"{len(shown())} cells; chip {chip('Ant')!r}")

            busy(); pg.keyboard.press("ArrowRight"); wait_panel()
            right = opened_on()
            check("key \u2192", same(right, 0) and right[1], f"{right[:3]}")
            mark(); pg.keyboard.press("a"); wait_drawn()

            if len(views) > 1:
                nv = views[(gi + 1) % len(views)]
                if nv.layout == "grid":
                    mark(); view_btn(1); wait_drawn()
                    y1 = CalGridSource(r, nv).axis_names()[1]
                    ok = has_text(y1)
                    what = repr(y1)
                else:
                    busy(); view_btn(1); wait_panel()
                    vis, tips = panel(0)
                    ok = vis and len(tips) > 0
                    what = f"one plot, {len(tips)} solutions"
                ok = ok and (chip("Quantity") or "").endswith(nv.name)
                check("quantity \u25b6", ok, f"{what}; chip {chip('Quantity')!r}")
                pg.screenshot(path=os.path.join(out, "view_next.png"))
                mark(); view_btn(-1); wait_drawn()
            else:
                check("quantity \u25b6", True, "one view only")

            # a cell opened, stepped, closed: an antenna with solutions to show
            a1 = live[1] if len(live) > 1 else live[0]
            a2 = (a1 + 1) % len(ants)
            busy(); click_cell(ants[a1]); wait_panel()
            vis, tips = panel(0)
            vis2, tips2 = panel(1)
            pg.screenshot(path=os.path.join(out, "cell.png"))
            ok1 = (vis and tips and all(t.startswith(ants[a1] + " ") for t in tips)
                   and vis2 == bool(gv.also) and (not gv.also or tips2))
            busy(); toolbar_btn(ants, 1); wait_panel()
            _, tips_next = panel(0)
            ok2 = (all(t.startswith(ants[a2] + " ") for t in tips_next)
                   and (bool(tips_next) == (a2 in live)))
            mark(); pg.keyboard.press("Escape"); wait_drawn()
            pg.wait_for_timeout(500)
            back_colors = painted(ants[live[0]])
            ok3 = shown() == ants and back_colors > 20
            check("cell", ok1 and ok2 and ok3,
                  f"{ants[a1]}: {len(tips)} solutions, below {'shown' if vis2 else 'none'}"
                  f" ({len(tips2)}); \u25b6 {len(tips_next)} of {ants[a2]}; "
                  f"Esc: {len(shown())} cells, painted ({back_colors} colors)")

            # C2b: flagging in a cell opened -- a box, a click, undo, redo,
            # pending drawn, Write flags asked and rejected, Clear
            busy(); click_cell(ants[a1]); wait_panel()
            FIG0 = (f"{MODELS}.filter(m => m.type === 'Figure' && m.toolbar.tools.some(t =>"
                    " t.type === 'HoverTool' && t.tooltips === '@tip{safe}'))[0]")

            def screen_pts():
                """The panel's solutions as [x, y] on the screen."""
                return pg.evaluate(f"""() => {{ const f = {FIG0};
                    const v = Bokeh.index.find_one_by_id(f.id);
                    const sc = f.renderers.find(x => x.data_source && 'tip' in x.data_source.data);
                    const d = sc.data_source.data, r = v.canvas_view.el.getBoundingClientRect();
                    const fx = v.frame.x_scale, fy = v.frame.y_scale;
                    return [...d.x].map((x, k) => [r.left + fx.compute(x),
                                                    r.top + fy.compute(d.y[k])]); }}""")

            def flag_reply(act):
                pg.evaluate("() => { window.__cvCalFlagged = undefined; }")
                act()
                pg.wait_for_function("window.__cvCalFlagged !== undefined", timeout=60000)
                pg.wait_for_timeout(300)
                return pg.evaluate("() => window.__cvCalFlagged") or {}

            def strip_shown():
                return pg.evaluate(f"""() => {{ const r = {MODELS}.find(m =>
                    (m.css_classes || []).includes('cv-flag-strip')); return r ? r.visible : null; }}""")

            strip_before = strip_shown()
            pg.evaluate(f"""() => {{ const f = {FIG0};
                f.toolbar.active_drag = f.toolbar.tools.find(t => t.at_pixel_res !== undefined && t.flag === true); }}""")
            pg.wait_for_timeout(300)
            strip_after = strip_shown()
            pts0 = screen_pts()
            n0 = len(pts0)
            fx, fy = pts0[len(pts0) // 2]
            pg.mouse.move(fx - 5, fy - 5)
            r1 = flag_reply(lambda: (pg.mouse.down(), pg.mouse.move(fx + 5, fy + 5, steps=4),
                                     pg.mouse.up()))
            n1 = len(screen_pts())
            pts1 = screen_pts()
            cx, cy = pts1[0]
            r2 = flag_reply(lambda: pg.mouse.click(cx, cy))
            n2 = len(screen_pts())
            pg.mouse.move(700, 500)
            r3 = flag_reply(lambda: pg.keyboard.press("u"))
            r4 = flag_reply(lambda: pg.keyboard.press("Shift+U"))
            pg.keyboard.press("f")
            pg.wait_for_timeout(400)
            busy()
            pg.evaluate(f"""() => {{ {MODELS}.find(m => m.type === 'CheckboxGroup'
                && m.labels[0].startsWith('Show flagged')).active = [0]; }}""")
            wait_panel()
            colors = pg.evaluate(f"""() => {{ const f = {FIG0};
                const sc = f.renderers.find(x => x.data_source && 'tip' in x.data_source.data);
                return [...new Set(sc.data_source.data.color)]; }}""")
            pg.keyboard.press("Escape")                      # the drawer off the plot
            pg.wait_for_timeout(400)
            pg.screenshot(path=os.path.join(out, "flag.png"))
            pg.keyboard.press("f")
            pg.wait_for_timeout(400)
            # Write flags: the confirmation, rejected
            flag_reply(lambda: (pg.evaluate(f"""() => {{ {MODELS}.find(m => m.type === 'Select'
                && m.title === 'Export / commit').value = 'commit'; }}"""),
                click_model("m => m.type === 'Button' && m.label === 'Go'")))
            box_up = pg.evaluate(f"""() => {MODELS}.some(m => m.type === 'Button'
                && m.label === 'Reject' && m.visible)""")
            r7 = flag_reply(lambda: click_model("m => m.type === 'Button' && m.label === 'Reject'"))
            # Describe pending flags: a page in a new tab
            with pg.context.expect_page(timeout=60000) as tab:
                click_model("m => m.type === 'Button' && m.label === 'Describe pending flags'")
            rp = tab.value
            rp.wait_for_function("document.body && document.body.innerText.includes('Repeat these')"
                                 " || document.body.innerText.includes('No pending')",
                                 timeout=60000)
            report = rp.evaluate("() => document.body.innerText")
            rp.screenshot(path=os.path.join(out, "flag-report.png"), full_page=True)
            rp.close()
            described = ("#1 — Flag" in report and "#2 — Flag" in report
                         and "Repeat these flags" in report and "apply_flag_deltas" in report)
            r8 = flag_reply(lambda: click_model("m => m.type === 'Button' && m.label === 'Clear'"))
            busy()
            pg.evaluate(f"""() => {{ {MODELS}.find(m => m.type === 'CheckboxGroup'
                && m.labels[0].startsWith('Show flagged')).active = []; }}""")
            wait_panel()
            pg.keyboard.press("Escape")                      # the drawer
            pg.evaluate(f"""() => {{ const f = {FIG0};
                f.toolbar.active_drag = f.toolbar.tools.find(t => t.type === 'BoxZoomTool'); }}""")
            pg.wait_for_timeout(600)
            ok = (strip_before is False and strip_after is True
                  and r1.get("pending") == 1 and n1 < n0
                  and r2.get("pending") == 2 and n2 < n1
                  and r3.get("pending") == 1 and r4.get("pending") == 2
                  and "#ff00ff" in colors and box_up
                  and "nothing was written" in (r7.get("notify_text") or "") and described
                  and r8.get("pending") == 0)
            check("flag", ok,
                  f"bar {strip_before}→{strip_after}; box: {r1.get('notify_text')!r} "
                  f"({n0}→{n1} drawn); click: {r2.get('pending')} pending ({n2} drawn); "
                  f"U {r3.get('pending')}, Shift+U {r4.get('pending')}; shown flagged "
                  f"{colors}; write asked {box_up}, {r7.get('notify_text')!r}; "
                  f"described {described}; "
                  f"Clear {r8.get('pending')}")
            mark(); pg.keyboard.press("Escape"); wait_drawn()

            spw_labels = pg.evaluate(f"""(ants) => {{ const c = {MODELS}.find(m => m.type === 'CheckboxGroup'
                && JSON.stringify(m.labels) !== JSON.stringify(ants) && m.labels.length > 1
                && /^\\d/.test(m.labels[0])); return c ? c.labels : null; }}""", ants)
            if spw_labels:
                mark(); toolbar_btn(spw_labels, 1); wait_drawn()
                w0 = info.spws[0].id
                ok = f"spw {w0} of {len(info.spws)}" in status()
                check("spw \u25b6", ok, f"{status()!r}")
                mark(); pg.keyboard.press("a"); wait_drawn()
            else:
                check("spw \u25b6", True, "one window only")

            # the phase options: another antenna as the reference, then the pair
            from cubevis.toolbox.calplot.reader import REREFERENCED
            mark()
            pg.evaluate(f"""() => {{ const s = {MODELS}.find(m => m.type === 'Select'
                && m.title === 'Relative to'); s.value = '1'; }}""")
            wait_drawn()
            st = status()
            if gv.quantity in REREFERENCED:
                ok = f"relative to {ants[1]}" in st and has_text("\u2212 " + ants[1])
            else:
                ok = "phase-like quantities only" in st
            ok = ok and painted(ants[live[0]]) > 20
            detail = st
            if len(info.receptors) > 1:
                mark()
                pg.evaluate(f"""() => {{ const b = {MODELS}.find(m => m.type === 'RadioButtonGroup'
                    && m.labels[0] === 'Each receptor'); b.active = 1; }}""")
                wait_drawn()
                st = status()
                pair = "/".join(list(info.polarization or info.receptors)[:2])
                ok = ok and pair in st and painted(ants[live[0]]) > 20
                detail += f" | {st}"
                pg.screenshot(path=os.path.join(out, "options.png"))
                mark()
                pg.evaluate(f"""() => {{ const b = {MODELS}.find(m => m.type === 'RadioButtonGroup'
                    && m.labels[0] === 'Each receptor'); b.active = 0; }}""")
                wait_drawn()
            mark()
            pg.evaluate(f"""() => {{ const s = {MODELS}.find(m => m.type === 'Select'
                && m.title === 'Relative to'); s.value = ''; }}""")
            wait_drawn()
            check("options", ok and "relative to" not in status(), detail)

            # cells: badges, worst first, outlines; solutions in order
            exp = CalGridSource(r, gv, stat="noise", worst_first=True)
            want_first = ants[exp.antennas[0]]
            want_badge = exp.badge(exp.antennas[0])
            want_out = sorted(ants[a] for a in exp._outliers)
            mark()
            pg.evaluate(f"""() => {{ const ms = {MODELS};
                ms.find(m => m.type === 'Select' && m.title === 'Badge').value = 'noise';
                ms.find(m => m.type === 'CheckboxGroup' && m.labels[0].startsWith('Worst first'))
                  .active = [0]; }}""")
            wait_drawn()
            got = pg.evaluate(f"""() => {{
                const g = {MODELS}.find(m => m.type === 'GridPlot');
                return g.children.map(([f, r, c]) => [r, c, f.title.text.split(' (')[0],
                    (f.center.find(a => a.type === 'Label') || {{}}).text || '',
                    f.outline_line_width > 1]).sort((a, b) => a[0] - b[0] || a[1] - b[1]); }}""")
            got = [g for g in got if g[2].strip()]
            out_cells = sorted(g[2] for g in got if g[4])
            pg.screenshot(path=os.path.join(out, "cells.png"))
            ok = (got and got[0][2] == want_first and got[0][3] == want_badge
                  and out_cells == want_out and painted(got[0][2]) > 20)

            # C1e1, C1e2: the window's Save PNG… (its own row: the pattern,
            # This page, Save), and the same page written with no window
            # (calplot(plotfile=...)) at the cell size the browser measured:
            # the same pixels, badges, outlines, order and heading included
            st = pg.evaluate("() => Object.values(window.__cvGrid)[0].state()")
            pattern = os.path.join(out, "{table}-plots", "{view}-page{page}.png")
            pg.keyboard.press("v")
            pg.wait_for_timeout(400)
            click_model("m => m.type === 'Button' && m.label === 'Save PNG\u2026'")
            pg.evaluate(f"""(p) => {{ const ms = {MODELS};
                ms.find(m => m.type === 'TextInput' && m.title.startsWith('File name')).value = p;
                window.__cvCalSaved = undefined; }}""", pattern)
            click_model("m => m.type === 'Button' && (m.tags || []).includes('calplot-save-png')")
            pg.wait_for_function("window.__cvCalSaved !== undefined", timeout=60000)
            resp = pg.evaluate("() => window.__cvCalSaved")
            note = pg.evaluate(f"""() => {{ const d = {MODELS}.find(m => m.type === 'Div'
                && (m.text || '').includes('Saved ')); return d ? d.text : ''; }}""")
            from cubevis.toolbox.calplot.cal_plotter import CalPlotter
            from cubevis.toolbox.calplot.export import view_slug
            want = os.path.join(out, name + "-plots", view_slug(gv.name) + "-page01.png")
            saved = (resp or {}).get("paths", [None])[0]
            head = CalPlotter(table, view=gv.name, badge="noise", worst_first=True,
                              prefs=False).export_png(
                os.path.join(out, "plotfile.png"), exprange="current",
                size=tuple(st["frame"]), rows=st["rows"], cols=st["cols"])
            import numpy as np
            from PIL import Image
            same, detail_png = False, f"Save PNG\u2026: {resp!r}"
            if saved == want and os.path.exists(saved):
                pa = np.asarray(Image.open(saved).convert("RGBA"))
                pb = np.asarray(Image.open(head).convert("RGBA"))
                same = pa.shape == pb.shape and np.array_equal(pa, pb)
                detail_png = (f"{os.path.relpath(saved, out)} and plotfile "
                              f"{pb.shape[1]}x{pb.shape[0]}, {st['shownRows']}x{st['shownCols']} "
                              f"cells of {st['frame'][0]}x{st['frame'][1]}: "
                              + ("the same pixels" if same else
                                 f"{int((pa != pb).any(-1).sum()) if pa.shape == pb.shape else 'other size'}"
                                 " pixels differ"))
            check("pngs", same and saved in note, detail_png)

            # C1e2: Save my defaults…, into a file of this check's
            prefs_file = os.path.join(out, "prefs.json")
            if os.path.exists(prefs_file):
                os.unlink(prefs_file)
            click_model("m => m.type === 'Button' && m.label === 'Save my defaults\u2026'")
            pg.evaluate(f"""(p) => {{ const ms = {MODELS};
                ms.find(m => m.type === 'TextInput' && m.title === 'Save to').value = p;
                window.__cvCalPrefs = undefined; }}""", prefs_file)
            click_model("m => m.type === 'Button' && (m.tags || []).includes('calplot-save-prefs')")
            pg.wait_for_function("window.__cvCalPrefs !== undefined", timeout=60000)
            presp = pg.evaluate("() => window.__cvCalPrefs") or {}
            import json
            data = json.load(open(prefs_file)) if os.path.exists(prefs_file) else {}
            pg.screenshot(path=os.path.join(out, "save_rows.png"))
            pg.keyboard.press("Escape")
            pg.mouse.move(700, 500)
            ok = (presp.get("status") == "ok" and data.get("calplot") == {"png": pattern}
                  and "prefs=" in presp.get("message", ""))
            check("defaults", ok, f"{presp.get('message', presp)!r}; file: {data.get('calplot')}")
            # C1e4: Open… -- another table of this folder, in a new tab: the
            # list shows the folder (read where the table is), the new tab is
            # asked of the browser and paints its grid
            pg.mouse.move(700, 500)
            pg.keyboard.press("d")
            pg.wait_for_timeout(400)
            if os.path.exists(url_file):
                os.unlink(url_file)
            pg.evaluate("() => { window.__cvOpenReply = undefined; }")
            click_model("m => m.type === 'Button' && m.label === 'Open\u2026'")
            pg.wait_for_function(f"""() => {{ const l = {MODELS}.find(m => m.type === 'MultiSelect');
                return l && l.options.length > 0; }}""", timeout=60000)
            opts = pg.evaluate(f"() => {MODELS}.find(m => m.type === 'MultiSelect').options")
            here = os.path.abspath(table)
            others = [o[0].split("|", 1)[1] for o in opts
                      if o[0].startswith("caltable|") and o[0].split("|", 1)[1] != here]
            if not others:
                check("open", True, "no other table in the folder: not tried")
            else:
                target = others[0]
                pg.evaluate(f"""(p) => {{ {MODELS}.find(m => m.type === 'TextInput'
                    && m.title === 'Open in a new tab').value = p; }}""", target)
                click_model("m => m.type === 'Button' && (m.tags || []).includes('calplot-open')")
                pg.wait_for_timeout(150)
                pg.screenshot(path=os.path.join(out, "opening.png"))      # busy, while it opens
                t0 = time.time()
                while not os.path.exists(url_file) and time.time() - t0 < 120:
                    time.sleep(0.2)
                new_url = open(url_file).read().strip() if os.path.exists(url_file) else ""
                # the reply as the page had it (the line under the plots may
                # show a hover's text by now)
                pg.wait_for_function("window.__cvOpenReply !== undefined", timeout=180000)
                note = (pg.evaluate("() => window.__cvOpenReply") or {}).get("message", "")
                new_status, painted_new = "", 0
                if new_url and new_url != url:
                    pg2 = ctx.new_page()
                    pg2.goto(new_url)
                    pg2.wait_for_function("window.__cvGrid && Object.keys(window.__cvGrid).length"
                                          " > 0 && window.__cvCalplot", timeout=60000)
                    pg2.wait_for_timeout(1500)
                    new_status = pg2.evaluate(f"""() => {{ const d = {MODELS}.find(m => m.type === 'Div'
                        && (m.text || '').includes(' \u00b7 ')); return d ? d.text : ''; }}""")
                    pg2.screenshot(path=os.path.join(out, "opened_tab.png"))
                    painted_new = len({tuple(px) for px in
                                       np.asarray(Image.open(os.path.join(out, "opened_tab.png"))
                                                  .convert("RGB")).reshape(-1, 3)[::97]})
                    pg2.close()
                base = os.path.basename(target)
                ok = (f"Opened {base} in a new tab" in note and base in new_status and painted_new > 20)
                n_tables = sum(o[0].startswith("caltable|") for o in opts)
                n_ms = sum(o[0].startswith(("msv2|", "msv4|")) for o in opts)
                check("open", ok, f"list: {n_tables} tables, {n_ms} MSs; {note!r}; new tab: "
                      f"{re.sub('<[^>]+>', '', new_status)[:60]!r}, {painted_new} colors")
                ms_paths = [o[0].split("|", 1)[1] for o in opts
                            if o[0].startswith(("msv2|", "msv4|"))]
                if ms_paths:
                    # a measurement set: visplot, in a new tab
                    os.unlink(url_file)
                    pg.evaluate("() => { window.__cvOpenReply = undefined; }")
                    pg.evaluate("() => { window.__cvOpenMsDir = undefined; }")
                    pg.evaluate(f"""(p) => {{ {MODELS}.find(m => m.type === 'TextInput'
                        && m.title === 'Open in a new tab').value = p; }}""", ms_paths[0])
                    if not pg.evaluate(f"""() => {MODELS}.find(m => m.type === 'Button'
                            && (m.tags || []).includes('calplot-open')) !== undefined"""):
                        raise AssertionError("no Open button")
                    # the row closed after the first open: open it again
                    click_model("m => m.type === 'Button' && m.label === 'Open\u2026'")
                    pg.evaluate(f"""(p) => {{ {MODELS}.find(m => m.type === 'TextInput'
                        && m.title === 'Open in a new tab').value = p; }}""", ms_paths[0])
                    click_model("m => m.type === 'Button' && (m.tags || []).includes('calplot-open')")
                    t0 = time.time()
                    while not os.path.exists(url_file) and time.time() - t0 < 180:
                        time.sleep(0.3)
                    vurl = open(url_file).read().strip() if os.path.exists(url_file) else ""
                    pg.wait_for_function("window.__cvOpenReply !== undefined", timeout=180000)
                    vnote = (pg.evaluate("() => window.__cvOpenReply") or {}).get("message", "")
                    vcolors = 0
                    if vurl:
                        pg3 = ctx.new_page()
                        pg3.goto(vurl)
                        pg3.wait_for_function("window.Bokeh && Bokeh.documents.length > 0",
                                              timeout=60000)
                        pg3.wait_for_timeout(4000)
                        pg3.screenshot(path=os.path.join(out, "opened_visplot.png"))
                        vcolors = len({tuple(px) for px in
                                       np.asarray(Image.open(os.path.join(out, "opened_visplot.png"))
                                                  .convert("RGB")).reshape(-1, 3)[::97]})
                        pg3.close()
                    mb = os.path.basename(ms_paths[0])
                    check("open MS", f"Opened {mb} in visplot, in a new tab" in vnote
                          and vcolors > 20, f"{vnote!r}; visplot tab {vcolors} colors")
            pg.keyboard.press("Escape")
            pg.mouse.move(700, 500)
            if a.kernel:
                where = pg.evaluate(f"""() => {{ const d = {MODELS}.find(m => m.type === 'Div'
                    && (m.text || '').includes('read on ')); return d ? d.text : null; }}""")
                check("remote", bool(where) and f"(kernel {a.kernel})" in where,
                      f"Data drawer: {(where or '').split('<br>')[-1]!r}")
            detail = (f"first {got[0][2] if got else None} {got[0][3] if got else ''!r} "
                      f"(want {want_first} {want_badge!r}); outlined {out_cells} "
                      f"(want {want_out})")
            if gv.x == "time":
                mark()
                pg.evaluate(f"""() => {{ const b = {MODELS}.find(m => m.type === 'RadioButtonGroup'
                    && m.labels[0] === 'Clock time'); b.active = 1; }}""")
                wait_drawn()
                ok = ok and has_text("Solution, in time order") and painted(got[0][2]) > 20
                detail += "; solutions in order"
                pg.screenshot(path=os.path.join(out, "solutions.png"))
                mark()
                pg.evaluate(f"""() => {{ const b = {MODELS}.find(m => m.type === 'RadioButtonGroup'
                    && m.labels[0] === 'Clock time'); b.active = 0; }}""")
                wait_drawn()
            mark()
            pg.evaluate(f"""() => {{ const ms = {MODELS};
                ms.find(m => m.type === 'Select' && m.title === 'Badge').value = '';
                ms.find(m => m.type === 'CheckboxGroup' && m.labels[0].startsWith('Worst first'))
                  .active = []; }}""")
            wait_drawn()
            check("cells", ok and shown() == ants, detail)

            # help: hover, ?, the Help button
            pg.evaluate("""() => { window.__opened = [];
                window.open = (u, n) => { window.__opened.push(u); return {focus() {}}; }; }""")
            pg.keyboard.press("v")
            pg.wait_for_timeout(500)
            box = pg.evaluate(f"""() => {{
                const s = {MODELS}.find(m => m.type === 'Select' && m.title === 'Badge');
                const v = Bokeh.index.find_one_by_id(s.id);
                v.el.scrollIntoView({{block: 'center'}});
                const r = v.el.getBoundingClientRect();
                return [r.left + r.width / 2, r.top + r.height / 2]; }}""")
            pg.mouse.move(box[0] - 30, box[1])
            pg.mouse.move(*box)
            pg.wait_for_timeout(400)
            shown_help = pg.evaluate(f"""() => {{
                const d = {MODELS}.find(m => m.type === 'Div' && m.visible
                    && (m.tags || []).some(t => t && t.cv_help === 'cp-badges'));
                return d ? d.text.replace(/<[^>]*>/g, '') : null; }}""")
            # its \u24d8: window.help_text.CUE_JS puts a .cv-info box in the
            # help Div's shadow root
            cue = pg.evaluate(f"""() => {{
                const d = {MODELS}.find(m => m.type === 'Div' && m.visible
                    && (m.tags || []).some(t => t && t.cv_help === 'cp-badges'));
                const v = d && Bokeh.index.find_one_by_id(d.id);
                return !!(v && v.shadow_el && v.shadow_el.querySelector('.cv-info')); }}""")
            pg.keyboard.press("?")
            pg.wait_for_timeout(300)
            pg.screenshot(path=os.path.join(out, "help.png"))
            pg.mouse.move(700, 500)
            pg.keyboard.press("Escape")
            pg.wait_for_timeout(300)
            hb = pg.evaluate(f"""() => {{
                const b = {MODELS}.find(m => m.type === 'Button' && m.label === '? Help');
                const r = Bokeh.index.find_one_by_id(b.id).el.getBoundingClientRect();
                return [r.left + r.width / 2, r.top + r.height / 2]; }}""")
            pg.mouse.click(*hb)
            pg.wait_for_timeout(300)
            opened = pg.evaluate("() => window.__opened")
            ok = (shown_help is not None and shown_help.startswith("Badge") and cue
                  and len(opened) == 2 and opened[0].endswith("help/cp-badges.html")
                  and opened[1].endswith("help/cp-help.html"))
            check("help", ok, f"{(shown_help or '')[:50]!r}\u2026; \u24d8 {cue}; opened {opened}")

            pg.keyboard.press("d")
            pg.wait_for_timeout(400)
            vis = pg.evaluate(f"""() => {{ const c = {MODELS}.find(m => (m.css_classes || []).includes('cv-sidebar'));
                return c ? c.visible : null; }}""")
            pg.screenshot(path=os.path.join(out, "data_drawer.png"))
            check("drawer", vis is True, f"drawer visible: {vis}")
            pg.keyboard.press("v")
            pg.wait_for_timeout(400)
            pg.screenshot(path=os.path.join(out, "view_drawer.png"))
            pg.keyboard.press("Escape")

            mark()
            pg.evaluate(f"""() => {{ const t = {MODELS}.find(m => m.type === 'Toggle'
                && /Light|Dark/.test(m.label)); t.active = !t.active; }}""")
            wait_drawn()
            bg = pg.evaluate("() => getComputedStyle(document.body).backgroundColor")
            pg.screenshot(path=os.path.join(out, "light.png"))
            ok_light = bg in ("rgb(255, 255, 255)",)
            mark()
            pg.evaluate(f"""() => {{ const t = {MODELS}.find(m => m.type === 'Toggle'
                && /Light|Dark/.test(m.label)); t.active = !t.active; }}""")
            wait_drawn()
            bg2 = pg.evaluate("() => getComputedStyle(document.body).backgroundColor")
            check("light", ok_light and bg2 != bg, f"light {bg}, dark again {bg2}")
            # the busy indicator: up for the requests to Python (views,
            # selections, options, theme, saving, Open…), and down again
            # with nothing left counted -- never stuck over the window
            pg.wait_for_timeout(600)
            blog = pg.evaluate("() => window.__busyLog")
            left = pg.evaluate("() => [window.__cvBusyN || 0, "
                               "!!document.getElementById('__cv_busy_overlay')]")
            ups = blog.count("up")
            # held up, its style is left alone (2026-12-21: rewritten every 200 ms
            # before, and on macOS the spinner came and went); a resize places
            # it again, once
            pg.evaluate("""() => {
                window.__cvSetBusy(true);
                const ov = document.getElementById('__cv_busy_overlay');
                window.__styleWrites = 0;
                window.__styleMO = new MutationObserver(ms => { window.__styleWrites += ms.length; });
                window.__styleMO.observe(ov, {attributes: true, attributeFilter: ['style']}); }""")
            pg.wait_for_timeout(1500)
            still = pg.evaluate("() => window.__styleWrites")
            vp = pg.viewport_size
            pg.set_viewport_size({"width": vp["width"] - 40, "height": vp["height"]})
            pg.wait_for_timeout(300)
            churn = pg.evaluate("""() => { window.__styleMO.disconnect();
                const ov = document.getElementById('__cv_busy_overlay');
                const r = ov.getBoundingClientRect();
                const covers = r.left <= 0 && r.top <= 0 && r.right >= innerWidth
                               && r.bottom >= innerHeight;
                const out = [window.__styleWrites, getComputedStyle(ov).cursor, covers];
                window.__cvSetBusy(false); return out; }""")
            churn = [still, churn[0] - still, churn[1], churn[2]]
            pg.set_viewport_size(vp)
            pg.wait_for_function("!document.getElementById('__cv_busy_overlay')", timeout=10000)
            check("busy", ups >= 5 and blog.count("down") == ups and left == [0, False]
                  and churn[0] == 0 and churn[2] == "progress" and churn[3],
                  f"up {ups} times, down {blog.count('down')}; now count {left[0]}, "
                  f"overlay {'up' if left[1] else 'gone'}; held 1.5 s: {churn[0]} style "
                  f"writes; after a resize {churn[1]}, "
                  f"{'the whole window' if churn[3] else 'NOT the whole window'}; cursor {churn[2]}")
            check("console", not errs, "; ".join(errs[:3]))
            b.close()
    finally:
        srv.terminate()
        try:
            srv.wait(timeout=10)
        except Exception:                                      # noqa: BLE001
            srv.kill()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("tables", nargs="+")
    ap.add_argument("--chrome", default=None)
    ap.add_argument("--kernel", default=None,
                    help="read the tables on this Jupyter kernel (C1e3: 'python3' is one on "
                         "this computer); the pngs step then compares the window's Save PNG\u2026 "
                         "with a local plotfile=")
    ap.add_argument("--out", default=os.path.join(os.getcwd(), "calplot_browser_check"))
    a = ap.parse_args(argv)
    if importlib.util.find_spec("playwright") is None:
        print("playwright is not installed: nothing run")
        return 5
    missing = [t for t in a.tables if not os.path.exists(t)]
    if missing:
        print(f"no such table: {missing[0]}: nothing run")
        return 5
    results = []

    def check(what, ok, detail=""):
        results.append(bool(ok))
        print(f"{'PASS' if ok else 'FAIL'}  {what:<12} {detail}", flush=True)

    for t in a.tables:
        check_table(t, a, check)
    print(f"{sum(results)} of {len(results)} passed; screenshots in {a.out}")
    return 0 if all(results) else 1


if __name__ == "__main__":
    sys.exit(main())
