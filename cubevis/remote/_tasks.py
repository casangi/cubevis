"""
Background tasks that are kept and watched (transport review RK-4 and
RK-8, 2026-12).

Two shapes recur in this subpackage:

* a transport's read loop (``transport.run()``), started in the background
  and expected to run as long as the link: if it ends unexpectedly, the
  link is dead, and every later call would only time out.  ``watch_run``
  keeps the task, logs how it ended and calls ``on_exit`` with a reason a
  person can read, so the owner can mark the link lost and fail what is
  waiting (``CommMgr.fail_inflight``);
* a message callback dispatched from a read loop instead of awaited
  inline, so the loop goes on reading while the callback runs (RK-8: a
  callback awaited inline cannot see a reply it is waiting for, and a
  callback that writes to a pipe can deadlock against a peer that is
  writing too).  ``dispatch`` keeps the task until it ends and logs an
  exception instead of losing it at garbage collection.  Order is kept by
  the per-comm locks in ``CommMgr`` (tasks start in the order they were
  created, and ``asyncio.Lock`` is FIFO), as on the WebSocket leg
  (``WebSocketTransport.run``).
"""
from __future__ import annotations

import asyncio
import logging
from typing import Any, Awaitable, Callable, Optional, Set

logger = logging.getLogger(__name__)


def _what(msg: Any) -> str:
    """Only the routing fields: a message can be megabytes."""
    if isinstance(msg, dict):
        return (f"{msg.get('comm_id')}.{msg.get('message_id')} "
                f"(request_id={msg.get('request_id')})")
    return type(msg).__name__


def dispatch(tasks: Set[asyncio.Task], coro: Awaitable[Any], msg: Any = None,
             owner: str = "") -> asyncio.Task:
    """Run *coro* as a task kept in *tasks* until it ends; an exception it
    raises is logged with what *msg* it was handling."""
    task = asyncio.ensure_future(coro)
    tasks.add(task)

    def _done(t: asyncio.Task) -> None:
        tasks.discard(t)
        if t.cancelled():
            return
        exc = t.exception()
        if exc is not None:
            logger.error(f"{owner}: handling {_what(msg)} failed: {type(exc).__name__}: {exc}",
                         exc_info=exc)

    task.add_done_callback(_done)
    return task


async def drain(tasks: Set[asyncio.Task], timeout: float = 5.0) -> None:
    """Let the dispatched callbacks still running finish (a reply read just
    before the peer went away still counts), for up to *timeout* seconds."""
    pending = [t for t in tasks if not t.done()]
    if not pending:
        return
    done, _ = await asyncio.wait(pending, timeout=timeout)
    del done


def watch_run(run: Awaitable[None], owner: str,
              on_exit: Optional[Callable[[str], Any]] = None,
              expected: Optional[Callable[[], bool]] = None,
              quiet_return: bool = False) -> asyncio.Task:
    """Start a transport's read loop *run* as a task and watch it.

    When the task ends and *expected* (if given) does not say that was
    expected -- the owner closed it -- the reason (the loop's exception, or
    the string it returned) is logged as an error and passed to *on_exit*.
    With *quiet_return*, a loop that returned (rather than raised) is not
    logged again: the transport logs why itself.  The caller keeps the
    returned task."""
    task = asyncio.ensure_future(run)

    def _done(t: asyncio.Task) -> None:
        if expected is not None and expected():
            return
        if t.cancelled():
            # Someone cancelled it on purpose (a close, the loop shutting
            # down): not a failure.
            logger.debug(f"{owner}: its read loop was cancelled")
            return
        if t.exception() is not None:
            exc = t.exception()
            reason = f"its read loop failed: {type(exc).__name__}: {exc}"
            logger.error(f"{owner}: {reason}", exc_info=exc)
        else:
            # A read loop may return why it stopped (a str).
            reason = t.result() if isinstance(t.result(), str) else "its read loop ended"
            if not quiet_return:           # else the transport has said why itself
                logger.error(f"{owner}: {reason}")
        if on_exit is not None:
            try:
                on_exit(reason)
            except Exception:                            # noqa: BLE001
                logger.exception(f"{owner}: reporting the end of its read loop failed")

    task.add_done_callback(_done)
    return task
