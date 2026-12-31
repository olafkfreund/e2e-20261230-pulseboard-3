import os

import pytest

if not os.environ.get("TFACTORY_TARGET_URL"):
    pytest.skip(
        "needs the running app: set TFACTORY_TARGET_URL", allow_module_level=True
    )

# AC#7: GET /api/incidents newest first; open=true only open
# (When a monitor becomes `down`, one incident opens. The next ok check ends it.
# `GET /api/incidents` returns all incidents, newest first. With `open=true` it
# returns only the open ones.)

import json
import threading
import urllib.error
import urllib.request
import uuid
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


POLL_INTERVAL = 0.25
POLL_ATTEMPTS = 80


class _Upstream(ThreadingHTTPServer):
    """Per-fixture upstream; the status per path lives on the instance."""

    daemon_threads = True

    def __init__(self):
        super().__init__(("127.0.0.1", 0), _Handler)
        self.status_by_path = {}


class _Handler(BaseHTTPRequestHandler):
    def do_GET(self):
        code = self.server.status_by_path.get(self.path, 200)
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.end_headers()

    def log_message(self, *args):
        pass


@pytest.fixture
def upstream():
    server = _Upstream()
    thread = threading.Thread(target=server.serve_forever, daemon=True)
    thread.start()
    yield server
    server.shutdown()
    server.server_close()
    thread.join()


def _call(method, path, body=None):
    base_url = os.environ["TFACTORY_TARGET_URL"]
    data = json.dumps(body).encode() if body is not None else None
    req = urllib.request.Request(
        base_url + path,
        data=data,
        method=method,
        headers={"Content-Type": "application/json"},
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            raw = resp.read()
            return resp.status, (json.loads(raw) if raw else None)
    except urllib.error.HTTPError as exc:
        raw = exc.read()
        return exc.code, (json.loads(raw) if raw else None)


@pytest.fixture
def make_monitor(upstream):
    created = []

    def _make(path):
        upstream.status_by_path[path] = 500
        status, mon = _call(
            "POST",
            "/api/monitors",
            {
                "name": f"inc-{uuid.uuid4().hex}",
                "url": f"http://127.0.0.1:{upstream.server_address[1]}{path}",
                "interval_seconds": 1,
                "timeout_seconds": 2,
            },
        )
        assert status == 201
        created.append(mon["id"])
        return mon

    yield _make
    for mid in created:
        _call("DELETE", f"/api/monitors/{mid}")


def _incidents_of(monitor_id, query=""):
    status, items = _call("GET", "/api/incidents" + query)
    assert status == 200
    return items, [i for i in items if i["monitor_id"] == monitor_id]


def _wait_for(predicate):
    """Bounded attempt-count polling; the scheduler runs in the SUT process."""
    pause = threading.Event()
    for _ in range(POLL_ATTEMPTS):
        value = predicate()
        if value:
            return value
        pause.wait(POLL_INTERVAL)
    return None


def test_incidents_list_all_returns_newest_first(make_monitor):
    first = make_monitor(f"/{uuid.uuid4().hex}")
    assert _wait_for(lambda: _incidents_of(first["id"])[1]), "first incident"
    second = make_monitor(f"/{uuid.uuid4().hex}")
    assert _wait_for(lambda: _incidents_of(second["id"])[1]), "second incident"

    items, _ = _incidents_of(first["id"])
    ids = [i["monitor_id"] for i in items]
    assert ids.index(second["id"]) < ids.index(first["id"])
    started = [i["started_at"] for i in items]
    assert started == sorted(started, reverse=True)


def test_incidents_open_true_returns_only_open_incidents(make_monitor, upstream):
    still_down_path = f"/{uuid.uuid4().hex}"
    recovered_path = f"/{uuid.uuid4().hex}"
    still_down = make_monitor(still_down_path)
    recovered = make_monitor(recovered_path)

    assert _wait_for(lambda: _incidents_of(still_down["id"])[1]), "open incident"
    assert _wait_for(lambda: _incidents_of(recovered["id"])[1]), "to-be-closed"

    upstream.status_by_path[recovered_path] = 200
    assert _wait_for(
        lambda: [
            i for i in _incidents_of(recovered["id"])[1] if i["ended_at"] is not None
        ]
    ), "incident should end after an ok check"

    items, _ = _incidents_of(still_down["id"], "?open=true")
    assert all(i["ended_at"] is None for i in items)
    open_monitor_ids = {i["monitor_id"] for i in items}
    assert still_down["id"] in open_monitor_ids
    assert recovered["id"] not in open_monitor_ids
