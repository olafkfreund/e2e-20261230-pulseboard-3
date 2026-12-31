# AC#7: one incident opens with started_at of first failed check; next ok ends it
# Target: pulseboard/store.py::Store.record_check
import pytest

from pulseboard.store import Store

T0 = "2027-03-01T09:00:00Z"
T1 = "2027-03-01T09:01:00Z"
T2 = "2027-03-01T09:02:00Z"
T3 = "2027-03-01T09:03:00Z"


@pytest.fixture
def store(tmp_path):
    with Store(tmp_path / "pulseboard.db") as s:
        yield s


def _make_monitor(store):
    return store.create_monitor(name="m", url="http://example.test")["id"]


def _down(store, mid, at):
    store.record_check(mid, ok=False, status_code=500, duration_ms=10, error="boom", at=at)


def _ok(store, mid, at):
    store.record_check(mid, ok=True, status_code=200, duration_ms=10, error=None, at=at)


def test_record_check_first_down_opens_incident_with_started_at_of_first_failure(store):
    mid = _make_monitor(store)
    _down(store, mid, T0)
    _down(store, mid, T1)
    incidents = store.list_incidents()
    assert len(incidents) == 1
    assert incidents[0]["started_at"] == T0


def test_record_check_consecutive_downs_never_two_open_incidents(store):
    mid = _make_monitor(store)
    for t in (T0, T1, T2):
        _down(store, mid, t)
    assert len(store.list_incidents(open_only=True)) == 1
    assert len(store.list_incidents()) == 1


def test_record_check_ok_after_down_closes_incident(store):
    mid = _make_monitor(store)
    _down(store, mid, T0)
    _down(store, mid, T1)
    _ok(store, mid, T2)
    incidents = store.list_incidents()
    assert len(incidents) == 1
    assert incidents[0]["ended_at"] == T2
    assert store.list_incidents(open_only=True) == []


def test_record_check_ok_without_prior_down_creates_no_incident(store):
    mid = _make_monitor(store)
    _ok(store, mid, T0)
    assert store.list_incidents() == []
