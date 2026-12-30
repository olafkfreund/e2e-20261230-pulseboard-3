import asyncio
import re
import time

import httpx
import pytest

from pulseboard.checker import CheckResult, check_url, is_ok_status
from tests.helpers import TargetServer, free_port

ISO = re.compile(r"^\d{4}-\d{2}-\d{2}T\d{2}:\d{2}:\d{2}Z$")


@pytest.fixture(scope="module")
def target():
    with TargetServer() as server:
        yield server


def run(coro):
    return asyncio.run(coro)


@pytest.mark.parametrize("code", [200, 204, 301, 399])
def test_ok_statuses(target, code):
    result = run(check_url(target.url(f"/status/{code}"), 5))
    assert isinstance(result, CheckResult)
    assert result.ok is True
    assert result.status_code == code
    assert result.error is None
    assert result.duration_ms >= 0
    assert ISO.match(result.at)


@pytest.mark.parametrize("code", [400, 404, 418, 500, 503])
def test_failing_statuses(target, code):
    result = run(check_url(target.url(f"/status/{code}"), 5))
    assert result.ok is False
    assert result.status_code == code
    assert result.error and str(code) in result.error


def test_redirect_is_not_followed(target):
    before = target.hit_count("/status/500")
    result = run(check_url(target.url("/redirect"), 5))
    assert result.ok is True
    assert result.status_code == 302
    assert target.hit_count("/status/500") == before


def test_timeout_is_failed_check_without_status(target):
    started = time.monotonic()
    result = run(check_url(target.url("/slow/5"), 1))
    elapsed = time.monotonic() - started
    assert result.ok is False
    assert result.status_code is None
    assert result.error and "1" in result.error
    assert elapsed < 3
    assert 900 <= result.duration_ms < 3000


def test_connection_refused_is_failed_check():
    result = run(check_url(f"http://127.0.0.1:{free_port()}/", 2))
    assert result.ok is False
    assert result.status_code is None
    assert result.error and "connection" in result.error


def test_connection_closed_without_response(target):
    result = run(check_url(target.url("/close"), 2))
    assert result.ok is False
    assert result.status_code is None
    assert result.error


@pytest.mark.parametrize("url", ["not a url", "ftp://127.0.0.1/", "http://", ""])
def test_bad_urls_never_raise(url):
    result = run(check_url(url, 1))
    assert result.ok is False
    assert result.status_code is None
    assert result.error


def test_shared_client_is_used(target):
    async def go():
        async with httpx.AsyncClient() as client:
            return await check_url(target.url("/ok"), 5, client=client)

    result = run(go())
    assert result.ok is True
    assert result.status_code == 200


def test_slow_check_does_not_block_others(target):
    async def go():
        slow = asyncio.create_task(check_url(target.url("/slow/3"), 5))
        started = time.monotonic()
        fast = await check_url(target.url("/ok"), 5)
        fast_elapsed = time.monotonic() - started
        slow.cancel()
        with pytest.raises(asyncio.CancelledError):
            await slow
        return fast, fast_elapsed

    fast, elapsed = run(go())
    assert fast.ok is True
    assert elapsed < 1.5


def test_is_ok_status_bounds():
    assert not is_ok_status(199)
    assert is_ok_status(200)
    assert is_ok_status(399)
    assert not is_ok_status(400)
