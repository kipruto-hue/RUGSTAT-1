import random

import pytest

from rugstat.common.time import now_ms
from rugstat.grader import fit_weights, labels, stats
from rugstat.grader.grader import Grader
from rugstat.scorer.scorer import RULES

H = 3600_000


def test_label_2x_before_stop():
    t0 = 0
    s = [(10 * 60_000, 1.5), (40 * 60_000, 2.1), (50 * 60_000, 0.5)]
    r = labels.compute_label(1.0, s, t0, 25 * H)
    assert r["label"] == 1 and r["ret_30m"] == pytest.approx(1.1) and r["peak_1h"] == pytest.approx(1.1) and r["complete"]
    s2 = [(5 * 60_000, 0.6), (20 * 60_000, 3.0)]
    assert labels.compute_label(1.0, s2, t0, 25 * H)["label"] == 0
    r3 = labels.compute_label(1.0, [(10 * 60_000, 1.1)], t0, 40 * 60_000)
    assert r3["label"] is None and r3["ret_1h"] is None and not r3["complete"]


def test_gate_status_hand_fixture():
    week = 7 * 86_400_000
    base = 1764000000000
    trades = []
    for w in range(3):
        for i in range(70):
            trades.append({"pnl_sol_after_fees": -0.01 if i % 3 == 1 else 0.02, "exit_utc_ms": base + w * week + i * 60_000})
    g = stats.gate_status_row(trades, {"min_trades_live": 200, "max_worst_streak": 8, "min_stable_weeks": 3})
    assert g["paper_trades_n"] == 210 and g["worst_streak"] == 1 and g["weeks_stable"] == 3 and g["all_passed"]
    assert g["net_pnl_sol"] == pytest.approx(sum(t["pnl_sol_after_fees"] for t in trades))
    bad = trades[:-8] + [{"pnl_sol_after_fees": -0.01, "exit_utc_ms": base + 3 * week + i} for i in range(8)]
    g2 = stats.gate_status_row(bad, {"min_trades_live": 200, "max_worst_streak": 8, "min_stable_weeks": 3})
    assert g2["worst_streak"] >= 8 and not g2["all_passed"]


def test_band_stats_disable_only_after_min_n():
    closed = [{"mcap_band": "<30k", "pnl_sol_after_fees": -0.01, "pnl_pct_after_fees": -10} for _ in range(30)]
    rows = {r["mcap_band"]: r for r in stats.band_rows(closed, "2026-11-29", 30)}
    assert rows["<30k"]["enabled"] is False and rows["30k-100k"]["enabled"] is True


def test_fit_weights_time_split_recovers_signal():
    rng = random.Random(0)
    scores, labs = [], {}
    for i in range(600):
        x = {k: rng.random() for k in RULES}
        p = 0.1 + 0.8 * x["whale_signal"] * x["holder_spread"]
        lab = 1 if rng.random() < p else 0
        sid = f"s{i}"
        scores.append({"id": sid, "gates_passed": True, "ts_utc_ms": i, **x})
        labs[sid] = {"label": lab, "ret_1h": 0.5 if lab else -0.3}
    rows = fit_weights.dataset(scores, labs)
    assert [r[0] for r in rows] == sorted(r[0] for r in rows)
    res = fit_weights.fit(rows, {"whale_signal": 30, "buy_pressure": 20, "early_structure": 15, "holder_spread": 15,
                                 "narrative_match": 10, "momentum": 5, "liquidity": 5}, threshold=40, min_rows=500)
    assert res["ok"] and sum(res["weights"].values()) == pytest.approx(100, abs=0.1)
    w = res["weights"]
    assert w["whale_signal"] > 25 and w["holder_spread"] > 25
    assert res["metrics"]["n_train"] == 480 and res["metrics"]["n_test"] == 120
    assert "whale_signal" in res["metrics"]["tree"]
    assert fit_weights.fit(rows[:10], {}, min_rows=2000)["ok"] is False


def test_grader_writes_new_version_not_activated(make_csv):
    sc = make_csv("scorer")
    g = Grader(storage=make_csv("grader"))
    rng = random.Random(1)
    now = now_ms()
    from rugstat.common.ids import uuid7
    for i in range(300):
        x = {k: rng.random() for k in RULES}
        sid = uuid7()
        sc.append("scores", {"id": sid, "mint": f"M{i}", "gates_passed": True, "total_score": 50, "decision": "watch",
                             "ts_utc_ms": now - 3 * H + i, **x})
        lab = 1 if rng.random() < x["whale_signal"] else 0
        g.st.upsert("score_labels", {"score_id": sid, "label": lab, "ret_1h": 0.5 if lab else -0.3, "complete": True})
    res = g.fit(now, min_rows=200)
    assert res["ok"] and res["version"] == "w-0002" and res["auto_applied"] is False
    row = g.st.get_latest("weights_versions", {"version": "w-0002"})
    assert row["active"] is False and "replay_new" in row["metrics"]
    out = g.run_once(now, fit=False)
    assert out["gate_status"]["all_passed"] is False
    assert g.st.latest_all("hold_time_stats")
