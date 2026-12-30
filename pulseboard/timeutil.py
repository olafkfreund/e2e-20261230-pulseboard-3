"""UTC time helpers using the form 2027-03-01T09:00:00Z."""

from datetime import datetime, timezone

_FORMAT = "%Y-%m-%dT%H:%M:%SZ"


def now() -> datetime:
    """Current time as an aware UTC datetime."""
    return datetime.now(timezone.utc)


def format_time(value: datetime) -> str:
    """Format a datetime as a UTC string like 2027-03-01T09:00:00Z."""
    if value.tzinfo is None:
        value = value.replace(tzinfo=timezone.utc)
    return value.astimezone(timezone.utc).strftime(_FORMAT)


def parse_time(text: str) -> datetime:
    """Parse a string produced by format_time into an aware UTC datetime."""
    return datetime.strptime(text, _FORMAT).replace(tzinfo=timezone.utc)


def now_str() -> str:
    """Current UTC time as a string."""
    return format_time(now())
