"""Load optional leaderboard and detail seeds. Missing files are not an error."""
from __future__ import annotations

import csv
from pathlib import Path


def _num(value):
    if value is None or value == "":
        return None
    try:
        return float(str(value).replace(",", "").replace("$", "").replace("%", ""))
    except ValueError:
        return None


def load_reference_csv(path: Path, *, source: str = "seed") -> list[dict]:
    if not path.exists():
        return []
    rows = []
    with path.open(encoding="utf-8", newline="") as handle:
        for raw in csv.DictReader(handle):
            wallet = (raw.get("address") or raw.get("wallet") or "").strip()
            if not wallet:
                continue
            rows.append({
                "wallet": wallet,
                "source": (raw.get("source") or source).strip(),
                "window": (raw.get("windows") or raw.get("window") or "All").strip(),
                "profit_usd": _num(raw.get("pnl") or raw.get("profit") or raw.get("profit_usd")),
                "win_rate": _num(raw.get("win_rate")),
                "trades": _num(raw.get("trade_count") or raw.get("trades")),
                "collected_date": (raw.get("date_collected") or raw.get("collected_date") or "").strip(),
                "label": (raw.get("label") or raw.get("name") or "").strip(),
            })
    return rows


def load_seed_references(seed_dir: Path) -> list[dict]:
    """Detail file is bundled. The leaderboard file is optional."""
    rows = load_reference_csv(seed_dir / "wallets_detail.csv", source="detail")
    rows.extend(load_reference_csv(seed_dir / "pumpfun_leaderboard.csv", source="pumpfun_lb"))
    return rows
