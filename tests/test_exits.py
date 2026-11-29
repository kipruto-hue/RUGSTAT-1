from rugstat.common.config import load_config
from rugstat.exits import rules as R

EX = load_config().get("exits")
RUG = EX["rug"]


def pos(**kw):
    p = {"entry_spot": 1.0, "entry_ms": 0, "tp_done": False, "peak_price": 1.0, "window_s": 1200}
    p.update(kw)
    return p


def mk(price, now=1000, **kw):
    m = {"now": now, "price": price, "prices_30s": [], "buy_ratio": None, "rug": None}
    m.update(kw)
    return m


def test_every_exit_reason_reachable():
    assert R.evaluate(pos(), mk(0.65), EX) == ("stop_loss", 1.0)
    assert R.evaluate(pos(), mk(2.0), EX) == ("take_profit", 0.5)
    assert R.evaluate(pos(tp_done=True, peak_price=2.5), mk(1.8), EX) == ("trailing_stop", 1.0)
    assert R.evaluate(pos(peak_price=1.7), mk(1.27), EX) == ("trailing_stop", 1.0)
    assert R.evaluate(pos(trigger_wallet_sold_frac=0.5), mk(1.1), EX) == ("whale_exit", 1.0)
    fade = [1.3, 1.3, 1.3, 1.3, 1.2, 1.15, 1.1]
    assert R.evaluate(pos(peak_price=1.3), mk(1.1, prices_30s=fade, buy_ratio=0.4), EX)[0] == "momentum_fade"
    assert R.evaluate(pos(peak_price=1.4), mk(1.11), EX) == ("momentum_fade", 1.0)   # 20 % give-back after +40 %
    assert R.evaluate(pos(), mk(1.05, now=1_200_000), EX) == ("time_window", 1.0)
    assert R.evaluate(pos(), mk(1.05, rug="dev_sell"), EX) == ("rug_dev_sell", 1.0)
    assert R.evaluate(pos(), mk(1.05), EX) is None


def test_exit_window_formula():
    assert R.exit_window_s(600, 1000, 30, 30, EX) == 600
    assert R.exit_window_s(5000, 1000, 30, 30, EX) == 800
    assert R.exit_window_s(10, 10, 30, 30, EX) == 120
    assert R.exit_window_s(9000, 9000, 30, 30, EX) == 3600
    assert R.exit_window_s(600, 1000, 29, 30, EX) == 1200


def test_rug_detector_each_trigger():
    base = {"now": 100_000}
    assert R.rug_detect(dict(base, dev_sells=[(99_000, 20)]), RUG) == "dev_sell"
    assert R.rug_detect(dict(base, dev_sells=[(50_000, 15), (90_000, 15)]), RUG) == "dev_sell_5m"
    assert R.rug_detect(dict(base, holder_drop_pct=30), RUG) == "holder_dump"
    assert R.rug_detect(dict(base, liq_series=[(50_000, 80), (99_000, 59)]), RUG) == "liquidity_drop"
    assert R.rug_detect(dict(base, sells_2m=9, buys_2m=3, sell_vol_usd_2m=30, notional_usd=10), RUG) == "sell_flood"
    assert R.rug_detect(dict(base, danger_new=True), RUG) == "rugcheck_danger"
    assert R.rug_detect(dict(base, authority_change=True), RUG) == "authority_change"
    assert R.rug_detect(dict(base, dev_sells=[(99_000, 10)], liq_series=[(50_000, 80), (99_000, 70)]), RUG) is None
