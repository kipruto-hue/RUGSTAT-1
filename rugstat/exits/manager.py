"""Exit Manager + rug detector. Writes only exit_signals.

* For every open paper position: evaluates exit rules every few seconds.
* For every Tier-1 coin: runs the rug detector; each firing is also emitted as a
  short_paper signal so the detector's precision can be measured (paper-only shorts).
"""
from __future__ import annotations

import asyncio
import logging

from rugstat.common.config import load_config
from rugstat.common.ids import uuid7
from rugstat.common.time import now_ms
from rugstat.exits import rules as R
from rugstat.storage.base import open_storage

log = logging.getLogger("rugstat.exits")


class ExitManager:
    def __init__(self, storage=None, cfg=None):
        self.cfg = cfg or load_config()
        self.st = storage or open_storage("exits")
        self.ex = self.cfg.get("exits", {})
        self.sent: set[tuple] = set()
        self.rug_sent: dict[str, int] = {}
        self.stats = {"signals": 0, "rug_firings": 0}

    def market(self, mint: str, since: int, now: int) -> dict:
        snaps = [s for s in self.st.recent("snapshots", since - 600_000, mint=mint) if s.get("price_sol")]
        price_snaps = [s for s in snaps if s["ts_utc_ms"] >= since - 60_000]
        last = snaps[-1] if snaps else None
        # 30 s series of prices since entry (last value per 30 s bucket)
        buckets: dict[int, float] = {}
        for s in snaps:
            if s["ts_utc_ms"] >= now - 600_000:
                buckets[s["ts_utc_ms"] // 30_000] = s["price_sol"]
        dex = [s for s in snaps if s["source"] == "dexscreener"]
        ld = dex[-1] if dex else None
        br = None
        if ld and ((ld.get("buy_count_5m") or 0) + (ld.get("sell_count_5m") or 0)) > 0:
            br = ld["buy_count_5m"] / (ld["buy_count_5m"] + ld["sell_count_5m"])
        return {"now": now, "price": last["price_sol"] if last else None, "last": last,
                "prices_30s": [buckets[k] for k in sorted(buckets)], "buy_ratio": br, "ld": ld,
                "peak_since": max((s["price_sol"] for s in price_snaps), default=None), "snaps": snaps}

    def rug_inputs(self, mint: str, since: int, now: int, mk: dict, notional_usd: float = 0) -> dict:
        evs = self.st.recent("coin_events", since, mint=mint)
        dev = [(e.get("block_utc_ms") or e["ts_utc_ms"], e.get("pct_of_holding") or 0) for e in evs if e["kind"] == "dev_sell"]
        auth = any(e["kind"] == "authority_change" for e in evs)
        rcs = self.st.recent("rug_checks", now - 3600_000, mint=mint)
        drop = 0.0
        hs = [r for r in rcs if r.get("holders")]
        if len(hs) >= 2:
            new = hs[-1]
            old = next((r for r in reversed(hs[:-1]) if new["ts_utc_ms"] - r["ts_utc_ms"] >= 25_000), None)
            if old and new["ts_utc_ms"] - old["ts_utc_ms"] <= 150_000:
                top = sorted(old["holders"].items(), key=lambda kv: -kv[1])[:10]
                for owner, pct in top:
                    if pct > 0:
                        drop = max(drop, (pct - float(new["holders"].get(owner, 0))) / pct * 100)
        rug = [r for r in rcs if r.get("source") == "rugcheck"]
        danger_new = len(rug) >= 2 and rug[-1].get("danger") and not rug[-2].get("danger")
        liq = [(s["ts_utc_ms"], s.get("curve_real_sol") or s.get("liquidity_usd")) for s in mk["snaps"]
               if s["ts_utc_ms"] >= since - 60_000 and s["source"] in ("curve", "pumpportal")]
        ld = mk.get("ld") or {}
        # m5 counts approximate a 2-minute window (DexScreener's smallest bucket is 5 min)
        return {"now": now, "dev_sells": [d for d in dev if d[0] >= since], "holder_drop_pct": drop, "liq_series": liq,
                "sells_2m": (ld.get("sell_count_5m") or 0) * 0.4, "buys_2m": (ld.get("buy_count_5m") or 0) * 0.4,
                "sell_vol_usd_2m": (ld.get("sell_volume_usd_5m") or 0) * 0.4, "notional_usd": notional_usd,
                "danger_new": bool(danger_new), "authority_change": auth}

    def signal(self, mint: str, kind: str, pos_id, reason: str, payload: dict) -> None:
        self.st.publish("exit_signals", {"signal_id": uuid7(), "mint": mint, "position_kind": kind,
                                         "position_id": pos_id, "reason": reason,
                                         "payload": dict(payload, schema="exit_signal.v1")})
        self.stats["signals"] += 1
        log.info("EXIT %s %s %s", kind, mint, reason)

    def trigger_sold_frac(self, t: dict, since: int) -> float:
        wallets = t.get("trigger_wallets") or []
        best = 0.0
        for w in wallets:
            trades = [x for x in self.st.recent("whale_trades", since - 3600_000, mint=t["mint"]) if x["wallet"] == w]
            bought = sum(x.get("token_amount") or 0 for x in trades if x["side"] == "buy")
            sold = sum(x.get("token_amount") or 0 for x in trades if x["side"] == "sell" and (x.get("block_utc_ms") or 0) >= since)
            if bought:
                best = max(best, sold / bought)
        return best

    def run_once(self, now: int | None = None) -> None:
        now = now or now_ms()
        from rugstat.common.control import Controls
        self.ex = R.load_active(self.cfg, Controls(self.st, ttl_s=0))
        rug_cfg = self.ex.get("rug", {})
        open_long = [dict(t, _kind="paper") for t in self.st.latest_all("paper_trades")
                     if t.get("status") == "open" and t.get("side") == "long"]
        open_long += [dict(t, _kind="live", exit_plan=t.get("exit_plan") or {"entry_spot": t.get("entry_price_sol"),
                                                                          "window_s": self.ex.get("default_window_s", 1200)})
                      for t in self.st.latest_all("live_trades") if t.get("status") == "open"]
        for t in open_long:
            plan = dict(t.get("exit_plan") or {})
            if not plan.get("entry_spot") and t.get("entry_utc_ms"):
                from rugstat.paper.market import first_price_after
                fp = first_price_after(self.st, t["mint"], t["entry_utc_ms"])
                plan["entry_spot"] = fp and fp["price_sol"]
                t["exit_plan"] = plan
            since = t.get("entry_utc_ms") or now
            mk = self.market(t["mint"], since, now)
            sol_usd = (mk.get("last") or {}).get("sol_usd") or 0
            ri = self.rug_inputs(t["mint"], since, now, mk, notional_usd=(t.get("size_sol") or 0) * sol_usd)
            mk["rug"] = R.rug_detect(ri, rug_cfg)
            peak = max([p for p in mk["prices_30s"] if p] + [plan.get("entry_spot") or 0])
            entry_peak = max((s["price_sol"] for s in mk["snaps"] if s["ts_utc_ms"] >= since), default=peak)
            sold = self.trigger_sold_frac(t, since)
            pos = {"entry_spot": plan.get("entry_spot") or t.get("entry_price_sol"), "entry_ms": since,
                   "tp_done": plan.get("tp_done"), "peak_price": entry_peak,
                   "window_s": plan.get("window_s", self.ex.get("max_hold_s", 86400)),
                   "score": t.get("score_at_entry"),
                   "trigger_wallet_sold_frac": sold,
                   "confluence_sold_frac": sold if (t.get("sizing") or {}).get("confluence_mult", 1) > 1 else 0}
            res = R.evaluate(pos, mk, self.ex)
            if res:
                reason, frac = res
                key = (t["id"], reason, round(t.get("remaining_frac") or 1, 3))
                if key in self.sent:
                    continue
                self.sent.add(key)
                self.signal(t["mint"], t["_kind"], t["id"], reason, {"sell_frac": frac, "price_sol": mk["price"],
                                                                  "urgency": "immediate" if reason.startswith("rug") else "normal"})
        # rug detector over Tier-1 coins -> short_paper signals
        coins = [c for c in self.st.latest_all("coins") if (c.get("eval_tier") or 0) >= 1
                 and now - (c.get("launch_utc_ms") or 0) < 6 * 3600_000]
        for c in coins:
            mint = c["mint"]
            if now - self.rug_sent.get(mint, 0) < 3600_000:
                continue
            mk = self.market(mint, now - 120_000, now)
            if not mk["price"]:
                continue
            ri = self.rug_inputs(mint, now - 300_000, now, mk, notional_usd=0.14 * ((mk.get("last") or {}).get("sol_usd") or 0))
            reason = R.rug_detect(ri, rug_cfg)
            if reason:
                self.rug_sent[mint] = now
                self.stats["rug_firings"] += 1
                self.signal(mint, "short_paper", None, "rug_" + reason,
                            {"price_sol": mk["price"], "mcap_usd": (mk.get("last") or {}).get("market_cap_usd"),
                             "launch_utc_ms": c.get("launch_utc_ms")})

    async def run(self):
        import json
        while True:
            try:
                self.run_once()
                p = self.cfg.data_dir / "status"
                p.mkdir(parents=True, exist_ok=True)
                (p / "exits.json").write_text(json.dumps({"ts": now_ms(), **self.stats}), encoding="utf-8")
            except Exception as e:
                log.exception("exit pass failed: %s", e)
            await asyncio.sleep(self.ex.get("check_every_s", 5))


def main():
    from rugstat.common.logs import setup

    setup("exits")
    asyncio.run(ExitManager().run())
