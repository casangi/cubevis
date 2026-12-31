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


def hover(widget, hint, *, status_row, all_hints, status_div=None, notify_div=None):
    """*widget* wrapped so the help row *hint* shows in the status area
    while the pointer is over it; returns what to put in the layout in the
    widget's place.  Moved from visplot's ``_hover`` (M0d, 2026-12-18),
    which now calls it.

    The wrapper is an ``EvHover`` (``cubevis.bokeh.models``), which
    reports the pointer entering and leaving it -- something stock Bokeh
    widgets do not do.  A Bokeh input widget's title is part of the
    widget, so wrapping a ``Select`` covers its title and its dropdown; for
    a control whose title is a separate Div, wrap the column that holds
    both.  Showing one help hides the others (*all_hints*), so help is
    never doubled up when the pointer moves straight from one control to
    the next; a warning stays visible above it (``SHOW_HINT_JS``).

    With no *hint* or no *status_row*, *widget* is returned unwrapped:
    missing help must never break a window."""
    if hint is None or status_row is None:
        return widget
    from bokeh.events import MouseEnter, MouseLeave
    from bokeh.models import CustomJS
    from cubevis.bokeh.models import EvHover
    kw = {}
    if getattr(widget, "width", None) is not None:
        kw["width"] = widget.width
    wrap = EvHover(child=widget, **kw)
    args = {"hint": hint, "status_row": status_row, "all_hints": list(all_hints),
            "status_div": status_div, "notify_div": notify_div}
    wrap.js_on_event(MouseEnter, CustomJS(args=args, code=SHOW_HINT_JS))
    wrap.js_on_event(MouseLeave, CustomJS(args=args, code=HIDE_HINT_JS))
    return wrap


# ---------------------------------------------------------------------------
# The status area as models (M0b1, 2026-12-16): moved from visplot's
# ``_build_status_bar``.  What the area shows -- the status text and the
# help rows -- is the application's; how it is built is shared.
# ---------------------------------------------------------------------------

# A help row (cyan), the status line (green) and the message line (red,
# right half of the status row).
HINT_STYLE = {
    "font-size":   "12px",
    "font-family": "monospace",
    "padding":     "4px 10px",
    "background":  "#181825",
    "color":       "#89dceb",     # cyan — distinct from status green
    "border-top":  "1px solid #45475a",
}
STATUS_STYLE = {
    "font-size":   "12px",
    "font-family": "monospace",
    "padding":     "4px 10px",
    "background":  "#181825",
    "color":       "#a6e3a1",
    "border-top":  "1px solid #45475a",
}
NOTIFY_STYLE = {
    "font-size":    "12px",
    "font-family":  "monospace",
    "padding":      "4px 10px",
    "background":   "#181825",
    "color":        "#f38ba8",
    "min-height":   "18px",
    "text-align":   "right",
    "border-top":   "1px solid #45475a",
    "border-left":  "1px solid #45475a",
}


class StatusArea:
    """The status area at the bottom of a cubevis window.

    One row holds the status line (the data set and what is shown, green,
    left) and the message line (flagging feedback and warnings, red,
    right).  Below it are help rows, one per control that has help, all
    hidden until the pointer is over their control; one showing replaces
    the status row (``SHOW_HINT_JS`` / ``HIDE_HINT_JS``).  The area has a
    fixed height, so showing help never moves anything above it.

    Use: make it with the status text, make each help row with
    :meth:`hint`, then :meth:`finish` with every help row, in the order the
    application keeps them, to get the area's column::

        area = StatusArea(status_text)
        hint_scan = area.hint(("", "vp-scan"))
        ...
        col = area.finish([hint_scan, ...])

    ``status_div``, ``notify_div`` and ``status_row`` are the application's
    to update (messages, the status text).

    A control gets its help with :meth:`hover` (M0d): make every help row
    first, since showing one hides the others::

        hints = {"scan": area.hint(("Scan: ...", "vp-scan")), ...}
        area.all_hints = list(hints.values())
        layout_item = area.hover(scan_box, hints["scan"])
    """

    def __init__(self, status_text: str = ""):
        from bokeh.layouts import row
        from bokeh.models import Div
        # cv_status_row: ? reads these only while the status row shows
        # (help_text.OPEN_HELP_JS); a message may carry a help marker.
        self.status_div = Div(
            text        = status_text,
            sizing_mode = "stretch_width",
            visible     = True,
            tags        = [{"cv_status_row": True}],
            styles      = dict(STATUS_STYLE),
        )
        self.notify_div = Div(
            text        = "",
            sizing_mode = "stretch_width",
            tags        = [{"cv_status_row": True}],
            styles      = dict(NOTIFY_STYLE),
        )
        # Shared status-bar line: dataset/config summary (green) on the
        # left half, flagging feedback (red) on the right half.  Both
        # halves hide together while a help row shows, which needs the
        # full row width for itself.
        self.status_row = row(
            self.status_div, self.notify_div,
            sizing_mode="stretch_width",
        )
        self.column = None

    @staticmethod
    def hint(spec):
        """A help row, hidden.  ``spec`` is a plain string, or (tracking,
        label) as in :mod:`.help_text`: the label (the documentation entry
        **?** opens) rides in the Div's tags, where the key handler finds
        the one showing."""
        from bokeh.models import Div
        from . import help_text as _helptext
        tracking, label = _helptext.split_spec(spec)
        return Div(text=tracking, sizing_mode="stretch_width",
                   visible=False, styles=dict(HINT_STYLE),
                   tags=_helptext.help_tag(label))

    #: every help row, which showing one hides (set before :meth:`hover`)
    all_hints: list = []

    def hover(self, widget, hint):
        """*widget* wrapped to show *hint* while the pointer is over it
        (:func:`hover`, with this area's rows); *widget* itself when *hint*
        is None."""
        return hover(widget, hint, status_row=self.status_row, all_hints=self.all_hints,
                     status_div=self.status_div, notify_div=self.notify_div)

    def finish(self, hints: list):
        """The area's column, with ``hints`` (every help row) below the
        status row.  Each help row is capped at the area's height and
        scrolls inside it (2026-10-09: a growing status area shrank
        everything above it, so a control near the bottom of the sidebar
        moved out from under the pointer)."""
        from bokeh.layouts import column
        from bokeh.models import CustomJS
        hints = list(hints)
        for d in hints:
            d.styles = {**dict(d.styles or {}), "max-height": f"{STATUS_HEIGHT}px",
                        "overflow-y": "auto"}
        self.notify_div.js_on_change("text", CustomJS(
            args={"all_hints": hints, "status_row": self.status_row,
                  "status_div": self.status_div},
            code=NOTIFY_CHANGED_JS))
        for d in (self.notify_div, self.status_div):
            d.js_on_change("text", CustomJS(code=STATUS_TEXT_CUE_JS))
        self.column = column(
            self.status_row,
            *hints,
            sizing_mode="stretch_width",
            height=STATUS_HEIGHT,
            styles={"overflow": "hidden", "background": "#181825"},
        )
        return self.column
