"""
Chunk 1b, Task 1 + Task 3.

`WorkerProcessTransport` (supervisor side) / `WorkerCommTransport`
(worker side) -- a `TransportBase` pair one level deeper than Chunk 1's
`KernelClientTransport`/`KernelCommTransport`, over a real OS subprocess
instead of the Jupyter Comm protocol. Length-prefixed framing (4-byte
big-endian length + JSON payload) via `cubevis.utils.remote_serialize`/
`remote_deserialize` (2026-09-08: split from the browser-facing
`serialize`/`deserialize` -- see `cubevis/utils/_conversion.py`'s
module docstring), matching the wire format used elsewhere in
`cubevis.remote` for consistency.

Spawned via `asyncio.create_subprocess_exec(sys.executable, "-m",
"cubevis.remote.worker_main", ...)` -- deliberately NOT
`multiprocessing`'s default `fork()`: fork-without-exec in a
multi-threaded parent is a documented hazard, and an ipykernel process
is multi-threaded (its own event loop plus whatever thread pools
`SyncBridge` instances have spun up).

Unchanged by Chunk 1c -- the pool (see _supervisor.py) spawns one of
these per execution context instead of exactly one per kernel, but the
transport itself needed no changes to support that.
"""
from __future__ import annotations

import asyncio
import hashlib
import logging
import os
import re
import struct
import time
import sys
from typing import Any, Callable, Dict, List, Optional

from cubevis.bokeh.transport import TransportBase
from cubevis.utils import remote_serialize, remote_deserialize
from . import _tasks

logger = logging.getLogger(__name__)

_HEADER = struct.Struct(">I")  # 4-byte big-endian length prefix


# Frame-level diagnostics (added 2026-09-06 for the DataArray investigation)
# are now OFF unless CUBEVIS_FRAME_DEBUG is set.  Unconditionally they
# opened, appended to and closed /tmp/cubevis_frame_debug2.log for every
# frame AND every 4 kB chunk of every frame, and MD5-hashed each payload
# twice -- on the order of 200 ms per MB relayed, which dominated remote
# redraw time (bench_remote_overhead.py, 2026-09-29).
#: High bit of a frame's length word: raw segments follow the JSON payload.
_RAW_SEGMENTS_FLAG = 0x80000000

_FRAME_DEBUG = bool(os.environ.get("CUBEVIS_FRAME_DEBUG"))
_FRAME_DEBUG_PATH = os.environ.get("CUBEVIS_FRAME_DEBUG_PATH",
                                   "/tmp/cubevis_frame_debug2.log")

#: Per-process relay statistics (bytes, frames, encode/decode seconds),
#: read by the benchmark through VisplotRemoteBackend.call_stats().
FRAME_STATS: Dict[str, float] = {"frames_out": 0, "bytes_out": 0, "encode_s": 0.0,
                                 "frames_in": 0, "bytes_in": 0, "decode_s": 0.0}


def _dbg(msg: str) -> None:
    if not _FRAME_DEBUG:
        return
    with open(_FRAME_DEBUG_PATH, "a") as f:
        f.write(f"[pid={os.getpid()}] {msg}\n")
        f.flush()


async def _write_frame(writer: asyncio.StreamWriter, message: Dict[str, Any]) -> None:
    t0 = time.perf_counter()
    from ._kernel_transport import _extract_pre_encoded
    buffers: list = []
    message = _extract_pre_encoded(message, buffers)
    payload = remote_serialize(message).encode("utf-8")
    FRAME_STATS["encode_s"] += time.perf_counter() - t0
    FRAME_STATS["frames_out"] += 1
    FRAME_STATS["bytes_out"] += len(payload) + sum(len(b) for b in buffers)
    if _FRAME_DEBUG:
        _dbg(f"_write_frame: message_id={message.get('message_id')!r}, {len(payload)} bytes, "
             f"{len(buffers)} raw segment(s), md5={hashlib.md5(payload).hexdigest()}")
    if buffers:
        # Extended frame: pre-encoded results travel as raw segments after
        # the JSON, so they are never escaped into (and parsed back out of)
        # the frame's JSON text.  High bit of the length marks the format.
        writer.write(_HEADER.pack(len(payload) | _RAW_SEGMENTS_FLAG))
        writer.write(payload)
        writer.write(_HEADER.pack(len(buffers)))
        for b in buffers:
            writer.write(_HEADER.pack(len(b)))
            writer.write(b)
    else:
        writer.write(_HEADER.pack(len(payload)))
        writer.write(payload)
    await writer.drain()


class FrameDecodeError(ValueError):
    """A whole frame was read but its content could not be decoded
    (transport review RK-3).  The framing is length-prefixed, so the
    stream is still in step: the reader goes on with the next frame.
    ``header`` holds the routing fields (comm_id, message_id, request_id,
    direction) when they could be read from the frame's JSON, else None."""

    def __init__(self, reason: str, header: Optional[Dict[str, Any]]):
        super().__init__(reason)
        self.reason = reason
        self.header = header


_ROUTING = ("comm_id", "message_id", "request_id", "direction")


def _routing_header(payload: bytes) -> Optional[Dict[str, Any]]:
    """The routing fields of a frame whose content could not be decoded,
    read with plain ``json`` (what fails is usually one value inside it: a
    type tag this process has not registered, say)."""
    import json
    try:
        raw = json.loads(payload)
    except Exception:                                    # noqa: BLE001
        return None
    if isinstance(raw, dict) and raw.get("type") == "map":
        # Bokeh's serializer writes a dict as {"type": "map", "entries": [[k, v], ...]}
        try:
            raw = {k: v for k, v in raw.get("entries") or [] if isinstance(k, str)}
        except (TypeError, ValueError):
            return None
    if not isinstance(raw, dict) or not isinstance(raw.get("comm_id"), str):
        return None
    return {k: (raw.get(k) if isinstance(raw.get(k), (str, type(None))) else None)
            for k in _ROUTING}


def undecodable_message(err: FrameDecodeError, where: str) -> Optional[Dict[str, Any]]:
    """What ``CommMgr`` is given for an undecodable frame: its routing
    header, flagged, with an error for the message (``UNDECODABLE``), or
    None when there is nothing to route it by."""
    from cubevis.bokeh.transport._comm_mgr import UNDECODABLE
    if err.header is None:
        return None
    what = f"{err.header.get('comm_id')}.{err.header.get('message_id')}"
    return {**err.header, UNDECODABLE: True,
            "message": {"error": f"a message ({what}) could not be decoded in {where}: "
                                 f"{err.reason}"}}


async def _read_frame(reader: asyncio.StreamReader) -> Optional[Dict[str, Any]]:
    """Returns None on clean EOF (peer closed its write side).  Raises
    ``FrameDecodeError`` for a frame read whole that cannot be decoded."""
    try:
        header = await reader.readexactly(4)
    except asyncio.IncompleteReadError:
        _dbg("_read_frame: EOF while reading header")
        return None
    (n,) = _HEADER.unpack(header)
    has_segments = bool(n & _RAW_SEGMENTS_FLAG)
    n &= ~_RAW_SEGMENTS_FLAG
    try:
        payload = await reader.readexactly(n)
        segments = []
        if has_segments:
            (count,) = _HEADER.unpack(await reader.readexactly(4))
            for _ in range(count):
                (m,) = _HEADER.unpack(await reader.readexactly(4))
                segments.append(await reader.readexactly(m))
    except asyncio.IncompleteReadError as e:
        _dbg(f"_read_frame: EOF mid-frame -- got {len(e.partial)} bytes")
        return None
    if _FRAME_DEBUG:
        _dbg(f"_read_frame: {n} bytes, md5={hashlib.md5(payload).hexdigest()}")
    t0 = time.perf_counter()
    try:
        result = remote_deserialize(payload.decode("utf-8"))
        if segments:
            from ._kernel_transport import _restore_pre_encoded
            result = _restore_pre_encoded(result, segments)
    except Exception as e:
        _dbg(f"_read_frame: remote_deserialize() RAISED: {type(e).__name__}: {e}")
        raise FrameDecodeError(f"{type(e).__name__}: {e}", _routing_header(payload)) from e
    FRAME_STATS["decode_s"] += time.perf_counter() - t0
    FRAME_STATS["frames_in"] += 1
    FRAME_STATS["bytes_in"] += n + sum(len(b) for b in segments)
    return result


_WARNING_LINE = re.compile(r"Warning: |^\s*warnings\.warn\(")


def _last_words(lines: List[str], n: int = 5) -> List[str]:
    """The last *n* stderr lines that are not Python warnings (a warning
    is two lines: ``file:line: SomethingWarning: ...`` and the source line,
    often ``warnings.warn(``)."""
    out: List[str] = []
    for line in reversed(lines):
        if not line.strip():
            continue
        if _WARNING_LINE.search(line):
            continue
        out.append(line)
        if len(out) >= n:
            break
    return list(reversed(out))


# ============================================================================
# Supervisor side
# ============================================================================
class WorkerProcessTransport(TransportBase):
    """
    Spawns and owns the worker subprocess. `send_message()`/incoming
    frames go over the subprocess's stdin/stdout; stderr is captured and
    relayed to this module's logger line-by-line rather than discarded
    -- Chunk 1's own hard-learned lesson about a plain script's logging
    defaults swallowing diagnostics and turning a real startup failure
    into an opaque error.
    """

    def __init__(self, comm_mgr_id: str,
                 worker_module: str = "cubevis.remote.worker_main",
                 extra_args: Optional[List[str]] = None,
                 env: Optional[Dict[str, str]] = None,
                 abort: Optional[Callable] = None):
        super().__init__(comm_mgr_id, abort=abort)
        self._worker_module = worker_module
        self._extra_args = extra_args or []
        self._env = env
        self._proc: Optional[asyncio.subprocess.Process] = None
        self._callback: Optional[Callable[[Dict[str, Any]], Any]] = None
        self._connected = False
        self._stderr_task: Optional[asyncio.Task] = None
        self._last_stderr_lines: List[str] = []  # small ring buffer for diagnosis
        # Set when the worker's stdout closes (it died or is exiting):
        # what the supervisor races every relayed request against
        # (``wait_exited``), so a dead worker is reported at once instead
        # of leaving the request unanswered (notes section 56).
        self._exited = asyncio.Event()
        self._closing = False
        self._callback_tasks: set = set()     # RK-8: callbacks run off the read loop

    @property
    def pid(self) -> Optional[int]:
        return self._proc.pid if self._proc is not None else None

    @property
    def returncode(self) -> Optional[int]:
        return self._proc.returncode if self._proc is not None else None

    async def connect(self) -> None:
        self._proc = await asyncio.create_subprocess_exec(
            sys.executable, "-m", self._worker_module,
            "--comm-mgr-id", self._comm_mgr_id,
            *self._extra_args,
            stdin=asyncio.subprocess.PIPE,
            stdout=asyncio.subprocess.PIPE,
            stderr=asyncio.subprocess.PIPE,
            env=self._env,
        )
        self._connected = True
        self._stderr_task = asyncio.ensure_future(self._relay_stderr())
        logger.debug(f"WorkerProcessTransport: spawned pid={self._proc.pid} "
                      f"module={self._worker_module!r}")

    async def _relay_stderr(self) -> None:
        assert self._proc is not None and self._proc.stderr is not None
        try:
            while True:
                line = await self._proc.stderr.readline()
                if not line:
                    break
                text = line.decode("utf-8", errors="replace").rstrip("\n")
                self._last_stderr_lines.append(text)
                if len(self._last_stderr_lines) > 200:
                    self._last_stderr_lines.pop(0)
                logger.warning(f"[worker pid={self.pid}] {text}")
        except Exception:
            logger.exception("WorkerProcessTransport: error relaying worker stderr")

    async def send_message(self, message: Dict[str, Any]) -> None:
        if self._proc is None or self._proc.stdin is None or not self._connected:
            return
        try:
            await _write_frame(self._proc.stdin, message)
        except (BrokenPipeError, ConnectionResetError):
            logger.warning(f"WorkerProcessTransport: worker pid={self.pid} pipe closed "
                            f"while sending; recent stderr: {self._last_stderr_lines[-10:]}")
            self._connected = False

    def set_message_callback(self, callback: Callable[[Dict[str, Any]], Any]) -> None:
        self._callback = callback

    async def run(self) -> Optional[str]:
        """Read the worker's frames until its stdout closes; returns why the
        worker went (``exit_reason``) when it was not closed by this side.

        Whatever ends the loop -- EOF, an error, cancellation -- the
        transport is marked disconnected and ``wait_exited`` returns, so
        ``relay`` answers the request it is waiting on instead of waiting
        forever (transport review RK-3).  A frame that cannot be decoded
        is reported to the request it answers, when its routing header can
        be read, and the loop goes on.  Callbacks run as tasks, so this
        loop keeps reading while one writes the next request to the
        worker's stdin (RK-8: a pipe deadlock once the worker also sends
        unsolicited frames)."""
        assert self._proc is not None and self._proc.stdout is not None
        try:
            while self._connected:
                try:
                    message = await _read_frame(self._proc.stdout)
                except FrameDecodeError as e:
                    logger.error(f"WorkerProcessTransport: worker pid={self.pid} sent a frame "
                                 f"that could not be decoded ({e.reason}); "
                                 + ("answering its request with the error" if e.header
                                    else "dropped (its routing header was unreadable too)"))
                    message = undecodable_message(e, "the remote kernel")
                    if message is None:
                        continue
                if message is None:
                    # Worker's stdout closed -- process died or is exiting.
                    break
                if self._callback is not None:
                    _tasks.dispatch(self._callback_tasks, self._callback(message), message,
                                    owner=f"WorkerProcessTransport pid={self.pid}")
        finally:
            # A reply read just before the end still counts (relay checks
            # the request before the exit): let its callback resolve it.
            await _tasks.drain(self._callback_tasks)
            self._connected = False
            self._exited.set()
        if not self._closing:
            reason = await self.exit_reason()
            logger.warning(f"WorkerProcessTransport: worker {reason}")
            return reason
        return None

    async def wait_exited(self) -> None:
        """Returns once the worker's stdout has closed (it died, or was
        told to exit)."""
        await self._exited.wait()

    async def exit_reason(self, wait: float = 5.0) -> str:
        """Why the worker is gone, for a person: its pid and host, how it
        ended (an exit status, or the signal -- SIGKILL most often being
        the system's memory limit), and, when it exited by itself, its
        last stderr lines other than Python's warnings.  A process killed
        by a signal said nothing about it: what it wrote before is only
        noise there (Darrell's try, 2026-11-03: xarray-ms's warnings from
        opening the MS), so none is shown."""
        import signal
        import socket
        rc = self.returncode
        if rc is None and self._proc is not None:
            try:
                rc = await asyncio.wait_for(self._proc.wait(), timeout=wait)
            except asyncio.TimeoutError:
                rc = None
        who = f"the worker process (pid {self.pid} on {socket.gethostname()})"
        if rc is None:
            how = "stopped answering (its output closed; the process is still there)"
        elif rc < 0:
            try:
                name = signal.Signals(-rc).name
            except ValueError:
                name = f"signal {-rc}"
            how = f"was killed ({name})"
            if -rc == signal.SIGKILL:
                how += (" -- most often the system's memory limit (the out-of-memory "
                        "killer); a narrower selection (one field, fewer SPWs) needs less")
        else:
            how = f"exited with status {rc}"
        last = [] if (rc is not None and rc < 0) else _last_words(self._last_stderr_lines)
        return f"{who} {how}" + (f". Its last words: {' | '.join(last)}" if last else "")

    async def close(self, timeout: float = 10.0) -> None:
        self._connected = False
        self._closing = True
        if self._proc is None:
            return

        if self._proc.stdin is not None:
            try:
                self._proc.stdin.close()
            except Exception:
                pass

        try:
            await asyncio.wait_for(self._proc.wait(), timeout=timeout)
        except asyncio.TimeoutError:
            logger.warning(f"WorkerProcessTransport: pid={self.pid} did not exit within "
                            f"{timeout}s after stdin close; terminating")
            self._proc.terminate()
            try:
                await asyncio.wait_for(self._proc.wait(), timeout=5.0)
            except asyncio.TimeoutError:
                logger.warning(f"WorkerProcessTransport: pid={self.pid} ignored SIGTERM; killing")
                self._proc.kill()
                await self._proc.wait()

        if self._stderr_task is not None:
            try:
                await asyncio.wait_for(self._stderr_task, timeout=2.0)
            except (asyncio.TimeoutError, asyncio.CancelledError):
                self._stderr_task.cancel()

    def is_connected(self) -> bool:
        return self._connected


# ============================================================================
# Worker side (runs inside the subprocess, via worker_main)
# ============================================================================
class WorkerCommTransport(TransportBase):
    """Worker-side leg. Reads/writes its own `sys.stdin.buffer`/
    `sys.stdout.buffer` directly -- the worker process has no other job."""

    def __init__(self, comm_mgr_id: str, abort: Optional[Callable] = None, wire_out=None):
        """``wire_out``: the binary stream frames are written to -- by default
        ``sys.stdout.buffer``; ``worker_main`` passes the stdout it kept for
        the protocol after pointing file descriptor 1 at stderr
        (``protect_wire``)."""
        super().__init__(comm_mgr_id, abort=abort)
        self._wire_out = wire_out
        self._reader: Optional[asyncio.StreamReader] = None
        self._writer: Optional[asyncio.StreamWriter] = None
        self._callback: Optional[Callable[[Dict[str, Any]], Any]] = None
        self._connected = False
        self._callback_tasks: set = set()     # RK-8: callbacks run off the read loop

    async def connect(self) -> None:
        loop = asyncio.get_running_loop()

        reader = asyncio.StreamReader()
        reader_protocol = asyncio.StreamReaderProtocol(reader)
        await loop.connect_read_pipe(lambda: reader_protocol, sys.stdin.buffer)

        writer_transport, writer_protocol = await loop.connect_write_pipe(
            asyncio.streams.FlowControlMixin,
            self._wire_out if self._wire_out is not None else sys.stdout.buffer
        )
        writer = asyncio.StreamWriter(writer_transport, writer_protocol, reader, loop)

        self._reader = reader
        self._writer = writer
        self._connected = True

    async def send_message(self, message: Dict[str, Any]) -> None:
        if self._writer is None or not self._connected:
            return
        try:
            await _write_frame(self._writer, message)
        except (BrokenPipeError, ConnectionResetError):
            self._connected = False

    def set_message_callback(self, callback: Callable[[Dict[str, Any]], Any]) -> None:
        self._callback = callback

    async def run(self) -> None:
        """Read the supervisor's frames until stdin closes.  An undecodable
        request is answered with the error (RK-3); callbacks run as tasks
        (RK-8), so a request that arrives while a handler is busy -- a
        re-ask, say -- is read at once.  Handlers on this worker are
        synchronous today, so they still run one at a time."""
        assert self._reader is not None
        try:
            while self._connected:
                try:
                    message = await _read_frame(self._reader)
                except FrameDecodeError as e:
                    logger.error(f"WorkerCommTransport: a frame could not be decoded "
                                 f"({e.reason})")
                    message = undecodable_message(e, "the worker")
                    if message is None:
                        continue
                if message is None:
                    break
                if self._callback is not None:
                    _tasks.dispatch(self._callback_tasks, self._callback(message), message,
                                    owner="WorkerCommTransport")
        finally:
            # Requests still being handled send their replies first.
            await _tasks.drain(self._callback_tasks, timeout=30.0)
            self._connected = False

    async def close(self) -> None:
        self._connected = False
        if self._writer is not None:
            try:
                self._writer.close()
            except Exception:
                pass

    def is_connected(self) -> bool:
        return self._connected
