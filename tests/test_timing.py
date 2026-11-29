"""Timing lab math: real rows only, no estimate below n=30, multiples uncapped."""
from rugstat.analytics.timing import MIN_N, build_report, bootstrap_median, histogram

LAUNCH = 1_700_000_000_000


def _pair(i, wallet, entry_min, exit_multiple, pnl=0.2, hold_min=8):
    mint = f"M{wallet}{i}"
    entry = LAUNCH + int(entry_min * 60_000)
    exit_ms = entry + int(hold_min * 60_000)
    sig = f"sell-{wallet}-{i}"
    buy = {"wallet": wallet, "mint": mint, "side": "buy", "block_utc_ms": entry, "ts_utc_ms": entry,
           "sol_amount": 1.0, "token_amount": 10, "mcap_at_trade_usd": 10_000, "signature": f"buy-{wallet}-{i}"}
    sell = {"wallet": wallet, "mint": mint, "side": "sell", "block_utc_ms": exit_ms, "ts_utc_ms": exit_ms,
            "sol_amount": 1.0 + pnl, "token_amount": 10, "mcap_at_trade_usd": 10_000 * exit_multiple,
            "signature": sig}
    return buy, sell


def _coins(trades):
    mints = {t["mint"] for t in trades}
    return [{"mint": m, "launch_utc_ms": LAUNCH} for m in mints]


def test_below_30_has_no_estimate():
    trades = []
    for i in range(10):
        trades.extend(_pair(i, "W", 3, 5))
    report = build_report(trades, _coins(trades), now_ms=LAUNCH + 86_400_000, min_trades_per_month=0, profitable_only=True)
    assert report["summary"]["n"] == 10
    assert report["summary"]["insufficient"] is True
    assert report["summary"]["best_entry"]["median"] is None
    assert report["summary"]["best_entry"]["ci_lo"] is None
    assert report["summary"]["best_exit_multiple"]["label"] is None
    assert bootstrap_median([1, 2, 3])["insufficient"] is True


def test_best_window_and_uncapped_multiple():
    trades = []
    for i in range(36):
        mult = 80 if i == 0 else 7
        trades.extend(_pair(i, "whale", 3, mult, pnl=0.4))
    for i in range(5):
        trades.extend(_pair(i, "loser", 3, 0.4, pnl=-0.5))
    report = build_report(trades, _coins(trades), now_ms=LAUNCH + 40 * 86_400_000, min_trades_per_month=30)
    assert report["population"]["traders"] == 1
    assert report["summary"]["insufficient"] is False
    assert report["summary"]["best_entry"]["lo"] == 2
    assert report["summary"]["best_entry"]["hi"] == 4
    ci = report["summary"]["best_entry"]
    assert ci["n"] >= MIN_N
    assert ci["ci_lo"] <= ci["median"] <= ci["ci_hi"]
    assert max(p["y"] for p in report["scatter_multiple"]["points"]) == 80
    assert report["summary"]["best_exit_multiple"]["p75"] >= 7


def test_histogram_counts_match_n():
    hist = histogram([0.2, 1.5, 3, 3.2, 9, 50], [0, 1, 2, 4, 8, 16, 40, 180])
    assert sum(hist["counts"]) == hist["n"] == 6
    assert hist["insufficient"] is True


def test_heatmap_hides_median_under_30():
    trades = []
    for i in range(10):
        trades.extend(_pair(i, "whale", 3, 4, pnl=0.2))
    report = build_report(trades, _coins(trades), now_ms=LAUNCH + 86_400_000, min_trades_per_month=0)
    assert all(cell["median"] is None for cell in report["heatmap"]["cells"])
    assert sum(cell["n"] for cell in report["heatmap"]["cells"]) == 10


def test_empty_filter_is_empty():
    report = build_report([], [], now_ms=LAUNCH)
    assert report["population"]["trades"] == 0
    assert report["scatter_multiple"]["points"] == []
    assert report["summary"]["best_entry"]["label"] is None
