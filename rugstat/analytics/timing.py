"""Entry and exit timing stats.

Figures come only from the rows passed in. Windows with fewer than MIN_N
observations are marked insufficient and do not carry an estimate.
"""
from __future__ import annotations

import math
import random
from datetime import datetime, timezone
from zoneinfo import ZoneInfo

MIN_N = 30
MS_DAY = 86_400_000
ENTRY_EDGES_MIN = [0, 1, 2, 4, 8, 16, 40, 180]
EXIT_EDGES_MIN = [0, 2, 5, 10, 20, 40, 120, 1440]
HOLD_EDGES_MIN = [0, 1, 3, 8, 15, 40, 180]
GRADUATION_SOL = 85.0
_NAIROBI = ZoneInfo("Africa/Nairobi")


def finite(values) -> list[float]:
    out = []
    for value in values:
        if value is None:
            continue
        try:
            number = float(value)
        except (TypeError, ValueError):
            continue
        if math.isfinite(number):
            out.append(number)
    return out


def median(values) -> float | None:
    xs = sorted(finite(values))
    n = len(xs)
    if not n:
        return None
    if n % 2:
        return xs[n // 2]
    return 0.5 * (xs[n // 2 - 1] + xs[n // 2])


def quantile(values, q: float) -> float | None:
    xs = sorted(finite(values))
    if not xs:
        return None
    if len(xs) == 1:
        return xs[0]
    pos = (len(xs) - 1) * q
    lo = int(math.floor(pos))
    hi = int(math.ceil(pos))
    if lo == hi:
        return xs[lo]
    return xs[lo] * (hi - pos) + xs[hi] * (pos - lo)


def histogram(values, edges: list[float]) -> dict:
    xs = finite(values)
    counts = [0] * (len(edges) - 1)
    for value in xs:
        for i in range(len(edges) - 1):
            last = i == len(edges) - 2
            if edges[i] <= value < edges[i + 1] or (last and value == edges[i + 1]):
                counts[i] += 1
                break
    return {"edges": list(edges), "counts": counts, "n": len(xs), "insufficient": len(xs) < MIN_N}


def kde(values, points: int = 48) -> dict:
    xs = finite(values)
    n = len(xs)
    base = {"n": n, "xs": [], "ys": [], "insufficient": n < MIN_N}
    if n < 2:
        return base
    mean = sum(xs) / n
    var = sum((x - mean) ** 2 for x in xs) / (n - 1)
    std = math.sqrt(var)
    if std < 1e-9:
        return base
    bw = 1.06 * std * (n ** -0.2)
    lo, hi = min(xs), max(xs)
    pad = (hi - lo) * 0.08 or bw
    grid = [lo - pad + (hi - lo + 2 * pad) * i / (points - 1) for i in range(points)]
    norm = n * bw * math.sqrt(2 * math.pi)
    ys = []
    for g in grid:
        total = 0.0
        for x in xs:
            z = (g - x) / bw
            total += math.exp(-0.5 * z * z)
        ys.append(total / norm)
    return {"n": n, "xs": grid, "ys": ys, "insufficient": n < MIN_N}


def bootstrap_median(values, n_boot: int = 400, seed: int = 7, alpha: float = 0.05) -> dict:
    xs = finite(values)
    n = len(xs)
    if n < MIN_N:
        return {"n": n, "insufficient": True, "estimate": None, "lo": None, "hi": None}
    point = median(xs)
    rng = random.Random(seed)
    boots = []
    for _ in range(n_boot):
        sample = [xs[rng.randrange(n)] for _ in range(n)]
        boots.append(median(sample))
    boots.sort()
    lo_i = int((alpha / 2) * (n_boot - 1))
    hi_i = int((1 - alpha / 2) * (n_boot - 1))
    return {"n": n, "insufficient": False, "estimate": point, "lo": boots[lo_i], "hi": boots[hi_i]}


def _bin_index(value: float, edges: list[float]) -> int | None:
    for i in range(len(edges) - 1):
        last = i == len(edges) - 2
        if edges[i] <= value < edges[i + 1] or (last and value <= edges[i + 1]):
            return i
    return None


def _label(a: float, b: float, unit: str = "min") -> str:
    def fmt(v):
        return str(int(v)) if float(v).is_integer() else f"{v:g}"
    return f"{fmt(a)}–{fmt(b)} {unit}"


def _best_bin(rows: list[dict], key: str, edges: list[float]) -> dict:
    """Highest median exit-multiple among bins with at least MIN_N rows."""
    best = None
    for i in range(len(edges) - 1):
        chunk = [r for r in rows if r.get(key) is not None and _bin_index(r[key], edges) == i and r.get("multiple") is not None]
        if len(chunk) < MIN_N:
            continue
        multiples = [r["multiple"] for r in chunk]
        med = median(multiples)
        if best is None or med > best["median"]:
            ci = bootstrap_median(multiples, seed=17 + i)
            best = {
                "insufficient": False,
                "label": _label(edges[i], edges[i + 1]),
                "lo": edges[i],
                "hi": edges[i + 1],
                "n": len(chunk),
                "median": med,
                "ci_lo": ci["lo"],
                "ci_hi": ci["hi"],
                "p25": quantile(multiples, 0.25),
                "p75": quantile(multiples, 0.75),
            }
    if best is None:
        return {"insufficient": True, "n": len(rows), "label": None, "median": None, "ci_lo": None, "ci_hi": None,
                "p25": None, "p75": None}
    return best


def _multiple(entry_mcap, exit_mcap, entry_price=None, exit_price=None) -> float | None:
    if entry_mcap and exit_mcap and float(entry_mcap) > 0 and float(exit_mcap) > 0:
        return float(exit_mcap) / float(entry_mcap)
    if entry_price and exit_price and float(entry_price) > 0 and float(exit_price) > 0:
        return float(exit_price) / float(entry_price)
    return None


def _month_rate(n: int, start_ms: int | None, end_ms: int | None) -> float:
    if n <= 0 or start_ms is None or end_ms is None:
        return 0.0
    months = max((end_ms - start_ms) / (30.44 * MS_DAY), 1.0)
    return n / months


def _local_parts(ms: int) -> tuple[int, int]:
    dt = datetime.fromtimestamp(ms / 1000, tz=timezone.utc).astimezone(_NAIROBI)
    return dt.hour, dt.isoweekday()


def excursions(trade: dict, snapshots: list[dict] | None) -> dict:
    """MFE is the stored peak. MAE is the worst mark only when a price path exists."""
    mfe = trade.get("peak_pct")
    try:
        mfe = None if mfe is None else float(mfe)
    except (TypeError, ValueError):
        mfe = None
    entry = trade.get("entry_price_sol")
    t0 = trade.get("entry_utc_ms")
    t1 = trade.get("exit_utc_ms")
    mae = None
    if entry and t0 and snapshots:
        try:
            entry_f = float(entry)
        except (TypeError, ValueError):
            entry_f = 0
        if entry_f > 0:
            marks = []
            for snap in snapshots:
                if snap.get("mint") != trade.get("mint"):
                    continue
                ts = snap.get("ts_utc_ms")
                price = snap.get("price_sol")
                if ts is None or price is None:
                    continue
                if int(ts) < int(t0):
                    continue
                if t1 is not None and int(ts) > int(t1):
                    continue
                try:
                    marks.append((float(price) / entry_f - 1) * 100)
                except (TypeError, ValueError):
                    continue
            if marks:
                mae = min(marks)
    return {"mfe_pct": mfe, "mae_pct": mae, "mae_known": mae is not None}


def _cohort_stats(rows: list[dict]) -> dict:
    n = len(rows)
    if n < MIN_N:
        return {"n": n, "insufficient": True, "win_rate": None, "median_multiple": None, "volatility": None}
    multiples = [r["multiple"] for r in rows if r.get("multiple")]
    wins = sum(1 for r in rows if r.get("win"))
    mean = sum(multiples) / len(multiples) if multiples else None
    vol = None
    if multiples and mean is not None:
        vol = math.sqrt(sum((m - mean) ** 2 for m in multiples) / len(multiples))
    return {"n": n, "insufficient": False, "win_rate": wins / n, "median_multiple": median(multiples), "volatility": vol}


def build_report(whale_trades: list[dict], coins: list[dict], paper_trades: list[dict] | None = None,
                 profiles: dict | None = None, snapshots: list[dict] | None = None, now_ms: int = 0,
                 date_from_ms: int | None = None, date_to_ms: int | None = None,
                 profitable_only: bool = True, min_trades_per_month: float = 30,
                 min_win_rate: float = 0.0, ten_k_only: bool = True, run_id: str | None = None) -> dict:
    """Timing report for closed trades of tracked wallets, plus a paper overlay."""
    from rugstat.backfill.rounds import build_rounds

    launches = {c["mint"]: c.get("launch_utc_ms") for c in coins if c.get("mint") and c.get("launch_utc_ms")}
    profiles = profiles or {}
    paper_trades = paper_trades or []
    if run_id:
        paper_trades = [t for t in paper_trades if t.get("engine_run_id") == run_id]
    closed = build_rounds(whale_trades or [])

    rows = []
    for pos in closed:
        launch = launches.get(pos["mint"])
        entry_ms = pos.get("entry_ms")
        exit_ms = pos.get("exit_ms")
        if entry_ms is None or exit_ms is None:
            continue
        if date_from_ms is not None and entry_ms < date_from_ms:
            continue
        if date_to_ms is not None and entry_ms > date_to_ms:
            continue
        multiple = pos.get("multiple")
        if pos.get("entry_age_s") is not None:
            delay = float(pos["entry_age_s"]) / 60
        else:
            delay = (entry_ms - int(launch)) / 1000 / 60 if launch else None
        exit_delay = (exit_ms - int(launch)) / 1000 / 60 if launch else None
        hold_min = (pos.get("hold_s") or 0) / 60
        cost = pos.get("size_sol") or pos.get("cost_sol") or 0
        pnl = pos.get("pnl_sol")
        ret = (pnl / cost) if cost and pnl is not None else None
        rows.append({
            "wallet": pos["wallet"], "mint": pos["mint"], "entry_ms": entry_ms, "exit_ms": exit_ms,
            "entry_min": delay, "exit_min": exit_delay, "hold_min": hold_min,
            "multiple": multiple, "size_sol": float(cost or 0), "pnl_sol": pnl, "return": ret,
            "win": pnl is not None and pnl > 0, "series": "trader",
            "mcap_at_entry": pos.get("mcap_at_entry") if pos.get("mcap_at_entry") is not None else pos.get("entry_mcap_usd"),
            "crossed_10k_utc_ms": pos.get("crossed_10k_utc_ms"),
        })

    by_wallet: dict[str, list[dict]] = {}
    for row in rows:
        by_wallet.setdefault(row["wallet"], []).append(row)

    included = []
    excluded = []
    for wallet, group in by_wallet.items():
        times = [r["entry_ms"] for r in group]
        pnl = sum(r["pnl_sol"] or 0 for r in group)
        wins = sum(1 for r in group if r["win"])
        rate, n = _month_rate(len(group), min(times), max(times)), len(group)
        win_rate = wins / n if n else None
        ok = True
        why = []
        if profitable_only and not pnl > 0:
            ok = False
            why.append("not profitable")
        if rate <= float(min_trades_per_month):
            ok = False
            why.append("at or under the trades-per-month floor")
        if min_win_rate and (win_rate is None or win_rate < float(min_win_rate)):
            ok = False
            why.append("under min win rate")
        meta = {"wallet": wallet, "label": (profiles.get(wallet) or {}).get("label"), "n": n,
                "pnl_sol": pnl, "win_rate": win_rate, "per_month": rate, "included": ok, "why": why}
        (included if ok else excluded).append(meta)

    kept = {m["wallet"] for m in included}
    chosen = [r for r in rows if r["wallet"] in kept and r["entry_min"] is not None]
    with_multiple = [r for r in chosen if r["multiple"] is not None and r["multiple"] > 0]
    above = [r for r in with_multiple if r.get("mcap_at_entry") is not None and float(r["mcap_at_entry"]) >= 10000]
    below = [r for r in with_multiple if r.get("mcap_at_entry") is not None and float(r["mcap_at_entry"]) < 10000]
    plotable = above if ten_k_only else with_multiple

    def point(r):
        since = None
        if r.get("crossed_10k_utc_ms") and r.get("entry_ms") and int(r["entry_ms"]) >= int(r["crossed_10k_utc_ms"]):
            since = (int(r["entry_ms"]) - int(r["crossed_10k_utc_ms"])) / 60000
        return {"x": r["entry_min"], "y": r["multiple"], "exit_min": r["exit_min"], "hold_min": r["hold_min"],
                "size_sol": r["size_sol"], "wallet": r["wallet"], "mint": r["mint"], "series": "trader",
                "since_10k_min": since}

    points = [point(r) for r in plotable]
    paper_points = []
    paper_rows = []
    for trade in paper_trades:
        if trade.get("status") != "closed" or trade.get("side") not in (None, "long"):
            continue
        entry_ms = trade.get("entry_utc_ms")
        if not entry_ms:
            continue
        if date_from_ms is not None and entry_ms < date_from_ms:
            continue
        if date_to_ms is not None and entry_ms > date_to_ms:
            continue
        launch = launches.get(trade.get("mint"))
        if not launch:
            continue
        multiple = _multiple(trade.get("entry_mcap_usd"), trade.get("exit_mcap_usd"),
                             trade.get("entry_price_sol"), trade.get("exit_price_sol"))
        entry_min = (entry_ms - int(launch)) / 1000 / 60
        exit_ms = trade.get("exit_utc_ms")
        exit_min = (exit_ms - int(launch)) / 1000 / 60 if exit_ms else None
        hold_min = (trade.get("hold_time_s") or 0) / 60
        exc = excursions(trade, snapshots)
        paper_rows.append({"mint": trade.get("mint"), "entry_min": entry_min, "exit_min": exit_min,
                           "hold_min": hold_min, "multiple": multiple, "return_pct": trade.get("pnl_pct_after_fees"),
                           "size_sol": trade.get("size_sol"), **exc})
        if multiple and multiple > 0:
            paper_points.append({"x": entry_min, "y": multiple, "exit_min": exit_min, "hold_min": hold_min,
                                 "size_sol": float(trade.get("size_sol") or 0), "mint": trade.get("mint"),
                                 "series": "paper"})

    n = len(plotable)
    best_entry = _best_bin(plotable, "entry_min", ENTRY_EDGES_MIN) if n >= MIN_N else {
        "insufficient": True, "n": n, "label": None, "median": None, "ci_lo": None, "ci_hi": None, "p25": None, "p75": None}
    best_exit_time = _best_bin([r for r in plotable if r.get("exit_min") is not None], "exit_min", EXIT_EDGES_MIN) if n >= MIN_N else {
        "insufficient": True, "n": n, "label": None, "median": None, "ci_lo": None, "ci_hi": None, "p25": None, "p75": None}

    # median line across entry bins (shown even for small bins; the line is a description, n is on each bin)
    median_line = []
    for i in range(len(ENTRY_EDGES_MIN) - 1):
        chunk = [r["multiple"] for r in plotable if _bin_index(r["entry_min"], ENTRY_EDGES_MIN) == i]
        med = median(chunk) if chunk else None
        if med is None:
            continue
        median_line.append({"x": (ENTRY_EDGES_MIN[i] + ENTRY_EDGES_MIN[i + 1]) / 2, "y": med, "n": len(chunk)})

    heat = []
    for i in range(len(ENTRY_EDGES_MIN) - 1):
        for j in range(len(HOLD_EDGES_MIN) - 1):
            cell = [r for r in plotable if _bin_index(r["entry_min"], ENTRY_EDGES_MIN) == i
                    and _bin_index(r["hold_min"], HOLD_EDGES_MIN) == j]
            cn = len(cell)
            item = {"i": i, "j": j, "n": cn, "entry": _label(ENTRY_EDGES_MIN[i], ENTRY_EDGES_MIN[i + 1]),
                    "hold": _label(HOLD_EDGES_MIN[j], HOLD_EDGES_MIN[j + 1]),
                    "median": None, "win_rate": None}
            if cn >= MIN_N:
                item["median"] = median([r["multiple"] for r in cell])
                item["win_rate"] = sum(1 for r in cell if r["win"]) / cn
            heat.append(item)

    hours = [0] * 24
    dows = [0] * 7
    for r in plotable:
        hour, dow = _local_parts(r["entry_ms"])
        hours[hour] += 1
        dows[dow - 1] += 1

    entry_minutes = [r["entry_min"] for r in plotable]
    return {
        "min_n": MIN_N,
        "filters": {
            "profitable_only": profitable_only,
            "min_trades_per_month": min_trades_per_month,
            "min_win_rate": min_win_rate,
            "date_from_ms": date_from_ms,
            "date_to_ms": date_to_ms,
            "ten_k_only": ten_k_only,
            "run_id": run_id,
        },
        "population": {
            "traders": len(included),
            "trades": n,
            "considered_traders": len(included) + len(excluded),
            "excluded": excluded,
            "missing_multiple": len(chosen) - len(plotable),
        },
        "summary": {
            "insufficient": n < MIN_N,
            "n": n,
            "best_entry": best_entry,
            "best_exit_time": best_exit_time,
            "best_exit_multiple": {
                "insufficient": best_entry.get("insufficient", True),
                "p25": best_entry.get("p25"),
                "p75": best_entry.get("p75"),
                "median": best_entry.get("median"),
                "ci_lo": best_entry.get("ci_lo"),
                "ci_hi": best_entry.get("ci_hi"),
                "n": best_entry.get("n"),
                "label": None if best_entry.get("insufficient") else f"{best_entry['p25']:.2f}x–{best_entry['p75']:.2f}x" if best_entry.get("p25") is not None else None,
            },
        },
        "comparison_10k": {"below": _cohort_stats(below), "above": _cohort_stats(above)},
        "scatter_since_10k": {"points": [{"x": p["since_10k_min"], "y": p["y"], "hold_min": p["hold_min"],
                                          "size_sol": p["size_sol"], "series": "trader"}
                                         for p in points if p.get("since_10k_min") is not None],
                              "n": sum(1 for p in points if p.get("since_10k_min") is not None),
                              "y_scale": "log"},
        "scatter_multiple": {"points": points, "paper": paper_points, "median_line": median_line, "n": n,
                             "y_scale": "log", "y_min": 1, "y_note": "1x to 100x+"},
        "scatter_time": {"points": [{"x": p["x"], "y": p["exit_min"], "hold_min": p["hold_min"], "size_sol": p["size_sol"],
                                     "series": p["series"]} for p in points if p.get("exit_min") is not None],
                         "paper": [{"x": p["x"], "y": p["exit_min"], "hold_min": p["hold_min"], "size_sol": p["size_sol"],
                                    "series": "paper"} for p in paper_points if p.get("exit_min") is not None],
                         "n": n},
        "entry_hist": histogram(entry_minutes, ENTRY_EDGES_MIN),
        "entry_kde": kde(entry_minutes),
        "heatmap": {"entry_edges": ENTRY_EDGES_MIN, "hold_edges": HOLD_EDGES_MIN, "cells": heat, "n": n,
                    "insufficient": n < MIN_N},
        "hour_of_day": {"counts": hours, "n": n, "tz": "Africa/Nairobi", "insufficient": n < MIN_N},
        "day_of_week": {"counts": dows, "labels": ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat", "Sun"],
                        "n": n, "insufficient": n < MIN_N},
        "paper": paper_rows,
        "hold_vs_return": [{"x": r["hold_min"], "y": r["multiple"], "n": 1} for r in plotable],
        "mcap_vs_return": [{"x": r["multiple"], "y": r["multiple"]} for r in plotable],
    }


def curve_progress(snapshot: dict | None, coin: dict | None = None) -> dict | None:
    if coin and coin.get("graduated_utc_ms"):
        return {"pct": 100.0, "sol": GRADUATION_SOL, "graduated": True}
    if not snapshot:
        return None
    if snapshot.get("curve_complete"):
        sol = snapshot.get("curve_real_sol")
        return {"pct": 100.0, "sol": float(sol) if sol is not None else GRADUATION_SOL, "graduated": True}
    sol = snapshot.get("curve_real_sol")
    if sol is None:
        return None
    try:
        sol_f = float(sol)
    except (TypeError, ValueError):
        return None
    pct = max(0.0, min(100.0, sol_f / GRADUATION_SOL * 100))
    return {"pct": pct, "sol": sol_f, "graduated": False}
