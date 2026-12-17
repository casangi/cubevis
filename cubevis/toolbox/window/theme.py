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


# The theme switch's restyle (M0b4, 2026-12-16; moved from visplot
# unchanged).  Light / Dark is the window's: this recolors every part of
# it that was given -- each block runs only when its argument was passed
# (``typeof x === 'undefined'``), so an application passes what it has.
# Run with ``light`` defined: by the switch's callback (``const light =
# cb_obj.active;`` before it) and at page load for a light start.
THEME_RESTYLE_JS = """
// Each block below is wrapped by _step() so that one failure cannot
// silently abort the rest.  This body has grown by accretion -- figures,
// info divs, sidebar, widgets, hint divs, path_div, colormap histograms,
// icons, gear tabs, section headings, the SPW table -- and every addition
// runs in the same try-less sequence.  A single TypeError in the middle
// (`Bokeh.InlineStyleSheet is not a constructor`, 2026-08-19) stopped the
// theme changing ANYWHERE, including the toggle's own label, which made
// a one-line mistake look like the whole feature had broken.
function _step(name, fn) {
    try { fn(); }
    catch (e) { console.error('[visplot theme] ' + name + ' failed:', e); }
}

// --- sidebar section headings ---------------------------------------
// Their color was baked into the Div's inline style at construction, so
// nothing could change it and they stayed dark-blue on a light sidebar.
_step('section headings', () => {
    if (typeof section_divs === 'undefined' || !section_divs) return;
    const _sc = light ? section_light : section_dark;
    for (const d of section_divs) {
        if (!d || !d.text) continue;
        d.text = d.text.replace(/color:#[0-9a-fA-F]{3,8}/, 'color:' + _sc);
    }
});

// --- color-scaling equation labels (2026-11-18) ----------------------
// Colored through Div.styles (not inline markup in .text, which the
// scaling dropdown rewrites): see _style_cmap_column.
_step('cmap equation labels', () => {
    if (typeof cmap_text_divs === 'undefined' || !cmap_text_divs) return;
    const _c = light ? cmap_text_light : cmap_text_dark;
    for (const d of cmap_text_divs) {
        if (!d) continue;
        d.styles = Object.assign({}, d.styles || {}, {color: _c});
    }
});

// --- SPW DataTable ---------------------------------------------------
// DataTable renders through SlickGrid inside a shadow root, so the
// generic widget CSS above never reaches it: it needs its own sheet.
// Both sheets are constructed in Python and passed in; this only swaps
// which is attached.  Building one here would need
// `Bokeh.InlineStyleSheet`, which is not a constructor -- and the
// TypeError aborted every block after this one, so the whole theme
// silently stopped changing.
_step('spw table', () => {
    if (typeof spw_table === 'undefined' || !spw_table) return;
    spw_table.stylesheets = [sidebar_css,
                             light ? table_css_light : table_css_dark];
});

// Antenna / Baseline tables (2026-10): same treatment and reasoning as
// the SPW table above, over a list.
_step('selection tables', () => {
    if (typeof selection_tables === 'undefined' || !selection_tables) return;
    for (const t of selection_tables) {
        t.stylesheets = [sidebar_css, light ? table_css_light : table_css_dark];
    }
});

// Part 5, 2026-09: colorize_controls()'s per-axis checklist tables --
// same treatment and same reasoning as the SPW table above, just over a
// list (one per layer times one per colorizable axis) instead of a
// single instance.
_step('colorize tables', () => {
    if (typeof colorize_tables === 'undefined' || !colorize_tables) return;
    for (const t of colorize_tables) {
        t.stylesheets = [sidebar_css, light ? table_css_light : table_css_dark];
    }
});

const bg_fig    = light ? 'white'   : 'black';
const bg_border = light ? '#ffffff' : '#1e1e2e';
const label_c   = light ? '#222222' : '#cdd6f4';
const grid_c    = light ? '#cccccc' : '#45475a';
const page_bg   = light ? '#ffffff' : '#181825';
const info_bg   = light ? '#ffffff' : '#1e1e2e';
const info_c    = light ? '#222222' : '#cdd6f4';
const status_c  = light ? '#155724' : '#a6e3a1';
const title_c   = light ? '#222222' : '#cdd6f4';
// Two new colors for the light-mode fixes above: hint_c stays visually
// distinct from status_c in light mode too (dark teal vs. dark green),
// matching the existing dark-mode intent ("cyan — distinct from status
// green") rather than just reusing status_c and losing that distinction.
// source_c is exactly label_c's value, reused under its own name since
// it's conceptually "make the source path readable, matching the rest
// of the sidebar's text" rather than tied to the same one label_c
// happens to serve elsewhere.
const hint_c    = light ? '#0c5460' : '#89dceb';
const source_c  = light ? '#222222' : '#a6e3a1';
// dark_css/light_css/dark_tabs_css/light_tabs_css are passed in via
// args (see the CustomJS args dict above) rather than defined here --
// single source of truth in _DARK_WIDGET_CSS/_LIGHT_WIDGET_CSS/
// _DARK_TABS_CSS/_LIGHT_TABS_CSS.
const widget_css = light ? light_css : dark_css;
const tabs_css = light ? light_tabs_css : dark_tabs_css;

_step('page background', () => {
    // Page background
    for (const el of [document.body, document.documentElement]) {
        try { el.style.background = page_bg; } catch(e) { console.error('[visplot theme] sidebar container failed:', e); }
    }
    for (const sel of ['.bk-root', '[data-root-id]', '.bk']) {
        try {
            document.querySelectorAll(sel).forEach(
                el => el.style.background = page_bg
            );
        } catch(e) { console.error('[visplot theme] sidebar container failed:', e); }
    }
});
_step('figures', () => {
    // Figures (all four panel objects — see args comment above)
    for (const fig of figs) {
        fig.background_fill_color = bg_fig;
        fig.border_fill_color     = bg_border;
        if (fig.title) fig.title.text_color = title_c;
        for (const ax of [...fig.below, ...fig.left, ...fig.right, ...fig.above]) {
            if (ax.axis_label_text_color  !== undefined) ax.axis_label_text_color  = label_c;
            if (ax.major_label_text_color !== undefined) ax.major_label_text_color = label_c;
            if (ax.axis_line_color        !== undefined) ax.axis_line_color        = label_c;
            if (ax.major_tick_line_color  !== undefined) ax.major_tick_line_color  = label_c;
            if (ax.minor_tick_line_color  !== undefined) ax.minor_tick_line_color  = label_c;
        }
        for (const g of fig.center) {
            if (g.grid_line_color !== undefined) g.grid_line_color = grid_c;
        }
    }
});
_step('info divs', () => {
    // Info divs and status bar
    function recolor_div(div, bg, fg) {
        try {
            const s = Object.assign({}, div.styles);
            s['background'] = bg;
            s['color']      = fg;
            div.styles = s;
        } catch(e) { console.error('[visplot theme] sidebar container failed:', e); }
    }
    // Page-level theme variables read by the info/legend/colorbar strips
    // (VisibilityPlot._build: background var(--cv-info-bg), color
    // var(--cv-info-fg)).  Custom properties inherit into shadow DOM.
    try {
        document.documentElement.style.setProperty('--cv-info-bg', info_bg);
        document.documentElement.style.setProperty('--cv-info-fg', info_c);
    } catch(e) { console.error('[visplot theme] theme variables failed:', e); }
    for (const info_div of info_divs) {
        recolor_div(info_div, 'var(--cv-info-bg, ' + info_bg + ')',
                    'var(--cv-info-fg, ' + info_c + ')');
    }
    recolor_div(status_div, page_bg, status_c);
    recolor_div(notify_div, page_bg, light ? '#b02a37' : '#f38ba8');
    // The status area's container (debug-0004): it showed dark below the
    // status line in light mode.
    if (typeof status_col !== 'undefined' && status_col) {
        try {
            const s = Object.assign({}, status_col.styles);
            s['background'] = page_bg;
            status_col.styles = s;
        } catch(e) { console.error('[visplot theme] status area failed:', e); }
    }

    // Config-field hint divs (added 2026-08-03, fixing a reported gap) —
    // same page_bg as status_div, distinct text color from status_c to
    // preserve the dark-mode "cyan — distinct from status green" intent.
    for (const hint_div of hint_divs) {
        recolor_div(hint_div, page_bg, hint_c);
    }
});
_step('source path', () => {
    // Source path (added 2026-08-03, fixing a reported gap) — the color was
    // baked into an inline HTML <span style=...> inside .text itself, which
    // no property-based recolor mechanism can reach; rebuilt here instead of
    // restyled. label_c already correctly tracks light/dark for the
    // "Source:" label; source_c (== label_c's value, see definition above)
    // does the same for the path itself, replacing the old permanently-green
    // value per the specific request that light mode read black, not green.
    path_div.text = "<b style='color:" + label_c + "'>Source:</b> " +
        "<span style='font-family:monospace;font-size:11px;color:" +
        source_c + "'>" + source_basename + "</span>";
});
// Colors that CSS reads through custom properties (issue #55): they
// inherit into every widget's shadow root, which a page-level class rule
// cannot reach.  The rail, the flag bar, the toolbar's chips and the View
// drawer's captions use them.
try {
    const r = document.documentElement.style;
    r.setProperty('--cv-bar-bg',     light ? '#f0f0e8' : '#181825');
    r.setProperty('--cv-bar-border', light ? '#cccccc' : '#45475a');
    r.setProperty('--cv-chip-c',     light ? '#555555' : '#a6adc8');
    r.setProperty('--cv-chip-b',     light ? '#1e3a8a' : '#cdd6f4');
    r.setProperty('--cv-muted',      light ? '#444444' : '#a6adc8');
} catch(e) { console.error('[visplot theme] custom properties failed:', e); }

// Sidebar container background
try {
    const s = Object.assign({}, sidebar.styles);
    s['background']   = light ? '#f8f8f0' : '#1e1e2e';
    s['border-right'] = light ? '1px solid #ccc' : '1px solid #45475a';
    sidebar.styles = s;
} catch(e) { console.error('[visplot theme] sidebar container failed:', e); }

// Sidebar widgets — update InlineStyleSheet CSS directly on each widget.
// This is the only reliable way since InlineStyleSheet overrides all other CSS.
try {
    for (const w of widgets) {
        if (w.stylesheets && w.stylesheets.length > 0) {
            w.stylesheets[0].css = widget_css;
        }
    }
} catch(e) { console.error('[visplot theme] sidebar widgets failed:', e); }

// Each panel's gear column (issue #50; replaced the sidebar's gear tab
// strip): its background follows the sidebar's.  Its widgets are in
// `widgets` above.
try {
    for (const g of (gear_cols || [])) {
        const s = Object.assign({}, g.styles);
        s['background']  = light ? '#f8f8f0' : '#1e1e2e';
        s['border-left'] = light ? '1px solid #ccc' : '1px solid #45475a';
        g.styles = s;
    }
} catch(e) { console.error('[visplot theme] gear columns failed:', e); }

// Colormap histogram figures (added to fix a reported light-mode gap —
// see _style_cmap_column's docstring). Deliberately dimmer than the
// main panels' stark black/white in BOTH modes — light mode reuses the
// sidebar's own light background tone (#f8f8f0) rather than pure
// white — so the plotted distribution stays legible either way, per
// the original design intent for this figure.
const cmap_bg = light ? '#f8f8f0' : '#1e1e2e';
try {
    for (const fig of cmap_figs) {
        fig.background_fill_color = cmap_bg;
        fig.border_fill_color     = cmap_bg;
        if (fig.outline_line_color !== undefined) fig.outline_line_color = grid_c;
        for (const ax of [...fig.below, ...fig.left, ...fig.right, ...fig.above]) {
            if (ax.axis_line_color        !== undefined) ax.axis_line_color        = label_c;
            if (ax.major_tick_line_color  !== undefined) ax.major_tick_line_color  = label_c;
            if (ax.minor_tick_line_color  !== undefined) ax.minor_tick_line_color  = label_c;
            if (ax.major_label_text_color !== undefined) ax.major_label_text_color = label_c;
        }
        for (const g of fig.center) {
            if (g.grid_line_color !== undefined) g.grid_line_color = grid_c;
        }
    }
} catch(e) { console.warn('colormap figure recolor failed:', e); }

// Reset button icons — BuiltinIcon.color isn't reachable via
// stylesheets at all, has to be set directly.
try {
    for (const icon of cmap_icons) {
        if (icon.color !== undefined) icon.color = label_c;
    }
} catch(e) { console.error('[visplot theme] reset icons failed:', e); }
"""
