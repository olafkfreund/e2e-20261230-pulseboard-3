# Criterion (AC#4): Scheduler checks a new unpaused monitor within 2 seconds
# after it is added, then every interval_seconds.
# Target: pulseboard/scheduler.py::Scheduler._tick

import asyncio
from unittest.mock import AsyncMock

import pytest

from pulseboard.checker import CheckResult
from pulseboard.scheduler import Scheduler


class FakeClock:
    def __init__(self, start=1000.0):
        self.now = start

    def __call__(self):
        return self.now

    def advance(self, seconds):
        self.now += seconds


class FakeStore:
    def __init__(self, monitors):
        self.monitors = monitors
        self.recorded = []

    def list_monitors(self):
        return self.monitors

    def record_check(self, monitor_id, **kwargs):
        self.recorded.append((monitor_id, kwargs))


def _monitor(interval_seconds=30, paused=False):
    return {
        "id": 1,
        "url": "http://example.invalid/",
        "interval_seconds": interval_seconds,
        "timeout_seconds": 5,
        "paused": paused,
    }


async def _settle():
    for _ in range(10):
        await asyncio.sleep(0)


def _scenario(monkeypatch, monitor, steps):
    """Run _tick after each advance in `steps`; return check_url call count."""
    checker = AsyncMock(
        return_value=CheckResult(
            at="2026-01-01T00:00:00Z",
            ok=True,
            status_code=200,
            duration_ms=1,
            error=None,
        )
    )
    monkeypatch.setattr("pulseboard.scheduler.check_url", checker)
    clock = FakeClock()

    async def main():
        asyncio.get_running_loop().time = clock
        scheduler = Scheduler(FakeStore([monitor]))
        for seconds in steps:
            clock.advance(seconds)
            scheduler._tick()
            await _settle()

    asyncio.run(main())
    return checker.call_count


def test_tick_new_unpaused_monitor_checked_within_2_seconds(monkeypatch):
    assert _scenario(monkeypatch, _monitor(30), [2]) == 1


def test_tick_after_first_check_waits_until_interval_seconds(monkeypatch):
    assert _scenario(monkeypatch, _monitor(30), [2, 10]) == 1


def test_tick_checks_again_after_interval_seconds_elapsed(monkeypatch):
    assert _scenario(monkeypatch, _monitor(30), [2, 30]) == 2


def test_tick_paused_monitor_is_not_checked(monkeypatch):
    assert _scenario(monkeypatch, _monitor(30, paused=True), [2]) == 0
