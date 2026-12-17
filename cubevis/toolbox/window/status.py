"""The status area at the bottom of the window, and the help shown in it.

Moved from ``cubevis/toolbox/visplot/visibility_plotter.py`` (M0a,
2026-12-16; ``devel/notes/drs/calplot/calplot_c1_proposal.md`` section
10), unchanged but for the names, which lose their leading underscore.
visplot imports each under its old name.
"""


# Height of the status / help area at the bottom of the window: five lines
# of help text at 12 px.  Fixed, so showing help never moves anything.
STATUS_HEIGHT     = 96


# Showing and hiding status-area help (2026-11-18).  Help takes the
# status row's place -- except that a warning (a notify message with ⚠,
# e.g. "Scan: '2-15' ..." from Plot or from Return in the Scan box) stays
# on its own line above the help, which then gets the rest of the area.
# Before, any hover hid the warning, so it could be seen only with the
# pointer on the edge of a control.  Args: hint, status_row, status_div,
# notify_div, and optionally all_hints (the others to hide).
HINT_ALERT_ROW_PX = 26


SHOW_HINT_JS = f"""
if (typeof all_hints !== 'undefined' && all_hints)
    for (const h of all_hints) {{ if (h !== hint) h.visible = false; }}
const _alert = !!(notify_div && /\u26a0/.test(notify_div.text || ''));
if (status_div) status_div.visible = !_alert;
status_row.visible = _alert;
// With the summary hidden, the warning has the row: start it at the left,
// beside the sidebar, rather than at the far right edge.
if (notify_div) notify_div.styles = Object.assign({{}}, notify_div.styles,
    {{'text-align': _alert ? 'left' : 'right'}});
hint.styles = Object.assign({{}}, hint.styles,
    {{'max-height': (_alert ? {STATUS_HEIGHT - HINT_ALERT_ROW_PX} : {STATUS_HEIGHT}) + 'px'}});
hint.visible = true;
// Its \u24d8 when it has an entry (help_text.CUE_JS, installed at load).
if (window.__cvHelpCue) window.__cvHelpCue(hint);
"""


# The notify text changed (a Plot reply, Return in the Scan box) while a
# help is showing: lay the status area out again, so a new warning
# appears above the help at once and a cleared one gives the help back
# its room.  Args: all_hints, status_row, status_div; cb_obj the notify Div.
NOTIFY_CHANGED_JS = f"""
const _shown = all_hints.find(h => h.visible);
if (!_shown) return;
const _alert = /\u26a0/.test(cb_obj.text || '');
status_div.visible = !_alert;
status_row.visible = _alert;
cb_obj.styles = Object.assign({{}}, cb_obj.styles, {{'text-align': _alert ? 'left' : 'right'}});
_shown.styles = Object.assign({{}}, _shown.styles,
    {{'max-height': (_alert ? {STATUS_HEIGHT - HINT_ALERT_ROW_PX} : {STATUS_HEIGHT}) + 'px'}});
if (window.__cvHelpCue) window.__cvHelpCue(_shown);
"""


HIDE_HINT_JS = """
hint.visible = false;
if (notify_div) notify_div.styles = Object.assign({}, notify_div.styles, {'text-align': 'right'});
if (status_div) status_div.visible = true;
status_row.visible = true;
if (window.__cvHelpCue) { window.__cvHelpCue(hint); window.__cvHelpCue(notify_div); window.__cvHelpCue(status_div); }
"""


# A status-row text changed (a Plot reply, a check in the browser, the
# flagging code): its \u24d8 if the new text carries a help marker.
STATUS_TEXT_CUE_JS = "if (window.__cvHelpCue) window.__cvHelpCue(cb_obj);"
