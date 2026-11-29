"""Kill switch: pause, and the paper daily-loss limit when that limit is turned on.

A loss streak is logged and does not stop paper. The live trader lock is untouched.
"""
from __future__ import annotations

import logging

from rugstat.common.time import local_day, now_ms

log = logging.getLogger("rugstat.paper.killswitch")


def closed_trades(trades: list[dict], run_id: str) -> list[dict]:
    out = [t for t in trades if t.get("engine_run_id") == run_id and t.get("status") == "closed"
           and t.get("side") == "long"]
    out.sort(key=lambda t: t.get("exit_utc_ms") or 0)
    return out


def consecutive_losses(closed: list[dict]) -> int:
    n = 0
    for t in reversed(closed):
        if (t.get("pnl_sol_after_fees") or 0) > 0:
            break
        n += 1
    return n


def day_pnl(closed: list[dict], now: int | None = None) -> float:
    d = local_day(now or now_ms())
    return sum(t.get("pnl_sol_after_fees") or 0 for t in closed if t.get("exit_utc_ms") and local_day(t["exit_utc_ms"]) == d)


def check(ctl: dict, trades: list[dict], now: int | None = None) -> tuple[bool, str]:
    """Return (killed, reason)."""
    now = now or now_ms()
    if ctl.get("paused"):
        return True, "paused"
    closed = closed_trades(trades, ctl.get("engine_run_id", "run-0001"))
    reset = int(ctl.get("kill_reset_utc_ms") or 0)   # "resume" on the dashboard restarts the counters
    closed = [t for t in closed if (t.get("exit_utc_ms") or 0) > reset]
    if ctl.get("daily_loss_limit_enabled"):
        bankroll = float(ctl.get("paper_bankroll_sol", 1.4))
        limit = bankroll * float(ctl.get("daily_loss_limit_pct", 20)) / 100
        dp = day_pnl(closed, now)
        if dp <= -limit:
            return True, f"daily_loss_limit ({dp:.4f} SOL <= -{limit:.4f})"
    cl = consecutive_losses(closed)
    limit_n = int(ctl.get("max_consecutive_losses", 5))
    if cl >= limit_n:
        log.info("paper loss streak %s (counter %s) — not stopping", cl, limit_n)
    return False, ""
