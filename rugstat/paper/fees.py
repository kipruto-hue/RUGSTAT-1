"""Fill + fee model for the Test Engine (paper only).

* pump.fun bonding curve fee 1.25% (0.30 creator + 0.95 protocol); PumpSwap tiers when graduated
* PumpPortal Local API fee 0.5%
* base fee 5,000 lamports + priority fee (default 0.0005 SOL) per transaction
* slippage: exact constant-product on the curve's virtual reserves; graduated: impact = size / quote reserve
"""
from __future__ import annotations

from dataclasses import dataclass

LAMPORTS = 1_000_000_000


@dataclass
class Fill:
    sol: float              # SOL spent (buy) or received net (sell)
    tokens: float
    avg_price_sol: float    # SOL per token, before percentage fees
    spot_price_sol: float
    slippage_pct: float
    fees_sol: float


def pct_fee(fees: dict, graduated: bool, mcap_usd: float | None) -> float:
    venue = float(fees.get("pump_curve_fee_pct", 1.25))
    if graduated:
        venue = 1.25
        for t in fees.get("pumpswap_fee_tiers") or []:
            if (mcap_usd or 0) <= float(t["max_mcap_usd"]):
                venue = float(t["fee_pct"])
                break
    return (venue + float(fees.get("pumpportal_fee_pct", 0.5))) / 100


def fixed_fee(fees: dict) -> float:
    return float(fees.get("base_fee_lamports", 5000)) / LAMPORTS + float(fees.get("priority_fee_sol", 0.0005))


def buy(size_sol: float, spot_price: float, fees: dict, *, v_sol: float | None = None, v_tokens: float | None = None,
        graduated: bool = False, mcap_usd: float | None = None, quote_reserve_sol: float | None = None) -> Fill:
    pf = pct_fee(fees, graduated, mcap_usd)
    pct_cost = size_sol * pf
    sol_in = size_sol - pct_cost
    if not graduated and v_sol and v_tokens:
        k = v_sol * v_tokens
        tokens = v_tokens - k / (v_sol + sol_in)
        spot = v_sol / v_tokens
    else:
        q = quote_reserve_sol or float(fees.get("graduated_quote_reserve_sol", 85))
        impact = sol_in / q
        spot = spot_price
        tokens = sol_in / (spot * (1 + impact))
    avg = sol_in / tokens if tokens > 0 else float("inf")
    return Fill(sol=size_sol, tokens=tokens, avg_price_sol=avg, spot_price_sol=spot,
                slippage_pct=(avg / spot - 1) * 100 if spot else 0.0, fees_sol=pct_cost + fixed_fee(fees))


def sell(tokens: float, spot_price: float, fees: dict, *, v_sol: float | None = None, v_tokens: float | None = None,
         graduated: bool = False, mcap_usd: float | None = None, quote_reserve_sol: float | None = None) -> Fill:
    if not graduated and v_sol and v_tokens:
        k = v_sol * v_tokens
        gross = v_sol - k / (v_tokens + tokens)
        spot = v_sol / v_tokens
    else:
        q = quote_reserve_sol or float(fees.get("graduated_quote_reserve_sol", 85))
        spot = spot_price
        notional = tokens * spot
        impact = notional / q
        gross = notional * max(0.0, 1 - impact)
    pf = pct_fee(fees, graduated, mcap_usd)
    fee = gross * pf + fixed_fee(fees)
    avg = gross / tokens if tokens > 0 else 0.0
    return Fill(sol=gross - fee, tokens=tokens, avg_price_sol=avg, spot_price_sol=spot,
                slippage_pct=(1 - avg / spot) * 100 if spot else 0.0, fees_sol=fee)


def round_trip_cost_pct(fees: dict) -> float:
    """Percentage-fee cost of a buy + sell on the curve (excl. fixed fees and slippage)."""
    return 2 * pct_fee(fees, False, None) * 100
