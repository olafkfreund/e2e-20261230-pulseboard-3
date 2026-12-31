import os

import pytest

if not os.environ.get("TFACTORY_TARGET_URL"):
    pytest.skip(
        "needs the running app: set TFACTORY_TARGET_URL", allow_module_level=True
    )

# Criterion (AC#3): list sorted by name, get one, 404, delete 204.
# GET /api/monitors returns all monitors as a list sorted by name, ignoring case.
# GET /api/monitors/{id} returns one, and 404 for an unknown id.
# DELETE /api/monitors/{id} returns 204.
import json
import urllib.error
import urllib.request
import uuid



def _base():
    return os.environ["TFACTORY_TARGET_URL"]


def _call(method, path, body=None):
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
            return err.code, (json.loads(raw) if raw else None)
        except ValueError:
            return err.code, raw


@pytest.fixture
def created():
    ids = []

    def make(name):
        status, mon = _call(
            "POST",
            "/api/monitors",
            {"name": name, "url": "http://127.0.0.1:9/"},
        )
        assert status == 201
        ids.append(mon["id"])
        return mon

    yield make
    for mid in ids:
        _call("DELETE", f"/api/monitors/{mid}")


def test_list_monitors_sorted_by_name_ignoring_case(created):
    tag = uuid.uuid4().hex[:8]
    names = [f"{tag}-b", f"{tag}-A", f"{tag}-c", f"{tag}-B2"]
    for n in names:
        created(n)
    status, body = _call("GET", "/api/monitors")
    assert status == 200
    mine = [m["name"] for m in body if m["name"].startswith(tag)]
    assert mine == [f"{tag}-A", f"{tag}-b", f"{tag}-B2", f"{tag}-c"]


def test_list_monitors_whole_list_sorted_ignoring_case(created):
    tag = uuid.uuid4().hex[:8]
    created(f"{tag}-z")
    created(f"{tag}-Y")
    status, body = _call("GET", "/api/monitors")
    assert status == 200
    keys = [m["name"].lower() for m in body]
    assert keys == sorted(keys)


def test_get_monitor_by_id_returns_it(created):
    name = f"get-{uuid.uuid4().hex[:8]}"
    mon = created(name)
    status, body = _call("GET", f"/api/monitors/{mon['id']}")
    assert status == 200
    assert body["id"] == mon["id"]
    assert body["name"] == name


def test_get_monitor_unknown_id_returns_404():
    status, body = _call("GET", "/api/monitors/999999999")
    assert status == 404
    assert "detail" in body


def test_delete_monitor_returns_204_and_removes_it():
    name = f"del-{uuid.uuid4().hex[:8]}"
    status, mon = _call(
        "POST", "/api/monitors", {"name": name, "url": "http://127.0.0.1:9/"}
    )
    assert status == 201
    status, _ = _call("DELETE", f"/api/monitors/{mon['id']}")
    assert status == 204
    status, _ = _call("GET", f"/api/monitors/{mon['id']}")
    assert status == 404
