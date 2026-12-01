"""Round-trip cost hurdle and a per-trade fee split. Paper only."""
from __future__ import annotations

from rugstat.paper.fees import fixed_fee, round_trip_cost_pct


def hurdle_pct(fees: dict, size_sol: float, *, edge: float = 1.0, slippage_pct: float = 0.0) -> float:
    """Percent the price must rise before a round trip is net-positive."""
    pct = round_trip_cost_pct(fees) * float(edge)
    if size_sol and size_sol > 0:
        pct += (2 * fixed_fee(fees) / float(size_sol)) * 100
    pct += max(0.0, float(slippage_pct or 0)) * 2
    return pct


def expected_move_pct(payload: dict, price: dict, exits: dict) -> float:
    """A stated expectation wins. Otherwise a positive 5-minute move. Otherwise the planned take-profit."""
    if payload.get("expected_move_pct") is not None:
        return float(payload["expected_move_pct"])
    change = price.get("price_change_5m_pct")
    if change is not None and float(change) > 0:
        return float(change)
    return float(exits.get("take_profit_pct", 100))


def move_clears_fees(move_pct: float, hurdle: float) -> bool:
    return float(move_pct) + 1e-9 >= float(hurdle)


def fee_breakdown(*, size_sol: float, entry_fees: float, exit_fees: float, entry_slip_pct: float,
                  exit_slip_pct: float, net_sol: float, hold_s, exit_reason: str, priority_sol: float) -> dict:
    """Gross is net plus every fee we logged. Slippage is an estimate from the fill's slip percent."""
    swap = max(0.0, float(entry_fees or 0) + float(exit_fees or 0) - 2 * priority_sol)
    slip = size_sol * (max(0.0, float(entry_slip_pct or 0)) + max(0.0, float(exit_slip_pct or 0))) / 100
    fees_total = float(entry_fees or 0) + float(exit_fees or 0)
    return {
        "gross_sol": (net_sol or 0) + fees_total,
        "swap_fees_sol": round(swap, 8),
        "priority_fees_sol": round(2 * priority_sol, 8),
        "slippage_est_sol": round(slip, 8),
        "fees_sol": round(fees_total, 8),
        "net_sol": net_sol,
        "hold_s": hold_s,
        "exit_reason": exit_reason,
    }
