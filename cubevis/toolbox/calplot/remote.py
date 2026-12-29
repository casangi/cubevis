"""remote.py -- a calibration table on a remote kernel's host (slice C1e3).

``calplot(caltable, kernel_name=...)``: the table is read on the kernel's
host and everything else -- the window, the grid's cells, the PNG files --
stays where calplot was called, as visplot does with a remote kernel.
Calibration tables are small (thousands to a few hundred thousand
solutions), so the solutions themselves cross the wire and are drawn
here; the pictures are the same as from a local table (a test checks:
``tests/manual/calplot/test_calplot_remote.py``).

Two halves, as visplot's ``remote_registrations`` /
``remote_reduction_context``:

* :class:`CalplotRemoteBackend` runs in the worker on the kernel's host
  (registered by :func:`register`): a ``CalTableReader`` over the table
  there, answering ``info`` and ``read``.
* :class:`RemoteCalTableReader` is what ``CalPlotter`` reads from here:
  the same ``info()`` and ``read()`` as ``CalTableReader``, through
  ``cubevis.remote.RemoteObjectConnection`` (the connection visplot and
  interactive clean use: its kernel, worker, timeouts, reconnecting, and
  a new worker when one dies -- a read is safe to repeat).

On the wire: plain JSON.  ``CalInfo`` as a dict; ``CalSamples``' arrays as
their bytes (base64) with dtype and shape (:func:`pack`), so they arrive
exactly as they were, whatever the transport does with numpy arrays.

Flags (C2a): the pending operations are applied in the worker, where
the table is (``apply_flag_deltas``), so reads there show them; and the
Export / commit menu's four ``FlagCommitter`` methods run there.  The
list is sent whole, with a token naming it; each read carries the token,
and a worker without it (a new one, after the old died and the table was
opened again) says so, gets the list again and is read again.
"""
from __future__ import annotations

import base64
import dataclasses
import logging
import os
from typing import Any, Optional

import numpy as np

log = logging.getLogger(__name__)

__all__ = ["CalplotRemoteBackend", "RemoteCalTableReader", "register",
           "pack", "unpack", "info_to_wire", "info_from_wire",
           "samples_to_wire", "samples_from_wire", "REGISTER_FUNCTION"]

#: resolved in the worker on the kernel's host
REGISTER_FUNCTION = "cubevis.toolbox.calplot.remote:register"
_CLASS = "CalplotRemoteBackend"
#: reads, safe to send again after the connection dropped and came back
REPEATABLE = frozenset({"info", "read", "where", "apply_flag_deltas", "pending_counts",
                        "flag_sharing",
                        "flag_commit_capabilities", "list_flag_backups"})
#: what a dead worker means for calplot
RESTART_HINT = "the next request starts a new one and opens the table again"


# ---------------------------------------------------------------------- #
# the wire                                                                 #
# ---------------------------------------------------------------------- #
def pack(a: Optional[np.ndarray]) -> Optional[dict]:
    """An array as JSON: its dtype, shape and bytes (base64)."""
    if a is None:
        return None
    a = np.ascontiguousarray(a)
    if a.dtype == object:
        raise TypeError("an object array cannot cross the wire")
    return {"dtype": a.dtype.str, "shape": list(a.shape),
            "data": base64.b64encode(a.tobytes()).decode("ascii")}


def unpack(d: Optional[dict]) -> Optional[np.ndarray]:
    """:func:`pack`'s array again (a copy: writable)."""
    if d is None:
        return None
    a = np.frombuffer(base64.b64decode(d["data"]), dtype=np.dtype(d["dtype"]))
    return a.reshape([int(n) for n in d["shape"]]).copy()


def info_to_wire(info) -> dict:
    return dataclasses.asdict(info)


def info_from_wire(d: dict):
    from .reader import CalInfo, QuantityInfo, SpwInfo
    d = dict(d)
    d["spws"] = tuple(SpwInfo(**dict(s, frequency=tuple(s["frequency"]))) for s in d["spws"])
    d["quantities"] = tuple(QuantityInfo(**q) for q in d["quantities"])
    for k in ("antennas", "receptors", "polarization", "fields", "scans", "time_range",
              "evaluations"):
        d[k] = tuple(d[k])
    return CalInfo(**d)


def samples_to_wire(s) -> dict:
    from .reader import CalSamples
    out = {}
    for f in dataclasses.fields(CalSamples):
        v = getattr(s, f.name)
        if f.name in CalSamples._COLUMNS:
            out[f.name] = pack(v)
        elif isinstance(v, tuple):
            out[f.name] = list(v)
        else:
            out[f.name] = v
    return out


def samples_from_wire(d: dict):
    from .reader import CalSamples
    kw = {}
    for f in dataclasses.fields(CalSamples):
        if f.name not in d:
            continue
        v = d[f.name]
        if f.name in CalSamples._COLUMNS:
            kw[f.name] = unpack(v)
        elif isinstance(v, list):
            kw[f.name] = tuple(v)
        else:
            kw[f.name] = v
    return CalSamples(**kw)


# ---------------------------------------------------------------------- #
# the worker, on the kernel's host                                         #
# ---------------------------------------------------------------------- #
class CalplotRemoteBackend:
    """A calibration table on this host, for a calplot elsewhere.  It does
    not know it is driven remotely: a ``CalTableReader`` and the wire."""

    def __init__(self, path: str) -> None:
        from cubevis.toolbox.visplot.data_format import check_caltable
        from .reader import CalTableReader
        self._path = os.path.abspath(os.path.expanduser(str(path)).rstrip("/"))
        check_caltable(self._path)            # here: the path is this host's
        self._reader = CalTableReader.open(self._path)

    def where(self) -> dict:
        """The table's path and the host it is read on."""
        import socket
        return {"path": self._path, "host": socket.gethostname()}

    def info(self) -> dict:
        return info_to_wire(self._reader.info())

    def read(self, quantity: str, flag_token: str = "", **kwargs: Any) -> dict:
        if flag_token != self._reader.flag_token:
            return {"stale_flags": True}            # the caller sends its list, and reads again
        for k in ("time", "channel", "frequency"):
            if isinstance(kwargs.get(k), list):
                kwargs[k] = tuple(kwargs[k])
        return samples_to_wire(self._reader.read(quantity, **kwargs))

    # ---- flags (C2a) ----
    def apply_flag_deltas(self, deltas: list, token: str = "") -> dict:
        return self._reader.apply_flag_deltas(deltas, token=token)

    def pending_counts(self) -> dict:
        return self._reader.pending_counts()

    def flag_sharing(self) -> dict:
        return _json_safe(self._reader.flag_sharing())

    def flag_commit_capabilities(self) -> dict:
        return self._reader.flag_commit_capabilities()

    def commit_pending_flags(self, deltas: list, **options: Any) -> dict:
        return _json_safe(self._reader.commit_pending_flags(deltas, **options))

    def list_flag_backups(self) -> list:
        return _json_safe(self._reader.list_flag_backups())

    def restore_flag_backup(self, backup_path: str) -> dict:
        return _json_safe(self._reader.restore_flag_backup(backup_path))

    def close(self) -> None:
        close = getattr(self._reader, "close", None)
        if close is not None:
            close()


def _json_safe(v):
    if isinstance(v, dict):
        return {str(k): _json_safe(x) for k, x in v.items()}
    if isinstance(v, (list, tuple)):
        return [_json_safe(x) for x in v]
    if isinstance(v, np.generic):
        return v.item()
    return v


def register(comm, registry, **kwargs: Any) -> None:
    """The worker's ``register_function`` (``worker_main``'s contract)."""
    registry.register_class(_CLASS, CalplotRemoteBackend)


# ---------------------------------------------------------------------- #
# here                                                                     #
# ---------------------------------------------------------------------- #
class RemoteCalTableReader:
    """``CalTableReader``'s ``info()`` and ``read()`` for a table on the
    host of the Jupyter kernel *kernel_name* (``jupyter kernelspec list``;
    setup's kernels, or ``python3`` here for testing).  *path* is a path
    on that host.  *share_with*: another reader whose kernel this one uses,
    with a worker of its own (no new kernel).  Construction connects and
    opens the table, and raises what opening it raised there
    (``ValueError`` for a path that is not a calibration table)."""

    def __init__(self, path: str, kernel_name: str, *, share_with=None,
                 call_timeout: Optional[float] = None, open_timeout: float = 60.0,
                 create_context_timeout: float = 180.0) -> None:
        from cubevis.remote import RemoteCallError
        self._closed = False
        if share_with is not None:
            # a worker of calplot's on another window's kernel (Open…, C1e4;
            # that window may be visplot's)
            self._conn = share_with.connection.sibling({"path": path}, data=path,
                                                       as_app=_as_app(call_timeout))
        else:
            from cubevis.remote import RemoteObjectConnection
            a = _as_app(call_timeout)
            try:
                self._conn = RemoteObjectConnection(
                    kernel_name, a.pop("class_name"), {"path": path}, data=path,
                    open_timeout=open_timeout,
                    create_context_timeout=create_context_timeout, **a)
            except RemoteCallError as exc:
                raise _local_error(exc, kernel_name) from None
        self.kernel_name = self._conn.kernel_name
        self._deltas: list = []                 # the pending list, as dicts (C2a)
        self._flag_token = ""
        try:
            self._where = self._call("where")
            self._info = info_from_wire(self._call("info"))
        except BaseException:
            self.close()
            raise

    @property
    def connection(self):
        return self._conn

    @property
    def path(self) -> str:
        """The table's path on the kernel's host."""
        return self._where["path"]

    @property
    def host(self) -> str:
        return self._where["host"]

    def _call(self, method: str, **kwargs):
        from cubevis.remote import RemoteCallError
        try:
            return self._conn.call(method, **kwargs)
        except RemoteCallError as exc:
            raise _local_error(exc, self.kernel_name) from None

    def info(self):
        return self._info

    def exec_code(self, code: str, timeout: Optional[float] = None):
        """Statements run in this reader's worker, on the kernel's host;
        ``_result`` is returned (Open…'s folder listing)."""
        from cubevis.remote import RemoteCallError
        try:
            return self._conn.exec_code(code, timeout or 120)
        except RemoteCallError as exc:
            raise _local_error(exc, self.kernel_name) from None

    def read(self, quantity: str, **kwargs):
        for k, v in list(kwargs.items()):
            if isinstance(v, np.ndarray):
                kwargs[k] = v.tolist()
            elif isinstance(v, tuple):
                kwargs[k] = list(v)
        for _ in range(2):
            out = self._call("read", quantity=quantity, flag_token=self._flag_token, **kwargs)
            if not out.get("stale_flags"):
                return samples_from_wire(out)
            self._send_deltas()                 # a new worker: give it the pending list
        raise RuntimeError("calplot: the remote worker did not take the pending flags")

    # ---- flags (C2a): as ``CalTableReader``'s, done where the table is ----
    @property
    def flag_token(self) -> str:
        return self._flag_token

    def _send_deltas(self) -> dict:
        return self._call("apply_flag_deltas", deltas=self._deltas, token=self._flag_token)

    def apply_flag_deltas(self, deltas=(), token: str = "") -> dict:
        import hashlib
        import json
        self._deltas = [d if isinstance(d, dict) else d.to_dict() for d in deltas]
        self._flag_token = token or (hashlib.sha1(json.dumps(
            [d.get("delta_id") for d in self._deltas] or ["-"]).encode()).hexdigest()
            if self._deltas else "")
        return self._send_deltas()

    def pending_counts(self) -> dict:
        return self._call("pending_counts")

    def flag_sharing(self) -> dict:
        return self._call("flag_sharing")

    def flag_commit_capabilities(self) -> dict:
        return self._call("flag_commit_capabilities")

    def commit_pending_flags(self, deltas, **options) -> dict:
        ds = [d if isinstance(d, dict) else d.to_dict() for d in deltas]
        rep = self._call("commit_pending_flags", deltas=ds, **options)
        if not options.get("dry_run"):
            self._deltas, self._flag_token = [], ""       # written: the worker's token is "" too
        return rep

    def list_flag_backups(self) -> list:
        return self._call("list_flag_backups")

    def restore_flag_backup(self, backup_path: str) -> dict:
        rep = self._call("restore_flag_backup", backup_path=backup_path)
        self._deltas, self._flag_token = [], ""
        return rep

    def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        conn = getattr(self, "_conn", None)
        if conn is not None:
            conn.close()

    def __del__(self):  # pragma: no cover -- best effort
        try:
            self.close()
        except Exception:
            pass


def _as_app(call_timeout: Optional[float] = None) -> dict:
    """calplot's worker and call settings: for its own connection, and for
    a worker on a kernel another window connected to (visplot's, C1e4)."""
    return dict(class_name=_CLASS, register_function=REGISTER_FUNCTION, wire_types=[],
                app="calplot",
                call_timeout=30.0 if call_timeout is None else call_timeout,
                data_methods=frozenset({"read", "commit_pending_flags", "restore_flag_backup"}),
                data_timeout=600.0 if call_timeout is None else call_timeout,
                restart_worker=True, restart_hint=RESTART_HINT, repeatable_methods=REPEATABLE)


def _local_error(exc, kernel_name: str) -> Exception:
    """A worker's error as the error calplot raises locally for it: a
    ``ValueError`` (not a calibration table, a bad selection) or a
    ``FileNotFoundError`` stays one, saying on which kernel; anything else
    is the connection's ``RemoteCallError``, with the remote traceback."""
    text = str(getattr(exc, "remote_error", "") or exc)
    tb = str(getattr(exc, "remote_traceback", "") or "")
    last = next((ln.strip() for ln in reversed(tb.strip().splitlines()) if ln.strip()), "")
    for name, kind in (("FileNotFoundError", FileNotFoundError), ("ValueError", ValueError)):
        if last.startswith(name + ":") or text.startswith(name + ":"):
            msg = text.split(name + ":", 1)[-1].strip()
            return kind(f"{msg} (on kernel {kernel_name!r})")
    return exc
