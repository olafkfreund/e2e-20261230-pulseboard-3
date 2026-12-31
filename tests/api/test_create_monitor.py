import os

import pytest

if not os.environ.get("TFACTORY_TARGET_URL"):
    pytest.skip(
        "needs the running app: set TFACTORY_TARGET_URL", allow_module_level=True
    )

# AC#2: POST /api/monitors returns 201 with the monitor
# (defaults applied: paused false, state unknown, last_checked_at null).
import json
import urllib.error
import urllib.request
import uuid



def _request(method, path, payload=None):
    base_url = os.environ["TFACTORY_TARGET_URL"]
    data = json.dumps(payload).encode() if payload is not None else None
    req = urllib.request.Request(
        f"{base_url}{path}",
        data=data,
        headers={"Content-Type": "application/json"},
        method=method,
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read().decode()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as e:
        return e.code, None


@pytest.fixture
def created_ids():
    ids = []
    yield ids
    for monitor_id in ids:
        _request("DELETE", f"/api/monitors/{monitor_id}")


def test_create_monitor_defaults_returns_201_paused_false_state_unknown(created_ids):
    name = f"mon-{uuid.uuid4().hex}"
    status, body = _request(
        "POST",
        "/api/monitors",
        {"name": name, "url": "http://example.com"},
    )
    if isinstance(body, dict) and "id" in body:
        created_ids.append(body["id"])
    assert status == 201
    assert body["name"] == name
    assert body["paused"] is False
    assert body["state"] == "unknown"
    assert body["last_checked_at"] is None
