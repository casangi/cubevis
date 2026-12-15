########################################################################
# Python Transport Implementations
#
# Complete implementations of Colab Comms and Jupyter Comms transports
# for use with CommMgr.
########################################################################

from collections import OrderedDict
import os
import asyncio
import threading
import time
import logging
import importlib
from enum import Enum
from functools import wraps
from abc import ABC, abstractmethod
from bokeh.models import Div, CustomJS
from typing import Optional, Callable, Dict, Any
from websockets.exceptions import ConnectionClosedError, ConnectionClosedOK

logger = logging.getLogger(__name__)

__all__ = [
    'TransportBase',
    'WebSocketTransport',
    'CommsTransport',
]


def _dbg_write(msg: str) -> None:
    """Diagnostic helper. To enable, replace pass with a file write to ~/debug.txt."""
    pass

# ============================================================================
# Helper: resolve the correct Comm class for the current environment
# ============================================================================
def _get_comm_class():
    """
    Return an appropriate Comm constructor for the running kernel environment.

    Resolution order (newest / most standards-compliant first):
      1. `comm.create_comm`  — standalone `comm` package (ipykernel ≥ 6.15,
                               JupyterLab 4.x, recommended going forward).
      2. `ipykernel.comm.Comm` — bundled comm in older ipykernel (< 6.15,
                                  JupyterLab 3.x, Classic Notebook 6.x).
      3. `ipywidgets` shim — last-resort fallback for very old environments.

    Returns a callable ``factory(target_name, data)`` that creates and opens
    a new Comm, matching the interface used below.
    """
    # Option 1: standalone comm package (preferred, JupyterLab 4 / ipykernel ≥ 6.15)
    try:
        from comm import create_comm  # noqa: F401
        logger.debug("Using comm.create_comm (standalone comm package)")
        return ("create_comm", create_comm)
    except ImportError:
        pass

    # Option 2: ipykernel bundled Comm (JupyterLab 3 / Classic Notebook 6)
    try:
        from ipykernel.comm import Comm  # noqa: F401
        logger.debug("Using ipykernel.comm.Comm")
        return ("Comm", Comm)
    except ImportError:
        pass

    # Option 3: ipywidgets shim (very old environments)
    try:
        from ipywidgets.widgets.widget_comm import Comm  # noqa: F401
        logger.debug("Using ipywidgets.widgets.widget_comm.Comm (fallback)")
        return ("Comm", Comm)
    except ImportError:
        pass

    raise RuntimeError(
        "Could not find a Comm implementation. "
        "Install 'comm' (pip install comm) or 'ipykernel'."
    )

# ============================================================================
# Transport Base Class
# ============================================================================
class TransportNotConnectedError(RuntimeError):
    """Raised by send_message() when the transport already knows it has
    no live connection to send over (self._connected is False) -- a
    distinct, deliberate signal from the underlying websockets
    library's own ConnectionClosedError/ConnectionClosedOK (which fire
    when a send is actively attempted against a socket that fails or
    was already closing). CommMgr._handle_request treats the two the
    same way -- "the peer is gone, not a handler bug, don't report it
    as one" -- but needs a single, precise type to catch rather than
    matching on this exception's message text (which differs between
    WebSocketTransport's "WebSocket not connected" and CommsTransport's
    "CommsTransport: not connected") or catching bare RuntimeError,
    which would also swallow genuinely unrelated bugs.
    """
    pass


# WebSocket close code for a page that belongs to a different session (its
# comm_mgr_id or backend_id is not this one's): REFUSED_CLOSE_CODE in
# cubevisjs/src/bokeh/transport/low_level_transport.ts.  Such a page stops
# reconnecting.  4001 is SUPERSEDED_CLOSE_CODE (_comm_mgr.py).
REFUSED_CLOSE_CODE = 4002
# The session ended (2026-12-04): Python sends `__ended__` and closes with
# this code, so a tab left open stops reconnecting and says so
# (comm_mgr.ts onEnded).  ENDED_CLOSE_CODE in low_level_transport.ts.
ENDED_CLOSE_CODE = 4003


class HandshakeRefused(Exception):
    """A page's ``initialize`` names a different session (comm_mgr_id or
    backend_id).  Raised by WebSocketTransport.connect() after it has told
    the page and closed with REFUSED_CLOSE_CODE (transport review WS-2)."""
    pass


class TransportBase(ABC):
    """Abstract base class for communication transports."""

    def __init__(self, comm_mgr_id: str, abort: Optional[Callable] = None):
        self._comm_mgr_id = comm_mgr_id
        self.abort = abort

    @abstractmethod
    async def connect(self) -> None:
        """Connect and initialize the transport."""
        pass

    @abstractmethod
    async def send_message(self, message: Dict[str, Any]) -> None:
        """Send a message through this transport."""
        pass

    @abstractmethod
    def set_message_callback(self, callback: Callable[[Dict[str, Any]], None]):
        """Set callback for incoming messages (used by all transports)."""
        pass

    @abstractmethod
    async def run(self) -> None:
        """
        Run the transport event loop.

        For WebSocket: iterates over incoming messages
        For Colab/Jupyter: keeps event loop alive for callbacks

        Blocks until shutdown or connection closes.
        """
        pass

    @abstractmethod
    async def close(self) -> None:
        """Close the transport connection."""
        pass

    @abstractmethod
    def is_connected(self) -> bool:
        """Check if transport is currently connected."""
        pass

# ============================================================================
# WebSocket Transport
# ============================================================================
class WebSocketTransport(TransportBase):
    """WebSocket-based transport for standalone, Jupyter Lab, and classic Notebook.

    This transport handles:
    - Initial handshaking (validate frontend/backend)
    - Event loop (iterating over messages)
    - Connection lifecycle

    Usage (same as Colab/Jupyter):
        transport = WebSocketTransport(comm_mgr_id, websocket)
        transport.set_message_callback(route_message)
        await transport.connect()  # Performs handshake
        await transport.run()      # Runs until connection closes
    """

    def __init__(self, comm_mgr_id: str, websocket, abort: Optional[Callable] = None):
        logger.debug( f'WebSocketTransport.__init__: {comm_mgr_id}' )
        super().__init__(comm_mgr_id, abort)
        self.websocket = websocket
        self._message_callback: Optional[Callable] = None
        self._connected = False
        self._initialized = False
        self._should_run = False
        self._closed = False
        # Holds a strong reference to every in-flight fire-and-forget
        # message-processing task (see run()'s dispatch below), purely
        # so asyncio never garbage-collects one while it's still
        # pending -- a bare asyncio.create_task() result with no other
        # referent is eligible for GC, which would silently cancel it
        # mid-flight. Entries remove themselves via add_done_callback.
        self._pending_message_tasks: set = set()

        ### How the connection ended, set by run( ):
        ###   True  -- a close frame was exchanged. The browser said goodbye:
        ###            the tab was closed, reloaded, or navigated away.
        ###   False -- no close frame (RFC 6455 code 1006). The peer vanished:
        ###            the laptop suspended, or the network dropped.
        ###   None  -- still running, or the connection never got that far.
        ### The distinction matters because the two cases want very different
        ### reconnection policies. See CommMgr._reset_for_reconnect( ).
        self._close_was_clean: Optional[bool] = None
        self._close_code: Optional[int] = None

        ### Set when the frontend sends '__goodbye__' from its pagehide
        ### handler. This is a deliberate-departure signal that does not
        ### depend on the close frame arriving intact.  Cleared again by any
        ### later frame from the page (transport review WS-4): a page that
        ### is still talking did not leave.  Bundles before 2026-11-23 also
        ### send it from beforeunload, which another handler can cancel
        ### ("Leave site?" -> Stay); without the clearing, a later abrupt
        ### drop (sleep, network) was taken as a deliberate close and the
        ### session ended after the 3 s grace instead of waiting.
        self._goodbye_received = False
        ### Frames received from the page, of any kind (pings included).  The
        ### CommMgr's re-ask uses it to tell a lost request from a page that is
        ### merely slow or gone: a request is only given up on once the page
        ### has shown it is alive (REASK_LIVENESS_TICKS in _comm_mgr.py).
        ### Transports without it are never re-asked on.
        self.liveness = 0

        ### The page on the other end, from its `initialize` message: a
        ### random id per page load (cubevisjs find.object_id).  CommMgr
        ### compares it with the live transport's to tell another tab (or
        ### a reload) taking over from the same page reconnecting.
        self.frontend_id: Optional[str] = None
        ### True when the page is taking the session back on purpose (its
        ### "Use this tab" button), rather than reconnecting on its own.
        self.claim: bool = False

    def close_was_clean(self) -> Optional[bool]:
        """
        Whether the peer closed with a proper WebSocket close frame.

        None until the connection has actually ended. See ``_close_was_clean``
        for what the values mean.
        """
        return self._close_was_clean

    def close_code(self) -> Optional[int]:
        """RFC 6455 close code, or None if the connection has not ended."""
        return self._close_code

    def _record_close(self) -> None:
        """Capture the close code and classify the shutdown as clean or not."""
        code = getattr(self.websocket, 'close_code', None)
        self._close_code = code

        ### 1006 (abnormal closure) is what the websockets library reports when
        ### no close frame was received -- exactly the suspended-laptop case.
        ### Anything else means the peer sent a close frame, most commonly 1001
        ### "going away" for a tab close or reload, or 1000 for an explicit
        ### close( ). A None code means we never learned; treat that as unclean
        ### so the connection gets the benefit of the doubt and is waited for.
        ### An explicit goodbye is authoritative: the frontend told us it was
        ### leaving on purpose, so a lost or mangled close frame cannot cause
        ### a deliberate departure to be misread as a dropped connection.
        self._close_was_clean = (
            self._goodbye_received or (code is not None and code != 1006)
        )

        logger.debug(
            f"WebSocket close classified as "
            f"{'clean' if self._close_was_clean else 'abrupt'} "
            f"(code={code}, goodbye={self._goodbye_received}) "
            f"for {self._comm_mgr_id}"
        )

    def set_message_callback(self, callback: Callable[[Dict[str, Any]], None]):
        """Set callback for incoming messages."""
        self._message_callback = callback

    async def connect(self) -> None:
        """
        Perform WebSocket handshake.

        Waits for initialization message from frontend and validates it.
        Sends acknowledgment back.
        """
        from ...utils import deserialize, serialize

        try:
            logger.debug( "WebSocket waiting for initialization (comm_mgr_id=%s)", self._comm_mgr_id )

            # Wait for initialization message
            init_message = await self.websocket.recv()
            msg = deserialize(init_message)

            if msg.get('id') == 'initialize' and msg.get('direction') == 'j2p':
                frontend_id = msg.get('frontend_id')
                self.frontend_id = frontend_id
                self.claim = bool(msg.get('claim'))
                backend_id = msg.get('backend_id')
                received_comm_mgr_id = msg.get('comm_mgr_id')

                logger.debug(
                    f"WebSocket initialization received: "
                    f"frontend={frontend_id}, backend={backend_id}, "
                    f"comm_mgr={received_comm_mgr_id}"
                )

                # Validate against BokehAppContext
                from .. import BokehInit
                app = BokehInit.get_app_context()

                warnings = []

                ### A page for another session is refused, not warned about
                ### (transport review WS-2, the part debug-0003 left).  The
                ### realistic case: a tab left open from an earlier run wakes
                ### and reconnects to a port a newer process has since been
                ### given.  Accepted, it would take this session from its own
                ### page (the newest page wins) and replay its requests here.
                ### Each server serves one CommMgr, so the page's
                ### comm_mgr_id must be ours.  backend_id is only checked
                ### when the page sends one; pages send null today, since
                ### find.context() does not reach the app context from the
                ### CommMgr (see cm.ts pageId).  A missing value is accepted:
                ### older pages, and a check that cannot be made.
                mismatch = None
                if received_comm_mgr_id and received_comm_mgr_id != self._comm_mgr_id:
                    mismatch = (f"comm_mgr_id {received_comm_mgr_id} "
                                f"(this session: {self._comm_mgr_id})")
                elif app and backend_id and backend_id != app.backend_id:
                    mismatch = f"backend_id {backend_id} (this session: {app.backend_id})"
                if mismatch is not None:
                    await self._refuse(f"page belongs to another session: {mismatch}")

                if app:
                    # The newest page takes the session (transport review
                    # WS-2): CommMgr tells the earlier one it was superseded
                    # once this handshake succeeds, so a second tab is not a
                    # warning any more, and the app's frontend_id follows
                    # the page that has the session.
                    if frontend_id:
                        if app.frontend_id and app.frontend_id != frontend_id:
                            logger.debug(
                                f"New page for this session: {frontend_id} "
                                f"(was {app.frontend_id})"
                            )
                        app.frontend_id = frontend_id

                # Send acknowledgment
                await self.websocket.send(serialize({
                    'type': 'initialized',
                    'backend_id': app.backend_id if app else self._comm_mgr_id,
                    'comm_mgr_id': self._comm_mgr_id,
                    'message': 'WebSocket connection established',
                    'warnings': warnings
                }))

                self._connected = True
                self._initialized = True
                logger.debug(f"WebSocket initialized for comm_mgr_id={self._comm_mgr_id}")

            else:
                raise RuntimeError(
                    f"First message was not initialization: {msg.get('id')}"
                )

        except Exception as e:
            # A failed handshake is this connection attempt's failure, not
            # the application's: the caller (CommMgr.process_messages)
            # decides, and keeps the session (transport review WS-1).  So
            # no self.abort() here, which reports a fatal error.
            logger.debug(f"WebSocket initialization failed: {type(e).__name__}: {e}")
            raise

    async def _refuse(self, reason: str) -> None:
        """Tell the page it belongs to another session, close with
        REFUSED_CLOSE_CODE and raise HandshakeRefused.  The notice goes
        first, as a message, for the same reason as supersede(): either one
        is enough for the page to stop reconnecting, and a close code alone
        can be lost.  Pages before 2026-11-23 ignore both and retry with
        their usual backoff."""
        from ...utils import serialize
        logger.info(f"WebSocket handshake refused: {reason}")
        try:
            await self.websocket.send(serialize({'type': '__refused__', 'reason': reason}))
        except Exception as e:                           # noqa: BLE001
            logger.debug(f"Could not send __refused__: {e}")
        try:
            await self.websocket.close(code=REFUSED_CLOSE_CODE, reason="page belongs to another session")
        except Exception as e:                           # noqa: BLE001
            logger.debug(f"Error closing refused WebSocket: {e}")
        self._closed = True
        raise HandshakeRefused(reason)

    async def send_message(self, message: Dict[str, Any]) -> None:
        """Send a message through the WebSocket."""
        if not self._connected:
            raise TransportNotConnectedError("WebSocket not connected")

        from ...utils import serialize
        await self.websocket.send(serialize(message))

    async def run(self) -> None:
        """
        Run the WebSocket event loop.

        Listens for messages until connection closes.
        ConnectionClosedError can happen when laptop sleeps and is NOT re-raised.
        """
        if not self._initialized:
            raise RuntimeError("Must call connect() before run()")

        if not self._message_callback:
            raise RuntimeError("Must call set_message_callback() before run()")

        from ...utils import deserialize, serialize
        self._should_run = True
        logger.debug(f"WebSocket event loop starting for {self._comm_mgr_id}")

        try:
            # Iterate over incoming messages
            async for message in self.websocket:
                if not self._should_run:
                    break
                try:
                    msg = deserialize(message)
                    self.liveness += 1

                    ### The frontend is being torn down (tab closed, reloaded,
                    ### or navigated away). Record it and keep going -- the
                    ### close frame follows immediately after.
                    if isinstance(msg, dict) and msg.get('type') == '__goodbye__':
                        logger.debug(
                            f"Frontend sent goodbye for {self._comm_mgr_id}"
                        )
                        self._goodbye_received = True
                        continue

                    ### Anything after a goodbye means the page stayed (its
                    ### beforeunload was cancelled); the goodbye no longer
                    ### holds (WS-4).  Nothing follows a real departure's
                    ### goodbye: the page sends it last, synchronously.
                    if self._goodbye_received:
                        logger.debug(
                            f"Frontend still active after goodbye for "
                            f"{self._comm_mgr_id}; departure cancelled"
                        )
                        self._goodbye_received = False

                    ### Transport-level keepalive.
                    ###
                    ### Browsers cannot send WebSocket control frames from
                    ### JavaScript, so the frontend cannot use protocol-level
                    ### ping/pong to notice that a socket went half-open while
                    ### the laptop was asleep. It sends an application-level
                    ### '__ping__' instead. Answer it here and never surface it
                    ### to the application callback.
                    if isinstance(msg, dict) and msg.get('type') == '__ping__':
                        await self.websocket.send(serialize({
                            'type': '__pong__',
                            'seq': msg.get('seq'),
                        }))
                        continue

                    ### Dispatch fire-and-forget rather than `await`ing
                    ### inline (was: `await self._message_callback(msg)`).
                    ###
                    ### Awaiting here made this message's full processing
                    ### (handler call through reply send, however long
                    ### that takes) a prerequisite for this loop even
                    ### looking at the NEXT incoming frame -- including a
                    ### `__ping__` above, which needs the `async for` to
                    ### reach its next iteration to be seen at all. A slow
                    ### handler (a real backend render, say) starves this
                    ### connection's own liveness check for its entire
                    ### duration, indistinguishable from a truly dead
                    ### socket to the client's heartbeat watchdog (see
                    ### low_level_transport.ts's declareDead()) -- this
                    ### was the actual mechanism behind a "WebSocket
                    ### declared dead" false positive during a legitimate
                    ### slow-but-alive render.
                    ###
                    ### create_task() lets this loop advance immediately
                    ### regardless of how long the dispatched processing
                    ### takes. By itself this only helps once a handler
                    ### that needs it is ALSO made async and internally
                    ### does `await asyncio.to_thread(...)` for its actual
                    ### work -- a fully-synchronous handler still
                    ### occupies the one event loop for its whole
                    ### duration the moment its task actually runs; this
                    ### change alone doesn't fix that. See
                    ### CommMgr._handle_request's per-comm Lock (comm_id
                    ### => asyncio.Lock, CommMgr.open()'s `lock`
                    ### parameter) for what keeps concurrent dispatch
                    ### correct once handlers do start yielding here --
                    ### without it, two different comms' handlers newly
                    ### able to interleave could race on whatever Python
                    ### object they both happen to touch.
                    ###
                    ### add_done_callback mirrors this codebase's own
                    ### existing pattern for a fire-and-forget task
                    ### (Task._run_coroutine_sync's Jupyter branch,
                    ### cubevis/exe/_task.py) -- an unawaited task's
                    ### exception is otherwise only ever reported (if at
                    ### all) at GC time, silently dropping exactly the
                    ### errors this method's own try/except used to catch
                    ### when this call was awaited inline.
                    task = asyncio.create_task(self._message_callback(msg))
                    self._pending_message_tasks.add(task)

                    ### Only the routing fields: the message itself can be
                    ### megabytes (an image reply), WS-5.
                    _what = (
                        f"{msg.get('comm_id')}.{msg.get('message_id')} "
                        f"(request_id={msg.get('request_id')})"
                        if isinstance(msg, dict) else type(msg).__name__
                    )

                    def _on_message_task_done(t, _what=_what):
                        self._pending_message_tasks.discard(t)
                        if t.cancelled():
                            return
                        exc = t.exception()
                        if exc is not None:
                            logger.error(f"Error processing message {_what}: {exc}")

                    task.add_done_callback(_on_message_task_done)
                except (ConnectionClosedError, ConnectionClosedOK):
                    # Re-raise rather than falling into the generic
                    # `except Exception` below (2026-09 fix): this inner,
                    # per-message try/except sits BETWEEN a connection-
                    # closed exception and the outer one that already
                    # exists specifically to handle it correctly (see
                    # this method's own docstring and its
                    # "except (ConnectionClosedError, ConnectionClosedOK)"
                    # clause further down -- "Normal close - don't treat
                    # as error"). Without this, the exception never
                    # reached that outer handler at all: it was caught
                    # HERE first (a bare Exception subclass check doesn't
                    # distinguish them), logged at ERROR as if it were a
                    # real bug, and the loop kept running -- repeating
                    # for every frame still in flight around the closing
                    # handshake, which is exactly the "received 4000
                    # (private use) stale connection" spam reported
                    # during laptop sleep/wake. The connection closing
                    # (deliberately, from the client's own heartbeat
                    # watchdog -- see low_level_transport.ts's
                    # declareDead(), which closes with that code/reason)
                    # is not a per-message processing error; it ends the
                    # whole loop, which is exactly what re-raising here
                    # (instead of "continue processing other messages")
                    # lets the outer handler do.
                    raise
                except Exception as e:
                    logger.error(f"Error processing message: {e}")
                    # Continue processing other messages

            logger.debug(f"WebSocket closed normally for {self._comm_mgr_id}")
            self._record_close()

        except (ConnectionClosedError, ConnectionClosedOK) as e:
            # Normal close - don't treat as error
            logger.debug(f"WebSocket connection closed: {e}")
            self._record_close()
            # Don't re-raise - this is expected when laptop sleeps

        except Exception as e:
            logger.error(f"WebSocket event loop error: {e}")
            if self.abort:
                self.abort(e)
            raise  # Re-raise unexpected errors

        finally:
            self._connected = False
            self._initialized = False
            self._should_run = False

    async def close(self) -> None:
        """Close the WebSocket connection."""
        if self._closed:
            return

        self._should_run = False
        if self.websocket and self._connected:
            try:
                await self.websocket.close()
                logger.debug(f"Closed WebSocket for {self._comm_mgr_id}")
            except Exception as e:
                logger.error(f"Error closing WebSocket: {e}")
            finally:
                self._connected = False
                self._initialized = False
        self._closed = True

    async def end_session(self, reason: str = "") -> None:
        """Tell the page the session has ended, then close with
        ENDED_CLOSE_CODE: it stops reconnecting and says so instead of
        retrying for ever (2026-12-04).  The notice goes first, as a
        message, for the same reason as supersede(): a close code alone can
        be lost.  Pages before 2026-12-04 ignore both and retry."""
        from ...utils import serialize
        if self._closed:
            return
        self._should_run = False
        if self.websocket and self._connected:
            try:
                await self.websocket.send(serialize({'type': '__ended__', 'reason': reason}))
            except Exception as e:                       # noqa: BLE001
                logger.debug(f"Could not send __ended__: {e}")
            try:
                await self.websocket.close(code=ENDED_CLOSE_CODE, reason="session ended")
            except Exception as e:                       # noqa: BLE001
                logger.debug(f"Error closing ended WebSocket: {e}")
            finally:
                self._connected = False
                self._initialized = False
        self._closed = True

    async def supersede(self, code: int) -> None:
        """Tell the page another page has taken the session, then close
        with *code*.  The notice goes first, as a message: a close code
        alone can be lost (a 1006 instead), and either one is enough for
        the page to stop reconnecting."""
        from ...utils import serialize
        if self._closed:
            return
        self._should_run = False
        if self.websocket and self._connected:
            try:
                await self.websocket.send(serialize({'type': '__superseded__'}))
            except Exception as e:                       # noqa: BLE001
                logger.debug(f"Could not send __superseded__: {e}")
            try:
                await self.websocket.close(code=code, reason="session opened in another tab")
            except Exception as e:                       # noqa: BLE001
                logger.debug(f"Error closing superseded WebSocket: {e}")
            finally:
                self._connected = False
                self._initialized = False
        self._closed = True

    def is_connected(self) -> bool:
        """Check if WebSocket is connected and initialized."""
        return self._connected and self._initialized

# ============================================================================
# Jupyter and Colab Comms Transport
# ============================================================================
class CommsTransport(TransportBase):
    """
    anywidget-based transport for JupyterLab 4 and Google Colab.

    Message flow
    ------------

    JS → Python:
                    JS calls channel.send(data) on the Colab comm object.
                    The bridge ESM relays it via bc_tx BroadcastChannel to
                    the kernel, which routes the comm_msg to Python _recv().
                    _recv() invokes the user callback on the main kernel thread.

    Python → JS (JupyterLab):
                    Python calls self._comm.send(msg).
                    The kernel delivers it directly to the JS rawComm.onMsg
                    handler registered by the application after connect().

    Python → JS (Colab):
                    Python calls google.colab.output.eval_js() to post
                    init/chunk/done messages to a session-specific
                    BroadcastChannel named 'cubevis_chunk_<comm_mgr_id>'.
                    All messages use this path regardless of size — small
                    messages produce a single chunk (total=1) while large
                    messages are split into multiple chunks of up to
                    colab_chunk_size bytes each (default 500KB).
                    Because BroadcastChannel is same-origin and cross-iframe,
                    delivery is independent of which iframe eval_js targets —
                    the _parents routing race that affects eval_js does not
                    affect BroadcastChannel delivery. The bridge ESM listens
                    on this channel, assembles chunks by index regardless of
                    arrival order, and once all chunks and the done signal
                    have arrived posts the complete message to a second
                    BroadcastChannel ('cubevis_rx_<comm_mgr_id>') which the
                    Bokeh app iframe receives via bc_rx.onmessage.

    Notebook usage
    --------------
        transport = CommsTransport(comm_mgr_id="my_pipe")
        transport.set_message_callback(handler)
        # The bridge widget is displayed automatically during __init__.
        # If CUBEVIS_DEBUG is set it shows connection status; otherwise it
        # is a zero-height invisible element with no visual footprint.
    """

    def __init__(self, comm_mgr_id: str, abort: Optional[Callable] = None):
        from tornado.ioloop import IOLoop
        logger.debug( f'CommsTransport.__init__: {comm_mgr_id}' )
        super().__init__(comm_mgr_id, abort)
        self._main_ioloop = IOLoop.current()
        self._bridge = None
        # Why display_bridge() failed, if it did.  It runs as a preflight
        # callable, whose exceptions are only logged (as a warning in the cell
        # that built the application), so connect() reports this cause instead
        # of only "display_bridge() must be called before connect()".
        self._bridge_error: Optional[BaseException] = None
        self._bridge_started = False
        self._callback: Optional[Callable] = None
        self._connected = False
        ### Which comm Python -> JS messages go on (JupyterLab; transport review
        ### JC-1, checked in JupyterLab 4.6, 2026-11-24).  Every rendering of
        ### the bridge opens a comm (a reload, a second view of the output), but
        ### only a page whose CommMgr sent `comm_opened` on it has an app behind
        ### it: after a reload the output does not come back (BokehJS is not
        ### loaded when the restored output runs) while the bridge does.  So:
        ###   * _active_comm: the comm whose page last sent comm_opened.  Sends
        ###     go there; with none, is_connected() is False and the CommMgr
        ###     holds messages (instead of losing them on a page with no app);
        ###   * a new comm opening makes the active one unconfirmed (None) --
        ###     the page behind it may be gone -- and its requests in flight are
        ###     queued again (on_frontend('lost')), to go to the next page that
        ###     completes the handshake (on_frontend('ready'));
        ###   * the newest page to complete it gets Python's own requests.
        ###     Older ones keep working for theirs (next point) but no longer
        ###     get Python's; they are not told (no notice): the WebSocket's
        ###     full-window notice would cover all of JupyterLab, the view
        ###     that has the session included (seen 2026-11-24);
        ###   * a reply goes on the comm its request came on (_reply_comm): with
        ###     a second view open, replies to the first view's requests went to
        ###     the newest comm and the first view waited for ever.
        ### Colab has its own delivery (eval_js) and keeps the old behaviour.
        self._active_comm = None
        self._handshaken: list = []               # comms that sent comm_opened, still open
        self._reply_comm: "OrderedDict[str, Any]" = OrderedDict()
        self._callback_tasks: set = set()         # JC-4: keep the tasks alive
        self._comm_manager = None                 # where the target is registered (close)
        # CommMgr's hook: on_frontend('lost' | 'ready'), on the kernel's loop.
        self.on_frontend: Optional[Callable[[str], None]] = None
        self._run_event: Optional[asyncio.Event] = None
        self._run_loop = None
        self._closed = False
        self._debug = "CUBEVIS_DEBUG" in os.environ
        # _conn_event is set once Comm connection is established
        # This may be set and read in different threads/event loops
        # so asyncio.Event( ) will not work.
        self._conn_event = threading.Event()
        self._last_parent_header: dict = {}  # parent header of last received comm_msg
        self._colab_pending_replies: list = []  # FIFO queue of pending Colab replies

        # Threshold in bytes above which numpy arrays are sent as binary.
        # Set to a small value (e.g. 1024) to test chunking with small images.
        self.colab_binary_threshold: int = 65536  # 64KB (unused - kept for compat)
        # Max bytes per eval_js chunk. Lower for testing, raise if needed. This
        # defaults to 500KB but it is set low when debugging is enabled to ensure
        # that chunking is tested.
        self.colab_chunk_size: int = 5000 if "CUBEVIS_DEBUG" in os.environ else 500_000
        self._colab_inflight: int = 0  # count of requests received but not yet replied
        self._colab_bridge_parents: dict = {}  # parent header of the bridge cell
        # In Colab: display the bridge immediately from __init__.
        # CommsTransport is constructed during a cell's execution (the setup
        # cell), so that cell's output context is open. The bridge must render
        # in its OWN cell iframe — separate from the Bokeh app cell — because
        # BroadcastChannel does not deliver to the posting context itself.
        # If the bridge and CommsTransport share an iframe, bc_rx.postMessage()
        # in the bridge ESM never reaches CommsTransport's bc_rx.onmessage.
        #
        # In JupyterLab: use the preflight mechanism so the bridge renders
        # in the Bokeh app cell (single iframe, no BroadcastChannel needed).
        # Use the preflight mechanism for both JupyterLab and Colab.
        # display_bridge() must run in the same cell as ic.show() so that
        # Colab's CDN widget manager routes comm_msg to the bridge model
        # (Colab only routes comm_msg to widgets in the currently-executing
        # cell's output context). This ensures model.on("msg:custom") fires
        # when Python calls self._bridge.send().
        # The window["cubevis_rx_cb_..."] callback then delivers to CommsTransport
        # which shares the same window (same iframe, same cell output).
        from .. import BokehInit
        BokehInit.get_app_context().add_preflight_callable(self.display_bridge)

    # ------------------------------------------------------------------
    # Environment detection
    # ------------------------------------------------------------------
    @staticmethod
    def _is_colab() -> bool:
        try:
            import google.colab  # noqa: F401
            return True
        except ImportError:
            return False

    # ------------------------------------------------------------------
    # Comm-open callback – called by the kernel when JS opens the comm
    # ------------------------------------------------------------------
    def _on_comm_open(self, comm, msg):
        """
        Called by the kernel when JS opens a comm to one of our registered targets.

        We register two targets in Colab:
          target_id        — JS->Python channel (one per opener, _recv wired on each)
          target_id+"_reply" — Python->JS channel (one per app iframe, stored for sends)

        On JupyterLab only one target is registered (target_id) and it handles both
        directions via the single kernel comm.
        """
        logger.debug(f"CommsTransport._on_comm_open: comm opened for {self._comm_mgr_id}")

        # JS->Python channel: wire _recv and track
        if not hasattr(self, '_comm_objs'):
            self._comm_objs = []
        self._comm_objs.append(comm)
        self._comm = comm

        if not self._is_colab() and self._active_comm is not None:
            # A new page or view: the active one may be gone (JC-1).
            logger.debug(f"CommsTransport: a new comm opened for {self._comm_mgr_id}; "
                         "waiting for a page to complete the handshake")
            self._active_comm = None
            self._notify_frontend('lost')

        def _on_close(msg=None, comm=comm):
            self._comm_closed(comm)

        try:
            comm.on_close(_on_close)
        except Exception:                                # noqa: BLE001
            logger.debug("CommsTransport: could not register on_close", exc_info=True)

        def _invoke_callback(msg):
            if self._callback:
                # the comm.on_msg callback mechanism is synchronous by design. It expects
                # a standard function and does not await the result
                def _start(msg=msg):
                    task = asyncio.ensure_future(self._callback(msg))
                    # Keep a reference until done (JC-4): the loop holds
                    # only a weak one, so an unreferenced task can be
                    # collected mid-flight.
                    self._callback_tasks.add(task)
                    task.add_done_callback(self._callback_tasks.discard)
                self._main_ioloop.add_callback(_start)
            else:
                logger.error(f"_recv: no callback is available")

        def _recv(msg):
            from ...utils import LazySummarize
            import traceback
            from pathlib import Path

            if getattr(self, '_closed', False):
                return

            #logger.debug( "CommsTransport._recv: %s", LazySummarize(msg) )
            # Capture parent header only for non-poll messages.
            # Poll messages use the bridge iframe context (captured by Colab kernel automatically).
            _data_peek = msg.get("content", {}).get("data", {})
            _is_poll_msg = isinstance(_data_peek, dict) and _data_peek.get("type") == "cubevis_poll"
            if not _is_poll_msg:
                self._last_parent_header = msg.get("parent_header", {})
                if not self._last_parent_header:
                    try:
                        from ._environment import get_ipython_kernel_shell
                        _shell = get_ipython_kernel_shell()
                        if _shell is not None:
                            k = _shell.kernel
                            if hasattr(k, '_parent_header'):
                                self._last_parent_header = k._parent_header
                                if hasattr(k, '_parent_ident'):
                                    self._last_parent_ident = k._parent_ident
                    except Exception:
                        #logger.exception( "CommsTransport._recv error encountered" )
                        pass

            data = msg.get("content", {}).get("data", {})

            # Handle poll from widget bridge.
            # Delivery is scheduled on the IOLoop so _recv returns immediately,
            # keeping the kernel free to process incoming messages.
            if _is_poll_msg:
                _pending = getattr(self, "_colab_pending_replies", [])
                if _pending:
                    import pathlib as _plib
                    import threading as _thr
                    import json as _pj
                    _snapshot = _pending.pop(0)  # take first reply, leave rest queued
                    _mgr_id = self._comm_mgr_id

                    def _deliver_in_thread(_snap=_snapshot, _mid=_mgr_id, _self=self):
                        """Deliver envelope via eval_js + BroadcastChannel.

                        Uses a session-specific BroadcastChannel so eval_js iframe
                        routing (_parents) is irrelevant — BroadcastChannel delivers
                        cross-iframe to the bridge ESM listener regardless of which
                        iframe eval_js targets.
                        """
                        if getattr(_self, '_closed', False):
                            return

                        try:
                            from google.colab import output as _co
                            import json as _pj
                            import uuid as _uuid_d

                            # Set _parents to the bridge cell context so eval_js runs
                            # in a valid execution context. The exact iframe doesn't
                            # matter for delivery — BroadcastChannel handles routing —
                            # but without a valid context Colab may drop eval_js calls.
                            _ph_d = getattr(_self, '_colab_bridge_parents', {})
                            try:
                                from ._environment import get_ipython_kernel_shell
                                _shell_d = get_ipython_kernel_shell()
                                _k_d = _shell_d.kernel if _shell_d is not None else None
                                if _k_d is not None and _ph_d and hasattr(_k_d, '_parents'):
                                    _k_d._parents.clear()
                                    _k_d._parents.update(_ph_d)
                            except Exception:
                                pass

                            _del_fn   = f"_cubevis_pollDelivered_{_mid}"
                            _stop_fn  = f"_cubevis_stopPoll_{_mid}"
                            _env_s    = _pj.dumps(_snap)
                            _inflight = getattr(_self, "_colab_inflight", 0)
                            _has_more = bool(getattr(_self, "_colab_pending_replies", [])) or _inflight > 0
                            _tok      = _uuid_d.uuid4().hex[:16]
                            _CHUNK    = getattr(_self, "colab_chunk_size", 500_000)
                            _chunks   = [_env_s[i:i+_CHUNK] for i in range(0, len(_env_s), _CHUNK)]
                            _chunk_bc = _pj.dumps(f"cubevis_chunk_{_mid}")

                            # Signal start of delivery
                            _co.eval_js(
                                #f"console.log('CUBEVIS init tok={_tok} total={len(_chunks)}');"
                                f"(new BroadcastChannel({_chunk_bc})).postMessage({{tok:'{_tok}',type:'init',total:{len(_chunks)}}});",
                                ignore_result=True
                            )

                            # Send each chunk with index for ordered reassembly
                            for _ci, _chunk in enumerate(_chunks):
                                _co.eval_js(
                                    #f"console.log('CUBEVIS chunk tok={_tok} idx={_ci}');"
                                    f"(new BroadcastChannel({_chunk_bc})).postMessage({{tok:'{_tok}',type:'chunk',idx:{_ci},data:{_pj.dumps(_chunk)}}});",
                                    ignore_result=True
                                )

                            # Signal completion — bridge ESM assembles and delivers
                            _co.eval_js(
                                #f"console.log('CUBEVIS done tok={_tok}');"
                                f"(new BroadcastChannel({_chunk_bc})).postMessage({{tok:'{_tok}',type:'done',"
                                f"del_fn:{_pj.dumps(_del_fn)},stop_fn:{_pj.dumps(_stop_fn) if not _has_more else 'null'}}});",
                                ignore_result=True
                            )
                            #logger.debug("<<poll>> delivered via %s chunk(s) (%s bytes)", len(_chunks), len(_env_s))

                        except Exception:
                            logger.exception("<<poll>> thread eval_js failed")

                    _thr.Thread(target=_deliver_in_thread, daemon=True).start()
                # nothing pending - JS manages idle timeout itself
                return

            # first check if it is a CommsTransport message
            if data.get("type") == "cubevis_message":
                # Poll is started by JS bc_tx.onmessage hook when the request was sent
                self._colab_inflight = getattr(self, "_colab_inflight", 0) + 1
                from ...utils import deserialize
                #logger.debug(f"CommsTransport._recv: expected message {data}, {self._callback}")
                try:
                    raw = data.get("data", "{}")

                    if isinstance( raw, str ):
                        actual_message = deserialize(raw)
                        #logger.debug(f"CommsTransport._recv app message: {actual_message}")
                        if not self._is_colab() and isinstance(actual_message, dict):
                            if actual_message.get('type') == 'comm_opened':
                                self._frontend_ready(comm)
                                return
                            # A request from this page: its reply goes back here.
                            rid = actual_message.get('request_id')
                            if rid and actual_message.get('direction') == 'j2p':
                                self._reply_comm[rid] = comm
                                while len(self._reply_comm) > 1024:
                                    self._reply_comm.popitem(last=False)
                        _invoke_callback(actual_message)
                    else:
                        logger.error(f"_recv: data does not seem to be in a serialized format")

                except Exception as e:
                    logger.warning(f"CommsTransport._recv: deserialize failed: {e}, raw={raw[:200]}")

            else:
                # when testing simple messages are sent directly using
                # the Jupyter/Colab comm object
                #logger.debug( "CommsTransport._recv: %s", LazySummarize(data) )

                # Skip transport-layer control messages — these are handled by
                # the transport itself and must not be forwarded to the
                # application callback.  Without this guard, comm_opened in
                # particular causes Python to send a response whose request_id
                # the JS CommMgr has never registered, producing a flood of
                # "Received response for unknown request" warnings.
                _msg_type = data.get("type", "") if isinstance(data, dict) else ""
                if _msg_type in ("comm_opened", "ping", "heartbeat", "closing"):
                    #logger.debug("CommsTransport._recv: skipping control message type=%s", _msg_type)
                    pass
                else:
                    try:
                        _invoke_callback(data)
                        logger.debug( "CommsTransport._recv: callback successful" )
                    except Exception:
                        logger.exception( "CommsTransport._recv: error invoking callback function" )

        comm.on_msg(_recv)

        # Refresh the bridge iframe parent header every time a comm opens.
        # _on_comm_open fires in the bridge cell's kernel execution context,
        # so kernel._parents here reflects the live bridge iframe — not the
        # stale context captured during display_bridge() in the setup cell.
        # This ensures that on a second (or later) GUI run the eval_js call
        # in _deliver_in_thread targets the correct bridge iframe, not the
        # one from the previous run.
        if self._is_colab():
            try:
                from ._environment import get_ipython_kernel_shell
                _shell_open = get_ipython_kernel_shell()
                if _shell_open is not None:
                    _k_open = _shell_open.kernel
                    if hasattr(_k_open, '_parents') and isinstance(_k_open._parents, dict):
                        self._colab_bridge_parents = dict(_k_open._parents)

                        #from google.colab import output as _co
            except Exception:
                logger.exception("_on_comm_open: failed to refresh _colab_bridge_parents")

        if not self._connected:
            self._connected = True
            self._conn_event.set()
            logger.debug(f"CommsTransport: comm (re)opened for {self._comm_mgr_id}")

    # ------------------------------------------------------------------
    # Phase 1: synchronous – must run inside the cell output context
    # ------------------------------------------------------------------
    def _notify_frontend(self, event: str) -> None:
        """Tell the CommMgr (on_frontend), on the kernel's loop, where its
        handlers run."""
        hook = self.on_frontend
        if hook is not None:
            self._main_ioloop.add_callback(lambda: hook(event))

    def _frontend_ready(self, comm) -> None:
        """A page's CommMgr completed the handshake on *comm* (comm_opened):
        Python's own requests go there from now on."""
        if comm not in getattr(self, '_comm_objs', []):
            return
        if comm not in self._handshaken:
            self._handshaken.append(comm)
        if self._active_comm is not None and self._active_comm is not comm:
            self._notify_frontend('lost')    # what is in flight there is sent again here
        self._active_comm = comm
        logger.debug(f"CommsTransport: a page has the session {self._comm_mgr_id}")
        self._notify_frontend('ready')

    def _comm_closed(self, comm) -> None:
        """The frontend closed *comm* (JC-1)."""
        for lst in (getattr(self, '_comm_objs', []), self._handshaken):
            if comm in lst:
                lst.remove(comm)
        for rid in [r for r, c in self._reply_comm.items() if c is comm]:
            del self._reply_comm[rid]
        if self._active_comm is comm:
            self._active_comm = None
            logger.debug(f"CommsTransport: the active comm closed for {self._comm_mgr_id}")
            self._notify_frontend('lost')

    def display_bridge(self) -> None:
        """Display the bridge (``_display_bridge``), recording why it failed."""
        try:
            self._display_bridge( )
        except BaseException as exc:
            self._bridge_error = exc
            raise

    def _display_bridge(self) -> None:
        """
        Build the anywidget bridge widget, register the comm target, and
        display it in the current cell output.

        Called automatically by __init__ while the cell output context is
        still open.  Should not be called directly.

        When CUBEVIS_DEBUG is set the widget shows a visible connection-status
        indicator.  Otherwise it renders as a zero-height invisible element
        so it has no visual footprint in the notebook.

        In Colab, also enables the custom widget manager automatically.
        """
        if self._bridge_started:
            logger.debug( f"display_bridge: already started for {self._comm_mgr_id}" )
            return

        logger.debug( f"display_bridge: starting for {self._comm_mgr_id}" )

        # prevent restarting a particular Jupyter/Colab comm
        self._bridge_started = True

        # Colab: enable CDN widget manager before any widget is displayed
        if self._is_colab():
            try:
                from google.colab import output as _colab_out
                _colab_out.enable_custom_widget_manager()
                #logger.debug("CommsTransport: Colab custom widget manager enabled")
            except Exception as e:
                logger.warning(f"CommsTransport: could not enable Colab widget manager: {e}")

        try:
            import anywidget
            import traitlets
            from IPython.display import display
        except ImportError:
            raise ImportError(
                "The 'anywidget' package is required for display in Jupyter notebooks. "
                "Install with: pip install anywidget (or: pip install 'cubevis[notebook]')"
            )

        is_debug_js = "true" if self._debug else "false"

        # ESM message flow:
        #
        #   JS -> Python
        #     comm.send(data) → kernel comm_msg → Python comm.on_msg(_recv)
        #     This is the standard kernel comm path and it works reliably when
        #     the comm is created from within the widget's own render() context.
        #     The %%javascript verification cell accesses window["cubevis_"+id]
        #     which is set in the same widget iframe, so the comm_id is consistent.
        #
        #   Python -> JS
        #     self._comm.send(msg) → kernel comm_msg → JS rawComm.onMsg(m)
        #     rawComm.onMsg is null by default; set it after connect() to receive.
        #
        #   Colab path:
        #     google.colab.kernel.comms.open(targetId) instead of createComm().
        #     For Colab JS->Python, comm.send() routes through model.send() because
        #     Colab's comm object doesn't have a direct kernel ZMQ back-channel.
        #     For Colab Python->JS, self._comm may be None; send_message() falls
        #     back to self._bridge.send() which delivers via the anywidget channel.


        if self._is_colab():
            try:
                from ._environment import get_ipython_kernel_shell
                _shell_br = get_ipython_kernel_shell()
                if _shell_br is not None:
                    _k_br = _shell_br.kernel
                    if hasattr(_k_br, '_parents') and isinstance(_k_br._parents, dict):
                        # Using dict() creates a shallow copy, which is good practice here
                        self._colab_bridge_parents = dict(_k_br._parents)

            except Exception:
                # Automatically captures the stack trace and the error message
                logger.exception("<<display_bridge>> parent capture failed")

        import time as _time
        _esm_ts = str(int(_time.time()))
        esm = "// cubevis-esm:" + _esm_ts + "\n" + r"""
            function render({ model, el }) {
                const isDebug  = """ + is_debug_js + r""";
                const targetId = model.get("target_id");

                if (isDebug) {
                    el.innerHTML = `<div style="padding:5px;background:#dfd;border:1px solid #4caf50">` +
                                   `📡 Bridge JS Loaded (${targetId})</div>`;
                    console.log("CUBEVIS DEBUG: Bridge JS Starting, target =", targetId);
                } else {
                    // Zero-height invisible element — no visual footprint.
                    el.style.cssText = "display:block;height:0;overflow:hidden;margin:0;padding:0";
                }

                // claim(): the comm for one page CommMgr.  The first claim
                // takes this render's comm; later ones get a comm of their own
                // (newComm), so two copies of the GUI rendered from one bridge
                // render (the cell output and an Output View restored together,
                // 2026-12-03) do not share one comm, where comm.onMsg holds
                // only the last copy's handler and the other got no replies.
                // `comm` stays for bundles that do not claim (they share it).
                function attachComm(comm, newComm) {

                    let claimed = false;
                    window["cubevis_" + targetId] = {
                        comm, dbg_el: isDebug ? el : null,
                        claim: () => {
                            if (!claimed) { claimed = true; return comm; }
                            return newComm ? newComm() : comm;
                        }
                    };

                    if (isDebug) {
                        el.innerHTML = `<div style="padding:5px;background:#ccf;border:1px solid #2196f3">` +
                                       `✅ Bridge Connected (${targetId})</div>`;
                        console.log("CUBEVIS DEBUG: Comm stored for", targetId, window);
                    }
                }

                // The kernel going away (2026-12-06): a restart, a shutdown, a
                // death.  JupyterLab drops a kernel's comms on the page as soon
                // as a restart begins, so nothing Python sends then arrives
                // (checked: not from atexit, not from do_shutdown), and the GUI
                // stayed enabled, looking live.  The kernel connection says it
                // here; the page's own script listens for this event, with this
                // bridge's target (its CommMgr's id), and ends the GUI
                // (cubevis.bokeh.state._companion, COMPANION_PAGE_JS).
                function watchKernel(kernel) {
                    let ended = false;
                    const end = (why) => {
                        if (ended) return;
                        ended = true;
                        const slot = window["cubevis_" + targetId];
                        if (slot) slot.ended = why;
                        window.dispatchEvent(new CustomEvent("cubevis-kernel-ended",
                                                             { detail: { target_id: targetId, why } }));
                    };
                    try {
                        if (kernel.statusChanged && kernel.statusChanged.connect)
                            kernel.statusChanged.connect((_k, status) => {
                                // "starting": a new kernel process -- the bridge
                                // exists only once its kernel runs, and a restart
                                // the page did not ask for (another page, the
                                // server's API) shows only this, not "restarting"
                                if (["starting", "restarting", "autorestarting", "terminating", "dead"].includes(status))
                                    end(status);
                            });
                        if (kernel.disposed && kernel.disposed.connect)
                            kernel.disposed.connect(() => end("disposed"));
                    } catch (e) {
                        console.debug("cubevis bridge: kernel status not watched", e);
                    }
                }

                // ── Path 1: JupyterLab 4 / classic Jupyter ────────────────────
                // kernel.createComm() gives a real comm with a stable comm_id.
                // JS->Python via comm.send() routes through the kernel ZMQ channel
                // to Python comm.on_msg(_recv).  This works because the comm was
                // created here in the widget render() context, so the comm_id that
                // CommManager registered in comm_open matches what comm.send() uses.
                function tryJupyterPath() {
                    const kernel = model.widget_manager && model.widget_manager.kernel;
                    if (!kernel || typeof kernel.createComm !== "function") return false;

                    const newComm = () => {
                        const comm = kernel.createComm(targetId);
                        comm.onMsg = null;   // set by app/notebook code to receive Python->JS
                        comm.open({ status: "connected" });
                        return comm;
                    };
                    attachComm(newComm(), newComm);
                    watchKernel(kernel);
                    return true;
                }

                // ── Path 2: Google Colab ──────────────────────────────────────
                // Colab does not expose kernel.createComm().  We use
                // google.colab.kernel.comms.open(targetId) instead.
                //
                // comms.open() triggers _on_comm_open on the Python side, giving
                // Python a comm with on_msg(_recv) wired — exactly like JupyterLab.
                //
                // JS->Python: channel.send(data) goes to Python _recv via
                //   the kernel comm that _on_comm_open registered.
                //
                // Python->JS: Python calls send_message() which broadcasts to all
                //   open comms including this channel; messages arrive in the
                //   channel.messages async iterator and are pumped to onMsg.
                //
                // Cross-iframe access: other Colab cell iframes cannot reach
                //   window["cubevis_"+id] since each cell has its own sandboxed window.
                //   Those cells must call google.colab.kernel.comms.open(targetId)
                //   themselves to get their own channel — _on_comm_open fires again,
                //   _recv is wired to the new comm, and send_message() broadcasts
                //   Python->JS to all open comms including the new one.
                async function tryColabPath() {
                    try {
                        const colabComms = google?.colab?.kernel?.comms;
                        if (!colabComms || typeof colabComms.open !== "function") return false;

                        // The widget bridge iframe is the sole owner of the kernel comm.
                        // Colab's channel.messages does NOT deliver Python's comm.send()
                        // calls (proven by diagnostic testing). Instead we use two
                        // BroadcastChannels as a same-origin cross-iframe bus:
                        //
                        //   bc_tx ("cubevis_tx_<id>"): JS -> Python
                        //     Any iframe posts here; bridge receives and calls channel.send()
                        //
                        //   bc_rx ("cubevis_rx_<id>"): Python -> JS
                        //     Python calls self._bridge.send() → anywidget model →
                        //     model.on("msg:custom") here → bc_rx.postMessage()
                        //     Any iframe listening on bc_rx receives the reply.

                        const channel = await colabComms.open(targetId, {});

                        // TX bus: relay JS->Python from any iframe to the kernel
                        const bc_tx = new BroadcastChannel(`cubevis_tx_${targetId}`);
                        bc_tx.onmessage = (event) => {
                            //if (isDebug) console.log("CUBEVIS DEBUG: bc_tx relay to kernel:", event.data);
                            channel.send(event.data);
                        };

                        // On-demand polling: JS sends a poll only when waiting for a reply.
                        // This avoids flooding the kernel with empty polls.
                        // bc_tx.onmessage (any JS->Python message) triggers a poll sequence.
                        // Python's _recv delivers the reply via eval_js in the bridge iframe
                        // context, then BroadcastChannel delivers to the Bokeh app iframe. ✓
                        let _pollActive = false;
                        let _pollTimer = null;
                        let _consecutiveEmpty = 0;

                        function _startPoll() {
                            _consecutiveEmpty = 0;
                            if (_pollActive) return;
                            _pollActive = true;
                            function _doPoll() {
                                if (!_pollActive) return;
                                channel.send({ type: "cubevis_poll", target_id: targetId });
                                // Backoff: 50ms → 500ms for consecutive empty polls
                                const _interval = Math.min(500, 50 * Math.pow(2, Math.min(_consecutiveEmpty, 3)));
                                _pollTimer = setTimeout(_doPoll, _interval);
                                _consecutiveEmpty++;
                            }
                            _doPoll();
                        }

                        function _stopPoll() {
                            _pollActive = false;
                            if (_pollTimer) { clearTimeout(_pollTimer); _pollTimer = null; }
                        }

                        // Python controls the poll loop via threaded eval_js (non-blocking).
                        // No idle timeout - Python explicitly stops when nothing is pending.
                        window[`_cubevis_startPoll_${targetId}`] = _startPoll;
                        window[`_cubevis_stopPoll_${targetId}`]  = _stopPoll;
                        // After delivery, reset backoff so next reply is fast
                        window[`_cubevis_pollDelivered_${targetId}`] = () => { _consecutiveEmpty = 0; };
                        // Chunk delivery via BroadcastChannel — routing-independent.
                        // Python's eval_js sends init/chunk/done messages on 'cubevis_chunk'.
                        // Because BroadcastChannel works cross-iframe on same origin,
                        // _parents routing of eval_js calls no longer affects delivery.
                        // Per-session chunk channel — named by targetId so multiple
                        // GUI sessions on the same page don't cross-deliver chunks.
                        const _chunkBc = new BroadcastChannel(`cubevis_chunk_${targetId}`);
                        const _chunkBufs = {};
                        _chunkBc.addEventListener('message', (event) => {
                            const {tok, type, data, idx, total, del_fn, stop_fn} = event.data;
                            if (!tok) return;
                            //console.log(`CUBEVIS chunkBc received: type=${type} tok=${tok} idx=${idx} total=${total}`);
                            if (type === 'init') {
                                _chunkBufs[tok] = {chunks: new Array(total), received: 0, total, done: false, del_fn, stop_fn};
                            } else if (type === 'chunk') {
                                const buf = _chunkBufs[tok];
                                if (buf && idx !== undefined) {
                                    buf.chunks[idx] = data;
                                    buf.received++;
                                }
                            } else if (type === 'done') {
                                // done may arrive before all chunks — store metadata and check
                                const buf = _chunkBufs[tok];
                                if (buf) {
                                    buf.done = true;
                                    buf.del_fn = del_fn;
                                    buf.stop_fn = stop_fn;
                                }
                            }
                            // Attempt assembly whenever a message arrives —
                            // proceeds only when done flag is set and all chunks received
                            const buf = _chunkBufs[tok];
                            if (buf && buf.done && buf.received === buf.total) {
                                delete _chunkBufs[tok];
                                try {
                                    const msg = JSON.parse(buf.chunks.join(''));
                                    const cb = window[`cubevis_rx_cb_${targetId}`];
                                    if (typeof cb === 'function') cb(msg);
                                    try {
                                        const bc = new BroadcastChannel(`cubevis_rx_${targetId}`);
                                        bc.postMessage(msg);
                                        bc.close();
                                    } catch(e) {}
                                    if (buf.del_fn && window[buf.del_fn]) window[buf.del_fn]();
                                    if (buf.stop_fn && window[buf.stop_fn]) window[buf.stop_fn]();
                                } catch(e) {
                                    console.error(`CUBEVIS: chunk assembly error tok=${tok}:`, e);
                                }
                            }
                        });

                        // Teardown hook
                        window[`_cubevis_teardown_${targetId}`] = () => {
                            _stopPoll()
                            // Clean up chunk channel and any pending buffers
                            Object.keys(_chunkBufs).forEach(k => delete _chunkBufs[k])
                            _chunkBc.close()
                            bc_tx.close()
                            bc_rx.close()
                            channel.close?.()
                        }

                        // Hook into bc_tx: start polling whenever JS sends a message to Python
                        const _origBcTxOnmessage = bc_tx.onmessage;
                        bc_tx.onmessage = (event) => {
                            _origBcTxOnmessage(event);
                            _startPoll();
                        };

                        // Register stop function for Python to call after delivering reply

                        // RX bus: Python->JS via anywidget model → deliver to listeners.
                        // Two delivery paths:
                        //   1. window["cubevis_rx_cb_"+id](msg) — for same-iframe delivery
                        //      (BroadcastChannel does NOT deliver to sender's own context)
                        //   2. bc_rx.postMessage(msg) — for cross-iframe delivery
                        const bc_rx = new BroadcastChannel(`cubevis_rx_${targetId}`);
                        model.on("msg:custom", (msg) => {
                            // This fires when Python calls self._bridge.send(payload)
                            // If it's a cubevis_reply, extract the envelope and route it.
                            // Otherwise treat msg as the envelope directly (legacy path).
                            const envelope = (msg && msg.type === "cubevis_reply")
                                ? msg.envelope : msg;
                            if (msg && msg.type === "cubevis_binary") {
                                // Binary array delivery: reconstruct typed array from buffer
                                // and store by token for substitution into pending envelopes.
                                try {
                                    const bufs = buffers || [];
                                    if (bufs.length > 0) {
                                        const buf = bufs[0];
                                        let typedArr;
                                        if (msg.dtype === "uint8" || msg.dtype === "bool") {
                                            typedArr = new Uint8Array(buf);
                                        } else if (msg.dtype === "float32") {
                                            typedArr = new Float32Array(buf);
                                        } else if (msg.dtype === "float64") {
                                            typedArr = new Float64Array(buf);
                                        } else if (msg.dtype === "int32") {
                                            typedArr = new Int32Array(buf);
                                        } else if (msg.dtype === "int64") {
                                            typedArr = new BigInt64Array(buf);
                                        } else {
                                            typedArr = new Uint8Array(buf);
                                        }
                                        // Store for substitution
                                        window[`_cubevis_bin_${msg.token}`] = {
                                            data: typedArr,
                                            dtype: msg.dtype,
                                            shape: msg.shape
                                        };
                                        // Notify CommsTransport that a binary token arrived
                                        const _arrivedCb = window[`cubevis_binary_arrived_${msg.comm_mgr_id}`];
                                        if (typeof _arrivedCb === "function") _arrivedCb();
                                    }
                                } catch(e) {
                                    console.log("CUBEVIS binary error: " + e);
                                }
                                return;
                            }
                    if (msg && msg.type === "cubevis_reply") {
                                console.log("CUBEVIS poll-deliver: bridge.send reply → bc_rx");
                                // Reset backoff after delivery
                                if (typeof _consecutiveEmpty !== 'undefined') _consecutiveEmpty = 0;
                            }
                            // Same-iframe: call registered callback directly
                            const cb = window[`cubevis_rx_cb_${targetId}`];
                            if (typeof cb === "function") {
                                cb(envelope);
                            }
                            // Cross-iframe: broadcast to Bokeh app iframe
                            try {
                                const bc = new BroadcastChannel(`cubevis_rx_${targetId}`);
                                bc.postMessage(envelope);
                                bc.close();
                            } catch(e) {}
                        });

                        const comm = {
                            // Direct JS->Python from this iframe
                            send(data) { channel.send(data); },
                            onMsg: null,
                        };

                        attachComm(comm);
                        return true;
                    } catch (e) {
                        console.error("CUBEVIS: Colab comm path failed:", e);
                        return false;
                    }
                }

                // Try JupyterLab first, fall back to Colab
                (async () => {
                    if (!tryJupyterPath()) {
                        if (isDebug) console.log("CUBEVIS DEBUG: Jupyter path unavailable, trying Colab");
                        const ok = await tryColabPath();
                        if (!ok) {
                            console.error("CUBEVIS: No comm path succeeded for", targetId);
                            if (isDebug) {
                                el.innerHTML = `<div style="padding:5px;background:#fcc;border:1px solid red">` +
                                               `❌ No comm path for ${targetId}</div>`;
                            }
                        }
                    }
                })();
            }
            export default { render };
        """

        class CommBridge(anywidget.AnyWidget):
            _esm = esm
            target_id = traitlets.Unicode("").tag(sync=True)

            # The widget's display carries repr() as its text/plain, which
            # is what a front end without the widget shows: GitHub, nbviewer,
            # or a saved notebook opened again showed "<...CommBridge object
            # at 0x...>" (2026-11-30).  The bridge has nothing to say there.
            def __repr__(self):
                return ""

        self._bridge = CommBridge(target_id=self._comm_mgr_id)

        # Register the JS->Python comm target. Python opens the reply channel
        # JS->Python only; Python->JS travels via anywidget model → bc_rx.
        comm_class_name, _ = _get_comm_class()
        if comm_class_name == "create_comm":
            try:
                import comm as _comm_pkg
                self._comm_manager = _comm_pkg.get_comm_manager()
                self._comm_manager.register_target(
                    self._comm_mgr_id, self._on_comm_open
                )
            except Exception as e:
                logger.warning(f"CommsTransport: comm target registration failed: {e}")
        else:
            from ._environment import get_ipython_kernel_shell
            shell = get_ipython_kernel_shell()
            if shell is not None:
                try:
                    self._comm_manager = shell.kernel.comm_manager
                    self._comm_manager.register_target(
                        self._comm_mgr_id, self._on_comm_open
                    )
                except Exception as e:
                    logger.warning(f"CommsTransport: comm target registration failed: {e}")
            else:
                # This previously fell through to `shell.kernel.comm_manager...`
                # unguarded, so in a plain `ipython` terminal REPL (a shell
                # with no `.kernel`) it raised AttributeError, was swallowed
                # by the broad `except Exception`, and logged as an
                # indistinguishable one-line warning. Made explicit here so
                # this failure mode is loud rather than looking like a
                # generic, unexplained registration failure.
                logger.warning(
                    "CommsTransport: no Jupyter/Colab kernel available — "
                    "cannot register comm target %s. This transport requires "
                    "a notebook/kernel session (JupyterLab, Classic Notebook, "
                    "or Colab); a plain `ipython` REPL or `python` "
                    "interpreter has no kernel to register against.",
                    self._comm_mgr_id,
                )

        # Wrap the bridge in an ipywidgets.Output so it renders in its own
        # sandboxed iframe even when display_bridge() is called from the same
        # cell as the Bokeh app. Each Output widget gets its own iframe in
        # Colab, giving the bridge a separate browsing context from CommsTransport.
        # This ensures BroadcastChannel messages from the bridge ESM are
        # delivered to CommsTransport's bc_rx.onmessage (different context).
        if self._is_colab():
            try:
                import ipywidgets as _ipyw
                _out = _ipyw.Output()
                with _out:
                    display(self._bridge)
                display(_out)
                logger.debug(f"CommsTransport.display_bridge: bridge wrapped in Output widget for {self._comm_mgr_id}")
            except ImportError:
                display(self._bridge)
                logger.debug(f"CommsTransport.display_bridge: bridge displayed directly (no ipywidgets) for {self._comm_mgr_id}")
        else:
            display(self._bridge)
            logger.debug(f"CommsTransport.display_bridge: widget displayed for {self._comm_mgr_id}")

    def redisplay_bridge(self) -> None:
        """Display the bridge widget again (Showable.show(redisplay=True)):
        a new view opens a new comm, which the re-displayed GUI's CommMgr
        completes the handshake on.  JupyterLab only."""
        if self._bridge is None or self._is_colab():
            return
        from IPython.display import display
        display(self._bridge)
        logger.debug(f"CommsTransport.redisplay_bridge: bridge displayed again for {self._comm_mgr_id}")

    # ------------------------------------------------------------------
    # Phase 2: async – wait for the JS handshake to complete
    # ------------------------------------------------------------------
    async def connect(self, timeout: float = 30.0) -> None:
        """
        Wait for the JS side to complete the handshake.

        On JupyterLab: _on_comm_open fires when JS calls comm.open().
        On Colab: _on_comm_open fires when JS calls comms.open(targetId), setting _conn_event.

        Must be called after display_bridge(). Raises RuntimeError on timeout.
        """
        ####################################################################################################
        ### This is the last Python => JavaScript test to check for bi-directional communications over.  ###
        ### Colab Comm objects. It was successful so the next iteration will be to explore this a little ###
        ### further to see if the use of Colab's eval_js is not actually required.                       ###
        ####################################################################################################

        if self._connected: return

        if self._bridge is None:
            if self._bridge_error is not None:
                raise RuntimeError( "the notebook bridge could not be displayed: "
                                    f"{self._bridge_error}" ) from self._bridge_error
            raise RuntimeError( "display_bridge() must be called before connect()." )

        deadline = asyncio.get_event_loop( ).time( ) + timeout
        while not self._conn_event.is_set( ):
            if asyncio.get_event_loop( ).time( ) > deadline:
                raise RuntimeError( f"CommsTransport: JS handshake timed out after {timeout}s" )
            await asyncio.sleep( 0.1 )


        # this is often never reached for Colab because self._connected is already True and
        # self._bridge is already set (see short circuits above)
        #logger.debug("CommsTransport.connect: handshake complete")

    # ------------------------------------------------------------------
    # TransportBase interface
    # ------------------------------------------------------------------
    def is_connected(self) -> bool:
        if self._is_colab():
            return self._connected
        # JupyterLab: a page with an app behind it has the session (JC-1).
        return self._connected and self._active_comm is not None

    def set_message_callback(self, callback: Callable) -> None:
        import inspect
        # Determine the execution style ONCE
        is_async = inspect.iscoroutinefunction(callback)

        @wraps(callback)
        async def wrapper(msg):
            from ...utils import LazySummarize
            logger.debug(
                "%s wrapper: invoking %s callback with %s",
                self,
                "async" if is_async else "sync",
                LazySummarize(msg)
            )

            try:
                if is_async:
                    await callback(msg)
                else:
                    callback(msg)
            except Exception:
                logger.exception("set_message_callback.wrapper error")

        # Store the wrapper as the internal callback
        self._callback = wrapper

    async def send_message(self, message: Dict[str, Any]) -> None:
        from ...utils import serialize
        # Use lazy formatting to avoid string building/summarizing unless DEBUG is on
        from ...utils import LazySummarize
        #logger.debug(
        #    "<<send_message>> to %d comms (is_colab=%s, bridge=%s): %s",
        #    len(self._comm_objs),
        #    self._is_colab(),
        #    self._bridge is not None,
        #    LazySummarize(message)
        #)

        if not self._connected:
            # Note: Log the error before raising if you want it in the persistent log,
            # otherwise the raised exception will be the only record.
            raise TransportNotConnectedError("CommsTransport: not connected")

        envelope = {
            "type": "cubevis_message",
            "comm_mgr_id": self._comm_mgr_id,
            "data": serialize(message)
        }

        if self._is_colab():
            # Colab: Python->JS via google.colab.output.eval_js() (blocking/synchronous).
            # eval_js executes JS in the output context of whichever cell triggered the
            # current kernel execution. For spectrum clicks, that's the Bokeh app cell —
            # the same iframe where CommsTransport registered window["cubevis_rx_cb_..."].
            # The window callback delivers directly to colabComm.onMsg → handleJupyterMessage.
            # BroadcastChannel is also posted for any cross-iframe listeners.
            # eval_js only works when called from the main IPython kernel thread.
            # When send_message is called from a Tornado IOLoop callback (as in the
            # full app), eval_js with ignore_result=True silently does nothing.
            # Fix: schedule the eval_js call on the kernel's main asyncio loop using
            # IPython's kernel.io_loop, which runs on the main thread where eval_js works.
            #
            # (Until 2026-11-23 an eval_js script was also built here, with a full
            # json.dumps of the envelope, and never used -- delivery happens in
            # _deliver_in_thread.  Transport review CO-3.)
            try:
                from google.colab import output as _colab_output  # noqa: F401 -- Colab guard

                # Try Bokeh document approach: update a Bokeh model property.
                # The Bokeh session has its own always-active WebSocket to the browser.
                # Store reply for delivery via poll mechanism.
                # The widget bridge polls Python every 250ms via channel.send({type:"cubevis_poll"}).
                # Python's _recv handles the poll synchronously and calls eval_js there.
                # eval_js runs in the widget bridge iframe context (different from Bokeh app iframe),
                # so BroadcastChannel delivers to CommsTransport's bc_rx.onmessage. ✓
                if not hasattr(self, "_colab_pending_replies"):
                    self._colab_pending_replies = []
                self._colab_pending_replies.append(envelope)
                _if = max(0, getattr(self, "_colab_inflight", 1) - 1)
                self._colab_inflight = _if
                #logger.debug("<<send_message>> reply queued (depth=%d inflight=%d)",
                #             len(self._colab_pending_replies), _if)
                # If inflight==0, the request came via an external channel (not bc_tx),
                # so bc_tx.onmessage never fired and _startPoll was never called.
                # Start the poll now so this reply gets delivered.
                if _if == 0 and getattr(self, '_bridge', None) is not None:
                    # External channel path: deliver via bridge.send() which is a true
                    # fire-and-forget ZMQ push — no kernel round-trip, no blocking.
                    # bridge.send() works here because we ARE in the active kernel
                    # execution context (the async def body running in the user cell).
                    try:
                        _snap_d = self._colab_pending_replies.pop()
                        self._bridge.send({
                            "type": "cubevis_reply",
                            "comm_mgr_id": self._comm_mgr_id,
                            "envelope": _snap_d
                        })
                        #logger.debug("<<send_message>> direct bridge.send delivery (inflight=0 path)")
                    except Exception as _spe:
                        logger.exception("<<send_message>> direct delivery failed")

            except Exception as e:
                logger.warning("CommsTransport.send_message: eval_js failed: %s", e)
        else:
            # JupyterLab: kernel comms, one per rendering of the bridge (JC-1).
            # A reply goes back on the comm its request came on; anything
            # else on the comm of the page that has the session.
            rid = message.get('request_id') if isinstance(message, dict) else None
            comm = self._reply_comm.pop(rid, None) if rid and message.get('direction') == 'j2p' else None
            if comm is None:
                comm = self._active_comm
            if comm is None:
                # No page with an app: raise, so the CommMgr holds the
                # message rather than losing it (JC-2: a warning used to be
                # logged and the message dropped, leaving the comm pending).
                raise TransportNotConnectedError(
                    "CommsTransport: no page has completed the handshake")
            try:
                comm.send(envelope)
            except Exception as e:
                logger.debug("CommsTransport.send_message: comm send failed (%s)", e)
                self._comm_closed(comm)
                raise TransportNotConnectedError(f"CommsTransport: comm send failed: {e}") from e

    async def run(self) -> None:
        """
        Keep the transport alive until it is explicitly closed.

        Deliberately keyed on ``_closed`` rather than ``_connected``. On a
        JupyterLab browser reload or wake-from-sleep the frontend comm is torn
        down and a new one is opened, which briefly clears ``_connected``.
        Returning from run( ) at that point is read by
        CommMgr.process_messages( ) as "the transport closed", which ends the
        session instead of waiting for the frontend to come back.
        """
        # An event set by close(), not a 100 ms poll (JC-4).  close() may run
        # on another loop, so it sets it with call_soon_threadsafe.
        self._run_loop = asyncio.get_running_loop()
        self._run_event = asyncio.Event()
        if self._closed:
            return
        await self._run_event.wait()


    async def close(self) -> None:
        # Close all Comms
        #logger.debug(f"CommsTransport.close: called for {self._comm_mgr_id} closed={self._closed}")
        if self._closed:
            return
        self._closed = True

        for c in getattr(self, '_comm_objs', []):
            try:
                c.close()
            except Exception:
                pass

        # Tear down the JS bridge — stops bc_tx polling which prevents
        # _parents contamination during subsequent GUI sessions
        if self._is_colab():
            import json as _json
            _ph_c  = getattr(self, '_colab_bridge_parents', {})
            _mid_c = self._comm_mgr_id
            teardown_fn = f"_cubevis_teardown_{_mid_c}"
            teardown_js = (
                f"if(window[{_json.dumps(teardown_fn)}])"
                f"  window[{_json.dumps(teardown_fn)}]();"
            )

            _done = threading.Event()

            def _do_teardown():
                try:
                    from google.colab import output as _co
                    from ._environment import get_ipython_kernel_shell
                    _shell_c = get_ipython_kernel_shell()
                    _k_c  = _shell_c.kernel if _shell_c is not None else None
                    if _k_c is not None and _ph_c and hasattr(_k_c, '_parents'):
                        _k_c._parents.clear()
                        _k_c._parents.update(_ph_c)
                    _co.eval_js(teardown_js, ignore_result=True)
                except Exception:
                    logger.exception("close: teardown eval_js failed")
                finally:
                    _done.set()

            self._main_ioloop.add_callback(_do_teardown)
            # Poll without blocking the event loop
            for _ in range(40):  # up to 2 seconds
                if _done.is_set():
                    break
                await asyncio.sleep(0.05)

            #logger.debug(f"CommsTransport.close: teardown done={_done.is_set()} for {self._comm_mgr_id}")

        self._comm_objs = []
        self._handshaken = []
        self._active_comm = None
        self._reply_comm.clear()
        self._connected = False
        self._bridge = None
        # The comm target held this transport for the life of the kernel (JC-4).
        if self._comm_manager is not None:
            try:
                self._comm_manager.unregister_target(self._comm_mgr_id, self._on_comm_open)
            except Exception:                            # noqa: BLE001
                logger.debug("CommsTransport: could not unregister the comm target", exc_info=True)
            self._comm_manager = None
        if self._run_event is not None and self._run_loop is not None:
            try:
                self._run_loop.call_soon_threadsafe(self._run_event.set)
            except RuntimeError:
                pass                                     # that loop has ended

