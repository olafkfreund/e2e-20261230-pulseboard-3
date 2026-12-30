"""Perform one HTTP check of a monitored address.

A check is a single ``GET`` request. It is ok when a response with a status
from 200 to 399 arrives within the timeout. Redirects are not followed. Any
other status, no response in time, or no connection is a failed check.
``check_url`` never raises for network or protocol problems; it always
returns a ``CheckResult``.
"""

from __future__ import annotations

import asyncio
import time
from dataclasses import dataclass

import httpx

from pulseboard.timeutil import now_str

USER_AGENT = "Pulseboard/0.1 (uptime monitor)"


@dataclass(frozen=True)
class CheckResult:
    """Outcome of one check."""

    at: str
    ok: bool
    status_code: int | None
    duration_ms: int
    error: str | None


def is_ok_status(status_code: int) -> bool:
    """A status from 200 to 399 counts as ok."""
    return 200 <= status_code <= 399


def _describe_error(exc: BaseException, timeout_seconds: float) -> str:
    if isinstance(exc, (httpx.TimeoutException, asyncio.TimeoutError, TimeoutError)):
        return f"no response within {timeout_seconds:g} seconds"
    if isinstance(exc, httpx.ConnectError):
        detail = str(exc).strip()
        return f"connection failed: {detail}" if detail else "connection failed"
    if isinstance(exc, httpx.UnsupportedProtocol):
        return f"unsupported address: {exc}"
    detail = str(exc).strip()
    name = type(exc).__name__
    return f"request failed: {name}: {detail}" if detail else f"request failed: {name}"


async def _fetch_status(client: httpx.AsyncClient, url: str, timeout_seconds: float) -> int:
    # Only the status line and headers are needed; the body is not downloaded.
    async with client.stream(
        "GET",
        url,
        follow_redirects=False,
        timeout=timeout_seconds,
        headers={"User-Agent": USER_AGENT},
    ) as response:
        return response.status_code


async def check_url(
    url: str,
    timeout_seconds: float,
    client: httpx.AsyncClient | None = None,
) -> CheckResult:
    """Check ``url`` once and return the result. Never raises (except on cancellation)."""
    at = now_str()
    started = time.monotonic()
    status_code: int | None = None
    error: str | None = None
    try:
        if client is None:
            async with httpx.AsyncClient(follow_redirects=False) as own_client:
                status_code = await asyncio.wait_for(
                    _fetch_status(own_client, url, timeout_seconds), timeout_seconds
                )
        else:
            status_code = await asyncio.wait_for(
                _fetch_status(client, url, timeout_seconds), timeout_seconds
            )
    except asyncio.CancelledError:
        raise
    except Exception as exc:  # noqa: BLE001 - a check must never raise
        error = _describe_error(exc, timeout_seconds)
    duration_ms = max(0, int(round((time.monotonic() - started) * 1000)))

    if status_code is not None and not is_ok_status(status_code):
        error = f"unexpected status {status_code}"
    ok = status_code is not None and error is None
    return CheckResult(
        at=at,
        ok=ok,
        status_code=status_code,
        duration_ms=duration_ms,
        error=error,
    )
