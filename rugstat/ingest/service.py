"""Ingest service: manual callouts, narrative notes, keyword matching, optional pump.fun API.
Writes only: callout_events, narrative_matches, narrative_notes, budget_usage."""
from __future__ import annotations

import asyncio
import json
import logging

import yaml

from rugstat.common.budget import Budget
from rugstat.common.config import ROOT, load_config
from rugstat.common.http import Http
from rugstat.common.ids import uuid7
from rugstat.common.time import now_ms
from rugstat.ingest import manual, narrative
from rugstat.ingest.pumpfun_api import PumpfunApi
from rugstat.storage.base import open_storage

log = logging.getLogger("rugstat.ingest")


class Ingest:
    def __init__(self, storage=None, cfg=None):
        self.cfg = cfg or load_config()
        self.st = storage or open_storage("ingest")
        self.budget = Budget(self.cfg.get("budget", {}), self.st)
        self.http = Http(self.budget)
        self.api = PumpfunApi(self.cfg, self.http)
        self.matched: set[tuple] = set()
        self.seen_callouts: set[str] = set()
        self.seen_notes: set[str] = set()

    def run_once(self, now: int | None = None) -> dict:
        now = now or now_ms()
        tracked = {r["wallet"] for r in self.st.latest_all("tracked_wallets") if r.get("active")}
        coins = self.st.latest_all("coins")
        by_ticker = {}
        for c in sorted(coins, key=lambda c: c.get("launch_utc_ms") or 0):
            if c.get("ticker"):
                by_ticker[c["ticker"].upper()] = c["mint"]
        known = {(r["source"], r["source_id"]) for r in self.st.latest_all("callout_events")}
        n_call = 0
        for co in manual.read_callouts(ROOT / "config" / "manual_inputs" / "callouts.csv", tracked, by_ticker):
            if (co["source"], co["source_id"]) in known:
                continue
            self.link_trade(co)
            self.st.upsert("callout_events", co)
            n_call += 1
        notes_known = {r["id"] for r in self.st.latest_all("narrative_notes")}
        for n in manual.read_notes(ROOT / "config" / "manual_inputs" / "narrative_notes.csv"):
            if n["id"] not in notes_known:
                self.st.append("narrative_notes", n)
        notes = self.st.latest_all("narrative_notes")
        kw = yaml.safe_load((ROOT / "config" / "keywords.yaml").read_text(encoding="utf-8")).get("lists", {}) \
            if (ROOT / "config" / "keywords.yaml").exists() else {}
        trending = self.st.recent("trending", now - 2 * 3600_000)
        n_match = 0
        for c in coins:
            if now - (c.get("launch_utc_ms") or 0) > 2 * 3600_000:
                continue
            for m in narrative.match_coin(c, notes, kw, trending):
                key = (m["mint"], m["keyword"], m["source"])
                if key in self.matched:
                    continue
                self.matched.add(key)
                self.st.append("narrative_matches", dict(m, id=uuid7()))
                n_match += 1
        return {"callouts": n_call, "matches": n_match}

    def link_trade(self, co: dict) -> None:
        if not co.get("poster_wallet") or not co.get("mint"):
            return
        t0 = co["posted_utc_ms"]
        trades = [t for t in self.st.recent("whale_trades", t0 - 3600_000, mint=co["mint"])
                  if t["wallet"] == co["poster_wallet"]]
        best = min(trades, key=lambda t: abs((t.get("block_utc_ms") or 0) - t0), default=None)
        if best and abs((best.get("block_utc_ms") or 0) - t0) <= 600_000:
            co["matched_trade_id"] = best["id"]
            co["trade_delta_s"] = int(((best.get("block_utc_ms") or 0) - t0) / 1000)

    async def api_once(self) -> int:
        if not self.api.enabled:
            return 0
        tracked = {r["wallet"] for r in self.st.latest_all("tracked_wallets") if r.get("active")}
        n = 0
        for co in await self.api.callouts(now_ms() - 3600_000):
            co["id"] = uuid7()
            co["is_tracked"] = co.get("poster_wallet") in tracked
            self.link_trade(co)
            self.st.upsert("callout_events", co)
            n += 1
        return n

    async def run(self):
        while True:
            try:
                out = self.run_once()
                out["api"] = await self.api_once()
                p = self.cfg.data_dir / "status"
                p.mkdir(parents=True, exist_ok=True)
                (p / "ingest.json").write_text(json.dumps({"ts": now_ms(), **out}), encoding="utf-8")
            except Exception as e:
                log.exception("ingest pass failed: %s", e)
            await asyncio.sleep(30)


def main():
    from rugstat.common.logs import setup

    setup("ingest")
    asyncio.run(Ingest().run())
