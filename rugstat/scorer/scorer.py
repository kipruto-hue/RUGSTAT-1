"""Scorer: hard gates -> 7 weighted rules -> decision -> scores + alerts.

Writes only: scores, alerts.
"""
from __future__ import annotations

import asyncio
import logging

from rugstat.common.bands import band_of
from rugstat.common.config import load_config
from rugstat.common.control import Controls
from rugstat.common.ids import uuid7
from rugstat.common.time import now_ms
from rugstat.scorer import gates as G
from rugstat.scorer.rules import (buy_pressure, callouts as callout_rule, early_structure, holder_spread, liquidity,
                                  momentum, narrative, whale_signal)
from rugstat.storage.base import open_storage

log = logging.getLogger("rugstat.scorer")
RULES = ["whale_signal", "buy_pressure", "early_structure", "holder_spread", "narrative_match", "momentum", "liquidity",
         "callout_signal"]


def rule_values(x: dict, params: dict) -> dict:
    # Missing flags mean "the caller measured it" so older unit tests stay stable.
    whale = None if x.get("whale_observed") is False else whale_signal.compute(
        x.get("whale_buys") or [], x.get("market_cap_usd"), params)
    narrative_value = None if x.get("narrative_observed") is False else narrative.compute(x.get("narrative") or [], params)
    callout = None if x.get("callout_observed") is False else callout_rule.compute(x.get("unique_callers"), params)
    if x.get("buy_vol_10m") is None or x.get("sell_vol_10m") is None or x.get("buys_10m") is None:
        pressure = None
    else:
        pressure = buy_pressure.compute(x.get("buy_vol_10m"), x.get("sell_vol_10m"), x.get("buys_10m"),
                                         x.get("sells_10m"), x.get("unique_buyers_10m"), params)
    if x.get("sniper") is None or x.get("bundle") is None:
        structure = None
    else:
        structure = early_structure.compute(x.get("sniper"), x.get("dev_buy_sol"), x.get("bundle"), params)
    if x.get("top_10_pct") is None or x.get("top_1_pct") is None:
        holders = None
    else:
        holders = holder_spread.compute(x.get("top_10_pct"), x.get("top_1_pct"), params)
    return {
        "whale_signal": whale,
        "buy_pressure": pressure,
        "early_structure": structure,
        "holder_spread": holders,
        "narrative_match": narrative_value,
        "momentum": momentum.compute(x.get("holders_now"), x.get("holders_10m_ago"), x.get("price_change_5m_pct"),
                                     params, growth=x.get("holder_growth_proxy")),
        "liquidity": liquidity.compute(x.get("liquidity_usd"), params),
        "callout_signal": callout,
    }


def components_available(values: dict) -> list[str]:
    return [k for k in RULES if values.get(k) is not None]


def total(values: dict, weights: dict) -> float:
    """Renormalize over components that have data. A missing value is not a zero."""
    num = 0.0
    den = 0.0
    for key in RULES:
        value = values.get(key, 0)
        if value is None:
            continue
        weight = float(weights.get(key, 0) or 0)
        num += weight * float(value)
        den += weight
    if den <= 0:
        return 0.0
    return round(num / den * 100, 2)


def decide(passed: bool, score: float, threshold: float, high: float, band_enabled: bool = True) -> str:
    if not passed:
        return "skip"
    if score < threshold:
        return "watch"
    if not band_enabled:
        return "watch"
    return "paper_high" if score >= high else "paper"


def score_coin(x: dict, weights: dict, params: dict, gates_cfg: dict, threshold=70, high=85,
               band_enabled=True) -> dict:
    passed, failed, detail = G.evaluate(x, gates_cfg)
    if passed:
        vals = rule_values(x, params)
        if x.get("holding_above_10k"):
            bonus = float(params.get("above_10k_bonus", 0.05))
            for key in ("momentum", "early_structure"):
                if vals.get(key) is not None:
                    vals[key] = min(1.0, float(vals[key]) + bonus)
        s = total(vals, weights)
        bonus_pts = 0
        clusters = int(x.get("confluence_clusters") or 0)
        if clusters >= 3:
            bonus_pts = 8
        elif clusters >= 2:
            bonus_pts = 5
        s = min(100.0, round(s + bonus_pts, 2))
    else:
        vals = {k: None for k in RULES}
        s = 0.0
        bonus_pts = 0
    from rugstat.ml.infer import apply_mode
    mode = x.get("ml_mode") or "shadow"
    decision = decide(passed, s, threshold, high, band_enabled)
    decision = apply_mode(mode, decision, passed, x.get("ml_prob"), buy_prob=float(x.get("ml_buy_prob") or 0.55))
    return {"gates_passed": passed, "failed_gate": failed, "gate_detail": detail, "values": vals,
            "total_score": s, "decision": decision, "components_available": components_available(vals),
            "confluence_points": bonus_pts}


class Scorer:
    def __init__(self, storage=None, cfg=None):
        self.cfg = cfg or load_config()
        self.st = storage or open_storage("scorer")
        self.ctl = Controls(self.st)
        self.last: dict[str, dict] = {}       # mint -> {ts, total, failed, decision}
        self.last_eval: dict[str, int] = {}
        self.last_alert: dict[str, int] = {}
        self._weights_cache = (None, None, None)
        self.stats = {"evaluated": 0, "written": 0, "alerts": 0, "passed": 0}

    # ------------------------------------------------------------ weights
    def active_version(self) -> str:
        """Newest of: the dashboard's approval (control.weights_active_version) or a grader
        auto-activation (weights_versions.active=true, only when weights_auto_apply is on)."""
        best_ver, best_ts = "w-0001", -1
        row = self.st.get_latest("control", {"key": "weights_active_version"})
        if row:
            import json as _j
            try:
                best_ver, best_ts = _j.loads(row["value"]), row["ts_utc_ms"]
            except (ValueError, TypeError):
                pass
        if self.ctl.get("weights_auto_apply", False):
            for w in self.st.latest_all("weights_versions"):
                if w.get("active") and w["ts_utc_ms"] > best_ts:
                    best_ver, best_ts = w["version"], w["ts_utc_ms"]
        return best_ver

    def weights(self) -> tuple[str, dict, dict]:
        ver = self.active_version()
        if self._weights_cache[0] == ver:
            return self._weights_cache
        dw = self.cfg.get("default_weights", {})
        w, params = dict(dw.get("weights", {})), dict(dw.get("params", {}))
        if ver != dw.get("version", "w-0001"):
            row = self.st.get_latest("weights_versions", {"version": ver})
            if row and isinstance(row.get("weights"), dict):
                w = dict(row["weights"].get("weights", row["weights"]))
                params.update(row["weights"].get("params", {}))
        self._weights_cache = (ver, w, params)
        return self._weights_cache

    # ------------------------------------------------------------ inputs
    def build_inputs(self, coin: dict, now: int, profiles: dict, band_enabled: dict) -> dict | None:
        mint = coin["mint"]
        snaps = self.st.recent("snapshots", now - 20 * 60_000, mint=mint)
        if not snaps:
            return None
        curve = [s for s in snaps if s["source"] in ("curve", "pumpportal")]
        dex = [s for s in snaps if s["source"] == "dexscreener"]
        lc = curve[-1] if curve else None
        ld = dex[-1] if dex else None
        graduated = bool(coin.get("graduated_utc_ms")) or bool(lc and lc.get("curve_complete"))
        x: dict = {"mint": mint, "coin_age_s": int((now - (coin.get("launch_utc_ms") or now)) / 1000),
                   "graduated": graduated}
        x["mint_authority_revoked"] = coin.get("mint_authority_revoked")
        x["freeze_authority_revoked"] = coin.get("freeze_authority_revoked")
        # price / mcap / liquidity
        if graduated and ld:
            x["price_sol"], x["market_cap_usd"], x["liquidity_usd"] = ld.get("price_sol"), ld.get("market_cap_usd"), ld.get("liquidity_usd")
        elif lc:
            x["price_sol"], x["market_cap_usd"], x["liquidity_usd"] = lc.get("price_sol"), lc.get("market_cap_usd"), lc.get("liquidity_usd")
            x["curve_real_sol"] = lc.get("curve_real_sol")
        elif ld:
            x["price_sol"], x["market_cap_usd"], x["liquidity_usd"] = ld.get("price_sol"), ld.get("market_cap_usd"), ld.get("liquidity_usd")
        x["price_change_5m_pct"] = (ld or {}).get("price_change_5m_pct") if ld else (lc or {}).get("price_change_5m_pct")
        # buy pressure over 10 min = latest dex m5 window + the m5 window ~5 min earlier
        if ld:
            prev = next((s for s in reversed(dex) if ld["ts_utc_ms"] - s["ts_utc_ms"] >= 270_000), None)
            b, s_, bv, sv = (ld.get("buy_count_5m") or 0), (ld.get("sell_count_5m") or 0), (ld.get("buy_volume_usd_5m") or 0), (ld.get("sell_volume_usd_5m") or 0)
            if prev:
                b += prev.get("buy_count_5m") or 0
                s_ += prev.get("sell_count_5m") or 0
                bv += prev.get("buy_volume_usd_5m") or 0
                sv += prev.get("sell_volume_usd_5m") or 0
            x.update(buys_10m=b, sells_10m=s_, buy_vol_10m=bv, sell_vol_10m=sv)
            x["unique_buyers_10m"] = b  # proxy: buy tx count (unique buyers need a paid trade stream)
            x["holder_growth_proxy"] = (b - s_) / max(b + s_, 1) if (b + s_) else None
        # rug checks
        rcs = self.st.recent("rug_checks", now - 24 * 3600_000, mint=mint)
        rc_rug = [r for r in rcs if r.get("source") == "rugcheck"]
        rc_rpc = [r for r in rcs if r.get("source") == "rpc"]
        lr = rc_rug[-1] if rc_rug else None
        lp = rc_rpc[-1] if rc_rpc else None
        x["rug_danger"] = lr.get("danger") if lr else None
        x["rug_report_missing"] = lr is None
        x["rpc_holders_ok"] = lp is not None
        src = lr if lr and lr.get("top_10_holder_pct") is not None else lp
        if src:
            x["top_10_pct"], x["top_1_pct"] = src.get("top_10_holder_pct"), src.get("top_1_holder_pct")
        if lr and lr.get("max_cluster_pct") is not None:
            x["max_cluster_pct"] = lr["max_cluster_pct"]
        if lr and lr.get("total_holders"):
            x["holders_now"] = lr["total_holders"]
            old = next((r for r in rc_rug if now - r["ts_utc_ms"] >= 540_000 and r.get("total_holders")), None)
            if old:
                x["holders_10m_ago"] = old["total_holders"]
                x["holder_growth_proxy"] = None
        if lr is None and x.get("rug_danger") is None and lp is not None:
            # authorities cross-check from our own RPC stands in for RugCheck
            if lp.get("mint_authority") or lp.get("freeze_authority"):
                x["rug_danger"] = True
        # events: dev dump + early structure
        evs = self.st.recent("coin_events", now - 26 * 3600_000, mint=mint)
        dev = [e for e in evs if e["kind"] == "dev_balance" and (e.get("detail") or {}).get("age_s", 9999) <= 600]
        init_tokens = coin.get("creator_first_buy_tokens") or 0
        if not init_tokens:
            x["dev_sold_pct_10m"] = 0.0
        elif dev:
            x["dev_sold_pct_10m"] = max(e.get("pct_of_holding") or 0 for e in dev)
        es = [e for e in evs if e["kind"] == "early_structure"]
        if es:
            det = es[-1].get("detail") or {}
            x["sniper"], x["bundle"] = det.get("sniper"), det.get("bundle")
            if x.get("max_cluster_pct") is None and lp is not None and det.get("bundle") is not None:
                # no RugCheck insider data: own clustering proxy = max(same-slot bundle share, top-1 wallet)
                x["max_cluster_pct"] = max(det["bundle"] * 100, lp.get("top_1_holder_pct") or 0)
        if x.get("max_cluster_pct") is None and lp is not None and es == [] and x["coin_age_s"] > 0:
            pass  # stays None -> cluster gate fails closed until early scan / RugCheck arrive
        x["dev_buy_sol"] = coin.get("creator_first_buy_sol") or 0.0
        # whales
        wts = self.st.recent("whale_trades", now - 20 * 60_000, mint=mint)
        window_s = int(self.cfg.get("scorer.callout_window_s", 1800))
        callouts = self.st.recent("callout_events", now - window_s * 1000, mint=mint)
        callers = set()
        for c in callouts:
            callers.add(c.get("poster_wallet") or c.get("poster_user_id") or c.get("author") or c.get("source_id"))
        x["callout_count"] = len(callouts)
        x["unique_callers"] = len([c for c in callers if c])
        buys = []
        for w in {t["wallet"] for t in wts if t["side"] == "buy"}:
            mine = [t for t in wts if t["wallet"] == w]
            first_buy = next(t for t in mine if t["side"] == "buy")
            bought = sum(t.get("token_amount") or 0 for t in mine if t["side"] == "buy")
            sold = sum(t.get("token_amount") or 0 for t in mine if t["side"] == "sell")
            bt = first_buy.get("block_utc_ms") or first_buy["ts_utc_ms"]
            is_co = any(c.get("poster_wallet") == w and abs((c.get("posted_utc_ms") or 0) - bt) <= 600_000
                        for c in callouts)
            prof = profiles.get(w) or {}
            buys.append({"wallet": w, "category": prof.get("category", "other"), "is_callout": is_co,
                         "age_s": (now - bt) / 1000, "mcap_at_buy": first_buy.get("mcap_at_trade_usd"),
                         "held_frac": 1 - sold / bought if bought else 0})
        x["whale_buys"] = buys
        tracked = [r for r in self.st.latest_all("tracked_wallets") if r.get("wallet")]
        backfilled = [r for r in tracked if r.get("backfilled")]
        coverage = (len(backfilled) / len(tracked)) if tracked else 0.0
        x["whale_observed"] = bool(wts) or coverage >= float(self.cfg.get("matching.whale_coverage_min", 0.5))
        x["tracked_traders"] = len({b["wallet"] for b in buys})
        x["quality_traders"] = len([b for b in buys if b.get("category") in ("large_whale", "medium_ultra_sniper")])
        # narrative and callouts count only when this coin actually has that data
        nm = self.st.recent("narrative_matches", now - 3 * 3600_000, mint=mint)
        x["narrative"] = [{"source": n.get("source"), "time_delta_s": n.get("time_delta_s"), "keyword": n.get("keyword")}
                          for n in nm]
        x["narrative_observed"] = bool(nm)
        x["callout_observed"] = bool(callouts)
        mcap = x.get("market_cap_usd")
        crossed = coin.get("crossed_10k_utc_ms")
        x["crossed_10k_utc_ms"] = crossed
        x["holding_above_10k"] = bool(crossed) and mcap is not None and float(mcap) >= 10000
        x["stage"] = coin.get("stage")
        x["mcap_band"] = band_of(mcap)
        x["band_enabled"] = band_enabled.get(x["mcap_band"], True)
        return x

    # ------------------------------------------------------------ main pass
    def due(self, coin: dict, now: int) -> bool:
        tier = coin.get("eval_tier") or 0
        age = (now - (coin.get("launch_utc_ms") or now)) / 1000
        if tier < 1 and age > self.cfg.get("scorer.max_age_s", 7200):
            return False
        if age > 86400:
            return False
        iv = 1000 * (self.cfg.get("scorer.tier1_rescore_s", 30) if tier >= 1 else self.cfg.get("scorer.tier0_rescore_s", 60))
        return now - self.last_eval.get(coin["mint"], 0) >= iv

    def run_once(self, now: int | None = None) -> int:
        now = now or now_ms()
        ctl = self.ctl.all()
        ver, weights, params = self.weights()
        gates_cfg = self.cfg.get("gates", {})
        live_threshold = float(ctl.get("alert_threshold", 70))
        threshold = float(ctl.get("paper_buy_threshold", self.cfg.get("paper.buy_threshold", 60)))
        high = float(ctl.get("high_conviction", 85))
        profiles = {}
        for p in self.st.latest_all("whale_profiles"):
            if p["wallet"] not in profiles or p["as_of_date"] > profiles[p["wallet"]]["as_of_date"]:
                profiles[p["wallet"]] = p
        band_enabled = {}
        for b in self.st.latest_all("band_stats"):
            band_enabled[b["mcap_band"]] = bool(b.get("enabled", True))
        written = 0
        for coin in self.st.latest_all("coins", since_utc_ms=None):
            if not self.due(coin, now):
                continue
            self.last_eval[coin["mint"]] = now
            x = self.build_inputs(coin, now, profiles, band_enabled)
            if x is None:
                continue
            self.stats["evaluated"] += 1
            x["ml_mode"] = self.cfg.get("ml.mode", "shadow")
            x["ml_buy_prob"] = self.cfg.get("ml.buy_prob", 0.55)
            x["live_threshold"] = live_threshold
            res = score_coin(x, weights, params, gates_cfg, threshold, high, x["band_enabled"])
            if self.should_write(coin["mint"], res, now):
                self.write(coin, x, res, ver, now)
                written += 1
        return written

    def should_write(self, mint: str, res: dict, now: int) -> bool:
        prev = self.last.get(mint)
        if prev is None:
            return True
        if prev["failed"] != res["failed_gate"] or prev["decision"] != res["decision"]:
            return True
        if res["gates_passed"] and (abs(prev["total"] - res["total_score"]) >= 2 or now - prev["ts"] >= 300_000):
            return True
        return False

    def write(self, coin: dict, x: dict, res: dict, ver: str, now: int) -> None:
        mint = coin["mint"]
        sid = uuid7()
        inputs = {k: v for k, v in x.items() if k not in ("whale_buys",)}
        inputs["whale_buys"] = x.get("whale_buys")
        decision = res["decision"]
        cooldown = False
        if decision in ("paper", "paper_high"):
            if now - self.last_alert.get(mint, 0) < 1000 * self.cfg.get("scorer.cooldown_s", 3600):
                cooldown = True
        if res["gates_passed"] and not x["band_enabled"] and res["total_score"] >= float(self.ctl.get("alert_threshold", 70)):
            inputs["band_filter"] = f"band {x['mcap_band']} disabled by band_stats"
        inputs["cooldown"] = cooldown
        v = res["values"]
        inputs["components_available"] = res.get("components_available")
        inputs["rule_values"] = dict(v)
        inputs["confluence_clusters"] = x.get("confluence_clusters") or 0
        inputs["live_threshold"] = x.get("live_threshold", 70)
        inputs["paper_buy_threshold"] = float(self.ctl.get("paper_buy_threshold", self.cfg.get("paper.buy_threshold", 60)))
        row = {"id": sid, "mint": mint, "eval_tier": coin.get("eval_tier") or 0, "gates_passed": res["gates_passed"],
               "failed_gate": res["failed_gate"], "gate_detail": res["gate_detail"],
               "whale_signal": v["whale_signal"], "buy_pressure": v["buy_pressure"],
               "early_structure": v["early_structure"], "holder_spread": v["holder_spread"],
               "narrative_match": v["narrative_match"], "momentum": v["momentum"], "liquidity": v["liquidity"],
               "callout_signal": v.get("callout_signal"),
               "total_score": res["total_score"], "weights_version": ver, "decision": decision,
               "mcap_at_score_usd": x.get("market_cap_usd"), "mcap_band": x.get("mcap_band"),
               "coin_age_s": x.get("coin_age_s"), "price_sol": x.get("price_sol"), "inputs": inputs}
        self.st.append("scores", row)
        self.stats["written"] += 1
        if res["gates_passed"]:
            self.stats["passed"] += 1
        self.last[mint] = {"ts": now, "total": res["total_score"], "failed": res["failed_gate"], "decision": decision}
        if decision in ("paper", "paper_high") and not cooldown:
            self.last_alert[mint] = now
            alert = {"schema": "alert.v1", "alert_id": None, "mint": mint, "score": res["total_score"],
                     "tier": "high" if decision == "paper_high" else "normal", "weights_version": ver,
                     "rule_values": v, "gates": {"all_passed": True, "detail": res["gate_detail"]},
                     "market": {"price_sol": x.get("price_sol"), "market_cap_usd": x.get("market_cap_usd"),
                                "liquidity_usd": x.get("liquidity_usd"), "mcap_band": x.get("mcap_band"),
                                "graduated": x.get("graduated"), "curve_real_sol": x.get("curve_real_sol")},
                     "trigger_wallets": [b["wallet"] for b in x.get("whale_buys") or []],
                     "created_utc_ms": now}
            aid = uuid7()
            alert["alert_id"] = aid
            self.st.publish("alerts", {"alert_id": aid, "score_id": sid, "mint": mint, "tier": alert["tier"],
                                       "payload": alert})
            self.stats["alerts"] += 1
            log.info("ALERT %s score=%.1f %s", mint, res["total_score"], alert["tier"])

    def restore(self) -> None:
        now = now_ms()
        for a in self.st.recent("alerts", now - 3600_000):
            self.last_alert[a["mint"]] = max(self.last_alert.get(a["mint"], 0), a["ts_utc_ms"])

    async def run(self):
        self.restore()
        import json
        while True:
            try:
                n = self.run_once()
                if n:
                    log.debug("wrote %d scores", n)
                p = self.cfg.data_dir / "status"
                p.mkdir(parents=True, exist_ok=True)
                (p / "scorer.json").write_text(json.dumps({"ts": now_ms(), **self.stats}), encoding="utf-8")
            except Exception as e:
                log.exception("scorer pass failed: %s", e)
            await asyncio.sleep(5)


def main():
    from rugstat.common.logs import setup

    setup("scorer")
    asyncio.run(Scorer().run())
