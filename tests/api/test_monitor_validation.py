import os

import pytest

if not os.environ.get("TFACTORY_TARGET_URL"):
    pytest.skip(
        "needs the running app: set TFACTORY_TARGET_URL", allow_module_level=True
    )

# AC#2: duplicate name returns 409 (ignoring case and outer spaces); empty name,
# out-of-range number, non-http url returns 422 with a JSON `detail` field.
import json
import urllib.error
import urllib.request
import uuid



def _post(payload):
    base_url = os.environ["TFACTORY_TARGET_URL"]
    req = urllib.request.Request(
        f"{base_url}/api/monitors",
        data=json.dumps(payload).encode(),
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=10) as resp:
            return resp.status, json.loads(resp.read() or b"null")
    except urllib.error.HTTPError as exc:
        body = exc.read()
        try:
            return exc.code, json.loads(body)
        except ValueError:
            return exc.code, None


def _delete(monitor_id):
    base_url = os.environ["TFACTORY_TARGET_URL"]
    req = urllib.request.Request(
        f"{base_url}/api/monitors/{monitor_id}", method="DELETE"
    )
    try:
        urllib.request.urlopen(req, timeout=10).close()
    except urllib.error.HTTPError:
        pass


@pytest.fixture
def created():
    ids = []
    yield ids
    for monitor_id in ids:
        _delete(monitor_id)


def _unique_name():
    return f"mon-{uuid.uuid4().hex}"


URL = "http://127.0.0.1:9/"


@pytest.mark.parametrize(
    "variant",
    [
        pytest.param(lambda n: n, id="same"),
        pytest.param(lambda n: n.upper(), id="upper-case"),
        pytest.param(lambda n: f"  {n}  ", id="outer-spaces"),
        pytest.param(lambda n: f"  {n.upper()} ", id="case-and-spaces"),
    ],
)
def test_create_monitor_duplicate_name_returns_409(created, variant):
    name = _unique_name()
    status, body = _post({"name": name, "url": URL})
    assert status == 201
    created.append(body["id"])

    status2, body2 = _post({"name": variant(name), "url": URL})
    if status2 == 201:
        created.append(body2["id"])
    assert status2 == 409
    assert "detail" in body2


def test_create_monitor_empty_name_returns_422():
    status, body = _post({"name": "", "url": URL})
    assert status == 422
    assert "detail" in body


@pytest.mark.parametrize(
    "field,value",
    [
        pytest.param("interval_seconds", 0, id="interval-0"),
        pytest.param("interval_seconds", 3601, id="interval-3601"),
        pytest.param("timeout_seconds", 0, id="timeout-0"),
        pytest.param("timeout_seconds", 31, id="timeout-31"),
    ],
)
def test_create_monitor_number_out_of_range_returns_422(created, field, value):
    payload = {"name": _unique_name(), "url": URL, field: value}
    status, body = _post(payload)
    if status == 201:
        created.append(body["id"])
    assert status == 422
    assert "detail" in body


@pytest.mark.parametrize(
    "bad_url",
    [
        pytest.param("ftp://example.com/", id="ftp"),
        pytest.param("example.com", id="no-scheme"),
        pytest.param("/relative/path", id="relative"),
        pytest.param("http://", id="no-host"),
    ],
)
def test_create_monitor_non_http_url_returns_422(created, bad_url):
    status, body = _post({"name": _unique_name(), "url": bad_url})
    if status == 201:
        created.append(body["id"])
    assert status == 422
    assert "detail" in body
