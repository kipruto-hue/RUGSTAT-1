"""$10K market-cap line. Does not change gates.

`pre_10k` means we have not yet seen this coin at or above $10K.
The first stored observation at or above $10K is `crossed_10k_utc_ms`.
An earlier observation replaces a later one. A missing price stays missing.
"""
from __future__ import annotations

TEN_K = 10_000.0


def observe_mcap(prev_crossed, mcap, ts) -> tuple[int | None, str | None]:
    if mcap is None or ts is None:
        return (int(prev_crossed) if prev_crossed else None), None
    try:
        mcap_f = float(mcap)
        ts_i = int(ts)
    except (TypeError, ValueError):
        return (int(prev_crossed) if prev_crossed else None), None
    if mcap_f >= TEN_K:
        crossed = ts_i if prev_crossed is None else min(int(prev_crossed), ts_i)
        return crossed, "above_10k"
    if prev_crossed is None:
        return None, "pre_10k"
    return int(prev_crossed), "retrace"


def annotate_trade(row: dict, coin: dict | None) -> dict:
    """Copy the observed entry mcap and the coin's first $10K cross onto a trade. No estimates."""
    mcap = row.get("mcap_at_trade_usd")
    if mcap is None:
        mcap = row.get("mcap_at_entry")
    prev = (coin or {}).get("crossed_10k_utc_ms")
    crossed, _stage = observe_mcap(prev, mcap, row.get("block_utc_ms"))
    row["mcap_at_entry"] = mcap
    row["crossed_10k_utc_ms"] = crossed if crossed is not None else prev
    return row


def stamp_coin(storage, mint: str, mcap, ts) -> dict | None:
    """Merge stage / crossed_10k onto an existing coin. Does not create a coin from nothing."""
    coin = storage.get_latest("coins", {"mint": mint})
    if not coin:
        return None
    crossed, stage = observe_mcap(coin.get("crossed_10k_utc_ms"), mcap, ts)
    fields = {}
    if crossed != coin.get("crossed_10k_utc_ms") and crossed is not None:
        fields["crossed_10k_utc_ms"] = crossed
    if stage and stage != coin.get("stage"):
        fields["stage"] = stage
    if not fields:
        return coin
    storage.upsert("coins", {**coin, **fields, "mint": mint, "ts_utc_ms": None, "local_ts": None})
    return {**coin, **fields}
