"""Manual inputs Erick drops into config/manual_inputs/: callouts.csv and narrative_notes.csv."""
from __future__ import annotations

import csv
import hashlib
import uuid
from pathlib import Path

from rugstat.common.time import now_ms, parse_local


def _rows(path: Path) -> list[dict]:
    if not path.exists():
        return []
    with open(path, encoding="utf-8") as f:
        return list(csv.DictReader(line for line in f if line.strip() and not line.lstrip().startswith("#")))


def stable_id(*parts) -> str:
    return str(uuid.UUID(hashlib.sha256("|".join(map(str, parts)).encode()).hexdigest()[:32]))


def read_callouts(path: Path, tracked: set[str], coins_by_ticker: dict[str, str]) -> list[dict]:
    out = []
    for r in _rows(path):
        try:
            posted = parse_local(r["posted_local"]) if r.get("posted_local") else now_ms()
        except ValueError:
            continue
        mint = (r.get("mint") or "").strip() or coins_by_ticker.get((r.get("ticker") or "").strip().upper())
        sid = (r.get("source_id") or "").strip() or stable_id(r.get("posted_local"), r.get("poster_wallet"), mint, r.get("text"))
        w = (r.get("poster_wallet") or "").strip() or None
        out.append({"id": stable_id("callout", sid), "source": "manual", "source_id": sid, "poster_wallet": w,
                    "poster_x_handle": r.get("poster_x_handle") or None, "is_tracked": bool(w and w in tracked),
                    "mint": mint, "ticker_raw": r.get("ticker"), "text": r.get("text"), "posted_utc_ms": posted})
    return out


def read_notes(path: Path) -> list[dict]:
    out = []
    for r in _rows(path):
        try:
            t = parse_local(r["noted_local"]) if r.get("noted_local") else now_ms()
        except ValueError:
            continue
        kws = [k.strip().lower() for k in (r.get("keywords") or "").replace(",", ";").split(";") if k.strip()]
        if not kws:
            continue
        out.append({"id": stable_id("note", r.get("noted_local"), r.get("keywords"), r.get("text")),
                    "source": r.get("source") or "manual_note", "source_account": r.get("source_account"),
                    "text": r.get("text"), "keywords": kws, "source_utc_ms": t,
                    "weight": float(r.get("weight") or 1.0)})
    return out
