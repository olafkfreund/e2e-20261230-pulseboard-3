"""Pydantic models for the Pulseboard API."""

from typing import Literal
from urllib.parse import urlsplit

from pydantic import BaseModel, Field, StrictInt, field_validator

State = Literal["unknown", "up", "down"]


class MonitorCreate(BaseModel):
    """Request body for creating a monitor."""

    name: str
    url: str
    interval_seconds: StrictInt = Field(default=60, ge=1, le=3600)
    timeout_seconds: StrictInt = Field(default=5, ge=1, le=30)

    @field_validator("name")
    @classmethod
    def _name_not_empty(cls, value: str) -> str:
        value = value.strip()
        if not value:
            raise ValueError("name must not be empty")
        return value

    @field_validator("url")
    @classmethod
    def _url_absolute_http(cls, value: str) -> str:
        value = value.strip()
        if any(ch.isspace() for ch in value):
            raise ValueError("url must not contain whitespace")
        try:
            parts = urlsplit(value)
            hostname = parts.hostname
            _ = parts.port  # raises ValueError for an invalid port
        except ValueError as exc:
            raise ValueError("url is not a valid address") from exc
        if parts.scheme.lower() not in ("http", "https") or not hostname:
            raise ValueError("url must be an absolute http or https address")
        return value


class MonitorOut(BaseModel):
    id: int
    name: str
    url: str
    interval_seconds: int
    timeout_seconds: int
    paused: bool
    state: State
    last_checked_at: str | None


class CheckOut(BaseModel):
    id: int
    monitor_id: int
    at: str
    ok: bool
    status_code: int | None
    duration_ms: int
    error: str | None


class IncidentOut(BaseModel):
    id: int
    monitor_id: int
    started_at: str
    ended_at: str | None


class SummaryOut(BaseModel):
    total: int
    up: int
    down: int
    unknown: int
    paused: int
