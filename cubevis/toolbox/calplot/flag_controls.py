"""flag_controls.py -- calplot's flagging in the window (slice C2b).

The proposal: ``calplot_c2_proposal_2026-12-22.md`` (the project's notes).

``CalFlagController`` holds calplot's pending flag operations (a
``CalFlagDB``) and what a new one reaches, turns a box or a click on the
one-plot panel into an operation (``flags.delta_from_box`` /
``delta_from_click`` over ``panel.panel_points``: what is drawn there),
keeps the reader's flags in step with the list (``apply_flag_deltas``:
the whole list each time), and answers the page.  The Export / commit
menu (save, load, write, restore, autosave when remote) is the shared
``flagging.menu.FlagFileMenu``, with the reader as its committer.

What the page shows of it is ``build_widgets``: the flag strip under the
plots (its pin, Flag reaches, the reason, Undo / Redo / Clear and the
pending count, ``flagging.strip``), the Flag drawer (how to flag, Show
flagged, the Export / commit menu, "Describe pending flags":
``flag_report.py``) and the confirmation box of a write or restore.

Every reply goes through ``CAL_FLAG_PREFIX_JS``: the shared
``cvApplyFlagResponse`` (notice, status line, pending count, confirmation
box), then calplot's own ``window.__cvCalFlagReply[uid]``, which fills
the panel again with the axes kept (``panels``) or redraws the grid
(``grid``).
"""
from __future__ import annotations

import asyncio
import html
import logging
from typing import Optional, Sequence

from ..flagging.menu import NOTIFY_OK, NOTIFY_WARN, FlagFileMenu
from ..flagging.strip import FLAG_RESPONSE_JS
from .flags import REACHES, CalFlagDB, delta_from_box, delta_from_click, reach_words

__all__ = ["CalFlagController", "CAL_FLAG_PREFIX_JS", "CAL_FLAG_REPLY_JS"]

log = logging.getLogger(__name__)

#: a new operation's reason, at most (visplot's)
REASON_MAX = 120
#: the reach note's colors: wider than drawn (amber), as drawn (muted)
REACH_WARN_COLOR = "#fab387"
REACH_QUIET_COLOR = "var(--cv-muted, #a6adc8)"

#: before every flag reply's script: the shared response handler, then
#: calplot's (``CAL_FLAG_REPLY_JS``).  Its args need ``uid`` besides the
#: shared ones.
CAL_FLAG_PREFIX_JS = FLAG_RESPONSE_JS + r"""
const __cvApplyShared = cvApplyFlagResponse;
cvApplyFlagResponse = function (resp) {
    __cvApplyShared(resp);
    const own = (window.__cvCalFlagReply || {})[uid];
    if (own) own(resp);
};
"""

#: window.__cvCalFlagReply[uid](resp): the panel filled again, its axes
#: kept (``resp.panels``), or the grid drawn again (``resp.grid``: its
#: number of cells); Undo / Redo enabled as the list allows.  Args: uid,
#: grid_key, undo, redo.
CAL_FLAG_REPLY_JS = r"""
window.__cvCalFlagReply = window.__cvCalFlagReply || {};
window.__cvCalFlagReply[uid] = function (resp) {
    if (!resp) return;
    if (resp.can_undo != null) undo.disabled = !resp.can_undo;
    if (resp.can_redo != null) redo.disabled = !resp.can_redo;
    if (resp.panels) {
        const fill = (window.__cvCalPanel || {})[uid];
        if (fill) fill(resp.panels, true);
    } else if (resp.grid != null) {
        const g = (window.__cvGrid || {})[grid_key];
        if (g) g.reload('drawing', resp.grid);
    }
    window.__cvCalFlagged = resp;            // for the browser check
};
"""

# A reach or the reason changed: sent to Python, which says what a flag
# now reaches.  Args: comm, msg_id, reach_cbs {name: Checkbox}, reason_in,
# reach_note, warn, quiet, and the response args.
_CONFIG_JS = r"""
const reach = Object.keys(reach_cbs).filter(k => reach_cbs[k].active);
reach_note.styles = {...reach_note.styles, color: reach.length ? warn : quiet};
window.__cvSetBusy(true);
comm.send(msg_id, {action: 'config', reach: reach, reason: reason_in.value || ''}, (resp) => {
    window.__cvSetBusy(false);
    if (resp && resp.reach_text != null) reach_note.text = resp.reach_text;
    cvApplyFlagResponse(resp);
});
"""


# "Describe pending flags": the tab opened in the click itself (pop-up
# blockers allow window.open only there), filled when Python answers.  As
# visplot's.  Args: comm, msg_id, and the response args.
_REPORT_JS = r"""
let w = null;
try { w = window.open("", "_blank"); } catch (e) { console.warn("[calplot] window.open failed", e); }
if (w) w.document.write("<html><body style='background:#1e1e2e;color:#cdd6f4;" +
                        "font-family:sans-serif'><p>Describing the pending flags…</p></body></html>");
window.__cvSetBusy(true);
comm.send(msg_id, {action: 'report'}, (resp) => {
    window.__cvSetBusy(false);
    cvApplyFlagResponse(resp);
    if (!resp || resp.report_html == null) return;
    if (w && !w.closed) { w.document.open(); w.document.write(resp.report_html); w.document.close(); }
    else if (notify_div) { notify_div.text = "⚠ Pop-up blocked: allow pop-ups to see the description."; }
});
"""


class CalFlagController(FlagFileMenu):
    """calplot's pending flags and their controls (see the module docstring).

    *plotter* is the ``CalPlotter``: its ``reader`` (applies and writes
    the flags), ``panel_points(i)`` (what panel *i* draws, for a box or a
    click), ``after_flags()`` (what to redraw) and ``status_text()``.
    """

    APP_NAME = "calplot"
    DEFAULT_FORMAT = "casa-caltab"
    BACKUP_EXT = ".npz"
    EXPORT_HELP = "cp-flag-export"
    CHANGE_NOUN = "solution"

    def __init__(self, plotter, *, reach: Sequence[str] = (), reason: str = "") -> None:
        self._plotter = plotter
        self.db = CalFlagDB()
        self.reach: tuple = ()
        self.reason = ""
        self.set_reach(reach)
        self.set_reason(reason)
        self._widgets: dict = {}
        self.strip = None
        self.db.add_listener(lambda _v: self.push())
        self._init_menu()

    # ---- what the menu needs ---------------------------------------------------------------

    @property
    def reader(self):
        return self._plotter.reader

    @property
    def is_remote(self) -> bool:
        return bool(getattr(self._plotter, "kernel_name", None))

    def flag_source(self) -> str:
        return str(getattr(self._plotter, "_path", "") or "")

    def write_label(self, caps: dict) -> str:
        return "Write flags to the table"

    def json_header_extra(self) -> dict:
        info = self._plotter.info
        return {"caltype": info.caltype, "antennas": list(info.antennas),
                "spws": [w.id for w in info.spws]}

    def check_loaded(self, header: dict, deltas: list) -> None:
        info = self._plotter.info
        ants, spws = set(info.antennas), {w.id for w in info.spws}
        for d in deltas:
            bad = ({p[1] for p in d.points if p[1] != "*"} - ants) | \
                  ({str(p[2]) for p in d.points if p[2] != "*"} - {str(s) for s in spws})
            if bad:
                raise ValueError("the file's flags name antennas or windows this table does "
                                 f"not have: {', '.join(sorted(map(str, bad))[:6])}")

    def _after_disk_change(self) -> None:
        # a restore dropped the reader's pending flags: put the list back
        self.push()
        # A2: the table's flags changed on disk (a Write, a restore); the
        # visplot tabs of this window group that apply it redraw
        group = getattr(self._plotter, "_window_group", None)
        if group is not None:
            group.notify(self._plotter, "caltable_written", path=self.flag_source(),
                         remote=self.is_remote)

    # ---- the pending list -----------------------------------------------------------------

    def push(self) -> None:
        """Apply the whole pending list to the reader's flags."""
        try:
            self.reader.apply_flag_deltas(self.db.deltas())
        except Exception:
            log.exception("calplot: applying the pending flags failed")

    def set_reach(self, reach: Sequence[str]) -> None:
        reach = [str(r) for r in (reach or ())]
        unknown = [r for r in reach if r not in REACHES]
        if unknown:
            raise ValueError(f"flag_reach: unknown {unknown}; any of {', '.join(REACHES)}")
        self.reach = tuple(r for r in REACHES if r in reach)

    def set_reason(self, reason) -> None:
        self.reason = str(reason or "").strip()[:REASON_MAX]

    def reach_text(self) -> str:
        words = reach_words(self.reach)
        return ("A flag takes what is drawn." if not words
                else "A flag also takes " + "; ".join(words) + ".")

    def counts(self) -> dict:
        try:
            return self.reader.pending_counts()
        except Exception:
            return {"flagged": 0, "unflagged": 0}

    def sharing(self) -> dict:
        """The table flagged elsewhere (``CalTableReader.flag_sharing``);
        empty when it cannot be asked."""
        try:
            return self.reader.flag_sharing() or {}
        except Exception:
            log.debug("calplot: flag_sharing failed", exc_info=True)
            return {}

    def info_text(self) -> str:
        n = len(self.db)
        c = self.counts()
        parts = [f"<b>Pending:</b> {n} operation{'s' if n != 1 else ''}"]
        if c["flagged"] or c["unflagged"]:
            parts.append(f"{c['flagged']:,} flagged, {c['unflagged']:,} unflagged")
        if n:
            sh = self.sharing()
            if sh.get("others"):
                parts.append("also pending in another window")
            if sh.get("conflicts"):
                parts.append(f"{sh['conflicts']:,} written elsewhere and changed back here")
        return " \u2022 ".join(parts)

    def _others_notice(self) -> str:
        """Said once, at a pending list's first operation, when another
        window has pending flags on the table too (``sharing``)."""
        if len(self.db) != 1:
            return ""
        others = self.sharing().get("others") or []
        if not others:
            return ""
        from .sharing import describe
        who = "; ".join(describe(m) for m in others[:3])
        return (f" This table also has pending flags in another window ({html.escape(who)}). "
                "Flags written from either are kept; where both change the same solution, "
                "the last Write wins.")

    def _commit_details(self, rep: dict) -> str:
        """The table written elsewhere before this Write (``reader.commit_pending_flags``)."""
        n = int(rep.get("changed_elsewhere") or 0)
        if not n:
            return ""
        k = int(rep.get("conflicts") or 0)
        return (f"; the table had been written elsewhere ({n:,} solution flag(s)), and these "
                "were applied on top" + (f", changing {k:,} of those back" if k else ""))

    # ---- a box or a click ------------------------------------------------------------------

    def _add(self, d, what: str) -> dict:
        if d is None:
            return self.response(f"No solution {what}; nothing flagged.", NOTIFY_OK,
                                 refresh=False)
        self.db.add(d)
        n = d.n_solutions or 0
        text = f"{'Flagged' if d.flag else 'Unflagged'} {n:,} solution{'s' if n != 1 else ''}"
        if self.reach:
            text += ", reaching " + "; ".join(reach_words(self.reach))
        text += " (not yet written; U undoes)."
        notice = self._others_notice()
        return self.response(text + notice, NOTIFY_WARN if notice else NOTIFY_OK)

    def _panel(self, msg: dict):
        if not self._plotter.in_panel():
            return None, self.response("Flag in one plot: open a cell (click it) first.",
                                       NOTIFY_WARN, refresh=False)
        i = int(msg.get("panel") or 0)
        P = self._plotter.panel_points(i)
        if P is None:
            return None, self.response("That plot is not shown.", NOTIFY_WARN, refresh=False)
        return P, None

    def box(self, msg: dict) -> dict:
        """A box from a panel's Flag or Unflag tool (``x0``, ``x1``,
        ``y0``, ``y1`` in the plot's units, ``flag``, ``panel``)."""
        P, refused = self._panel(msg)
        if refused:
            return refused
        d = delta_from_box(P, self._plotter.info, msg, flag=bool(msg.get("flag", True)),
                           reach=self.reach, reason=self.reason,
                           provenance=self._plotter.flag_provenance())
        return self._add(d, "drawn in the box")

    def click(self, msg: dict) -> dict:
        """A click on a solution while Flag or Unflag is chosen (``x``,
        ``y``, ``px``, ``py``, ``flag``, ``panel``)."""
        P, refused = self._panel(msg)
        if refused:
            return refused
        d = delta_from_click(P, self._plotter.info, msg, flag=bool(msg.get("flag", True)),
                             reach=self.reach, reason=self.reason,
                             provenance=self._plotter.flag_provenance())
        return self._add(d, "there")

    async def handle_box(self, msg, context=None) -> dict:
        return await self._guard("box", lambda: asyncio.to_thread(self.box, msg or {}))

    async def handle_click(self, msg, context=None) -> dict:
        return await self._guard("click", lambda: asyncio.to_thread(self.click, msg or {}))

    async def handle_action(self, msg, context=None) -> dict:
        msg = msg or {}
        action = str(msg.get("action", ""))

        async def run():
            if action == "config":
                return self.configure(msg)
            if action == "report":
                from .flag_report import report_html
                out = self.response("", NOTIFY_OK, refresh=False)
                out["report_html"] = await asyncio.to_thread(report_html, self)
                return out
            resp = await self.menu_action(action, msg)
            if resp is not None:
                return resp
            return self.response(f"\u26a0 Unknown flag action {html.escape(action)}",
                                 NOTIFY_WARN, refresh=False)
        return await self._guard(action, run)

    async def _guard(self, what: str, run) -> dict:
        try:
            return await run()
        except Exception as exc:                                     # noqa: BLE001 -- shown
            log.exception("calplot flag %s failed", what)
            return self.response(f"\u26a0 {html.escape(what)} failed: "
                                 f"{html.escape(type(exc).__name__)}: {html.escape(str(exc))}",
                                 NOTIFY_WARN, refresh=False)

    def configure(self, msg: dict) -> dict:
        if "reach" in msg:
            self.set_reach([r for r in (msg.get("reach") or []) if r in REACHES])
        if "reason" in msg:
            self.set_reason(msg.get("reason"))
        out = self.response("", NOTIFY_OK, refresh=False)
        out["reach_text"] = self.reach_text()
        return out

    # ---- the reply -------------------------------------------------------------------------

    def response(self, text: str, color: str, *, refresh: bool = True,
                 preview: Optional[dict] = None, preview_closed: bool = False) -> dict:
        out = {"notify_text": text if text else None, "notify_color": color,
               "status_text": self._plotter.status_text(), "flag_info": self.info_text(),
               "can_undo": self.db.can_undo(), "can_redo": self.db.can_redo(),
               "refresh": [], "pending": len(self.db)}
        if refresh:
            out.update(self._plotter.after_flags())
        if preview is not None:
            out["preview"] = preview
        if preview_closed:
            out["preview_closed"] = True
        return out

    # ---- the page --------------------------------------------------------------------------

    def applicable_reaches(self) -> list:
        """The reaches this table can use: more than one receptor, window,
        antenna, channel."""
        info = self._plotter.info
        out = []
        if len(info.receptors) > 1:
            out.append("receptors")
        if len(info.spws) > 1:
            out.append("spws")
        if len(info.antennas) > 1:
            out.append("antennas")
        if any(w.nchan > 1 for w in info.spws):
            out.append("channels")
        return out

    def build_widgets(self, comm, ids: dict, *, uid: str, grid_key: str, notify_div,
                      status_div, stylesheets, hover, width: int, muted) -> dict:
        """The flag strip, the Flag drawer's children and the confirmation
        box.  *ids*: the comm's message ids ``flag_action`` (and the
        tools' ``flag_box``, ``flag_click``).  *hover(widget, name)*: the
        status-area help.  Returns ``{"strip", "drawer", "preview_box",
        "themed", "undo", "redo", "info"}``; the strip's pin is added by
        the window (``flagging.strip.add_strip_pin``)."""
        from bokeh.layouts import column, row
        from bokeh.models import Button, Checkbox, CustomJS, Div, TextInput

        from ..flagging.strip import export_menu, strip_row, undo_buttons, wire_flag_actions

        def themed(w):
            w.stylesheets = list(stylesheets) + list(w.stylesheets or [])
            return w

        labels = {"receptors": "All receptors", "spws": "All spectral windows",
                  "antennas": "All antennas (at those times)", "channels": "All channels"}
        usable = self.applicable_reaches()
        reach_cbs = {k: themed(Checkbox(label=labels[k], active=k in self.reach))
                     for k in REACHES if k in usable}
        reach_head = Div(text="<b>Flag reaches</b>", width=170,
                         styles={"font-size": "12px", "color": "var(--cv-muted, #a6adc8)"})
        reach_note = Div(text=self.reach_text(), width=170,
                         styles={"font-size": "11px",
                                 "color": REACH_WARN_COLOR if self.reach else REACH_QUIET_COLOR})
        reason_in = themed(TextInput(title="Reason (stored with each flag)", value=self.reason,
                                     placeholder="e.g. RFI, antenna off source", width=210,
                                     max_length=REASON_MAX))
        info = Div(text=self.info_text(), width=220,
                   styles={"font-size": "11px", "color": "#8c8fa1"})
        btns = undo_buttons(3 * 60)
        for b in btns.values():
            b.width = 56
            themed(b)
        btns["undo"].disabled = btns["redo"].disabled = True
        # the confirmation of a write or a restore (the menu's preview)
        pdiv = Div(text="", sizing_mode="stretch_width",
                   styles={"color": "var(--cv-info-fg, #cdd6f4)", "font-size": "13px"})
        acc = themed(Button(label="Accept", button_type="success", width=110))
        rej = themed(Button(label="Reject", button_type="danger", width=110))
        pbox = column(pdiv, row(acc, rej), visible=False, sizing_mode="stretch_width",
                      styles={"background": "var(--cv-info-bg, #1e1e2e)", "padding": "8px 12px",
                              "border": "2px solid #f9e2af", "border-radius": "6px"})
        rargs = dict(uid=uid, notify_div=notify_div, status_div=status_div, info_div=info,
                     preview_div=pdiv, preview_box=pbox, ranges=[])
        self.response_args = rargs
        prefix = CAL_FLAG_PREFIX_JS
        for b, action in ((acc, "accept"), (rej, "reject")):
            b.js_on_click(CustomJS(args=dict(comm=comm, msg_id=ids["flag_action"], action=action,
                                             **rargs),
                                   code=prefix + "window.__cvSetBusy(true);\n"
                                   "const payload = {action: action};\n"
                                   "if (preview_box.tags && preview_box.tags.length) "
                                   "payload.id = preview_box.tags[0];\n"
                                   "comm.send(msg_id, payload, (resp) => "
                                   "{ window.__cvSetBusy(false); cvApplyFlagResponse(resp); });"))
        cfg = CustomJS(args=dict(comm=comm, msg_id=ids["flag_action"], reach_cbs=reach_cbs,
                                 reason_in=reason_in, reach_note=reach_note,
                                 warn=REACH_WARN_COLOR, quiet=REACH_QUIET_COLOR, **rargs),
                       code=prefix + _CONFIG_JS)
        for cb in reach_cbs.values():
            cb.js_on_change("active", cfg)
        reason_in.js_on_change("value", cfg)
        exp = export_menu(self.export_options(), width)
        for w in exp.values():
            themed(w)
        wire_flag_actions(exp, btns, comm=comm, msg_id=ids["flag_action"],
                          response_args=rargs, prefix_js=prefix)
        report_btn = themed(Button(label="Describe pending flags", width=width))
        report_btn.js_on_click(CustomJS(args=dict(comm=comm, msg_id=ids["flag_action"], **rargs),
                                        code=prefix + _REPORT_JS))
        reach_kids = list(reach_cbs.values())
        strip = strip_row(
            hover(row(column(reach_head, reach_note, width=180, margin=(0, 4, 0, 0)),
                      column(*reach_kids[:2], margin=(6, 4, 0, 4)),
                      column(*reach_kids[2:], margin=(6, 4, 0, 4))), "flag_reach"),
            hover(reason_in, "flag_reason"),
            column(hover(row(*btns.values()), "flag_undo"), info, margin=(18, 4, 0, 4)))
        self.strip = strip
        how = muted("Open a cell (click it, or step to one antenna) or a one-plot view; "
                    "choose <b>Flag</b> or "
                    "<b>Unflag</b> in the plot's toolbar; drag a box, or click a solution. "
                    "Nothing is written until <b>Write flags</b> below.")
        drawer = [hover(how, "flag_how"),
                  hover(column(exp["sel"], exp["backups"], exp["path"], exp["go"], width=width),
                        "flag_export"),
                  hover(report_btn, "flag_report")]
        self._widgets = dict(reach=reach_cbs, reason=reason_in, info=info, note=reach_note,
                             export=exp, **btns)
        return {"strip": strip, "drawer": drawer, "preview_box": pbox, "undo": btns["undo"],
                "redo": btns["redo"], "info": info,
                "themed": list(reach_cbs.values()) + [reason_in, acc, rej, report_btn]
                + list(btns.values()) + list(exp.values())}
