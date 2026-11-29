"""v1.0.3: conviction size, $10K paper floor, free Helius plan, callouts, seed."""
import json
from pathlib import Path

from rugstat.common.config import ROOT, load_config
from rugstat.common.ids import uuid7
from rugstat.ingest.callout_parse import normalize_callout
from rugstat.ingest.pumpfun_api import PumpfunApi
from rugstat.paper.account import PaperAccount
from rugstat.paper.sizing import conviction_size, score_base_pct
from rugstat.scorer import scorer as S
from rugstat.tracker.credits import credit_plan
from rugstat.wallets.seed import import_seed
from tests.helpers import seed_coin
from tests.test_paper import alert, engine
from tests.test_timing import LAUNCH, _coins, _pair
from rugstat.analytics.timing import build_report


def test_subscribe_account_trades_stays_off():
    cfg = load_config()
    assert cfg.get("sources.pumpportal.subscribe_account_trades") is False
    live = (ROOT / "rugstat" / "tracker" / "live.py").read_text(encoding="utf-8")
    assert '"subscribeAccountTrade"' not in live
    assert "websockets.connect" not in live
    assert cfg.get("paper.sizing_mode") == "conviction"
    assert cfg.get("paper.max_total_exposure_pct") == 50
    assert cfg.get("paper.max_single_trade_pct") == 15
    assert cfg.get("paper.daily_loss_limit_enabled") is False
    assert PumpfunApi(cfg, None).enabled is False


def test_credit_plan_stays_inside_one_million():
    plan = credit_plan(337, 20)
    assert plan["within_budget"]
    assert plan["total_credits_month"] <= 1_000_000
    assert plan["gap_s"] >= 20
    assert plan["account_trades"] is False
    fast = credit_plan(337, 1)
    assert fast["gap_s"] > 1
    assert fast["total_credits_month"] <= 1_000_000


def test_conviction_bands_and_caps():
    assert score_base_pct(70)[0] == 0.03
    assert abs(score_base_pct(77)[0] - 0.05) < 1e-9
    assert score_base_pct(78)[0] == 0.06
    assert abs(score_base_pct(84)[0] - 0.10) < 1e-9
    assert score_base_pct(85)[0] == 0.10
    assert abs(score_base_pct(100)[0] - 0.15) < 1e-9
    high = conviction_size(score=96, equity_usd=1000, sol_usd=100, liquidity_usd=1_000_000,
                           open_exposure_usd=0, traders=[{"win_rate": 0.7, "closes_30d": 40}],
                           rule_values={"buy_pressure": 1, "early_structure": 1, "holder_spread": 1},
                           holding_above_10k=True)
    assert high["size_pct"] <= 0.15 + 1e-9
    assert high["quality_traders"] == 1
    assert "trader_factor" in high and "buy_pressure_factor" in high and "rug_factor" in high
    thin = conviction_size(score=90, equity_usd=1000, sol_usd=100, liquidity_usd=1000,
                           open_exposure_usd=0, traders=[], rule_values={}, holding_above_10k=True)
    assert thin["binding"] == "liquidity"
    assert thin["size_usd"] <= 20 + 0.01
    full = conviction_size(score=90, equity_usd=1000, sol_usd=100, liquidity_usd=1_000_000,
                           open_exposure_usd=450, traders=[], rule_values={"buy_pressure": 1,
                           "early_structure": 1, "holder_spread": 1}, holding_above_10k=True)
    assert full["binding"] == "exposure"
    assert full["size_usd"] <= 50 + 0.01


def test_conviction_trade_logs_breakdown(make_csv):
    col = make_csv("collector")
    seed_coin(col)
    col.append("sol_prices", {"id": uuid7(), "sol_usd": 100, "source": "test"})
    e = engine(make_csv, mode="conviction")
    PaperAccount(e.account_path(), 1000, e.run_id())
    row = e.on_alert(alert())
    assert row["status"] == "open"
    sizing = row["sizing"]
    assert sizing["mode"] == "conviction"
    assert sizing["size_sol"] == row["size_sol"]
    assert sizing["size_pct"] <= 0.15
    assert {"base_pct", "trader_factor", "above_10k_factor", "buy_pressure_factor", "rug_factor", "liquidity_factor", "binding"} <= set(sizing)


def test_sub_10k_is_not_paper_traded(make_csv):
    col = make_csv("collector")
    seed_coin(col, mcap=5000)
    e = engine(make_csv)
    assert e.on_alert(alert()) is None


def test_seed_import_is_idempotent_and_keeps_user_rows(make_csv):
    st = make_csv("backfill")
    src = ROOT / "data" / "seed" / "wallets_all_import.csv"
    first = next(line.split(",")[1].strip() for line in src.read_text(encoding="utf-8").splitlines()[1:] if "," in line)
    st.upsert("tracked_wallets", {"wallet": first, "label": "mine", "source": "manual", "active": True})
    added = import_seed(st)
    again = import_seed(st)
    assert added["added"] == 336
    assert again["added"] == 0
    assert st.get_latest("tracked_wallets", {"wallet": first})["label"] == "mine"
    assert len({r["wallet"] for r in st.latest_all("tracked_wallets")}) == 337


def test_callout_feed_fields_and_weight_zero():
    row = normalize_callout({
        "calloutId": "c1",
        "author": {"wallet": "W", "username": "ada", "userId": "u1"},
        "coin": {"mint": "MINT"},
        "createdAt": "2026-11-29T12:00:00Z",
        "costBasisUsd": 250,
        "multiple": 3.5,
        "thesis": "early",
    })
    assert row["author"] == "ada" and row["mint"] == "MINT"
    assert row["position_usd"] == 250 and row["profit_multiple"] == 3.5
    assert row["posted_utc_ms"]
    assert normalize_callout({"id": "x"}) is None
    cfg = load_config()
    weights = cfg.get("default_weights")["weights"]
    assert weights.get("callout_signal") == 0
    vals = {k: 1.0 for k in S.RULES}
    assert S.total(vals, weights) == 100


def test_ten_k_filter_and_comparison():
    trades = []
    for i in range(36):
        buy, sell = _pair(i, "W", 3, 4)
        buy["mcap_at_trade_usd"] = 20000
        buy["crossed_10k_utc_ms"] = buy["block_utc_ms"] - 120_000
        trades.extend((buy, sell))
    for i in range(10):
        buy, sell = _pair(100 + i, "W", 3, 2)
        buy["mcap_at_trade_usd"] = 4000
        trades.extend((buy, sell))
    report = build_report(trades, _coins(trades), now_ms=LAUNCH + 86_400_000, min_trades_per_month=0, profitable_only=True)
    assert report["filters"]["ten_k_only"] is True
    assert report["comparison_10k"]["above"]["n"] == 36
    assert report["comparison_10k"]["below"]["n"] == 10
    assert report["comparison_10k"]["below"]["insufficient"] is True
    assert report["comparison_10k"]["below"]["win_rate"] is None
    assert report["scatter_since_10k"]["n"] == 36
    wide = build_report(trades, _coins(trades), now_ms=LAUNCH + 86_400_000, min_trades_per_month=0,
                        profitable_only=True, ten_k_only=False)
    assert wide["population"]["trades"] == 46


def test_holding_above_10k_adds_a_small_bonus():
    cfg = load_config()
    x = {
        "mint_authority_revoked": True, "freeze_authority_revoked": True, "rug_danger": False,
        "max_cluster_pct": 10, "dev_sold_pct_10m": 0, "liquidity_usd": 50000, "market_cap_usd": 20000,
        "sniper": 0, "bundle": 0, "dev_buy_sol": 1, "holders_now": 80, "holders_10m_ago": 40,
        "price_change_5m_pct": 10, "top_10_pct": 25, "top_1_pct": 6,
    }
    w, params, gates = cfg.get("default_weights")["weights"], cfg.get("default_weights")["params"], cfg.get("gates")
    plain = S.score_coin(dict(x, holding_above_10k=False), w, params, gates)
    held = S.score_coin(dict(x, holding_above_10k=True), w, params, gates)
    assert held["values"]["momentum"] == min(1.0, plain["values"]["momentum"] + 0.05)
    assert held["values"]["early_structure"] == min(1.0, plain["values"]["early_structure"] + 0.05)
    assert held["total_score"] >= plain["total_score"]
