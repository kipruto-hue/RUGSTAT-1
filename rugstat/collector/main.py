"""Collector: free launch + migration stream, on-chain curve/mint/dev reads, DexScreener,
GeckoTerminal trending, RugCheck, SOL price and tracked-wallet trades.

Writes only: coins, snapshots, coin_trades, whale_trades, rug_checks, coin_events,
trending, sol_prices, budget_usage.
"""
from __future__ import annotations

import asyncio
import csv
import json
import logging
import time
from collections import deque

import websockets

from rugstat.collector import solana as sol
from rugstat.common.budget import Budget, BudgetExceeded
from rugstat.common.config import ROOT, load_config
from rugstat.common.http import ApiError, Http
from rugstat.common.ids import uuid7
from rugstat.common.time import now_ms
from rugstat.storage.base import open_storage

log = logging.getLogger("rugstat.collector")


class Coin:
    __slots__ = ("mint", "creator", "curve", "launch_ms", "init_tokens", "init_sol", "tier", "token_program",
                 "supply", "decimals", "auth_checked", "mint_auth", "freeze_auth", "complete", "hist",
                 "next_curve_ms", "next_dex_ms", "next_rug_ms", "next_holders_ms", "next_dev_ms",
                 "dev_balance", "early_done", "last_dex", "rug_missing", "name", "symbol", "price10_ref", "stage")

    def __init__(self, mint, creator=None, curve=None, launch_ms=None, init_tokens=0.0, init_sol=0.0):
        self.mint, self.creator = mint, creator
        self.curve = curve or sol.bonding_curve_pda(mint)
        self.launch_ms = launch_ms or now_ms()
        self.init_tokens, self.init_sol = init_tokens or 0.0, init_sol or 0.0
        self.tier = 0
        self.token_program = None
        self.supply = 1e9
        self.decimals = 6
        self.auth_checked = False
        self.mint_auth = self.freeze_auth = None
        self.complete = False
        self.hist: deque = deque(maxlen=200)   # (ts, real_sol, price_sol)
        self.next_curve_ms = self.next_dex_ms = self.next_rug_ms = self.next_holders_ms = self.next_dev_ms = 0
        self.dev_balance = None
        self.early_done = False
        self.last_dex = None
        self.rug_missing = False
        self.name = self.symbol = None
        self.price10_ref = None   # first price seen (for 5x runner detection)
        self.stage = None

    def age_s(self) -> float:
        return (now_ms() - self.launch_ms) / 1000


class Collector:
    def __init__(self, storage=None, cfg=None):
        self.cfg = cfg or load_config()
        self.st = storage or open_storage("collector")
        self.budget = Budget(self.cfg.get("budget", {}), self.st)
        self.http = Http(self.budget)
        self.rpc = sol.Rpc(self.http, self.cfg.rpc_url, self.cfg.rpc_provider)
        self.coins: dict[str, Coin] = {}
        self.sol_usd: float | None = None
        self.positions: set[str] = set()
        self.runners: set[str] = set()
        self.wallets: dict[str, dict] = {}
        self.stats = {"launches": 0, "migrations": 0, "snapshots": 0, "ws_reconnects": 0, "errors": {}}
        self.c = self.cfg.get("collector", {})
        self.stop = asyncio.Event()

    # ------------------------------------------------------------ helpers
    def err(self, where: str, e: Exception) -> None:
        self.stats["errors"][where] = self.stats["errors"].get(where, 0) + 1
        if self.stats["errors"][where] <= 5 or self.stats["errors"][where] % 50 == 0:
            log.warning("%s: %s", where, str(e) or repr(e))

    def promote(self, mint: str, reason: str) -> Coin | None:
        c = self.coins.get(mint)
        if c is None:
            c = self.coins[mint] = Coin(mint, launch_ms=now_ms() - 3600_000)
        if c.tier < 1:
            n1 = sum(1 for x in self.coins.values() if x.tier >= 1)
            if n1 >= self.c.get("tier1_max_coins", 150) and reason == "mcap":
                return c
            c.tier = 1
            c.next_dex_ms = c.next_rug_ms = c.next_holders_ms = 0
            self.st.upsert("coins", self._coin_row(c, eval_tier=1))
            log.info("tier1 %s (%s)", mint, reason)
        return c

    def _coin_row(self, c: Coin, **extra) -> dict:
        row = {"mint": c.mint, "name": c.name, "ticker": c.symbol, "creator": c.creator, "launch_utc_ms": c.launch_ms,
               "creator_first_buy_sol": c.init_sol, "creator_first_buy_tokens": c.init_tokens,
               "bonding_curve": c.curve, "token_program": c.token_program, "eval_tier": c.tier,
               "supply_tokens": c.supply, "decimals": c.decimals, "source": "pumpportal"}
        if c.auth_checked:
            row["mint_authority_revoked"] = c.mint_auth is None
            row["freeze_authority_revoked"] = c.freeze_auth is None
        row.update(extra)
        return row

    def restore(self) -> None:
        since = now_ms() - 26 * 3600_000
        for r in self.st.latest_all("coins"):
            if (r.get("launch_utc_ms") or 0) < since:
                continue
            c = Coin(r["mint"], r.get("creator"), r.get("bonding_curve"), r.get("launch_utc_ms"),
                     r.get("creator_first_buy_tokens"), r.get("creator_first_buy_sol"))
            c.tier = int(r.get("eval_tier") or 0)
            c.name, c.symbol = r.get("name"), r.get("ticker")
            c.token_program = r.get("token_program")
            c.supply = r.get("supply_tokens") or 1e9
            if r.get("mint_authority_revoked") is not None:
                c.auth_checked = True
                c.mint_auth = None if r["mint_authority_revoked"] else "?"
                c.freeze_auth = None if r.get("freeze_authority_revoked") else "?"
            c.complete = bool(r.get("graduated_utc_ms"))
            self.coins[c.mint] = c
        log.info("restored %d coins", len(self.coins))

    # ------------------------------------------------------------ PumpPortal WS
    async def ws_loop(self):
        pc = self.cfg.get("sources.pumpportal", {})
        url = pc.get("ws_url", "wss://pumpportal.fun/api/data")
        backoff = 2
        while not self.stop.is_set():
            try:
                await self.budget.acquire("pumpportal_ws")
                async with websockets.connect(url, ping_interval=20, ping_timeout=20, max_size=2**22) as ws:
                    if pc.get("subscribe_new_token", True):
                        await ws.send(json.dumps({"method": "subscribeNewToken"}))
                    if pc.get("subscribe_migration", True):
                        await ws.send(json.dumps({"method": "subscribeMigration"}))
                    # PAID streams: only when explicitly enabled in config
                    if pc.get("subscribe_account_trades") and self.wallets:
                        await ws.send(json.dumps({"method": "subscribeAccountTrade", "keys": list(self.wallets)}))
                    backoff = 2
                    async for raw in ws:
                        try:
                            self.on_ws(json.loads(raw))
                        except Exception as e:
                            self.err("ws_msg", e)
            except Exception as e:
                self.stats["ws_reconnects"] += 1
                self.err("ws", e)
                await asyncio.sleep(backoff)
                backoff = min(backoff * 2, 60)

    def on_ws(self, m: dict) -> None:
        tx = m.get("txType")
        if tx == "create":
            mint = m["mint"]
            c = Coin(mint, m.get("traderPublicKey"), m.get("bondingCurveKey"), now_ms(),
                     float(m.get("initialBuy") or 0), float(m.get("solAmount") or 0))
            c.name, c.symbol = m.get("name"), m.get("symbol")
            self.coins[mint] = c
            self.stats["launches"] += 1
            self.st.upsert("coins", self._coin_row(c, metadata_uri=m.get("uri")))
            vs, vt = float(m.get("vSolInBondingCurve") or 30), float(m.get("vTokensInBondingCurve") or 1.073e9)
            price = sol.curve_price_sol(vs, vt)
            c.price10_ref = price
            if c.init_sol:
                self.st.append("coin_trades", {"signature": m.get("signature"), "mint": mint, "trader": c.creator,
                                               "side": "buy", "sol_amount": c.init_sol, "token_amount": c.init_tokens,
                                               "v_sol_in_curve": vs, "v_tokens_in_curve": vt,
                                               "mcap_sol": m.get("marketCapSol"), "block_utc_ms": now_ms(),
                                               "source": "pumpportal_create"})
            self._write_curve_snapshot(c, {"v_sol": vs, "v_tokens": vt, "real_sol": max(vs - 30, 0),
                                           "complete": False}, source="pumpportal")
        elif tx == "migrate" or "migrat" in str(m.get("message", "")).lower() and m.get("mint"):
            mint = m.get("mint")
            if not mint:
                return
            self.stats["migrations"] += 1
            c = self.coins.get(mint) or self.promote(mint, "migration")
            c.complete = True
            self.st.upsert("coins", self._coin_row(c, graduated_utc_ms=now_ms(), pool=m.get("pool")))
            self.st.append("coin_events", {"id": uuid7(), "mint": mint, "kind": "migration",
                                           "block_utc_ms": now_ms(), "detail": {"pool": m.get("pool"),
                                                                                "signature": m.get("signature")}})
        elif tx in ("buy", "sell"):   # only arrives if a PAID trade stream is enabled
            self.on_trade(m)

    def on_trade(self, m: dict) -> None:
        mint = m.get("mint")
        self.st.append("coin_trades", {"signature": m.get("signature"), "mint": mint,
                                       "trader": m.get("traderPublicKey"), "side": m.get("txType"),
                                       "sol_amount": m.get("solAmount"), "token_amount": m.get("tokenAmount"),
                                       "v_sol_in_curve": m.get("vSolInBondingCurve"),
                                       "v_tokens_in_curve": m.get("vTokensInBondingCurve"),
                                       "mcap_sol": m.get("marketCapSol"), "block_utc_ms": now_ms(),
                                       "source": "pumpportal_trade"})

    # ------------------------------------------------------------ curve sweeps
    def _write_curve_snapshot(self, c: Coin, cv: dict, source="curve") -> None:
        price = sol.curve_price_sol(cv["v_sol"], cv["v_tokens"])
        if price is None:
            return
        ts = now_ms()
        pc5 = None
        for t0, _rs, p0 in c.hist:
            if ts - t0 <= 330_000 and ts - t0 >= 240_000 and p0:
                pc5 = (price / p0 - 1) * 100
                break
        if pc5 is None and c.hist and ts - c.hist[0][0] < 330_000 and c.hist[0][2]:
            pc5 = (price / c.hist[0][2] - 1) * 100  # younger than 5 min: change since first seen
        c.hist.append((ts, cv["real_sol"], price))
        su = self.sol_usd
        mcap = price * (c.supply or 1e9) * su if su else None
        liq = cv["real_sol"] * su if su else None
        self.st.append("snapshots", {
            "id": uuid7(), "mint": c.mint, "source": source, "price_sol": price,
            "price_usd": price * su if su else None, "sol_usd": su, "market_cap_usd": mcap,
            "liquidity_usd": liq, "curve_real_sol": cv["real_sol"], "v_sol_in_curve": cv["v_sol"],
            "v_tokens_in_curve": cv["v_tokens"], "curve_complete": cv.get("complete"),
            "price_change_5m_pct": pc5})
        self.stats["snapshots"] += 1
        if mcap is not None:
            from rugstat.common.mcap10k import stamp_coin
            updated = stamp_coin(self.st, c.mint, mcap, ts)
            if updated and updated.get("stage"):
                c.stage = updated.get("stage")
        if cv.get("complete") and not c.complete:
            c.complete = True
        if c.price10_ref is None and c.age_s() <= 600:
            c.price10_ref = price
        if c.price10_ref and price >= 5 * c.price10_ref and c.mint not in self.runners:
            self.runners.add(c.mint)
            self.st.append("coin_events", {"id": uuid7(), "mint": c.mint, "kind": "runner_5x", "block_utc_ms": ts,
                                           "detail": {"ref_price": c.price10_ref, "price": price}})
        if mcap and mcap >= self.c.get("tier1_mcap_usd", 15000) and c.tier < 1:
            self.promote(c.mint, "mcap")

    def _curve_interval_ms(self, c: Coin) -> int | None:
        age = c.age_s()
        if c.mint in self.positions:
            return 10_000
        if c.tier >= 1:
            if age > self.c.get("tier1_max_age_s", 86400):
                return None
            return 1000 * (self.c.get("tier1_snapshot_s", 30) if age < 3600 else self.c.get("tier1_snapshot_late_s", 300))
        if age < self.c.get("tier0_max_age_s", 7200):
            return 1000 * self.c.get("tier0_sweep_s", 60)
        return None

    async def curve_loop(self):
        while not self.stop.is_set():
            try:
                now = now_ms()
                due = []
                for c in list(self.coins.values()):
                    if c.complete:
                        continue
                    iv = self._curve_interval_ms(c)
                    if iv is None:
                        continue
                    if c.next_curve_ms <= now:
                        due.append(c)
                        c.next_curve_ms = now + iv
                for i in range(0, len(due), 100):
                    batch = due[i:i + 100]
                    accs = await self.rpc.multiple_accounts([c.curve for c in batch])
                    for c, a in zip(batch, accs):
                        if not a:
                            continue
                        cv = sol.parse_bonding_curve(a["data"][0] if isinstance(a.get("data"), list) else a["data"])
                        if cv:
                            self._write_curve_snapshot(c, cv)
            except BudgetExceeded as e:
                self.err("curve_budget", e)
                await asyncio.sleep(30)
            except Exception as e:
                self.err("curve", e)
            await asyncio.sleep(5)

    # ------------------------------------------------------------ mint authority / supply
    async def mint_loop(self):
        while not self.stop.is_set():
            try:
                now = now_ms()
                todo = [c for c in self.coins.values() if not c.auth_checked and c.age_s() < 7200]
                todo.sort(key=lambda c: -c.launch_ms)
                recheck = [c for c in self.coins.values() if c.mint in self.positions and c.auth_checked]
                batch = (todo[:100 - len(recheck[:20])] + recheck[:20])
                if batch:
                    accs = await self.rpc.multiple_accounts([c.mint for c in batch], encoding="jsonParsed")
                    for c, a in zip(batch, accs):
                        info = sol.parse_mint_account(a)
                        if not info:
                            continue
                        changed = c.auth_checked and (info["mint_authority"] != c.mint_auth or
                                                      info["freeze_authority"] != c.freeze_auth)
                        c.mint_auth, c.freeze_auth = info["mint_authority"], info["freeze_authority"]
                        c.token_program = info["token_program"]
                        c.supply = info["supply_tokens"] or c.supply
                        c.decimals = info["decimals"]
                        c.name = c.name or info["name"]
                        c.symbol = c.symbol or info["symbol"]
                        first = not c.auth_checked
                        c.auth_checked = True
                        if first or changed:
                            self.st.upsert("coins", self._coin_row(c))
                        if changed:
                            self.st.append("coin_events", {"id": uuid7(), "mint": c.mint, "kind": "authority_change",
                                                           "block_utc_ms": now, "detail": info})
            except BudgetExceeded as e:
                self.err("mint_budget", e)
                await asyncio.sleep(30)
            except Exception as e:
                self.err("mint", e)
            await asyncio.sleep(15)

    # ------------------------------------------------------------ dev balance checks
    async def dev_loop(self):
        win = 660
        while not self.stop.is_set():
            try:
                now = now_ms()
                due = []
                for c in self.coins.values():
                    if not c.creator or not c.token_program:
                        continue
                    pos = c.mint in self.positions
                    if (c.age_s() < win or pos) and c.next_dev_ms <= now:
                        due.append(c)
                        c.next_dev_ms = now + (10_000 if pos else 1000 * self.c.get("dev_check_s", 60))
                if due:
                    keys = [sol.ata(c.creator, c.mint, c.token_program) for c in due]
                    accs = await self.rpc.multiple_accounts(keys, encoding="jsonParsed")
                    for c, a in zip(due, accs):
                        bal = sol.parse_token_account_amount(a)
                        bal = 0.0 if bal is None else bal
                        prev = c.dev_balance
                        c.dev_balance = bal
                        sold_pct = 0.0
                        if c.init_tokens > 0:
                            sold_pct = max(0.0, min(100.0, (1 - bal / c.init_tokens) * 100))
                        if prev is None or abs((prev or 0) - bal) > 1e-6:
                            self.st.append("coin_events", {
                                "id": uuid7(), "mint": c.mint, "kind": "dev_balance", "wallet": c.creator,
                                "pct_of_holding": sold_pct, "block_utc_ms": now,
                                "detail": {"balance": bal, "initial": c.init_tokens, "age_s": int(c.age_s())}})
                        if prev is not None and bal < prev and prev > 0:
                            self.st.append("coin_events", {
                                "id": uuid7(), "mint": c.mint, "kind": "dev_sell", "wallet": c.creator,
                                "pct_of_holding": (prev - bal) / prev * 100, "block_utc_ms": now,
                                "detail": {"before": prev, "after": bal}})
            except BudgetExceeded as e:
                self.err("dev_budget", e)
                await asyncio.sleep(30)
            except Exception as e:
                self.err("dev", e)
            await asyncio.sleep(5)

    # ------------------------------------------------------------ DexScreener (Tier 1)
    async def dex_loop(self):
        base = self.cfg.get("sources.dexscreener.base_url", "https://api.dexscreener.com")
        while not self.stop.is_set():
            try:
                now = now_ms()
                due = [c for c in self.coins.values()
                       if (c.tier >= 1 or c.mint in self.positions) and c.next_dex_ms <= now
                       and c.age_s() < self.c.get("tier1_max_age_s", 86400)]
                for c in due:
                    c.next_dex_ms = now + 1000 * (self.c.get("tier1_snapshot_s", 30) if c.age_s() < 3600
                                                  else self.c.get("tier1_snapshot_late_s", 300))
                for i in range(0, len(due), 30):
                    batch = due[i:i + 30]
                    data = await self.http.get("dexscreener", f"{base}/tokens/v1/solana/{','.join(c.mint for c in batch)}")
                    best: dict[str, dict] = {}
                    for p in data or []:
                        m = (p.get("baseToken") or {}).get("address")
                        if m and (m not in best or (p.get("liquidity") or {}).get("usd", 0) >
                                  (best[m].get("liquidity") or {}).get("usd", 0)):
                            best[m] = p
                    for c in batch:
                        p = best.get(c.mint)
                        if p:
                            self._write_dex_snapshot(c, p)
            except BudgetExceeded as e:
                self.err("dex_budget", e)
                await asyncio.sleep(30)
            except Exception as e:
                self.err("dexscreener", e)
            await asyncio.sleep(5)

    def _write_dex_snapshot(self, c: Coin, p: dict) -> None:
        tx5 = (p.get("txns") or {}).get("m5") or {}
        vol5 = float((p.get("volume") or {}).get("m5") or 0)
        buys, sells = int(tx5.get("buys") or 0), int(tx5.get("sells") or 0)
        # Approximate buy/sell volume split: net curve SOL inflow over ~5 min (D) vs total volume (V)
        bv = sv = None
        su = self.sol_usd
        if c.hist and su and not c.complete:
            ts = now_ms()
            old = next((h for h in c.hist if ts - h[0] <= 330_000), None)
            if old:
                d = (c.hist[-1][1] - old[1]) * su
                bv = max(0.0, min(vol5, (vol5 + d) / 2))
                sv = vol5 - bv
        if bv is None and buys + sells > 0:
            bv = vol5 * buys / (buys + sells)
            sv = vol5 - bv
        price_usd = float(p["priceUsd"]) if p.get("priceUsd") else None
        liq = (p.get("liquidity") or {}).get("usd")
        if not c.complete and c.hist and su:
            liq = c.hist[-1][1] * su  # pre-graduation: SOL in curve x SOL/USD (decided)
        mc = p.get("marketCap") or p.get("fdv")
        self.st.append("snapshots", {
            "id": uuid7(), "mint": c.mint, "source": "dexscreener",
            "price_usd": price_usd, "price_sol": float(p["priceNative"]) if p.get("priceNative") else None,
            "sol_usd": su, "market_cap_usd": mc, "liquidity_usd": liq,
            "buy_count_5m": buys, "sell_count_5m": sells, "buy_volume_usd_5m": bv, "sell_volume_usd_5m": sv,
            "volume_usd_5m": vol5, "price_change_5m_pct": (p.get("priceChange") or {}).get("m5"),
            "price_change_1h_pct": (p.get("priceChange") or {}).get("h1"), "curve_complete": c.complete})
        c.last_dex = p
        self.stats["snapshots"] += 1
        if mc is not None:
            from rugstat.common.mcap10k import stamp_coin
            stamp_coin(self.st, c.mint, mc, now_ms())
        if p.get("dexId") and p.get("dexId") != "pumpfun" and not c.complete:
            c.complete = True

    # ------------------------------------------------------------ RugCheck (cached reports)
    async def rug_loop(self):
        base = self.cfg.get("sources.rugcheck.base_url", "https://api.rugcheck.xyz/v1")
        retry = 1000 * self.cfg.get("sources.rugcheck.retry_missing_s", 120)
        while not self.stop.is_set():
            c = None
            try:
                now = now_ms()
                cands = [x for x in self.coins.values() if (x.tier >= 1 or x.mint in self.positions)
                         and x.next_rug_ms <= now and x.age_s() < 86400]
                if not cands:
                    await asyncio.sleep(3)
                    continue
                cands.sort(key=lambda x: (x.mint not in self.positions, x.next_rug_ms))
                c = cands[0]
                c.next_rug_ms = now + (120_000 if c.mint in self.positions else 600_000)
                try:
                    j = await self.http.get("rugcheck", f"{base}/tokens/{c.mint}/report", retries=1)
                except ApiError as e:
                    if e.status in (400, 404):
                        c.rug_missing = True
                        c.next_rug_ms = now + retry
                        continue
                    raise
                self.st.append("rug_checks", self.parse_rugcheck(c, j))
                c.rug_missing = False
            except BudgetExceeded as e:
                self.err("rug_budget", e)
                await asyncio.sleep(30)
            except Exception as e:
                self.err("rugcheck", e)
                await asyncio.sleep(2)

    def parse_rugcheck(self, c: Coin, j: dict) -> dict:
        known = set((j.get("knownAccounts") or {}).keys())
        exclude = known | {c.curve, sol.bonding_curve_pda(c.mint)}
        for mk in j.get("markets") or []:
            for k in ("pubkey", "liquidityA", "liquidityB"):
                if mk.get(k):
                    exclude.add(mk[k])
        holders = [h for h in (j.get("topHolders") or [])
                   if h.get("owner") not in exclude and h.get("address") not in exclude]
        pcts = sorted((float(h.get("pct") or 0) for h in holders), reverse=True)
        supply_raw = float(((j.get("token") or {}).get("supply")) or 0)
        cluster = 0.0
        for n in j.get("insiderNetworks") or []:
            if supply_raw > 0:
                cluster = max(cluster, float(n.get("currentHolding") or 0) / supply_raw * 100)
        insider_pct = sum(float(h.get("pct") or 0) for h in holders if h.get("insider"))
        cluster = max(cluster, insider_pct)
        risks = j.get("risks") or []
        lp = None
        for mk in j.get("markets") or []:
            lpi = mk.get("lp") or {}
            if lpi.get("lpLockedPct") is not None:
                lp = max(lp or 0, float(lpi["lpLockedPct"]))
        return {"id": uuid7(), "mint": c.mint, "rugcheck_score_norm": j.get("score_normalised"),
                "risks": risks, "danger": any((r.get("level") == "danger") for r in risks),
                "report_missing": False, "top_1_holder_pct": pcts[0] if pcts else None,
                "top_10_holder_pct": sum(pcts[:10]) if pcts else None, "max_cluster_pct": cluster,
                "insider_count": j.get("graphInsidersDetected"), "lp_locked_pct": lp,
                "mint_authority": j.get("mintAuthority"), "freeze_authority": j.get("freezeAuthority"),
                "total_holders": j.get("totalHolders"), "source": "rugcheck",
                "holders": {h.get("owner"): float(h.get("pct") or 0) for h in holders[:20]}}

    # ------------------------------------------------------------ own holder check (RPC fallback)
    async def holders_loop(self):
        while not self.stop.is_set():
            try:
                now = now_ms()
                cands = [x for x in self.coins.values() if (x.tier >= 1 or x.mint in self.positions)
                         and x.next_holders_ms <= now and x.age_s() < 86400 and x.token_program]
                if not cands:
                    await asyncio.sleep(3)
                    continue
                cands.sort(key=lambda x: (x.mint not in self.positions, x.next_holders_ms))
                c = cands[0]
                c.next_holders_ms = now + (30_000 if c.mint in self.positions else 1000 * self.c.get("holders_every_s", 120))
                accs = await self.rpc.largest_accounts(c.mint)
                if not accs:
                    continue
                infos = await self.rpc.multiple_accounts([a["address"] for a in accs], encoding="jsonParsed")
                owners: dict[str, float] = {}
                curve_pda = sol.bonding_curve_pda(c.mint)
                for a, inf in zip(accs, infos):
                    try:
                        owner = inf["data"]["parsed"]["info"]["owner"]
                    except (KeyError, TypeError):
                        continue
                    if owner in (curve_pda, c.curve):
                        continue
                    pct = float(a.get("uiAmount") or 0) / (c.supply or 1e9) * 100
                    owners[owner] = owners.get(owner, 0.0) + pct
                pcts = sorted(owners.values(), reverse=True)
                self.st.append("rug_checks", {
                    "id": uuid7(), "mint": c.mint, "report_missing": c.rug_missing,
                    "top_1_holder_pct": pcts[0] if pcts else 0.0, "top_10_holder_pct": sum(pcts[:10]),
                    "mint_authority": c.mint_auth, "freeze_authority": c.freeze_auth,
                    "max_cluster_pct": None, "danger": None, "source": "rpc",
                    "holders": dict(sorted(owners.items(), key=lambda kv: -kv[1])[:20])})
            except BudgetExceeded as e:
                self.err("holders_budget", e)
                await asyncio.sleep(30)
            except Exception as e:
                self.err("holders", e)
                await asyncio.sleep(5)

    # ------------------------------------------------------------ early structure scan (Tier 1)
    async def early_loop(self):
        per_hour = 60
        done_times: deque = deque()
        while not self.stop.is_set():
            try:
                while done_times and time.monotonic() - done_times[0] > 3600:
                    done_times.popleft()
                cands = [x for x in self.coins.values() if x.tier >= 1 and not x.early_done and x.age_s() < 86400]
                if not cands or len(done_times) >= per_hour:
                    await asyncio.sleep(10)
                    continue
                c = cands[0]
                c.early_done = True
                done_times.append(time.monotonic())
                await self.early_scan(c)
            except BudgetExceeded as e:
                self.err("early_budget", e)
                await asyncio.sleep(60)
            except Exception as e:
                self.err("early", e)
                await asyncio.sleep(5)

    async def early_scan(self, c: Coin, max_pages: int = 4, n_tx: int = 25) -> dict:
        """Find the launch-slot buyers of a coin (sniper share, bundle proxy, early buyers)."""
        before, oldest = None, []
        for _ in range(max_pages):
            sigs = await self.rpc.signatures(c.curve, limit=1000, before=before)
            if not sigs:
                break
            oldest = sigs
            before = sigs[-1]["signature"]
            if len(sigs) < 1000:
                break
        if not oldest:
            return {}
        early = [s for s in reversed(oldest) if not s.get("err")][:n_tx]
        if not early:
            return {}
        launch_slot = early[0]["slot"]
        sniper_tokens = bundle_tokens = 0.0
        rows = []
        for s in early:
            tx = await self.rpc.transaction(s["signature"])
            signer = sol.tx_signer(tx) if tx else None
            if not signer:
                continue
            for t in sol.parse_wallet_trades(tx, signer):
                if t["mint"] != c.mint:
                    continue
                rows.append({"signature": s["signature"], "mint": c.mint, "trader": signer, "side": t["side"],
                             "sol_amount": t["sol_amount"], "token_amount": t["token_amount"],
                             "block_utc_ms": t["block_utc_ms"], "slot": t["slot"], "source": "rpc_early"})
                if t["side"] == "buy" and signer != c.creator:
                    if t["slot"] == launch_slot:
                        sniper_tokens += t["token_amount"]
                    if t["slot"] is not None and t["slot"] <= launch_slot + 2:
                        bundle_tokens += t["token_amount"]
        if rows:
            self.st.append_many("coin_trades", rows)
        supply = c.supply or 1e9
        detail = {"sniper": sniper_tokens / supply, "bundle": bundle_tokens / supply, "n_tx": len(early),
                  "launch_slot": launch_slot, "complete_history": len(oldest) < 1000}
        self.st.append("coin_events", {"id": uuid7(), "mint": c.mint, "kind": "early_structure",
                                       "block_utc_ms": now_ms(), "detail": detail})
        return detail

    # ------------------------------------------------------------ tracked wallets
    def load_wallets(self) -> None:
        ws = {}
        for r in self.st.latest_all("tracked_wallets"):
            if r.get("active"):
                ws[r["wallet"]] = r
        path = ROOT / "config" / "tracked_wallets.csv"
        if path.exists():
            with open(path, encoding="utf-8") as f:
                for row in csv.DictReader(line for line in f if line.strip() and not line.startswith("#")):
                    w = (row.get("wallet") or "").strip()
                    if len(w) >= 32 and str(row.get("active", "true")).lower() != "false":
                        ws.setdefault(w, {"wallet": w, "label": row.get("label")})
        for w, r in ws.items():
            old = self.wallets.get(w, {})
            r = dict(r)
            r["last_signature"] = old.get("last_signature") or r.get("last_signature")
            self.wallets[w] = r

    async def wallet_loop(self):
        """One wallet per gap. Skips while the wallet-tracker process heartbeat is fresh so credits are not spent twice."""
        from rugstat.storage.base import open_storage
        from rugstat.tracker.poll import FreePoller
        from rugstat.wallets.seed import import_seed

        poller = FreePoller(self.cfg, self.st, self.rpc, on_buy=lambda mint: self.promote(mint, "tracked_wallet_buy"))
        seeded = False
        index = 0
        while not self.stop.is_set():
            try:
                if not seeded:
                    import_seed(open_storage("backfill"))
                    seeded = True
                self.load_wallets()
                n = max(len(self.wallets), 1)
                gap = poller.gap_s(n)
                if poller.tracker_live(gap):
                    await asyncio.sleep(gap)
                    continue
                keys = list(self.wallets)
                if keys:
                    w = keys[index % len(keys)]
                    index += 1
                    await poller.poll_wallet(w, self.wallets[w])
            except BudgetExceeded as e:
                self.err("wallet_budget", e)
                await asyncio.sleep(60)
            except Exception as e:
                self.err("wallet", e)
            await asyncio.sleep(poller.gap_s(max(len(self.wallets), 1)))

    async def poll_wallet(self, w: str, info: dict) -> int:
        last = info.get("last_signature")
        sigs = await self.rpc.signatures(w, limit=25, until=last)
        if not sigs:
            return 0
        info["last_signature"] = sigs[0]["signature"]
        if not last:  # first run: start from now; history is the profiler's backfill job
            return 0
        n = 0
        for s in reversed(sigs):
            if s.get("err"):
                continue
            tx = await self.rpc.transaction(s["signature"])
            for t in sol.parse_wallet_trades(tx, w):
                self.record_whale_trade(w, s["signature"], t)
                n += 1
        return n

    def record_whale_trade(self, w: str, sig: str, t: dict, source: str = "rpc") -> dict:
        c = self.coins.get(t["mint"])
        su = self.sol_usd
        supply = c.supply if c else 1e9
        row = {"id": uuid7(), "signature": sig, "wallet": w, "mint": t["mint"], "side": t["side"],
               "sol_amount": t["sol_amount"], "token_amount": t["token_amount"], "price_sol": t["price_sol"],
               "mcap_at_trade_usd": t["price_sol"] * supply * su if su else None,
               "block_utc_ms": t["block_utc_ms"], "is_callout": False, "fees_sol": t.get("fees_sol"),
               "source": source}
        self.st.upsert("whale_trades", row)
        if t["side"] == "buy":
            self.promote(t["mint"], "tracked_wallet_buy")
        return row

    # ------------------------------------------------------------ misc feeds
    async def sol_loop(self):
        while not self.stop.is_set():
            try:
                px = None
                try:
                    j = await self.http.get("coingecko", "https://api.coingecko.com/api/v3/simple/price?ids=solana&vs_currencies=usd")
                    px, src = float(j["solana"]["usd"]), "coingecko"
                except Exception:
                    j = await self.http.get("dexscreener", f"https://api.dexscreener.com/tokens/v1/solana/{sol.WSOL}")
                    pairs = [p for p in j or [] if (p.get("quoteToken") or {}).get("symbol") in ("USDC", "USDT")]
                    pairs.sort(key=lambda p: -float((p.get("liquidity") or {}).get("usd") or 0))
                    if pairs:
                        px, src = float(pairs[0]["priceUsd"]), "dexscreener"
                if px:
                    self.sol_usd = px
                    self.st.append("sol_prices", {"id": uuid7(), "sol_usd": px, "source": src})
            except Exception as e:
                self.err("sol_price", e)
            await asyncio.sleep(self.cfg.get("sources.sol_price.every_s", 60))

    async def trending_loop(self):
        base = self.cfg.get("sources.geckoterminal.base_url", "https://api.geckoterminal.com/api/v2")
        while not self.stop.is_set():
            try:
                j = await self.http.get("geckoterminal", f"{base}/networks/solana/trending_pools",
                                        headers={"Accept": "application/json"})
                rows = []
                for i, p in enumerate(j.get("data") or []):
                    bt = (((p.get("relationships") or {}).get("base_token") or {}).get("data") or {}).get("id", "")
                    mint = bt.split("_", 1)[1] if "_" in bt else bt
                    a = p.get("attributes") or {}
                    rows.append({"id": uuid7(), "source": "geckoterminal", "rank": i + 1, "mint": mint,
                                 "list_name": "trending_pools",
                                 "detail": {"name": a.get("name"), "fdv_usd": a.get("fdv_usd"),
                                            "volume_h1": (a.get("volume_usd") or {}).get("h1"),
                                            "pool": a.get("address")}})
                if rows:
                    self.st.append_many("trending", rows)
            except Exception as e:
                self.err("geckoterminal", e)
            await asyncio.sleep(self.cfg.get("sources.geckoterminal.trending_every_s", 300))

    async def watch_loop(self):
        """Promotions from other services' tables (reads only) + open positions."""
        while not self.stop.is_set():
            try:
                since = now_ms() - 120_000
                for r in self.st.recent("scores", since):
                    if r.get("gates_passed") and r["mint"] in self.coins:
                        self.promote(r["mint"], "gates_passed")
                for r in self.st.recent("callout_events", since):
                    if r.get("mint") and r.get("is_tracked"):
                        self.promote(r["mint"], "callout")
                self.positions = {r["mint"] for r in self.st.latest_all("paper_trades") if r.get("status") == "open"}
                for m in self.positions:
                    if m not in self.coins:
                        self.promote(m, "position")
                # forget coins older than 26 h that are not open
                lim = now_ms() - 26 * 3600_000
                for m in [m for m, c in self.coins.items() if c.launch_ms < lim and m not in self.positions]:
                    del self.coins[m]
                self.budget.maybe_flush()
            except Exception as e:
                self.err("watch", e)
            await asyncio.sleep(10)

    async def status_loop(self):
        while not self.stop.is_set():
            await asyncio.sleep(60)
            t1 = sum(1 for c in self.coins.values() if c.tier >= 1)
            log.info("coins=%d tier1=%d launches=%d migrations=%d snaps=%d sol=%s errors=%s",
                     len(self.coins), t1, self.stats["launches"], self.stats["migrations"],
                     self.stats["snapshots"], self.sol_usd, self.stats["errors"])
            status = {"ts": now_ms(), "coins": len(self.coins), "tier1": t1, **self.stats,
                      "http_failures": self.http.failures, "last_errors": self.http.last_error,
                      "budget": self.budget.snapshot()}
            p = self.cfg.data_dir / "status"
            p.mkdir(parents=True, exist_ok=True)
            (p / "collector.json").write_text(json.dumps(status, default=str), encoding="utf-8")

    async def run(self):
        self.restore()
        self.load_wallets()
        loops = [self.sol_loop(), self.ws_loop(), self.curve_loop(), self.mint_loop(), self.dev_loop(),
                 self.dex_loop(), self.rug_loop(), self.holders_loop(), self.early_loop(), self.wallet_loop(),
                 self.watch_loop(), self.status_loop()]
        if self.cfg.get("sources.geckoterminal.enabled", True):
            loops.append(self.trending_loop())
        try:
            await asyncio.gather(*loops)
        finally:
            self.budget.maybe_flush(force=True)
            await self.http.close()
            self.st.close()


def main():
    from rugstat.common.logs import setup

    setup("collector")
    asyncio.run(Collector().run())
