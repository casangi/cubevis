"""
test_session_end.py
===================
A browser tab whose Python has finished (2026-12-04).  A tab -- visplot,
vispanel, iclean, gridplot run as tasks -- used to keep reconnecting with
backoff, then pause, with no sign that anything was wrong.  Now:

* Python tells it: ``WebSocketTransport.end_session`` sends ``__ended__``
  and closes with ENDED_CLOSE_CODE (4003); ``CommMgr.shutdown`` does so
  before closing, and an atexit hook (``CommMgr._watch_exit`` /
  ``_tell_page_at_exit``) does so when the process ends -- a kernel shut
  down or restarted never reaches shutdown().  Its server's own close (Done,
  Ctrl-C, the task returning) sends 1001, which the page takes the same way.
* The page (``comm_mgr.ts`` ``onEnded``) stops reconnecting and shows
  "Session ended" ("Keep viewing" leaves a thin strip); in a notebook output
  it shutters the GUI instead.  After a few failed reconnects with no word
  from Python (a crash), a thin strip says the connection was lost and it
  keeps retrying -- a laptop waking from sleep looks the same.  Except
  (2026-12-05) when its reconnects are refused: on 127.0.0.1 that means
  nothing listens on the port, so three in a row end the session.

Harness checks: devel/tools/visplot_headless (live.sh, SIGINT and SIGKILL
to serve.py) and devel/tools/jupyterlab_headless
``examples/task_tab_kernel_end.py`` (kernel shutdown and restart).
"""
from __future__ import annotations

import asyncio
import gc
import json
import pathlib
import threading
import weakref

import pytest

from cubevis.bokeh.transport._low_level_transport import (
    WebSocketTransport, ENDED_CLOSE_CODE, REFUSED_CLOSE_CODE)
from cubevis.bokeh.transport import _comm_mgr

ROOT = pathlib.Path(__file__).resolve().parents[3]


class _FakeSocket:
    def __init__(self, fail_send=False):
        self.sent, self.closed, self.fail_send = [], None, fail_send

    async def send(self, data):
        if self.fail_send:
            raise ConnectionError("gone")
        self.sent.append(data)

    async def close(self, code=1000, reason=""):
        self.closed = (code, reason)


def _transport(sock):
    t = WebSocketTransport("cm-1", sock)
    t._connected = True
    t._initialized = True
    return t


def _decoded(raw):
    from cubevis.utils import deserialize
    return deserialize(raw)


# --- the transport ---------------------------------------------------------------

def test_codes_are_distinct():
    assert ENDED_CLOSE_CODE == 4003
    assert len({ENDED_CLOSE_CODE, REFUSED_CLOSE_CODE, _comm_mgr.SUPERSEDED_CLOSE_CODE}) == 3


def test_end_session_says_so_then_closes():
    sock = _FakeSocket()
    t = _transport(sock)
    asyncio.run(t.end_session("python exited"))
    assert [_decoded(m) for m in sock.sent] == [{"type": "__ended__", "reason": "python exited"}]
    assert sock.closed == (ENDED_CLOSE_CODE, "session ended")
    assert not t.is_connected() and t._closed
    asyncio.run(t.end_session())                    # once only
    assert len(sock.sent) == 1


def test_end_session_closes_even_when_the_message_fails():
    sock = _FakeSocket(fail_send=True)
    t = _transport(sock)
    asyncio.run(t.end_session())
    assert sock.closed == (ENDED_CLOSE_CODE, "session ended")


def test_end_session_on_a_closed_transport_does_nothing():
    sock = _FakeSocket()
    t = _transport(sock)
    t._closed = True
    asyncio.run(t.end_session())
    assert sock.sent == [] and sock.closed is None


# --- CommMgr.shutdown -------------------------------------------------------------

class _Ended:
    def __init__(self):
        self.calls = []

    async def end_session(self, reason=""):
        self.calls.append(("end", reason))

    async def close(self):
        self.calls.append(("close",))


def test_shutdown_tells_the_page_before_closing():
    # CommMgr is a Bokeh model: run its shutdown() on a plain stand-in
    class _Stand:
        state = _comm_mgr.AppState.RUNNING
        _on_shutdown = None
        _shutdown_callback_called = False
        def _cancel_reconnect_watchdog(self):
            pass
    m = _Stand()
    for name in ("_handlers", "_pending", "_pending_requests", "_request_meta",
                 "_last_request", "_send_queue", "_comms"):
        setattr(m, name, {})
    t = _Ended()
    m._transport = t
    asyncio.run(_comm_mgr.CommMgr.shutdown(m, reason=_comm_mgr.ShutdownReason.REQUESTED))
    assert t.calls == [("end", "shutdown_requested"), ("close",)]
    assert m.state == _comm_mgr.AppState.STOPPED


def test_shutdown_source_tells_the_page_first():
    import inspect
    src = inspect.getsource(_comm_mgr.CommMgr.shutdown)
    assert src.index("end_session") < src.index("await self._transport.close()")


# --- at exit ------------------------------------------------------------------------

class _Mgr:
    pass


def _mgr_with(loop, transport):
    m = _Mgr()
    m._transport, m._ws_loop = transport, loop
    return m


def test_at_exit_on_a_stopped_loop():
    # an exiting kernel: its loop has stopped in this thread, not closed
    loop = asyncio.new_event_loop()
    try:
        t = _Ended()
        m = _mgr_with(loop, t)
        _comm_mgr._tell_page_at_exit(weakref.ref(m))
        assert t.calls == [("end", "python exited")]
    finally:
        loop.close()


def test_at_exit_with_the_loop_in_another_thread():
    loop = asyncio.new_event_loop()
    th = threading.Thread(target=loop.run_forever, daemon=True)
    th.start()
    try:
        t = _Ended()
        m = _mgr_with(loop, t)
        _comm_mgr._tell_page_at_exit(weakref.ref(m))
        assert t.calls == [("end", "python exited")]
    finally:
        loop.call_soon_threadsafe(loop.stop)
        th.join(5)
        loop.close()


def test_at_exit_gives_up_quickly_on_a_page_that_hangs():
    class _Hangs:
        async def end_session(self, reason=""):
            await asyncio.sleep(60)
    loop = asyncio.new_event_loop()
    try:
        import time
        t0 = time.monotonic()
        _comm_mgr._tell_page_at_exit(weakref.ref(_mgr_with(loop, _Hangs())))
        assert time.monotonic() - t0 < 5
    finally:
        loop.close()


@pytest.mark.parametrize("case", ["gone", "closed_loop", "no_loop", "comm_transport"])
def test_at_exit_does_nothing_when_it_cannot(case):
    loop = asyncio.new_event_loop()
    t = _Ended()
    m = _mgr_with(loop, t)
    if case == "closed_loop":
        loop.close()
    elif case == "no_loop":
        m._ws_loop = None
    elif case == "comm_transport":
        m._transport = object()                     # no end_session (a notebook comm)
    ref = weakref.ref(m)
    if case == "gone":
        del m
        gc.collect()
    _comm_mgr._tell_page_at_exit(ref)
    assert t.calls == []
    if not loop.is_closed():
        loop.close()


def test_watch_exit_registers_once(monkeypatch):
    seen = []
    import atexit
    monkeypatch.setattr(atexit, "register", lambda fn, *a: seen.append((fn, a)))
    m = _Mgr()
    loop = asyncio.new_event_loop()
    try:
        _comm_mgr.CommMgr._watch_exit(m, loop)
        _comm_mgr.CommMgr._watch_exit(m, loop)
        assert len(seen) == 1 and seen[0][0] is _comm_mgr._tell_page_at_exit
        assert seen[0][1][0]() is m and m._ws_loop is loop
    finally:
        loop.close()


# --- the page (TypeScript, source checks) --------------------------------------------

def _ts(name):
    return (ROOT / "cubevisjs" / "src" / "bokeh" / "transport" / name).read_text()


def test_page_takes_ended_three_ways():
    ts = _ts("low_level_transport.ts")
    assert "export const ENDED_CLOSE_CODE = 4003" in ts
    assert 'data.type === "__ended__"' in ts and "this.comm_mgr.onEnded(" in ts
    assert "event.code === ENDED_CLOSE_CODE" in ts
    assert "event.code === GOING_AWAY && !this.pageLeaving" in ts
    assert "this.pageLeaving = true" in ts           # set on pagehide


def test_page_stops_and_says_so():
    ts = _ts("comm_mgr.ts")
    body = ts[ts.index("    onEnded(why"):ts.index("    /** This page is a notebook output")]
    for want in ("this.shouldReconnect = false", "this.state = AppState.STOPPED",
                 "this.inNotebook()", "this.disableShowable(", "\"Session ended\"",
                 "\"Keep viewing\""):
        assert want in body, want


def test_lost_strip_while_retrying():
    ts = _ts("comm_mgr.ts")
    assert "const LOST_STRIP_AFTER = 3" in ts
    sched = ts[ts.index("    private scheduleReconnect(): void {"):ts.index("    private startAttempt(")]
    assert "this.reconnectAttempts >= LOST_STRIP_AFTER" in sched
    assert "Python isn't answering" in sched
    conn = ts[ts.index("    private async connectWebSocket("):ts.index("    private async connectComms(")]
    assert "this.hideStrip()" in conn


# --- refused reconnects: the Python is gone (2026-12-05) -------------------------------
# On 127.0.0.1 a connection attempt that fails within milliseconds, before the
# socket opened, was refused: nothing listens on the port.  A Python that is
# alive but busy (loop blocked, or SIGSTOP) still listens, so its attempts
# stay pending; loopback does not go over the network.  Three refusals in a
# row, on a page that had been connected, end the session.

def test_connect_marks_a_fast_failure_before_open_as_refused():
    ts = _ts("low_level_transport.ts")
    assert "export const REFUSED_WITHIN_MS = 1000" in ts
    body = ts[ts.index("    async connect(): Promise<void> {"):ts.index("    private startHeartbeat(")]
    assert "const started = Date.now()" in body
    assert "err.refused = !this.connected && (Date.now() - started) < REFUSED_WITHIN_MS" in body


def test_three_refusals_after_a_connection_end_the_session():
    ts = _ts("comm_mgr.ts")
    assert "const REFUSED_ENDS_AFTER = 3" in ts
    start = ts[ts.index("    private startAttempt(claim: boolean): void {"):]
    start = start[:start.index("\n    }\n") + 6]
    assert "this.activeTransportType === 'websocket' && this.everConnected" in start
    assert "(e as any)?.refused" in start
    assert 'this.onEnded("refused")' in start
    assert "this.refusedInRow = 0" in start              # anything else resets the count
    conn = ts[ts.index("    private async connectWebSocket("):ts.index("    private async connectComms(")]
    assert "this.refusedInRow = 0" in conn and "this.everConnected = true" in conn
    ended = ts[ts.index("    onEnded(why"):ts.index("    /** This page is a notebook output")]
    assert 'why === "refused"' in ended and "no longer running" in ended
