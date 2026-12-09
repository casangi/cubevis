########################################################################
# Kernel-facing transports for remote execution (Chunk 1, Task 5).
#
# Two TransportBase implementations, mirroring the browser leg's
# WebSocketTransport / CommsTransport split, but for the new
# P_local <-> remote-kernel leg described in the design doc §2-3:
#
#   KernelClientTransport -- runs in P_local. Plays the *frontend* role
#       toward the remote kernel, using plain jupyter_client (whatever
#       actually starts/connects the kernel -- e.g. an sshpyk-provisioned
#       AsyncKernelManager -- is the caller's concern; this transport just
#       needs an AsyncKernelManager to drive). Pairs with a CommMgr in
#       CommMgr.ROLE_MIRROR.
#
#   KernelCommTransport -- runs inside the remote kernel process itself.
#       Plays the same role CommsTransport plays for the browser leg
#       (register a comm target, relay send()/on_msg() through it), but
#       with none of CommsTransport's anywidget/Colab/browser-bridge
#       machinery -- see its docstring below for why that machinery
#       specifically cannot be reused here. Pairs with a CommMgr in
#       CommMgr.ROLE_DEFAULT, run the same way _build_comm() already
#       constructs one for any local app.
#
# Both were checked against the real jupyter_client (8.9.1) / comm /
# ipykernel APIs, not assumed -- see cubevis-remote-execution-design.md's
# Chunk 1 addendum for what was verified and how.
#
# --- On this module's dependencies on cubevis (isolation note) --------
# This subpackage (cubevis.remote) is scoped to eventually be usable
# outside cubevis. Its dependency on cubevis.bokeh.transport's *public*
# surface (CommMgr, TransportBase) is fundamental and permanent -- that's
# the thing being bridged to a remote kernel, not an incidental coupling.
# Two narrower dependencies remain, both on non-underscore-prefixed-only
# modules, called out explicitly rather than silently relied on:
#   - cubevis.utils.remote_serialize/remote_deserialize: the wire-format
#     encoding for this subpackage's own P_local<->supervisor<->worker
#     traffic. Until 2026-09-08 this used the same serialize/deserialize
#     CommsTransport/WebSocketTransport use for real browser traffic,
#     deliberately, on the reasoning that staying consistent with one
#     shared encoding mattered more than avoiding the import. That
#     reasoning held right up until it didn't: a fix needed here (exact
#     tuple round-tripping, including tuple-as-dict-key, for Python-to-
#     Python traffic) has no sound equivalent for JavaScript, which has
#     no tuple type at all -- sharing the function meant either browser
#     traffic broke (an actual incident) or this subpackage's traffic
#     silently lost tuple fidelity. remote_serialize/remote_deserialize
#     keep the same JSON wire format and the same Enum/dataclass support
#     as serialize/deserialize -- only tuple handling differs -- so this
#     is a narrower divergence than "a separate encoding," not the thing
#     the original reasoning was trying to avoid.
#   - cubevis.bokeh.transport._environment.get_ipython_kernel_shell: a
#     small, generic "am I running inside a Jupyter kernel" check that
#     happens to live in a *private* (underscore-prefixed) module inside
#     bokeh.transport, despite not being Bokeh-specific at all. This is
#     the one real seam: if cubevis.remote is ever extracted to stand
#     alone, this helper should be promoted to a public location (or
#     vendored) rather than reaching into bokeh.transport's private
#     internals from outside the package.
########################################################################
from __future__ import annotations

import asyncio
import time
import logging
from queue import Empty
from typing import TYPE_CHECKING, Any, Callable, Dict, Optional
from uuid import uuid4

from cubevis.bokeh.transport import TransportBase
from cubevis.bokeh.transport._low_level_transport import TransportNotConnectedError
from cubevis.utils import remote_deserialize, remote_serialize
from . import _tasks

if TYPE_CHECKING:
    from jupyter_client.asynchronous.client import AsyncKernelClient
    from jupyter_client.manager import AsyncKernelManager

logger = logging.getLogger(__name__)

__all__ = ["KernelClientTransport", "KernelCommTransport"]


########################################################################
# P_local side: frontend role, backed by jupyter_client
########################################################################
# ---------------------------------------------------------------------------
# Pre-encoded result pass-through (2026-09-30)
# ---------------------------------------------------------------------------
# A worker reply to a ``pre_encoded`` call_method arrives in the kernel as
# ``{"__cv_pre_encoded__": <already-serialized string>}``.  Instead of
# embedding that (large, quote-heavy) string inside the comm message's JSON
# -- where Jupyter would escape it, and P_local would parse it once more --
# the kernel moves it into a binary *buffer* of the comm message and leaves
# ``{"__cv_pre_buffer__": i}`` in its place.  P_local puts it back before
# decoding.  Only replies to requests that asked for it carry the marker,
# so an older P_local never sees buffers.

_PRE = "__cv_pre_encoded__"
_BUF = "__cv_pre_buffer__"


def _extract_pre_encoded(obj, buffers, depth=0):
    if depth > 4:
        return obj
    if isinstance(obj, dict):
        if _PRE in obj and isinstance(obj[_PRE], str) and len(obj) == 1:
            buffers.append(obj[_PRE].encode("utf-8"))
            return {_BUF: len(buffers) - 1}
        return {k: _extract_pre_encoded(v, buffers, depth + 1) for k, v in obj.items()}
    return obj


def _restore_pre_encoded(obj, buffers, depth=0):
    if depth > 4 or not buffers:
        return obj
    if isinstance(obj, dict):
        if _BUF in obj and len(obj) == 1:
            b = buffers[int(obj[_BUF])]
            return {_PRE: bytes(b).decode("utf-8")}
        return {k: _restore_pre_encoded(v, buffers, depth + 1) for k, v in obj.items()}
    return obj


#: How long ``KernelClientTransport.run`` keeps trying while every read of
#: iopub fails (a closed socket or context) before it gives up and the link
#: is reported lost (transport review RK-5).  Between failed reads it waits
#: 0.05 s, doubling to at most ``_IOPUB_BACKOFF_MAX``.
IOPUB_GIVE_UP = 120.0
_IOPUB_BACKOFF_MAX = 2.0


def own_session_client(km):
    """A client of *km* with a Session of its own (same key).

    ``km.client()`` hands every client the manager's one Session, and a
    Session rejects a message whose signature it has already seen (its
    replay check, ``digest_history``).  Every iopub message reaches every
    client, so of two clients sharing it in one process -- two links to the
    same kernel manager, or a link and a cell run on a second client --
    only the first to read a message gets it; the other link loses its
    replies (found for kernel_fingerprint, 2026-11-01; for a second
    RemoteAppLink on the same kernel, 2026-12, which "Open another MS"
    (#49) may want)."""
    from jupyter_client.session import Session
    ks = km.session
    return km.client(session=Session(key=ks.key, signature_scheme=ks.signature_scheme,
                                     username=ks.username))


def _undecodable(text, exc: BaseException, where: str):
    """An envelope that could not be decoded, as ``CommMgr`` routes it
    (``UNDECODABLE``), or None when not even its routing header can be read
    (transport review RK-3)."""
    from ._worker_transport import FrameDecodeError, _routing_header, undecodable_message
    if isinstance(text, str):
        text = text.encode("utf-8", errors="replace")
    header = _routing_header(text) if isinstance(text, (bytes, bytearray)) else None
    return undecodable_message(FrameDecodeError(f"{type(exc).__name__}: {exc}", header), where)


#: P_local-side relay statistics: envelopes received from the kernel, their
#: size and the time spent decoding them (bench_remote_overhead.py).
CLIENT_STATS: Dict[str, float] = {"frames_in": 0, "bytes_in": 0, "decode_s": 0.0}

#: Kernel-side (supervisor) re-encode statistics: every reply the kernel
#: forwards to P_local is serialized again here.
KERNEL_STATS: Dict[str, float] = {"frames_out": 0, "bytes_out": 0, "encode_s": 0.0}


class KernelClientTransport(TransportBase):
    """
    TransportBase for P_local's kernel-facing side.

    Plays the *frontend* role toward a single remote Jupyter kernel:
    opens one multiplexed comm (mirroring the browser leg's "one comm per
    kernel" discipline from the design doc), sends every outgoing message
    as a `comm_msg` on the shell channel, and reads incoming `comm_msg`
    traffic off iopub in `run()`.

    This transport does NOT itself decide *how* the kernel is
    started/reached -- that's the `AsyncKernelManager`'s (and its
    provisioner's) job. Against a real cluster node that provisioner is
    `sshpyk-provisioner` (config'd via a kernelspec's
    `metadata.kernel_provisioner` stanza, per sshpyk's own docs); for the
    Chunk 1 spike it is exercised against a real local `ipykernel`
    process using the *same* `AsyncKernelManager`/`AsyncKernelClient` API
    surface sshpyk sits underneath (see
    test_task5_kernel_transport_spike.py). What was NOT exercised there,
    for lack of cluster/SSH access in that environment: the actual SSH
    tunneling and the `existing=`/`persistent=` reattach config sshpyk
    layers on top -- that is real, already-implemented sshpyk
    functionality (see `_worker.py` / the design doc addendum), just not
    something that sandbox could dial an SSH connection to test.

    Construction does not start anything (matches WebSocketTransport,
    which is handed an already-live websocket, and CommsTransport, which
    relies on an already-running kernel) -- `connect()` does the work:
    starts the kernel manager if needed, waits for the kernel to be
    ready, and completes the `comm_open` handshake against whatever
    target name the kernel side's `KernelCommTransport` registered.

    Most callers should not construct this directly -- see
    `cubevis.remote.open_remote_kernel_link()`, which wires this together
    with a `CommMgr(role=CommMgr.ROLE_MIRROR)` via `CommMgr.initialize()`
    (using the `'remote_kernel'` transport_type) instead of requiring
    private-attribute access from calling code.
    """

    def __init__(
        self,
        comm_mgr_id: str,
        kernel_manager: "AsyncKernelManager",
        target_name: Optional[str] = None,
        abort: Optional[Callable] = None,
        ready_timeout: float = 60.0,
    ):
        super().__init__(comm_mgr_id, abort)
        self._km = kernel_manager
        self._target_name = target_name or comm_mgr_id
        self._ready_timeout = ready_timeout

        self._client: Optional["AsyncKernelClient"] = None
        self._comm_id = str(uuid4())
        self._callback: Optional[Callable] = None
        self._connected = False
        self._closed = False
        self._callback_tasks: set = set()     # RK-8: callbacks run off the read loop
        #: Why the link stopped working, when it did without close() (RK-5):
        #: the kernel closed the comm, or iopub could not be read.
        self.lost_reason: Optional[str] = None

    async def connect(self) -> None:
        if not self._km.has_kernel:
            logger.debug(f"KernelClientTransport.connect: starting kernel for {self._comm_mgr_id}")
            await self._km.start_kernel()
        else:
            logger.debug(
                f"KernelClientTransport.connect: reattaching to already-running "
                f"kernel for {self._comm_mgr_id}"
            )

        self._client = own_session_client(self._km)
        self._client.start_channels()
        await self._client.wait_for_ready(timeout=self._ready_timeout)

        msg = self._client.session.msg(
            "comm_open",
            content={"comm_id": self._comm_id, "target_name": self._target_name, "data": {}},
        )
        self._client.shell_channel.send(msg)
        self._connected = True
        logger.debug(
            f"KernelClientTransport.connect: comm_open sent "
            f"(comm_id={self._comm_id}, target_name={self._target_name})"
        )

    async def renew_client(self, ready_timeout: Optional[float] = None) -> None:
        """A new kernel client, under a new session id, in place of the one
        in use (Scenario A, 2026-11-10).

        After the ssh connection under the kernel's tunnels was replaced
        (another network), ZeroMQ reconnects the old client's sockets by
        itself -- but its shell socket carries a fixed routing identity (the
        session id), and on the kernel's host the dead route's connection to
        the kernel's ROUTER socket is still open (that host's sshd has not
        noticed the client is gone).  A ROUTER drops a second peer claiming
        an identity in use, so nothing sent on the old shell socket arrives
        any more.  A new session id is a new identity.  The comm is the same
        (it is addressed by ``comm_id``, not by session); replies keep
        arriving on iopub, which ``run`` reads from whichever client is
        current."""
        if self._client is None or self._closed:
            return
        from jupyter_client.session import Session
        old = self._client
        ks = old.session
        client = self._km.client(session=Session(key=ks.key, signature_scheme=ks.signature_scheme,
                                                  username=ks.username))
        client.start_channels()
        try:
            await client.wait_for_ready(timeout=ready_timeout or self._ready_timeout)
        except BaseException:
            try:
                client.stop_channels()
            except Exception:
                pass
            raise
        self._client = client
        try:
            old.stop_channels()
        except Exception:
            logger.debug("KernelClientTransport.renew_client: stopping the old channels failed",
                         exc_info=True)
        logger.info(f"KernelClientTransport: new kernel client for {self._comm_mgr_id} "
                    f"(session {client.session.session[:8]})")

    def set_message_callback(self, callback: Callable[[Dict[str, Any]], None]) -> None:
        self._callback = callback

    async def send_message(self, message: Dict[str, Any]) -> None:
        if not self.is_connected() or self._client is None:
            raise TransportNotConnectedError("KernelClientTransport: not connected"
                                             + (f" ({self.lost_reason})" if self.lost_reason else ""))

        msg = self._client.session.msg(
            "comm_msg",
            content={"comm_id": self._comm_id, "data": {"envelope": remote_serialize(message)}},
        )
        self._client.shell_channel.send(msg)

    async def run(self) -> Optional[str]:
        """
        Poll iopub for comm_msg traffic addressed to our comm_id.

        Polls rather than blocking indefinitely so `close()` (which just
        sets `_closed`) can stop this loop promptly -- `get_iopub_msg`
        with a short timeout raises `queue.Empty` on the jupyter_client
        side rather than blocking forever, matching the same "keep the
        loop alive, check a flag" shape WebSocketTransport/CommsTransport
        already use.

        Returns None after ``close()``, or the reason the link stopped
        working otherwise (also kept in ``lost_reason``; RK-5): the kernel
        closed the comm, or iopub could not be read for ``IOPUB_GIVE_UP``
        seconds.  ``RemoteAppLink`` watches this task and fails what is
        waiting with that reason (RK-4).  Failed reads back off instead of
        spinning, and are logged once, then about once a minute.
        Callbacks run as tasks (RK-8), so this loop keeps reading while a
        reply's callback runs.
        """
        if self._client is None:
            raise RuntimeError("KernelClientTransport.run: connect() was not called")

        errors_since: Optional[float] = None
        errors = 0
        last_said = 0.0
        while not self._closed:
            client = self._client
            try:
                msg = await client.get_iopub_msg(timeout=0.5)
            except Empty:
                errors_since = None
                continue
            except asyncio.CancelledError:
                # stop_channels() on a client renew_client replaced cancels
                # its pending read; this task itself was not cancelled
                task = asyncio.current_task()
                if (client is not self._client and not self._closed
                        and not (task is not None and task.cancelling())):
                    continue
                raise
            except Exception as exc:
                if client is not self._client:
                    errors_since = None
                    continue                  # replaced under it (renew_client)
                now = time.monotonic()
                if errors_since is None:
                    errors_since, errors, last_said = now, 0, now
                    logger.exception("KernelClientTransport.run: error reading iopub")
                errors += 1
                if now - errors_since >= IOPUB_GIVE_UP:
                    self._connected = False
                    self.lost_reason = (f"reading from the kernel failed for "
                                        f"{now - errors_since:.0f} s ({errors} tries): "
                                        f"{type(exc).__name__}: {exc}")
                    return self.lost_reason
                if now - last_said >= 60.0:
                    last_said = now
                    logger.warning(f"KernelClientTransport.run: reading iopub still fails "
                                   f"after {now - errors_since:.0f} s ({errors} tries): "
                                   f"{type(exc).__name__}: {exc}")
                await asyncio.sleep(min(_IOPUB_BACKOFF_MAX, 0.05 * 2 ** min(errors, 6)))
                continue
            errors_since = None

            if msg.get("msg_type") not in ("comm_msg", "comm_close"):
                continue
            content = msg.get("content", {})
            if content.get("comm_id") != self._comm_id:
                continue
            if msg["msg_type"] == "comm_close":
                # Nothing more will come on this comm: say so, rather than
                # leave every waiting and later request to time out (RK-5).
                logger.warning(f"KernelClientTransport.run: the kernel closed comm "
                               f"{self._comm_id}")
                self._connected = False
                self.lost_reason = "the remote kernel closed the connection (its comm)"
                await _tasks.drain(self._callback_tasks)
                return self.lost_reason

            envelope = content.get("data", {}).get("envelope")
            if envelope is None:
                logger.warning("KernelClientTransport.run: comm_msg with no envelope, dropping")
                continue

            t0 = time.perf_counter()
            try:
                inner = remote_deserialize(envelope)
                bufs = msg.get("buffers") or []
                if bufs:
                    inner = _restore_pre_encoded(inner, bufs)
                    CLIENT_STATS["bytes_in"] += sum(len(b) for b in bufs)
            except Exception as exc:
                # Answer the request it replies to with the error (RK-3).
                inner = _undecodable(envelope, exc, "this process")
                logger.error(f"KernelClientTransport.run: a reply could not be decoded "
                             f"({type(exc).__name__}: {exc}); "
                             + ("its request gets the error" if inner else "dropped"))
                if inner is None:
                    continue
            CLIENT_STATS["decode_s"] += time.perf_counter() - t0
            CLIENT_STATS["frames_in"] += 1
            CLIENT_STATS["bytes_in"] += len(envelope)

            if self._callback is not None:
                _tasks.dispatch(self._callback_tasks, self._callback(inner), inner,
                                owner="KernelClientTransport")
        return None

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True

        if self._client is not None:
            try:
                msg = self._client.session.msg(
                    "comm_close", content={"comm_id": self._comm_id, "data": {}}
                )
                self._client.shell_channel.send(msg)
            except Exception:
                logger.exception("KernelClientTransport.close: error sending comm_close")
            try:
                self._client.stop_channels()
            except Exception:
                logger.exception("KernelClientTransport.close: error stopping channels")

        self._connected = False

    def is_connected(self) -> bool:
        return self._connected and not self._closed


########################################################################
# Remote kernel side: default role, headless (no browser/anywidget)
########################################################################
class KernelCommTransport(TransportBase):
    """
    TransportBase for the CommMgr running *inside* the remote kernel
    process.

    `CommsTransport` (the only existing `'jupyter'` transport) cannot
    serve this role: its `__init__` unconditionally calls
    `BokehInit.get_app_context().add_preflight_callable(self.display_bridge)`,
    and `display_bridge()` builds an `anywidget.AnyWidget` and calls
    `display()`, then `connect()` blocks on `self._conn_event`, which is
    only ever set from `_on_comm_open()` fired by a *JS* comm handshake
    (JupyterLab's widget manager, or the Colab eval_js/BroadcastChannel
    path). None of that has a counterpart when the peer is
    `KernelClientTransport` speaking plain jupyter_client -- there is no
    browser, no widget manager, nothing to render the bridge for. This
    was flagged as an open question in the design doc's Task 3
    ("reuse CommMgr as-is, or a lighter base class") but is really a
    separate, transport-level finding: `CommMgr` itself (queueing,
    reconnect, role tagging) is fine to reuse via `role=CommMgr.ROLE_DEFAULT`;
    the *browser-coupled parts of CommsTransport specifically* are not, and
    a headless sibling is needed regardless of the CommMgr-reuse decision.

    What this class keeps from CommsTransport: registering a comm target
    directly on the kernel's own comm_manager. `register_target()` is
    already transport-agnostic -- it fires for ANY `comm_open` with a
    matching target_name, regardless of whether the opener is JS via
    anywidget or a raw `jupyter_client` frontend (which is exactly what
    `KernelClientTransport` is). What it drops: the anywidget bridge, the
    Colab eval_js/BroadcastChannel chunking path, and the JS-side
    handshake wait -- none of which apply when both ends are Python.

    `target_name` is deliberately decoupled from `comm_mgr_id` (mirroring
    `KernelClientTransport`'s constructor): the design doc's "exactly one
    Jupyter comm per kernel" discipline means there is only ever one
    worker per kernel process, so `_worker.py`'s start-vs-reattach
    mechanism (`ensure_remote_worker`) uses a single well-known constant
    target name rather than a freshly-generated `comm_mgr_id` -- letting
    a *new* `KernelClientTransport` in a reattaching P_local process dial
    in without first having to learn a previous session's
    randomly-generated id from anywhere.
    """

    def __init__(self, comm_mgr_id: str, abort: Optional[Callable] = None,
                 target_name: Optional[str] = None,
                 open_timeout: float = 60.0):
        super().__init__(comm_mgr_id, abort)
        self._target_name = target_name or comm_mgr_id
        self._callback: Optional[Callable] = None
        self._connected = False
        self._closed = False
        self._comm = None  # the comm.BaseComm/ipykernel.comm.Comm opened by the peer
        self._open_event = asyncio.Event()
        self._open_timeout = open_timeout
        self._callback_tasks: set = set()     # RK-4: dispatched callbacks, kept
        #: Told 'ready' when a peer opens the comm and 'lost' when the
        #: current one closes (CommMgr._on_comms_frontend; RK-6): set by
        #: CommMgr.initialize(), or by ensure_remote_worker.
        self.on_frontend: Optional[Callable[[str], None]] = None

    async def connect(self) -> None:
        # See the module docstring's isolation note -- this is the one
        # private-module dependency this subpackage has.
        from cubevis.bokeh.transport._environment import get_ipython_kernel_shell

        shell = get_ipython_kernel_shell()
        if shell is None:
            raise RuntimeError(
                "KernelCommTransport requires a real Jupyter kernel session "
                "(is_jupyter_kernel() must be True). Unlike CommsTransport "
                "there is no JS-bridge fallback here -- this transport is "
                "for the headless remote-kernel leg only."
            )

        try:
            import comm as _comm_pkg
            _comm_pkg.get_comm_manager().register_target(self._target_name, self._on_comm_open)
            logger.debug(
                f"KernelCommTransport.connect: registered target "
                f"{self._target_name!r} via comm.create_comm"
            )
        except ImportError:
            shell.kernel.comm_manager.register_target(self._target_name, self._on_comm_open)
            logger.debug(
                f"KernelCommTransport.connect: registered target "
                f"{self._target_name!r} via ipykernel.comm.Comm (fallback)"
            )

        await asyncio.wait_for(self._open_event.wait(), timeout=self._open_timeout)
        self._connected = True

    def _on_comm_open(self, kernel_comm, open_msg: Dict[str, Any]) -> None:
        """Called by the kernel's comm_manager when the peer opens our target
        (the first P_local, or one reattaching).

        Marks the transport connected (RK-6): ``ensure_remote_worker``
        never calls ``connect()``, so before 2026-12 ``is_connected()`` was
        always False in the real bootstrap path, and a message this side
        sent on its own (not a reply) was held forever.  What is held is
        sent now (``on_frontend('ready')``)."""
        kernel_comm.on_msg(self._on_comm_msg)
        # Bound to this comm: the close of a comm a reattach has replaced
        # must not mark the new one disconnected.
        kernel_comm.on_close(lambda msg, _c=kernel_comm: self._on_comm_close(msg, _c))
        self._comm = kernel_comm
        self._connected = True
        self._open_event.set()
        logger.debug(f"KernelCommTransport._on_comm_open: comm opened for {self._comm_mgr_id}")
        if self.on_frontend is not None:
            try:
                self.on_frontend('ready')
            except Exception:                            # noqa: BLE001
                logger.exception("KernelCommTransport._on_comm_open: flushing held messages failed")

    def _on_comm_msg(self, msg: Dict[str, Any]) -> None:
        envelope = msg.get("content", {}).get("data", {}).get("envelope")
        if envelope is None:
            logger.warning("KernelCommTransport._on_comm_msg: no envelope, dropping")
            return
        try:
            inner = remote_deserialize(envelope)
        except Exception as exc:
            # Answer the request with the error instead of letting it
            # time out (RK-3).
            inner = _undecodable(envelope, exc, "the remote kernel")
            logger.error(f"KernelCommTransport._on_comm_msg: a request could not be decoded "
                         f"({type(exc).__name__}: {exc}); "
                         + ("answering it with the error" if inner else "dropped"))
            if inner is None:
                return
        if self._callback is not None:
            # Kept, and its failure logged (RK-4).
            _tasks.dispatch(self._callback_tasks, self._callback(inner), inner,
                            owner="KernelCommTransport")

    def _on_comm_close(self, msg: Dict[str, Any], kernel_comm=None) -> None:
        if kernel_comm is not None and kernel_comm is not self._comm:
            logger.debug(f"KernelCommTransport._on_comm_close: an earlier comm closed "
                         f"({self._comm_mgr_id}); the current one stays")
            return
        logger.debug(f"KernelCommTransport._on_comm_close: peer closed {self._comm_mgr_id}")
        self._connected = False
        if self.on_frontend is not None:
            try:
                self.on_frontend('lost')
            except Exception:                            # noqa: BLE001
                logger.exception("KernelCommTransport._on_comm_close: on_frontend failed")

    def set_message_callback(self, callback: Callable[[Dict[str, Any]], None]) -> None:
        self._callback = callback

    async def send_message(self, message: Dict[str, Any]) -> None:
        if self._comm is None:
            raise TransportNotConnectedError("KernelCommTransport: no comm open yet")
        t0 = time.perf_counter()
        buffers: list = []
        message = _extract_pre_encoded(message, buffers)
        env = remote_serialize(message)
        KERNEL_STATS["encode_s"] += time.perf_counter() - t0
        KERNEL_STATS["frames_out"] += 1
        KERNEL_STATS["bytes_out"] += len(env) + sum(len(b) for b in buffers)
        if buffers:
            self._comm.send({"envelope": env}, buffers=buffers)
        else:
            self._comm.send({"envelope": env})

    async def run(self) -> None:
        while not self._closed:
            await asyncio.sleep(0.1)

    async def close(self) -> None:
        if self._closed:
            return
        self._closed = True
        if self._comm is not None:
            try:
                self._comm.close()
            except Exception:
                logger.exception("KernelCommTransport.close: error closing comm")
        self._connected = False

    def is_connected(self) -> bool:
        return self._connected and not self._closed
