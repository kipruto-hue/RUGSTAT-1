"""Daily profiling + on-chain wallet discovery (P6).

Writes only: whale_profiles, tracked_wallets, discovery_candidates, whale_trades, coin_trades, budget_usage.

1. Seed: config/tracked_wallets.csv -> tracked_wallets.
2. Backfill: 30-day history per tracked/candidate wallet (getSignaturesForAddress + getTransaction).
3. Profiles: FIFO positions -> metrics -> category (Large Whale / Medium Ultra-Sniper / Other / Excluded).
4. Discovery: runners (graduated or 5x their first-10-min price, last 14 days) -> early buyers from our
   own coin_trades (first 10 min or < $30K mcap) -> candidates (>= 3 runners in 14 days) -> backfill ->
   profit on >= 2 runners, not a creator, not creator-funded -> promote if win rate >= 40 %.
5. Demote wallets inactive 14 days or excluded.
"""
from __future__ import annotations

import asyncio
import csv
import logging
from collections import defaultdict

from rugstat.collector import solana as sol
from rugstat.common.budget import Budget, BudgetExceeded
from rugstat.common.config import ROOT, load_config
from rugstat.common.http import Http
from rugstat.common.ids import uuid7
from rugstat.common.time import now_ms
from rugstat.grader.stats import today
from rugstat.profiler.positions import fifo_positions
from rugstat.profiler.profiles import build_profile
from rugstat.storage.base import open_storage

log = logging.getLogger("rugstat.profiler")
DAY = 86_400_000


def find_candidates(runners: dict[str, dict], early: list[dict], creators: set[str], min_runners: int = 3) -> dict:
    """runners: mint -> {launch_ms, creator}; early: coin_trades buys. Returns wallet -> [mints]."""
    hits: dict[str, set] = defaultdict(set)
    for t in early:
        if t.get("side") != "buy" or t["mint"] not in runners:
            continue
        w = t.get("trader")
        if not w or w in creators or w == runners[t["mint"]].get("creator"):
            continue
        r = runners[t["mint"]]
        ts = t.get("block_utc_ms") or t["ts_utc_ms"]
        early_time = r.get("launch_ms") is not None and ts - r["launch_ms"] <= 600_000
        cheap = t.get("mcap_usd") is not None and t["mcap_usd"] < 30_000
        if early_time or cheap or t.get("source") == "rpc_early":
            hits[w].add(t["mint"])
    return {w: sorted(m) for w, m in hits.items() if len(m) >= min_runners}


class Profiler:
    def __init__(self, storage=None, cfg=None):
        self.cfg = cfg or load_config()
        self.st = storage or open_storage("profiler")
        self.budget = Budget(self.cfg.get("budget", {}), self.st)
        self.http = Http(self.budget)
        self.rpc = sol.Rpc(self.http, self.cfg.rpc_url, self.cfg.rpc_provider)
        self.p = self.cfg.get("profiler", {})
        self.sol_usd = None
        self._funders: dict[str, set] = {}

    # ---------------------------------------------------------------- seeds
    def sync_seeds(self) -> int:
        path = ROOT / "config" / "tracked_wallets.csv"
        known = {r["wallet"]: r for r in self.st.latest_all("tracked_wallets")}
        n = 0
        if not path.exists():
            return 0
        with open(path, encoding="utf-8") as f:
            for row in csv.DictReader(line for line in f if line.strip() and not line.startswith("#")):
                w = (row.get("wallet") or "").strip()
                if len(w) < 32:
                    continue
                active = str(row.get("active", "true")).lower() != "false"
                cur = known.get(w)
                if cur and cur.get("label") == row.get("label") and bool(cur.get("active")) == active:
                    continue
                self.st.upsert("tracked_wallets", {**(cur or {}), "wallet": w, "label": row.get("label"),
                                                   "x_handle": row.get("x_handle"), "source": row.get("source") or "manual",
                                                   "active": active, "added_utc_ms": (cur or {}).get("added_utc_ms") or now_ms(),
                                                   "note": row.get("note"), "ts_utc_ms": None, "local_ts": None})
                n += 1
        return n

    # ---------------------------------------------------------------- backfill
    async def backfill(self, wallet: str, days: int = 30, max_sigs: int | None = None) -> list[dict]:
        max_sigs = max_sigs or self.p.get("backfill_max_sigs_per_wallet", 300)
        since = now_ms() - days * DAY
        sigs, before = [], None
        while len(sigs) < max_sigs:
            page = await self.rpc.signatures(wallet, limit=min(1000, max_sigs - len(sigs)), before=before)
            if not page:
                break
            for s in page:
                if (s.get("blockTime") or 0) * 1000 < since:
                    page = []
                    break
                if not s.get("err"):
                    sigs.append(s)
            if not page:
                break
            before = page[-1]["signature"]
        rows, funders = [], set()
        for s in reversed(sigs):
            tx = await self.rpc.transaction(s["signature"])
            if not tx:
                continue
            for t in sol.parse_wallet_trades(tx, wallet):
                rows.append({"id": uuid7(), "signature": s["signature"], "wallet": wallet, "mint": t["mint"],
                             "side": t["side"], "sol_amount": t["sol_amount"], "token_amount": t["token_amount"],
                             "price_sol": t["price_sol"], "block_utc_ms": t["block_utc_ms"], "fees_sol": t["fees_sol"],
                             "mcap_at_trade_usd": t["price_sol"] * 1e9 * self.sol_usd if self.sol_usd else None,
                             "is_callout": False, "source": "rpc_backfill"})
            funders |= sol_funders(tx, wallet)
        if rows:
            self.st.append_many("whale_trades", rows)
        self._funders[wallet] = funders
        return rows

    # ---------------------------------------------------------------- profiles
    def refresh_profiles(self, now: int) -> list[dict]:
        as_of = today()
        tracked = {r["wallet"]: r for r in self.st.latest_all("tracked_wallets") if r.get("active")}
        trades = self.st.latest_all("whale_trades", since_utc_ms=now - 35 * DAY)
        trades = [t for t in trades if (t.get("block_utc_ms") or t["ts_utc_ms"]) >= now - 30 * DAY]
        positions = fifo_positions(trades)
        callouts = self.st.latest_all("callout_events", since_utc_ms=now - 30 * DAY)
        out = []
        for w, meta in tracked.items():
            prof = build_profile(w, positions, trades, callouts, as_of, meta)
            self.st.upsert("whale_profiles", prof)
            out.append(prof)
        # write realized fields back onto the closing sell rows
        by_sig = {(p["wallet"], p["mint"], p.get("sell_signature")): p for p in positions}
        upd = []
        for t in trades:
            p = by_sig.get((t["wallet"], t["mint"], t.get("signature")))
            if p and t["side"] == "sell" and t.get("realized_pnl_sol") is None:
                upd.append({**t, "hold_duration_seconds": p["hold_s"], "realized_pnl_sol": p["pnl_sol"],
                            "position_id": f"{t['wallet'][:8]}-{t['mint'][:8]}-{p['entry_ms']}",
                            "ts_utc_ms": None, "local_ts": None})
        for u in upd:
            self.st.upsert("whale_trades", u)
        return out

    # ---------------------------------------------------------------- discovery
    def runners(self, now: int) -> dict[str, dict]:
        coins = {c["mint"]: c for c in self.st.latest_all("coins")}
        out = {}
        for c in coins.values():
            if c.get("graduated_utc_ms") and c["graduated_utc_ms"] >= now - 14 * DAY:
                out[c["mint"]] = {"launch_ms": c.get("launch_utc_ms"), "creator": c.get("creator"), "why": "graduated"}
        for e in self.st.recent("coin_events", now - 14 * DAY):
            if e["kind"] == "runner_5x" and e["mint"] not in out:
                c = coins.get(e["mint"], {})
                out[e["mint"]] = {"launch_ms": c.get("launch_utc_ms"), "creator": c.get("creator"), "why": "5x"}
        return out

    async def early_buyers(self, mint: str, n_tx: int) -> list[dict]:
        curve = sol.bonding_curve_pda(mint)
        before, oldest = None, []
        for _ in range(4):
            page = await self.rpc.signatures(curve, limit=1000, before=before)
            if not page:
                break
            oldest = page
            before = page[-1]["signature"]
            if len(page) < 1000:
                break
        rows = []
        for s in [s for s in reversed(oldest) if not s.get("err")][:n_tx]:
            tx = await self.rpc.transaction(s["signature"])
            signer = sol.tx_signer(tx) if tx else None
            for t in sol.parse_wallet_trades(tx, signer) if signer else []:
                if t["mint"] == mint:
                    rows.append({"signature": s["signature"], "mint": mint, "trader": signer, "side": t["side"],
                                 "sol_amount": t["sol_amount"], "token_amount": t["token_amount"],
                                 "block_utc_ms": t["block_utc_ms"], "slot": t["slot"], "source": "rpc_early"})
        if rows:
            self.st.append_many("coin_trades", rows)
        return rows

    async def discover(self, now: int) -> dict:
        runners = self.runners(now)
        coin_trades = [t for t in self.st.latest_all("coin_trades") if t["mint"] in runners] \
            if self.st.backend == "postgres" else \
            [t for m in runners for t in self.st.recent("coin_trades", now - 14 * DAY, mint=m)]
        scanned = {t["mint"] for t in coin_trades if t.get("source") == "rpc_early"}
        budget_left = self.p.get("discovery_max_runners_per_day", 20)
        for m in runners:
            if m in scanned or budget_left <= 0:
                continue
            budget_left -= 1
            try:
                coin_trades += await self.early_buyers(m, self.p.get("discovery_early_sigs", 50))
            except BudgetExceeded:
                break
            except Exception as e:
                log.warning("early buyers %s: %s", m, str(e) or repr(e))
        creators = {r.get("creator") for r in runners.values() if r.get("creator")}
        cands = find_candidates(runners, coin_trades, creators)
        tracked = {r["wallet"]: r for r in self.st.latest_all("tracked_wallets")}
        existing = {r["wallet"]: r for r in self.st.latest_all("discovery_candidates")}
        promoted = 0
        n_tracked = sum(1 for r in tracked.values() if r.get("active"))
        for w, mints in cands.items():
            if w in tracked:
                continue
            prev = existing.get(w)
            if prev and prev.get("status") in ("promoted", "rejected"):
                continue
            row = {"wallet": w, "runners_14d": len(mints), "first_seen_utc_ms": (prev or {}).get("first_seen_utc_ms") or now,
                   "status": "pending", "runner_mints": mints}
            try:
                hist = await self.backfill(w, days=30, max_sigs=self.p.get("backfill_max_sigs_per_wallet", 300))
            except BudgetExceeded:
                self.st.upsert("discovery_candidates", row)
                break
            pos = fifo_positions(hist)
            prof_runners = {p["mint"] for p in pos if p["mint"] in mints and p["pnl_sol"] > 0}
            row["profitable_runners"] = len(prof_runners)
            funded_by_creator = bool(self._funders.get(w, set()) & creators)
            prof = build_profile(w, pos, hist, [], today())
            if len(prof_runners) < 2:
                row.update(status="rejected", reason="profit on < 2 runners")
            elif funded_by_creator:
                row.update(status="rejected", reason="funded by a runner creator (bundle)")
            elif prof["category"] == "excluded":
                row.update(status="rejected", reason=prof["category_reason"])
            elif (prof["win_rate_after_fees"] or 0) < self.p.get("promote_min_win_rate", 0.40):
                row.update(status="rejected", reason="win rate after fees < 40%")
            elif n_tracked >= self.p.get("max_tracked", 1000):
                row.update(status="pending", reason="tracked list full")
            else:
                row.update(status="promoted", reason=f"{len(prof_runners)} profitable runners")
                self.st.upsert("tracked_wallets", {"wallet": w, "label": f"disc-{w[:6]}", "source": "discovery",
                                                   "active": True, "added_utc_ms": now, "backfilled": True,
                                                   "note": f"runners: {', '.join(mints[:5])}"})
                promoted += 1
                n_tracked += 1
            self.st.upsert("discovery_candidates", row)
        return {"runners": len(runners), "candidates": len(cands), "promoted": promoted}

    def demote(self, now: int) -> int:
        trades = self.st.latest_all("whale_trades", since_utc_ms=now - 14 * DAY)
        active_recent = {t["wallet"] for t in trades}
        profiles = {}
        for p in self.st.latest_all("whale_profiles"):
            if p["wallet"] not in profiles or p["as_of_date"] > profiles[p["wallet"]]["as_of_date"]:
                profiles[p["wallet"]] = p
        n = 0
        for r in self.st.latest_all("tracked_wallets"):
            if not r.get("active"):
                continue
            excluded = (profiles.get(r["wallet"]) or {}).get("category") == "excluded"
            inactive = r.get("source") == "discovery" and r["wallet"] not in active_recent \
                and now - (r.get("added_utc_ms") or now) > 14 * DAY
            if excluded or inactive:
                self.st.upsert("tracked_wallets", {**r, "active": False,
                                                   "note": "demoted: " + ("excluded" if excluded else "inactive 14 d"),
                                                   "ts_utc_ms": None, "local_ts": None})
                n += 1
        return n

    async def run_once(self) -> dict:
        now = now_ms()
        out = {"seeds": self.sync_seeds()}
        px = self.st.recent("sol_prices", now - 6 * 3600_000)
        self.sol_usd = px[-1]["sol_usd"] if px else None
        for r in self.st.latest_all("tracked_wallets"):
            if r.get("active") and not r.get("backfilled"):
                try:
                    rows = await self.backfill(r["wallet"])
                    self.st.upsert("tracked_wallets", {**r, "backfilled": True, "ts_utc_ms": None, "local_ts": None})
                    out.setdefault("backfilled", {})[r["wallet"]] = len(rows)
                except BudgetExceeded:
                    break
                except Exception as e:
                    log.warning("backfill %s: %s", r["wallet"], str(e) or repr(e))
        out["profiles"] = len(self.refresh_profiles(now))
        try:
            out["discovery"] = await self.discover(now)
        except Exception as e:
            log.exception("discovery failed: %s", e)
            out["discovery"] = {"error": str(e)}
        out["demoted"] = self.demote(now)
        self.budget.maybe_flush(force=True)
        return out

    async def run(self):
        import json
        while True:
            try:
                out = await self.run_once()
                log.info("profiler: %s", out)
                p = self.cfg.data_dir / "status"
                p.mkdir(parents=True, exist_ok=True)
                (p / "profiler.json").write_text(json.dumps({"ts": now_ms(), **out}, default=str), encoding="utf-8")
            except Exception as e:
                log.exception("profiler pass failed: %s", e)
            await asyncio.sleep(self.p.get("every_s", 86400))


def sol_funders(tx: dict, wallet: str) -> set[str]:
    """Wallets that sent SOL to `wallet` in this tx (system transfers)."""
    out = set()
    try:
        for ix in tx["transaction"]["message"]["instructions"]:
            pi = ix.get("parsed") if isinstance(ix, dict) else None
            if isinstance(pi, dict) and pi.get("type") == "transfer" and ix.get("program") == "system":
                info = pi.get("info") or {}
                if info.get("destination") == wallet and info.get("source"):
                    out.add(info["source"])
    except (KeyError, TypeError):
        pass
    return out


def main():
    from rugstat.common.logs import setup

    setup("profiler")
    asyncio.run(Profiler().run())
