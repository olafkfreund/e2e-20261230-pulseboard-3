import asyncio
import itertools
import time

import pytest

from pulseboard.scheduler import Scheduler
from pulseboard.store import Store
from tests.helpers import TargetServer

TICK = 0.2


@pytest.fixture
def target():
    with TargetServer() as server:
        yield server


@pytest.fixture
def store(tmp_path):
    s = Store(tmp_path / "pulse.db")
    yield s
    s.close()


def run(coro):
    return asyncio.run(coro)


async def wait_for(predicate, timeout=5.0, interval=0.05):
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        await asyncio.sleep(interval)
    return bool(predicate())


def test_first_check_within_two_seconds_then_every_interval(target, store):
    async def scenario():
        async with Scheduler(store, tick_seconds=TICK):
            created = time.monotonic()
            store.create_monitor("A", target.url("/ok"), interval_seconds=1)
            assert await wait_for(lambda: target.hit_count("/ok") >= 1, timeout=2)
            assert target.hits("/ok")[0] - created < 2
            assert await wait_for(lambda: target.hit_count("/ok") >= 4, timeout=5)
        hits = target.hits("/ok")
        gaps = [b - a for a, b in itertools.pairwise(hits)]
        assert all(0.8 <= gap <= 1.0 + TICK + 0.5 for gap in gaps), gaps

    run(scenario())


def test_longer_interval_is_respected(target, store):
    async def scenario():
        store.create_monitor("A", target.url("/ok"), interval_seconds=60)
        async with Scheduler(store, tick_seconds=TICK):
            assert await wait_for(lambda: target.hit_count("/ok") >= 1, timeout=2)
            await asyncio.sleep(1.5)
        assert target.hit_count("/ok") == 1

    run(scenario())


def test_existing_monitors_checked_on_start(target, store):
    store.create_monitor("A", target.url("/ok"), interval_seconds=60)

    async def scenario():
        started = time.monotonic()
        async with Scheduler(store, tick_seconds=TICK):
            assert await wait_for(lambda: target.hit_count("/ok") >= 1, timeout=2)
        assert target.hits("/ok")[0] - started < 2

    run(scenario())


def test_results_are_recorded_with_state_rules(target, store):
    async def scenario():
        good = store.create_monitor("Good", target.url("/ok"), interval_seconds=1)
        bad = store.create_monitor("Bad", target.url("/status/500"), interval_seconds=1)
        async with Scheduler(store, tick_seconds=TICK):
            assert await wait_for(
                lambda: store.get_monitor(bad["id"])["state"] == "down", timeout=5
            )
            assert await wait_for(
                lambda: store.get_monitor(good["id"])["state"] == "up", timeout=2
            )
        checks = store.list_checks(bad["id"])
        assert len(checks) >= 2
        assert all(c["status_code"] == 500 and not c["ok"] for c in checks)
        incidents = store.list_incidents(open_only=True)
        assert [i["monitor_id"] for i in incidents] == [bad["id"]]
        assert incidents[0]["started_at"] == checks[-1]["at"]
        assert store.get_monitor(good["id"])["last_checked_at"] is not None

    run(scenario())


def test_paused_monitor_not_checked_and_resume_checks_within_two_seconds(target, store):
    async def scenario():
        m = store.create_monitor("A", target.url("/ok"), interval_seconds=60)
        store.set_paused(m["id"], True)
        async with Scheduler(store, tick_seconds=TICK) as scheduler:
            await asyncio.sleep(1.5)
            assert target.hit_count("/ok") == 0

            resumed = time.monotonic()
            store.set_paused(m["id"], False)
            scheduler.wake()
            assert await wait_for(lambda: target.hit_count("/ok") >= 1, timeout=2)
            assert target.hits("/ok")[0] - resumed < 2

            # Pausing again stops checks even with a short interval.
            store.set_paused(m["id"], True)
            await asyncio.sleep(TICK * 2)
            count = target.hit_count("/ok")
            await asyncio.sleep(1.5)
            assert target.hit_count("/ok") == count

            # A resumed monitor is due immediately, not after interval_seconds.
            resumed = time.monotonic()
            store.set_paused(m["id"], False)
            assert await wait_for(lambda: target.hit_count("/ok") > count, timeout=2)
            assert target.hits("/ok")[-1] - resumed < 2

    run(scenario())


def test_slow_address_does_not_delay_other_monitors(target, store):
    async def scenario():
        store.create_monitor("Slow", target.url("/slow/5"), interval_seconds=1, timeout_seconds=5)
        store.create_monitor("Fast", target.url("/ok"), interval_seconds=1)
        async with Scheduler(store, tick_seconds=TICK):
            assert await wait_for(lambda: target.hit_count("/ok") >= 4, timeout=5)
            # The slow monitor never has two checks in flight at once.
            assert target.hit_count("/slow/5") == 1
        hits = target.hits("/ok")
        gaps = [b - a for a, b in itertools.pairwise(hits)]
        assert max(gaps) <= 1.0 + TICK + 0.5, gaps

    run(scenario())


def test_many_slow_addresses_do_not_block_fast_one(target, store):
    async def scenario():
        for i in range(15):
            store.create_monitor(f"Slow {i}", target.url("/slow/5"), timeout_seconds=5)
        store.create_monitor("Fast", target.url("/ok"), interval_seconds=1)
        async with Scheduler(store, tick_seconds=TICK):
            assert await wait_for(lambda: target.hit_count("/ok") >= 3, timeout=4)

    run(scenario())


def test_deleted_monitor_is_no_longer_checked(target, store):
    async def scenario():
        m = store.create_monitor("A", target.url("/ok"), interval_seconds=1)
        async with Scheduler(store, tick_seconds=TICK):
            assert await wait_for(lambda: target.hit_count("/ok") >= 1, timeout=2)
            store.delete_monitor(m["id"])
            await asyncio.sleep(TICK * 2)
            count = target.hit_count("/ok")
            await asyncio.sleep(1.5)
            assert target.hit_count("/ok") == count
        assert store.list_checks(m["id"]) == []

    run(scenario())


def test_checks_continue_after_restart_with_same_database(target, tmp_path):
    path = tmp_path / "pulse.db"

    async def first():
        with Store(path) as store:
            m = store.create_monitor("A", target.url("/status/500"), interval_seconds=1)
            async with Scheduler(store, tick_seconds=TICK):
                assert await wait_for(
                    lambda: store.get_monitor(m["id"])["state"] == "down", timeout=5
                )
            return m["id"]

    async def second(monitor_id):
        with Store(path) as store:
            before = len(store.list_checks(monitor_id, limit=100))
            async with Scheduler(store, tick_seconds=TICK):
                assert await wait_for(
                    lambda: len(store.list_checks(monitor_id, limit=100)) >= before + 2,
                    timeout=4,
                )
            assert len(store.list_incidents(open_only=True)) == 1

    monitor_id = run(first())
    run(second(monitor_id))


def test_stop_is_clean_with_check_in_flight(target, store, recwarn):
    async def scenario():
        store.create_monitor("Slow", target.url("/slow/5"), timeout_seconds=5)
        scheduler = Scheduler(store, tick_seconds=TICK)
        await scheduler.start()
        assert scheduler.running
        assert await wait_for(lambda: target.hit_count("/slow/5") >= 1, timeout=2)
        started = time.monotonic()
        await scheduler.stop()
        assert time.monotonic() - started < 1
        assert not scheduler.running
        others = [t for t in asyncio.all_tasks() if t is not asyncio.current_task()]
        assert others == []
        # Stopping twice is harmless.
        await scheduler.stop()

    run(scenario())
    messages = [str(w.message) for w in recwarn]
    assert not any("never awaited" in m or "Task was destroyed" in m for m in messages)


def test_start_twice_and_wake_before_start(store):
    async def scenario():
        scheduler = Scheduler(store, tick_seconds=TICK)
        scheduler.wake()  # no-op before start
        await scheduler.start()
        task = scheduler._loop_task
        await scheduler.start()
        assert scheduler._loop_task is task
        await scheduler.stop()

    run(scenario())


def test_invalid_tick_rejected(store):
    with pytest.raises(ValueError):
        Scheduler(store, tick_seconds=0)


def test_pause_and_resume_between_ticks_with_forget_checks_again(target, store):
    async def scenario():
        m = store.create_monitor("A", target.url("/ok"), interval_seconds=3600)
        # A long tick: the loop never sees the paused state in between.
        async with Scheduler(store, tick_seconds=5) as scheduler:
            assert await wait_for(lambda: target.hit_count("/ok") >= 1, timeout=2)
            store.set_paused(m["id"], True)
            scheduler.forget(m["id"])
            store.set_paused(m["id"], False)
            scheduler.forget(m["id"])
            resumed = time.monotonic()
            scheduler.wake()
            assert await wait_for(lambda: target.hit_count("/ok") >= 2, timeout=2)
            assert target.hits("/ok")[-1] - resumed < 2

    run(scenario())
