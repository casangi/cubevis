"""flagging.strip
=================
The flag controls' frame, shared by the cubevis applications that edit
flags (M0c3, 2026-12-17; moved from visplot's ``flag_controls`` and
``visibility_plotter``).

What is here
------------
* **The flag strip** under the plots (issue #55): ``strip_row`` lays it
  out; ``add_strip_pin`` puts its 📌 at its start; ``FLAG_STRIP_JS`` (with
  ``strip_init_script``) shows it only while flagging -- a Flag / Unflag
  tool chosen on a panel, the Flag drawer open -- or while pinned, and
  ``watch_flag_tools`` tells it when a panel's tool changes.
* **Undo / Redo / Clear** (``undo_buttons``) and **the Export / commit
  menu's widgets** (``export_menu``): the menu, its list of backups or
  saved files, the file box and Go; ``wire_flag_actions`` connects them
  to ``flagging.menu.FlagFileMenu`` through the application's comm.
* **The browser side of a reply** (``FLAG_RESPONSE_JS``,
  ``cvApplyFlagResponse``): the notice, the status line, the pending
  count, the confirmation box, and redrawing the panels whose flags
  changed.

What is the application's: what the strip holds besides Undo and the
count (visplot: the flag reaches and the reason), the help names of its
parts, and its ``response_args`` -- the models ``cvApplyFlagResponse``
touches: ``notify_div``, ``status_div``, ``info_div``, ``preview_div``,
``preview_box`` and ``ranges`` (one x range per panel; a panel is redrawn
by emitting its range's ``end`` change).

Package location
----------------
``cubevis/cubevis/toolbox/flagging/strip.py``
"""

from __future__ import annotations

__all__ = ["FLAG_RESPONSE_JS", "ACTION_JS", "EXPORT_JS", "BACKUP_LIST_JS",
           "FLAG_STRIP_JS", "FLAG_STRIP_UPDATE_JS", "undo_buttons", "export_menu",
           "wire_flag_actions", "strip_row", "add_strip_pin", "watch_flag_tools",
           "strip_init_script"]


# ---------------------------------------------------------------------- #
# Browser side (no Bokeh server: responses are applied explicitly)        #
# ---------------------------------------------------------------------- #

FLAG_RESPONSE_JS = r"""
function cvApplyFlagResponse(resp) {
    if (!resp) return;
    if (resp.notify_text != null && notify_div) {
        notify_div.text = resp.notify_text;
        if (resp.notify_color != null)
            notify_div.styles = {...notify_div.styles, color: resp.notify_color};
    }
    if (resp.status_text != null && status_div) status_div.text = resp.status_text;
    if (resp.flag_info != null && info_div) info_div.text = resp.flag_info;
    if (resp.preview && preview_box) {
        preview_div.text = resp.preview.html;
        preview_box.tags = [resp.preview.id];
        preview_box.visible = true;
    }
    if (resp.preview_closed && preview_box) preview_box.visible = false;
    // Re-render the visible panels at their current viewport: emitting the
    // x-range 'end' change runs each figure's own pan/zoom re-render
    // callback, and the Python side re-queries a panel whose pending-flag
    // state changed before drawing it.
    const idx = resp.refresh || [];
    if (idx.length && window.__cvSetBusy) {
        // Bridge the pan/zoom re-render's 300 ms debounce: each panel's
        // re-render request sets busy itself only when it is actually sent,
        // so without this hold the cursor went idle between this reply and
        // the redraw.  Released once those requests are under way.
        window.__cvSetBusy(true);
        setTimeout(function() { window.__cvSetBusy(false); }, 450);
    }
    for (const i of idx) {
        const r = ranges[i];
        if (r) r.properties.end.change.emit();
    }
}
"""

# Undo / Redo / Clear (and any other plain action): args comm, msg_id,
# action, and the response args.  A confirmation box open sends its id.
ACTION_JS = r"""
window.__cvSetBusy(true);
const payload = {action: action};
if (preview_box && preview_box.tags && preview_box.tags.length) payload.id = preview_box.tags[0];
comm.send(msg_id, payload, (resp) => { window.__cvSetBusy(false); cvApplyFlagResponse(resp); });
"""

# Go in the Export / commit menu: args comm, msg_id, exp_sel, exp_path,
# exp_backups, and the response args.
EXPORT_JS = r"""
window.__cvSetBusy(true);
comm.send(msg_id, {action: 'export', kind: exp_sel.value, path: exp_path.value || ''},
          (resp) => {
              window.__cvSetBusy(false);
              if (resp && resp.export_path != null) exp_path.value = resp.export_path;
              cvApplyFlagResponse(resp);
          });
"""

# Choosing in the Export / commit menu: fills the list of backups or saved
# files for Restore or Load.  Same args as EXPORT_JS.
BACKUP_LIST_JS = r"""
// "Restore" lists the commit backups next to the data; "Load flags from
// JSON" lists the saved flag files (working directory and next to the
// data, those of this data first).  Picking one fills the file box,
// which still takes any typed path.
const listing = {restore: ['list_backups', 'Existing backups (newest first)', '(no backups found)'],
                 load: ['list_json', 'Flag files found (this data first, newest first)',
                        '(no flag files found)']}[exp_sel.value];
if (!listing) {
    exp_backups.visible = false;
} else {
    window.__cvSetBusy(true);
    exp_backups.title = listing[1];
    comm.send(msg_id, {action: 'export', kind: listing[0], path: ''}, (resp) => {
        window.__cvSetBusy(false);
        const items = (resp && resp.backups) || [];
        exp_backups.options = items.length ? items : [['', listing[2]]];
        exp_backups.value = items.length ? items[0][0] : '';
        if (items.length) exp_path.value = items[0][0];
        exp_backups.visible = true;
        cvApplyFlagResponse(resp);
    });
}
"""

# The flag strip (issue #55, revision 2): shown while flagging -- a Flag or
# Unflag tool chosen on a panel, or the Flag drawer open -- or while its
# pin is on; otherwise it is out of the way.  Args: uid, strip, pin, tools,
# toolbars (each panel figure's: a tool is chosen when it is active_drag).
# window.__cvFlagStripFor[uid].update() is called on each of those changes.
FLAG_STRIP_JS = r"""
const update = function () {
    const dr = (window.__cvDrawerFor || {})[uid];
    const drawer = !!(dr && dr.state && dr.state.open === 'flag');
    const tool = toolbars.some(tb => tb && tools.indexOf(tb.active_drag) >= 0);
    const show = !!pin.active || drawer || tool;
    if (strip.visible !== show) strip.visible = show;
};
window.__cvFlagStripFor = window.__cvFlagStripFor || {};
window.__cvFlagStripFor[uid] = {update};
update();
"""
FLAG_STRIP_UPDATE_JS = ('const _f = (window.__cvFlagStripFor || {})[uid]; i'
                        'f (_f) setTimeout(_f.update, 0);')


# ---------------------------------------------------------------------- #
# Widgets                                                                #
# ---------------------------------------------------------------------- #

def undo_buttons(width: int) -> dict:
    """``{"undo", "redo", "clear": Button}``, a third of *width* each."""
    from bokeh.models import Button
    return {k: Button(label=lab, width=width // 3 - 4, button_type="default")
            for k, lab in (("undo", "Undo"), ("redo", "Redo"), ("clear", "Clear"))}


def export_menu(options: list, width: int) -> dict:
    """The Export / commit menu's widgets: ``{"sel", "backups", "path",
    "go"}``.  *options* is ``FlagFileMenu.export_options()``.

    For Restore and Load, ``backups`` lists the backups or the saved flag
    files found (filled when chosen, ``BACKUP_LIST_JS``); picking one puts
    its path in the file box, which still accepts any typed path.
    """
    from bokeh.models import Button, Select, TextInput
    sel = Select(title="Export / commit", value="json", width=width, options=options)
    path = TextInput(title="File (optional; required to load / restore)",
                     placeholder="default: <data name>.<kind>.<date-time>.<ext>",
                     width=width)
    go = Button(label="Go", width=width, button_type="primary")
    backups = Select(title="Existing backups (newest first)", value="",
                     options=[("", "\u2014")], width=width, visible=False)
    return {"sel": sel, "backups": backups, "path": path, "go": go}


def wire_flag_actions(export: dict, buttons: dict, *, comm, msg_id: str,
                      response_args: dict, prefix_js: str = "") -> None:
    """Connect the menu (``export_menu``) and *buttons* (``{action:
    Button}``, e.g. ``undo_buttons``) to the application's comm.
    *prefix_js* goes before each script: it must define
    ``cvApplyFlagResponse`` (``FLAG_RESPONSE_JS``) and
    ``window.__cvSetBusy``."""
    from bokeh.models import CustomJS
    sel, path, backups = export["sel"], export["path"], export["backups"]
    export["go"].js_on_click(CustomJS(args=dict(comm=comm, msg_id=msg_id, exp_sel=sel,
                                                exp_path=path, exp_backups=backups,
                                                **response_args),
                                      code=prefix_js + EXPORT_JS))
    sel.js_on_change("value", CustomJS(
        args=dict(comm=comm, msg_id=msg_id, exp_sel=sel, exp_path=path,
                  exp_backups=backups, **response_args),
        code=prefix_js + BACKUP_LIST_JS))
    backups.js_on_change("value", CustomJS(
        args=dict(exp_path=path, exp_backups=backups),
        code="if (exp_backups.value) exp_path.value = exp_backups.value;"))
    for key, b in list(buttons.items()):
        b.js_on_click(CustomJS(args=dict(comm=comm, msg_id=msg_id, action=key,
                                         **response_args),
                               code=prefix_js + ACTION_JS))


def strip_row(*children):
    """The flag strip: *children* in a row under the plots, wrapping in a
    narrow window, in the bar colors (``--cv-bar-bg``, ``--cv-bar-border``)."""
    from bokeh.layouts import row
    return row(*children, css_classes=["cv-flag-strip"],
               styles={"flex-wrap": "wrap", "background": "var(--cv-bar-bg, #181825)",
                       "border-top": "1px solid var(--cv-bar-border, #45475a)",
                       "padding": "2px 6px"})


def add_strip_pin(strip, *, uid: str, stylesheets, hover=None):
    """Put the strip's 📌 at its start and hide the strip until
    ``FLAG_STRIP_JS`` shows it; returns the pin (a ``Toggle``).  *hover*
    wraps the pin for its help (``hover(widget)``)."""
    from bokeh.layouts import column
    from bokeh.models import CustomJS, Toggle
    # Its pin is on the bar itself, as the drawer's is on the drawer
    # (Darrell, 2026-12-10: one Flag tab, a pin for each part; a "Flag bar"
    # tab at the bottom of the rail sat oddly above the bar it opened).
    # To bring the bar back when it is hidden: the Flag tab (the drawer
    # open shows it), a Flag tool, or B.
    pin = Toggle(label="\U0001f4cc", active=False, width=30, height=26,
                 button_type="default", stylesheets=list(stylesheets),
                 margin=(16, 6, 0, 6))
    pin.js_on_change("active", CustomJS(args={"uid": uid}, code=FLAG_STRIP_UPDATE_JS))
    strip.children = ([column(hover(pin) if hover else pin, width=44, min_width=44)]
                      + list(strip.children))
    strip.visible = False
    return pin


def watch_flag_tools(toolbars, uid: str) -> None:
    """Re-check the strip when a Flag / Unflag tool is chosen on a panel:
    each figure's toolbar's ``active_drag`` (a js_on_change on the
    FlagTool's own "active" breaks the page: "n.connect is not a
    function" in BokehJS 3.10)."""
    from bokeh.models import CustomJS
    for tb in toolbars:
        tb.js_on_change("active_drag", CustomJS(args={"uid": uid}, code=FLAG_STRIP_UPDATE_JS))


def strip_init_script(app_context, *, uid: str, strip, pin, tools, toolbars) -> None:
    """Install ``FLAG_STRIP_JS`` for *strip* as a page script."""
    app_context.add_init_script(
        code=FLAG_STRIP_JS,
        args=dict(uid=uid, strip=strip, pin=pin, tools=list(tools), toolbars=list(toolbars)),
        description="flag strip")
