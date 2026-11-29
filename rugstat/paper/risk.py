"""Plain-language paper risk card. Numbers come from the live config and settings."""
from __future__ import annotations


def describe(cfg, ctl: dict, sol_usd: float | None = None, equity_usd: float | None = None) -> dict:
    ex = cfg.get("exits", {}) or {}
    rug = ex.get("rug", {}) or {}
    gates = cfg.get("gates", {}) or {}
    start = float(ctl.get("paper_starting_balance_usd") or cfg.get("paper.starting_balance_usd", 1000))
    mode = ctl.get("sizing_mode") or cfg.get("paper.sizing_mode", "manual")
    size_sol = float(ctl.get("paper_size_sol") or cfg.get("paper.position_size_sol", 0.14))
    auto_pct = float(ctl.get("auto_pct_of_equity") or cfg.get("paper.auto_pct_of_equity", 0.05))
    auto_max = float(ctl.get("auto_max_sol") or cfg.get("paper.auto_max_sol", 0.5))
    max_open = int(float(ctl.get("max_open_positions") or cfg.get("paper.max_open_positions", 5)))
    total_pct = float(ctl.get("paper_max_total_exposure_pct") or cfg.get("paper.max_total_exposure_pct", 50))
    single_pct = float(ctl.get("paper_max_single_trade_pct") or cfg.get("paper.max_single_trade_pct", 15))
    liq_pct = float(ctl.get("paper_max_liquidity_pct") or cfg.get("paper.max_liquidity_pct", 2))
    min_mcap = float(ctl.get("paper_min_entry_mcap_usd") or cfg.get("paper.min_entry_mcap_usd", 10000))
    score = float(ctl.get("alert_threshold") or cfg.get("scorer.alert_threshold", 70))
    if mode == "auto" and sol_usd and equity_usd:
        size_usd = min(auto_max * sol_usd, equity_usd * auto_pct)
        size_sol = size_usd / sol_usd if sol_usd else size_sol
    size_usd = (size_sol * sol_usd) if sol_usd else None
    base = equity_usd if equity_usd else start
    pct = (size_usd / base) if size_usd and base else (auto_pct if mode == "auto" else None)
    exposure_sol = max_open * size_sol
    exposure_usd = (exposure_sol * sol_usd) if sol_usd else None
    window = int(ex.get("default_window_s", 1200))
    exits = [
        f"Rug: sell 100% if the dev sells ≥{rug.get('dev_single_sell_pct', 20)}% in one trade or ≥{rug.get('dev_5m_sell_pct', 30)}% within 5 minutes; a top-10 holder drops ≥{rug.get('holder_60s_sell_pct', 30)}% in about 60 seconds; liquidity drops ≥{rug.get('liq_drop_60s_pct', 25)}% in 60 seconds; sells over ~2 minutes are ≥{rug.get('sell_buy_ratio_2m', 3)}× buys and sell volume is ≥{rug.get('sell_vol_x_notional', 2)}× the position notional; RugCheck flips to danger; or mint/freeze authority changes.",
        f"Stop loss: sell 100% when price is {ex.get('stop_loss_pct', -35)}% from entry.",
        f"Take profit: sell {float(ex.get('take_profit_sell_frac', 0.5)) * 100:.0f}% when price is +{ex.get('take_profit_pct', 100)}% from entry. This fires once.",
        f"Trailing stop: after that take-profit, or after a peak gain of +{ex.get('trail_arm_pct', 60)}%, sell 100% if price falls {ex.get('trail_drop_pct', 25)}% from the peak.",
        f"Whale exit: sell 100% if a trigger wallet has sold ≥{float(ex.get('whale_exit_sell_frac', 0.5)) * 100:.0f}% of its tokens.",
        f"Momentum fade: sell 100% when the last {ex.get('fade_snapshots', 3)} prices sit under the {ex.get('fade_ema_s', 120)}s EMA and the buy ratio is under {ex.get('fade_buy_ratio', 0.45)}, or when a peak gain of +{ex.get('giveback_arm_pct', 30)}% gives back {ex.get('giveback_pct', 20)}%.",
        f"Time exit: sell 100% {window} seconds after entry ({window // 60} min). A learned window replaces that only when both winner-hold and rug-time samples have n≥{ex.get('window_min_n', 30)}; it is clamp(min(winner median hold, 0.8× rug p25), {ex.get('window_min_s', 120)}, {ex.get('window_max_s', 3600)}) seconds.",
        "The first rule that matches is the one that fires.",
    ]
    return {
        "starting_balance_usd": start,
        "sizing_mode": mode,
        "max_total_exposure_pct": total_pct,
        "max_single_trade_pct": single_pct,
        "max_liquidity_pct": liq_pct,
        "conviction": (
            f"Default size is conviction, not a fixed SOL amount. Score 70–77 is 3–5% of equity, 78–84 is 6–10%, "
            f"85+ is 10–{single_pct:.0f}%. Quality tracked buyers, a hold above $10K, and buy pressure raise it; "
            f"weak structure and thin liquidity lower it. Caps: {single_pct:.0f}% of equity, {liq_pct:.0f}% of pool liquidity, "
            f"and the room left under {total_pct:.0f}% total open exposure. Manual ({size_sol} SOL) and auto "
            f"({auto_pct:.0%} of equity, max {auto_max} SOL) stay selectable."
        ),
        "size_sol": round(size_sol, 4),
        "size_usd": None if size_usd is None else round(size_usd, 2),
        "size_pct_of_equity": None if pct is None else round(pct, 4),
        "auto_pct": auto_pct,
        "auto_max_sol": auto_max,
        "max_open_positions": max_open,
        "max_exposure_sol": round(exposure_sol, 4),
        "max_exposure_usd": None if exposure_usd is None else round(exposure_usd, 2),
        "min_entry_mcap_usd": min_mcap,
        "alert_threshold": score,
        "liquidity_gate_usd": gates.get("liquidity_min_usd", 10000),
        "daily_loss_limit_enabled": bool(ctl.get("daily_loss_limit_enabled")),
        "max_consecutive_losses": int(float(ctl.get("max_consecutive_losses") or cfg.get("paper.max_consecutive_losses", 5))),
        "sol_usd": sol_usd,
        "exits": exits,
        "entry": (
            f"A paper buy is an alert: hard gates passed and score ≥ {score:.0f}. "
            f"Gates are mint and freeze authority revoked, RugCheck not in danger, cluster ≤ {gates.get('max_cluster_pct', 25)}%, "
            f"dev sold ≤ {gates.get('dev_dump_pct', 50)}% in the dump window, and liquidity ≥ ${gates.get('liquidity_min_usd', 10000):,.0f}. "
            f"At the fill, market cap must be ≥ ${min_mcap:,.0f}. Below that the coin is tagged pre_10k, logged, and not paper-traded. "
            f"At most {max_open} positions, and not a second buy of a mint already open."
        ),
        "refill": (
            f"When cash cannot pay for the next entry, or equity is below that trade's dollar cost, open paper positions are closed, "
            f"the run is archived under data/paper_runs/, and cash resets to ${start:,.0f}. The entry is then tried on the new run. "
            f"Daily loss limit is {'on' if ctl.get('daily_loss_limit_enabled') else 'off'}. "
            f"Loss streaks are logged (the counter is {int(float(ctl.get('max_consecutive_losses') or 5))}) and do not stop new entries. "
            f"Pause still stops paper."
        ),
    }
