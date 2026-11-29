from rugstat.profiler.positions import fifo_positions
from rugstat.profiler.profiler import find_candidates
from rugstat.profiler.profiles import build_profile, categorize


def tr(w, m, side, sol, tok, t):
    return {"wallet": w, "mint": m, "side": side, "sol_amount": sol, "token_amount": tok, "block_utc_ms": t, "ts_utc_ms": t,
            "signature": f"{w}{m}{t}"}


def test_fifo_positions():
    ps = fifo_positions([tr("W", "A", "buy", 1, 100, 0), tr("W", "A", "buy", 1, 100, 1000),
                         tr("W", "A", "sell", 1.5, 100, 2000), tr("W", "A", "sell", 1.5, 100, 62000),
                         tr("W", "B", "sell", 1, 10, 5)])
    assert len(ps) == 1
    p = ps[0]
    assert p["pnl_sol"] == 1.0 and p["hold_s"] == 62 and p["size_sol"] == 2


def test_categories():
    assert categorize({"closed_positions_30d": 40, "median_position_sol": 12, "win_rate_after_fees": 0.5,
                       "net_pnl_sol_30d": 5})[0] == "large_whale"
    assert categorize({"closed_positions_30d": 60, "median_position_sol": 2, "win_rate_after_fees": 0.65,
                       "net_pnl_sol_30d": 5, "hold_win_p50_s": 200})[0] == "medium_ultra_sniper"
    assert categorize({"closed_positions_30d": 60, "median_position_sol": 2, "win_rate_after_fees": 0.65,
                       "net_pnl_sol_30d": 5, "hold_win_p50_s": 400})[0] == "other"
    assert categorize({"closed_positions_30d": 10, "median_position_sol": 50})[0] == "other"
    assert categorize({"closed_positions_30d": 60, "net_pnl_sol_30d": -1})[0] == "excluded"
    assert categorize({"callout_dump_rate": 0.5})[0] == "excluded"


def test_profile_callout_dump_rate():
    trades = [tr("W", "A", "buy", 1, 100, 0), tr("W", "A", "sell", 2, 100, 100_000)]
    callouts = [{"poster_wallet": "W", "mint": "A", "posted_utc_ms": 60_000, "ts_utc_ms": 60_000}]
    p = build_profile("W", fifo_positions(trades), trades, callouts, "2026-11-29")
    assert p["callout_dump_rate"] == 1.0 and p["category"] == "excluded"


def test_discovery_candidates():
    runners = {m: {"launch_ms": 0, "creator": "C"} for m in "ABCD"}
    early = [{"trader": "W1", "mint": m, "side": "buy", "block_utc_ms": 60_000, "ts_utc_ms": 60_000} for m in "ABC"]
    early += [{"trader": "W2", "mint": m, "side": "buy", "block_utc_ms": 60_000, "ts_utc_ms": 60_000} for m in "AB"]
    early += [{"trader": "C", "mint": m, "side": "buy", "block_utc_ms": 0, "ts_utc_ms": 0} for m in "ABCD"]
    early += [{"trader": "W3", "mint": m, "side": "buy", "block_utc_ms": 3_600_000, "ts_utc_ms": 3_600_000} for m in "ABC"]
    assert find_candidates(runners, early, {"C"}) == {"W1": ["A", "B", "C"]}
