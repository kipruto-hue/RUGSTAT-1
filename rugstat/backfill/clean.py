"""Dedupe, drop, and flag. Never invent a missing value."""
from __future__ import annotations

import math


def _bad_amount(value) -> bool:
    if value is None:
        return True
    try:
        number = float(value)
    except (TypeError, ValueError):
        return True
    return not math.isfinite(number) or number == 0


def clean_rows(candidates: list[dict], seen: set[tuple] | None = None) -> tuple[list[dict], dict]:
    """Return kept rows and a validation report.

    `seen` holds (signature, wallet, mint) already stored or already emitted.
    """
    seen = seen if seen is not None else set()
    kept: list[dict] = []
    reasons: dict[str, int] = {}

    def drop(reason: str) -> None:
        reasons[reason] = reasons.get(reason, 0) + 1

    for row in candidates:
        if row.get("failed"):
            drop("failed")
            continue
        signature, wallet, mint = row.get("signature"), row.get("wallet"), row.get("mint")
        if not signature or not wallet or not mint or not row.get("side"):
            drop("missing_identity")
            continue
        key = (signature, wallet, mint)
        if key in seen:
            drop("duplicate")
            continue
        if _bad_amount(row.get("token_amount")) or _bad_amount(row.get("sol_amount")):
            drop("zero_or_nan_amount")
            continue
        seen.add(key)
        kept.append({k: v for k, v in row.items() if k != "failed"})
    flagged = sum(1 for row in kept if row.get("quality") == "flagged")
    return kept, {
        "rows_in": len(candidates),
        "rows_kept": len(kept),
        "rows_flagged": flagged,
        "rows_dropped": len(candidates) - len(kept),
        "reasons": reasons,
    }


def coin_age_s(block_utc_ms, launch_utc_ms) -> int | None:
    if block_utc_ms is None or launch_utc_ms is None:
        return None
    try:
        return int((int(block_utc_ms) - int(launch_utc_ms)) / 1000)
    except (TypeError, ValueError):
        return None


def attach_coin_age(rows: list[dict], launches: dict[str, int]) -> None:
    for row in rows:
        row["coin_age_s"] = coin_age_s(row.get("block_utc_ms"), launches.get(row.get("mint")))
