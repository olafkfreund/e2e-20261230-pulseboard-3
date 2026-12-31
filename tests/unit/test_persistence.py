# Criterion (AC#11): data persists; open incident stays open, no second one opens.
# Reopening the same DB file must retain stored data, and an incident that is
# open before the restart must remain open afterwards with no second incident.

from pulseboard.store import Store


def _open(db_path):
    return Store(str(db_path))


def _fail(store, monitor_id):
    store.record_check(monitor_id, False, None, 10, "boom")


def test_store_reopen_same_file_keeps_monitor(tmp_path):
    db = tmp_path / "pulseboard.db"
    store = _open(db)
    store.create_monitor("example", "https://example.com")
    assert len(store.list_monitors()) == 1
    store.close()

    reopened = _open(db)
    try:
        assert len(reopened.list_monitors()) == 1
    finally:
        reopened.close()


def test_store_reopen_open_incident_stays_open_without_second(tmp_path):
    db = tmp_path / "pulseboard.db"
    store = _open(db)
    monitor = store.create_monitor("example", "https://example.com")
    monitor_id = monitor["id"]
    _fail(store, monitor_id)
    _fail(store, monitor_id)
    assert len(store.list_incidents()) == 1
    store.close()

    reopened = _open(db)
    try:
        incidents = reopened.list_incidents()
        assert len(incidents) == 1
        assert incidents[0]["ended_at"] is None

        # A further failure after restart must not open a second incident.
        _fail(reopened, monitor_id)
        assert len(reopened.list_incidents()) == 1
    finally:
        reopened.close()
