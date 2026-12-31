"""Background scheduler that checks every monitor that is not paused.

The scheduler runs inside the asyncio event loop. Every ``tick_seconds`` it
reads the monitors from the store and starts a check for each one that is due:

- a monitor it has not seen yet (just added, just resumed, or loaded after a
  restart) is due immediately, so its first check comes within one tick;
- after a check starts, the next one is due ``interval_seconds`` later.

Each check runs in its own task, so a slow address never delays the checks of
other monitors. A monitor never has two checks in flight at the same time.
Paused and deleted monitors are forgotten, so resuming a monitor makes it due
right away. Because a pause and resume can both happen between two ticks,
callers that change the paused flag should also call :meth:`Scheduler.forget`.
:meth:`Scheduler.wake` lets callers (e.g. the API after a create
or resume) skip the wait until the next tick.
"""

from __future__ import annotations

import asyncio
import contextlib
import logging
from typing import Any, Self

import httpx

from pulseboard.checker import CheckResult, check_url
from pulseboard.store import Store

logger = logging.getLogger(__name__)

DEFAULT_TICK_SECONDS = 0.5


class Scheduler:
    """Runs monitor checks in the background of the running event loop."""

    def __init__(
        self,
        store: Store,
        tick_seconds: float = DEFAULT_TICK_SECONDS,
        client: httpx.AsyncClient | None = None,
    ) -> None:
        if tick_seconds <= 0:
            raise ValueError("tick_seconds must be positive")
        self.store = store
        self.tick_seconds = tick_seconds
        self._client = client
        self._owns_client = client is None
        self._next_due: dict[int, float] = {}
        self._in_flight: dict[int, asyncio.Task[None]] = {}
        self._loop_task: asyncio.Task[None] | None = None
        self._wake_event: asyncio.Event | None = None

    # -- lifecycle -------------------------------------------------------

    @property
    def running(self) -> bool:
        return self._loop_task is not None and not self._loop_task.done()

    async def start(self) -> None:
        """Start the background loop. Calling it twice has no effect."""
        if self.running:
            return
        if self._client is None:
            # No connection limit: a pool of slow addresses must not make
            # checks of other monitors wait for a free connection.
            self._client = httpx.AsyncClient(
                follow_redirects=False,
                limits=httpx.Limits(max_connections=None, max_keepalive_connections=20),
            )
            self._owns_client = True
        self._wake_event = asyncio.Event()
        self._loop_task = asyncio.create_task(self._run(), name="pulseboard-scheduler")

    async def stop(self) -> None:
        """Stop the loop, cancel checks in flight and wait for them to end."""
        tasks: list[asyncio.Task[Any]] = []
        if self._loop_task is not None:
            tasks.append(self._loop_task)
        tasks.extend(self._in_flight.values())
        for task in tasks:
            task.cancel()
        if tasks:
            await asyncio.gather(*tasks, return_exceptions=True)
        self._loop_task = None
        self._in_flight.clear()
        self._next_due.clear()
        self._wake_event = None
        if self._owns_client and self._client is not None:
            await self._client.aclose()
            self._client = None

    async def __aenter__(self) -> Self:
        await self.start()
        return self

    async def __aexit__(self, *exc_info: object) -> None:
        await self.stop()

    def wake(self) -> None:
        """Look for due monitors now instead of at the next tick."""
        if self._wake_event is not None:
            self._wake_event.set()

    def forget(self, monitor_id: int) -> None:
        """Drop the schedule of a monitor so that it is due at the next tick.

        Call this after pausing or resuming a monitor: a pause followed by a
        resume within one tick is otherwise never seen by the loop, and the
        monitor would keep waiting for its old ``interval_seconds``.
        """
        self._next_due.pop(monitor_id, None)

    # -- loop ------------------------------------------------------------

    async def _run(self) -> None:
        assert self._wake_event is not None
        while True:
            try:
                self._tick()
            except asyncio.CancelledError:
                raise
            except Exception:  # keep the scheduler alive
                logger.exception("scheduler tick failed")
            with contextlib.suppress(TimeoutError):
                await asyncio.wait_for(self._wake_event.wait(), self.tick_seconds)
            self._wake_event.clear()

    def _tick(self) -> None:
        """Start a check for every monitor that is due."""
        now = asyncio.get_running_loop().time()
        monitors = self.store.list_monitors()
        active_ids = {m["id"] for m in monitors if not m["paused"]}

        # Forget paused and deleted monitors so that they are due right away
        # when they come back (resume).
        for monitor_id in list(self._next_due):
            if monitor_id not in active_ids:
                del self._next_due[monitor_id]

        for monitor in monitors:
            monitor_id = monitor["id"]
            if monitor_id not in active_ids or monitor_id in self._in_flight:
                continue
            due = self._next_due.get(monitor_id)
            if due is not None and due > now:
                continue
            self._next_due[monitor_id] = now + monitor["interval_seconds"]
            task = asyncio.create_task(
                self._check(monitor), name=f"pulseboard-check-{monitor_id}"
            )
            self._in_flight[monitor_id] = task

    async def _check(self, monitor: dict[str, Any]) -> None:
        monitor_id = monitor["id"]
        try:
            result: CheckResult = await check_url(
                monitor["url"], monitor["timeout_seconds"], client=self._client
            )
            self.store.record_check(
                monitor_id,
                ok=result.ok,
                status_code=result.status_code,
                duration_ms=result.duration_ms,
                error=result.error,
                at=result.at,
            )
        except asyncio.CancelledError:
            raise
        except Exception:  # one bad check must not stop others
            logger.exception("check of monitor %s failed", monitor_id)
        finally:
            current = self._in_flight.get(monitor_id)
            if current is asyncio.current_task():
                del self._in_flight[monitor_id]
