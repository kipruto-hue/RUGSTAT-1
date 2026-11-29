"""Load the bundled wallet seed once. Existing rows are left alone."""
from __future__ import annotations

import csv
import re
from pathlib import Path

from rugstat.common.config import ROOT
from rugstat.common.time import now_ms
from rugstat.dashboard.wallets_io import valid_address

SEED = ROOT / "data" / "seed"
_TWITTER = re.compile(r"twitter:\s*@([A-Za-z0-9_]+)")


def _detail(path: Path) -> dict[str, dict]:
    if not path.exists():
        return {}
    out = {}
    with path.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            addr = (row.get("address") or "").strip()
            if valid_address(addr):
                out[addr] = row
    return out


def import_seed(storage, seed_dir: Path | None = None) -> dict:
    """Insert seed wallets that are not already tracked. Returns counts."""
    seed_dir = Path(seed_dir) if seed_dir else SEED
    src = seed_dir / "wallets_all_import.csv"
    if not src.exists():
        return {"added": 0, "skipped": 0, "invalid": 0, "present": 0}
    detail = _detail(seed_dir / "wallets_detail.csv")
    known = {r["wallet"]: r for r in storage.latest_all("tracked_wallets") if r.get("wallet")}
    added = skipped = invalid = present = 0
    with src.open(encoding="utf-8", newline="") as handle:
        for row in csv.DictReader(handle):
            addr = (row.get("address") or "").strip()
            if not valid_address(addr):
                invalid += 1
                continue
            if addr in known:
                present += 1
                continue
            meta = detail.get(addr) or {}
            note = meta.get("notes") or ""
            handle_match = _TWITTER.search(note)
            windows = (meta.get("windows") or "").strip()
            storage.upsert("tracked_wallets", {
                "wallet": addr,
                "label": (meta.get("label") or row.get("name") or "").strip(),
                "x_handle": handle_match.group(1) if handle_match else "",
                "source": (meta.get("source") or "seed").strip(),
                "active": True,
                "added_utc_ms": now_ms(),
                "note": f"windows={windows}" if windows else "seed",
                "backfilled": False,
            })
            known[addr] = {"wallet": addr}
            added += 1
    return {"added": added, "skipped": skipped, "invalid": invalid, "present": present}


def wallet_status(storage, status_dir: Path | None = None) -> dict:
    from rugstat.common.time import now_ms as _now

    wallets = [r for r in storage.latest_all("tracked_wallets") if r.get("wallet")]
    trades = storage.latest_all("whale_trades")
    with_trades = {t.get("wallet") for t in trades if t.get("wallet")}
    last = 0
    for t in trades:
        last = max(last, int(t.get("block_utc_ms") or t.get("ts_utc_ms") or 0))
    subscribed = False
    if status_dir:
        path = Path(status_dir) / "wallet-tracker.json"
        if path.exists():
            import json
            try:
                payload = json.loads(path.read_text(encoding="utf-8"))
                subscribed = bool(payload.get("subscribed")) and _now() - int(payload.get("ts") or 0) < 120_000
            except (ValueError, TypeError):
                subscribed = False
    return {
        "tracked": len(wallets),
        "with_trades": len(with_trades & {w["wallet"] for w in wallets}),
        "backfilled": sum(1 for w in wallets if w.get("backfilled")),
        "last_trade_ms": last or None,
        "tracker_subscribed": subscribed,
    }
