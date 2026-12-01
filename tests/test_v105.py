"""v1.0.5: fee hurdle, hold proposal, exits, gate audit, alert feed."""
from rugstat.analysis.gates import audit
from rugstat.analysis.holds import analyze
from rugstat.common.config import load_config
from rugstat.common.ids import uuid7
from rugstat.exits import rules as R
from rugstat.feed.load import merged_feed, parse_jsonl
from rugstat.paper.account import PaperAccount
from tests.helpers import seed_coin
from tests.test_exits import EX, mk, pos
from tests.test_paper import alert, engine


def test_small_expected_move_is_skipped(make_csv):
    seed_coin(make_csv("collector"))
    e = engine(make_csv)
    bad = alert()
    bad["payload"]["expected_move_pct"] = 0.4
    assert e.on_alert(bad) is None
    good = alert("MINTpump2")
    seed_coin(make_csv("collector"), mint="MINTpump2")
    opened = e.on_alert(good)
    assert opened["status"] == "open"
    assert opened["sizing"]["fee_hurdle_pct"] > 3


def test_close_logs_fee_split(make_csv):
    seed_coin(make_csv("collector"))
    e = engine(make_csv)
    opened = e.on_alert(alert())
    closed = e.close(opened, "trailing_stop", 1.0)
    split = closed["fee_breakdown"]
    assert split["exit_reason"] == "trailing_stop"
    assert split["net_sol"] == closed["pnl_sol_after_fees"]
    assert {"gross_sol", "swap_fees_sol", "priority_fees_sol", "slippage_est_sol", "hold_s"} <= set(split)
    assert split["hold_s"] is not None


def test_hold_proposal_is_not_applied():
    positions = [{"status": "closed", "confidence": "full", "net_multiple": 1.8, "hold_secs": 900}] * 30
    paper = [{"side": "long", "status": "closed", "hold_time_s": 40, "exit_reason": "time_window",
              "peak_pct": 80, "exit_plan": {"mfe_pct": 80, "mae_pct": -10}}] * 30
    report = analyze(positions, paper, load_config().get("exits"))
    assert report["applied"] is False
    assert report["proposed"]["auto_apply"] is False
    assert report["proposed"]["default_window_s"] == 900
    assert report["paper"]["median_mfe_pct"] == 80


def test_timer_waits_while_price_trends_and_fail_exit_fires():
    rising = [1.0, 1.01, 1.02, 1.03, 1.04]
    assert R.evaluate(pos(), mk(1.05, now=1_200_000, prices_30s=rising), EX) is None
    assert R.evaluate(pos(), mk(0.99, now=100_000, buy_ratio=0.1), EX)[0] == "fail_exit"
    assert R.evaluate(pos(confluence_sold_frac=0.5), mk(1.1), EX) == ("confluence_exit", 1.0)


def test_gate_audit_counts_without_changing_gates():
    scores = [
        {"id": "a", "mint": "M", "failed_gate": "rugcheck_danger", "gates_passed": False, "price_sol": 1},
        {"id": "b", "mint": "N", "failed_gate": "rugcheck_danger", "gates_passed": False, "price_sol": 1},
        {"id": "c", "mint": "P", "failed_gate": "authorities", "gates_passed": False, "price_sol": 1},
        {"id": "d", "mint": "Q", "gates_passed": True, "price_sol": 1},
    ]
    report = audit(scores, {"a": [1, 2.2], "b": [1, 0.4], "c": []}, {"b"})
    assert report["loosened"] is False
    assert report["rejected"] == 3
    assert report["gates"]["rugcheck_danger"]["plus_100"] == 1
    assert report["gates"]["rugcheck_danger"]["rugged"] == 1
    assert report["gates"]["authorities"]["unknown"] == 1


def test_feed_parses_jsonl_and_keeps_local_events():
    text = '\n{"ts": 50, "source": "x", "title": "Dogs", "body": "posts", "links": [], "tickers": ["DOG"], "mint": null}\nbad\n'
    remote = parse_jsonl(text)
    assert len(remote) == 1 and remote[0]["title"] == "Dogs"

    class Store:
        def latest_all(self, name):
            if name == "alerts":
                return [{"ts_utc_ms": 10, "mint": "M", "payload": {"score": 70, "tier": "normal"}}]
            return []

    rows = merged_feed(Store(), text)
    assert rows[0]["title"] == "Dogs"
    assert any(row["source"] == "rugstat" for row in rows)


def test_research_short_still_does_not_touch_cash(make_csv):
    seed_coin(make_csv("collector"))
    col = make_csv("collector")
    col.append("sol_prices", {"id": uuid7(), "sol_usd": 100, "source": "test"})
    e = engine(make_csv)
    acct = PaperAccount(e.account_path(), 1000, e.run_id())
    e._acct = acct
    e.open_short("MINTpump1", {"reason": "rug_dev_sell"})
    assert acct.cash_usd == 1000
