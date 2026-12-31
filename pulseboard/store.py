"""SQLite persistence for monitors, checks and incidents.

The store is synchronous and thread-safe: a single connection is shared and
every operation runs under a lock, so it can be called from the event loop or
from worker threads. State transitions (up / down / incidents) are applied in
:meth:`Store.record_check` inside one transaction.
"""

from __future__ import annotations

import sqlite3
import threading
from pathlib import Path
from typing import Any, Self

from pulseboard.timeutil import now_str

STATE_UNKNOWN = "unknown"
STATE_UP = "up"
STATE_DOWN = "down"

_SCHEMA = """
CREATE TABLE IF NOT EXISTS monitors (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    name TEXT NOT NULL,
    name_key TEXT NOT NULL UNIQUE,
    url TEXT NOT NULL,
    interval_seconds INTEGER NOT NULL,
    timeout_seconds INTEGER NOT NULL,
    paused INTEGER NOT NULL DEFAULT 0,
    state TEXT NOT NULL DEFAULT 'unknown',
    last_checked_at TEXT
);
CREATE TABLE IF NOT EXISTS checks (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    monitor_id INTEGER NOT NULL REFERENCES monitors(id) ON DELETE CASCADE,
    at TEXT NOT NULL,
    ok INTEGER NOT NULL,
    status_code INTEGER,
    duration_ms INTEGER NOT NULL,
    error TEXT
);
CREATE INDEX IF NOT EXISTS idx_checks_monitor ON checks(monitor_id, id);
CREATE TABLE IF NOT EXISTS incidents (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    monitor_id INTEGER NOT NULL REFERENCES monitors(id) ON DELETE CASCADE,
    started_at TEXT NOT NULL,
    ended_at TEXT
);
CREATE INDEX IF NOT EXISTS idx_incidents_monitor ON incidents(monitor_id);
CREATE UNIQUE INDEX IF NOT EXISTS idx_incidents_one_open
    ON incidents(monitor_id) WHERE ended_at IS NULL;
"""


class DuplicateNameError(Exception):
    """A monitor with the same name (ignoring case and outer spaces) exists."""


def name_key(name: str) -> str:
    """Normalised form of a monitor name used for uniqueness checks."""
    return name.strip().casefold()


def _monitor(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "name": row["name"],
        "url": row["url"],
        "interval_seconds": row["interval_seconds"],
        "timeout_seconds": row["timeout_seconds"],
        "paused": bool(row["paused"]),
        "state": row["state"],
        "last_checked_at": row["last_checked_at"],
    }


def _check(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "monitor_id": row["monitor_id"],
        "at": row["at"],
        "ok": bool(row["ok"]),
        "status_code": row["status_code"],
        "duration_ms": row["duration_ms"],
        "error": row["error"],
    }


def _incident(row: sqlite3.Row) -> dict[str, Any]:
    return {
        "id": row["id"],
        "monitor_id": row["monitor_id"],
        "started_at": row["started_at"],
        "ended_at": row["ended_at"],
    }


_MONITOR_COLUMNS = (
    "id, name, url, interval_seconds, timeout_seconds, paused, state, last_checked_at"
)


class Store:
    """Persistent storage backed by one SQLite file (created when missing)."""

    def __init__(self, path: str | Path) -> None:
        self.path = str(path)
        if self.path != ":memory:":
            parent = Path(self.path).parent
            parent.mkdir(parents=True, exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(
            self.path, check_same_thread=False, isolation_level=None
        )
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        if self.path != ":memory:":
            self._conn.execute("PRAGMA journal_mode = WAL")
        self._conn.executescript(_SCHEMA)
        self._closed = False

    # -- lifecycle -------------------------------------------------------

    def close(self) -> None:
        with self._lock:
            if not self._closed:
                self._conn.close()
                self._closed = True

    def __enter__(self) -> Self:
        return self

    def __exit__(self, *exc: object) -> None:
        self.close()

    def _transaction(self) -> _Tx:
        return _Tx(self._conn, self._lock)

    # -- monitors --------------------------------------------------------

    def create_monitor(
        self,
        name: str,
        url: str,
        interval_seconds: int = 60,
        timeout_seconds: int = 5,
    ) -> dict[str, Any]:
        """Insert a monitor. Raises DuplicateNameError for a taken name."""
        clean = name.strip()
        with self._transaction() as conn:
            try:
                cur = conn.execute(
                    "INSERT INTO monitors (name, name_key, url, interval_seconds,"
                    " timeout_seconds) VALUES (?, ?, ?, ?, ?)",
                    (clean, name_key(clean), url, interval_seconds, timeout_seconds),
                )
            except sqlite3.IntegrityError as exc:
                raise DuplicateNameError(
                    f"A monitor named '{clean}' already exists"
                ) from exc
            row = conn.execute(
                f"SELECT {_MONITOR_COLUMNS} FROM monitors WHERE id = ?",
                (cur.lastrowid,),
            ).fetchone()
        return _monitor(row)

    def get_monitor(self, monitor_id: int) -> dict[str, Any] | None:
        with self._lock:
            row = self._conn.execute(
                f"SELECT {_MONITOR_COLUMNS} FROM monitors WHERE id = ?",
                (monitor_id,),
            ).fetchone()
        return _monitor(row) if row else None

    def list_monitors(self) -> list[dict[str, Any]]:
        """All monitors sorted by name, ignoring case."""
        with self._lock:
            rows = self._conn.execute(
                f"SELECT {_MONITOR_COLUMNS} FROM monitors"
            ).fetchall()
        monitors = [_monitor(r) for r in rows]
        monitors.sort(key=lambda m: (m["name"].casefold(), m["id"]))
        return monitors

    def delete_monitor(self, monitor_id: int) -> bool:
        """Delete a monitor with its checks and incidents. False if unknown."""
        with self._transaction() as conn:
            conn.execute("DELETE FROM checks WHERE monitor_id = ?", (monitor_id,))
            conn.execute("DELETE FROM incidents WHERE monitor_id = ?", (monitor_id,))
            cur = conn.execute("DELETE FROM monitors WHERE id = ?", (monitor_id,))
            return cur.rowcount > 0

    def set_paused(self, monitor_id: int, paused: bool) -> dict[str, Any] | None:
        """Pause or resume a monitor. Returns the monitor, or None if unknown."""
        with self._transaction() as conn:
            conn.execute(
                "UPDATE monitors SET paused = ? WHERE id = ?",
                (1 if paused else 0, monitor_id),
            )
            row = conn.execute(
                f"SELECT {_MONITOR_COLUMNS} FROM monitors WHERE id = ?",
                (monitor_id,),
            ).fetchone()
        return _monitor(row) if row else None

    # -- checks ----------------------------------------------------------

    def record_check(
        self,
        monitor_id: int,
        ok: bool,
        status_code: int | None,
        duration_ms: int,
        error: str | None,
        at: str | None = None,
    ) -> dict[str, Any] | None:
        """Store a check result and apply the state rules.

        - An ok check sets the state to ``up`` and ends the open incident.
        - A failed check right after another failed check sets the state to
          ``down`` and, if none is open, opens an incident starting at the
          first of those two failed checks.
        - A single failed check does not change the state.

        Returns the stored check, or None when the monitor no longer exists.
        """
        at = at or now_str()
        with self._transaction() as conn:
            mon = conn.execute(
                "SELECT id, state FROM monitors WHERE id = ?", (monitor_id,)
            ).fetchone()
            if mon is None:
                return None
            previous = conn.execute(
                "SELECT at, ok FROM checks WHERE monitor_id = ?"
                " ORDER BY id DESC LIMIT 1",
                (monitor_id,),
            ).fetchone()
            cur = conn.execute(
                "INSERT INTO checks (monitor_id, at, ok, status_code, duration_ms,"
                " error) VALUES (?, ?, ?, ?, ?, ?)",
                (monitor_id, at, 1 if ok else 0, status_code, int(duration_ms), error),
            )
            check_id = cur.lastrowid
            state = mon["state"]
            if ok:
                state = STATE_UP
                conn.execute(
                    "UPDATE incidents SET ended_at = ?"
                    " WHERE monitor_id = ? AND ended_at IS NULL",
                    (at, monitor_id),
                )
            elif previous is not None and not previous["ok"]:
                state = STATE_DOWN
                open_incident = conn.execute(
                    "SELECT id FROM incidents"
                    " WHERE monitor_id = ? AND ended_at IS NULL",
                    (monitor_id,),
                ).fetchone()
                if open_incident is None:
                    conn.execute(
                        "INSERT INTO incidents (monitor_id, started_at)"
                        " VALUES (?, ?)",
                        (monitor_id, previous["at"]),
                    )
            conn.execute(
                "UPDATE monitors SET state = ?, last_checked_at = ? WHERE id = ?",
                (state, at, monitor_id),
            )
            row = conn.execute(
                "SELECT * FROM checks WHERE id = ?", (check_id,)
            ).fetchone()
        return _check(row)

    def list_checks(self, monitor_id: int, limit: int = 50) -> list[dict[str, Any]]:
        """Newest checks of a monitor first, at most ``limit``."""
        with self._lock:
            rows = self._conn.execute(
                "SELECT * FROM checks WHERE monitor_id = ?"
                " ORDER BY id DESC LIMIT ?",
                (monitor_id, limit),
            ).fetchall()
        return [_check(r) for r in rows]

    # -- incidents -------------------------------------------------------

    def list_incidents(self, open_only: bool = False) -> list[dict[str, Any]]:
        """All incidents (or only open ones), newest first."""
        sql = "SELECT * FROM incidents"
        if open_only:
            sql += " WHERE ended_at IS NULL"
        sql += " ORDER BY started_at DESC, id DESC"
        with self._lock:
            rows = self._conn.execute(sql).fetchall()
        return [_incident(r) for r in rows]

    # -- summary ---------------------------------------------------------

    def summary(self) -> dict[str, int]:
        """Counts by state; paused monitors count only as ``paused``."""
        with self._lock:
            row = self._conn.execute(
                "SELECT COUNT(*) AS total,"
                " COALESCE(SUM(paused = 1), 0) AS paused,"
                " COALESCE(SUM(paused = 0 AND state = 'up'), 0) AS up,"
                " COALESCE(SUM(paused = 0 AND state = 'down'), 0) AS down,"
                " COALESCE(SUM(paused = 0 AND state NOT IN ('up', 'down')), 0)"
                " AS unknown"
                " FROM monitors"
            ).fetchone()
        return {
            "total": row["total"],
            "up": row["up"],
            "down": row["down"],
            "unknown": row["unknown"],
            "paused": row["paused"],
        }


class _Tx:
    """Lock + explicit BEGIN/COMMIT/ROLLBACK around a block."""

    def __init__(self, conn: sqlite3.Connection, lock: threading.RLock) -> None:
        self._conn = conn
        self._lock = lock

    def __enter__(self) -> sqlite3.Connection:
        self._lock.acquire()
        try:
            self._conn.execute("BEGIN IMMEDIATE")
        except BaseException:
            self._lock.release()
            raise
        return self._conn

    def __exit__(self, exc_type: object, exc: object, tb: object) -> None:
        try:
            if exc_type is None:
                self._conn.execute("COMMIT")
            else:
                self._conn.execute("ROLLBACK")
        finally:
            self._lock.release()
