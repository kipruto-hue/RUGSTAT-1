"""buy_pressure over the last 10 min."""
from rugstat.scorer.rules.common import clamp, lin


def compute(buy_vol, sell_vol, buys, sells, unique_buyers_10m, params=None) -> float:
    p = params or {}
    if buy_vol is None or sell_vol is None or buys is None or sells is None:
        return 0.0
    tv, tc = buy_vol + sell_vol, buys + sells
    if tv <= 0 or tc <= 0:
        return 0.0
    rv, rc = buy_vol / tv, buys / tc
    v = 0.6 * lin(rv, 0.50, 0.70) + 0.4 * lin(rc, 0.50, 0.70)
    return v * clamp((unique_buyers_10m or 0) / p.get("buyers_full", 15))
