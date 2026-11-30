"""v1.0.4: renormalized scores, locks, matching, and the shadow model."""
import time

from rugstat.common.lock import InstanceLock
from rugstat.matching.confluence import confluence_clusters
from rugstat.matching.parsed import interpret_probe, select_tracker_mode
from rugstat.matching.positions import build_positions
from rugstat.matching.reference import load_seed_references
from rugstat.matching.tiers import tier_of, trader_factor, wallet_metrics
from rugstat.ml.infer import apply_mode, predict_proba, shadow_decision
from rugstat.ml.train import train_rows
from rugstat.paper.sizing import conviction_size
from rugstat.scorer import scorer as S
from rugstat.common.config import ROOT, load_config
from tests.test_paper import alert, engine
from rugstat.common.ids import uuid7
from rugstat.paper.account import PaperAccount
from tests.helpers import seed_coin


def _passing():
    return {
        "mint_authority_revoked": True, "freeze_authority_revoked": True, "rug_danger": False,
        "max_cluster_pct": 10, "dev_sold_pct_10m": 0, "liquidity_usd": 50000, "market_cap_usd": 20000,
        "sniper": 0, "bundle": 0, "dev_buy_sol": 1, "holders_now": 80, "holders_10m_ago": 40,
        "price_change_5m_pct": 10, "top_10_pct": 25, "top_1_pct": 6,
        "whale_observed": False, "narrative_observed": False, "callout_observed": False,
    }


def test_missing_components_are_renormalized_not_zero():
    cfg = load_config()
    weights = cfg.get("default_weights")["weights"]
    params = cfg.get("default_weights")["params"]
    gates = cfg.get("gates")
    scored = S.score_coin(_passing(), weights, params, gates, threshold=60, high=85)
    assert "whale_signal" not in scored["components_available"]
    assert "narrative_match" not in scored["components_available"]
    assert scored["total_score"] > 55
    assert scored["decision"] in ("paper", "paper_high")
    assert load_config().get("paper.buy_threshold") == 60
    assert load_config().get("scorer.alert_threshold") == 70


def test_primary_mode_cannot_skip_a_failed_gate():
    assert apply_mode("primary", "skip", False, 0.99) == "skip"
    assert apply_mode("primary", "watch", True, 0.9) == "paper"
    assert apply_mode("shadow", "watch", True, 0.9) == "watch"


def test_instance_lock_blocks_a_second_process(tmp_path):
    first = InstanceLock("run-all", tmp_path)
    second = InstanceLock("run-all", tmp_path)
    assert first.acquire()
    assert second.acquire() is False
    assert "already running" in second.message()
    first.release()
    assert second.acquire()
    second.release()


def test_positions_are_idempotent_and_mark_unknown_cost():
    trades = [
        {"wallet": "A", "mint": "M", "side": "buy", "token_amount": 10, "sol_amount": 1, "block_utc_ms": 1_000, "signature": "b1", "mcap_at_trade_usd": 12000},
        {"wallet": "A", "mint": "M", "side": "sell", "token_amount": 4, "sol_amount": 0.5, "block_utc_ms": 2_000, "signature": "s1"},
        {"wallet": "A", "mint": "M", "side": "sell", "token_amount": 6, "sol_amount": 0.8, "block_utc_ms": 3_000, "signature": "s2"},
        {"wallet": "A", "mint": "M", "side": "sell", "token_amount": 1, "sol_amount": 0.1, "block_utc_ms": 500, "signature": "early"},
    ]
    once = build_positions(trades)
    twice = build_positions(trades)
    assert [r["position_id"] for r in once] == [r["position_id"] for r in twice]
    closed = next(r for r in once if r.get("status") == "closed" and r.get("net_multiple"))
    assert closed["net_multiple"] == 1.3
    assert any(r.get("flags") == "unknown_cost_basis" for r in once)


def test_confluence_and_factor_cap():
    now = 1_000_000
    buys = [
        {"wallet": "a1", "cluster_id": "c1", "tier": "A", "ts": now - 60_000, "mcap": 12000},
        {"wallet": "a2", "cluster_id": "c1", "tier": "A", "ts": now - 50_000, "mcap": 12000},
        {"wallet": "b1", "cluster_id": "c2", "tier": "B", "ts": now - 40_000, "mcap": 13000},
    ]
    found = confluence_clusters(buys, now_ms=now, window_ms=600_000)
    assert found["fired"] and found["clusters_n"] == 2 and found["points"] == 5
    factor = trader_factor([
        {"tier": "A", "cluster_id": "c1"}, {"tier": "A", "cluster_id": "c1"},
        {"tier": "B", "cluster_id": "c2"}, {"tier": "C", "cluster_id": "c3"},
        {"tier": "Watch", "cluster_id": "c4"}, {"tier": "A", "cluster_id": "c5"},
        {"tier": "A", "cluster_id": "c6"}, {"tier": "A", "cluster_id": "c7"},
        {"tier": "A", "cluster_id": "c8"}, {"tier": "A", "cluster_id": "c9"},
    ])
    assert factor["factor"] <= 1.25
    assert factor["uncapped"] > factor["factor"]
    sized = conviction_size(score=80, equity_usd=1000, sol_usd=100, liquidity_usd=1_000_000,
                            open_exposure_usd=0, traders=[], rule_values={}, holding_above_10k=True,
                            confluence_mult=found["size_mult"])
    assert sized["size_pct"] <= 0.15
    assert sized["confluence_mult"] == 1.1
    metrics = wallet_metrics([{"status": "closed", "confidence": "full", "net_multiple": 1.2}] * 10)
    assert tier_of(metrics) == "C"
    assert tier_of({"n": 40, "win_rate": 0.5, "log_mean_multiple": 1.2, "lift_10k": 1.3}) == "A"
    assert tier_of({"n": 40, "win_rate": 0.9, "log_mean_multiple": 2, "lift_10k": 2}, bot=True) == "Excluded"


def test_parsed_events_fallback_and_optional_leaderboard():
    assert interpret_probe(404, "not found")["parser"] == "enhanced_v0"
    assert "falling back" in interpret_probe(404, "not found")["note"]
    assert select_tracker_mode("stream", {})[0] == "poll"
    assert select_tracker_mode("stream", {"parsed_events": True, "parsed_streams": True})[0] == "stream"
    rows = load_seed_references(ROOT / "data" / "seed")
    assert rows
    assert load_config().get("sources.pumpportal.subscribe_account_trades") is False


def test_shadow_model_trains_on_older_rows_and_infers_quickly(tmp_path):
    rows = []
    for i in range(80):
        rows.append({
            "ts": 1_000 + i, "label": 1 if i % 3 == 0 else 0,
            "mcap_usd": 20000 + i, "age_s": 100 + i, "hour": i % 24,
            "whale_signal": 0.2, "buy_pressure": 0.8, "early_structure": 0.7, "holder_spread": 0.6,
            "narrative_match": None, "momentum": 0.4, "liquidity": 0.9, "callout_signal": None,
            "tracked_traders": 1, "quality_traders": 0, "confluence_clusters": 0,
        })
    result = train_rows(rows, min_rows=40, model_dir=tmp_path, version="ml-test")
    assert result["ok"]
    assert result["metrics"]["n_valid"] == 16
    assert result["metrics"]["auc"] is not None
    assert result["metrics"]["precision_top_decile"] is not None
    assert result["metrics"]["calibration"]
    prob = None
    for _ in range(5):
        started = time.perf_counter()
        prob = predict_proba(rows[-1], tmp_path)
        elapsed = (time.perf_counter() - started) * 1000
    assert prob is not None and 0.0 <= prob <= 1.0
    assert elapsed < 5
    shadow = shadow_decision(prob)
    assert "shadow_would_buy" in shadow
    assert train_rows(rows[:10], min_rows=500)["ok"] is False


def test_research_short_does_not_move_cash(make_csv):
    col = make_csv("collector")
    seed_coin(col)
    col.append("sol_prices", {"id": uuid7(), "sol_usd": 100, "source": "test"})
    e = engine(make_csv)
    acct = PaperAccount(e.account_path(), 1000, e.run_id())
    e._acct = acct
    before = acct.cash_usd
    row = e.open_short("MINTpump1", {"reason": "rug_dev_sell"})
    assert row["side"] == "short_paper"
    assert row["exit_plan"]["counts_toward_bankroll"] is False
    assert e.account().cash_usd == before
