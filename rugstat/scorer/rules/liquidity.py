from rugstat.scorer.rules.common import lin


def compute(liquidity_usd, params=None) -> float:
    p = params or {}
    if liquidity_usd is None:
        return 0.0
    return lin(liquidity_usd, p.get("liq_lo", 10_000), p.get("liq_hi", 50_000))
