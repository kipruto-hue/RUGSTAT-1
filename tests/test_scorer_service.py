from rugstat.common.ids import uuid7
from rugstat.scorer.scorer import Scorer
from tests.helpers import seed_coin


def test_scorer_writes_scores_and_alert_with_cooldown(make_csv):
    col = make_csv("collector")
    now = seed_coin(col)
    col.upsert("whale_trades", {"id": uuid7(), "signature": "S1", "wallet": "W1", "mint": "MINTpump1", "side": "buy",
                                "sol_amount": 12, "token_amount": 1e6, "mcap_at_trade_usd": 60000,
                                "block_utc_ms": now - 30_000})
    prof = make_csv("profiler")
    prof.upsert("whale_profiles", {"wallet": "W1", "as_of_date": "2026-11-29", "category": "large_whale"})
    sc = Scorer(storage=make_csv("scorer"))
    assert sc.run_once(now) == 1
    s = sc.st.recent("scores", 0)[-1]
    assert s["gates_passed"] and s["whale_signal"] > 0.6 and s["inputs"]["mint"] == "MINTpump1"
    assert s["total_score"] >= 70 and s["decision"] in ("paper", "paper_high")
    alerts = sc.st.recent("alerts", 0)
    assert len(alerts) == 1 and alerts[0]["payload"]["schema"] == "alert.v1"
    # rescore after interval: cooldown -> no second alert
    sc.last.pop("MINTpump1")
    sc.run_once(now + 31_000)
    assert len(sc.st.recent("alerts", 0)) == 1
    assert sc.st.recent("scores", 0)[-1]["inputs"]["cooldown"] is True


def test_failed_gate_scores_zero(make_csv):
    col = make_csv("collector")
    now = seed_coin(col, liq=5000)
    sc = Scorer(storage=make_csv("scorer"))
    sc.run_once(now)
    s = sc.st.recent("scores", 0)[-1]
    assert not s["gates_passed"] and s["failed_gate"] == "liquidity" and s["total_score"] == 0
    assert s["decision"] == "skip" and not sc.st.recent("alerts", 0)


def test_weights_approval_switches_version(make_csv):
    gr = make_csv("grader")
    gr.upsert("weights_versions", {"version": "w-0002", "weights": {"weights": {"liquidity": 100}}, "active": False})
    ui = make_csv("ui")
    from rugstat.common.control import Controls
    sc = Scorer(storage=make_csv("scorer"))
    assert sc.weights()[0] == "w-0001"
    Controls(ui).set("weights_active_version", "w-0002")
    sc.ctl._t = 0
    sc._weights_cache = (None, None, None)
    ver, w, _ = sc.weights()
    assert ver == "w-0002" and w == {"liquidity": 100}
