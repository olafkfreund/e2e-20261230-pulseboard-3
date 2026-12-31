import os

import pytest

if not os.environ.get("TFACTORY_TARGET_URL"):
    pytest.skip(
        "needs the running app: set TFACTORY_TARGET_URL", allow_module_level=True
    )

# AC#9: pause and resume return 200 with the monitor
# `POST /api/monitors/{id}/pause` and `POST /api/monitors/{id}/resume` return
# 200 with the monitor; the paused flag toggles; unknown id returns 404.
import json
import urllib.error
import urllib.request
import uuid



def _base_url():
    return os.environ["TFACTORY_TARGET_URL"]


def _request(method, path, body=None):
    data = None
    headers = {}
    if body is not None:
        data = json.dumps(body).encode()
        headers["Content-Type"] = "application/json"
    req = urllib.request.Request(
        _base_url() + path, data=data, method=method, headers=headers
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        try:
            payload = json.loads(raw) if raw else None
        except ValueError:
            payload = None
        return exc.code, payload


@pytest.fixture
def monitor():
    name = f"pause-{uuid.uuid4().hex}"
    status, created = _request(
        "POST",
        "/api/monitors",
        {"name": name, "url": f"{_base_url()}/health", "interval_seconds": 3600},
    )
    assert status == 201
    yield created
    _request("DELETE", f"/api/monitors/{created['id']}")


def test_pause_existing_monitor_returns_200_with_paused_true(monitor):
    status, body = _request("POST", f"/api/monitors/{monitor['id']}/pause")
    assert status == 200
    assert body["id"] == monitor["id"]
    assert body["paused"] is True


def test_resume_paused_monitor_returns_200_with_paused_false(monitor):
    _request("POST", f"/api/monitors/{monitor['id']}/pause")
    status, body = _request("POST", f"/api/monitors/{monitor['id']}/resume")
    assert status == 200
    assert body["id"] == monitor["id"]
    assert body["paused"] is False


def test_pause_then_get_monitor_reflects_paused_flag(monitor):
    _request("POST", f"/api/monitors/{monitor['id']}/pause")
    status, body = _request("GET", f"/api/monitors/{monitor['id']}")
    assert status == 200
    assert body["paused"] is True


def test_pause_unknown_monitor_returns_404_with_detail():
    status, body = _request("POST", "/api/monitors/999999999/pause")
    assert status == 404
    assert "detail" in body


def test_resume_unknown_monitor_returns_404_with_detail():
    status, body = _request("POST", "/api/monitors/999999999/resume")
    assert status == 404
    assert "detail" in body
