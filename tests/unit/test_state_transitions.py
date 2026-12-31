# AC#6: ok sets up; two failed in a row set down; single failure no change
import pytest

from pulseboard.store import Store


@pytest.fixture
def store(tmp_path):
    with Store(str(tmp_path / "pulseboard.db")) as s:
        yield s


@pytest.fixture
def monitor_id(store):
    return store.create_monitor("example", "http://example.test")["id"]


def _check(store, monitor_id, ok):
    if ok:
        store.record_check(monitor_id, True, 200, 10, None)
    else:
        store.record_check(monitor_id, False, None, 10, "boom")


def _state(store, monitor_id):
    return store.get_monitor(monitor_id)["state"]


def test_record_check_ok_sets_state_up(store, monitor_id):
    _check(store, monitor_id, True)
    assert _state(store, monitor_id) == "up"


def test_record_check_two_consecutive_failures_set_state_down(store, monitor_id):
    _check(store, monitor_id, False)
    _check(store, monitor_id, False)
    assert _state(store, monitor_id) == "down"


def test_record_check_single_failure_leaves_state_unchanged(store, monitor_id):
    _check(store, monitor_id, True)
    _check(store, monitor_id, False)
    assert _state(store, monitor_id) == "up"


def test_record_check_failure_ok_failure_does_not_set_down(store, monitor_id):
    _check(store, monitor_id, False)
    _check(store, monitor_id, True)
    _check(store, monitor_id, False)
    assert _state(store, monitor_id) == "up"


def test_record_check_ok_after_down_sets_state_up(store, monitor_id):
    _check(store, monitor_id, False)
    _check(store, monitor_id, False)
    _check(store, monitor_id, True)
    assert _state(store, monitor_id) == "up"
