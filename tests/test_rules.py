import pytest

from rugstat.common.config import load_config
from rugstat.scorer import scorer as S
from rugstat.scorer.rules import (buy_pressure, early_structure, holder_spread, liquidity, momentum, narrative,
                                  whale_signal)
from rugstat.scorer.rules.common import clamp, lin

approx = pytest.approx


def test_lin_clamp():
    assert lin(5, 0, 10) == 0.5 and lin(-1, 0, 10) == 0 and lin(11, 0, 10) == 1
    assert clamp(2) == 1 and clamp(-1) == 0


def test_whale_signal():
    assert whale_signal.compute([], 1000) == 0
    b = {"category": "large_whale", "is_callout": False, "age_s": 60, "mcap_at_buy": 1000, "held_frac": 1}
    assert whale_signal.compute([b], 1000) == approx(0.70)
    assert whale_signal.compute([dict(b, is_callout=True)], 1000) == approx(0.85)
    assert whale_signal.compute([dict(b, held_frac=0.4)], 1000) == 0          # sold > 50 %
    assert whale_signal.compute([dict(b, age_s=601)], 1000) == 0              # older than 10 min
    assert whale_signal.compute([dict(b, age_s=600)], 1000) == approx(0.70 * 0.3)
    assert whale_signal.compute([b], 5000) == approx(0)                      # 5x past entry
    assert whale_signal.compute([b], 3000) == approx(0.70 * 0.5)
    two = whale_signal.compute([b, dict(b, category="other")], 1000)
    assert two == approx(1 - (1 - 0.70) * (1 - 0.35))
    assert whale_signal.compute([dict(b, category="excluded")], 1000) == 0
    assert whale_signal.wallet_score("large_whale", True, 0, 1, 1, {"callout_boost": 0.5}) == 0.95  # cap


def test_buy_pressure():
    assert buy_pressure.compute(70, 30, 7, 3, 15) == approx(1.0)
    assert buy_pressure.compute(50, 50, 5, 5, 15) == approx(0.0)
    assert buy_pressure.compute(60, 40, 6, 4, 15) == approx(0.5)
    assert buy_pressure.compute(70, 30, 7, 3, 7.5) == approx(0.5)
    assert buy_pressure.compute(None, 1, 1, 1, 1) == 0


def test_early_structure():
    assert early_structure.compute(0, 1.0, 0) == approx(1.0)
    assert early_structure.compute(0.15, 1.0, 0.25) == approx(0.3)
    assert early_structure.dev_buy_score(0.1) == 0.5
    assert early_structure.dev_buy_score(5.5) == approx(0.5)
    assert early_structure.dev_buy_score(8) == 0
    assert early_structure.compute(None, 1, 0) == 0


def test_holder_spread():
    assert holder_spread.compute(20, 5) == approx(1.0)
    assert holder_spread.compute(40, 15) == approx(0.0)
    assert holder_spread.compute(30, 10) == approx(0.5)


def test_narrative():
    assert narrative.compute([]) == 0
    assert narrative.compute([{"source": "manual_note", "time_delta_s": 600}]) == 1.0
    assert narrative.compute([{"source": "dexscreener_meta", "time_delta_s": 0}]) == 0.5
    assert narrative.compute([{"source": "manual_note", "time_delta_s": 120 * 60}]) == 0
    assert narrative.compute([{"source": "manual_note", "time_delta_s": -67.5 * 60}]) == approx(0.5)


def test_momentum():
    assert momentum.compute(130, 100, 25) == approx(1.0)
    assert momentum.compute(100, 100, 0) == 0
    assert momentum.compute(130, 100, 200) == approx(0.5)   # overextended cap
    assert momentum.compute(None, None, 12.5, growth=0.15) == approx(0.5)


def test_liquidity():
    assert liquidity.compute(10000) == 0 and liquidity.compute(50000) == 1 and liquidity.compute(30000) == approx(0.5)


def test_weights_sum_100_and_score_total():
    w = load_config().get("default_weights")["weights"]
    assert sum(w.values()) == 100
    vals = {k: 1.0 for k in S.RULES}
    assert S.total(vals, w) == 100
    vals["whale_signal"] = 0
    assert S.total(vals, w) == 70


def test_decision_thresholds():
    assert S.decide(False, 99, 70, 85) == "skip"
    assert S.decide(True, 69.99, 70, 85) == "watch"
    assert S.decide(True, 70, 70, 85) == "paper"
    assert S.decide(True, 85, 70, 85) == "paper_high"
    assert S.decide(True, 90, 70, 85, band_enabled=False) == "watch"


def test_failed_gate_always_zero():
    cfg = load_config()
    x = {"mint_authority_revoked": False, "freeze_authority_revoked": True, "liquidity_usd": 1e6}
    r = S.score_coin(x, cfg.get("default_weights")["weights"], {}, cfg.get("gates"))
    assert r["total_score"] == 0 and r["decision"] == "skip" and all(v is None for v in r["values"].values())
