"""The View menu: a pop-up of views, recent first, then by group.

Moved from ``cubevis/toolbox/visplot/visibility_plotter.py`` (M0a,
2026-12-16; ``devel/notes/drs/calplot/calplot_c1_proposal.md`` section
10), unchanged but for the names, which lose their leading underscore.
visplot imports each under its old name.
"""


# The View menu (issue #55, revision 2): a pop-up under the toolbar's View
# button, toggled by it; closes on a pick, Esc or a click elsewhere.  Recent
# views first (this session, newest first, at most _RECENT), then the groups.
# Args: uid, btns {name: preset button}, labels {name: label}, groups
# [[title, [names]]], menu_btn.  window.__cvViewMenuFor[uid]: toggle(),
# close(), chosen(name) (called by every preset button), recent().
VIEW_MENU_JS = r"""
const RECENT = 5;
const recent = [];
let box = null;
const close = () => { if (box) { box.remove(); box = null; } };
const press = (name) => {
    close();
    const b = btns[name];
    if (b) for (const cb of (b.js_event_callbacks['button_click'] || [])) cb.execute(b);
};
const item = (name) => {
    const d = document.createElement('div');
    d.textContent = labels[name] || name;
    d.style.cssText = 'padding:3px 14px 3px 18px;cursor:pointer;white-space:nowrap';
    d.addEventListener('mouseenter', () => { d.style.background = '#45475a'; });
    d.addEventListener('mouseleave', () => { d.style.background = ''; });
    d.addEventListener('click', (e) => { e.stopPropagation(); press(name); });
    return d;
};
const head = (t) => {
    const d = document.createElement('div');
    d.textContent = t;
    d.style.cssText = 'padding:6px 10px 2px 10px;color:#a6adc8;font-size:11px;white-space:nowrap';
    return d;
};
const open = () => {
    close();
    box = document.createElement('div');
    box.className = 'cv-view-menu';
    let x = 300, y = 40;
    try {
        const v = Bokeh.index.find_one_by_id(menu_btn.id);
        if (v && v.el) { const r = v.el.getBoundingClientRect(); x = r.left; y = r.bottom + 2; }
    } catch (e) {}
    box.style.cssText = 'position:fixed;left:' + x + 'px;top:' + y + 'px;z-index:2147482400;' +
        'background:#1e1e2e;color:#cdd6f4;border:1px solid #45475a;border-radius:6px;' +
        'box-shadow:0 6px 18px rgba(0,0,0,0.45);font:13px system-ui,sans-serif;padding:2px 0 6px 0;' +
        'max-height:80vh;overflow-y:auto';
    if (recent.length) {
        box.appendChild(head('Recent'));
        for (const n of recent) box.appendChild(item(n));
    }
    for (const [t, names] of groups) {
        box.appendChild(head(t));
        for (const n of names) box.appendChild(item(n));
    }
    box.addEventListener('click', (e) => e.stopPropagation());
    document.body.appendChild(box);
};
const toggle = () => { if (box) close(); else open(); };
const chosen = (name) => {
    const i = recent.indexOf(name);
    if (i >= 0) recent.splice(i, 1);
    recent.unshift(name);
    if (recent.length > RECENT) recent.length = RECENT;
    menu_btn.label = 'View: ' + (labels[name] || name) + ' ▾';
    // The View drawer marks the view last chosen (2026-12-30); it stays
    // pressable, to set the view's panels again after changing them.
    for (const [n, b] of Object.entries(btns || {}))
        if (b) b.button_type = (n === name) ? 'primary' : 'default';
};
window.__cvViewMenuFor = window.__cvViewMenuFor || {};
window.__cvViewMenuFor[uid] = {toggle, close, chosen, recent: () => recent.slice()};
// A click anywhere else, or Esc, closes it.  The View button's own click
// toggles it; a pointerdown on the button must not close it first.
document.addEventListener('pointerdown', (e) => {
    if (!box) return;
    const path = e.composedPath ? e.composedPath() : [e.target];
    if (path.indexOf(box) >= 0) return;
    let onBtn = false;
    try {
        const v = Bokeh.index.find_one_by_id(menu_btn.id);
        onBtn = !!(v && v.el && path.indexOf(v.el) >= 0);
    } catch (err) {}
    if (!onBtn) close();
}, true);
document.addEventListener('keydown', (e) => { if (e.key === 'Escape' && box) { close(); } }, true);
"""
