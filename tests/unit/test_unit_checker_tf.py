# Criterion (AC#4): ok when status 200-399 within timeout; redirects not followed.
# Other statuses, timeouts and connection errors are failed checks.
import asyncio
import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer

import pytest

from pulseboard.checker import check_url


class _Handler(BaseHTTPRequestHandler):
    hits = []

    def do_GET(self):
        _Handler.hits.append(self.path)
        if self.path == "/slow":
            time.sleep(2)
            self.send_response(200)
            self.end_headers()
            return
        if self.path == "/redirect-to-ok":
            self.send_response(302)
            self.send_header("Location", "/ok")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        if self.path == "/redirect-to-500":
            self.send_response(301)
            self.send_header("Location", "/status/500")
            self.send_header("Content-Length", "0")
            self.end_headers()
            return
        code = 200
        if self.path.startswith("/status/"):
            code = int(self.path.rsplit("/", 1)[1])
        self.send_response(code)
        self.send_header("Content-Length", "0")
        self.end_headers()

    do_HEAD = do_GET

    def log_message(self, *args):
        pass


@pytest.fixture
def server():
    _Handler.hits = []
    httpd = ThreadingHTTPServer(("127.0.0.1", 0), _Handler)
    httpd.daemon_threads = True
    thread = threading.Thread(target=httpd.serve_forever, daemon=True)
    thread.start()
    yield f"http://127.0.0.1:{httpd.server_address[1]}"
    httpd.shutdown()
    httpd.server_close()


def _check(url, timeout):
    return asyncio.run(check_url(url, timeout_seconds=timeout))


def _is_ok(result):
    """Normalize the result of check_url into a boolean 'ok'."""
    return bool(result.ok)


@pytest.mark.parametrize(
    "status",
    [200, 204, 301, 302, 399],
    ids=["200", "204", "301", "302", "399"],
)
def test_check_url_status_in_200_to_399_is_ok(server, status):
    result = _check(f"{server}/status/{status}", 5)
    assert _is_ok(result) is True


@pytest.mark.parametrize(
    "status",
    [199, 400, 404, 500, 503],
    ids=["199", "400", "404", "500", "503"],
)
def test_check_url_status_outside_200_to_399_is_failed(server, status):
    result = _check(f"{server}/status/{status}", 5)
    assert _is_ok(result) is False


def test_check_url_redirect_not_followed_target_not_requested(server):
    result = _check(f"{server}/redirect-to-500", 5)
    assert _is_ok(result) is True
    assert "/status/500" not in _Handler.hits


def test_check_url_redirect_to_ok_target_not_requested(server):
    _check(f"{server}/redirect-to-ok", 5)
    assert "/ok" not in _Handler.hits


def test_check_url_timeout_is_failed(server):
    result = _check(f"{server}/slow", 0.3)
    assert _is_ok(result) is False


def test_check_url_connection_refused_is_failed():
    sock = socket.socket()
    sock.bind(("127.0.0.1", 0))
    port = sock.getsockname()[1]
    sock.close()
    result = _check(f"http://127.0.0.1:{port}/", 2)
    assert _is_ok(result) is False
