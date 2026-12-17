"""Light and dark styles that every cubevis window applies to Bokeh's widgets.

Moved from ``cubevis/toolbox/visplot/visibility_plotter.py`` (M0a,
2026-12-16; ``devel/notes/drs/calplot/calplot_c1_proposal.md`` section
10), unchanged but for the names, which lose their leading underscore.
visplot imports each under its old name.
"""


DARK_TABLE_CSS = """
:host { --bk-table-bg: #1e1e2e; --bk-table-fg: #cdd6f4;
        --bk-table-hdr: #313244; --bk-table-line: #45475a;
        --bk-table-sel: #313244; }
.slick-header-columns, .slick-header-column {
    background: var(--bk-table-hdr) !important;
    color: var(--bk-table-fg) !important;
    border-color: var(--bk-table-line) !important; }
.slick-viewport, .grid-canvas, .slick-row, .slick-cell {
    background: var(--bk-table-bg) !important;
    color: var(--bk-table-fg) !important;
    border-color: var(--bk-table-line) !important; }
.slick-row.odd .slick-cell { background: #181825 !important; }
.slick-row.active .slick-cell, .slick-row.selected .slick-cell {
    background: var(--bk-table-sel) !important; }
"""
"""DataTable is SlickGrid, so a generic widget stylesheet never reaches it.

Bokeh renders DataTable through SlickGrid's own DOM inside a shadow root,
and none of the `.bk-input`-style rules that theme a Select or TextInput
apply.  The table therefore stayed light-on-white in dark mode while
every other sidebar widget followed the theme.
"""


LIGHT_TABLE_CSS = ""
"""Empty: SlickGrid's own defaults are already a light theme."""


DARK_WIDGET_CSS = """
:host { --bokeh-base-font: system-ui, sans-serif; }
/* Plain text in a Div that carries this sheet (notes such as "Changes
   apply when you press Plot", "None ticked = all antennas").  Without
   a rule it stays the browser default -- black on the dark sidebar
   (2026-10-06).  The light sheet sets its own. */
.bk-clearfix { color: #a6adc8; }
.bk-input {
    background:   #313244 !important;
    color:        #cdd6f4 !important;
    border-color: #45475a !important;
}
select.bk-input option {
    background: #313244;
    color:      #cdd6f4;
}
.bk-input-group label,
.bk-label,
label {
    color: #cdd6f4 !important;
}
.bk-btn {
    background: #313244 !important;
    color:      #cdd6f4 !important;
    border-color: #45475a !important;
}
.bk-btn:hover {
    background: #45475a !important;
}
/* The blanket .bk-btn rule above is !important, so it also flattened the
   selected button of every RadioButtonGroup (Raster/Scatter, colorize
   mode, ...) to the same color as its unselected neighbours -- no way to
   tell which mode was active.  More specific, so it wins. */
.bk-btn.bk-active, .bk-btn.bk-active:hover {
    background:   #89b4fa !important;
    color:        #1e1e2e !important;
    border-color: #89b4fa !important;
    font-weight:  600;
}
"""


# Light-mode counterpart -- previously existed ONLY as inline JS text
# inside the dark_btn toggle's CustomJS code (never promoted to a
# Python constant the way DARK_WIDGET_CSS was), the exact kind of
# duplication that let LIGHT_TABS_CSS go missing entirely for a while
# (see that constant's own history). Values match what was already
# working in the inline JS version; only the formatting changed, to
# match DARK_WIDGET_CSS's style.
LIGHT_WIDGET_CSS = """
:host { }
.bk-clearfix { color: #444444; }
.bk-input {
    background:   #ffffff !important;
    color:        #222222 !important;
    border-color: #aaa !important;
}
select.bk-input option {
    background: #fff;
    color:      #222;
}
.bk-input-group label,
.bk-label,
label {
    color: #222222 !important;
}
.bk-btn {
    background: #f0f0f0 !important;
    color:      #222 !important;
    border-color: #aaa !important;
}
.bk-btn.bk-active, .bk-btn.bk-active:hover {
    background:   #2563eb !important;
    color:        #ffffff !important;
    border-color: #2563eb !important;
    font-weight:  600;
}
"""


# Bokeh's Tabs widget uses its own shadow-DOM CSS classes (not the
# .bk-input/.bk-btn ones DARK_WIDGET_CSS targets), so it needs its own
# dark-theme rule set. Not yet visually verified against a live render —
# flagged for a look once this is tested against the real UI, same as
# everything else here.
DARK_TABS_CSS = """
:host { --bokeh-base-font: system-ui, sans-serif; }
.bk-header {
    background:   #181825 !important;
    border-color: #45475a !important;
}
.bk-tab {
    color:      #a6adc8 !important;
    background: transparent !important;
}
.bk-tab.bk-active {
    color:        #cdd6f4 !important;
    border-color: #89b4fa !important;
}
.bk-tab:hover {
    color: #cdd6f4 !important;
}
"""


# Light-mode counterpart -- previously didn't exist at all, so the
# dark/light toggle had nothing to swap _gear_tabs' stylesheet to and
# the gear tab strip (e.g. "Panel A") stayed dark regardless of mode.
# Colors chosen to match the existing light widget CSS in the dark_btn
# toggle JS (#222222 text, #aaa/#ccc borders, light backgrounds) for
# consistency with the rest of the light theme.
LIGHT_TABS_CSS = """
:host { }
.bk-header {
    background:   #f0f0f0 !important;
    border-color: #cccccc !important;
}
.bk-tab {
    color:      #555555 !important;
    background: transparent !important;
}
.bk-tab.bk-active {
    color:        #222222 !important;
    border-color: #4a90d9 !important;
}
.bk-tab:hover {
    color: #222222 !important;
}
"""
