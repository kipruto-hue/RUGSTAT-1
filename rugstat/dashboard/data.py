"""Assemble dashboard views from storage. Reads only, plus the control table for pins."""
from __future__ import annotations

from rugstat.analytics.timing import GRADUATION_SOL, build_report, curve_progress
from rugstat.common.time import local_day, now_ms
from rugstat.profiler.positions import fifo_positions
from rugstat.scorer.scorer import RULES

CAT_LABEL = {
    "large_whale": "Large Whale",
    "medium_ultra_sniper": "Medium Ultra-Sniper",
    "other": "Other",
    "excluded": "Other",
}


def _latest_by(rows, key):
    out = {}
    for row in rows:
        k = row.get(key)
        if not k:
            continue
        if k not in out or (row.get("ts_utc_ms") or 0) >= (out[k].get("ts_utc_ms") or 0):
            out[k] = row
    return out


def _profiles(st) -> dict:
    best = {}
    for row in st.latest_all("whale_profiles"):
        cur = best.get(row["wallet"])
        if cur is None or str(row.get("as_of_date") or "") >= str(cur.get("as_of_date") or ""):
            best[row["wallet"]] = row
    return best


def _tracked(st) -> list[dict]:
    return st.latest_all("tracked_wallets")


def score_band(score) -> str:
    if score is None:
        return ""
    try:
        value = float(score)
    except (TypeError, ValueError):
        return ""
    if value >= 85:
        return "hi"
    if value >= 70:
        return "mid"
    return "lo"


def feed_cards(st, limit: int = 48) -> list[dict]:
    now = now_ms()
    coins = [c for c in st.latest_all("coins") if c.get("mint")]
    coins.sort(key=lambda c: c.get("launch_utc_ms") or c.get("ts_utc_ms") or 0, reverse=True)
    scores = _latest_by(st.recent("scores", now - 26 * 3600_000) if coins else [], "mint")
    snaps = _latest_by(st.recent("snapshots", now - 26 * 3600_000) if coins else [], "mint")
    tracked = {r["wallet"]: r for r in _tracked(st) if r.get("active", True)}
    trades = st.latest_all("whale_trades", since_utc_ms=now - 7 * 86_400_000) if coins else []
    in_coin: dict[str, list] = {}
    for trade in trades:
        if trade.get("wallet") in tracked:
            in_coin.setdefault(trade["mint"], [])
    cards = []
    for coin in coins[:limit]:
        mint = coin["mint"]
        score = scores.get(mint)
        snap = snaps.get(mint)
        curve = curve_progress(snap, coin)
        names = []
        seen = set()
        for trade in trades:
            if trade.get("mint") == mint and trade.get("wallet") in tracked and trade["wallet"] not in seen:
                seen.add(trade["wallet"])
                names.append((tracked[trade["wallet"]].get("label") or trade["wallet"][:4]))
        mcap = (score or {}).get("mcap_at_score_usd") or (snap or {}).get("market_cap_usd")
        total = (score or {}).get("total_score")
        cards.append({
            "mint": mint,
            "name": coin.get("name") or "",
            "ticker": coin.get("ticker") or (mint[:4]),
            "launch_utc_ms": coin.get("launch_utc_ms"),
            "score": total,
            "score_band": score_band(total),
            "gates_passed": None if not score else bool(score.get("gates_passed")),
            "failed_gate": (score or {}).get("failed_gate"),
            "mcap": mcap,
            "curve": curve,
            "traders": names[:4],
            "age_ms": (now - int(coin["launch_utc_ms"])) if coin.get("launch_utc_ms") else None,
        })
    return cards


def coin_view(st, mint: str) -> dict:
    now = now_ms()
    coin = st.get_latest("coins", {"mint": mint})
    scores = list(reversed(st.recent("scores", now - 26 * 3600_000, mint=mint)))[:40]
    snaps = st.recent("snapshots", now - 26 * 3600_000, mint=mint)
    snaps_sorted = sorted(snaps, key=lambda r: r.get("ts_utc_ms") or 0)
    latest_snap = snaps_sorted[-1] if snaps_sorted else None
    rugs = list(reversed(st.recent("rug_checks", now - 26 * 3600_000, mint=mint)))[:5]
    holders = []
    if rugs and isinstance(rugs[0].get("holders"), dict):
        dev = (coin or {}).get("creator")
        for owner, pct in sorted(rugs[0]["holders"].items(), key=lambda kv: -float(kv[1] or 0))[:8]:
            holders.append({"owner": owner, "pct": pct, "dev": bool(dev and owner == dev)})
    tracked = {r["wallet"]: r for r in _tracked(st)}
    whales = st.recent("whale_trades", now - 26 * 3600_000, mint=mint)
    here = []
    seen = set()
    for trade in whales:
        w = trade.get("wallet")
        if w in tracked and w not in seen:
            seen.add(w)
            here.append({"wallet": w, "label": tracked[w].get("label") or w[:4], "side": trade.get("side"),
                         "sol": trade.get("sol_amount")})
    paper = [t for t in st.latest_all("paper_trades") if t.get("mint") == mint]
    candles = _candles(snaps_sorted)
    return {
        "mint": mint, "coin": coin, "scores": scores, "latest_score": scores[0] if scores else None,
        "rules": RULES, "snapshots": snaps_sorted[-80:], "candles": candles,
        "curve": curve_progress(latest_snap, coin), "graduation_sol": GRADUATION_SOL,
        "holders": holders, "rug": rugs[0] if rugs else None,
        "traders": here, "whales": whales[-30:], "paper": paper,
        "events": list(reversed(st.recent("coin_events", now - 26 * 3600_000, mint=mint)))[:20],
        "mcap": (scores[-1].get("mcap_at_score_usd") if scores else None) or (latest_snap or {}).get("market_cap_usd"),
        "price": (latest_snap or {}).get("price_sol"),
    }


def _candles(snaps: list[dict], bucket_ms: int = 60_000) -> list[dict]:
    buckets = {}
    for snap in snaps:
        price = snap.get("price_sol")
        ts = snap.get("ts_utc_ms")
        if price is None or ts is None:
            continue
        key = int(ts) // bucket_ms * bucket_ms
        bar = buckets.get(key)
        px = float(price)
        if bar is None:
            buckets[key] = {"t": key, "o": px, "h": px, "l": px, "c": px}
        else:
            bar["h"] = max(bar["h"], px)
            bar["l"] = min(bar["l"], px)
            bar["c"] = px
    return [buckets[k] for k in sorted(buckets)]


def _roi(pnl, cost):
    if pnl is None or not cost:
        return None
    try:
        cost_f = float(cost)
        if cost_f <= 0:
            return None
        return float(pnl) / cost_f
    except (TypeError, ValueError):
        return None


def trader_rows(st, pinned: list[str] | None = None) -> list[dict]:
    pinned = set(pinned or [])
    profiles = _profiles(st)
    tracked = _tracked(st)
    trades = st.latest_all("whale_trades")
    positions = fifo_positions(trades)
    coins = {c["mint"]: c for c in st.latest_all("coins")}
    by_wallet_pos: dict[str, list] = {}
    for pos in positions:
        by_wallet_pos.setdefault(pos["wallet"], []).append(pos)
    last_ts = {}
    counts = {}
    for trade in trades:
        w = trade.get("wallet")
        ts = trade.get("block_utc_ms") or trade.get("ts_utc_ms") or 0
        last_ts[w] = max(last_ts.get(w, 0), ts)
        counts[w] = counts.get(w, 0) + 1
    rows = []
    for row in tracked:
        w = row.get("wallet")
        if not w:
            continue
        prof = profiles.get(w) or {}
        closed = by_wallet_pos.get(w) or []
        rois = [r for r in (_roi(p.get("pnl_sol"), p.get("size_sol") or p.get("cost_sol")) for p in closed) if r is not None]
        pnls = [p.get("pnl_sol") for p in closed if p.get("pnl_sol") is not None]
        delays = []
        holds = []
        for pos in closed:
            launch = (coins.get(pos["mint"]) or {}).get("launch_utc_ms")
            if launch and pos.get("entry_ms"):
                delays.append((pos["entry_ms"] - int(launch)) / 1000)
            if pos.get("hold_s") is not None:
                holds.append(pos["hold_s"])
        cat = prof.get("category") or "other"
        rows.append({
            "wallet": w,
            "label": row.get("label") or prof.get("label") or "",
            "active": row.get("active", True),
            "category": CAT_LABEL.get(cat, "Other"),
            "category_key": cat if cat in CAT_LABEL else "other",
            "win_rate": (sum(1 for p in pnls if p > 0) / len(pnls)) if pnls else None,
            "avg_roi": (sum(rois) / len(rois)) if rois else None,
            "median_roi": _median(rois),
            "n_trades": counts.get(w, 0),
            "n_closed": len(closed),
            "avg_entry_delay_s": (sum(delays) / len(delays)) if delays else None,
            "avg_hold_s": (sum(holds) / len(holds)) if holds else None,
            "realized_pnl_sol": sum(pnls) if pnls else None,
            "last_active_ms": last_ts.get(w) or None,
            "spark": [float(p) for p in pnls[-16:]],
            "pinned": w in pinned,
            "has_data": bool(counts.get(w)),
        })
    rows.sort(key=lambda r: (not r["pinned"], -(r["realized_pnl_sol"] or -1e18), r["label"] or r["wallet"]))
    return rows


def _median(values):
    xs = sorted(v for v in values if v is not None)
    if not xs:
        return None
    n = len(xs)
    if n % 2:
        return xs[n // 2]
    return 0.5 * (xs[n // 2 - 1] + xs[n // 2])


def trader_profile(st, wallet: str, pinned: list[str] | None = None) -> dict | None:
    rows = {r["wallet"]: r for r in trader_rows(st, pinned)}
    card = rows.get(wallet)
    if card is None:
        # still show a tracked row if present
        return None
    trades = [t for t in st.latest_all("whale_trades") if t.get("wallet") == wallet]
    trades.sort(key=lambda t: t.get("block_utc_ms") or t.get("ts_utc_ms") or 0, reverse=True)
    coins = {c["mint"]: c for c in st.latest_all("coins")}
    positions = [p for p in fifo_positions(trades) if p["wallet"] == wallet]
    history = []
    for pos in sorted(positions, key=lambda p: p.get("exit_ms") or 0, reverse=True)[:40]:
        coin = coins.get(pos["mint"]) or {}
        launch = coin.get("launch_utc_ms")
        entry_delay = (pos["entry_ms"] - int(launch)) / 1000 if launch and pos.get("entry_ms") else None
        history.append({
            "mint": pos["mint"], "ticker": coin.get("ticker") or pos["mint"][:4],
            "entry_ms": pos.get("entry_ms"), "exit_ms": pos.get("exit_ms"),
            "entry_mcap": pos.get("entry_mcap_usd"), "pnl_sol": pos.get("pnl_sol"),
            "return": _roi(pos.get("pnl_sol"), pos.get("size_sol") or pos.get("cost_sol")),
            "entry_delay_s": entry_delay, "hold_s": pos.get("hold_s"),
        })
    # open lots: buys not fully matched — approximate from trades after last close is heavy.
    # Use remaining token heuristic: net tokens > 0.
    net = {}
    for trade in trades:
        mint = trade.get("mint")
        tok = float(trade.get("token_amount") or 0)
        if trade.get("side") == "buy":
            net[mint] = net.get(mint, 0) + tok
        elif trade.get("side") == "sell":
            net[mint] = net.get(mint, 0) - tok
    holds = [{"mint": m, "ticker": (coins.get(m) or {}).get("ticker") or m[:4]} for m, qty in net.items() if qty > 0]
    timing_trades = [t for t in st.latest_all("whale_trades") if t.get("wallet") == wallet]
    report = build_report(timing_trades, list(coins.values()), [], {wallet: {}}, now_ms=now_ms(),
                          profitable_only=False, min_trades_per_month=0, min_win_rate=0)
    return {"card": card, "history": history, "holds": holds, "activity": trades[:12], "timing": report}


def timing_for(st, **filters) -> dict:
    profiles = _profiles(st)
    return build_report(
        st.latest_all("whale_trades"),
        st.latest_all("coins"),
        st.latest_all("paper_trades"),
        profiles,
        st.recent("snapshots", now_ms() - 3 * 86_400_000),
        now_ms=now_ms(),
        **filters,
    )


def today_pnl(st, run_id: str) -> dict:
    now = now_ms()
    day = local_day(now)
    closed = []
    for trade in st.latest_all("paper_trades"):
        if trade.get("engine_run_id") != run_id or trade.get("status") != "closed":
            continue
        if trade.get("side") not in (None, "long"):
            continue
        if trade.get("exit_utc_ms") and local_day(int(trade["exit_utc_ms"])) == day:
            closed.append(trade)
    if not closed:
        return {"n": 0, "pnl": None}
    return {"n": len(closed), "pnl": sum(t.get("pnl_sol_after_fees") or 0 for t in closed)}
