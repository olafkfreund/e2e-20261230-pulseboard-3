import threading

import pytest

from pulseboard.store import DuplicateNameError, Store


@pytest.fixture
def db_path(tmp_path):
    return tmp_path / "sub" / "pulse.db"


@pytest.fixture
def store(db_path):
    s = Store(db_path)
    yield s
    s.close()


def fail(store, mid, at):
    return store.record_check(mid, False, None, 10, "connection refused", at=at)


def ok(store, mid, at):
    return store.record_check(mid, True, 200, 10, None, at=at)


def test_database_file_created_when_missing(db_path):
    assert not db_path.exists()
    Store(db_path).close()
    assert db_path.exists()


def test_create_monitor_defaults(store):
    m = store.create_monitor("  Site  ", "http://127.0.0.1/")
    assert m == {
        "id": m["id"],
        "name": "Site",
        "url": "http://127.0.0.1/",
        "interval_seconds": 60,
        "timeout_seconds": 5,
        "paused": False,
        "state": "unknown",
        "last_checked_at": None,
    }
    assert store.get_monitor(m["id"]) == m


def test_duplicate_name_ignoring_case_and_spaces(store):
    store.create_monitor("Site", "http://a/")
    with pytest.raises(DuplicateNameError):
        store.create_monitor("  sITE ", "http://b/")
    assert len(store.list_monitors()) == 1


def test_list_sorted_case_insensitive(store):
    for name in ["beta", "Alpha", "gamma", "Delta"]:
        store.create_monitor(name, "http://x/")
    assert [m["name"] for m in store.list_monitors()] == [
        "Alpha", "beta", "Delta", "gamma",
    ]


def test_get_unknown_returns_none(store):
    assert store.get_monitor(999) is None
    assert store.set_paused(999, True) is None
    assert store.delete_monitor(999) is False
    assert store.record_check(999, True, 200, 1, None) is None


def test_single_failed_check_keeps_state(store):
    m = store.create_monitor("a", "http://x/")
    c = fail(store, m["id"], "2027-03-01T09:00:00Z")
    assert c["ok"] is False and c["status_code"] is None
    assert c["error"] == "connection refused"
    got = store.get_monitor(m["id"])
    assert got["state"] == "unknown"
    assert got["last_checked_at"] == "2027-03-01T09:00:00Z"
    ok(store, m["id"], "2027-03-01T09:01:00Z")
    fail(store, m["id"], "2027-03-01T09:02:00Z")
    assert store.get_monitor(m["id"])["state"] == "up"
    assert store.list_incidents() == []


def test_two_failures_go_down_with_one_incident(store):
    m = store.create_monitor("a", "http://x/")
    ok(store, m["id"], "2027-03-01T09:00:00Z")
    fail(store, m["id"], "2027-03-01T09:01:00Z")
    fail(store, m["id"], "2027-03-01T09:02:00Z")
    fail(store, m["id"], "2027-03-01T09:03:00Z")
    assert store.get_monitor(m["id"])["state"] == "down"
    incidents = store.list_incidents()
    assert len(incidents) == 1
    assert incidents[0]["started_at"] == "2027-03-01T09:01:00Z"
    assert incidents[0]["ended_at"] is None
    assert store.list_incidents(open_only=True) == incidents


def test_ok_check_sets_up_and_closes_incident(store):
    m = store.create_monitor("a", "http://x/")
    fail(store, m["id"], "2027-03-01T09:00:00Z")
    fail(store, m["id"], "2027-03-01T09:01:00Z")
    ok(store, m["id"], "2027-03-01T09:02:00Z")
    assert store.get_monitor(m["id"])["state"] == "up"
    [inc] = store.list_incidents()
    assert inc["started_at"] == "2027-03-01T09:00:00Z"
    assert inc["ended_at"] == "2027-03-01T09:02:00Z"
    assert store.list_incidents(open_only=True) == []
    # A new outage opens a new incident, listed first.
    fail(store, m["id"], "2027-03-01T10:00:00Z")
    fail(store, m["id"], "2027-03-01T10:01:00Z")
    incidents = store.list_incidents()
    assert [i["started_at"] for i in incidents] == [
        "2027-03-01T10:00:00Z", "2027-03-01T09:00:00Z",
    ]


def test_checks_newest_first_with_limit(store):
    m = store.create_monitor("a", "http://x/")
    for i in range(5):
        ok(store, m["id"], f"2027-03-01T09:0{i}:00Z")
    checks = store.list_checks(m["id"], limit=3)
    assert [c["at"] for c in checks] == [
        "2027-03-01T09:04:00Z", "2027-03-01T09:03:00Z", "2027-03-01T09:02:00Z",
    ]
    assert len(store.list_checks(m["id"])) == 5


def test_delete_removes_checks_and_incidents(store):
    m = store.create_monitor("a", "http://x/")
    other = store.create_monitor("b", "http://y/")
    for mid in (m["id"], other["id"]):
        fail(store, mid, "2027-03-01T09:00:00Z")
        fail(store, mid, "2027-03-01T09:01:00Z")
    assert store.delete_monitor(m["id"]) is True
    assert store.get_monitor(m["id"]) is None
    assert store.list_checks(m["id"]) == []
    assert [i["monitor_id"] for i in store.list_incidents()] == [other["id"]]
    # The name is free again.
    store.create_monitor("A", "http://x/")


def test_pause_resume(store):
    m = store.create_monitor("a", "http://x/")
    assert store.set_paused(m["id"], True)["paused"] is True
    assert store.set_paused(m["id"], False)["paused"] is False


def test_summary_adds_up(store):
    up = store.create_monitor("up", "http://x/")
    down = store.create_monitor("down", "http://x/")
    store.create_monitor("unknown", "http://x/")
    paused_down = store.create_monitor("paused", "http://x/")
    ok(store, up["id"], "2027-03-01T09:00:00Z")
    for mid in (down["id"], paused_down["id"]):
        fail(store, mid, "2027-03-01T09:00:00Z")
        fail(store, mid, "2027-03-01T09:01:00Z")
    store.set_paused(paused_down["id"], True)
    s = store.summary()
    assert s == {"total": 4, "up": 1, "down": 1, "unknown": 1, "paused": 1}
    assert s["up"] + s["down"] + s["unknown"] + s["paused"] == s["total"]


def test_summary_empty(store):
    assert store.summary() == {
        "total": 0, "up": 0, "down": 0, "unknown": 0, "paused": 0,
    }


def test_data_and_open_incident_survive_reopen(db_path):
    s = Store(db_path)
    m = s.create_monitor("a", "http://x/", interval_seconds=10, timeout_seconds=2)
    fail(s, m["id"], "2027-03-01T09:00:00Z")
    fail(s, m["id"], "2027-03-01T09:01:00Z")
    s.close()

    s = Store(db_path)
    try:
        got = s.get_monitor(m["id"])
        assert got["state"] == "down"
        assert got["interval_seconds"] == 10 and got["timeout_seconds"] == 2
        assert len(s.list_checks(m["id"])) == 2
        assert len(s.list_incidents(open_only=True)) == 1
        # Still failing after restart: no second incident.
        fail(s, m["id"], "2027-03-01T09:02:00Z")
        assert len(s.list_incidents()) == 1
        ok(s, m["id"], "2027-03-01T09:03:00Z")
        [inc] = s.list_incidents()
        assert inc["started_at"] == "2027-03-01T09:00:00Z"
        assert inc["ended_at"] == "2027-03-01T09:03:00Z"
    finally:
        s.close()


def test_record_check_defaults_time(store):
    m = store.create_monitor("a", "http://x/")
    c = store.record_check(m["id"], True, 204, 3, None)
    assert c["at"].endswith("Z") and len(c["at"]) == 20


def test_concurrent_writes_from_threads(store):
    monitors = [store.create_monitor(f"m{i}", "http://x/") for i in range(4)]

    def work(mid):
        for i in range(25):
            store.record_check(mid, i % 2 == 0, 200, 1, None)

    threads = [threading.Thread(target=work, args=(m["id"],)) for m in monitors]
    for t in threads:
        t.start()
    for t in threads:
        t.join()
    for m in monitors:
        assert len(store.list_checks(m["id"], limit=100)) == 25
