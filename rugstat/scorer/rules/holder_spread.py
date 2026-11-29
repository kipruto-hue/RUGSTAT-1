"""holder_spread (bonding curve, pool and known program accounts excluded)."""
from rugstat.scorer.rules.common import lin


def compute(top_10_pct, top_1_pct, params=None) -> float:
    p = params or {}
    if top_10_pct is None or top_1_pct is None:
        return 0.0
    return (0.7 * (1 - lin(top_10_pct, p.get("top10_lo", 20), p.get("top10_hi", 40)))
            + 0.3 * (1 - lin(top_1_pct, p.get("top1_lo", 5), p.get("top1_hi", 15))))
