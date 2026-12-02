"""hold_time_stats, band_stats and gate_status."""
from __future__ import annotations

import datetime as _dt

from rugstat.common.bands import band_names, band_of
from rugstat.common.ids import uuid7
from rugstat.common.time import iso_week, now_ms
from rugstat.exits.rules import exit_window_s
from rugstat.profiler.positions import fifo_positions

DAY = 86_400_000


def pct(vals: list[float], q: float):
    if not vals:
        return None
    v = sorted(vals)
    k = (len(v) - 1) * q
    f = int(k)
    c = min(f + 1, len(v) - 1)
    return v[f] + (v[c] - v[f]) * (k - f)


def hold_time_rows(whale_positions: list[dict], rugs: list[dict], paper: list[dict], ex: dict, as_of: str) -> list[dict]:
    rows = []
    for band in band_names():
        win = [p["hold_s"] for p in whale_positions if p.get("pnl_sol", 0) > 0 and band_of(p.get("entry_mcap_usd")) == band]
        rg = [r["time_to_rug_s"] for r in rugs if band_of(r.get("mcap_usd")) == band]
        pp = [t["hold_time_s"] for t in paper if t.get("mcap_band") == band and t.get("hold_time_s") is not None]

        def row(cohort, vals, **extra):
            return {"id": uuid7(), "as_of_date": as_of, "mcap_band": band, "cohort": cohort, "n": len(vals),
                    "p25_s": _i(pct(vals, .25)), "p50_s": _i(pct(vals, .5)), "p75_s": _i(pct(vals, .75)),
                    "p90_s": _i(pct(vals, .9)), **extra}

        rows.append(row("whale_winners", win))
        rows.append(row("rugs", rg, time_to_rug_p25_s=_i(pct(rg, .25)), time_to_rug_p50_s=_i(pct(rg, .5))))
        rows.append(row("paper", pp))
        w = exit_window_s(pct(win, .5), pct(rg, .25), len(win), len(rg), ex)
        rows.append({"id": uuid7(), "as_of_date": as_of, "mcap_band": band, "cohort": "combined",
                     "n": min(len(win), len(rg)), "p50_s": _i(pct(win, .5)), "time_to_rug_p25_s": _i(pct(rg, .25)),
                     "exit_window_s": w})
    return rows


def _i(v):
    return None if v is None else int(v)


def band_rows(closed: list[dict], as_of: str, min_n: int = 30) -> list[dict]:
    rows = []
    for band in band_names():
        ts = [t for t in closed if t.get("mcap_band") == band]
        n = len(ts)
        wins = sum(1 for t in ts if (t.get("pnl_sol_after_fees") or 0) > 0)
        avg = sum(t.get("pnl_pct_after_fees") or 0 for t in ts) / n if n else None
        enabled = True if n < min_n else (avg or 0) > 0
        rows.append({"id": uuid7(), "as_of_date": as_of, "mcap_band": band, "n": n,
                     "win_rate": wins / n if n else None, "avg_pnl_pct_after_fees": avg, "enabled": enabled})
    return rows


def worst_streak(closed: list[dict]) -> int:
    worst = cur = 0
    for t in sorted(closed, key=lambda t: t.get("exit_utc_ms") or 0):
        if (t.get("pnl_sol_after_fees") or 0) > 0:
            cur = 0
        else:
            cur += 1
            worst = max(worst, cur)
    return worst


def gate_status_row(closed: list[dict], cfg_grader: dict, now: int | None = None, min_week_trades: int = 10) -> dict:
    n = len(closed)
    net = sum(t.get("pnl_sol_after_fees") or 0 for t in closed)
    ws = worst_streak(closed)
    weeks: dict[str, list] = {}
    for t in closed:
        weeks.setdefault(iso_week(t.get("exit_utc_ms") or 0), []).append(t.get("pnl_sol_after_fees") or 0)
    stable = sum(1 for v in weeks.values() if len(v) >= min_week_trades and sum(v) > 0)
    need_n = cfg_grader.get("min_trades_live", 200)
    max_ws = cfg_grader.get("max_worst_streak", 8)
    need_w = cfg_grader.get("min_stable_weeks", 3)
    wins = sum(1 for t in closed if (t.get("pnl_sol_after_fees") or 0) > 0)
    win_rate = (wins / n) if n else None
    checks = {"trades": n >= need_n, "net_profitable": net > 0, "worst_streak": ws < max_ws, "weeks": stable >= need_w}
    return {"id": uuid7(), "as_of_utc_ms": now or now_ms(), "paper_trades_n": n, "net_pnl_sol": net,
            "worst_streak": ws, "weeks_stable": stable, "all_passed": all(checks.values()),
            "detail": {"checks": checks, "need": {"trades": need_n, "worst_streak_lt": max_ws, "weeks": need_w},
                       "progress": {"n": n, "wins": wins, "win_rate": win_rate, "net_pnl_sol": net},
                       "weeks": {k: {"n": len(v), "pnl": sum(v)} for k, v in sorted(weeks.items())}}}


def today() -> str:
    return _dt.datetime.now(_dt.timezone.utc).strftime("%Y-%m-%d")


def rugs_from_signals(signals: list[dict]) -> list[dict]:
    out, seen = [], set()
    for s in signals:
        if s.get("position_kind") != "short_paper" or not str(s.get("reason", "")).startswith("rug"):
            continue
        p = s.get("payload") or {}
        if s["mint"] in seen or not p.get("launch_utc_ms"):
            continue
        seen.add(s["mint"])
        out.append({"mint": s["mint"], "time_to_rug_s": (s["ts_utc_ms"] - p["launch_utc_ms"]) / 1000,
                    "mcap_usd": p.get("mcap_usd")})
    return out


def whale_positions(st, now: int, days: int = 30) -> list[dict]:
    trades = st.latest_all("whale_trades", since_utc_ms=now - days * DAY)
    return fifo_positions(trades)
