"""path_row.py -- a row of path widgets that a button opens.

visplot's "Save my defaults…" and "Open MS…" and calplot's "Save PNG…"
and "Save my defaults…" (C1e2, 2026-12-18) open a row below their button
with a path field, Save (or Open) and Cancel.  :data:`OPEN_ROW_JS`, moved
here from ``visibility_plotter`` unchanged, opens or closes it: when
opening, it brings the row into view (it may be below the drawer's fold)
and puts the focus in the path field.  ``CustomJS`` args: ``row``,
``path_input``.
"""

#: CustomJS code: toggle ``row``; when it opens, show it and focus ``path_input``
OPEN_ROW_JS = """
row.visible = !row.visible;
if (row.visible) {
    const reveal = () => {
        const index = (typeof Bokeh !== 'undefined') ? Bokeh.index : null;
        const rv = index && index.find_one ? index.find_one(row) : null;
        if (rv && rv.el) rv.el.scrollIntoView({block: 'nearest', behavior: 'smooth'});
        const iv = index && index.find_one ? index.find_one(path_input) : null;
        const el = iv ? (iv.input_el || null) : null;
        if (el) el.focus({preventScroll: true});
    };
    // after Bokeh has laid out the row that was hidden
    requestAnimationFrame(() => requestAnimationFrame(reveal));
}
"""
