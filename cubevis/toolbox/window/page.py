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
        console.warn('[visplot] TextInput view guard not installed:', e);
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
