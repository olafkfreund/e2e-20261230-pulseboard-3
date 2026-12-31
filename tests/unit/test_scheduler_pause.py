# Criterion (AC#9): paused monitors are not checked; after resuming, the next
# check happens within 2 seconds (Scheduler.wake lets the scheduler pick up the
# resumed monitor promptly).
import asyncio
import time

import pytest

from pulseboard.scheduler import Scheduler
from pulseboard.store import Store
from tests.helpers import TargetServer


@pytest.fixture
def target():
    with TargetServer() as server:
        yield server


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "pulse.db")
    yield s
    s.close()


async def _wait_for(predicate, timeout, interval=0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(interval)
    return bool(predicate())


def test_scheduler_paused_monitor_is_not_checked(target, store):
    monitor = store.create_monitor("A", target.url("/ok"), interval_seconds=1)
    store.set_paused(monitor["id"], True)

    async def scenario():
        async with Scheduler(store, tick_seconds=0.2):
            await asyncio.sleep(1.0)

    asyncio.run(scenario())
    assert target.hit_count("/ok") == 0


def test_scheduler_resumed_monitor_is_checked_within_2_seconds(target, store):
    monitor = store.create_monitor("A", target.url("/ok"), interval_seconds=60)
    store.set_paused(monitor["id"], True)

    async def scenario():
        # A long tick proves that wake() is what triggers the check.
        async with Scheduler(store, tick_seconds=30) as scheduler:
            await asyncio.sleep(0.3)
            assert target.hit_count("/ok") == 0
            store.set_paused(monitor["id"], False)
            scheduler.wake()
            return await _wait_for(lambda: target.hit_count("/ok") >= 1, timeout=2)

    assert asyncio.run(scenario()) is True
