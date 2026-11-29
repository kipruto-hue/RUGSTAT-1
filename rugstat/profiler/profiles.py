"""Whale profiles + categories (trailing 30 days, positions rebuilt FIFO, fees deducted)."""
from __future__ import annotations

from rugstat.grader.stats import pct


def categorize(p: dict) -> tuple[str, str]:
    n = p.get("closed_positions_30d") or 0
    med = p.get("median_position_sol") or 0
    wr = p.get("win_rate_after_fees") or 0
    net = p.get("net_pnl_sol_30d") or 0
    hold_w = p.get("hold_win_p50_s")
    if (p.get("callout_dump_rate") or 0) > 0.40:
        return "excluded", "callout_dump_rate > 40%"
    if p.get("wash_flag"):
        return "excluded", "wash/self-trading pattern"
    if net < 0 and n >= 50:
        return "excluded", "net PnL 30d < 0 with >= 50 positions"
    if med >= 10 and wr >= 0.45 and net > 0 and n >= 30:
        return "large_whale", "median >= 10 SOL, win >= 45%, net > 0, >= 30 positions"
    if 0.5 <= med < 10 and wr >= 0.60 and hold_w is not None and hold_w <= 300 and n >= 50:
        return "medium_ultra_sniper", "median 0.5-10 SOL, win >= 60%, median winning hold <= 5 min, >= 50 positions"
    if n < 30:
        return "other", "fewer than 30 closed positions"
    return "other", "tracked, cutoffs not met"


def build_profile(wallet: str, positions: list[dict], trades: list[dict], callouts: list[dict], as_of: str,
                  meta: dict | None = None) -> dict:
    ps = [p for p in positions if p["wallet"] == wallet]
    sizes = [p["size_sol"] for p in ps]
    wins = [p for p in ps if p["pnl_sol"] > 0]
    losses = [p for p in ps if p["pnl_sol"] <= 0]
    wt = [t for t in trades if t["wallet"] == wallet]
    buys = [t for t in wt if t["side"] == "buy"]
    # callout dump rate: sold >= 50% within 5 min after their own callout
    my_callouts = [c for c in callouts if c.get("poster_wallet") == wallet and c.get("mint")]
    dumps = 0
    for c in my_callouts:
        t0 = c.get("posted_utc_ms") or c["ts_utc_ms"]
        bought = sum(t.get("token_amount") or 0 for t in buys if t["mint"] == c["mint"] and (t.get("block_utc_ms") or 0) <= t0)
        sold = sum(t.get("token_amount") or 0 for t in wt if t["side"] == "sell" and t["mint"] == c["mint"]
                   and t0 <= (t.get("block_utc_ms") or 0) <= t0 + 300_000)
        if bought and sold / bought >= 0.5:
            dumps += 1
    # wash pattern: many round trips of the same mint within 60 s at ~zero pnl
    quick = [p for p in ps if p["hold_s"] <= 60 and abs(p["pnl_sol"]) <= 0.01 * max(p["size_sol"], 1e-9)]
    prof = {
        "wallet": wallet, "as_of_date": as_of, "label": (meta or {}).get("label"), "x_handle": (meta or {}).get("x_handle"),
        "closed_positions_30d": len(ps),
        "avg_position_sol": sum(sizes) / len(sizes) if sizes else None, "median_position_sol": pct(sizes, .5),
        "win_rate_after_fees": len(wins) / len(ps) if ps else None,
        "net_pnl_sol_30d": sum(p["pnl_sol"] for p in ps),
        "hold_win_p25_s": _i(pct([p["hold_s"] for p in wins], .25)), "hold_win_p50_s": _i(pct([p["hold_s"] for p in wins], .5)),
        "hold_win_p75_s": _i(pct([p["hold_s"] for p in wins], .75)),
        "hold_loss_p25_s": _i(pct([p["hold_s"] for p in losses], .25)), "hold_loss_p50_s": _i(pct([p["hold_s"] for p in losses], .5)),
        "hold_loss_p75_s": _i(pct([p["hold_s"] for p in losses], .75)),
        "median_entry_mcap_usd": pct([p["entry_mcap_usd"] for p in ps if p.get("entry_mcap_usd")], .5),
        "callout_count_30d": len(my_callouts), "callout_frequency": len(my_callouts) / 30.0,
        "callout_dump_rate": dumps / len(my_callouts) if my_callouts else 0.0,
    }
    cat, reason = categorize(dict(prof, wash_flag=len(ps) >= 20 and len(quick) / len(ps) > 0.5))
    prof["category"], prof["category_reason"] = cat, reason
    return prof


def _i(v):
    return None if v is None else int(v)
