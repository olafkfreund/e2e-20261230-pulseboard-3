"""Tests for the web page served at ``/`` and its static assets."""

import re

import pytest
from fastapi.testclient import TestClient

from pulseboard.app import STATIC_DIR, create_app


@pytest.fixture
def client(tmp_path):
    app = create_app(tmp_path / "ui.db", run_scheduler=False)
    with TestClient(app) as c:
        yield c


@pytest.fixture
def page(client):
    resp = client.get("/")
    assert resp.status_code == 200
    assert "text/html" in resp.headers["content-type"]
    return resp.text


@pytest.fixture
def script():
    return (STATIC_DIR / "app.js").read_text(encoding="utf-8")


def test_page_is_the_real_ui(page):
    assert "<title>Pulseboard</title>" in page
    assert 'id="add-form"' in page
    assert 'id="monitor-rows"' in page
    assert 'id="incident-list"' in page
    assert 'id="error"' in page


def test_page_loads_only_local_assets(page):
    srcs = re.findall(r'(?:src|href)="([^"]+)"', page)
    assert "/static/app.js" in srcs
    assert "/static/style.css" in srcs
    for src in srcs:
        assert not re.match(r"^(https?:)?//", src), src


def test_static_assets_are_served(client):
    js = client.get("/static/app.js")
    assert js.status_code == 200
    assert "javascript" in js.headers["content-type"]
    css = client.get("/static/style.css")
    assert css.status_code == 200
    assert "text/css" in css.headers["content-type"]


def test_form_has_monitor_fields(page):
    for field in ("name", "url", "interval_seconds", "timeout_seconds"):
        assert f'name="{field}"' in page


def test_script_uses_all_needed_endpoints(script):
    for fragment in (
        '"/api/monitors"',
        '"/api/incidents?open=true"',
        '"/api/summary"',
        '"/pause"',
        '"/resume"',
        '"DELETE"',
    ):
        assert fragment in script, fragment


def test_script_refreshes_at_least_every_five_seconds(script):
    match = re.search(r"REFRESH_MS\s*=\s*(\d+)", script)
    assert match is not None
    assert 0 < int(match.group(1)) <= 5000
    assert "setInterval(refresh, REFRESH_MS)" in script


def test_script_shows_error_detail(script):
    assert "data.detail" in script
    assert "showError(" in script


def test_script_never_renders_html(script):
    for sink in ("innerHTML", "outerHTML", "insertAdjacentHTML", "document.write", "eval("):
        assert sink not in script, sink
    assert "textContent" in script


def test_hostile_name_is_returned_verbatim_as_json(client):
    name = "<img src=x onerror=alert(1)>"
    resp = client.post("/api/monitors", json={"name": name, "url": "http://127.0.0.1:9/"})
    assert resp.status_code == 201
    listed = client.get("/api/monitors")
    assert listed.headers["content-type"].startswith("application/json")
    assert listed.json()[0]["name"] == name
    assert name not in client.get("/").text


def test_refused_request_has_detail_for_the_page(client):
    client.post("/api/monitors", json={"name": "Site", "url": "http://127.0.0.1:9/"})
    dup = client.post("/api/monitors", json={"name": " site ", "url": "http://127.0.0.1:9/"})
    assert dup.status_code == 409
    assert isinstance(dup.json()["detail"], str) and dup.json()["detail"]
    bad = client.post("/api/monitors", json={"name": "X", "url": "ftp://host/"})
    assert bad.status_code == 422
    assert isinstance(bad.json()["detail"], str) and bad.json()["detail"]
