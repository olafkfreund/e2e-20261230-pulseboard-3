# Criterion (AC#3): DELETE also removes the checks and incidents of the monitor.
# Verify Store.delete_monitor removes the monitor's checks and incidents.
import pytest

from pulseboard.store import Store


@pytest.fixture
def store(tmp_path):
    return Store(str(tmp_path / "pulseboard.db"))


def _create_monitor(store, name):
    return store.create_monitor(name=name, url="http://example.com", interval_seconds=60)


def _id_of(monitor):
    return monitor["id"]


def test_delete_monitor_removes_checks(store):
    monitor_id = _id_of(_create_monitor(store, "m1"))
    store.record_check(monitor_id, ok=True, status_code=200, duration_ms=10, error=None)
    store.record_check(monitor_id, ok=False, status_code=500, duration_ms=20, error=None)

    store.delete_monitor(monitor_id)

    assert list(store.list_checks(monitor_id)) == []


def test_delete_monitor_removes_incidents(store):
    monitor_id = _id_of(_create_monitor(store, "m2"))
    store.record_check(monitor_id, ok=False, status_code=500, duration_ms=10, error="x")
    store.record_check(monitor_id, ok=False, status_code=500, duration_ms=10, error="x")
    assert len(store.list_incidents()) == 1

    store.delete_monitor(monitor_id)

    assert store.list_incidents() == []


def test_delete_monitor_keeps_other_monitors_checks(store):
    deleted_id = _id_of(_create_monitor(store, "m3"))
    other_id = _id_of(_create_monitor(store, "m4"))
    store.record_check(deleted_id, ok=True, status_code=200, duration_ms=10, error=None)
    store.record_check(other_id, ok=True, status_code=200, duration_ms=10, error=None)

    store.delete_monitor(deleted_id)

    assert len(list(store.list_checks(other_id))) == 1
