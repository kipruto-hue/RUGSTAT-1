"""Wallet tiers from matched rounds. Reference profit alone cannot make a wallet A or B."""
from __future__ import annotations

import math


def _median(xs: list[float]) -> float | None:
    if not xs:
        return None
    s = sorted(xs)
    n = len(s)
    return s[n // 2] if n % 2 else 0.5 * (s[n // 2 - 1] + s[n // 2])


def wallet_metrics(positions: list[dict]) -> dict:
    closed = [p for p in positions if p.get("status") == "closed" and p.get("confidence") == "full"
              and p.get("net_multiple")]
    n = len(closed)
    multiples = [float(p["net_multiple"]) for p in closed if float(p["net_multiple"]) > 0]
    wins = [p for p in closed if float(p["net_multiple"]) > 1]
    logs = [math.log(m) for m in multiples]
    return {
        "n": n,
        "win_rate": (len(wins) / n) if n else None,
        "median_multiple": _median(multiples),
        "log_mean_multiple": math.exp(sum(logs) / len(logs)) if logs else None,
    }


def tier_of(metrics: dict, *, bot: bool = False, insider: bool = False, dev: bool = False) -> str:
    if bot or insider or dev:
        return "Excluded"
    n = metrics.get("n") or 0
    win = metrics.get("win_rate")
    log_mean = metrics.get("log_mean_multiple")
    lift = metrics.get("lift_10k")
    if n < 10:
        return "Watch"
    checks = [
        win is not None and win >= 0.45,
        log_mean is not None and log_mean > 1.15,
        lift is not None and lift > 1.2,
    ]
    if n >= 30 and all(checks):
        return "A"
    if n >= 15 and sum(1 for c in checks if c) >= 2:
        return "B"
    if (metrics.get("realized_pnl_sol") or 0) > 0 or (win or 0) > 0.5:
        return "C"
    return "Watch"


def trader_factor(traders: list[dict], *, cap: float = 1.25) -> dict:
    """One add per cluster. The 1.0.3 cap stays. The uncapped value is logged for the grader."""
    adds = {"A": 0.06, "B": 0.04, "C": 0.02, "Watch": 0.01}
    seen = set()
    raw = 0.0
    for trader in traders:
        tier = trader.get("tier")
        if tier in (None, "Excluded"):
            continue
        cid = trader.get("cluster_id") or trader.get("wallet")
        if cid in seen:
            continue
        seen.add(cid)
        raw += adds.get(tier, 0.0)
    uncapped = 1.0 + raw
    return {"factor": min(cap, uncapped), "uncapped": uncapped, "clusters": len(seen), "cap": cap}
