"""calibration_drawer.py
========================
visplot's Calibration drawer (stage A1b, 2026-12-29): the recipe for the
data column "CORRECTED (ON THE FLY)" -- which tables, in which order, and
how each is applied -- built in the window.

* **The table list**: a row a table, in apply order, with its type and a
  check (``calibration_recipe.describe``: the table is there, what it
  holds, what would stop ``applycal``); the time and frequency
  interpolation, ``calwt``, ``gainfield`` and ``spwmap`` of ``applycal``;
  ▲ ▼ to reorder, ✕ to remove, and ↗ to open the table in calplot (a new
  tab of this window group).
* **Add**: a table's path, or one picked in the folder browser (calibration
  tables and folders, listed where the data are).
* **Load / Save Cal Library**: a ``callib`` file, read into the list or
  written from it (CASA reads the same file: ``applycal(docallib=True)``).
* **Edit as text**: the Cal Library text, for what the rows do not show
  (entries limited to fields, windows or intents, maps).
* **Scratch data**: the size limit and the folder of the calibrated copies
  (applied at once), what the last copy was, and Clear.

What the list shows is a *draft*; **Plot** applies it, as every other
selection (``VisibilityPlotter._take_calibration``).  The status line says
when the draft differs from what is drawn.

The rows are HTML in one Div (Python cannot add widgets to a page already
shown): their controls call ``window.__cvCalFor[uid].op({...})``, which
sends the change on this drawer's own pipe (no squashing: two quick ▲ are
two moves) and puts the reply back in the drawer.

Everything that reads a file (the tables, a Cal Library, a folder) runs
where the data are: here, or in the remote worker.
"""
from __future__ import annotations

import asyncio
import html
import json
import logging
import os
from typing import Any, Optional

log = logging.getLogger(__name__)

#: the drawer's name (window.__cvDrawer) and title
DRAWER = "calib"
TITLE = "Calibration"

_TINTERP = (("", "default"), ("linear", "linear"), ("nearest", "nearest"))
_FINTERP = (("", "default"), ("linear", "linear"), ("nearest", "nearest"),
            ("cubic", "cubic"), ("spline", "spline"))
_CALWT = (("", "default"), ("true", "yes"), ("false", "no"))


def _spectral(typ: str) -> bool:
    """A table type with channels, where frequency interpolation means
    something (unknown: shown)."""
    if not typ:
        return True
    t = typ.upper()
    return t.split()[0] in ("B", "BPOLY", "FRINGE", "FRINGEPAR") or "TSYS" in t or "SDSKY" in t

_CSS = """
/* Bokeh wraps a Div's text in an inline-block .bk-clearfix, which sizes
   to its content's narrowest width: a long table name, kept on one line,
   made the cards wider than the drawer (2026-12-31).  Block: the Div's
   width, and the name is cut short with an ellipsis. */
div.bk-clearfix { display: block !important; }
.cv-cal { font-size: 12px; line-height: 1.35; }
.cv-cal .row { border: 1px solid var(--cv-cal-border, #45475a); border-radius: 4px;
               padding: 4px 5px; margin: 0 0 5px 0; }
.cv-cal .head { display: flex; align-items: center; gap: 4px; min-width: 0; }
.cv-cal .name { font-weight: 600; overflow: hidden; text-overflow: ellipsis;
                white-space: nowrap; flex: 1 1 auto; min-width: 0; }
.cv-cal .tools { display: flex; align-items: center; gap: 4px; margin-top: 2px; }
.cv-cal .tools .gap { flex: 1 1 auto; }
.cv-cal .type { font-size: 11px; padding: 0 4px; border-radius: 3px; white-space: nowrap;
                overflow: hidden; text-overflow: ellipsis; min-width: 0;
                background: rgba(137,180,250,0.25); }
.cv-cal .ok { color: #40a02b; } .cv-cal .bad { color: #e64553; }
.cv-cal button { font-size: 11px; padding: 0 4px; min-width: 18px; cursor: pointer;
                 background: transparent; color: inherit;
                 border: 1px solid var(--cv-cal-border, #585b70); border-radius: 3px; }
.cv-cal button:disabled { opacity: 0.35; cursor: default; }
.cv-cal .set { display: grid; grid-template-columns: auto minmax(0, 1fr); gap: 2px 6px;
               align-items: center; margin-top: 3px; }
.cv-cal select, .cv-cal input { font-size: 11px; width: 100%; box-sizing: border-box;
               background: transparent; color: inherit;
               border: 1px solid var(--cv-cal-border, #585b70); border-radius: 3px; }
.cv-cal select option { color: #1e1e2e; }
.cv-cal .muted { opacity: 0.7; font-size: 11px; overflow-wrap: anywhere; }
.cv-cal .prob { color: #e64553; font-size: 11px; overflow-wrap: anywhere; }
.cv-cal .head > .muted { flex: none; white-space: nowrap; }
"""


def _esc(t) -> str:
    return html.escape(str(t), quote=True)


def _call(uid: str, msg: dict, value_from: Optional[str] = None) -> str:
    """An inline handler's code: ``__cvCalFor[uid].op(msg)``, with
    ``value`` taken from the control (``this.value``) when *value_from*."""
    m = json.dumps(msg)
    if value_from:
        m = m[:-1] + f', "value": {value_from}}}'
    return _esc(f"(window.__cvCalFor||{{}})['{uid}'] && window.__cvCalFor['{uid}'].op({m})")


def _select(uid, i, key, options, value) -> str:
    opts = "".join(f"<option value='{_esc(v)}'{' selected' if v == value else ''}>{_esc(t)}</option>"
                   for v, t in options)
    return (f"<select onchange=\"{_call(uid, {'op': 'set', 'i': i, 'key': key}, 'this.value')}\">"
            f"{opts}</select>")


def _text(uid, i, key, value, placeholder) -> str:
    return (f"<input type='text' value='{_esc(value)}' placeholder='{_esc(placeholder)}' "
            f"onchange=\"{_call(uid, {'op': 'set', 'i': i, 'key': key}, 'this.value')}\">")


def rows_html(uid: str, rows: list, checks: list) -> str:
    """The table list: *rows* (``Recipe.rows``) with *checks*
    (``calibration_recipe.describe``, same order; shorter: not checked)."""
    if not rows:
        return ("<div class='cv-cal muted'>No tables yet: add one below, or load a "
                "Cal Library. The data column <b>CORRECTED (ON THE FLY)</b> applies them "
                "at <b>Plot</b>.</div>")
    out = ["<div class='cv-cal'>"]
    n = len(rows)
    for r in rows:
        i = r["index"]
        c = checks[i] if i < len(checks) else {}
        typ = c.get("type") or ""
        probs = c.get("problems") or []
        mark = ("<span class='bad' title='" + _esc("; ".join(probs)) + "'>\u26a0</span>"
                if probs else ("<span class='ok' title='found'>\u2713</span>" if c else ""))
        btn = lambda label, msg, title, off=False: (                      # noqa: E731
            f"<button title='{_esc(title)}'{' disabled' if off else ''} "
            f"onclick=\"{_call(uid, msg)}\">{label}</button>")
        out.append("<div class='row'>")
        # Narrow lines (2026-12-31, Darrell: rows ran past the 260 px
        # drawer): the name alone on the first, cut short with its path on
        # hover; the type, the check and the buttons on the second; then
        # one setting per line.
        out.append("<div class='head'>"
                   f"<span class='muted'>{i + 1}.</span>"
                   f"<span class='name' title='{_esc(r['path'])}'>{_esc(r['name'])}</span>"
                   "</div>")
        out.append("<div class='tools'>"
                   + (f"<span class='type' title='{_esc(typ)}'>{_esc(typ)}</span>" if typ else "")
                   + mark + "<span class='gap'></span>"
                   + btn("\u25b2", {"op": "move", "i": i, "step": -1}, "apply earlier", i == 0)
                   + btn("\u25bc", {"op": "move", "i": i, "step": 1}, "apply later", i == n - 1)
                   + btn("\u2197", {"op": "calplot", "i": i}, "open in calplot (a new tab)")
                   + btn("\u2715", {"op": "remove", "i": i}, "remove from the list")
                   + "</div>")
        spectral = _spectral(typ)
        out.append("<div class='set'>"
                   "<span title='time interpolation'>time</span>"
                   + _select(uid, i, "tinterp", _TINTERP, r["tinterp"])
                   + ("<span title='frequency interpolation'>freq</span>"
                      + _select(uid, i, "finterp", _FINTERP, r["finterp"])
                      if spectral else "")
                   + "<span title='gainfield: the fields of the table to use'>field</span>"
                   + _text(uid, i, "fldmap", r["fldmap"], "all")
                   + "<span title='spwmap: the table window for each data window'>spwmap</span>"
                   + _text(uid, i, "spwmap", r["spwmap"], "identity")
                   + "<span title='calwt: calibrate the weights'>calwt</span>"
                   + _select(uid, i, "calwt", _CALWT, r["calwt"])
                   + "</div>")
        if r.get("other"):
            out.append(f"<div class='muted'>also: {_esc(r['other'].strip())} (Edit as text)</div>")
        for p in probs:
            out.append(f"<div class='prob'>\u26a0 {_esc(p)}</div>")
        out.append("</div>")
    out.append("</div>")
    return "".join(out)


#: the page side: window.__cvCalFor[uid] = {op, apply}; an init script.
#: Args: uid, ctrl, id, list_div, status_div, notify_div, text_area,
#: limit_in, folder_in, scratch_div, path_in, browse_list, browse_dir,
#: browse_row, file_in, count0 (the tables at start: given ones are checked
#: once the page is up), push_id (A2: what Python sends when calplot wrote
#: a table applied here; ``me.changed``).
DRAWER_JS = """
window.__cvCalFor = window.__cvCalFor || {};
const busy = (on) => { if (window.__cvSetBusy) window.__cvSetBusy(on); };
const esc = (t) => String(t).replace(/&/g, '&amp;').replace(/</g, '&lt;');
const me = {count: count0};
me.apply = function (r) {
    if (!r) return;
    if (r.html != null) list_div.text = r.html;
    if (r.count != null) me.count = r.count;
    if (r.status != null) status_div.text = r.status;
    if (r.text != null && text_area) text_area.value = r.text;
    if (r.scratch) {
        const s = r.scratch;
        if (s.limit_gb != null && limit_in) limit_in.value = s.limit_gb;
        if (folder_in && s.workdir !== undefined && document.activeElement !== folder_in)
            folder_in.value = s.workdir || '';
        if (scratch_div) scratch_div.text = s.text || '';
    }
    if (r.listing) me.show(r.listing);
    if (r.path != null && path_in) path_in.value = r.path;
    if (r.message != null && notify_div) {
        notify_div.text = r.message;
        notify_div.styles = {...notify_div.styles, color: r.ok === false ? '#f38ba8' : '#a6e3a1'};
    }
    window.__cvCalReply = r;                       // the last reply, for a check to read
};
me.op = function (msg, cb) {
    busy(true);
    ctrl.send(id, msg, function (r) {
        busy(false);
        if (!r) r = {message: '\\u26a0 No reply', ok: false};
        me.apply(r);
        if (cb) cb(r);
    });
};
me.show = function (ls) {
    if (!browse_list) return;
    browse_row.visible = true;
    let head = '<b>' + esc(ls.path) + '</b>';
    if (ls.error) head += '<br>\\u26a0 ' + esc(ls.error);
    else if (!ls.entries.length) head += '<br>(no calibration tables or folders)';
    browse_dir.text = head;
    const opts = [];
    if (ls.parent) opts.push(['dir|' + ls.parent, '\\u2191 ..']);
    for (const e of ls.entries) {
        if (e[1] === 'caltable') opts.push(['caltable|' + e[2], '\\u25c7 ' + e[0]]);
        else if (e[1] === 'dir') opts.push(['dir|' + e[2], '\\U0001F4C1 ' + e[0] + '/']);
    }
    browse_list.value = [];
    browse_list.options = opts;
};
// A2: a table applied here was written in calplot (Python pushes this).
// Idle and showing the calibrated column: plot now; busy, with edits not
// yet plotted, or a flag proposal open: say so and mark Plot.
const plotButton = function () {
    if (window.__cvPlotBtn) return window.__cvPlotBtn;
    try {
        return [...Bokeh.documents[0]._all_models.values()].find(b =>
            typeof b.label === 'string' && b.label.startsWith('Plot ') &&
            b.js_event_callbacks && b.js_event_callbacks['button_click']) || null;
    } catch (e) { return null; }
};
me.changed = function (m) {
    m = m || {};
    const btn = plotButton();
    const idle = !((window.__cvBusyN || 0) > 0) && !(btn && btn.button_type === 'warning');
    const name = esc(m.table || 'a calibration table');
    let text, auto = false;
    if (m.shown && idle && !m.hold) {
        auto = true;
        text = '\u21bb ' + name + ' was written in calplot: drawing the calibrated data again';
        setTimeout(function () {
            if (window.__cvDoPlot) { window.__cvDoPlot(false); return; }
            if (btn) for (const cb of (btn.js_event_callbacks['button_click'] || [])) cb.execute(btn);
        }, 0);
    } else if (m.shown) {
        text = '\u26a0 ' + name + ' was written in calplot' +
               (m.hold ? ' (a flag proposal is open)' : '') +
               ': press Plot to draw the calibrated data again';
        if (window.__cvPlotPending) window.__cvPlotPending(true);
        else if (btn) btn.button_type = 'warning';
    } else {
        text = name + ' was written in calplot: CORRECTED (ON THE FLY) is made again at its next Plot';
    }
    if (notify_div) {
        notify_div.text = text;
        notify_div.styles = {...notify_div.styles, color: auto ? '#a6e3a1' : '#f9e2af'};
    }
    window.__cvCalChanged = {table: m.table, auto: auto, n: ((window.__cvCalChanged || {}).n || 0) + 1};
    return {ok: true, auto: auto};
};
if (push_id) ctrl.register(push_id, function (m) { return me.changed(m); });
window.__cvCalFor[uid] = me;
if (count0 > 0) setTimeout(function () { me.op({op: 'status'}); }, 500);
"""

#: the folder browser's list: a folder lists it, a table fills the path.
#: Args: uid, path_in.
PICK_JS = """
const v = (cb_obj.value || [])[0];
if (!v) return;
const i = v.indexOf('|'), kind = v.slice(0, i), path = v.slice(i + 1);
const me = (window.__cvCalFor || {})[uid];
if (kind === 'caltable') path_in.value = path;
else if (me) me.op({op: 'browse', path: path});
"""


def _gb(n: float) -> str:
    return f"{n / 1e9:.2f} GB" if n >= 1e8 else f"{n / 1e6:.0f} MB"


class CalibrationDrawer:
    """The drawer of one plotter: its widgets (``build``), its page side
    (``wire``) and the handler of its pipe (``handle``)."""

    def __init__(self, plotter) -> None:
        self.p = plotter
        self.uid = plotter._hotkey_scope_id
        self._checks: list = []          # describe() of the draft, last made
        self._checked_text = None

    # ---- where the data are ----------------------------------------------------------------

    @property
    def recipe(self):
        return self.p._recipe

    def _remote(self):
        return self.p._remote_context()

    def _here(self, path: str) -> str:
        """A path given in the drawer, absolute where the data are (here:
        from the working folder; remote: as given)."""
        p = str(path or "").strip()
        if not p or self._remote() is not None:
            return p
        return os.path.abspath(os.path.expanduser(p))

    def _describe(self, text: str) -> list:
        if text == self._checked_text:
            return self._checks
        if not text.strip():
            checks = []
        else:
            remote = self._remote()
            if remote is not None:
                checks = remote.describe_calibration(text)
            else:
                from .calibration_recipe import describe
                checks = describe(text)
        self._checks, self._checked_text = checks, text
        return checks

    def _scratch(self) -> dict:
        """The scratch settings and what was made, as the drawer shows them."""
        from .onthefly_reader import OnTheFlyReader
        st: dict = {}
        try:
            remote = self._remote()
            if remote is not None:
                st = remote.calibration_status() or {}
            elif isinstance(self.p._reader, OnTheFlyReader):
                st = self.p._reader.status()
        except Exception:                                   # noqa: BLE001 -- not essential
            log.debug("visplot: calibration status failed", exc_info=True)
        sc = self.p._cal_scratch
        bits = []
        if st.get("note"):
            bits.append(f"Last: {st['note']}")
        if st.get("scratch"):
            bits.append(f"{st['scratch']} calibrated cop{'y' if st['scratch'] == 1 else 'ies'} "
                        f"kept ({_gb(st.get('bytes') or 0)} of visibilities)")
        if st.get("solution_flagged"):
            bits.append("Samples flagged by their solutions are drawn in light blue with "
                        "Show flagged data (Flag drawer); they are not unflagged or written "
                        "here: unflag the solutions in calplot")
        folder = st.get("folder") or sc.get("scratch_dir")
        if folder:
            bits.append(f"in {folder}")
        else:
            bits.append("in a new temporary folder" + (" on the kernel's computer"
                                                       if self._remote() is not None else ""))
        return {"limit_gb": sc.get("scratch_gb"), "workdir": sc.get("scratch_dir") or "",
                "text": "<span class='cv-cal muted'>" + _esc(". ".join(bits)) + "</span>"}

    def payload(self, *, message: Optional[str] = None, ok: bool = True,
                text: bool = True, scratch: bool = True, check: bool = True) -> dict:
        """What the drawer shows now."""
        rec = self.recipe
        draft = rec.text("draft")
        checks = self._checks
        if check:
            try:
                checks = self._describe(draft)
            except Exception as exc:                        # noqa: BLE001 -- said in the drawer
                checks = []
                message = message or f"\u26a0 Could not check the tables: {exc}"
                ok = False
        n = len(rec.draft.entries)
        if rec.pending:
            status = ("<span style='color:#fab387'>\u25cf Changed: applied at "
                      "<b>Plot</b> (to the column CORRECTED (ON THE FLY)).</span>")
        elif n:
            status = (f"<span class='cv-cal muted'>{n} table{'s' if n != 1 else ''} applied to "
                      "the column CORRECTED (ON THE FLY).</span>")
        else:
            status = ""
        out = {"uid": self.uid, "html": rows_html(self.uid, rec.rows(), checks),
               "count": n, "status": status, "pending": rec.pending}
        if text:
            out["text"] = draft
        if scratch:
            out["scratch"] = self._scratch()
        if message is not None:
            out["message"], out["ok"] = message, ok
        return out

    def after_plot(self) -> dict:
        """With a Plot's reply: the drawer's status (the draft applied, the
        copy made)."""
        from .onthefly_reader import ON_THE_FLY
        return self.payload(text=False, check=False,
                            scratch=self.p._datacolumn == ON_THE_FLY)

    # ---- the pipe ----------------------------------------------------------------------------

    async def handle(self, msg, context=None) -> dict:
        """One change from the drawer (``DRAWER_JS``)."""
        from .calibration_recipe import RecipeError
        msg = msg or {}
        op = msg.get("op")
        loop = asyncio.get_running_loop()
        try:
            if op == "calplot":
                return await self._calplot(msg)
            return await loop.run_in_executor(None, self._handle, op, msg)
        except RecipeError as exc:
            return self.payload(message=f"\u26a0 {exc}", ok=False, text=False, scratch=False)
        except Exception as exc:                            # noqa: BLE001 -- said in the drawer
            log.debug("visplot: calibration drawer %s failed", op, exc_info=True)
            return self.payload(message=f"\u26a0 {exc}", ok=False, text=False, scratch=False)

    def _handle(self, op: str, msg: dict) -> dict:
        from .calibration_recipe import RecipeError
        rec = self.recipe
        remote = self._remote()
        if op == "status":
            return self.payload()
        if op == "add":
            path = self._here(msg.get("path"))
            listing = self.p._list_dir(path, want=("caltable",))
            if listing.get("kind") == "dir":
                return {**self.payload(text=False, scratch=False, check=False),
                        "listing": listing}
            if listing.get("kind") != "caltable":
                raise RecipeError(f"{path} is not a calibration table")
            rec.add(path)
            return self.payload(message=f"Added {os.path.basename(path)}; applied at Plot",
                                scratch=False) | {"path": ""}
        if op == "browse":
            listing = self.p._list_dir(msg.get("path") or None, want=("caltable",))
            if listing.get("kind") != "dir" and listing.get("parent"):
                listing = self.p._list_dir(listing["parent"], want=("caltable",))
            return {**self.payload(text=False, scratch=False, check=False), "listing": listing}
        if op == "remove":
            rec.remove(msg.get("i"))
            return self.payload(scratch=False)
        if op == "move":
            rec.move(msg.get("i"), int(msg.get("step") or 0))
            return self.payload(scratch=False)
        if op == "set":
            rec.set(msg.get("i"), str(msg.get("key")), msg.get("value"))
            return self.payload(scratch=False)
        if op == "text":
            rec.set_text(msg.get("text") or "")
            return self.payload(message="The list now holds the text; applied at Plot",
                                scratch=False)
        if op == "revert":
            rec.revert()
            return self.payload(message="Back to what is applied", scratch=False)
        if op == "clear":
            rec.clear()
            return self.payload(message="List emptied; applied at Plot", scratch=False)
        if op == "load":
            path = self._here(msg.get("path"))
            if not path:
                raise RecipeError("give the path of a Cal Library file")
            if remote is not None:
                text, base = remote.read_callib(path)
            else:
                from .calibration_recipe import read_text
                text, base = read_text(path)
            rec.set_text(text, base=base)
            n = len(rec.draft.entries)
            return self.payload(message=f"Loaded {n} table{'s' if n != 1 else ''} from "
                                        f"{path}; applied at Plot", scratch=False)
        if op == "save":
            path = self._here(msg.get("path"))
            if not path:
                raise RecipeError("give the path of the Cal Library file to write")
            text = rec.text("draft")
            if remote is not None:
                written = remote.write_callib(path, text)
            else:
                from .calibration_recipe import write_text
                written = write_text(path, text)
            return self.payload(message=f"Wrote the list to {written} (a Cal Library: "
                                        "visplot(callib=...), or CASA's docallib)",
                                text=False, scratch=False, check=False)
        if op == "scratch":
            return self._set_scratch(msg)
        if op == "clear_scratch":
            from .onthefly_reader import OnTheFlyReader
            if remote is not None:
                remote.clear_scratch()
            elif isinstance(self.p._reader, OnTheFlyReader):
                self.p._reader.forget()
            return self.payload(message="Calibrated copies removed; the next Plot makes "
                                        "them again", text=False, check=False)
        raise RecipeError(f"unknown change {op!r}")

    def _set_scratch(self, msg: dict) -> dict:
        from .calibration_recipe import RecipeError
        from .onthefly_reader import OnTheFlyReader
        sc = dict(self.p._cal_scratch)
        if "limit_gb" in msg and msg["limit_gb"] not in (None, ""):
            try:
                gb = float(msg["limit_gb"])
            except (TypeError, ValueError):
                raise RecipeError("the size limit is a number of GB") from None
            if not gb > 0:
                raise RecipeError("the size limit must be more than 0 GB")
            sc["scratch_gb"] = gb
        if "folder" in msg:
            sc["scratch_dir"] = self._here(msg.get("folder")) or None
        remote = self._remote()
        if remote is not None:
            applied = self.recipe.text("applied")
            remote.set_calibration(dict({"callib": applied} if applied.strip() else {}, **sc))
        elif isinstance(self.p._reader, OnTheFlyReader):
            self.p._reader.set_scratch(limit_gb=sc["scratch_gb"], workdir=sc["scratch_dir"])
        self.p._cal_scratch = sc
        return self.payload(message="Scratch settings changed (Save my defaults keeps them)",
                            text=False, check=False)

    async def _calplot(self, msg: dict) -> dict:
        from .calibration_recipe import RecipeError
        rows = self.recipe.rows()
        try:
            path = rows[int(msg.get("i"))]["path"]
        except (TypeError, ValueError, IndexError):
            raise RecipeError("no such table") from None
        loop = asyncio.get_running_loop()
        checked = await loop.run_in_executor(None, self._here, path)
        reply = await self.p._handle_open_ms({"path": checked})
        ok = (reply or {}).get("status") == "ok"
        return self.payload(message=("\u2713 " if ok else "\u26a0 ") + str((reply or {}).get(
            "message") or ""), ok=ok, text=False, scratch=False, check=False)

    # ---- the widgets -----------------------------------------------------------------------

    def build(self, *, width: int, stylesheet, section, hover) -> list:
        """The drawer's contents (a list for ``Drawers``)."""
        from bokeh.layouts import column, row
        from bokeh.models import (Button, Div, InlineStyleSheet, MultiSelect, NumericInput,
                                  TextAreaInput, TextInput, Toggle)
        css = InlineStyleSheet(css=_CSS)
        sheets = [stylesheet, css]
        self.status_div = Div(text="", width=width, stylesheets=sheets, margin=(0, 0, 4, 0))
        self.list_div = Div(text=rows_html(self.uid, self.recipe.rows(), []), width=width,
                            stylesheets=sheets, margin=(0, 0, 4, 0))
        self.path_in = TextInput(placeholder="a calibration table's path", width=width,
                                 stylesheets=[stylesheet], margin=(2, 0, 2, 0))
        self.add_btn = Button(label="Add", button_type="primary", width=70,
                              stylesheets=[stylesheet])
        self.browse_btn = Button(label="Browse\u2026", button_type="default", width=90,
                                 stylesheets=[stylesheet])
        self.browse_dir = Div(text="", width=width, stylesheets=sheets)
        self.browse_list = MultiSelect(options=[], value=[], size=8, width=width,
                                       stylesheets=[stylesheet])
        self.browse_close = Button(label="Close", button_type="default", width=70,
                                   stylesheets=[stylesheet])
        self.browse_row = column(self.browse_dir, self.browse_list, self.browse_close,
                                 visible=False, width=width, margin=(0, 0, 4, 0))
        self.file_in = TextInput(placeholder="a Cal Library file", width=width,
                                 stylesheets=[stylesheet], margin=(2, 0, 2, 0))
        self.load_btn = Button(label="Load", button_type="default", width=70,
                               stylesheets=[stylesheet])
        self.save_btn = Button(label="Save", button_type="default", width=70,
                               stylesheets=[stylesheet])
        self.text_toggle = Toggle(label="Edit as text", active=False, width=110,
                                  stylesheets=[stylesheet])
        self.text_area = TextAreaInput(value=self.recipe.text("draft"), rows=8, width=width,
                                       stylesheets=[stylesheet], visible=False,
                                       placeholder="caltable='...' tinterp='linear' ...")
        self.text_use = Button(label="Use this text", button_type="primary", width=110,
                               stylesheets=[stylesheet], visible=False)
        self.revert_btn = Button(label="Revert", button_type="default", width=70,
                                 stylesheets=[stylesheet])
        sc = self.p._cal_scratch
        self.limit_in = NumericInput(title="Size limit (GB)", value=sc.get("scratch_gb"),
                                     mode="float", low=0.001, width=100,
                                     stylesheets=[stylesheet])
        self.folder_in = TextInput(title="Folder", value=sc.get("scratch_dir") or "",
                                   placeholder="a new temporary folder", width=width - 112,
                                   stylesheets=[stylesheet])
        self.scratch_div = Div(text=self._scratch()["text"], width=width, stylesheets=sheets)
        self.clear_scratch_btn = Button(label="Remove calibrated copies", width=180,
                                        button_type="default", stylesheets=[stylesheet])
        return [
            self.status_div,
            hover(self.list_div, "cal_list"),
            hover(column(self.path_in, row(self.add_btn, self.browse_btn, margin=(0, 0, 0, 0)),
                         width=width, margin=(0, 0, 0, 0)), "cal_add"),
            self.browse_row,
            section("Cal Library"),
            hover(column(self.file_in, row(self.load_btn, self.save_btn, margin=(0, 0, 0, 0)),
                         width=width, margin=(0, 0, 0, 0)), "cal_file"),
            hover(row(self.text_toggle, self.revert_btn, margin=(4, 0, 0, 0)), "cal_text"),
            self.text_area, self.text_use,
            section("Scratch data"),
            hover(row(self.limit_in, self.folder_in, margin=(0, 0, 0, 0)), "cal_scratch"),
            self.scratch_div,
            self.clear_scratch_btn,
        ]

    def wire(self, ctrl, pipe_id: str, notify_div, app_context, push_id: str = "") -> None:
        """The page side, once the status bar exists."""
        from bokeh.events import ValueSubmit
        from bokeh.models import CustomJS
        app_context.add_init_script(
            code=DRAWER_JS,
            args={"uid": self.uid, "ctrl": ctrl, "id": pipe_id, "list_div": self.list_div,
                  "status_div": self.status_div, "notify_div": notify_div,
                  "text_area": self.text_area, "limit_in": self.limit_in,
                  "folder_in": self.folder_in, "scratch_div": self.scratch_div,
                  "path_in": self.path_in, "browse_list": self.browse_list,
                  "browse_dir": self.browse_dir, "browse_row": self.browse_row,
                  "file_in": self.file_in, "count0": len(self.recipe.draft.entries),
                  "push_id": push_id},
            description="calibration drawer")
        me = f"const me = (window.__cvCalFor || {{}})['{self.uid}']; if (!me) return;\n"
        add = CustomJS(args={"path_in": self.path_in},
                       code=me + "me.op({op: 'add', path: path_in.value});")
        self.add_btn.js_on_click(add)
        self.path_in.js_on_event(ValueSubmit, add)
        self.browse_btn.js_on_click(CustomJS(
            args={"path_in": self.path_in},
            code=me + "me.op({op: 'browse', path: (path_in.value || '').trim() || null});"))
        self.browse_close.js_on_click(CustomJS(args={"row": self.browse_row},
                                               code="row.visible = false;"))
        self.browse_list.js_on_change("value", CustomJS(
            args={"uid": self.uid, "path_in": self.path_in}, code=PICK_JS))
        self.load_btn.js_on_click(CustomJS(
            args={"f": self.file_in}, code=me + "me.op({op: 'load', path: f.value});"))
        self.save_btn.js_on_click(CustomJS(
            args={"f": self.file_in}, code=me + "me.op({op: 'save', path: f.value});"))
        self.text_toggle.js_on_change("active", CustomJS(
            args={"a": self.text_area, "b": self.text_use},
            code="a.visible = cb_obj.active; b.visible = cb_obj.active;"))
        self.text_use.js_on_click(CustomJS(
            args={"a": self.text_area}, code=me + "me.op({op: 'text', text: a.value});"))
        self.revert_btn.js_on_click(CustomJS(code=me + "me.op({op: 'revert'});"))
        self.limit_in.js_on_change("value", CustomJS(
            code=me + "if (cb_obj.value != null) me.op({op: 'scratch', limit_gb: cb_obj.value});"))
        folder = CustomJS(code=me + "me.op({op: 'scratch', folder: cb_obj.value});")
        self.folder_in.js_on_change("value", folder)
        self.clear_scratch_btn.js_on_click(CustomJS(code=me + "me.op({op: 'clear_scratch'});"))


#: the data column's Select: choosing "CORRECTED (ON THE FLY)" with no
#: table in the list opens the Calibration drawer.  Args: uid, otf.
COLUMN_JS = """
if (cb_obj.value !== otf) return;
const me = (window.__cvCalFor || {})[uid];
if (me && me.count === 0 && window.__cvDrawerFor && window.__cvDrawerFor[uid])
    window.__cvDrawerFor[uid].open('calib', {keep: true});
"""
