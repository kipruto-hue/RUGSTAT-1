"""v1.0.6: hard entries, hourly cap, longer holds, explainable feed, stricter live lock."""
from rugstat.common.config import load_config
from rugstat.common.ids import uuid7
from rugstat.common.time import now_ms
from rugstat.exits import rules as R
from rugstat.gatekeeper.gatekeeper import live_lock
from rugstat.paper.filters import check_entry, momentum_view
from tests.helpers import seed_coin
from tests.test_exits import EX, mk, pos
from tests.test_paper import alert, engine


def test_hard_mcap_and_flat_momentum_reject():
    cfg = load_config()
    momentum = {"price_change_5m_pct": 20, "buy_ratio": 0.7, "volume_rising": True}
    ok, code, text = check_entry(mcap=5000, momentum=momentum, move_pct=30, hurdle=8, size_sol=0.14,
                                 fee_share=4, entries_last_hour=0, cfg=cfg)
    assert not ok and code == "below_10k" and "Score cannot override" in text
    flat = {"price_change_5m_pct": -2, "buy_ratio": 0.4, "volume_rising": False}
    ok, code, _ = check_entry(mcap=20000, momentum=flat, move_pct=30, hurdle=8, size_sol=0.14,
                              fee_share=4, entries_last_hour=0, cfg=cfg)
    assert code == "no_momentum"
    ok, code, _ = check_entry(mcap=20000, momentum=momentum, move_pct=30, hurdle=8, size_sol=0.14,
                              fee_share=4, entries_last_hour=4, cfg=cfg)
    assert code == "hourly_cap"
    ok, code, _ = check_entry(mcap=20000, momentum=momentum, move_pct=3, hurdle=8, size_sol=0.14,
                              fee_share=4, entries_last_hour=0, cfg=cfg)
    assert code == "fee_edge"
    ok, code, _ = check_entry(mcap=20000, momentum=momentum, move_pct=30, hurdle=8, size_sol=0.01,
                              fee_share=20, entries_last_hour=0, cfg=cfg)
    assert code == "min_notional"
    assert load_config().get("paper.min_edge_over_fees") == 2.0
    assert load_config().get("entry.min_mcap_usd") == 10000


def test_hourly_cap_blocks_the_fifth_long(make_csv):
    col = make_csv("collector")
    e = engine(make_csv)
    for i in range(4):
        mint = f"M{i}"
        seed_coin(col, mint=mint)
        row = e.on_alert(alert(mint))
        assert row and row["status"] == "open"
        assert "Market cap" in (row.get("why") or "")
    seed_coin(col, mint="M4")
    assert e.on_alert(alert("M4")) is None
    reasons = [r.get("reason") for r in e.st.latest_all("entry_rejections")]
    assert "hourly_cap" in reasons


def test_max_hold_is_a_day_and_trend_can_extend():
    assert load_config().get("exits.max_hold_s") == 86400
    assert load_config().get("exits.extended_max_hold_s") == 345600
    rising = [1.0, 1.1, 1.2, 1.3]
    held = pos(window_s=86400, score=80)
    # one hour is not a time exit
    assert R.evaluate(held, mk(1.2, now=3600_000, prices_30s=rising, buy_ratio=0.7), EX) is None
    # past 24h but still strong: stay open, trail remains in the rule order
    assert R.evaluate(held, mk(1.3, now=90_000_000, prices_30s=rising, buy_ratio=0.7), EX) is None
    # past 4 days: time exit even if trending
    assert R.evaluate(held, mk(1.3, now=400_000_000, prices_30s=rising, buy_ratio=0.7), EX)[0] == "time_window"
    # a loser still fail-exits
    assert R.evaluate(pos(), mk(0.99, now=100_000, buy_ratio=0.1), EX)[0] == "fail_exit"


def test_live_gate_needs_win_rate_and_net():
    ctl = {"live_enabled": True, "live_confirmed_utc_ms": now_ms(), "live_size_sol": 0.1, "live_max_size_sol": 0.25}
    weak = {"all_passed": True, "paper_trades_n": 210,
            "detail": {"progress": {"n": 66, "win_rate": 0.09, "net_pnl_sol": -1.2}}}
    ok, why = live_lock(ctl, weak, now_ms())
    assert not ok and any("win rate" in w for w in why) and any("net P&L" in w for w in why)
    strong = {"all_passed": True, "paper_trades_n": 210,
              "detail": {"progress": {"n": 60, "win_rate": 0.6, "net_pnl_sol": 0.4}}}
    assert live_lock(ctl, strong, now_ms())[0]


def test_rejected_feed_is_separate(make_csv):
    from fastapi.testclient import TestClient
    from rugstat.dashboard.app import create_app
    seed_coin(make_csv("collector"), mcap=5000)
    e = engine(make_csv)
    assert e.on_alert(alert()) is None
    client = TestClient(create_app(make_csv("ui")))
    events = client.get("/feed")
    rejected = client.get("/feed?kind=rejected")
    assert events.status_code == 200 and rejected.status_code == 200
    assert "below the $" in rejected.text
    assert "below the $" not in events.text
