import os

import pytest

if not os.environ.get("TFACTORY_TARGET_URL"):
    pytest.skip(
        "needs the running app: set TFACTORY_TARGET_URL", allow_module_level=True
    )

# Criterion (AC#10): GET /api/summary returns
# {"total": int, "up": int, "down": int, "unknown": int, "paused": int}.
# A paused monitor counts only as `paused`, so the last four numbers add up to `total`.

import json
import urllib.error
import urllib.request
import uuid


KEYS = {"total", "up", "down", "unknown", "paused"}


def _request(method, path, body=None):
    base_url = os.environ["TFACTORY_TARGET_URL"]
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        f"{base_url}{path}", data=data, method=method, headers=headers
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, (json.loads(raw) if raw else None)


def _summary():
    status, body = _request("GET", "/api/summary")
    assert status == 200
    return body


@pytest.fixture
def created_ids():
    ids = []
    yield ids
    for monitor_id in ids:
        _request("DELETE", f"/api/monitors/{monitor_id}")


def _create(created_ids):
    name = f"summary-{uuid.uuid4().hex}"
    status, body = _request(
        "POST",
        "/api/monitors",
        {"name": name, "url": "http://127.0.0.1:9/", "interval_seconds": 3600},
    )
    assert status == 201
    created_ids.append(body["id"])
    return body["id"]


def test_summary_shape_has_five_integer_counts():
    body = _summary()
    assert set(body.keys()) == KEYS
    for key in KEYS:
        assert isinstance(body[key], int)
        assert not isinstance(body[key], bool)


def test_summary_parts_add_up_to_total():
    body = _summary()
    assert body["up"] + body["down"] + body["unknown"] + body["paused"] == body["total"]


def test_summary_paused_monitor_counts_only_as_paused(created_ids):
    monitor_id = _create(created_ids)
    status, paused = _request("POST", f"/api/monitors/{monitor_id}/pause")
    assert status == 200
    assert paused["paused"] is True
    after_pause = _summary()

    status, _ = _request("POST", f"/api/monitors/{monitor_id}/resume")
    assert status == 200
    status, _ = _request("POST", f"/api/monitors/{monitor_id}/pause")
    assert status == 200
    again = _summary()

    assert again["total"] == after_pause["total"]
    assert again["paused"] == after_pause["paused"]
    assert again["up"] + again["down"] + again["unknown"] + again["paused"] == again["total"]


def test_summary_pausing_monitor_increases_paused_and_keeps_total(created_ids):
    monitor_id = _create(created_ids)
    before = _summary()
    status, body = _request("POST", f"/api/monitors/{monitor_id}/pause")
    assert status == 200
    assert body["paused"] is True
    after = _summary()

    assert after["total"] == before["total"]
    assert after["paused"] == before["paused"] + 1
    assert after["up"] + after["down"] + after["unknown"] + after["paused"] == after["total"]


def test_summary_adding_monitor_increases_total_by_one(created_ids):
    before = _summary()
    _create(created_ids)
    after = _summary()
    assert after["total"] == before["total"] + 1
