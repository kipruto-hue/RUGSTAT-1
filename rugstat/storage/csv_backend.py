"""CSV backend (laptop / first tests).

Layout:  data/csv/{table}/{YYYY-MM-DD UTC}/{table}__{writer}__{pid}.csv
Rules:
  * one writer per file (writer + pid in the name), append-only, never rewritten
  * header row = registry column order; numbers as decimal strings; JSON compact
  * flush after every row, fsync at most every `fsync_interval_s`
  * a torn last line (no trailing newline) is never read
  * daily rotation (UTC); `maintenance` gzips finished days
  * updates of keyed tables append a new row version; readers take the latest
    version per key (highest ts_utc_ms)
  * pub/sub = readers tail the files (subscribe polls every 250 ms)
"""
from __future__ import annotations

import csv
import gzip
import io
import json
import os
import time
from pathlib import Path
from typing import Iterator

from rugstat.common.time import now_ms, utc_day
from rugstat.storage.base import Storage, coerce, complete_row
from rugstat.storage.registry import T, table

# How much history the in-memory read cache keeps per table: (days of files, max age hours or None)
HOT: dict[str, tuple[int, float | None]] = {
    "snapshots": (2, 26), "coin_trades": (2, 26), "scores": (2, 26), "rug_checks": (2, 26),
    "coin_events": (2, 26), "trending": (2, 26), "sol_prices": (2, 6), "budget_usage": (2, 26),
    "alerts": (35, None), "exit_signals": (35, None), "narrative_matches": (2, 26), "narrative_notes": (30, None),
    "coins": (3, None), "whale_trades": (35, None), "score_labels": (3, None),
    "whale_profiles": (3, None), "hold_time_stats": (3, None), "band_stats": (3, None),
    "order_requests": (7, None), "order_results": (7, None), "gate_status": (2, None),
    "callout_events": (35, None),
}
FULL = 100000  # "all days"


def _fmt(table_name: str, col: str, v) -> str:
    if v is None:
        return ""
    typ = table(table_name).col_type(col)
    if typ == "jsonb":
        return json.dumps(v, separators=(",", ":"), default=str)
    if typ == "boolean":
        return "true" if v else "false"
    if typ == "numeric":
        f = float(v)
        if f == int(f) and abs(f) < 1e15:
            return str(int(f))
        return repr(f)
    s = str(v)
    if "\n" in s or "\r" in s:
        s = s.replace("\r", " ").replace("\n", " ")
    return s


def _parse(table_name: str, header: list[str], values: list[str]) -> dict | None:
    if len(values) != len(header):
        return None
    t = table(table_name)
    names = set(t.column_names)
    row = {}
    for h, v in zip(header, values):
        if h in names:
            row[h] = coerce(table_name, h, v)
    for c in t.column_names:
        row.setdefault(c, None)
    return row


class _FileState:
    __slots__ = ("offset", "header", "gz_done")

    def __init__(self):
        self.offset = 0
        self.header: list[str] | None = None
        self.gz_done = False


class _TableCache:
    def __init__(self, root: Path, name: str):
        self.root = root
        self.name = name
        self.t = T[name]
        self.files: dict[str, _FileState] = {}
        self.rows: list[dict] = []            # non-keyed tables (append-only)
        self.latest: dict[tuple, dict] = {}   # keyed tables
        self.by_mint: dict[str, list[dict]] = {}
        self.has_mint = "mint" in self.t.column_names
        self.last_refresh = 0.0
        days, hours = HOT.get(name, (FULL, None))
        self.days = days
        self.max_age_ms = int(hours * 3600_000) if hours else None

    def _day_dirs(self) -> list[Path]:
        base = self.root / self.name
        if not base.exists():
            return []
        dirs = sorted(p for p in base.iterdir() if p.is_dir())
        if self.days < FULL:
            dirs = dirs[-self.days:]
        return dirs

    def refresh(self, min_interval: float = 0.2) -> None:
        if time.monotonic() - self.last_refresh < min_interval:
            return
        self.last_refresh = time.monotonic()
        new_rows: list[dict] = []
        for d in self._day_dirs():
            for f in sorted(d.iterdir()):
                if not (f.name.endswith(".csv") or f.name.endswith(".csv.gz")):
                    continue
                key = str(f)
                if f.name.endswith(".csv.gz"):
                    plain = key[:-3]
                    if plain in self.files:  # already consumed in plain form before gzip
                        self.files[key] = self.files[plain]
                        self.files[key].gz_done = True
                        continue
                st = self.files.get(key)
                if st is None:
                    st = self.files[key] = _FileState()
                if st.gz_done:
                    continue
                new_rows.extend(self._read_file(f, st))
        if not new_rows:
            self._expire()
            return
        for r in new_rows:
            self._add(r)
        self._expire()

    def _read_file(self, f: Path, st: _FileState) -> list[dict]:
        out = []
        try:
            if f.name.endswith(".gz"):
                with gzip.open(f, "rb") as fh:
                    data = fh.read()
                st.gz_done = True
                start = 0
            else:
                size = f.stat().st_size
                if size <= st.offset:
                    return out
                with open(f, "rb") as fh:
                    fh.seek(st.offset)
                    data = fh.read(size - st.offset)
                start = st.offset
        except (FileNotFoundError, PermissionError):
            return out
        end = data.rfind(b"\n")
        if end < 0:
            return out
        chunk = data[: end + 1]
        if not f.name.endswith(".gz"):
            st.offset = start + end + 1
        text = chunk.decode("utf-8", errors="replace")
        reader = csv.reader(io.StringIO(text))
        for values in reader:
            if not values:
                continue
            if st.header is None:
                st.header = values
                continue
            row = _parse(self.name, st.header, values)
            if row is not None:
                out.append(row)
        return out

    def _key(self, r: dict) -> tuple:
        return tuple(r.get(c) for c in self.t.key)

    def _add(self, r: dict) -> None:
        if self.t.keyed:
            k = self._key(r)
            cur = self.latest.get(k)
            if cur is None or (r["ts_utc_ms"] or 0) >= (cur["ts_utc_ms"] or 0):
                self.latest[k] = r
        else:
            self.rows.append(r)
            if self.has_mint and r.get("mint"):
                self.by_mint.setdefault(r["mint"], []).append(r)

    def _expire(self) -> None:
        if self.max_age_ms is None or self.t.keyed:
            return
        lim = now_ms() - self.max_age_ms
        if self.rows and self.rows[0]["ts_utc_ms"] < lim:
            self.rows = [r for r in self.rows if r["ts_utc_ms"] >= lim]
            if self.has_mint:
                bm: dict[str, list[dict]] = {}
                for r in self.rows:
                    if r.get("mint"):
                        bm.setdefault(r["mint"], []).append(r)
                self.by_mint = bm

    def all_rows(self) -> list[dict]:
        return list(self.latest.values()) if self.t.keyed else self.rows


class CsvStorage(Storage):
    backend = "csv"
    REFRESH_S = 0.2   # max staleness of another process's rows

    def __init__(self, writer: str, root: Path | str, fsync_interval_s: float = 1.0):
        super().__init__(writer)
        self.root = Path(root)
        self.root.mkdir(parents=True, exist_ok=True)
        self.fsync_interval_s = min(float(fsync_interval_s), 2.0)
        self.rows_written = 0
        from rugstat.common.durable import register_storage, repair_tree

        repair_tree(self.root)
        register_storage(self)
        self._handles: dict[tuple[str, str], object] = {}
        self._last_fsync = 0.0
        self._caches: dict[str, _TableCache] = {}
        self._pending: list[tuple[str, str]] = []  # (table, line) when Windows locks a file

    # -------------------------------------------------------------- writing
    def _path(self, table_name: str, day: str) -> Path:
        d = self.root / table_name / day
        d.mkdir(parents=True, exist_ok=True)
        return d / f"{table_name}__{self.writer}__{os.getpid()}.csv"

    def _handle(self, table_name: str, day: str):
        k = (table_name, day)
        h = self._handles.get(k)
        if h is None:
            # close handles of previous days (daily rotation)
            for (tn, dy), fh in list(self._handles.items()):
                if tn == table_name and dy != day:
                    fh.close()
                    del self._handles[(tn, dy)]
            p = self._path(table_name, day)
            new = not p.exists() or p.stat().st_size == 0
            h = open(p, "a", encoding="utf-8", newline="")
            if not new:
                # make sure a previous torn line from this same pid-file does not glue onto ours
                with open(p, "rb") as rf:
                    rf.seek(max(0, p.stat().st_size - 1))
                    if rf.read(1) != b"\n":
                        h.write("\n")
            if new:
                h.write(self._line(table(table_name).column_names))
            self._handles[k] = h
        return h

    @staticmethod
    def _line(values: list[str]) -> str:
        buf = io.StringIO()
        csv.writer(buf, lineterminator="\n").writerow(values)
        return buf.getvalue()

    def append_many(self, table_name: str, rows: list[dict]) -> list[dict]:
        self._check(table_name)
        t = table(table_name)
        out = []
        for row in rows:
            r = complete_row(table_name, row)
            line = self._line([_fmt(table_name, c, r.get(c)) for c in t.column_names])
            day = utc_day(r["ts_utc_ms"])
            try:
                h = self._handle(table_name, day)
                h.write(line)
                h.flush()
            except PermissionError:  # Windows: file locked by antivirus/Excel - retry later
                self._pending.append((table_name, line))
            out.append(r)
            self.rows_written += 1
        self._maybe_fsync()
        cache = self._caches.get(table_name)
        if cache is not None:
            cache.last_refresh = -1.0   # read-your-own-writes: force a re-read on next access
        return out

    def upsert(self, table_name: str, row: dict) -> dict:
        # CSV: an update = a new row version; latest ts_utc_ms wins on read.
        return self.append(table_name, row)

    def _maybe_fsync(self) -> None:
        if self._pending:
            pend, self._pending = self._pending, []
            for tn, line in pend:
                try:
                    h = self._handle(tn, utc_day(now_ms()))
                    h.write(line)
                    h.flush()
                except PermissionError:
                    self._pending.append((tn, line))
        if time.monotonic() - self._last_fsync >= self.fsync_interval_s:
            for h in self._handles.values():
                try:
                    os.fsync(h.fileno())
                except OSError:
                    pass
            self._last_fsync = time.monotonic()

    def close(self) -> None:
        self._maybe_fsync()
        for h in list(self._handles.values()):
            try:
                h.flush()
                os.fsync(h.fileno())
                h.close()
            except OSError:
                pass
        self._handles.clear()

    # -------------------------------------------------------------- reading
    def _cache(self, table_name: str) -> _TableCache:
        c = self._caches.get(table_name)
        if c is None:
            c = self._caches[table_name] = _TableCache(self.root, table_name)
        c.refresh(min_interval=0.0 if c.last_refresh <= 0 else self.REFRESH_S)
        return c

    def get_latest(self, table_name: str, key: dict) -> dict | None:
        c = self._cache(table_name)
        t = table(table_name)
        if t.keyed and set(key) == set(t.key):
            return c.latest.get(tuple(coerce(table_name, k, key[k]) for k in t.key))
        best = None
        for r in c.all_rows():
            if all(r.get(k) == v for k, v in key.items()):
                if best is None or r["ts_utc_ms"] >= best["ts_utc_ms"]:
                    best = r
        return best

    def latest_all(self, table_name: str, since_utc_ms: int | None = None) -> list[dict]:
        rows = self._cache(table_name).all_rows()
        if since_utc_ms is not None:
            rows = [r for r in rows if (r["ts_utc_ms"] or 0) >= since_utc_ms]
        return list(rows)

    def recent(self, table_name: str, since_utc_ms: int, mint: str | None = None,
               limit: int | None = None) -> list[dict]:
        c = self._cache(table_name)
        if mint is not None and c.has_mint and not c.t.keyed:
            src = c.by_mint.get(mint, [])
        else:
            src = c.all_rows()
            if mint is not None:
                src = [r for r in src if r.get("mint") == mint]
        rows = [r for r in src if (r["ts_utc_ms"] or 0) >= since_utc_ms]
        rows.sort(key=lambda r: r["ts_utc_ms"])
        if limit:
            rows = rows[-limit:]
        return rows

    def scan(self, table_name: str, from_utc_ms: int, to_utc_ms: int) -> Iterator[dict]:
        """Stream rows from disk for a time range (does not use the cache)."""
        base = self.root / table_name
        if not base.exists():
            return
        d0, d1 = utc_day(from_utc_ms), utc_day(to_utc_ms)
        for d in sorted(p for p in base.iterdir() if p.is_dir()):
            if d.name < d0 or d.name > d1:
                continue
            for f in sorted(d.iterdir()):
                if f.name.endswith(".csv") and Path(str(f) + ".gz").exists():
                    continue
                if not (f.name.endswith(".csv") or f.name.endswith(".csv.gz")):
                    continue
                for r in iter_csv_file(table_name, f):
                    if from_utc_ms <= (r["ts_utc_ms"] or 0) <= to_utc_ms:
                        yield r

    def count(self, table_name: str, since_utc_ms: int | None = None) -> int:
        if since_utc_ms is None:
            n = 0
            for _ in self.scan(table_name, 0, now_ms() + 86400_000):
                n += 1
            return n
        return len(self.recent(table_name, since_utc_ms))


def iter_csv_file(table_name: str, f: Path) -> Iterator[dict]:
    """Read one CSV (or .csv.gz) file, skipping a torn last line."""
    if f.name.endswith(".gz"):
        with gzip.open(f, "rb") as fh:
            data = fh.read()
    else:
        with open(f, "rb") as fh:
            data = fh.read()
    end = data.rfind(b"\n")
    if end < 0:
        return
    text = data[: end + 1].decode("utf-8", errors="replace")
    header = None
    for values in csv.reader(io.StringIO(text)):
        if not values:
            continue
        if header is None:
            header = values
            continue
        r = _parse(table_name, header, values)
        if r is not None:
            yield r


def gzip_old_days(root: Path, keep_days: int = 1) -> int:
    """Gzip CSV files of finished UTC days (maintenance job). Returns files compressed."""
    root = Path(root)
    today = utc_day(now_ms())
    n = 0
    if not root.exists():
        return 0
    for tdir in root.iterdir():
        if not tdir.is_dir():
            continue
        days = sorted(p for p in tdir.iterdir() if p.is_dir())
        for d in days:
            if d.name >= today:
                continue
            for f in d.glob("*.csv"):
                gz = Path(str(f) + ".gz")
                if gz.exists():
                    continue
                with open(f, "rb") as src, gzip.open(gz, "wb") as dst:
                    dst.write(src.read())
                os.remove(f)
                n += 1
    return n
