"""CSV -> Postgres importer (laptop data onto the Mac mini).

  python -m rugstat import-csv --from ./data/csv [--dry-run]

* Idempotent: every file is hashed (sha256) and recorded in import_log; a
  file already imported is skipped.  Rows use ON CONFLICT so re-runs never
  duplicate.
* Keyed tables (row versions): only the newest version per key is kept
  (newer ts_utc_ms wins, also against rows already in the database).
* Torn last lines are skipped; .csv.gz files are read directly.
* Prints a per-table report: files, rows read, rows inserted, skipped.
"""
from __future__ import annotations

import hashlib
from pathlib import Path

from rugstat.common.time import now_ms
from rugstat.storage.csv_backend import iter_csv_file
from rugstat.storage.registry import T


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for chunk in iter(lambda: f.read(1 << 20), b""):
            h.update(chunk)
    return h.hexdigest()


def import_csv(src: Path | str, storage, *, dry_run: bool = False, batch: int = 2000) -> dict:
    src = Path(src)
    report: dict[str, dict] = {}
    files_by_table: dict[str, list[Path]] = {}
    for tdir in sorted(p for p in src.iterdir() if p.is_dir()) if src.exists() else []:
        if tdir.name not in T:
            continue
        for f in sorted(tdir.rglob("*")):
            if f.is_file() and (f.name.endswith(".csv") or f.name.endswith(".csv.gz")):
                if f.name.endswith(".csv") and Path(str(f) + ".gz").exists():
                    continue
                files_by_table.setdefault(tdir.name, []).append(f)
    for tname, files in files_by_table.items():
        t = T[tname]
        rep = report.setdefault(tname, {"files": 0, "files_skipped": 0, "rows_read": 0, "rows_written": 0})
        for f in files:
            digest = sha256_file(f)
            if storage.get_latest("import_log", {"sha256": digest}):
                rep["files_skipped"] += 1
                continue
            rep["files"] += 1
            rows = list(iter_csv_file(tname, f))
            rep["rows_read"] += len(rows)
            if t.keyed:  # DISTINCT ON key: newest version
                best: dict[tuple, dict] = {}
                for r in rows:
                    k = tuple(r.get(c) for c in t.key)
                    if k not in best or r["ts_utc_ms"] >= best[k]["ts_utc_ms"]:
                        best[k] = r
                rows = list(best.values())
            if not dry_run:
                for i in range(0, len(rows), batch):
                    storage.append_many(tname, rows[i:i + batch])
                storage.upsert("import_log", {"file_path": str(f), "sha256": digest, "table_name": tname,
                                              "rows": len(rows), "imported_utc_ms": now_ms()})
            rep["rows_written"] += len(rows)
    return report


def print_report(report: dict) -> None:
    print(f"{'table':24} {'files':>6} {'skipped':>8} {'read':>10} {'written':>10}")
    for t, r in sorted(report.items()):
        print(f"{t:24} {r['files']:>6} {r['files_skipped']:>8} {r['rows_read']:>10} {r['rows_written']:>10}")
