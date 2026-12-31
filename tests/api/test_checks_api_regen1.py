import os

import pytest

if not os.environ.get("TFACTORY_TARGET_URL"):
    pytest.skip(
        "needs the running app: set TFACTORY_TARGET_URL", allow_module_level=True
    )

# AC#8: GET /api/monitors/{id}/checks returns the checks of the monitor, newest
# first. The optional `limit` (1 to 100, default 50) keeps the newest ones;
# out-of-range values are rejected.
import json
import urllib.error
import urllib.request
import uuid


# Bounded number of cheap GETs while the scheduler produces checks in the
# background (no sleeping, no wall-clock deadline).
MAX_ATTEMPTS = 20000


def _base():
    return os.environ["TFACTORY_TARGET_URL"]


def _request(method, path, body=None):
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        _base() + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as err:
        raw = err.read()
        try:
            return err.code, json.loads(raw) if raw else None
        except ValueError:
            return err.code, raw


@pytest.fixture
def monitor():
    status, mon = _request(
        "POST",
        "/api/monitors",
        {
            "name": f"checks-{uuid.uuid4().hex}",
            "url": f"{_base()}/health",
            "interval_seconds": 1,
            "timeout_seconds": 5,
        },
    )
    assert status == 201
    yield mon
    _request("DELETE", f"/api/monitors/{mon['id']}")


def _checks(monitor_id):
    status, checks = _request("GET", f"/api/monitors/{monitor_id}/checks")
    assert status == 200
    return checks


def _until_at_least(monitor_id, minimum):
    for _ in range(MAX_ATTEMPTS):
        checks = _checks(monitor_id)
        if len(checks) >= minimum:
            return checks
    pytest.fail(f"fewer than {minimum} checks were recorded")


def _until_stable(monitor_id):
    previous = _checks(monitor_id)
    for _ in range(MAX_ATTEMPTS):
        current = _checks(monitor_id)
        if [c["id"] for c in current] == [c["id"] for c in previous]:
            return current
        previous = current
    pytest.fail("checks kept changing after pausing the monitor")


@pytest.fixture
def paused_monitor_with_checks(monitor):
    _until_at_least(monitor["id"], 3)
    status, _ = _request("POST", f"/api/monitors/{monitor['id']}/pause")
    assert status == 200
    _until_stable(monitor["id"])
    return monitor


def test_checks_default_listing_is_newest_first(paused_monitor_with_checks):
    mid = paused_monitor_with_checks["id"]
    status, checks = _request("GET", f"/api/monitors/{mid}/checks")
    assert status == 200
    assert len(checks) >= 3
    ids = [c["id"] for c in checks]
    assert ids == sorted(ids, reverse=True)
    times = [c["at"] for c in checks]
    assert times == sorted(times, reverse=True)
    assert all(c["monitor_id"] == mid for c in checks)


def test_checks_default_limit_returns_at_most_50(paused_monitor_with_checks):
    mid = paused_monitor_with_checks["id"]
    status, checks = _request("GET", f"/api/monitors/{mid}/checks")
    assert status == 200
    assert len(checks) <= 50


def test_checks_limit_1_returns_only_newest(paused_monitor_with_checks):
    mid = paused_monitor_with_checks["id"]
    _, full = _request("GET", f"/api/monitors/{mid}/checks")
    status, limited = _request("GET", f"/api/monitors/{mid}/checks?limit=1")
    assert status == 200
    assert len(limited) == 1
    assert limited[0]["id"] == full[0]["id"]


def test_checks_limit_2_keeps_the_two_newest(paused_monitor_with_checks):
    mid = paused_monitor_with_checks["id"]
    _, full = _request("GET", f"/api/monitors/{mid}/checks")
    status, limited = _request("GET", f"/api/monitors/{mid}/checks?limit=2")
    assert status == 200
    assert [c["id"] for c in limited] == [c["id"] for c in full[:2]]


def test_checks_limit_100_is_accepted(paused_monitor_with_checks):
    mid = paused_monitor_with_checks["id"]
    status, checks = _request("GET", f"/api/monitors/{mid}/checks?limit=100")
    assert status == 200
    assert len(checks) <= 100


@pytest.mark.parametrize(
    "limit",
    ["0", "101", "-1"],
    ids=["zero", "above-max-101", "negative"],
)
def test_checks_limit_out_of_range_is_rejected(monitor, limit):
    status, body = _request(
        "GET", f"/api/monitors/{monitor['id']}/checks?limit={limit}"
    )
    assert status == 422
    assert "detail" in body
