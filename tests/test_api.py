import time

import pytest
from fastapi.testclient import TestClient

from pulseboard.app import create_app
from tests.helpers import TargetServer


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "api.db"


@pytest.fixture
def client(db_path):
    app = create_app(db_path, run_scheduler=False)
    with TestClient(app) as c:
        yield c


@pytest.fixture
def store(client):
    return client.app.state.store


def make(client, name="Site", url="http://127.0.0.1:9/", **extra):
    resp = client.post("/api/monitors", json={"name": name, "url": url, **extra})
    assert resp.status_code == 201, resp.text
    return resp.json()


def fail(store, monitor_id, at):
    store.record_check(monitor_id, ok=False, status_code=None, duration_ms=1,
                       error="connection refused", at=at)


def ok(store, monitor_id, at):
    store.record_check(monitor_id, ok=True, status_code=200, duration_ms=1,
                       error=None, at=at)


# -- health / page ----------------------------------------------------------


def test_health(client):
    resp = client.get("/health")
    assert resp.status_code == 200
    assert resp.json() == {"status": "ok"}


def test_index_returns_html(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]


# -- create -----------------------------------------------------------------


def test_create_monitor_defaults(client):
    resp = client.post("/api/monitors", json={"name": "API", "url": "https://example.com"})
    assert resp.status_code == 201
    body = resp.json()
    assert body == {
        "id": body["id"],
        "name": "API",
        "url": "https://example.com",
        "interval_seconds": 60,
        "timeout_seconds": 5,
        "paused": False,
        "state": "unknown",
        "last_checked_at": None,
    }
    assert isinstance(body["id"], int)


def test_create_monitor_with_options_and_private_address(client):
    body = make(client, name="LAN", url="http://192.168.1.10:8080/health",
                interval_seconds=3600, timeout_seconds=30)
    assert body["interval_seconds"] == 3600
    assert body["timeout_seconds"] == 30


@pytest.mark.parametrize("name", ["site", "  SITE  ", "Site"])
def test_duplicate_name_returns_409(client, name):
    make(client, name="Site")
    resp = client.post("/api/monitors", json={"name": name, "url": "http://127.0.0.1/"})
    assert resp.status_code == 409
    assert isinstance(resp.json()["detail"], str)


@pytest.mark.parametrize(
    "payload",
    [
        {"name": "", "url": "http://a.example"},
        {"name": "   ", "url": "http://a.example"},
        {"url": "http://a.example"},
        {"name": "x"},
        {"name": "x", "url": "ftp://a.example"},
        {"name": "x", "url": "/relative/path"},
        {"name": "x", "url": "example.com"},
        {"name": "x", "url": "http://"},
        {"name": "x", "url": "http://a.example", "interval_seconds": 0},
        {"name": "x", "url": "http://a.example", "interval_seconds": 3601},
        {"name": "x", "url": "http://a.example", "timeout_seconds": 0},
        {"name": "x", "url": "http://a.example", "timeout_seconds": 31},
    ],
)
def test_invalid_create_returns_422_with_detail(client, payload):
    resp = client.post("/api/monitors", json=payload)
    assert resp.status_code == 422
    body = resp.json()
    assert isinstance(body["detail"], str) and body["detail"]


def test_non_json_body_returns_422(client):
    resp = client.post("/api/monitors", content=b"not json",
                       headers={"content-type": "application/json"})
    assert resp.status_code == 422
    assert "detail" in resp.json()


# -- read / delete ------------------------------------------------------------


def test_list_sorted_by_name_ignoring_case(client):
    for name in ["beta", "Alpha", "charlie", "Bravo"]:
        make(client, name=name)
    names = [m["name"] for m in client.get("/api/monitors").json()]
    assert names == ["Alpha", "beta", "Bravo", "charlie"]


def test_get_monitor_and_404(client):
    created = make(client)
    assert client.get(f"/api/monitors/{created['id']}").json() == created
    resp = client.get("/api/monitors/9999")
    assert resp.status_code == 404
    assert "detail" in resp.json()


def test_delete_removes_checks_and_incidents(client, store):
    m = make(client)
    fail(store, m["id"], "2027-03-01T09:00:00Z")
    fail(store, m["id"], "2027-03-01T09:01:00Z")
    assert len(client.get("/api/incidents").json()) == 1

    resp = client.delete(f"/api/monitors/{m['id']}")
    assert resp.status_code == 204
    assert resp.content == b""
    assert client.get(f"/api/monitors/{m['id']}").status_code == 404
    assert client.get("/api/incidents").json() == []
    assert store.list_checks(m["id"]) == []
    assert client.delete(f"/api/monitors/{m['id']}").status_code == 404


# -- checks -------------------------------------------------------------------


def test_checks_newest_first_with_limit(client, store):
    m = make(client)
    for i in range(60):
        ok(store, m["id"], f"2027-03-01T09:{i:02d}:00Z")
    checks = client.get(f"/api/monitors/{m['id']}/checks").json()
    assert len(checks) == 50
    assert checks[0]["at"] == "2027-03-01T09:59:00Z"
    assert [c["id"] for c in checks] == sorted((c["id"] for c in checks), reverse=True)
    assert set(checks[0]) == {"id", "monitor_id", "at", "ok", "status_code",
                              "duration_ms", "error"}

    limited = client.get(f"/api/monitors/{m['id']}/checks?limit=3").json()
    assert [c["at"] for c in limited] == [
        "2027-03-01T09:59:00Z", "2027-03-01T09:58:00Z", "2027-03-01T09:57:00Z"]
    assert len(client.get(f"/api/monitors/{m['id']}/checks?limit=100").json()) == 60


@pytest.mark.parametrize("limit", ["0", "101", "abc"])
def test_checks_invalid_limit_422(client, limit):
    m = make(client)
    resp = client.get(f"/api/monitors/{m['id']}/checks?limit={limit}")
    assert resp.status_code == 422
    assert "detail" in resp.json()


def test_checks_unknown_monitor_404(client):
    assert client.get("/api/monitors/42/checks").status_code == 404


# -- incidents ----------------------------------------------------------------


def test_incidents_newest_first_and_open_filter(client, store):
    a = make(client, name="A")
    b = make(client, name="B")
    fail(store, a["id"], "2027-03-01T09:00:00Z")
    fail(store, a["id"], "2027-03-01T09:01:00Z")
    ok(store, a["id"], "2027-03-01T09:02:00Z")
    fail(store, b["id"], "2027-03-01T10:00:00Z")
    fail(store, b["id"], "2027-03-01T10:01:00Z")

    incidents = client.get("/api/incidents").json()
    assert [(i["monitor_id"], i["started_at"], i["ended_at"]) for i in incidents] == [
        (b["id"], "2027-03-01T10:00:00Z", None),
        (a["id"], "2027-03-01T09:00:00Z", "2027-03-01T09:02:00Z"),
    ]
    open_only = client.get("/api/incidents?open=true").json()
    assert [i["monitor_id"] for i in open_only] == [b["id"]]
    assert len(client.get("/api/incidents?open=false").json()) == 2
    assert client.get(f"/api/monitors/{b['id']}").json()["state"] == "down"


# -- pause / resume / summary -------------------------------------------------


def test_pause_and_resume(client):
    m = make(client)
    resp = client.post(f"/api/monitors/{m['id']}/pause")
    assert resp.status_code == 200
    assert resp.json()["paused"] is True
    resp = client.post(f"/api/monitors/{m['id']}/resume")
    assert resp.status_code == 200
    assert resp.json()["paused"] is False
    assert client.post("/api/monitors/999/pause").status_code == 404
    assert client.post("/api/monitors/999/resume").status_code == 404


def test_summary_counts_add_up(client, store):
    assert client.get("/api/summary").json() == {
        "total": 0, "up": 0, "down": 0, "unknown": 0, "paused": 0}
    up = make(client, name="up")
    down = make(client, name="down")
    make(client, name="unknown")
    paused_up = make(client, name="paused")
    ok(store, up["id"], "2027-03-01T09:00:00Z")
    fail(store, down["id"], "2027-03-01T09:00:00Z")
    fail(store, down["id"], "2027-03-01T09:01:00Z")
    ok(store, paused_up["id"], "2027-03-01T09:00:00Z")
    client.post(f"/api/monitors/{paused_up['id']}/pause")

    summary = client.get("/api/summary").json()
    assert summary == {"total": 4, "up": 1, "down": 1, "unknown": 1, "paused": 1}
    assert summary["up"] + summary["down"] + summary["unknown"] + summary["paused"] == 4


# -- errors -------------------------------------------------------------------


def test_errors_are_json_with_detail(client):
    for resp in [
        client.get("/no/such/route"),
        client.put("/api/monitors"),
        client.get("/api/monitors/not-a-number"),
    ]:
        assert resp.status_code >= 400
        assert resp.headers["content-type"].startswith("application/json")
        assert "detail" in resp.json()


# -- persistence & scheduler wiring -----------------------------------------


def test_data_survives_restart(db_path):
    with TestClient(create_app(db_path, run_scheduler=False)) as c:
        m = make(c)
        fail(c.app.state.store, m["id"], "2027-03-01T09:00:00Z")
        fail(c.app.state.store, m["id"], "2027-03-01T09:01:00Z")
    with TestClient(create_app(db_path, run_scheduler=False)) as c:
        assert c.get(f"/api/monitors/{m['id']}").json()["state"] == "down"
        assert len(c.get("/api/incidents?open=true").json()) == 1
        assert len(c.get(f"/api/monitors/{m['id']}/checks").json()) == 2


def test_scheduler_checks_new_monitor_within_two_seconds(db_path):
    with TargetServer() as target:
        app = create_app(db_path, tick_seconds=0.2)
        with TestClient(app) as c:
            created = time.monotonic()
            m = make(c, url=target.url("/ok"))
            deadline = created + 2
            while time.monotonic() < deadline and not c.get(
                    f"/api/monitors/{m['id']}/checks").json():
                time.sleep(0.05)
            checks = c.get(f"/api/monitors/{m['id']}/checks").json()
            assert checks and checks[0]["ok"] is True
            assert c.get(f"/api/monitors/{m['id']}").json()["state"] == "up"


def test_pause_then_resume_within_one_tick_checks_again(db_path):
    with TargetServer() as target:
        # A tick far longer than the test: only wake()/forget() can trigger checks.
        app = create_app(db_path, tick_seconds=30)
        with TestClient(app) as c:
            m = make(c, url=target.url("/ok"), interval_seconds=3600)
            deadline = time.monotonic() + 2
            while time.monotonic() < deadline and target.hit_count("/ok") < 1:
                time.sleep(0.05)
            assert target.hit_count("/ok") == 1
            assert c.post(f"/api/monitors/{m['id']}/pause").status_code == 200
            resumed = time.monotonic()
            assert c.post(f"/api/monitors/{m['id']}/resume").status_code == 200
            while time.monotonic() < resumed + 2 and target.hit_count("/ok") < 2:
                time.sleep(0.05)
            assert target.hit_count("/ok") == 2
