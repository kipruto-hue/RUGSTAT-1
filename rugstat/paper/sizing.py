"""Conviction sizing. Manual and auto stay available; this is the default.

Base percent of current equity comes from the score band. Trader quality, a hold
above $10K, and buy pressure can raise it. Thin liquidity and weak structure
lower it. Three caps always apply: 15% of equity, 2% of pool liquidity, and the
room left under 50% total open exposure.
"""
from __future__ import annotations


def _clamp(v: float, lo: float, hi: float) -> float:
    return max(lo, min(hi, v))


def score_base_pct(score: float) -> tuple[float, str]:
    score = float(score or 0)
    if score < 78:
        t = _clamp((score - 70) / 7, 0, 1)
        return 0.03 + t * 0.02, "70-77"
    if score < 85:
        t = _clamp((score - 78) / 6, 0, 1)
        return 0.06 + t * 0.04, "78-84"
    t = _clamp((score - 85) / 15, 0, 1)
    return 0.10 + t * 0.05, "85+"


def _quality_trader(trader: dict) -> bool:
    category = trader.get("category") or ""
    if category in ("large_whale", "medium_ultra_sniper"):
        return True
    win = trader.get("win_rate")
    closes = trader.get("closes_30d")
    if win is None or closes is None:
        return False
    try:
        return float(win) >= 0.5 and float(closes) >= 30
    except (TypeError, ValueError):
        return False


def conviction_size(*, score: float, equity_usd: float, sol_usd: float | None, liquidity_usd: float | None,
                    open_exposure_usd: float, traders: list[dict] | None, rule_values: dict | None,
                    holding_above_10k: bool, max_single_pct: float = 15, max_total_pct: float = 50,
                    max_liquidity_pct: float = 2, confluence_mult: float = 1.0, chase_mult: float = 1.0) -> dict:
    """Return the SOL size and every factor. size_sol is 0 when a price or room is missing."""
    rules = rule_values or {}
    base, band = score_base_pct(score)
    traders = list(traders or [])
    from rugstat.matching.tiers import trader_factor as tier_factor
    if any(t.get("tier") for t in traders):
        tiered = tier_factor(traders)
        trader_factor = tiered["factor"]
        trader_uncapped = tiered["uncapped"]
        quality = [t for t in traders if t.get("tier") in ("A", "B")]
        other = len(traders) - len(quality)
    else:
        quality = [t for t in traders if _quality_trader(t)]
        other = len(traders) - len(quality)
        trader_uncapped = 1.0 + 0.05 * len(quality) + 0.02 * max(other, 0)
        trader_factor = min(1.25, trader_uncapped)
    tenk_factor = 1.08 if holding_above_10k else 1.0
    pressure = rules.get("buy_pressure")
    if pressure is None:
        pressure_factor = 1.0
    else:
        pressure_factor = 0.85 + 0.30 * _clamp(float(pressure), 0, 1)
    structure = [rules.get(k) for k in ("early_structure", "holder_spread") if rules.get(k) is not None]
    if structure:
        rug_factor = 0.75 + 0.25 * (sum(float(v) for v in structure) / len(structure))
    else:
        rug_factor = 1.0
    if liquidity_usd is None:
        liq_factor = 1.0
    elif float(liquidity_usd) < 15_000:
        liq_factor = 0.70
    elif float(liquidity_usd) < 30_000:
        liq_factor = 0.85
    else:
        liq_factor = 1.0
    raw = base * trader_factor * tenk_factor * pressure_factor * rug_factor * liq_factor
    raw *= float(confluence_mult or 1) * float(chase_mult or 1)
    single_cap = float(max_single_pct) / 100
    pct = min(raw, single_cap)
    equity = max(float(equity_usd or 0), 0)
    size_usd = equity * pct
    binding = "none"
    if raw > single_cap + 1e-12:
        binding = "single_trade"
    liq_cap = None
    if liquidity_usd is not None and float(liquidity_usd) > 0:
        liq_cap = float(liquidity_usd) * float(max_liquidity_pct) / 100
        if size_usd > liq_cap + 1e-9:
            size_usd = liq_cap
            binding = "liquidity"
    room = equity * float(max_total_pct) / 100 - max(float(open_exposure_usd or 0), 0)
    if size_usd > room + 1e-9:
        size_usd = max(room, 0)
        binding = "exposure"
    size_sol = None
    if not sol_usd or float(sol_usd) <= 0:
        size_sol = 0.0
        binding = "no_sol_price"
    else:
        size_sol = round(size_usd / float(sol_usd), 6) if size_usd > 0 else 0.0
    return {
        "mode": "conviction",
        "score": score,
        "score_band": band,
        "base_pct": round(base, 4),
        "trader_count": len(traders),
        "quality_traders": len(quality),
        "trader_factor": round(trader_factor, 4),
        "trader_factor_uncapped": round(trader_uncapped, 4),
        "confluence_mult": float(confluence_mult or 1),
        "chase_mult": float(chase_mult or 1),
        "above_10k": bool(holding_above_10k),
        "above_10k_factor": tenk_factor,
        "buy_pressure": None if pressure is None else round(float(pressure), 4),
        "buy_pressure_factor": round(pressure_factor, 4),
        "rug_factor": round(rug_factor, 4),
        "liquidity_usd": None if liquidity_usd is None else float(liquidity_usd),
        "liquidity_factor": liq_factor,
        "liquidity_cap_usd": None if liq_cap is None else round(liq_cap, 2),
        "raw_pct": round(raw, 4),
        "single_cap_pct": single_cap,
        "equity_usd": round(equity, 2),
        "open_exposure_usd": round(float(open_exposure_usd or 0), 2),
        "exposure_room_usd": round(max(room, 0), 2),
        "size_pct": round((size_usd / equity), 4) if equity else 0,
        "size_usd": round(size_usd, 2),
        "size_sol": size_sol,
        "sol_usd": sol_usd,
        "binding": binding,
    }
