"""Postgres backend (Mac mini, 24/7).

* Same tables/columns as CSV (generated from storage.registry).
* Append-only tables: INSERT ... ON CONFLICT DO NOTHING (idempotent).
* Keyed tables: INSERT ... ON CONFLICT (pk) DO UPDATE ... WHERE newer ts wins.
* Channels (alerts, exit_signals, order_requests, order_results, control):
  rows are inserted and pg_notify(channel, key) is sent; subscribers LISTEN and
  also poll, so nothing is missed if a notify is dropped.
"""
from __future__ import annotations

import asyncio
import datetime as _dt
import decimal
import json
import uuid
from typing import Iterator

from rugstat.storage.base import Storage, complete_row
from rugstat.storage.registry import T, table

CHANNELS = {"alerts", "exit_signals", "order_requests", "order_results", "control"}


def _py(v):
    if isinstance(v, decimal.Decimal):
        return float(v)
    if isinstance(v, uuid.UUID):
        return str(v)
    if isinstance(v, (_dt.date, _dt.datetime)):
        return v.isoformat()
    return v


def _row(r: dict) -> dict:
    return {k: _py(v) for k, v in r.items()}


class PgStorage(Storage):
    backend = "postgres"

    def __init__(self, writer: str, dsn: str):
        super().__init__(writer)
        import psycopg
        from psycopg.rows import dict_row

        if not dsn:
            raise ValueError("DATABASE_URL is empty (set it in .env for STORAGE=postgres)")
        self.dsn = dsn
        self._psycopg = psycopg
        self.conn = psycopg.connect(dsn, autocommit=True, row_factory=dict_row)
        self._listen_conn = None

    # -------------------------------------------------------------- helpers
    def _adapt(self, table_name: str, r: dict) -> list:
        from psycopg.types.json import Jsonb

        out = []
        for c, typ in table(table_name).all_columns:
            v = r.get(c)
            if v is not None and typ.startswith("jsonb"):
                v = Jsonb(v)
            elif v is not None and typ.startswith("numeric"):
                v = decimal.Decimal(repr(float(v)))   # exact: no float8 rounding
            out.append(v)
        return out

    def _insert_sql(self, table_name: str, update: bool) -> str:
        t = table(table_name)
        cols = t.column_names
        ph = ", ".join(["%s"] * len(cols))
        sql = f"INSERT INTO {table_name} ({', '.join(cols)}) VALUES ({ph})"
        if update:
            pk = t.pk or t.key
            sets = ", ".join(f"{c} = EXCLUDED.{c}" for c in cols if c not in pk)
            sql += (f" ON CONFLICT ({', '.join(pk)}) DO UPDATE SET {sets}"
                    f" WHERE {table_name}.ts_utc_ms <= EXCLUDED.ts_utc_ms")
        else:
            sql += " ON CONFLICT DO NOTHING"
        return sql

    def _notify(self, table_name: str, rows: list[dict]) -> None:
        if table_name not in CHANNELS:
            return
        t = table(table_name)
        with self.conn.cursor() as cur:
            for r in rows:
                payload = json.dumps({k: r.get(k) for k in t.key}, default=str)
                cur.execute("SELECT pg_notify(%s, %s)", (table_name, payload))

    # -------------------------------------------------------------- writes
    def append_many(self, table_name: str, rows: list[dict]) -> list[dict]:
        self._check(table_name)
        full = [complete_row(table_name, r) for r in rows]
        keyed = table(table_name).keyed
        sql = self._insert_sql(table_name, update=keyed)
        with self.conn.cursor() as cur:
            cur.executemany(sql, [self._adapt(table_name, r) for r in full])
        self._notify(table_name, full)
        return full

    def upsert(self, table_name: str, row: dict) -> dict:
        self._check(table_name)
        r = complete_row(table_name, row)
        with self.conn.cursor() as cur:
            cur.execute(self._insert_sql(table_name, update=True), self._adapt(table_name, r))
        self._notify(table_name, [r])
        return r

    # -------------------------------------------------------------- reads
    def get_latest(self, table_name: str, key: dict) -> dict | None:
        T[table_name]
        where = " AND ".join(f"{k} = %s" for k in key)
        with self.conn.cursor() as cur:
            cur.execute(f"SELECT * FROM {table_name} WHERE {where} ORDER BY ts_utc_ms DESC LIMIT 1",
                        list(key.values()))
            r = cur.fetchone()
        return _row(r) if r else None

    def latest_all(self, table_name: str, since_utc_ms: int | None = None) -> list[dict]:
        T[table_name]
        sql, args = f"SELECT * FROM {table_name}", []
        if since_utc_ms is not None:
            sql += " WHERE ts_utc_ms >= %s"
            args.append(since_utc_ms)
        sql += " ORDER BY ts_utc_ms"
        with self.conn.cursor() as cur:
            cur.execute(sql, args)
            return [_row(r) for r in cur.fetchall()]

    def recent(self, table_name: str, since_utc_ms: int, mint: str | None = None,
               limit: int | None = None) -> list[dict]:
        T[table_name]
        sql, args = f"SELECT * FROM {table_name} WHERE ts_utc_ms >= %s", [since_utc_ms]
        if mint is not None:
            sql += " AND mint = %s"
            args.append(mint)
        if limit:
            sql = f"SELECT * FROM ({sql} ORDER BY ts_utc_ms DESC LIMIT {int(limit)}) s"
        sql += " ORDER BY ts_utc_ms"
        with self.conn.cursor() as cur:
            cur.execute(sql, args)
            return [_row(r) for r in cur.fetchall()]

    def scan(self, table_name: str, from_utc_ms: int, to_utc_ms: int) -> Iterator[dict]:
        T[table_name]
        with self._psycopg.connect(self.dsn, row_factory=self.conn.row_factory) as c:
            with c.cursor(name=f"scan_{uuid.uuid4().hex[:8]}") as cur:
                cur.itersize = 5000
                cur.execute(f"SELECT * FROM {table_name} WHERE ts_utc_ms BETWEEN %s AND %s ORDER BY ts_utc_ms",
                            (from_utc_ms, to_utc_ms))
                for r in cur:
                    yield _row(r)

    def count(self, table_name: str, since_utc_ms: int | None = None) -> int:
        T[table_name]
        sql, args = f"SELECT count(*) AS n FROM {table_name}", []
        if since_utc_ms is not None:
            sql += " WHERE ts_utc_ms >= %s"
            args.append(since_utc_ms)
        with self.conn.cursor() as cur:
            cur.execute(sql, args)
            return int(cur.fetchone()["n"])

    # -------------------------------------------------------------- listen
    async def _wait(self, channel: str, poll_s: float) -> None:
        if channel not in CHANNELS:
            await asyncio.sleep(poll_s)
            return
        if self._listen_conn is None:
            self._listen_conn = self._psycopg.connect(self.dsn, autocommit=True)
            self._listen_conn.execute(f"LISTEN {channel}")

        def _block():
            try:
                for _ in self._listen_conn.notifies(timeout=max(poll_s, 0.25), stop_after=1):
                    break
            except Exception:
                import time
                time.sleep(poll_s)

        await asyncio.to_thread(_block)

    def close(self) -> None:
        for c in (self.conn, self._listen_conn):
            try:
                if c is not None:
                    c.close()
            except Exception:
                pass
