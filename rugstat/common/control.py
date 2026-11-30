"""Settings + controls persisted in the `control` table (written only by the dashboard / CLI).

Every service reads settings through here, so a change on the dashboard takes
effect within a few seconds without restarts.
"""
from __future__ import annotations

import json
import time

from rugstat.common.config import load_config


def defaults() -> dict:
    cfg = load_config()
    return {
        "paused": False,
        "kill_reason": "",
        "paper_size_sol": cfg.get("paper.position_size_sol", 0.14),
        "paper_bankroll_sol": cfg.get("paper.bankroll_sol", 1.4),
        "paper_starting_balance_usd": cfg.get("paper.starting_balance_usd", 1000),
        "paper_min_entry_mcap_usd": cfg.get("paper.min_entry_mcap_usd", 10000),
        "paper_buy_threshold": cfg.get("paper.buy_threshold", 60),
        "daily_loss_limit_enabled": bool(cfg.get("paper.daily_loss_limit_enabled", False)),
        "sizing_mode": cfg.get("paper.sizing_mode", "conviction"),
        "auto_pct_of_equity": cfg.get("paper.auto_pct_of_equity", 0.05),
        "auto_max_sol": cfg.get("paper.auto_max_sol", 0.5),
        "paper_max_total_exposure_pct": cfg.get("paper.max_total_exposure_pct", 50),
        "paper_max_single_trade_pct": cfg.get("paper.max_single_trade_pct", 15),
        "paper_max_liquidity_pct": cfg.get("paper.max_liquidity_pct", 2),
        "max_open_positions": cfg.get("paper.max_open_positions", 5),
        "daily_loss_limit_pct": cfg.get("paper.daily_loss_limit_pct", 20),
        "max_consecutive_losses": cfg.get("paper.max_consecutive_losses", 5),
        "alert_threshold": cfg.get("scorer.alert_threshold", 70),
        "high_conviction": cfg.get("scorer.high_conviction", 85),
        "engine_run_id": "run-0001",
        "kill_reset_utc_ms": 0,
        "live_enabled": False,
        "live_confirmed_utc_ms": 0,
        "live_size_sol": 0,  # default 0 = locked
        "live_max_size_sol": cfg.get("live.max_size_sol", 0.25),
        "weights_active_version": "w-0001",
        "weights_auto_apply": cfg.get("grader.weights_auto_apply", False),
    }


SETTINGS_TYPES = {k: type(v) for k, v in {
    "paused": False, "paper_size_sol": 0.0, "paper_bankroll_sol": 0.0, "paper_starting_balance_usd": 0.0,
    "paper_min_entry_mcap_usd": 0.0, "paper_buy_threshold": 0.0, "daily_loss_limit_enabled": False,
    "sizing_mode": "", "auto_pct_of_equity": 0.0,
    "paper_max_total_exposure_pct": 0.0, "paper_max_single_trade_pct": 0.0, "paper_max_liquidity_pct": 0.0,
    "auto_max_sol": 0.0, "max_open_positions": 0, "daily_loss_limit_pct": 0.0, "max_consecutive_losses": 0,
    "alert_threshold": 0.0, "high_conviction": 0.0, 
    "weights_auto_apply": False, "live_enabled": False, "live_size_sol": 0.0, "live_max_size_sol": 0.0,
}.items()}


def _decode(v):
    if v is None:
        return None
    try:
        return json.loads(v)
    except (ValueError, TypeError):
        return v


class Controls:
    def __init__(self, storage, ttl_s: float = 2.0):
        self.storage = storage
        self.ttl_s = ttl_s
        self._cache: dict = {}
        self._t = 0.0

    def all(self) -> dict:
        if time.monotonic() - self._t < self.ttl_s and self._cache:
            return self._cache
        out = defaults()
        for r in self.storage.latest_all("control"):
            out[r["key"]] = _decode(r["value"])
        self._cache, self._t = out, time.monotonic()
        return out

    def get(self, key: str, default=None):
        return self.all().get(key, default)

    def set(self, key: str, value, set_by: str = "ui") -> None:
        self.storage.upsert("control", {"key": key, "value": json.dumps(value), "set_by": set_by})
        self._t = 0.0


def coerce_setting(key: str, raw: str):
    t = SETTINGS_TYPES.get(key, str)
    if t is bool:
        return str(raw).lower() in ("1", "true", "on", "yes")
    if t is int:
        return int(float(raw))
    if t is float:
        return float(raw)
    return str(raw)
