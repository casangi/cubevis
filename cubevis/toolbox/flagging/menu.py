"""flagging.menu
================
``FlagFileMenu`` -- the logic of the Export / commit menu, shared by the
cubevis applications that edit flags (M0c2, 2026-12-16; moved from
visplot's ``FlagController``).

What it does
------------
* **Save flags as JSON** (``export``): the pending operations as JSON
  Lines, under a new time-stamped name next to the working directory, or
  a name given (never overwritten).
* **Load flags from JSON** (``load_jsonl``): add a saved file's operations
  as pending, skipping those already pending; ``list_flag_files`` offers
  the files found in the working directory and next to the data.
* **Write flags** (the ``COMMIT_KINDS``): confirm first, with a
  description of the write (``_commit_html``); then write through the
  application's committer (``flagging.commit.FlagCommitter``), empty the
  ``FlagDB`` and report what was written and verified.
* **Restore from a commit backup**: list them, confirm, restore.
* **Autosave** (remote sessions only): pending flags live in this process
  but the data's worker can die with the remote host or link, so a JSON
  Lines copy is kept on this machine after every change, offered back as
  **Recover autosaved flags**.

What the application gives
--------------------------
The class is a mixin: the application's flag controller inherits it, and
calls ``_init_menu()`` from its ``__init__`` once ``self.db`` exists and
its own ``FlagDB`` listeners are added.  It must have:

* ``db`` -- its ``FlagDB`` subclass (delta type and JSON format);
* ``reader`` -- its committer;
* ``is_remote`` -- True when the data live in a remote worker;
* ``response(text, color, *, refresh=True, preview=None,
  preview_closed=False) -> dict`` -- its reply to the page.

and may override the hooks below the class attributes: what the data are
called in the menu (``write_label``), extra ways to write
(``extra_commit_options`` with ``COMMIT_KINDS``), the header's extra
fields, what a loaded file is checked against, the commit's description,
and what to redraw after the data on disk changed.

Package location
----------------
``cubevis/cubevis/toolbox/flagging/menu.py``
"""

from __future__ import annotations

import asyncio
import html
import json
import logging
import os
import threading
import time
import uuid
from typing import Optional

__all__ = ["FlagFileMenu", "NOTIFY_OK", "NOTIFY_WARN"]

log = logging.getLogger(__name__)

NOTIFY_OK = "#a6e3a1"
NOTIFY_WARN = "#f38ba8"


def _backup_what(entry: dict) -> str:
    """What a commit backup holds, for the menu: the committer's own
    ``summary`` (calplot's: solutions and rows), else its operations."""
    return entry.get("summary") or f"{entry.get('operations', '?')} op(s)"


class FlagFileMenu:
    """The Export / commit menu's logic (see the module docstring)."""

    #: The application's name: default file names, the autosave folder
    #: (``~/.cache/cubevis/<APP_NAME>/autosave``), messages.
    APP_NAME = "cubevis"
    #: ``"format"`` reported when the reader has no
    #: ``flag_commit_capabilities``.
    DEFAULT_FORMAT = "?"
    #: The commit backups' file extension, shown in the menu (``".npz"``).
    BACKUP_EXT = ""
    #: The documentation entry of the menu (``window.help_text`` label),
    #: marked in its warnings.
    EXPORT_HELP: Optional[str] = None
    #: Added to the refusal of an export format other than JSON Lines.
    EXPORT_FORMAT_NOTE = ""
    #: Menu value -> ``(method, capability, its reason)``: ``method`` goes
    #: to ``commit_pending_flags(method=...)`` (None: the default write);
    #: the menu refuses while ``capabilities()[capability]`` is false,
    #: giving ``capabilities()[reason]``.
    COMMIT_KINDS = {"commit": (None, "write", "write_reason")}
    AUTOSAVE_DELAY_S = 1.0
    #: What one flag change is, in the menu's reports (calplot: "solution").
    CHANGE_NOUN = "sample"

    def _init_menu(self) -> None:
        self._commit_pending: Optional[dict] = None
        self._restore_pending: Optional[dict] = None
        self._caps: Optional[dict] = None
        # Remote sessions only (see the module docstring).  Local
        # sessions skip it (no overhead).
        self._autosave_timer = None
        self._autosave_lock = threading.Lock()
        if self.is_remote:
            self.db.add_listener(lambda _v: self._schedule_autosave())

    # ------------------------------------------------------------------ #
    # Hooks                                                                #
    # ------------------------------------------------------------------ #

    def flag_source(self) -> str:
        """The data's path (file names, headers, autosave); "" if none."""
        return ""

    def write_label(self, caps: dict) -> str:
        """The menu's label for writing flags to the data."""
        return "Write flags to the data"

    def extra_commit_options(self, caps: dict) -> list:
        """``[(value, label)]`` of other ways to write, offered after the
        default one; each value is a key of ``COMMIT_KINDS``."""
        return []

    def json_header_extra(self) -> dict:
        """Fields added to a saved file's header, after ``source``,
        ``exported`` and ``data_format``."""
        return {}

    def check_loaded(self, header: dict, deltas: list) -> None:
        """Raise ``ValueError`` if the operations of a file to load do not
        fit the data open (visplot: their spectral windows)."""

    def _after_disk_change(self) -> None:
        """The flags on disk changed (a restore, a commit): redraw."""

    def _after_commit(self, rep: dict) -> None:
        """After a commit returned *rep* and the DB was emptied."""
        self._after_disk_change()

    def _commit_saved_as(self, rep: dict) -> tuple:
        """``([where the previous flags were saved, ...], sentence after)``
        for the report of a commit (HTML)."""
        parts = []
        if rep.get("backup"):
            parts.append(f"backup <b>{html.escape(str(rep.get('backup')))}</b>")
        return parts, ""

    def _commit_details(self, rep: dict) -> str:
        """Added after "N sample changes" in the report of a commit."""
        return ""

    def _commit_html(self, deltas, caps, method=None) -> str:
        """The confirmation's description of a write."""
        esc = html.escape
        rows = [("Write to", esc(self.flag_source())), ("Operations", str(len(deltas))),
                ("After writing", "the result is read back and compared; the pending "
                                  "list is emptied and the plots re-read the data")]
        body = "".join(f"<tr><td style='padding:1px 14px 1px 0;opacity:0.75;"
                       f"white-space:nowrap;vertical-align:top'>{k}</td>"
                       f"<td style='padding:1px 0'>{v}</td></tr>" for k, v in rows)
        return (f"<div style='font-family:system-ui,sans-serif;line-height:1.35'>"
                f"<div style='font-size:14px;font-weight:600;margin-bottom:4px'>"
                f"Write pending flags to the data?</div>"
                f"<table style='border-collapse:collapse'>{body}</table>"
                f"<div style='margin-top:6px;font-weight:600;color:#e64553'>"
                f"This modifies the data set on disk.</div></div>")

    # ------------------------------------------------------------------ #
    # Helpers                                                              #
    # ------------------------------------------------------------------ #

    def _backup_ext(self) -> str:
        return f" ({self.BACKUP_EXT})" if self.BACKUP_EXT else ""

    def _export_help(self) -> str:
        from ..window.help_text import marker
        return marker(self.EXPORT_HELP)

    def _to_jsonl(self, deltas, header: Optional[dict] = None) -> str:
        """*deltas* as JSON Lines in ``self.db``'s format."""
        db = self.db
        lines = [json.dumps({"format": db.JSONL_FORMAT, "version": db.JSONL_VERSION,
                             **(header or {})})]
        lines += [json.dumps(d.to_dict(json_safe=True)) for d in deltas]
        return "\n".join(lines) + "\n"

    # ------------------------------------------------------------------ #
    # Actions                                                              #
    # ------------------------------------------------------------------ #

    async def menu_action(self, action: str, msg: dict) -> Optional[dict]:
        """The reply to *action* if it is the menu's or the flag strip's
        (undo, redo, clear, a write or restore confirmed or cancelled, an
        export), else None for the application to handle."""
        if action == "undo":
            op = self.db.undo()
            return self.response("Undone." if op else "Nothing to undo.", NOTIFY_OK,
                                 refresh=bool(op))
        if action == "redo":
            op = self.db.redo()
            return self.response("Redone." if op else "Nothing to redo.", NOTIFY_OK,
                                 refresh=bool(op))
        if action == "clear":
            n = self.db.clear()
            return self.response(f"Cleared {n} pending operation(s) (undo restores them).",
                                 NOTIFY_OK, refresh=bool(n))
        if action == "accept" and self._commit_pending is not None \
                and msg.get("id") == self._commit_pending["id"]:
            return await self._do_commit()
        if action == "reject" and self._commit_pending is not None:
            self._commit_pending = None
            return self.response("Commit cancelled; nothing was written.", NOTIFY_OK,
                                 refresh=False, preview_closed=True)
        if action == "accept" and getattr(self, "_restore_pending", None) is not None \
                and msg.get("id") == self._restore_pending["id"]:
            pend, self._restore_pending = self._restore_pending, None
            resp = await self._export_action({"kind": "restore", "path": pend["path"],
                                              "confirmed": True})
            resp["preview_closed"] = True
            return resp
        if action == "reject" and getattr(self, "_restore_pending", None) is not None:
            self._restore_pending = None
            return self.response("Restore cancelled; nothing was changed.", NOTIFY_OK,
                                 refresh=False, preview_closed=True)
        if action == "export":
            return await self._export_action(msg)
        if action == "export_jsonl":
            path = self.export(fmt="jsonl")
            return self.response(f"Wrote {html.escape(path)}", NOTIFY_OK, refresh=False)
        return None

    def export(self, path: Optional[str] = None, fmt: str = "jsonl") -> str:
        """Write the pending operations as JSON Lines; returns the path."""
        if fmt != "jsonl":
            raise ValueError(f"unknown export format {fmt!r}: only 'jsonl' is supported"
                             + self.EXPORT_FORMAT_NOTE)
        src = self.flag_source() or self.APP_NAME
        path = path or self._default_path(".flags.jsonl")
        text = self._to_jsonl(self.db.deltas(), self._json_header(src))
        with open(path, "w") as fh:
            fh.write(text)
        return os.path.abspath(path)


    # ---------------- autosave (remote sessions) ----------------------- #

    AUTOSAVE_DELAY_S = 1.0

    def autosave_path(self) -> str:
        import hashlib
        app = self.APP_NAME
        src = os.path.normpath(self.flag_source() or app)
        tag = hashlib.sha1(src.encode()).hexdigest()[:10]
        root = os.path.join(os.path.expanduser("~"), ".cache", "cubevis", app, "autosave")
        return os.path.join(root, f"{os.path.basename(src) or app}-{tag}.flags.jsonl")

    def _schedule_autosave(self) -> None:
        with self._autosave_lock:
            if self._autosave_timer is not None:
                self._autosave_timer.cancel()
            self._autosave_timer = threading.Timer(self.AUTOSAVE_DELAY_S, self._autosave_now)
            self._autosave_timer.daemon = True
            self._autosave_timer.start()

    def _autosave_now(self) -> None:
        """Write (or, with nothing pending, remove) the autosave file."""
        path = self.autosave_path()
        try:
            deltas = self.db.deltas()
            if not deltas:
                if os.path.exists(path):
                    os.remove(path)
                return
            os.makedirs(os.path.dirname(path), exist_ok=True)
            src = self.flag_source() or ""
            tmp = path + ".tmp"
            with open(tmp, "w") as fh:
                fh.write(self._to_jsonl(deltas, self._json_header(src)))
            os.replace(tmp, path)                 # atomic: never a half-written file
        except Exception:
            log.warning("pending-flag autosave failed", exc_info=True)

    def autosaved(self) -> Optional[dict]:
        """``{"path", "operations", "saved"}`` of a recoverable autosave."""
        path = self.autosave_path()
        if not (self.is_remote and os.path.exists(path)):
            return None
        try:
            with open(path) as fh:
                n = sum(1 for _ in fh) - 1
            return {"path": path, "operations": max(0, n), "saved": os.path.getmtime(path)} \
                if n > 0 else None
        except Exception:
            return None

    def capabilities(self) -> dict:
        """The committer's ``flag_commit_capabilities()``, cached."""
        if self._caps is None:
            fn = getattr(self.reader, "flag_commit_capabilities", None)
            try:
                self._caps = fn() if fn else {"format": self.DEFAULT_FORMAT, "write": False,
                                              "write_reason": "reader cannot commit"}
            except Exception as exc:
                self._caps = {"format": "?", "write": False,
                              "write_reason": str(exc)}
        return self._caps

    def export_options(self) -> list:
        """``[(value, label)]`` for the Export / commit menu of this data."""
        caps = self.capabilities()
        opts = [("json", "Save flags as JSON")]
        label = self.write_label(caps)
        if not caps.get("write"):
            label += " -- unavailable"
        opts.append(("commit", label))
        opts += list(self.extra_commit_options(caps))
        opts.append(("load", "Load flags from JSON (as pending)"))
        auto = self.autosaved()
        if auto:
            opts.append(("recover", f"Recover autosaved flags ({auto['operations']} operation(s), "
                                    + time.strftime("%Y-%m-%d %H:%M",
                                                    time.localtime(auto["saved"])) + ")"))
        opts.append(("restore", "Restore flags from a commit backup" + self._backup_ext()))
        return opts

    def _json_header(self, src: str) -> dict:
        hdr = {"source": src, "exported": time.time(),
               "data_format": self.capabilities().get("format")}
        hdr.update(self.json_header_extra())
        return hdr

    def load_jsonl(self, path: str) -> int:
        """Add the operations of an exported JSON Lines file as pending
        flags (in order), skipping any already pending.  Refuses a file
        ``check_loaded`` refuses."""
        with open(path) as fh:
            header, deltas = type(self.db).parse_jsonl(fh.read())
        self.check_loaded(header, deltas)
        have = {d.delta_id for d in self.db.deltas()}
        n = 0
        for d in deltas:
            if d.delta_id in have:
                continue
            self.db.add(d)
            n += 1
        return n

    def list_flag_files(self) -> list:
        """Flag files (``Save flags as JSON``) that can be loaded here,
        newest first: ``[{"path", "modified", "operations", "source",
        "this_data"}]``.

        Looks where a save puts them by default -- the working directory
        -- and next to the data (when the data are on this machine).
        A file is one when its first line is this application's flags
        header (``self.db.JSONL_FORMAT``); those saved from the data now
        open come first.
        """
        import glob
        import json as _json
        JSONL_FORMAT = self.db.JSONL_FORMAT
        src = self.flag_source() or ""
        here = os.path.basename(os.path.normpath(src)) if src else ""
        dirs = [os.getcwd()]
        d = os.path.dirname(os.path.abspath(os.path.normpath(src))) if src else ""
        if d and os.path.isdir(d) and d not in dirs:
            dirs.append(d)
        found, seen = [], set()
        for dname in dirs:
            for path in glob.glob(os.path.join(dname, "*.jsonl")):
                real = os.path.realpath(path)
                if real in seen:
                    continue
                seen.add(real)
                try:
                    with open(path) as fh:
                        first = fh.readline()
                        hdr = _json.loads(first) if first.strip() else {}
                        if not isinstance(hdr, dict) or hdr.get("format") != JSONL_FORMAT:
                            continue
                        ops = sum(1 for line in fh if line.strip())
                    origin = os.path.basename(os.path.normpath(hdr.get("source") or ""))
                    found.append({"path": path, "modified": os.path.getmtime(path),
                                  "operations": ops, "source": origin,
                                  "this_data": bool(here) and origin == here})
                except Exception:
                    continue                     # unreadable or not ours
        found.sort(key=lambda e: (not e["this_data"], -e["modified"]))
        return found

    def _default_path(self, suffix: str) -> str:
        """``<data name>.<kind>.<YYYYmmdd-HHMMSS>.<ext>`` -- unique per export
        (to the second) and sortable, so a later export never replaces an
        earlier one."""
        src = self.flag_source() or self.APP_NAME
        base = os.path.basename(os.path.normpath(src)) or self.APP_NAME
        stem, ext = os.path.splitext(suffix)            # ".flags", ".jsonl"
        stamp = time.strftime("%Y%m%d-%H%M%S")
        path = f"{base}{stem}.{stamp}{ext}"
        n = 2
        while os.path.exists(path):                      # same second
            path = f"{base}{stem}.{stamp}-{n}{ext}"
            n += 1
        return path

    @staticmethod
    def _refuse_existing(path: Optional[str]) -> Optional[str]:
        """Explicit file names are never overwritten silently."""
        if path and os.path.exists(path):
            return (f"⚠ {html.escape(os.path.abspath(path))} already exists; nothing was "
                    "written.  Choose another name, or leave the file box empty for a "
                    "new time-stamped name.")
        return None

    async def _export_action(self, msg: dict) -> dict:
        kind = msg.get("kind") or "json"
        path = (msg.get("path") or "").strip() or None
        deltas = self.db.deltas()
        caps = self.capabilities()
        if kind == "json":
            refusal = self._refuse_existing(path)
            if refusal:
                return self.response(refusal, NOTIFY_WARN, refresh=False)
        if kind == "json":
            p = self.export(path or self._default_path(".flags.jsonl"), fmt="jsonl")
            return self.response(f"Wrote {len(deltas)} operation(s) to {html.escape(p)}",
                                 NOTIFY_OK, refresh=False)
        if kind == "load":
            if not path:
                return self.response("⚠ Give the JSON file to load in the file box.",
                                     NOTIFY_WARN, refresh=False)
            n = self.load_jsonl(path)
            return self.response(f"Loaded {n} pending operation(s) from {html.escape(path)}",
                                 NOTIFY_OK)
        if kind == "list_json":
            found = await asyncio.to_thread(self.list_flag_files)
            out = self.response("" if found else
                                "No flag files found in the working directory or next "
                                "to the data; type a path in the file box.",
                                NOTIFY_OK, refresh=False)
            out["backups"] = [
                [e["path"], f"{time.strftime('%Y-%m-%d %H:%M', time.localtime(e['modified']))}"
                            f" · {e['operations']} op(s) · {os.path.basename(e['path'])}"
                            + ("" if e["this_data"] else
                               f" (saved from {e['source'] or 'other data'})")]
                for e in found]
            return out
        if kind == "list_backups":
            fn = getattr(self.reader, "list_flag_backups", None)
            found = (await asyncio.to_thread(fn)) if fn else []
            out = self.response("" if found else "No commit backups found next to the data.",
                                NOTIFY_OK, refresh=False)
            out["backups"] = [
                [e["path"], f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(e['created']))}"
                            f" · {_backup_what(e)} · {os.path.basename(e['path'])}"]
                for e in found]
            return out
        if kind == "recover":
            auto = self.autosaved()
            if not auto:
                return self.response("No autosaved flags to recover.", NOTIFY_OK, refresh=False)
            n = self.load_jsonl(auto["path"])
            return self.response(f"Recovered {n} pending operation(s) from the autosave.",
                                 NOTIFY_OK)
        if kind == "restore" and not path:
            fn = getattr(self.reader, "list_flag_backups", None)
            found = fn() if fn else []
            if not found:
                return self.response("No commit backups found next to the data.", NOTIFY_OK,
                                     refresh=False)
            lines = "; ".join(
                f"{os.path.basename(e['path'])} ({_backup_what(e)}, "
                f"{time.strftime('%Y-%m-%d %H:%M:%S', time.localtime(e['created']))})"
                for e in found[:5])
            resp = self.response(f"{len(found)} backup(s), newest first: {html.escape(lines)}. "
                                 "The newest is in the file box -- press Go to review it.",
                                 NOTIFY_OK, refresh=False)
            resp["export_path"] = found[0]["path"]
            return resp
        if kind == "restore" and not msg.get("confirmed"):
            if not os.path.exists(path) and not self.is_remote:
                return self.response(f"⚠ {html.escape(path)} does not exist.", NOTIFY_WARN,
                                     refresh=False)
            self._restore_pending = {"id": uuid.uuid4().hex, "path": path}
            body = (f"<div style='font-family:system-ui,sans-serif;line-height:1.35'>"
                    f"<div style='font-size:14px;font-weight:600;margin-bottom:4px'>"
                    f"Restore flags from this backup?</div>"
                    f"<div>{html.escape(path)}</div>"
                    f"<div style='margin-top:4px;opacity:0.85'>The flags the commit changed are "
                    f"set back to their previous values; pending operations are kept.</div>"
                    f"<div style='margin-top:6px;font-weight:600;color:#e64553'>"
                    f"This modifies the data set on disk.</div></div>")
            return self.response("Confirm restoring flags from the backup.", NOTIFY_OK,
                                 refresh=False,
                                 preview={"id": self._restore_pending["id"], "html": body})
        if kind == "restore":
            if not path:
                return self.response(f"⚠ Give the backup{self._backup_ext()} file in the "
                                     "file box.",
                                     NOTIFY_WARN, refresh=False)
            if not self.is_remote and not os.path.exists(path):      # remote: the worker's path
                return self.response(f"⚠ {html.escape(path)} does not exist.", NOTIFY_WARN,
                                     refresh=False)
            rep = await asyncio.to_thread(self.reader.restore_flag_backup, path)
            self._after_disk_change()
            what = (f"{rep['restored']:,} {self.CHANGE_NOUN} flag(s)" if "restored" in rep
                    else f"the flags of {rep.get('restored_rows', 0):,} row(s)")
            kept = ""
            if rep.get("skipped"):          # written again since that commit (calplot, 2026-12-28)
                kept = (f"; {rep['skipped']:,} value(s) written since that commit were kept "
                        "as they are")
            return self.response(f"Restored {what} from {html.escape(path)}{kept}", NOTIFY_OK)
        if kind in self.COMMIT_KINDS:
            method, cap, reason = self.COMMIT_KINDS[kind]
            if not caps.get(cap):
                return self.response("⚠ Writing flags is unavailable here: "
                                     + html.escape(caps.get(reason) or "unknown reason")
                                     + self._export_help(),
                                     NOTIFY_WARN, refresh=False)
            if not deltas:
                return self.response("Nothing to write: no pending operations.", NOTIFY_OK,
                                     refresh=False)
            self._commit_pending = {"id": uuid.uuid4().hex, "deltas": deltas,
                                    "method": method}
            return self.response("Confirm writing the pending flags.", NOTIFY_OK,
                                 refresh=False,
                                 preview={"id": self._commit_pending["id"],
                                          "html": self._commit_html(deltas, caps, method)})
        return self.response(f"⚠ Unknown export kind {html.escape(str(kind))}", NOTIFY_WARN,
                             refresh=False)

    async def _do_commit(self) -> dict:
        pend, self._commit_pending = self._commit_pending, None
        deltas = pend["deltas"]
        t0 = time.perf_counter()
        opts = {"method": pend["method"]} if pend.get("method") else {}
        rep = await asyncio.to_thread(self.reader.commit_pending_flags, list(deltas), **opts)
        log.info("%s commit: %.2f s in the backend %s", self.APP_NAME,
                 time.perf_counter() - t0, rep.get("timing", ""))
        self.db.clear(record=False)
        self._after_commit(rep)
        parts, where_extra = self._commit_saved_as(rep)
        where = " and ".join(parts) or "nowhere"
        if not rep.get("written", rep.get("expected_changes", 1)):
            return self.response(f"Nothing to write: the {len(deltas)} pending operation(s) "
                                 "change no flags on disk (already in that state).",
                                 NOTIFY_OK, preview_closed=True)
        if rep.get("verified", True):
            text = (f"✓ Wrote {len(deltas)} operation(s) "
                    f"({rep.get('expected_changes', 0):,} {self.CHANGE_NOUN} changes"
                    + self._commit_details(rep)
                    + "); verified. "
                    f"Previous flags saved as {where}.{where_extra}")
            color = NOTIFY_OK
        else:
            k = rep.get("mismatch_kinds", {})
            text = (f"⚠ Wrote {len(deltas)} operation(s), but {rep.get('mismatches', 0):,} "
                    f"{self.CHANGE_NOUN}(s) differ from what {self.APP_NAME} showed "
                    f"({k.get('should_be_flagged', 0):,} not flagged, "
                    f"{k.get('should_be_unflagged', 0):,} not unflagged, "
                    f"{k.get('collateral', 0):,} changed that should not have). "
                    f"Previous flags saved as {where} -- restore them if needed."
                    + self._export_help())
            color = NOTIFY_WARN
        return self.response(text, color, preview_closed=True)
