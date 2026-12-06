'''The companion output: what a saved notebook shows where an app's GUI was
(notebook_state_design.md, case B) -- shared by visplot / vispanel and
iclean (2026-12-06; until then all of it was in visplot's
``visibility_plotter.py``).

``Showable.set_companion`` displays it just before the GUI, with a
``display_id``; the app keeps it current with ``update_display``: a state JSON
(``COMPANION_MIME``, the app's own content), the last picture of the GUI as
``image/png`` and as captioned HTML.  While a page of the app talks to its
kernel, a style rule hides it (``COMPANION_PAGE_JS``: ``hideCompanion``);
opened without the app (no kernel, a new one, GitHub, nbviewer), the picture
is what shows, and the dead GUI under it is hidden (``hideStaleGui``); when
the session ends under a page that was using it (iclean's Stop, the kernel
gone), the picture takes the GUI's place the same way
(``showCompanionInstead``, 2026-12-06) -- the kernel going away included,
which the notebook bridge reports (``cubevis-kernel-ended``), and visplot's
``close()`` (``ids['closed']`` on the page's control comm).

Page side: ``CAPTURE_PNG_JS`` takes the picture -- the visible figures of a
shown area, each exported by BokehJS, composited at their places.
'''

import datetime
import html as _html
import logging

log = logging.getLogger(__name__)

COMPANION_MIME = "application/vnd.cubevis.state+json"
COMPANION_PNG_MAX = 4 * 1024 * 1024            # base64 characters


def stamp() -> str:
    '''When a picture was taken, as its caption says it.'''
    return datetime.datetime.now().strftime("%Y-%m-%d %H:%M")


def companion_bundle(key: str, app: str, subject, state: dict, png=None, saved=None) -> dict:
    '''The companion output's mime bundle: *state* (the app's JSON), and --
    once there is one -- the picture as ``image/png`` and as HTML (JupyterLab
    renders the HTML; its class, ``cv-snap-<key>``, names what the GUI's page
    hides: an untrusted notebook's sanitizer keeps classes, not data-*).
    *app* and *subject* make the caption: "<app> of <subject> as last seen".'''
    subject = "" if subject is None else str(subject)
    bundle = {COMPANION_MIME: state,
              "text/plain": f"{app} of {subject}: no picture saved yet"}
    if png:
        caption = (f"{app} of {_html.escape(subject)} as last seen"
                   f"{' (' + saved + ')' if saved else ''}"
                   " &mdash; run the cell to work with it again")
        bundle["image/png"] = png
        bundle["text/plain"] = f"{app} of {subject}: picture of the last view"
        bundle["text/html"] = (
            f'<div class="cubevis-snapshot cv-snap-{key}">'
            f'<div style="font-size:12px;opacity:0.7;margin:2px 0">{caption}</div>'
            f'<img alt="{app}: the last view" style="max-width:100%" '
            f'src="data:image/png;base64,{png}"/></div>')
    else:
        bundle["text/html"] = f'<div class="cubevis-snapshot cv-snap-{key}"></div>'
    return bundle


def png_acceptable(png) -> bool:
    '''A picture from a page that may go in the companion.'''
    return isinstance(png, str) and 0 < len(png) <= COMPANION_PNG_MAX


def update_companion(bundle: dict, key: str) -> None:
    '''Replace the companion output's contents (``update_display``: what
    JupyterLab saves next).  Logged, not raised, when it fails.'''
    try:
        from IPython.display import update_display
        update_display(bundle, raw=True, display_id=key)
    except Exception:                                       # noqa: BLE001
        log.warning("the companion output was not updated", exc_info=True)


def saved_cell_outputs():
    '''The outputs this cell had when its notebook was last saved, in
    JupyterLab (the notebook file is ``__session__``, the cell is the
    running request's ``cellId``); ``None`` where that cannot be known (not
    a notebook, Colab, a notebook not saved yet, the cell new since).'''
    import json
    import os
    try:
        from IPython import get_ipython
        ip = get_ipython()
        kernel = getattr(ip, "kernel", None)
        if ip is None or kernel is None:
            return None
        cell_id = (kernel.get_parent() or {}).get("metadata", {}).get("cellId")
        path = ip.user_ns.get("__session__") or os.environ.get("JPY_SESSION_NAME")
        if not cell_id or not path or not os.path.isfile(path):
            return None
        with open(path, encoding="utf-8") as f:
            nb = json.load(f)
        for cell in nb.get("cells", ()):
            if cell.get("id") == cell_id:
                return cell.get("outputs", [])
    except Exception:                                       # noqa: BLE001
        log.debug("reading the saved notebook failed", exc_info=True)
    return None


# The companion's two page-side rules, for the GUI's page.  Needs `doc` (the
# GUI's document) and `snap_key` (the companion's key) in scope.
COMPANION_PAGE_JS = """
// While this app's page talks to its kernel, the companion's picture is
// hidden (a style rule, so that it holds across the companion's updates).
function hideCompanion() {
    if (typeof snap_key !== 'string' || !snap_key) return;
    const id = 'cv-hide-' + snap_key;
    if (document.getElementById(id)) return;
    const el = document.createElement('style');
    el.id = id;
    el.textContent = '.cv-snap-' + snap_key + ' { display: none !important; }';
    document.head.appendChild(el);
}
// A saved notebook opened with no app (case B): the page's CommMgr finds
// no backend and disables the GUI ("No active session"), which then sat dead
// under the companion's picture.  When the picture is there and showing (no
// page has hidden it, so none talks to the app), the GUI's output is
// hidden and the picture, with its "run the cell" caption, stands in for it.
// Without a picture (Colab, an older notebook) the disabled GUI stays.
function hideStaleGui() {
    if (typeof snap_key !== 'string' || !snap_key) return;
    const snap = document.querySelector('.cv-snap-' + snap_key);
    if (!snap || !snap.querySelector('img') || getComputedStyle(snap).display === 'none') return;
    const roots = (doc.all_roots ?? doc.roots()) || [];
    const sh = roots.find((m) => m.type === 'cubevis.bokeh.models._showable.Showable');
    if (!sh) return;
    const v = (window.Bokeh && Bokeh.index.roots || []).find((rv) => rv.model === sh);
    if (!v) return;
    const box = v.el.closest('.jp-OutputArea-child, .output_area') || v.el;
    box.style.display = 'none';
}
// The session ends under a page that was talking to it (2026-12-06: iclean's
// Stop, a plotter closed, its kernel gone): rather than the GUI greyed out
// under "Interaction Complete", the companion's picture stands in for it,
// as in a saved notebook opened later.  Without a picture the shutter stays.
function showCompanionInstead() {
    if (typeof snap_key !== 'string' || !snap_key) return;
    const snap = document.querySelector('.cv-snap-' + snap_key);
    if (!snap || !snap.querySelector('img')) return;
    const rule = document.getElementById('cv-hide-' + snap_key);
    if (rule) rule.remove();
    hideStaleGui();
}
(function () {
    const roots = (doc.all_roots ?? doc.roots()) || [];
    const sh = roots.find((m) => m.type === 'cubevis.bokeh.models._showable.Showable');
    if (!sh) return;
    const check = function () {
        if (!sh.disabled) return;
        // hideCompanion's rule is there: this page talked to the session
        const talked = typeof snap_key === 'string' && snap_key &&
                       document.getElementById('cv-hide-' + snap_key);
        setTimeout(talked ? showCompanionInstead : hideStaleGui, 0);
    };
    sh.properties.disabled.change.connect(check);
    check();
    // The kernel went away under this page (a restart, a shutdown): the
    // notebook bridge says so (_low_level_transport.py, watchKernel) for its
    // CommMgr; nothing else tells a page in a cell.  The GUI ends as when
    // Python ends a session, and check() above puts the picture in its place.
    // (not `ids`: the page's message ids go by that name, used below)
    const mgrIds = new Set();
    for (const m of doc._all_models.values())
        if (typeof m.comm_mgr_id === 'string' && m.comm_mgr_id) mgrIds.add(m.comm_mgr_id);
    window.addEventListener('cubevis-kernel-ended', function (ev) {
        const d = ev && ev.detail;
        if (!d || !mgrIds.has(d.target_id) || sh.disabled) return;
        sh.disabled_message = 'Session ended \u2014 run the cell again to restart';
        sh.disabled = true;
    });
    // The app closed (visplot's close(), 2026-12-06): Python says so on the
    // page's control comm (`ctrl`, `ids['closed']`, where the page has them);
    // a picture still pending goes first (flushPicture, if the page has one).
    if (typeof ctrl !== 'undefined' && ctrl && typeof ctrl.register === 'function' &&
        typeof ids !== 'undefined' && ids && ids['closed']) {
        ctrl.register(ids['closed'], function () {
            try { if (typeof flushPicture === 'function') flushPicture(); }
            catch (e) { console.warn('[cubevis] last picture before closing failed:', e); }
            if (!sh.disabled) {
                sh.disabled_message = 'Session closed \u2014 run the cell again to restart';
                sh.disabled = true;
            }
            return {status: 'ok'};
        });
    }
})();
"""

# The picture: capturePng(areas) -- the first visible model of *areas*, and
# in it each visible figure, at its place on the page, at most PNG_WIDTH
# wide; base64 PNG, or null when nothing is drawn.
CAPTURE_PNG_JS = """
const PNG_WIDTH = 1200;
function viewOf(model) {
    const idx = window.Bokeh && window.Bokeh.index;
    if (!idx) return null;
    if (typeof idx.find_one === 'function') return idx.find_one(model);
    const find = function (v) {
        if (!v) return null;
        if (v.model === model) return v;
        for (const c of (v.child_views || [])) { const r = find(c); if (r) return r; }
        return null;
    };
    for (const root of (idx.roots || Object.values(idx))) { const r = find(root); if (r) return r; }
    return null;
}
function capturePng(areas) {
    const area = (areas || []).find((a) => a && a.visible);
    const av = area ? viewOf(area) : null;
    if (!av || !av.el || !av.el.isConnected) return null;
    const figs = [];
    (function walk(v) {
        if (!v || !v.model) return;
        const t = v.model.type;
        if (t === 'Figure' || t === 'Plot') { if (v.model.visible) figs.push(v); return; }
        for (const c of (v.child_views || [])) walk(c);
    })(av);
    const parts = [];
    let x0 = Infinity, y0 = Infinity, x1 = -Infinity, y1 = -Infinity;
    for (const fv of figs) {
        if (!fv.el || !fv.el.isConnected) continue;
        const r = fv.el.getBoundingClientRect();
        if (r.width < 2 || r.height < 2) continue;
        let layer;
        try { layer = fv.export('png', false); } catch (e) { continue; }
        if (!layer || !layer.canvas || !layer.canvas.width) continue;
        parts.push({c: layer.canvas, x: r.left, y: r.top, w: r.width, h: r.height});
        x0 = Math.min(x0, r.left); y0 = Math.min(y0, r.top);
        x1 = Math.max(x1, r.right); y1 = Math.max(y1, r.bottom);
    }
    if (!parts.length) return null;
    const k = Math.min(1, PNG_WIDTH / (x1 - x0));
    const cv = document.createElement('canvas');
    cv.width = Math.round((x1 - x0) * k);
    cv.height = Math.round((y1 - y0) * k);
    const ctx = cv.getContext('2d');
    ctx.fillStyle = figs[0].model.border_fill_color || '#ffffff';
    ctx.fillRect(0, 0, cv.width, cv.height);
    for (const p of parts)
        ctx.drawImage(p.c, (p.x - x0) * k, (p.y - y0) * k, p.w * k, p.h * k);
    return cv.toDataURL('image/png').replace(/^data:image[/]png;base64,/, '');
}
"""
