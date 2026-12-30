# Pulseboard

Pulseboard is a small uptime monitor. It calls each registered web address
in the background, shows what is up and what is down, and records every outage
as an incident.

## Requirements

Python 3.12 or newer.

## Install

```bash
python -m venv .venv
source .venv/bin/activate
pip install -e ".[test]"
```

## Start

```bash
python -m pulseboard --host 127.0.0.1 --port 8000 --db pulseboard.db
```

All three options are optional and the values above are the defaults. The
database file is created if it is missing. Without `--host`, the service only
accepts connections from 127.0.0.1. Open http://127.0.0.1:8000/ for the web page.

There is no login: run it only on a trusted network.

## Test

```bash
pytest
```

## How it works

- A check is one `GET` request. It is ok for a status from 200 to 399 within
  `timeout_seconds`. Redirects are not followed.
- One ok check sets a monitor to `up`. Two failed checks in a row set it to
  `down` and open an incident, which starts at the first failed check. The next
  ok check closes it.
- Data is stored in SQLite and survives restarts.

## API

| Method and path | Purpose |
| --- | --- |
| `GET /health` | Health check |
| `POST /api/monitors` | Add a monitor (`name`, `url`, optional `interval_seconds` 1-3600, `timeout_seconds` 1-30) |
| `GET /api/monitors` | List monitors sorted by name |
| `GET /api/monitors/{id}` | One monitor |
| `DELETE /api/monitors/{id}` | Delete a monitor with its checks and incidents |
| `POST /api/monitors/{id}/pause` | Pause checks |
| `POST /api/monitors/{id}/resume` | Resume checks |
| `GET /api/monitors/{id}/checks?limit=50` | Newest checks first (limit 1-100) |
| `GET /api/incidents?open=true` | Incidents, newest first; `open=true` for open ones only |
| `GET /api/summary` | Counts of `total`, `up`, `down`, `unknown`, `paused` |

Errors are JSON with a `detail` field.
