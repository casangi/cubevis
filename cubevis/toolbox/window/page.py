"""Page-wide JavaScript installed once: guards on Bokeh's views, no autofill, the connection status while a call waits.

Moved from ``cubevis/toolbox/visplot/visibility_plotter.py`` (M0a,
2026-12-16; ``devel/notes/drs/calplot/calplot_c1_proposal.md`` section
10), unchanged but for the names, which lose their leading underscore.
visplot imports each under its old name.
"""


# ---------------------------------------------------------------------------
# Theme restyle — one JS body, two callers
# ---------------------------------------------------------------------------
#
# Extracted from the Light/Dark toggle's CustomJS so the same code can
# run at document load.  The toggle restyles on the "active" *change*
# event, and a change event does not fire at load -- so a constructor
# theme="light" built dark chrome that nothing ever restyled, while the
# palettes were resolved light.  That mismatch costs ~2.5x contrast (see
# palettes.py) and rendered the scatter nearly black.
#
# The body expects a boolean ``light`` already in scope and refers to the
# toggle nowhere, so the two callers differ only in how they obtain it:
#
#   toggle  : const light = cb_obj.active;   (+ label update after)
#   startup : const light = true;            (baked in by Python)
#
# One copy matters more than usual here: the body covers figures, info
# divs, sidebar, widgets, hint divs, path_div's regenerated HTML,
# colormap histograms, icons and the gear tab strip -- and every one of
# those was added after a *reported* light-mode gap.  A second copy would
# silently miss the next one.
# Remote sessions (Scenario A, 2026-11-10): while the busy chip is up (a
# call is waiting), ask every 2 s what the connection is doing and say it in
# the chip -- "Reconnecting to zuul06... 12 s" -- instead of "Working".
# Args: pipe (the "conn" comm), id.  One question at a time; the chip's text
# goes back to "Working" when the answer is empty.
CONNECTION_STATUS_JS = """
if (window.__cvConnPoll == null) {
    const label = function(text) {
        const chip = document.getElementById('__cv_busy_chip');
        if (!chip) return;
        const spans = chip.getElementsByTagName('span');
        const t = spans.length ? spans[spans.length - 1] : null;
        const want = text || 'Working\u2026';
        if (t && t.textContent !== want) t.textContent = want;
    };
    window.__cvConnAsking = false;
    window.__cvConnPoll = setInterval(function() {
        if (!((window.__cvBusyN || 0) > 0)) { window.__cvConnText = ''; return; }
        label(window.__cvConnText || '');
        if (window.__cvConnAsking) return;
        window.__cvConnAsking = true;
        try {
            pipe.send(id, {}, function(msg) {
                window.__cvConnAsking = false;
                window.__cvConnText = (msg && msg.text) || '';
                label(window.__cvConnText);
            });
        } catch (e) { window.__cvConnAsking = false; }
    }, 2000);
}
"""


# Orphaned-twin guard for text inputs (2026-11-18).  Adding a gear tab
# makes Bokeh build two views of each widget in it; one is never
# rendered (see the 2026-09 tabs-orphan notes at gear_click_js, and the
# Select / RadioButtonGroup / CheckboxGroup / DataTable guards in
# __cvInstallSelectViewGuard).  TextInput had no guard.  Its view's
# connect_signals() (Bokeh 3.10, TextLikeInputView) installs
# `() => this.input_el.value = this.model.value`, and input_el is only
# made in render() -- so on the orphan, ANY write to a gear-tab text
# field's value threw "Cannot set properties of undefined (setting
# 'value')" and ended the CustomJS that wrote it.  Seen on TW Hya
# (Bokeh 3.10): dragging a colormap line moved the line and sent the new
# bound, but its min/max field never changed, and every reply that sets
# the fields (colormap_sync) threw the same way.
#
# Same remedy as the CheckboxGroup guard: wrap connect_signals() so a
# view with no input_el yet gets a detached placeholder <input> before
# the handlers exist.  render() -> _render_input() assigns the real one,
# so only the never-rendered view keeps the placeholder.  Patched on
# TextLikeInputView's prototype (found through the model registry, so no
# rendered instance is needed): TextInput, TextAreaInput, PasswordInput
# and AutocompleteInput all inherit it.
TEXT_INPUT_VIEW_GUARD_JS = """
if (!window.__cvTextInputViewGuarded) {
    try {
        const V = Bokeh.Models.get('TextInput').prototype.default_view;
        const P = Object.getPrototypeOf(V.prototype);   // TextLikeInputView
        const orig = P.connect_signals;
        if (typeof orig === 'function') {
            P.connect_signals = function() {
                if (this.input_el == null) this.input_el = document.createElement('input');
                return orig.apply(this, arguments);
            };
            window.__cvTextInputViewGuarded = true;
        }
    } catch (e) {
        console.warn('[cubevis] TextInput view guard not installed:', e);
    }
}
"""


# Once per page: any text input the pointer moves over or the keyboard
# focus reaches gets autocomplete="off" (_install_no_autofill).  The
# event's composedPath() starts at the <input> inside Bokeh's (open)
# shadow roots.
NO_AUTOFILL_PAGE_JS = """
if (!window.__cvNoAutofillPage) {
    window.__cvNoAutofillPage = true;
    const TEXTUAL = ['', 'text', 'number', 'search'];
    const fix = (el) => {
        if (el && el.tagName === 'INPUT'
                && TEXTUAL.indexOf((el.getAttribute('type') || '').toLowerCase()) >= 0
                && el.getAttribute('autocomplete') !== 'off') {
            el.setAttribute('autocomplete', 'off');
        }
    };
    const mark = (e) => {
        try {
            // The pointer usually enters the widget's own container (a
            // DIV in its FIELDSET) rather than the <input>: look inside
            // the first few elements of the path too, where a container
            // holds only its one widget's inputs.
            const path = e.composedPath ? e.composedPath() : [e.target];
            for (const el of path.slice(0, 4)) {
                if (!el || !el.tagName) continue;
                if (el.tagName === 'INPUT') { fix(el); continue; }
                const inner = el.querySelectorAll ? el.querySelectorAll('input') : [];
                if (inner.length && inner.length <= 3) inner.forEach(fix);
            }
        } catch (_) { /* a missing nicety, never an error */ }
    };
    // pointerdown: the press that would open the browser's list (it
    // reaches the <input> itself, before focus); mouseover and focusin
    // mark earlier where they can (hover, keyboard Tab).
    document.addEventListener('pointerdown', mark, true);
    document.addEventListener('mouseover', mark, true);
    document.addEventListener('focusin', mark, true);
}
"""


# ---------------------------------------------------------------------------
# M0b3 (2026-12-16): the page around the drawers and the plots, moved from
# visplot's ``_build_layout``.
# ---------------------------------------------------------------------------

# "More below" cue (2026-09-28): when the plots plus their info / colorbar
# strips are taller than the window, the plot area (``.cv-plot-area``)
# scrolls -- but nothing said so.  A small chip pinned to the bottom of the
# plot area appears only while content is hidden below; clicking it
# scrolls to the end.  Pure page script, outside Bokeh's layout (Bokeh
# reasserts its own inline sizes, so the chip is position:fixed and follows
# the area's bounding box).  Installed once with the page.
#
# Not shown all the time (Darrell, 2026-12-28: it covered the plots): a
# chip shows for SHOW_MS when content first becomes hidden (a new layout,
# a resize, more rows), and otherwise only while the pointer is in the
# strip of the plot area along the edge it points to (EDGE_PX), i.e. when
# the user goes toward what is hidden.  Over the plots themselves it stays
# out of the way.
MORE_BELOW_JS = r"""
(function () {
  function findArea(root) {
    const hit = root.querySelector && root.querySelector('.cv-plot-area');
    if (hit) return hit;
    const all = root.querySelectorAll ? root.querySelectorAll('*') : [];
    for (const el of all) {
      if (el.shadowRoot) { const f = findArea(el.shadowRoot); if (f) return f; }
    }
    return null;
  }
  let area = null, chip = null, chipR = null;
  const SHOW_MS = 4000, EDGE_PX = 72;
  let px = null, py = null;              // the pointer, in the window
  let wasHidden = false, wasHiddenR = false, until = 0, untilR = 0;
  let lastH = 0, lastW = 0;
  let queued = false;
  function soon() {
    if (queued) return;
    queued = true;
    requestAnimationFrame(() => { queued = false; update(); });
  }
  document.addEventListener('pointermove', (e) => { px = e.clientX; py = e.clientY; soon(); },
                            {capture: true, passive: true});
  // the pointer left the page (mouseleave on <html> itself, not the
  // capture of every element's leave)
  document.documentElement.addEventListener('mouseleave', () => { px = py = null; soon(); });
  window.addEventListener('blur', () => { px = py = null; soon(); });
  function inside(r) {
    return px !== null && px >= r.left && px <= r.right && py >= r.top && py <= r.bottom;
  }
  // "More to the right" (2026-10-14): plots wider than the window
  // (column_width) scroll sideways inside the plot area, and on a Mac the
  // scrollbar stays hidden until used, so the right-hand plot just looked
  // cut off.  Same style, pinned to the area's right edge.
  function ensureChipR() {
    if (chipR) return chipR;
    chipR = document.createElement('div');
    chipR.textContent = 'more to the right \u25B8';
    Object.assign(chipR.style, {
      position: 'fixed', zIndex: 50, padding: '2px 12px', borderRadius: '10px',
      font: '12px system-ui, sans-serif', cursor: 'pointer', display: 'none',
      background: 'rgba(137,180,250,0.92)', color: '#11111b',
      boxShadow: '0 1px 6px rgba(0,0,0,0.45)', transform: 'translateY(-50%)'});
    chipR.title = 'The plots are wider than the window: click to scroll right';
    chipR.addEventListener('click', () => {
      if (area) area.scrollTo({left: area.scrollWidth, behavior: 'smooth'});
    });
    document.body.appendChild(chipR);
    return chipR;
  }
  function ensureChip() {
    if (chip) return chip;
    chip = document.createElement('div');
    chip.textContent = '\u25BE more below \u2014 color bars / info';
    Object.assign(chip.style, {
      position: 'fixed', zIndex: 50, padding: '2px 12px', borderRadius: '10px',
      font: '12px system-ui, sans-serif', cursor: 'pointer', display: 'none',
      background: 'rgba(137,180,250,0.92)', color: '#11111b',
      boxShadow: '0 1px 6px rgba(0,0,0,0.45)', transform: 'translateX(-50%)'});
    chip.title = 'The plot area scrolls: click to show what is below';
    chip.addEventListener('click', () => {
      if (area) area.scrollTo({top: area.scrollHeight, behavior: 'smooth'});
    });
    document.body.appendChild(chip);
    return chip;
  }
  function update() {
    if (!area || !area.isConnected) {
      area = findArea(document);
      if (area) area.addEventListener('scroll', update, {passive: true});
    }
    if (!area) return;
    const c = ensureChip();
    const hidden = area.scrollHeight - area.clientHeight - area.scrollTop;
    const r = area.getBoundingClientRect();
    const now = Date.now();
    // newly hidden, or the content's size changed while hidden: show a while
    if (hidden > 8 && (!wasHidden || Math.abs(area.scrollHeight - lastH) > 8)) until = now + SHOW_MS;
    wasHidden = hidden > 8;
    lastH = area.scrollHeight;
    const bottom = Math.min(r.bottom, window.innerHeight);
    const nearBottom = inside(r) && py >= bottom - EDGE_PX;
    if (hidden > 8 && r.height > 0 && (now < until || nearBottom)) {
      c.style.left = (r.left + r.width / 2) + 'px';
      c.style.top = (r.bottom - 26) + 'px';
      c.style.display = 'block';
    } else {
      c.style.display = 'none';
    }
    const cr = ensureChipR();
    const hiddenR = area.scrollWidth - area.clientWidth - area.scrollLeft;
    if (hiddenR > 8 && (!wasHiddenR || Math.abs(area.scrollWidth - lastW) > 8)) untilR = now + SHOW_MS;
    wasHiddenR = hiddenR > 8;
    lastW = area.scrollWidth;
    const right = Math.min(r.left + area.clientWidth, window.innerWidth);
    const nearRight = inside(r) && px >= right - EDGE_PX;
    if (hiddenR > 8 && r.width > 0 && (now < untilR || nearRight)) {
      cr.style.left = '';
      cr.style.right = (window.innerWidth - (r.left + area.clientWidth) + 8) + 'px';
      cr.style.top = (r.top + Math.min(r.height, area.clientHeight) / 2) + 'px';
      cr.style.display = 'block';
    } else {
      cr.style.display = 'none';
    }
  }
  window.addEventListener('resize', update);
  setInterval(update, 700);   // content (color bars, info items) changes size
})();
"""


# Orphaned-twin guards (2026-09; see test_checkbox_guard.py and the comments
# below): with no Bokeh server, a widget's model can get a second view that
# is never rendered yet still receives property changes; Select,
# RadioButtonGroup, DataTable, SlickGrid and CheckboxGroup each threw on
# that.  Seen when the gear tabs were added to a Tabs widget on a gear click
# (2026-09).  The gear columns that replaced the tabs (issue #50) are in the
# page from the start, but they are laid out twice (the Side by Side and the
# Over / Under containers), so the guards are kept: installed at page load
# (_build_layout) and again by doPlot.  Defines
# window.__cvInstallSelectViewGuard(); idempotent.
VIEW_GUARD_JS = """
if (!window.__cvInstallSelectViewGuard) {
    window.__cvInstallSelectViewGuard = function() {
        // Part 4/5 (2026-09): generalized to also guard RadioButtonGroup
        // and DataTable -- see gear_click_js's identical definition
        // (kept here too for the idempotent-either-script-first reason
        // above) for the full rationale on each.
        // CheckboxGroup (2026-09): the per-axis colorize checklists and
        // the info-display "Cursor readout" checkbox are CheckboxGroups
        // inside dynamically-added gear tabs, so they get the same
        // orphaned twin.  Unlike the guards below, this one CANNOT patch
        // a prototype method that runs later: CheckboxGroupView's
        // `active` handler is an arrow function created inside
        // connect_signals() (Bokeh 3.10), and it iterates
        // `enumerate(this._inputs)` -- _inputs is only assigned in
        // render(), which the orphan never runs, so a click throws
        // "undefined is not iterable".  What CAN be patched is
        // connect_signals() itself: give every view a harmless empty
        // _inputs BEFORE that handler exists (render() replaces it on
        // the real view).  That has to happen before the tab is added,
        // so this block is synchronous, not deferred like the ones
        // below -- possible because the permanent sidebar's
        // correlation CheckboxGroup is always rendered, so an instance
        // to reach the shared prototype through always exists.
        if (!window.__cvCheckboxGroupViewGuarded) {
            try {
                const findCbg = function(v) {
                    if (v.model && v.model.type === 'CheckboxGroup') return v;
                    if (v._child_views) {
                        for (const c of v._child_views.values()) {
                            const f = findCbg(c);
                            if (f) return f;
                        }
                    }
                    return null;
                };
                const roots0 = (window.Bokeh && Bokeh.index)
                    ? (Bokeh.index.roots || Object.values(Bokeh.index)).map(function(e) { return e.model_view || e; })
                    : [];
                let cbg = null;
                for (let i = 0; i < roots0.length && !cbg; i++) cbg = findCbg(roots0[i]);
                if (cbg) {
                    const cproto = cbg.constructor.prototype;
                    const orig_connect = cproto.connect_signals;
                    cproto.connect_signals = function() {
                        if (this._inputs == null) this._inputs = [];
                        return orig_connect.apply(this, arguments);
                    };
                    window.__cvCheckboxGroupViewGuarded = true;
                }
            } catch (e) {
                console.warn('[cubevis] CheckboxGroup view guard not installed:', e);
            }
        }
        if (window.__cvSelectViewGuarded && window.__cvRadioButtonGroupViewGuarded &&
            window.__cvDataTableViewGuarded && window.__cvSlickGridStyleGuarded &&
            window.__cvCheckboxGroupViewGuarded) return;
        setTimeout(function() {
            function findView(v, want_type, predicate) {
                if (v.model && v.model.type === want_type &&
                    (!predicate || predicate(v))) return v;
                if (v._child_views) {
                    for (const c of v._child_views.values()) {
                        const found = findView(c, want_type, predicate);
                        if (found) return found;
                    }
                }
                return null;
            }
            const roots = (window.Bokeh && Bokeh.index)
                ? (Bokeh.index.roots || Object.values(Bokeh.index)).map(function(e) { return e.model_view || e; })
                : [];
            if (!window.__cvSelectViewGuarded) {
                let found = null;
                for (let i = 0; i < roots.length; i++) {
                    found = findView(roots[i], 'Select');
                    if (found) break;
                }
                if (found) {
                    const proto = found.constructor.prototype;
                    const orig  = proto._update_value;
                    proto._update_value = function() {
                        if (!this.input_el) return;
                        return orig.apply(this, arguments);
                    };
                    window.__cvSelectViewGuarded = true;
                }
            }
            if (!window.__cvRadioButtonGroupViewGuarded) {
                let found = null;
                for (let i = 0; i < roots.length; i++) {
                    found = findView(roots[i], 'RadioButtonGroup');
                    if (found) break;
                }
                if (found) {
                    const proto = found.constructor.prototype;
                    const orig  = proto._update_active;
                    proto._update_active = function() {
                        if (!this._buttons) return;
                        return orig.apply(this, arguments);
                    };
                    window.__cvRadioButtonGroupViewGuarded = true;
                }
            }
            if (!window.__cvDataTableViewGuarded) {
                let found = null;
                for (let i = 0; i < roots.length; i++) {
                    found = findView(roots[i], 'DataTable');
                    if (found) break;
                }
                if (found) {
                    const proto = found.constructor.prototype;
                    const orig  = proto.updateSelection;
                    proto.updateSelection = function() {
                        if (!this.grid) return;
                        return orig.apply(this, arguments);
                    };
                    const orig_render_table = proto._render_table;
                    proto._render_table = function() {
                        if (!this.wrapper_el) return;
                        return orig_render_table.apply(this, arguments);
                    };
                    window.__cvDataTableViewGuarded = true;
                }
            }
            if (!window.__cvSlickGridStyleGuarded) {
                let found = null;
                for (let i = 0; i < roots.length; i++) {
                    found = findView(roots[i], 'DataTable', function(v) { return !!v.grid; });
                    if (found) break;
                }
                if (found) {
                    const proto = Object.getPrototypeOf(found.grid);
                    const orig  = proto.getColumnCssRules;
                    proto.getColumnCssRules = function(idx) {
                        try {
                            return orig.call(this, idx);
                        } catch (e) {
                            return {left: {style: {}}, right: {style: {}}};
                        }
                    };
                    window.__cvSlickGridStyleGuarded = true;
                }
            }
        }, 0);
    };
}
"""


# The page's own background, before anything renders (the dark theme's;
# the theme switch changes it).  An init script.
PAGE_BACKGROUND_JS = """
document.body.style.background            = '#181825';
document.documentElement.style.background = '#181825';
"""

# The light theme's overrides for the window's frame (active while
# document.body has class "cv-light"): the drawers (.cv-sidebar), the rail
# and the flag strip, and the widgets in them.
#
# html/body height:100% (2026-09): needed for the root column's own
# sizing_mode="stretch_both" (root_column) to have a definite ancestor
# height to stretch against -- verified in a headless browser.
PAGE_CSS = """<style>
html, body { height: 100%; margin: 0; }
.cv-light .cv-sidebar { background: #f8f8f0 !important; border-right: 1px solid #ccc !important; }
.cv-light .cv-rail, .cv-light .cv-flag-strip { background: #f0f0e8 !important; border-color: #ccc !important; }
.cv-light .cv-flag-strip .bk-input { background: #ffffff !important; color: #222222 !important; }
.cv-light .cv-flag-strip label { color: #222222 !important; }
.cv-light .cv-sidebar .bk-input { background: #ffffff !important; color: #222222 !important; border-color: #aaa !important; }
.cv-light .cv-sidebar select.bk-input option { background: #fff; color: #222; }
.cv-light .cv-sidebar .bk-input-group label,
.cv-light .cv-sidebar .bk-label,
.cv-light .cv-sidebar label { color: #222222 !important; }
.cv-light .cv-sidebar .bk-btn { background: #f0f0f0 !important; color: #222 !important; border-color: #aaa !important; }
.cv-light .cv-sidebar .bk-btn.bk-active { background: #2563eb !important; color: #fff !important; border-color: #2563eb !important; }
</style>"""


def page_css_div():
    """A hidden Div carrying ``PAGE_CSS``; the root column's first child."""
    from bokeh.models import Div
    return Div(text=PAGE_CSS, width=0, height=0, styles={"display": "none"})


def body_row(*children):
    """The window's body: the rail, the drawer container, then the plot
    areas, side by side.  ``position: relative``, so an unpinned drawer
    (``position: absolute``) is placed in this row, over the plots."""
    from bokeh.layouts import row
    return row(*children, sizing_mode="stretch_both",
               styles={"position": "relative"})


def root_column(*children, uid: str):
    """The window's root: the page CSS, the toolbar, the body, then what
    goes below it (the status area last but one, as visplot has it).

    ``sizing_mode="stretch_both"`` (2026-09, verified in a headless
    browser): the plot area and the body around it fill the browser
    window and give room back on resize, by Bokeh's own layout, which
    reasserts its inline heights continuously -- an outside override is
    silently undone.  ``cv-root-<uid>`` scopes the window's keys and
    drawer calls."""
    from bokeh.layouts import column
    return column(*children, sizing_mode="stretch_both",
                  css_classes=["cv-root", f"cv-root-{uid}"])


def on_document_ready(app_context, cb, *, description: str, tab_scripts=None) -> None:
    """Run the CustomJS *cb* once the page has loaded.

    With an app context (``add_init_script``), as an init script: they run
    as the page loads, in a tab and in a notebook alike, and belong to this
    window alone (2026-12-11: the page a tab gets is saved from the app
    context, so ``DocumentReady`` on ``curdoc()`` never ran there).
    Without one, ``DocumentReady`` on ``curdoc()``; that document is the
    process's, so a window in a tab of its own notes its callbacks in
    ``tab_scripts`` for the next window to drop (issue #49)."""
    if app_context is not None and hasattr(app_context, "add_init_script"):
        app_context.add_init_script(code=cb.code, args=dict(cb.args),
                                    description=description)
        return
    from bokeh.events import DocumentReady
    from bokeh.io import curdoc
    curdoc().js_on_event(DocumentReady, cb)
    if tab_scripts is not None:
        tab_scripts.append(cb)
