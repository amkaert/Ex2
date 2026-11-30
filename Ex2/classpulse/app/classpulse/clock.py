"""Time helpers. Services receive `now` as a parameter so tests can control the clock."""
import time
from datetime import datetime, timezone


def now_ms():
    """Current time in milliseconds since 1970 (the same unit JavaScript uses in the browser)."""
    return int(time.time() * 1000)


def iso(ms):
    """Milliseconds -> '2026-11-15T17:12:04.123Z' (what the browser's `new Date(...)` expects)."""
    return datetime.fromtimestamp(ms / 1000, tz=timezone.utc).isoformat(timespec="milliseconds").replace("+00:00", "Z")


def from_iso(text):
    """'2026-11-15T17:12:04.123Z' -> datetime in the local time zone of the server."""
    return datetime.fromisoformat(text.replace("Z", "+00:00")).astimezone()
