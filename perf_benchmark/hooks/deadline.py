"""Parse a background hook deadline and bound one fact-hook await.

EventDispatcher still owns the worker queue, handler failures, and Run status.
This module does not calculate metrics or write results.
"""

from __future__ import annotations

import asyncio

from perf_benchmark.core.validation import positive_number

# After a timeout cancel, wait this long for the hook to leave. Not configurable.
# A hook that catches CancelledError and keeps running is then abandoned so close()
# can finish. The strong set below keeps that task alive until it ends.
RELEASE_GRACE_SECONDS = 1.0

_abandoned: set[asyncio.Task] = set()


def default_hook_timeout(value: dict) -> float:
    return positive_number(value.get("timeout_seconds", 30), "hooks.timeout_seconds")


def entry_hook_timeout(item: dict, default: float, event_name: str, index: int) -> float:
    return positive_number(
        item.get("timeout_seconds", default),
        f"hooks.events.{event_name}[{index}].timeout_seconds",
    )


def _absorb_cancellation(task: asyncio.Task | None) -> None:
    if task is None:
        return
    while task.cancelling():
        task.uncancel()


async def invoke_fact_hook(
    call, name: str, timeout: float, worker_task: asyncio.Task | None,
) -> None:
    # The worker Task can be cancelled while this fact hook is still running.
    # Keep the hook until it finishes or its deadline passes, so a failure is
    # recorded instead of a silent drop. Repeated worker cancels do not skip
    # the deadline, and a hook that never returns cannot hang close().
    handle = asyncio.ensure_future(call)
    current = asyncio.current_task()
    deadline = asyncio.get_running_loop().time() + timeout
    try:
        while not handle.done():
            remaining = deadline - asyncio.get_running_loop().time()
            if remaining <= 0:
                raise TimeoutError(f"hook {name} timed out")
            try:
                # wait() does not cancel the hook. A worker cancel stays on
                # this task; the deadline above is what stops the wait.
                await asyncio.wait({handle}, timeout=remaining)
            except asyncio.CancelledError:
                if current is not worker_task:
                    raise
                _absorb_cancellation(current)
        try:
            handle.result()
        except asyncio.CancelledError as exc:
            raise RuntimeError(f"CancelledError: {exc}") from exc
    finally:
        await _release_hook(handle, current, worker_task)


def _detach(handle: asyncio.Task) -> None:
    # all_tasks() only keeps a weak reference. Hold this task, and drop it from
    # that set, so loop shutdown does not wait on a hook that swallowed
    # cancellation and destroying the task does not warn that it was pending.
    handle._log_destroy_pending = False
    _abandoned.add(handle)

    def _consume(task: asyncio.Task) -> None:
        _abandoned.discard(task)
        if not task.cancelled():
            task.exception()

    handle.add_done_callback(_consume)
    asyncio.tasks._unregister_task(handle)
    asyncio.tasks._unregister_eager_task(handle)


def _restore_caller_cancel(current: asyncio.Task | None, caller_cancelled: bool) -> None:
    if caller_cancelled and current is not None:
        current.cancel()


async def _release_hook(
    handle: asyncio.Task, current: asyncio.Task | None, worker_task: asyncio.Task | None,
) -> None:
    if handle.done():
        return
    handle.cancel()
    caller_cancelled = False
    loop = asyncio.get_running_loop()
    deadline = loop.time() + RELEASE_GRACE_SECONDS
    try:
        while not handle.done():
            remaining = deadline - loop.time()
            if remaining <= 0:
                # The timeout error from invoke_fact_hook is the single failure.
                _detach(handle)
                return
            try:
                await asyncio.wait({handle}, timeout=remaining)
            except asyncio.CancelledError:
                if current is not None and current.cancelling():
                    caller_cancelled = current is not worker_task
                    _absorb_cancellation(current)
        if handle.done() and not handle.cancelled():
            handle.exception()
    finally:
        # Grace expiry returns before the loop ends. Put the caller's cancel
        # back on every exit, including that one.
        _restore_caller_cancel(current, caller_cancelled)
