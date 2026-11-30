"""Feature row at score time. Missing inputs stay missing and are filled with 0 only at train time."""
from __future__ import annotations

FEATURES = [
    "mcap_usd", "age_s", "hour",
    "whale_signal", "buy_pressure", "early_structure", "holder_spread",
    "narrative_match", "momentum", "liquidity", "callout_signal",
    "tracked_traders", "quality_traders", "confluence_clusters",
]


def feature_row(score: dict) -> dict:
    inputs = score.get("inputs") or {}
    values = inputs.get("rule_values") or {}
    # component columns live on the score row when the scorer wrote them
    def val(name):
        if score.get(name) is not None:
            return score.get(name)
        return values.get(name)
    hour = None
    local = score.get("local_ts") or ""
    if "T" in str(local) and len(str(local)) >= 13:
        try:
            hour = int(str(local)[11:13])
        except ValueError:
            hour = None
    return {
        "mcap_usd": score.get("mcap_at_score_usd") or inputs.get("market_cap_usd"),
        "age_s": score.get("coin_age_s") or inputs.get("coin_age_s"),
        "hour": hour if hour is not None else inputs.get("local_hour"),
        "whale_signal": val("whale_signal"),
        "buy_pressure": val("buy_pressure"),
        "early_structure": val("early_structure"),
        "holder_spread": val("holder_spread"),
        "narrative_match": val("narrative_match"),
        "momentum": val("momentum"),
        "liquidity": val("liquidity"),
        "callout_signal": val("callout_signal"),
        "tracked_traders": inputs.get("tracked_traders"),
        "quality_traders": inputs.get("quality_traders"),
        "confluence_clusters": inputs.get("confluence_clusters"),
        "ts": score.get("ts_utc_ms") or score.get("score_utc_ms") or 0,
        "score_id": score.get("id") or score.get("score_id"),
    }


def matrix(rows: list[dict]) -> list[list[float]]:
    out = []
    for row in rows:
        out.append([0.0 if row.get(name) is None else float(row[name]) for name in FEATURES])
    return out
