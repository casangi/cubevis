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
