# Criterion (AC#2): monitor name uniqueness is enforced ignoring case and outer
# spaces — Store.create_monitor raises DuplicateNameError for names equal
# ignoring case and outer spaces.
import pytest

from pulseboard.store import DuplicateNameError, Store


@pytest.fixture
def store():
    return Store(":memory:")


def _create(store, name):
    return store.create_monitor(name=name, url="http://example.com")


@pytest.mark.parametrize(
    "first,second",
    [
        ("Web", "web"),
        ("web", "WEB"),
        ("web", "  web  "),
        ("Web", "  wEb "),
    ],
    ids=["case", "upper", "outer-spaces", "case-and-spaces"],
)
def test_create_monitor_equivalent_name_raises_duplicate_name_error(store, first, second):
    _create(store, first)
    with pytest.raises(DuplicateNameError):
        _create(store, second)


def test_create_monitor_distinct_name_does_not_raise(store):
    _create(store, "web")
    _create(store, "api")
