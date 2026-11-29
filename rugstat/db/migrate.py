"""Create/upgrade the Postgres schema from the registry (idempotent).

  python -m rugstat db migrate            # tables, partitions/hypertables, roles
  python -m rugstat db migrate --print    # just print the SQL
"""
from __future__ import annotations

import datetime as _dt

from rugstat.storage.registry import T, ddl
from rugstat.storage.writers import WRITERS

DAY_MS = 86_400_000


def has_timescale(conn) -> bool:
    try:
        r = conn.execute("SELECT 1 FROM pg_available_extensions WHERE name='timescaledb'").fetchone()
        return r is not None
    except Exception:
        return False


def partition_sql(name: str, day: _dt.date) -> str:
    start = int(_dt.datetime(day.year, day.month, day.day, tzinfo=_dt.timezone.utc).timestamp() * 1000)
    end = start + DAY_MS
    return (f"CREATE TABLE IF NOT EXISTS {name}_{day.strftime('%Y%m%d')} PARTITION OF {name} "
            f"FOR VALUES FROM ({start}) TO ({end})")


def ensure_partitions(conn, days_ahead: int = 7, days_back: int = 1) -> int:
    """Native mode: pre-create daily partitions (run daily by `maintenance`)."""
    n = 0
    today = _dt.datetime.now(_dt.timezone.utc).date()
    for name, t in T.items():
        if not t.partitioned:
            continue
        r = conn.execute("SELECT c.relkind FROM pg_class c WHERE c.relname=%s", (name,)).fetchone()
        if not r or (r[0] if not isinstance(r, dict) else r["relkind"]) != "p":
            continue  # hypertable or plain
        for i in range(-days_back, days_ahead + 1):
            try:
                conn.execute(partition_sql(name, today + _dt.timedelta(days=i)))
                n += 1
            except Exception as e:  # e.g. rows for that day already sitting in the default partition
                print(f"partition {name} {today + _dt.timedelta(days=i)}: {e}")
    return n


def role_sql(db_name: str = "rugstat") -> list[str]:
    stmts = []
    for writer, tables in WRITERS.items():
        if writer in ("admin", "reader"):
            continue
        role = f"rugstat_{writer}"
        stmts.append(f"DO $$ BEGIN IF NOT EXISTS (SELECT FROM pg_roles WHERE rolname='{role}') "
                     f"THEN CREATE ROLE {role} LOGIN; END IF; END $$")
        stmts.append(f"GRANT SELECT ON ALL TABLES IN SCHEMA public TO {role}")
        for t in sorted(tables):
            stmts.append(f"GRANT INSERT, UPDATE ON {t} TO {role}")
    # Test Engine may never touch live tables
    stmts.append("REVOKE INSERT, UPDATE, DELETE ON live_trades, order_requests, order_results FROM rugstat_paper")
    return stmts


def migrate(dsn: str, *, roles: bool = True, partition: str | None = None, print_only: bool = False) -> list[str]:
    import psycopg

    executed: list[str] = []
    with psycopg.connect(dsn, autocommit=True) as conn:
        mode = partition
        if mode is None:
            mode = "timescale" if has_timescale(conn) else "native"
        if mode == "timescale" and not print_only:
            conn.execute("CREATE EXTENSION IF NOT EXISTS timescaledb")
        for name, t in T.items():
            for s in ddl(name, partition=mode):
                executed.append(s)
                if not print_only:
                    conn.execute(s)
            if t.partitioned and mode == "timescale":
                s = (f"SELECT create_hypertable('{name}', 'ts_utc_ms', chunk_time_interval => {DAY_MS}, "
                     f"if_not_exists => TRUE, migrate_data => TRUE)")
                executed.append(s)
                if not print_only:
                    conn.execute(s)
        if mode == "native" and not print_only:
            ensure_partitions(conn)
        if roles:
            for s in role_sql():
                executed.append(s)
                if not print_only:
                    try:
                        conn.execute(s)
                    except Exception as e:  # no CREATEROLE privilege etc.
                        print(f"roles skipped: {e}")
                        break
    return executed
