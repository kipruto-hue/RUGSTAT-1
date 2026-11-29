"""The one Storage interface. Backends: CSV (laptop) and Postgres (Mac mini).

STORAGE=csv | postgres selects the backend; no code changes between machines.
"""
from __future__ import annotations

import asyncio
import json
from typing import Any, AsyncIterator, Iterator

from rugstat.common.time import stamp
from rugstat.storage.registry import T, table
from rugstat.storage.writers import can_write


class WriteForbidden(PermissionError):
    pass


def coerce(table_name: str, col: str, value: Any) -> Any:
    """Normalise a python value for a column type (both backends)."""
    if value is None or value == "":
        return None
    typ = table(table_name).col_type(col)
    if typ in ("bigint", "int", "smallint"):
        return int(float(value))
    if typ == "numeric":
        f = float(value)
        return f
    if typ == "boolean":
        if isinstance(value, str):
            return value.strip().lower() in ("true", "1", "t", "yes")
        return bool(value)
    if typ == "jsonb":
        if isinstance(value, str):
            try:
                return json.loads(value)
            except ValueError:
                return value
        return value
    return str(value)


def complete_row(table_name: str, row: dict, ts_utc_ms: int | None = None) -> dict:
    """Add shared timestamps if missing and drop unknown columns (fail loudly)."""
    t = table(table_name)
    unknown = set(row) - set(t.column_names)
    if unknown:
        raise KeyError(f"{table_name}: unknown columns {sorted(unknown)}")
    out = dict(row)
    if "ts_utc_ms" not in out or out["ts_utc_ms"] is None:
        out.update(stamp(ts_utc_ms))
    elif "local_ts" not in out or out.get("local_ts") is None:
        out.update(stamp(out["ts_utc_ms"]))
    for c in t.column_names:
        out[c] = coerce(table_name, c, out.get(c))
    return out


class Storage:
    """Abstract interface; see csv_backend.CsvStorage and pg_backend.PgStorage."""

    backend = "abstract"

    def __init__(self, writer: str):
        self.writer = writer

    # -- guards ---------------------------------------------------------
    def _check(self, table_name: str) -> None:
        if table_name not in T:
            raise KeyError(f"unknown table {table_name}")
        if not can_write(self.writer, table_name):
            raise WriteForbidden(f"writer '{self.writer}' may not write table '{table_name}'")

    # -- writes ---------------------------------------------------------
    def append(self, table_name: str, row: dict) -> dict:
        return self.append_many(table_name, [row])[0]

    def append_many(self, table_name: str, rows: list[dict]) -> list[dict]:
        raise NotImplementedError

    def upsert(self, table_name: str, row: dict) -> dict:
        raise NotImplementedError

    # -- reads ----------------------------------------------------------
    def get_latest(self, table_name: str, key: dict) -> dict | None:
        raise NotImplementedError

    def latest_all(self, table_name: str, since_utc_ms: int | None = None) -> list[dict]:
        """Latest version of every key (keyed tables) or all rows since a time."""
        raise NotImplementedError

    def recent(self, table_name: str, since_utc_ms: int, mint: str | None = None, limit: int | None = None) -> list[dict]:
        raise NotImplementedError

    def scan(self, table_name: str, from_utc_ms: int, to_utc_ms: int) -> Iterator[dict]:
        raise NotImplementedError

    def count(self, table_name: str, since_utc_ms: int | None = None) -> int:
        raise NotImplementedError

    # -- messaging ------------------------------------------------------
    def publish(self, channel: str, row: dict) -> dict:
        return self.append(channel, row)

    async def subscribe(self, channel: str, since_utc_ms: int | None = None,
                        poll_s: float = 0.25) -> AsyncIterator[dict]:
        """Yield new rows of a channel table as they arrive."""
        from rugstat.common.time import now_ms

        cursor = since_utc_ms if since_utc_ms is not None else now_ms() - 1000
        key_cols = table(channel).key
        seen: dict[tuple, int] = {}
        while True:
            rows = self.recent(channel, cursor - 5000)
            rows.sort(key=lambda r: r["ts_utc_ms"])
            for r in rows:
                k = tuple(r.get(c) for c in key_cols)
                if k in seen or r["ts_utc_ms"] < cursor - 5000:
                    continue
                seen[k] = r["ts_utc_ms"]
                yield r
            if rows:
                cursor = max(cursor, max(r["ts_utc_ms"] for r in rows) - 2000)
            # trim the seen set
            if len(seen) > 5000:
                lim = cursor - 10000
                seen = {k: v for k, v in seen.items() if v >= lim}
            await self._wait(channel, poll_s)

    async def _wait(self, channel: str, poll_s: float) -> None:
        await asyncio.sleep(poll_s)

    def close(self) -> None:
        pass


def open_storage(writer: str, backend: str | None = None, **kw) -> Storage:
    import os

    from rugstat.common.config import load_config

    cfg = load_config()
    backend = (backend or cfg.storage).lower()
    if backend == "csv":
        from rugstat.storage.csv_backend import CsvStorage

        st = CsvStorage(writer, kw.get("root") or cfg.data_dir / "csv",
                        fsync_interval_s=cfg.get("storage.csv.fsync_interval_s", 1.0))
        if os.environ.get("RUGSTAT_FOREGROUND") == "1":
            from rugstat.common.durable import announce_startup, install_shutdown

            bal = "none"
            acct = cfg.data_dir / "paper_account.json"
            if acct.exists():
                bal = acct.read_text(encoding="utf-8")[:80]
            announce_startup(st, bal)
            install_shutdown(cfg.data_dir)
        return st
    if backend == "postgres":
        from rugstat.storage.pg_backend import PgStorage

        return PgStorage(writer, kw.get("dsn") or cfg.database_url)
    raise ValueError(f"STORAGE must be csv or postgres, got {backend!r}")
