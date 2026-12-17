"""Parts of the toolbar: the chips, small icon buttons, the gear icon.

Moved from ``cubevis/toolbox/visplot/visibility_plotter.py`` (M0a,
2026-12-16; ``devel/notes/drs/calplot/calplot_c1_proposal.md`` section
10), unchanged but for the names, which lose their leading underscore.
visplot imports each under its old name.
"""

import base64


CHIP_CSS = """
.cv-chip { font-size: 12px; color: var(--cv-chip-c, #a6adc8); white-space: nowrap; cursor: pointer; }
.cv-chip b { color: var(--cv-chip-b, #cdd6f4); font-weight: 600; display: inline-block; max-width: 100px;
             overflow: hidden; text-overflow: ellipsis; vertical-align: bottom; }
.cv-chip:hover b { text-decoration: underline; }
"""


# Compact Prev/Next iteration buttons (I-1, Phase 2.5 — sidebar redesign).
# Theme-*independent* on purpose, and deliberately a SEPARATE stylesheet
# from DARK_WIDGET_CSS/LIGHT_WIDGET_CSS rather than folded into them.
# The restyle callback's generic widgets loop does
# `w.stylesheets[0].css = widget_css` — it overwrites index 0 wholesale
# with whichever of the two constants above applies, on every toggle.
# Sizing rules living inside that same constant would therefore need
# duplicating into both DARK_WIDGET_CSS and LIGHT_WIDGET_CSS to
# survive a toggle at all — this way, sizing lives once, attached at
# stylesheets[1] (see _field_prev_btn / _spw_prev_btn's construction in
# _build_sidebar()), a slot the widgets loop never touches, while
# stylesheets[0] still gets the normal dark/light color swap like every
# other themed sidebar widget. Same two-stylesheet shape as
# self._spw_table's [dark, table_css_dark] — that pairing exists for a
# different reason (SlickGrid needs its own sheet) but the mechanism is
# identical: index 0 is the generically-swapped one, index 1 is not.
ICON_BTN_CSS = """
.bk-btn {
    padding:    0     !important;
    min-width:  22px  !important;
    min-height: 22px  !important;
    font-size:  11px  !important;
    line-height: 20px !important;
}
.bk-btn:disabled {
    opacity: 0.35     !important;
    cursor: not-allowed !important;
}
"""


# ---------------------------------------------------------------------------
# Stage 1c: gear tool icon + Tabs dark styling (added 2026-07-31)
# ---------------------------------------------------------------------------
#
# Hand-authored generic gear/cog glyph (circle hub + eight rotated tooth
# rectangles) rather than a path borrowed from any icon library, so there's
# no third-party icon licensing question. Rendered at a small fixed size —
# fine detail is unnecessary since it only needs to read as "settings" in a
# toolbar button.
GEAR_ICON_SVG = """<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">
<g fill="#cdd6f4">
{teeth}
<circle cx="12" cy="12" r="7" />
</g>
<circle cx="12" cy="12" r="3" fill="#1e1e2e" />
</svg>""".format(teeth="\n".join(
    f'<rect x="10.5" y="0.5" width="3" height="5" '
    f'transform="rotate({angle} 12 12)" />'
    for angle in range(0, 360, 45)
))


GEAR_ICON_DATA_URI = (
    "data:image/svg+xml;base64,"
    + base64.b64encode(GEAR_ICON_SVG.encode("utf-8")).decode("ascii")
)


# The chips' script (M0b4, 2026-12-16; the frame of visplot's
# _STEP_SUMMARY_JS, moved unchanged): defines and runs
# ``window.__cvStepSummary``, which redraws every chip -- its name (the
# chip's first tag) and the short value, the full value as its tooltip;
# a click opens the Data drawer.  The application's ``values`` code sets
# ``const vals = {key: {short, full}, ...}`` for the keys of ``chips``,
# and may use ``esc(text)`` and ``pick(source, column)`` -- the value of
# a selection table: its ticked rows, or the row being stepped
# (``iter_cur``, iteration_subset.py).  Args: ``chips`` {key: Div},
# ``uid``, and whatever ``values`` uses.  Re-run it with
# ``CHIPS_LATER_JS`` once a change has settled.
_CHIPS_HEAD = '\nwindow.__cvStepSummary = function () {\nconst esc = (t) => String(t).replace(/[&<>"]/g, (c) => ({\'&\':\'&amp;\',\'<\':\'&lt;\',\'>\':\'&gt;\',\'"\':\'&quot;\'}[c]));\nconst pick = (src, col) => {\n    const names = (src.data[col] || []);\n    const idx = src.selected.indices || [];\n    const n = names.length;\n    // Mid-iteration: the current row (iteration_subset.py, the ▶ in the table).\n    const cur = (src.data[\'iter_cur\'] || []).indexOf(1);\n    if (cur >= 0) {\n        const v = String(names[cur]);\n        return {short: \'\\u25b6 \' + v, full: v + \' (stepping; ticked: \' + (idx.length || \'all\') + \')\'};\n    }\n    if (!idx.length || idx.length === n) return {short: \'all\', full: \'all \' + n};\n    if (idx.length === 1) { const v = String(names[idx[0]]); return {short: v, full: v}; }\n    const list = idx.map(i => String(names[i]));\n    return {short: idx.length + \' of \' + n, full: list.join(\', \')};\n};\n'
_CHIPS_TAIL = 'for (const k in chips) {\n    const c = chips[k]; if (!c || !vals[k]) continue;\n    const name = (c.tags && c.tags[0]) || k;\n    c.text = "<span class=\'cv-chip\' title=\'" + esc(name + \': \' + vals[k].full + \' (click: Data drawer)\') +\n             "\' onclick=\\"(window.__cvDrawerFor || {})[\'" + uid + "\'] && window.__cvDrawerFor[\'" + uid +\n             "\'].open(\'data\', {keep: true})\\">" +\n             esc(name) + " <b>" + esc(vals[k].short) + "</b></span>";\n}\n};\nwindow.__cvStepSummary();\n'


def chips_js(values):
    """The chips' init script around the application's ``values`` code
    (leading newlines dropped, as in ``keys.keys_js``)."""
    return _CHIPS_HEAD + values.lstrip("\n") + _CHIPS_TAIL

# On a change of a selection widget, or a step: refresh the chips once the
# change has settled (the steppers' own callbacks run asynchronously).
CHIPS_LATER_JS = (
    "setTimeout(function () { if (window.__cvStepSummary) window.__cvStepSummary(); }, 60);")

_PRESS_SRC_JS = """
for (const cb of (src.js_event_callbacks['button_click'] || [])) cb.execute(src);
"""


def step_chips(axes, *, stylesheets, btn_dims):
    """The toolbar's chips, with ◀ ▶ where an axis steps (moved from
    visplot's ``_build_step_strip``, M0b4).

    ``axes``: ``(key, name, buttons)`` in toolbar order, ``buttons`` the
    drawer's own ``(prev, next)`` for an axis that steps, else None.  ◀ ▶
    run those buttons' callbacks, so stepping from the toolbar is
    stepping in the drawer.  ``stylesheets`` and ``btn_dims`` (width,
    height and the like) style ◀ ▶.

    Returns ``(chips, buttons, parts)``: ``{key: Div}`` for
    ``chips_js``, ``{key: (◀, ▶)}``, and everything in order for a row.
    """
    from bokeh.models import Button, CustomJS, Div, InlineStyleSheet
    chips, btns, parts = {}, {}, []
    for key, name, pair_src in axes:
        chip = Div(text=f"<span class='cv-chip'>{name}</span>",
                   stylesheets=[InlineStyleSheet(css=CHIP_CSS)],
                   margin=(0, 2, 0, 6), align="center")
        chip.tags = [name]
        chips[key] = chip
        parts.append(chip)
        if pair_src is None:
            continue
        pair = []
        for lab, src in zip(("\u25c0", "\u25b6"), pair_src):
            b = Button(label=lab, button_type="default", disabled=src.disabled,
                       stylesheets=list(stylesheets), margin=(0, 0, 0, 1),
                       **btn_dims)
            b.js_on_click(CustomJS(args={"src": src}, code=_PRESS_SRC_JS))
            pair.append(b)
        btns[key] = tuple(pair)
        parts += pair
    return chips, btns, parts


def separator():
    """The thin bar between groups of toolbar controls."""
    from bokeh.models import Div
    return Div(text="&nbsp;|&nbsp;", width=14,
               styles={"line-height": "32px", "color": "#45475a"})


def toolbar_row(*groups):
    """The toolbar: ``groups`` (lists of controls) in order, a separator
    between each two (moved from visplot's ``_build_toolbar``, M0b4).

    A window too narrow for the whole row (a laptop, with the Spectrum /
    Time series presets added, 2026-10-09) wraps it onto a second line
    instead of cutting off its end.  The padding keeps the last button of
    a line inside the window: its own border sat 1-2 px past the edge,
    which gave the whole page a horizontal scrollbar (2026-10-14).
    """
    from bokeh.layouts import row
    items = []
    for i, g in enumerate(groups):
        if i:
            items.append(separator())
        items += list(g)
    return row(*items, styles={"flex-wrap": "wrap", "padding-right": "6px",
                               "box-sizing": "border-box"})
