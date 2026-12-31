"""End-to-end tests against a real ``python -m pulseboard`` process.

Each test starts the service as a subprocess on a free port on 127.0.0.1 and
talks to it over HTTP, while the monitored addresses are local test servers.
Nothing leaves the machine.
"""

from __future__ import annotations

import itertools
import os
import signal
import socket
import subprocess
import sys
import threading
import time
from collections import deque
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Self

import httpx
import pytest

from tests.helpers import TargetServer, free_port, wait_until

REPO_ROOT = Path(__file__).resolve().parents[2]
STARTUP_TIMEOUT = 15.0


class LiveService:
    """A Pulseboard process started with the real command line."""

    def __init__(self, db_path: Path, log_path: Path, host: str | None = "127.0.0.1") -> None:
        self.db_path = db_path
        self.log_path = log_path
        self.host = host
        self.port = free_port()
        self._process: subprocess.Popen[bytes] | None = None
        self._log = None

    @property
    def base_url(self) -> str:
        return f"http://127.0.0.1:{self.port}"

    def _log_text(self) -> str:
        try:
            return self.log_path.read_text(errors="replace")
        except OSError:
            return ""

    def start(self) -> LiveService:
        cmd = [sys.executable, "-m", "pulseboard", "--port", str(self.port), "--db", str(self.db_path)]
        if self.host is not None:
            cmd[3:3] = ["--host", self.host]
        env = dict(os.environ)
        env["PYTHONPATH"] = os.pathsep.join(filter(None, [str(REPO_ROOT), env.get("PYTHONPATH")]))
        self._log = open(self.log_path, "ab")  # noqa: SIM115 - closed in stop()
        self._process = subprocess.Popen(
            cmd, cwd=REPO_ROOT, env=env, stdout=self._log, stderr=subprocess.STDOUT
        )

        def healthy() -> bool:
            if self._process is not None and self._process.poll() is not None:
                return True  # exited; reported below
            try:
                return httpx.get(f"{self.base_url}/health", timeout=1).status_code == 200
            except httpx.HTTPError:
                return False

        wait_until(healthy, timeout=STARTUP_TIMEOUT, interval=0.1)
        if self._process.poll() is not None or not healthy():
            self.stop()
            pytest.fail(f"service did not start; log:\n{self._log_text()}")
        return self

    def stop(self) -> None:
        process, self._process = self._process, None
        if process is not None and process.poll() is None:
            process.send_signal(signal.SIGINT if os.name != "nt" else signal.SIGTERM)
            try:
                process.wait(timeout=10)
            except subprocess.TimeoutExpired:
                process.kill()
                process.wait(timeout=5)
        if self._log is not None:
            self._log.close()
            self._log = None

    def __enter__(self) -> Self:
        return self.start()

    def __exit__(self, *exc_info: object) -> None:
        self.stop()

    # -- HTTP helpers ------------------------------------------------------

    def get(self, path: str, **kwargs) -> httpx.Response:
        return httpx.get(f"{self.base_url}{path}", timeout=5, **kwargs)

    def post(self, path: str, **kwargs) -> httpx.Response:
        return httpx.post(f"{self.base_url}{path}", timeout=5, **kwargs)

    def create_monitor(self, name: str, url: str, **fields) -> dict:
        response = self.post("/api/monitors", json={"name": name, "url": url, **fields})
        assert response.status_code == 201, response.text
        return response.json()

    def monitor(self, monitor_id: int) -> dict:
        response = self.get(f"/api/monitors/{monitor_id}")
        assert response.status_code == 200, response.text
        return response.json()

    def checks(self, monitor_id: int, limit: int = 100) -> list[dict]:
        response = self.get(f"/api/monitors/{monitor_id}/checks", params={"limit": limit})
        assert response.status_code == 200, response.text
        return response.json()

    def incidents(self, open_only: bool = False) -> list[dict]:
        params = {"open": "true"} if open_only else {}
        response = self.get("/api/incidents", params=params)
        assert response.status_code == 200, response.text
        return response.json()


class _FlipHandler(BaseHTTPRequestHandler):
    server: FlipServer

    def log_message(self, format: str, *args: object) -> None:
        return

    def do_GET(self) -> None:
        status = self.server.next_status()
        try:
            self.send_response(status)
            self.send_header("Content-Length", "0")
            self.end_headers()
        except (BrokenPipeError, ConnectionResetError):
            pass


class FlipServer(ThreadingHTTPServer):
    """A server whose response status the test can change at any time.

    ``status`` is the default answer; ``queue(...)`` makes the next requests
    answer with the given statuses first. Every request is counted.
    """

    daemon_threads = True
    allow_reuse_address = True

    def __init__(self, status: int = 200) -> None:
        super().__init__(("127.0.0.1", 0), _FlipHandler)
        self._lock = threading.Lock()
        self._queued: deque[int] = deque()
        self._status = status
        self.requests = 0
        self._thread = threading.Thread(target=self.serve_forever, daemon=True)

    def next_status(self) -> int:
        with self._lock:
            self.requests += 1
            return self._queued.popleft() if self._queued else self._status

    def set_status(self, status: int) -> None:
        with self._lock:
            self._status = status

    def queue(self, *statuses: int) -> None:
        with self._lock:
            self._queued.extend(statuses)

    @property
    def url(self) -> str:
        return f"http://127.0.0.1:{self.server_address[1]}/"

    def __enter__(self) -> Self:
        self._thread.start()
        return self

    def __exit__(self, *exc_info: object) -> None:
        self.shutdown()
        self.server_close()
        self._thread.join(timeout=5)


@pytest.fixture
def target():
    with TargetServer() as server:
        yield server


@pytest.fixture
def service(tmp_path):
    with LiveService(tmp_path / "pulse.db", tmp_path / "service.log") as live:
        yield live


# -- AC#4 / AC#5: background checks ------------------------------------------


def test_first_check_within_two_seconds_then_every_interval(service, target):
    created = time.monotonic()
    service.create_monitor("Fast", target.url("/ok"), interval_seconds=1)
    assert wait_until(lambda: target.hit_count("/ok") >= 1, timeout=2)
    assert target.hits("/ok")[0] - created < 2
    assert wait_until(lambda: target.hit_count("/ok") >= 4, timeout=6)
    gaps = [b - a for a, b in itertools.pairwise(target.hits("/ok")[:4])]
    assert all(0.8 <= gap <= 2.0 for gap in gaps), gaps


def test_check_outcomes_redirect_timeout_and_refused(service, target):
    redirect = service.create_monitor("Redirect", target.url("/redirect"), interval_seconds=60)
    slow = service.create_monitor(
        "Timeout", target.url("/slow/3"), interval_seconds=60, timeout_seconds=1
    )
    refused = service.create_monitor(
        "Refused", f"http://127.0.0.1:{free_port()}/", interval_seconds=60
    )
    error = service.create_monitor("Error", target.url("/status/503"), interval_seconds=60)

    assert wait_until(
        lambda: all(service.checks(m["id"]) for m in (redirect, slow, refused, error)), timeout=5
    )

    [redirect_check] = service.checks(redirect["id"])
    assert redirect_check["ok"] is True and redirect_check["status_code"] == 302
    assert target.hit_count("/status/500") == 0, "redirect must not be followed"
    assert service.monitor(redirect["id"])["state"] == "up"

    [slow_check] = service.checks(slow["id"])
    assert slow_check["ok"] is False and slow_check["status_code"] is None
    assert slow_check["error"]
    assert slow_check["duration_ms"] < 2500

    [refused_check] = service.checks(refused["id"])
    assert refused_check["ok"] is False and refused_check["status_code"] is None
    assert refused_check["error"]

    [error_check] = service.checks(error["id"])
    assert error_check["ok"] is False and error_check["status_code"] == 503
    assert error_check["error"]
    # One failed check does not change the state.
    assert service.monitor(error["id"])["state"] == "unknown"


def test_slow_address_does_not_delay_other_monitors(service, target):
    for i in range(5):
        service.create_monitor(f"Slow {i}", target.url("/slow/5"), interval_seconds=1, timeout_seconds=5)
    service.create_monitor("Fast", target.url("/ok"), interval_seconds=1)
    assert wait_until(lambda: target.hit_count("/ok") >= 4, timeout=6)
    gaps = [b - a for a, b in itertools.pairwise(target.hits("/ok"))]
    assert max(gaps) <= 2.0, gaps
    # A slow monitor never has two checks in flight at once.
    assert target.hit_count("/slow/5") <= 5


# -- AC#6 / AC#7: state rules and incidents -----------------------------------


def test_single_failure_keeps_state_and_two_failures_open_one_incident(service):
    with FlipServer(200) as flip:
        m = service.create_monitor("Flip", flip.url, interval_seconds=1)
        assert wait_until(lambda: service.monitor(m["id"])["state"] == "up", timeout=3)

        # One failed check between ok ones: the state stays up, no incident.
        flip.queue(500)
        before = flip.requests
        seen_states = set()

        def two_more_checks() -> bool:
            seen_states.add(service.monitor(m["id"])["state"])
            return flip.requests >= before + 2

        assert wait_until(two_more_checks, timeout=4, interval=0.1)
        assert wait_until(lambda: service.checks(m["id"])[0]["ok"], timeout=3)
        assert seen_states == {"up"}
        assert any(not c["ok"] for c in service.checks(m["id"]))
        assert service.incidents() == []

        # Two failed checks in a row: down, one incident from the first failure.
        flip.set_status(500)
        assert wait_until(lambda: service.monitor(m["id"])["state"] == "down", timeout=5)
        checks = service.checks(m["id"])
        last_ok = next(i for i, c in enumerate(checks) if c["ok"])
        first_failure = checks[last_ok - 1]
        assert not first_failure["ok"]
        [incident] = service.incidents(open_only=True)
        assert incident["monitor_id"] == m["id"]
        assert incident["started_at"] == first_failure["at"]
        assert incident["ended_at"] is None

        # More failures do not open a second incident.
        count = flip.requests
        assert wait_until(lambda: flip.requests >= count + 2, timeout=4)
        assert len(service.incidents()) == 1

        # The next ok check ends the incident.
        flip.set_status(200)
        assert wait_until(lambda: service.monitor(m["id"])["state"] == "up", timeout=4)
        [closed] = service.incidents()
        assert closed["id"] == incident["id"]
        assert closed["ended_at"] is not None
        assert service.incidents(open_only=True) == []


# -- AC#9: pause / resume ------------------------------------------------------


def test_pause_stops_checks_and_resume_checks_within_two_seconds(service, target):
    m = service.create_monitor("A", target.url("/ok"), interval_seconds=1)
    assert wait_until(lambda: target.hit_count("/ok") >= 1, timeout=2)

    response = service.post(f"/api/monitors/{m['id']}/pause")
    assert response.status_code == 200
    assert response.json()["paused"] is True
    time.sleep(0.6)  # let a check already in flight finish
    count = target.hit_count("/ok")
    time.sleep(2)
    assert target.hit_count("/ok") == count

    summary = service.get("/api/summary").json()
    assert summary == {"total": 1, "up": 0, "down": 0, "unknown": 0, "paused": 1}

    resumed = time.monotonic()
    response = service.post(f"/api/monitors/{m['id']}/resume")
    assert response.status_code == 200
    assert response.json()["paused"] is False
    assert wait_until(lambda: target.hit_count("/ok") > count, timeout=2)
    assert target.hits("/ok")[-1] - resumed < 2


def test_resume_long_interval_is_checked_within_two_seconds(service, target):
    m = service.create_monitor("A", target.url("/ok"), interval_seconds=3600)
    assert wait_until(lambda: target.hit_count("/ok") >= 1, timeout=2)
    assert service.post(f"/api/monitors/{m['id']}/pause").status_code == 200
    resumed = time.monotonic()
    assert service.post(f"/api/monitors/{m['id']}/resume").status_code == 200
    assert wait_until(lambda: target.hit_count("/ok") >= 2, timeout=2)
    assert target.hits("/ok")[-1] - resumed < 2


# -- AC#11: restart with the same database ------------------------------------


def test_data_and_open_incident_survive_restart(tmp_path):
    db = tmp_path / "pulse.db"
    log = tmp_path / "service.log"
    with FlipServer(500) as flip:
        with LiveService(db, log) as first:
            m = first.create_monitor("Flip", flip.url, interval_seconds=1)
            assert wait_until(lambda: first.monitor(m["id"])["state"] == "down", timeout=5)
            [incident] = first.incidents(open_only=True)
            checks_before = len(first.checks(m["id"]))

        assert db.exists()
        with LiveService(db, log) as second:
            assert [x["id"] for x in second.get("/api/monitors").json()] == [m["id"]]
            assert second.monitor(m["id"])["state"] == "down"
            assert len(second.checks(m["id"])) >= checks_before
            # Checks go on by themselves.
            assert wait_until(
                lambda: len(second.checks(m["id"])) >= checks_before + 2, timeout=5
            )
            # The open incident stays open and no second one opens.
            assert second.incidents() == [incident]

            flip.set_status(200)
            assert wait_until(lambda: second.monitor(m["id"])["state"] == "up", timeout=4)
            [closed] = second.incidents()
            assert closed["id"] == incident["id"]
            assert closed["ended_at"] is not None


# -- AC#14: default host -------------------------------------------------------


def _can_connect(host: str, port: int) -> bool:
    try:
        with socket.create_connection((host, port), timeout=1):
            return True
    except OSError:
        return False


def test_without_host_listens_on_loopback_only(tmp_path):
    db = tmp_path / "new" / "pulse.db"
    db.parent.mkdir()
    with LiveService(db, tmp_path / "service.log", host=None) as live:
        assert db.exists(), "database file is created when missing"
        assert live.get("/health").json() == {"status": "ok"}
        assert _can_connect("127.0.0.1", live.port)
        if sys.platform.startswith("linux"):
            # All of 127.0.0.0/8 is local on Linux; a wildcard bind would accept here.
            assert not _can_connect("127.0.0.2", live.port)
