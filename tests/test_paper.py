import random

import pytest

from rugstat.common.config import load_config
from rugstat.common.control import Controls
from rugstat.common.ids import uuid7
from rugstat.common.time import now_ms
from rugstat.paper import fees as F
from rugstat.paper import killswitch
from rugstat.paper.engine import PaperEngine
from tests.helpers import seed_coin

FEES = load_config().get("fees")


def test_fee_percentages_match_docs():
    assert F.pct_fee(FEES, False, None) == pytest.approx(0.0175)       # 1.25 % curve + 0.5 % PumpPortal
    assert F.fixed_fee(FEES) == pytest.approx(0.000005 + 0.0005)
    assert F.round_trip_cost_pct(FEES) == pytest.approx(3.5)
    assert F.pct_fee(FEES, True, 3e6) == pytest.approx(0.0145)         # graduated top tier 0.95 + 0.5


def test_curve_buy_slippage_constant_product():
    f = F.buy(1.0, 0, FEES, v_sol=30, v_tokens=1.073e9)
    sol_in = 1.0 * (1 - 0.0175)
    expected_tokens = 1.073e9 - 30 * 1.073e9 / (30 + sol_in)
    assert f.tokens == pytest.approx(expected_tokens)
    assert f.slippage_pct == pytest.approx((sol_in / expected_tokens) / (30 / 1.073e9) * 100 - 100)
    assert f.fees_sol == pytest.approx(0.0175 + F.fixed_fee(FEES))


def test_round_trip_loses_fees():
    b = F.buy(0.14, 0, FEES, v_sol=40, v_tokens=8e8)
    s = F.sell(b.tokens, 0, FEES, v_sol=40 + 0.14 * (1 - 0.0175), v_tokens=8e8 - b.tokens)
    assert s.sol < 0.14 and (0.14 - s.sol) / 0.14 > 0.035


def closed(pnls, base=1_000_000):
    return [{"engine_run_id": "run-0001", "status": "closed", "side": "long", "pnl_sol_after_fees": p,
             "exit_utc_ms": now_ms() - 1000 * (len(pnls) - i)} for i, p in enumerate(pnls)]


def test_killswitch():
    ctl = {"engine_run_id": "run-0001", "paper_bankroll_sol": 1.4, "daily_loss_limit_pct": 20,
           "daily_loss_limit_enabled": True, "max_consecutive_losses": 5}
    assert killswitch.check(ctl, closed([-0.01] * 4))[0] is False
    assert killswitch.check(ctl, closed([-0.01] * 5))[0] is False
    assert killswitch.check(ctl, closed([-0.01] * 4 + [0.02] + [-0.01]))[0] is False
    k, why = killswitch.check(ctl, closed([-0.15, 0.01, -0.15]))
    assert k and "daily_loss_limit" in why                 # -0.29 <= -0.28
    assert killswitch.check(dict(ctl, paused=True), [])[0] is True
    assert killswitch.check(dict(ctl, kill_reset_utc_ms=now_ms()), closed([-0.01] * 6))[0] is False
    assert killswitch.check(dict(ctl, daily_loss_limit_enabled=False), closed([-0.15, 0.01, -0.15]))[0] is False


def engine(make_csv, rate=0.0, mode="manual"):
    e = PaperEngine(storage=make_csv("paper"), rng=random.Random(1))
    e.fees = dict(e.fees, failed_fill_rate=rate)
    Controls(make_csv("ui")).set("sizing_mode", mode)
    e.ctl._t = 0
    return e


def alert(mint="MINTpump1", ts=None):
    return {"alert_id": uuid7(), "mint": mint, "ts_utc_ms": ts or now_ms(),
            "payload": {"score": 80, "rule_values": {}, "market": {"mcap_band": "30k-100k"},
                        "created_utc_ms": (ts or now_ms()) - 10_000, "trigger_wallets": []}}


def test_entry_exit_and_partial(make_csv):
    col = make_csv("collector")
    seed_coin(col)
    e = engine(make_csv)
    t = e.on_alert(alert())
    assert t["status"] == "open" and t["size_sol"] == 0.14 and t["entry_fees_sol"] > 0
    assert e.on_alert(alert()) is None            # already holding this mint
    t2 = e.close(t, "take_profit", 0.5)
    assert t2["status"] == "open" and t2["remaining_frac"] == pytest.approx(0.5)
    t3 = e.close(t2, "trailing_stop", 1.0)
    assert t3["status"] == "closed" and t3["exit_reason"] == "trailing_stop" and t3["pnl_sol_after_fees"] < 0


def test_failed_fill_and_auto_size(make_csv):
    col = make_csv("collector")
    seed_coin(col)
    e = engine(make_csv, rate=1.0)
    assert e.on_alert(alert())["status"] == "failed_fill"
    Controls(make_csv("ui")).set("sizing_mode", "auto")
    e.ctl._t = 0
    assert e.size() == pytest.approx(min(0.5, 1.4 * 0.05))


def test_kill_switch_blocks_entries_and_closes(make_csv):
    col = make_csv("collector")
    seed_coin(col)
    e = engine(make_csv)
    t = e.on_alert(alert())
    Controls(make_csv("ui")).set("paused", True)
    e.ctl._t = 0
    e.check_kill()
    assert e.killed
    assert e.st.get_latest("paper_trades", {"id": t["id"]})["exit_reason"] == "kill_switch"
    assert e.on_alert(alert("OTHER")) is None


def test_short_paper_and_reset(make_csv):
    col = make_csv("collector")
    seed_coin(col)
    e = engine(make_csv)
    s = e.on_exit_signal({"signal_id": uuid7(), "mint": "MINTpump1", "position_kind": "short_paper", "reason": "rug_dev_sell"})
    assert s["side"] == "short_paper"
    e.housekeeping(now_ms() + 601_000)
    assert e.st.get_latest("paper_trades", {"id": s["id"]})["status"] == "closed"
    Controls(make_csv("ui")).set("engine_run_id", "run-0002")
    e.ctl._t = 0
    assert e.open_positions(side=None) == [] and e.equity() == pytest.approx(1.4)
