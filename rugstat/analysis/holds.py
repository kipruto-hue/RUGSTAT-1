"""Hold-time study for tracked winners and for our own paper trades.

The proposal is a suggestion. Nothing here writes the live exit config.
"""
from __future__ import annotations

import json
from pathlib import Path


def _median(xs: list[float]) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])


def _pct(xs: list[float], p: float) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    idx = min(len(s) - 1, max(0, int(round((len(s) - 1) * p))))
    return s[idx]


def trader_holds(positions: list[dict]) -> dict:
    winners = [p for p in positions if p.get("status") == "closed" and (p.get("net_multiple") or 0) > 1
               and p.get("confidence") != "partial"]
    holds = [p["hold_secs"] for p in winners if p.get("hold_secs") is not None]
    multiples = [float(p["net_multiple"]) for p in winners if p.get("net_multiple")]
    return {
        "n": len(winners),
        "median_hold_s": _median(holds),
        "p25_hold_s": _pct(holds, 0.25),
        "p75_hold_s": _pct(holds, 0.75),
        "median_multiple": _median(multiples),
    }


def paper_excursions(trades: list[dict]) -> dict:
    longs = [t for t in trades if t.get("side") == "long" and t.get("status") == "closed"]
    reasons: dict[str, int] = {}
    holds = []
    mfes = []
    maes = []
    for trade in longs:
        reason = trade.get("exit_reason") or "unknown"
        reasons[reason] = reasons.get(reason, 0) + 1
        if trade.get("hold_time_s") is not None:
            holds.append(trade["hold_time_s"])
        plan = trade.get("exit_plan") or {}
        mfe = plan.get("mfe_pct")
        if mfe is None:
            mfe = trade.get("peak_pct")
        if mfe is not None:
            mfes.append(float(mfe))
        if plan.get("mae_pct") is not None:
            maes.append(float(plan["mae_pct"]))
    return {
        "n": len(longs),
        "median_hold_s": _median(holds),
        "exit_reasons": reasons,
        "median_mfe_pct": _median(mfes),
        "median_mae_pct": _median(maes),
    }


def propose_exits(trader: dict, paper: dict, current: dict) -> dict:
    """Suggest numbers. Callers must not write these into the live config."""
    proposed = {
        "take_profit_pct": current.get("take_profit_pct", 100),
        "take_profit_sell_frac": current.get("take_profit_sell_frac", 0.5),
        "trail_drop_pct": current.get("trail_drop_pct", 25),
        "default_window_s": current.get("default_window_s", 1200),
        "suppress_timer_while_trending": True,
        "source": "analyze-holds",
        "auto_apply": False,
    }
    if trader.get("n", 0) >= 30 and trader.get("median_hold_s"):
        proposed["default_window_s"] = int(max(120, min(3600, trader["median_hold_s"])))
    if trader.get("n", 0) >= 30 and trader.get("median_multiple") and trader["median_multiple"] > 1:
        proposed["take_profit_pct"] = round((trader["median_multiple"] - 1) * 100, 1)
    if paper.get("n", 0) >= 30 and paper.get("median_mfe_pct") and paper["median_mfe_pct"] > 10:
        # If we keep selling before the typical favorable excursion, arm the trail earlier.
        proposed["trail_arm_pct"] = round(min(paper["median_mfe_pct"], proposed["take_profit_pct"]), 1)
    proposed["note"] = "Proposal only. Approve it on the dashboard. exits_auto_apply stays false."
    return proposed


def write_proposal(path: Path, report: dict) -> None:
    from rugstat.common.durable import atomic_write
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(report))


def analyze(positions: list[dict], paper_trades: list[dict], current_exits: dict) -> dict:
    trader = trader_holds(positions)
    paper = paper_excursions(paper_trades)
    return {"trader": trader, "paper": paper, "proposed": propose_exits(trader, paper, current_exits), "applied": False}
