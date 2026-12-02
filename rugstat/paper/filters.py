"""Hard entry filters. A high score cannot bypass market cap, momentum, the hourly cap, or fees."""
from __future__ import annotations

from rugstat.paper.costs import expected_move_pct, hurdle_pct, move_clears_fees
from rugstat.paper.fees import fixed_fee, round_trip_cost_pct


def hard_min_mcap(cfg, ctl=None) -> float:
    floor = float(cfg.get("entry.min_mcap_usd", 10000))
    if ctl is None:
        return floor
    setting = float(ctl.get("paper_min_entry_mcap_usd", floor) or floor)
    return max(floor, setting)


def momentum_view(snapshots: list[dict], *, windows: int = 2) -> dict:
    """Read the latest Dex snapshot and whether volume is rising across the last windows."""
    ordered = sorted(snapshots, key=lambda row: row.get("ts_utc_ms") or 0)
    dex = [row for row in ordered if row.get("source") == "dexscreener"] or ordered
    latest = dex[-1] if dex else {}
    buys = float(latest.get("buy_count_5m") or 0)
    sells = float(latest.get("sell_count_5m") or 0)
    ratio = (buys / (buys + sells)) if (buys + sells) else None
    vols = []
    for row in dex[-max(windows, 2):]:
        vol = row.get("buy_volume_usd_5m")
        if vol is None:
            vol = row.get("volume_usd_5m")
        if vol is not None:
            vols.append(float(vol))
    rising = len(vols) >= windows and all(vols[i] > vols[i - 1] for i in range(1, len(vols)))
    change = latest.get("price_change_5m_pct")
    return {
        "price_change_5m_pct": None if change is None else float(change),
        "buy_ratio": ratio,
        "volume_rising": rising,
        "volumes": vols,
    }


def fee_share_pct(fees: dict, size_sol: float) -> float:
    if not size_sol or size_sol <= 0:
        return 100.0
    return round_trip_cost_pct(fees) + (2 * fixed_fee(fees) / float(size_sol)) * 100


def entries_in_window(trades: list[dict], now_ms: int, window_ms: int = 3_600_000) -> int:
    n = 0
    for trade in trades:
        if trade.get("side") != "long":
            continue
        if trade.get("status") not in ("open", "closed"):
            continue
        ts = int(trade.get("entry_utc_ms") or 0)
        if now_ms - window_ms < ts <= now_ms:
            n += 1
    return n


def check_entry(*, mcap, momentum: dict, move_pct: float, hurdle: float, size_sol: float,
                fee_share: float, entries_last_hour: int, cfg) -> tuple[bool, str, str]:
    """Return (ok, code, plain reason). The first failure wins."""
    floor = float(cfg.get("entry.min_mcap_usd", 10000))
    if mcap is None or float(mcap) < floor:
        shown = "missing" if mcap is None else f"${float(mcap):,.0f}"
        return False, "below_10k", f"Rejected: market cap {shown} is below the ${floor:,.0f} hard floor. Score cannot override this."
    need_change = float(cfg.get("entry.min_price_change_5m_pct", 0))
    change = momentum.get("price_change_5m_pct")
    need_ratio = float(cfg.get("entry.min_buy_ratio", 0.55))
    ratio = momentum.get("buy_ratio")
    if change is None or change <= need_change or ratio is None or ratio < need_ratio or not momentum.get("volume_rising"):
        return False, "no_momentum", (
            f"Rejected: no upward momentum. 5m change {change}, buy ratio {None if ratio is None else round(ratio, 2)} "
            f"(need > {need_change:g}% and >= {need_ratio}), volume rising={bool(momentum.get('volume_rising'))}."
        )
    cap = int(cfg.get("paper.max_entries_per_hour", 4))
    if entries_last_hour >= cap:
        return False, "hourly_cap", f"Rejected: {entries_last_hour} long entries in the last 60 minutes (max {cap})."
    if not move_clears_fees(move_pct, hurdle):
        return False, "fee_edge", (
            f"Rejected: expected move {move_pct:.1f}% does not clear the fee hurdle of {hurdle:.1f}% "
            f"({cfg.get('paper.min_edge_over_fees', 2)}x round-trip costs)."
        )
    min_notional = float(cfg.get("paper.min_notional_sol", 0.05))
    max_share = float(cfg.get("paper.max_fee_share_pct", 8))
    if size_sol < min_notional or fee_share > max_share:
        return False, "min_notional", (
            f"Rejected: size {size_sol:.4f} SOL makes fees {fee_share:.1f}% of the position "
            f"(min size {min_notional} SOL, max fee share {max_share}%)."
        )
    return True, "ok", ""
