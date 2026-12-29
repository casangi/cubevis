"""sharing.py
==========
One table flagged from more than one place (2026-12-28).

Two calplot windows that are not one window group -- two ``calplot(...)``
calls, two notebook cells, two computers -- can each have one table open
with pending flags.  Nothing stops that (a lock would go stale whenever a
window dies without removing it, and locks over NFS are unreliable); what
this module gives instead is what keeps it safe and visible:

* :func:`store_stamp`: when the table was last written, cheaply (its
  files' sizes and modification times).  The reader looks at it whenever
  it counts or writes flags, and when the table was written elsewhere it
  takes the table's flags again and applies its pending list on top
  (``CalTableReader.check_store``): a Write never undoes flags written
  elsewhere, except where this window's own operations say otherwise.
* :class:`FlaggingMarker`: a small file beside the table
  (``<table>.cubevis_flagging_<host>-<pid>-<id>.json``) saying that a
  window has pending flags on it, refreshed every :data:`HEARTBEAT`
  seconds while it has; :func:`others` lists the fresh markers of other
  windows.  A marker not refreshed for :data:`STALE` seconds (its window
  died) is ignored.  Writing one needs write access to the table's folder,
  which flagging needs anyway; where it cannot be written, nothing is
  marked and nothing else changes.

No Bokeh, no CASA.
"""
from __future__ import annotations

import atexit
import getpass
import glob
import json
import logging
import os
import socket
import threading
import time
import uuid
from typing import Optional

log = logging.getLogger(__name__)

#: the markers' name, after the table's
MARKER_TAG = ".cubevis_flagging_"
#: seconds between a marker's refreshes
HEARTBEAT = 60.0
#: a marker older than this (s) is a window that is gone
STALE = 180.0


def store_stamp(path: Optional[str]) -> Optional[tuple]:
    """The table's files' (name, size, mtime_ns), sorted: it changes when
    the table is written.  None for no path or no folder."""
    if not path or not os.path.isdir(path):
        return None
    out = []
    try:
        with os.scandir(path) as it:
            for e in it:
                if e.is_file():
                    st = e.stat()
                    out.append((e.name, st.st_size, st.st_mtime_ns))
    except OSError:
        return None
    return tuple(sorted(out))


def _read(p: str) -> Optional[dict]:
    try:
        with open(p) as f:
            m = json.load(f)
        return m if isinstance(m, dict) else None
    except (OSError, ValueError):
        return None


def others(store: str, *, mine: Optional[str] = None, now: Optional[float] = None) -> list:
    """The fresh markers on *store* other than *mine* (a marker's path):
    ``[{"host", "user", "pid", "app", "since", "refreshed"}]``, oldest first."""
    if not store:
        return []
    now = time.time() if now is None else now
    out = []
    for p in glob.glob(f"{glob.escape(os.path.normpath(store))}{MARKER_TAG}*.json"):
        if mine and os.path.abspath(p) == os.path.abspath(mine):
            continue
        m = _read(p)
        if m and now - float(m.get("refreshed", 0)) < STALE:
            out.append(m)
    return sorted(out, key=lambda m: float(m.get("since", 0)))


def describe(m: dict) -> str:
    """``dschieb@zuul06, since 21:04`` (local time)."""
    who = f"{m.get('user') or '?'}@{m.get('host') or '?'}"
    since = time.strftime("%H:%M", time.localtime(float(m.get("since", 0))))
    return f"{who}, since {since}"


class FlaggingMarker:
    """This window's marker on *store*: :meth:`hold` while it has pending
    flags, :meth:`release` when it has none (or closes)."""

    def __init__(self, store: Optional[str], app: str = "calplot") -> None:
        self.store = os.path.normpath(store) if store else None
        self.app = app
        self.path: Optional[str] = None
        self._since = 0.0
        self._stop: Optional[threading.Event] = None
        self._lock = threading.Lock()

    @property
    def held(self) -> bool:
        return self.path is not None

    def _write(self) -> bool:
        m = {"host": socket.gethostname(), "user": _user(), "pid": os.getpid(),
             "app": self.app, "since": self._since, "refreshed": time.time()}
        tmp = f"{self.path}.tmp"
        try:
            with open(tmp, "w") as f:
                json.dump(m, f)
            os.replace(tmp, self.path)
            return True
        except OSError:
            return False

    def hold(self) -> None:
        with self._lock:
            if self.path is not None or not self.store or not os.path.isdir(self.store):
                return
            host = socket.gethostname().split(".")[0]
            self.path = f"{self.store}{MARKER_TAG}{host}-{os.getpid()}-{uuid.uuid4().hex[:8]}.json"
            self._since = time.time()
            if not self._write():
                log.debug("calplot: could not write %s (the folder is not writable?)", self.path)
                self.path = None
                return
            stop = self._stop = threading.Event()
            threading.Thread(target=self._beat, args=(stop, self.path), daemon=True,
                             name="calplot-flag-marker").start()
            atexit.register(self.release)

    def _beat(self, stop: threading.Event, path: str) -> None:
        while not stop.wait(HEARTBEAT):
            with self._lock:
                if self.path != path:
                    return
                self._write()

    def release(self) -> None:
        with self._lock:
            if self._stop is not None:
                self._stop.set()
                self._stop = None
            path, self.path = self.path, None
        if path:
            try:
                os.remove(path)
            except OSError:
                pass

    def others(self) -> list:
        return others(self.store, mine=self.path)


def _user() -> str:
    try:
        return getpass.getuser()
    except Exception:                                               # noqa: BLE001
        return ""
