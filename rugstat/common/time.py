"""Double timestamps: every stored row carries ts_utc_ms + local_ts (+ local_hour / local_dow)."""
from __future__ import annotations

import time
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

_TZ_NAME = "Africa/Nairobi"
_TZ = ZoneInfo(_TZ_NAME)


def set_timezone(name: str) -> None:
    global _TZ, _TZ_NAME
    _TZ_NAME = name
    _TZ = ZoneInfo(name)


def tz_name() -> str:
    return _TZ_NAME


def now_ms() -> int:
    return int(time.time() * 1000)


def local_iso(ts_utc_ms: int) -> str:
    dt = datetime.fromtimestamp(ts_utc_ms / 1000, tz=timezone.utc).astimezone(_TZ)
    return dt.isoformat(timespec="milliseconds")


def stamp(ts_utc_ms: int | None = None) -> dict:
    """Return the four shared timestamp columns for a row."""
    ts = now_ms() if ts_utc_ms is None else int(ts_utc_ms)
    dt = datetime.fromtimestamp(ts / 1000, tz=timezone.utc).astimezone(_TZ)
    return {
        "ts_utc_ms": ts,
        "local_ts": dt.isoformat(timespec="milliseconds"),
        "local_hour": dt.hour,
        "local_dow": dt.isoweekday(),  # 1 = Monday ... 7 = Sunday
    }


def utc_day(ts_utc_ms: int) -> str:
    return datetime.fromtimestamp(ts_utc_ms / 1000, tz=timezone.utc).strftime("%Y-%m-%d")


def local_day(ts_utc_ms: int) -> str:
    return datetime.fromtimestamp(ts_utc_ms / 1000, tz=timezone.utc).astimezone(_TZ).strftime("%Y-%m-%d")


def iso_week(ts_utc_ms: int) -> str:
    y, w, _ = datetime.fromtimestamp(ts_utc_ms / 1000, tz=timezone.utc).isocalendar()
    return f"{y}-W{w:02d}"


def parse_local(text: str) -> int:
    """Parse an ISO time (with or without offset; naive = configured local zone) to UTC ms."""
    dt = datetime.fromisoformat(text.strip().replace("Z", "+00:00"))
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=_TZ)
    return int(dt.timestamp() * 1000)
