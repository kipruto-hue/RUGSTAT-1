"""whale_signal: noisy-OR over tracked wallets that bought in the last 10 min and still hold >= 50%.

A callout with no buy contributes 0 (a callout alone never creates a signal).
"""
from rugstat.scorer.rules.common import clamp, lin

DEFAULT_BASE = {"large_whale": 0.70, "medium_ultra_sniper": 0.60, "other": 0.35, "excluded": 0.0}


def fresh(age_s: float) -> float:
    if age_s <= 120:
        return 1.0
    return lin(600 - age_s, 0, 480) * 0.7 + 0.3


def late(mcap_now: float | None, mcap_at_buy: float | None) -> float:
    if not mcap_now or not mcap_at_buy:
        return 1.0
    return clamp(1 - (mcap_now / mcap_at_buy - 1) / 4)


def wallet_score(category: str, is_callout: bool, age_s: float, mcap_now, mcap_at_buy, params=None) -> float:
    p = params or {}
    base = (p.get("whale_base") or DEFAULT_BASE).get(category or "other", 0.35)
    boost = p.get("callout_boost", 0.15) if is_callout else 0.0
    return min(0.95, (base + boost) * fresh(age_s) * late(mcap_now, mcap_at_buy))


def compute(buys: list[dict], mcap_now: float | None, params: dict | None = None) -> float:
    """buys: [{category, is_callout, age_s, mcap_at_buy, held_frac}]"""
    p = params or {}
    window = p.get("whale_window_s", 600)
    min_hold = p.get("whale_min_hold_frac", 0.5)
    prod = 1.0
    for b in buys:
        if b.get("age_s", 1e9) > window or b.get("held_frac", 1.0) < min_hold:
            continue
        s = wallet_score(b.get("category"), bool(b.get("is_callout")), b["age_s"], mcap_now, b.get("mcap_at_buy"), p)
        prod *= (1 - s)
    return 1 - prod
