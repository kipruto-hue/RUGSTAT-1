"""Append public wallet addresses to config/tracked_wallets.csv.

Validation only. No keys. Profiles are refreshed from trades already in storage.
"""
from __future__ import annotations

import csv
import io
from pathlib import Path

from rugstat.common.config import ROOT
from rugstat.common.time import now_ms

B58 = set("123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz")
HEADER = ["wallet", "label", "x_handle", "source", "active", "note"]


def wallets_path() -> Path:
    import os
    override = os.environ.get("RUGSTAT_WALLETS_CSV", "").strip()
    return Path(override) if override else ROOT / "config" / "tracked_wallets.csv"


def valid_address(value: str) -> bool:
    text = (value or "").strip()
    return 32 <= len(text) <= 44 and all(ch in B58 for ch in text)


def parse_wallet_csv(text: str) -> tuple[list[dict], list[str]]:
    """Accept name,address or the tracked_wallets header. Returns rows and error strings."""
    errors = []
    rows = []
    seen = set()
    sample = text.lstrip("\ufeff")
    if not sample.strip():
        return [], ["empty file"]
    reader = csv.DictReader(io.StringIO(sample))
    fields = [f.strip().lower() for f in (reader.fieldnames or []) if f]
    # no header: treat each line as address or name,address
    if not fields or not ({"address", "wallet"} & set(fields)):
        plain = csv.reader(io.StringIO(sample))
        for lineno, cols in enumerate(plain, start=1):
            if not cols or not any(c.strip() for c in cols):
                continue
            if cols[0].strip().startswith("#"):
                continue
            if len(cols) == 1:
                label, address = "", cols[0].strip()
            else:
                label, address = cols[0].strip(), cols[1].strip()
            _take(rows, errors, seen, label, address, lineno)
        return rows, errors
    addr_key = "address" if "address" in fields else "wallet"
    name_key = "name" if "name" in fields else "label" if "label" in fields else None
    for lineno, raw in enumerate(reader, start=2):
        lowered = {(k or "").strip().lower(): (v or "").strip() for k, v in raw.items()}
        if lowered.get(addr_key, "").startswith("#"):
            continue
        label = lowered.get(name_key, "") if name_key else ""
        _take(rows, errors, seen, label, lowered.get(addr_key, ""), lineno, extra=lowered)
    return rows, errors


def _take(rows, errors, seen, label, address, lineno, extra=None):
    if not address:
        errors.append(f"line {lineno}: missing address")
        return
    if not valid_address(address):
        errors.append(f"line {lineno}: {address} is not a base58 address of 32–44 characters")
        return
    if address in seen:
        errors.append(f"line {lineno}: duplicate {address} in this file")
        return
    seen.add(address)
    extra = extra or {}
    rows.append({
        "wallet": address,
        "label": label or extra.get("label") or "",
        "x_handle": extra.get("x_handle", ""),
        "source": extra.get("source") or "csv_import",
        "active": extra.get("active") or "true",
        "note": extra.get("note") or "",
    })


def _existing(path: Path) -> set[str]:
    if not path.exists():
        return set()
    found = set()
    with path.open(encoding="utf-8") as handle:
        for line in handle:
            if not line.strip() or line.lstrip().startswith("#") or line.lower().startswith("wallet,"):
                continue
            wallet = line.split(",", 1)[0].strip()
            if valid_address(wallet):
                found.add(wallet)
    return found


def append_wallets(path: Path, rows: list[dict]) -> dict:
    path.parent.mkdir(parents=True, exist_ok=True)
    have = _existing(path)
    added, skipped = [], []
    for row in rows:
        if row["wallet"] in have:
            skipped.append(row["wallet"])
            continue
        added.append(row)
        have.add(row["wallet"])
    new_file = not path.exists()
    with path.open("a", encoding="utf-8", newline="") as handle:
        writer = csv.DictWriter(handle, fieldnames=HEADER)
        if new_file:
            writer.writeheader()
        for row in added:
            writer.writerow({k: row.get(k, "") for k in HEADER})
    return {"added": added, "skipped": skipped}


def refresh_profiles(storage, rows: list[dict]) -> int:
    """Upsert the new wallets and rebuild profiles from trades already stored."""
    if not rows:
        return 0
    from rugstat.profiler.profiler import Profiler

    known = {r["wallet"]: r for r in storage.latest_all("tracked_wallets")}
    for row in rows:
        cur = known.get(row["wallet"]) or {}
        active = str(row.get("active", "true")).lower() != "false"
        storage.upsert("tracked_wallets", {
            **cur, "wallet": row["wallet"], "label": row.get("label") or cur.get("label"),
            "x_handle": row.get("x_handle") or cur.get("x_handle"),
            "source": row.get("source") or cur.get("source") or "csv_import",
            "active": active, "added_utc_ms": cur.get("added_utc_ms") or now_ms(),
            "note": row.get("note") or cur.get("note"), "ts_utc_ms": None, "local_ts": None,
        })
    Profiler(storage=storage).refresh_profiles(now_ms())
    return len(rows)
