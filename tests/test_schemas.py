import pytest
from pydantic import ValidationError

from pulseboard.schemas import MonitorCreate


def make(**kw):
    data = {"name": "api", "url": "http://example.com"}
    data.update(kw)
    return MonitorCreate(**data)


def test_defaults():
    m = make()
    assert m.interval_seconds == 60
    assert m.timeout_seconds == 5


def test_name_is_stripped():
    assert make(name="  api  ").name == "api"


@pytest.mark.parametrize("name", ["", "   "])
def test_empty_name(name):
    with pytest.raises(ValidationError):
        make(name=name)


@pytest.mark.parametrize("field,value", [
    ("interval_seconds", 0), ("interval_seconds", 3601),
    ("timeout_seconds", 0), ("timeout_seconds", 31),
    ("interval_seconds", "x"), ("timeout_seconds", 1.5),
])
def test_out_of_range(field, value):
    with pytest.raises(ValidationError):
        make(**{field: value})


@pytest.mark.parametrize("field,value", [
    ("interval_seconds", 1), ("interval_seconds", 3600),
    ("timeout_seconds", 1), ("timeout_seconds", 30),
])
def test_range_bounds_ok(field, value):
    assert getattr(make(**{field: value}), field) == value


@pytest.mark.parametrize("url", [
    "", "example.com", "/path", "ftp://example.com", "http://", "https:///x",
    "http:example.com", "javascript:alert(1)", "http://a b.com",
    "http://host:notaport",
])
def test_bad_urls(url):
    with pytest.raises(ValidationError):
        make(url=url)


@pytest.mark.parametrize("url", [
    "http://example.com", "https://example.com/a?b=1",
    "http://127.0.0.1:8000", "http://localhost:8080/x",
    "http://192.168.1.10", "http://10.0.0.5:81", "http://[::1]:9000/",
])
def test_good_urls(url):
    assert make(url=url).url == url
