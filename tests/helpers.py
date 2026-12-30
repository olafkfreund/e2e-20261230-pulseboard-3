"""Shared test helpers: a small local HTTP server with controllable responses.

Routes served by ``TargetServer``:

- ``/ok``               -> 200
- ``/status/<code>``    -> response with that status
- ``/redirect``         -> 302 to ``/status/500`` (a followed redirect would fail)
- ``/slow/<seconds>``   -> waits, then 200
- ``/close``            -> closes the connection without a response

Every request is recorded in ``hits`` as ``(path, monotonic_time)``.
"""

from __future__ import annotations

import socket
import threading
import time
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer


def free_port() -> int:
    """Return a TCP port on 127.0.0.1 that nothing is listening on right now."""
    with socket.socket(socket.AF_INET, socket.SOCK_STREAM) as sock:
        sock.bind(("127.0.0.1", 0))
        return sock.getsockname()[1]


class _Handler(BaseHTTPRequestHandler):
    server: "_Server"

    def log_message(self, format: str, *args: object) -> None:  # noqa: A002
        return

    def _send(self, status: int, body: bytes = b"", headers: dict[str, str] | None = None) -> None:
        self.send_response(status)
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.send_header("Content-Length", str(len(body)))
        self.send_header("Content-Type", "text/plain")
        self.end_headers()
        if body:
            try:
                self.wfile.write(body)
            except (BrokenPipeError, ConnectionResetError):
                pass

    def do_GET(self) -> None:  # noqa: N802
        path = self.path.split("?", 1)[0]
        self.server.record(path)
        parts = [p for p in path.split("/") if p]
        try:
            if parts == ["ok"]:
                self._send(200, b"ok")
            elif len(parts) == 2 and parts[0] == "status":
                self._send(int(parts[1]), b"status")
            elif parts == ["redirect"]:
                self._send(302, headers={"Location": "/status/500"})
            elif len(parts) == 2 and parts[0] == "slow":
                if self.server.stopping.wait(float(parts[1])):
                    return
                self._send(200, b"slow")
            elif parts == ["close"]:
                self.close_connection = True
                self.connection.shutdown(socket.SHUT_RDWR)
            else:
                self._send(404, b"not found")
        except (BrokenPipeError, ConnectionResetError, OSError):
            pass


class _Server(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True

    def __init__(self) -> None:
        super().__init__(("127.0.0.1", 0), _Handler)
        self.stopping = threading.Event()
        self._lock = threading.Lock()
        self.hits: list[tuple[str, float]] = []

    def record(self, path: str) -> None:
        with self._lock:
            self.hits.append((path, time.monotonic()))


class TargetServer:
    """A local HTTP server running in a background thread.

    Use as a context manager::

        with TargetServer() as target:
            url = target.url("/ok")
    """

    def __init__(self) -> None:
        self._server: _Server | None = None
        self._thread: threading.Thread | None = None

    def start(self) -> "TargetServer":
        self._server = _Server()
        self._thread = threading.Thread(target=self._server.serve_forever, daemon=True)
        self._thread.start()
        return self

    def stop(self) -> None:
        if self._server is None:
            return
        self._server.stopping.set()
        self._server.shutdown()
        self._server.server_close()
        if self._thread is not None:
            self._thread.join(timeout=5)
        self._server = None
        self._thread = None

    def __enter__(self) -> "TargetServer":
        return self.start()

    def __exit__(self, *exc_info: object) -> None:
        self.stop()

    @property
    def port(self) -> int:
        assert self._server is not None, "server is not running"
        return self._server.server_address[1]

    def url(self, path: str = "/ok") -> str:
        return f"http://127.0.0.1:{self.port}{path}"

    def hits(self, path: str | None = None) -> list[float]:
        """Monotonic times of requests, optionally only for one path."""
        assert self._server is not None, "server is not running"
        with self._server._lock:
            return [t for p, t in self._server.hits if path is None or p == path]

    def hit_count(self, path: str | None = None) -> int:
        return len(self.hits(path))


def wait_until(predicate, timeout: float = 5.0, interval: float = 0.05) -> bool:
    """Poll ``predicate`` until it is true or ``timeout`` seconds pass."""
    deadline = time.monotonic() + timeout
    while time.monotonic() < deadline:
        if predicate():
            return True
        time.sleep(interval)
    return bool(predicate())
