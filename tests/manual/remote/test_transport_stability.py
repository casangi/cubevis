"""
Transport stability (branch transport-stability-01, 2026-12): the items of
issue #47 taken there, from the transport review
(devel/notes/drs/review/transport_review_2026-11-16.md section 6).

    RK-3  an undecodable frame no longer kills the supervisor's relay
    RK-4  background read loops are kept and watched; their end fails what waits
    RK-5  KernelClientTransport.run: backoff, comm_close, open's round trip
    RK-6  the kernel side reports connected and sends what it held
    RK-2  one comm per execution context, plus the control comm
    RK-8  read loops dispatch callbacks instead of awaiting them inline

Each test names its item.  The unit tests use fake streams and transports;
the others a ``python3`` kernel on this computer (no CUBEVIS_TEST_KERNEL_PYTHON
needed), as test_worker_death.py does.
"""
import asyncio
import json
import os
import struct
import time

import pytest

pytest.importorskip("jupyter_client")
pytest.importorskip("ipykernel")

from jupyter_client import AsyncKernelManager

from cubevis.bokeh.transport import CommMgr, TransportBase
from cubevis.bokeh.transport._comm_mgr import UNDECODABLE
from cubevis.remote import (RemoteAppLink, ExecutionContext, RemoteLinkLostError,
                            RemoteLinkOpenError)
from cubevis.remote import _kernel_transport as kt
from cubevis.remote._link import _execute_and_collect
from cubevis.remote._worker_transport import (FrameDecodeError, WorkerCommTransport,
                                              WorkerProcessTransport, _read_frame)
from cubevis.utils import remote_serialize

# A payload that is valid JSON, but names a class no process here has
# (what a type tag that is not registered on one side looks like).
_UNKNOWN_TYPE = {"type": "object", "name": "cv_nowhere_module.Thing", "attributes": {}}


def _frame(obj) -> bytes:
    """A frame as the wire carries it: remote_serialize's JSON, with
    ``_UNKNOWN_TYPE`` left in as is (no serializer would write it here)."""
    if isinstance(obj, (bytes, bytearray)):
        payload = bytes(obj)
    else:
        text = remote_serialize({**obj, "message": "__HOLE__"} if "message" in obj else obj)
        payload = text.replace('"__HOLE__"', json.dumps(obj["message"])).encode("utf-8") \
            if "message" in obj else text.encode("utf-8")
    return struct.pack(">I", len(payload)) + payload


def _reader(*frames: bytes, eof: bool = True) -> asyncio.StreamReader:
    r = asyncio.StreamReader()
    for f in frames:
        r.feed_data(f)
    if eof:
        r.feed_eof()
    return r


class _FakeProc:
    """Just what WorkerProcessTransport.run() and exit_reason() read."""
    def __init__(self, stdout):
        self.stdout = stdout
        self.stdin = None
        self.stderr = None
        self.pid = 4242
        self.returncode = 0

    async def wait(self):
        return 0


def _fake_worker_transport(reader) -> WorkerProcessTransport:
    t = WorkerProcessTransport("fake")
    t._proc = _FakeProc(reader)
    t._connected = True
    return t


class _RecordingTransport(TransportBase):
    """A connected transport that records what CommMgr sends."""
    def __init__(self):
        super().__init__("rec")
        self.sent = []

    async def connect(self):
        pass

    async def send_message(self, message):
        self.sent.append(message)

    def set_message_callback(self, callback):
        self.cb = callback

    async def run(self):
        pass

    async def close(self):
        pass

    def is_connected(self):
        return True


async def _kernel_link(name):
    src_path = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "..", ".."))
    km = AsyncKernelManager(kernel_name="python3")
    await km.start_kernel(env={**os.environ, "PYTHONPATH": src_path})
    link = await RemoteAppLink.open(km, worker_target_name=name, timeout=30)
    return km, link


async def _in_kernel(km, code, timeout=30):
    """Run *code* in the kernel (as a second frontend would); its printed lines."""
    client = kt.own_session_client(km)
    client.start_channels()
    try:
        await client.wait_for_ready(timeout=timeout)
        return await _execute_and_collect(client, code, timeout=timeout)
    finally:
        client.stop_channels()


async def _close(km, link):
    try:
        await link.close(timeout=10)
    except Exception:
        pass
    await km.shutdown_kernel(now=True)


# ---------------------------------------------------------------- RK-3 ----
@pytest.mark.asyncio
async def test_rk3_read_frame_reports_an_undecodable_frame_with_its_header():
    msg = {"comm_id": "worker", "message_id": "ping", "request_id": "r1",
           "direction": "mirror", "message": _UNKNOWN_TYPE}
    after = {"comm_id": "worker", "message_id": "ping", "request_id": "r2",
             "direction": "mirror", "message": {"ok": 1}}
    r = _reader(_frame(msg), _frame(after))
    with pytest.raises(FrameDecodeError) as err:
        await _read_frame(r)
    assert err.value.header == {"comm_id": "worker", "message_id": "ping",
                                "request_id": "r1", "direction": "mirror"}
    # The stream is still in step: the next frame reads.
    assert (await _read_frame(r))["request_id"] == "r2"


@pytest.mark.asyncio
async def test_rk3_relay_loop_survives_an_undecodable_frame_and_sets_exited():
    got = []

    async def cb(m):
        got.append(m)

    bad = {"comm_id": "worker", "message_id": "ping", "request_id": "r1",
           "direction": "mirror", "message": _UNKNOWN_TYPE}
    good = {"comm_id": "worker", "message_id": "ping", "request_id": "r2",
            "direction": "mirror", "message": {"ok": 1}}
    t = _fake_worker_transport(_reader(_frame(bad), _frame(b"not json at all"), _frame(good)))
    t.set_message_callback(cb)
    await asyncio.wait_for(t.run(), timeout=10)
    assert t._exited.is_set() and not t.is_connected()
    assert [m["request_id"] for m in got] == ["r1", "r2"]    # the unreadable one dropped
    assert got[0][UNDECODABLE] and "could not be decoded" in got[0]["message"]["error"]


@pytest.mark.asyncio
async def test_rk3_a_raising_callback_does_not_kill_the_relay():
    seen = []

    async def cb(m):
        seen.append(m["request_id"])
        raise RuntimeError("callback bug")

    frames = [_frame({"comm_id": "w", "message_id": "x", "request_id": f"r{i}",
                      "direction": "mirror", "message": {}}) for i in range(3)]
    t = _fake_worker_transport(_reader(*frames))
    t.set_message_callback(cb)
    await asyncio.wait_for(t.run(), timeout=10)
    assert seen == ["r0", "r1", "r2"] and t._exited.is_set()


@pytest.mark.asyncio
async def test_rk3_read_loop_failure_still_sets_exited():
    class Boom(asyncio.StreamReader):
        async def readexactly(self, n):
            raise OSError("pipe went bad")

    t = _fake_worker_transport(Boom())
    with pytest.raises(OSError):
        await t.run()
    assert t._exited.is_set() and not t.is_connected()


@pytest.mark.asyncio
async def test_rk3_commmgr_routes_an_undecodable_reply_and_request():
    mgr = CommMgr(role=CommMgr.ROLE_MIRROR, transport_type="remote_kernel")
    tr = _RecordingTransport()
    await mgr.initialize(transport=tr)
    comm = mgr.open("worker")
    ran = []
    comm.register("thing", lambda m: ran.append(m))
    replies = []
    await comm.send("ping", {}, callback=replies.append)
    rid = tr.sent[-1]["request_id"]
    await mgr._route_message({"comm_id": "worker", "message_id": "ping", "request_id": rid,
                              "direction": tr.sent[-1]["direction"], UNDECODABLE: True,
                              "message": {"error": "could not be decoded"}})
    assert replies == [{"error": "could not be decoded"}]
    assert "worker" not in mgr._pending                    # the comm moves on
    # A request from the peer: answered with the error, handler not run.
    await mgr._route_message({"comm_id": "worker", "message_id": "thing", "request_id": "p1",
                              "direction": mgr._peer_direction, UNDECODABLE: True,
                              "message": {"error": "could not be decoded"}})
    assert ran == []
    assert tr.sent[-1]["request_id"] == "p1" and "error" in tr.sent[-1]["message"]


@pytest.mark.asyncio
async def test_rk3_an_undecodable_worker_reply_is_answered_and_the_link_lives_on():
    km, link = await _kernel_link("test-stability-rk3")
    try:
        ctx = await link.create_context()
        # A value of a class that exists only in the worker: the supervisor
        # cannot decode the reply.  Before: its relay task died, this call
        # waited out its timeout, and every later call to the context too.
        assert await ctx.exec_code(
            "import sys, types\n"
            "m = types.ModuleType('cv_only_in_worker')\n"
            "sys.modules['cv_only_in_worker'] = m\n"
            "exec('import dataclasses\\n@dataclasses.dataclass\\nclass Thing:\\n    x: int = 1',"
            " m.__dict__)\n"
            "_result = 1") == 1
        t0 = time.monotonic()
        reply = await ctx.dispatch_fast("eval_code",
                                        {"code": "sys.modules['cv_only_in_worker'].Thing()"},
                                        timeout=60)
        assert time.monotonic() - t0 < 15
        assert isinstance(reply, dict) and "could not be decoded" in reply.get("error", ""), reply
        assert (await ctx.dispatch_fast("ping", {}, timeout=15))["pong"]
    finally:
        await _close(km, link)


# ---------------------------------------------------------------- RK-4/5 --
@pytest.mark.asyncio
async def test_rk4_rk5_a_failing_iopub_fails_waiting_calls_and_later_ones(monkeypatch):
    monkeypatch.setattr(kt, "IOPUB_GIVE_UP", 2.0)
    km, link = await _kernel_link("test-stability-rk4")
    try:
        ctx = await link.create_context()
        assert (await ctx.dispatch_fast("ping", {}))["pong"]
        calls = 0

        async def broken(*a, **k):
            nonlocal calls
            calls += 1
            raise OSError("socket closed")

        link.transport._client.get_iopub_msg = broken
        t0 = time.monotonic()
        with pytest.raises(RemoteLinkLostError, match="reading from the kernel failed"):
            await ctx.dispatch_fast("slow_echo", {"duration": 20}, timeout=60)
        took = time.monotonic() - t0
        assert took < 10, f"reported after {took:.1f} s"
        assert calls < 40, f"{calls} reads in {took:.1f} s: no backoff"
        with pytest.raises(RemoteLinkLostError):
            await ctx.dispatch_fast("ping", {}, timeout=5)
    finally:
        await _close(km, link)


@pytest.mark.asyncio
async def test_rk5_the_kernel_closing_the_comm_fails_calls_at_once():
    km, link = await _kernel_link("test-stability-rk5-close")
    try:
        ctx = await link.create_context()
        assert (await ctx.dispatch_fast("ping", {}))["pong"]
        await _in_kernel(km, "get_ipython().user_ns['__cubevis_remote_worker__']"
                             ".transport._comm.close()")
        t0 = time.monotonic()
        with pytest.raises(RemoteLinkLostError, match="closed the connection"):
            for _ in range(20):                # the close may arrive just after a call
                await ctx.dispatch_fast("ping", {}, timeout=30)
                await asyncio.sleep(0.2)
        assert time.monotonic() - t0 < 15
    finally:
        await _close(km, link)


@pytest.mark.asyncio
async def test_rk5_open_with_another_target_name_fails_at_once():
    km, link = await _kernel_link("test-stability-rk5-first")
    try:
        t0 = time.monotonic()
        with pytest.raises(RemoteLinkOpenError, match="does not answer"):
            # The kernel keeps its first target (ensure_remote_worker).
            await RemoteAppLink.open(km, worker_target_name="test-stability-rk5-other",
                                     timeout=20)
        assert time.monotonic() - t0 < 25
        assert (await link.supervisor_info())["pid"]        # the first link still works
    finally:
        await _close(km, link)


def test_rk5_send_message_when_not_connected_is_transport_not_connected():
    from cubevis.bokeh.transport._low_level_transport import TransportNotConnectedError
    t = kt.KernelClientTransport("x", kernel_manager=None)
    with pytest.raises(TransportNotConnectedError):
        asyncio.run(t.send_message({}))


# ---------------------------------------------------------------- RK-6 ----
@pytest.mark.asyncio
async def test_rk6_kernel_side_is_connected_and_its_own_messages_arrive():
    km, link = await _kernel_link("test-stability-rk6")
    try:
        lines = await _in_kernel(km, "print('CONNECTED', get_ipython().user_ns"
                                     "['__cubevis_remote_worker__'].transport.is_connected())")
        assert "CONNECTED True" in lines
        got = asyncio.get_running_loop().create_future()
        push = link.mgr.open("kernel-push")
        push.register("hello", lambda m: got.done() or got.set_result(m))
        await _in_kernel(km, "import asyncio\n"
                             "_h = get_ipython().user_ns['__cubevis_remote_worker__']\n"
                             "asyncio.ensure_future(_h.mgr.open('kernel-push').send('hello', {'x': 1}))")
        assert await asyncio.wait_for(got, timeout=15) == {"x": 1}
    finally:
        await _close(km, link)


def test_rk6_close_of_a_replaced_comm_keeps_the_new_one_connected():
    t = kt.KernelCommTransport("x")
    events = []
    t.on_frontend = events.append

    class C:
        def on_msg(self, cb):
            pass

        def on_close(self, cb):
            self.close_cb = cb

    old, new = C(), C()
    t._on_comm_open(old, {})
    t._on_comm_open(new, {})
    old.close_cb({})
    assert t.is_connected()
    new.close_cb({})
    assert not t.is_connected()
    assert events == ["ready", "ready", "lost"]


# ---------------------------------------------------------------- RK-2 ----
@pytest.mark.asyncio
async def test_rk2_a_long_call_holds_up_neither_other_contexts_nor_control_calls():
    km, link = await _kernel_link("test-stability-rk2")
    try:
        a = await link.create_context()
        b = await link.create_context()
        assert a.comm_id and b.comm_id and a.comm_id != b.comm_id
        slow = asyncio.ensure_future(a.dispatch_fast("slow_echo", {"duration": 6}, timeout=30))
        await asyncio.sleep(1.0)
        t0 = time.monotonic()
        assert (await b.dispatch_fast("ping", {}, timeout=30))["pong"]
        assert len(await link.list_contexts(timeout=30)) == 2
        assert (await link.supervisor_info(timeout=30))["pid"]
        took = time.monotonic() - t0
        assert took < 3, f"held up {took:.1f} s behind the long call"
        assert not slow.done()
        assert (await slow)["slept"] == 6
    finally:
        await _close(km, link)


@pytest.mark.asyncio
async def test_rk2_a_context_without_a_comm_of_its_own_still_works():
    """What a P_local from before RK-2 does (and a new one with a supervisor
    from before RK-2): every call on the control comm."""
    km, link = await _kernel_link("test-stability-rk2-compat")
    try:
        ctx = await link.create_context()
        old_style = ExecutionContext(link, ctx.context_id, pid=ctx.pid)
        assert old_style._comm is link._comm
        assert (await old_style.dispatch_fast("ping", {}))["pong"]
        await ctx.shutdown()
        assert ctx.comm_id not in link.mgr._comms
        assert await link.list_contexts() == []
    finally:
        await _close(km, link)


# ---------------------------------------------------------------- RK-8 ----
@pytest.mark.asyncio
async def test_rk8_a_callback_waiting_on_a_later_message_does_not_stall_the_loop():
    """Awaited inline, the first callback could never see the second
    message: the loop would not read it until the first returned."""
    second = asyncio.Event()
    order = []

    async def cb(m):
        if m["request_id"] == "r1":
            await asyncio.wait_for(second.wait(), timeout=5)
            order.append("r1")
        else:
            second.set()
            order.append("r2")

    frames = [_frame({"comm_id": "w", "message_id": "x", "request_id": rid,
                      "direction": "mirror", "message": {}}) for rid in ("r1", "r2")]
    t = _fake_worker_transport(_reader(*frames))
    t.set_message_callback(cb)
    await asyncio.wait_for(t.run(), timeout=10)
    assert order == ["r2", "r1"]

    # The worker's own leg too.
    second.clear()
    order.clear()
    w = WorkerCommTransport("w")
    w._reader = _reader(*frames)
    w._connected = True
    w.set_message_callback(cb)
    await asyncio.wait_for(w.run(), timeout=10)
    assert order == ["r2", "r1"]
