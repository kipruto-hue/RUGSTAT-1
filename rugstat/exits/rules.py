"""Exit rules (paper and live): first trigger wins. Pure functions for testing."""
from __future__ import annotations


def load_active(cfg, ctl=None) -> dict:
    """YAML exits, replaced only after someone approves a proposal. Never auto-applied."""
    base = dict(cfg.get("exits") or {})
    if ctl and ctl.get("exits_use_approved") and isinstance(ctl.get("exits_approved"), dict):
        base.update(ctl.get("exits_approved"))
    return base


def exit_window_s(whale_p50_s, rug_p25_s, n_whale, n_rug, ex: dict) -> int:
    """clamp(min(whale_winners.p50, 0.8 * rugs.time_to_rug_p25), 120, 3600); default until n >= 30 in both."""
    if (n_whale or 0) < ex.get("window_min_n", 30) or (n_rug or 0) < ex.get("window_min_n", 30) \
            or whale_p50_s is None or rug_p25_s is None:
        return int(ex.get("default_window_s", 1200))
    v = min(float(whale_p50_s), 0.8 * float(rug_p25_s))
    return int(min(ex.get("window_max_s", 3600), max(ex.get("window_min_s", 120), v)))


def ema(values: list[float], span_n: int) -> list[float]:
    if not values:
        return []
    a = 2 / (span_n + 1)
    out = [values[0]]
    for v in values[1:]:
        out.append(a * v + (1 - a) * out[-1])
    return out


def evaluate(pos: dict, m: dict, ex: dict) -> tuple[str, float] | None:
    """pos: entry_spot, entry_ms, tp_done, peak_price, window_s, trigger_wallet_sold_frac
    m: now, price, prices_30s (list oldest->newest), buy_ratio, rug (reason or None)
    Returns (reason, sell_frac) or None."""
    price, entry = m.get("price"), pos.get("entry_spot")
    if m.get("rug"):
        return ("rug_" + m["rug"], 1.0)
    if not price or not entry:
        return None
    pnl = (price / entry - 1) * 100
    peak = max(pos.get("peak_price") or entry, price)
    peak_pct = (peak / entry - 1) * 100
    if pnl <= ex.get("stop_loss_pct", -35):
        return ("stop_loss", 1.0)
    if not pos.get("tp_done") and pnl >= ex.get("take_profit_pct", 100):
        return ("take_profit", ex.get("take_profit_sell_frac", 0.5))
    if (pos.get("tp_done") or peak_pct >= ex.get("trail_arm_pct", 60)) and \
            price <= peak * (1 - ex.get("trail_drop_pct", 25) / 100):
        return ("trailing_stop", 1.0)
    if (pos.get("trigger_wallet_sold_frac") or 0) >= ex.get("whale_exit_sell_frac", 0.5):
        return ("whale_exit", 1.0)
    if m.get("confluence_exit") or (pos.get("confluence_sold_frac") or 0) >= ex.get("confluence_exit_sell_frac", 0.5):
        return ("confluence_exit", 1.0)
    age_s = (m["now"] - pos["entry_ms"]) / 1000 if pos.get("entry_ms") is not None else 0
    br = m.get("buy_ratio")
    if br is not None and br < ex.get("fail_buy_ratio", 0.35) and pnl < ex.get("fail_max_pnl_pct", 5) \
            and age_s >= ex.get("fail_min_age_s", 90):
        return ("fail_exit", 1.0)
    # momentum fade
    ps = m.get("prices_30s") or []
    n = int(ex.get("fade_snapshots", 3))
    if len(ps) >= n + 1:
        e = ema(ps, max(2, int(ex.get("fade_ema_s", 120) / 30)))
        below = all(ps[-i] < e[-i - 1] for i in range(1, n + 1))
        br = m.get("buy_ratio")
        if below and br is not None and br < ex.get("fade_buy_ratio", 0.45):
            return ("momentum_fade", 1.0)
    if peak_pct >= ex.get("giveback_arm_pct", 30) and price <= peak * (1 - ex.get("giveback_pct", 20) / 100):
        return ("momentum_fade", 1.0)
    age_ms = m["now"] - pos["entry_ms"]
    limit_ms = pos.get("window_s", ex.get("max_hold_s", 86400)) * 1000
    extended_ms = ex.get("extended_max_hold_s", 345600) * 1000
    if age_ms >= extended_ms:
        return ("time_window", 1.0)
    if age_ms >= limit_ms:
        if _can_extend(m, pos, ex, entry) or (ex.get("suppress_timer_while_trending", True) and _trending(m, entry, ex)):
            return None
        return ("time_window", 1.0)
    return None


def _can_extend(m: dict, pos: dict, ex: dict, entry: float) -> bool:
    """Past the normal max hold, only a coin that is still trending hard may stay open. The trail stays on."""
    if not _trending(m, entry, ex):
        return False
    ratio = m.get("buy_ratio")
    if ratio is None or ratio < ex.get("extend_min_buy_ratio", 0.55):
        return False
    score = pos.get("score")
    if score is None or float(score) < ex.get("extend_min_score", 70):
        return False
    return True


def _trending(m: dict, entry: float, ex: dict) -> bool:
    """True when recent prices are still rising, or buyers still dominate and price holds the entry."""
    prices = m.get("prices_30s") or []
    if len(prices) >= 3 and prices[-1] > prices[-2] > prices[-3]:
        return True
    ratio = m.get("buy_ratio")
    price = m.get("price") or 0
    return ratio is not None and ratio >= ex.get("trend_buy_ratio", 0.55) and price >= entry


def rug_detect(d: dict, r: dict) -> str | None:
    """d: dev_sells [(ts, pct)], now, holder_drops_60s (max relative drop % of a top-10 holder),
    liq_series [(ts, value)], sells_2m, buys_2m, sell_vol_usd_2m, notional_usd, danger_new, authority_change."""
    now = d["now"]
    for ts, pct in d.get("dev_sells") or []:
        if pct >= r.get("dev_single_sell_pct", 20):
            return "dev_sell"
    recent = [p for ts, p in d.get("dev_sells") or [] if now - ts <= 300_000]
    if sum(recent) >= r.get("dev_5m_sell_pct", 30):
        return "dev_sell_5m"
    if (d.get("holder_drop_pct") or 0) >= r.get("holder_60s_sell_pct", 30):
        return "holder_dump"
    ls = [v for ts, v in d.get("liq_series") or [] if now - ts <= 60_000 and v]
    if len(ls) >= 2 and max(ls) > 0 and (max(ls) - ls[-1]) / max(ls) * 100 >= r.get("liq_drop_60s_pct", 25):
        return "liquidity_drop"
    s, b = d.get("sells_2m") or 0, d.get("buys_2m") or 0
    if s >= r.get("sell_buy_ratio_2m", 3) * max(b, 1) and s > 0 and \
            (d.get("sell_vol_usd_2m") or 0) >= r.get("sell_vol_x_notional", 2) * (d.get("notional_usd") or 0):
        return "sell_flood"
    if d.get("danger_new"):
        return "rugcheck_danger"
    if d.get("authority_change"):
        return "authority_change"
    return None
