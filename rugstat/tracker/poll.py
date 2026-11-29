"""Free live wallet trades: Helius getSignaturesForAddress, then one enhanced page for new signatures.

PumpPortal subscribeAccountTrade is paid and is not used. One wallet is polled per gap
so 337 wallets stay inside the free-tier credit plan.
"""
from __future__ import annotations

import json
import logging
from pathlib import Path

from rugstat.backfill.clean import attach_coin_age, clean_rows
from rugstat.backfill.client import CREDITS_PER_CALL, HeliusClient
from rugstat.backfill.parse import parse_helius_tx
from rugstat.backfill.runner import _to_row, known_keys, launches_of, write_status
from rugstat.common.mcap10k import annotate_trade, stamp_coin
from rugstat.common.time import now_ms
from rugstat.tracker.credits import ENHANCED_CREDIT, RPC_CREDIT, CreditLedger, credit_plan

log = logging.getLogger("rugstat.tracker.poll")


class Cursors:
    def __init__(self, path: Path):
        self.path = Path(path)
        self.data: dict[str, str] = {}
        if self.path.exists():
            try:
                raw = json.loads(self.path.read_text(encoding="utf-8"))
                if isinstance(raw, dict):
                    self.data = {str(k): str(v) for k, v in raw.items() if v}
            except ValueError:
                self.data = {}

    def get(self, wallet: str) -> str | None:
        return self.data.get(wallet)

    def set(self, wallet: str, signature: str) -> None:
        from rugstat.common.durable import atomic_write

        self.data[wallet] = signature
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(self.path, json.dumps(self.data))


class FreePoller:
    def __init__(self, cfg, storage, rpc, on_buy=None, client: HeliusClient | None = None,
                 ledger: CreditLedger | None = None, cursors: Cursors | None = None):
        self.cfg = cfg
        self.st = storage
        self.rpc = rpc
        self.on_buy = on_buy
        self.client = client
        status = Path(cfg.data_dir) / "status"
        monthly = float(cfg.get("helius_backfill.monthly_credit_budget", 1_000_000))
        self.ledger = ledger or CreditLedger(status / "helius_credits.json", monthly)
        self.cursors = cursors or Cursors(status / "wallet_cursors.json")
        self._seen = None

    def plan(self, n_wallets: int) -> dict:
        return credit_plan(
            n_wallets,
            float(self.cfg.get("collector.wallet_poll_s", 20)),
            monthly=float(self.cfg.get("helius_backfill.monthly_credit_budget", 1_000_000)),
            reserve=float(self.cfg.get("helius_backfill.backfill_credit_reserve", 250_000)),
        )

    def gap_s(self, n_wallets: int) -> float:
        return float(self.plan(n_wallets)["gap_s"])

    def tracker_live(self, gap_s: float) -> bool:
        path = Path(self.cfg.data_dir) / "status" / "wallet-tracker.json"
        if not path.exists():
            return False
        try:
            payload = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            return False
        if payload.get("mode") != "helius_signature_poll":
            return False
        return now_ms() - int(payload.get("ts") or 0) < max(gap_s * 1000 * 3, 60_000)

    def write_heartbeat(self, n_wallets: int) -> None:
        plan = self.plan(n_wallets)
        plan["spent_this_month"] = self.ledger.spent
        write_status(Path(self.cfg.data_dir) / "status" / "wallet-tracker.json", {
            "ts": now_ms(),
            "mode": "helius_signature_poll",
            "subscribed": False,
            "account_trades": False,
            "wallets": n_wallets,
            "gap_s": plan["gap_s"],
            "plan": plan,
        })

    def _helius(self) -> HeliusClient | None:
        if self.client is not None:
            return self.client
        key = self.cfg.helius_api_key
        if not key:
            return None
        self.client = HeliusClient(key, rps=self.cfg.helius_rps, ledger=self.ledger)
        return self.client

    def _cursor(self, address: str, info: dict) -> str | None:
        return self.cursors.get(address) or info.get("last_signature") or None

    async def poll_wallet(self, address: str, info: dict) -> str:
        plan = self.plan(1)
        if not self.ledger.allow(RPC_CREDIT, "signature"):
            log.info("helius monthly credit ceiling reached; signature poll paused")
            return "budget"
        last = self._cursor(address, info)
        sigs = await self.rpc.signatures(address, limit=25, until=last)
        self.ledger.charge(RPC_CREDIT, "signature")
        if not sigs:
            return "empty"
        newest = sigs[0].get("signature")
        if not newest:
            return "empty"
        if not last:
            self.cursors.set(address, newest)
            info["last_signature"] = newest
            return "cursor"
        fresh = [s for s in sigs if s.get("signature") and not s.get("err")]
        if not fresh:
            self.cursors.set(address, newest)
            info["last_signature"] = newest
            return "errors_only"
        client = self._helius()
        if client is None:
            log.info("new signatures for %s but HELIUS_API_KEY is empty; cursor held", address)
            return "no_key"
        per_day = self.plan(max(plan["wallets"], 1))["enhanced_per_day"]
        # plan(1) understates the fleet. Callers pass the real gap; the daily cap uses the configured budget.
        per_day = credit_plan(
            max(int(self.cfg.get("collector.tracked_wallets_hint", 337)), 1),
            float(self.cfg.get("collector.wallet_poll_s", 20)),
            monthly=float(self.cfg.get("helius_backfill.monthly_credit_budget", 1_000_000)),
            reserve=float(self.cfg.get("helius_backfill.backfill_credit_reserve", 250_000)),
        )["enhanced_per_day"]
        if not self.ledger.allow(ENHANCED_CREDIT, "enhanced", per_day=per_day):
            log.info("enhanced parse cap reached; holding cursor for %s", address)
            return "enhanced_capped"
        try:
            page = await client.transactions(address)
        except Exception as exc:
            log.warning("enhanced parse %s failed: %s", address, exc)
            return "error"
        wanted = {s["signature"] for s in fresh}
        candidates = []
        for tx in page or []:
            if (tx.get("signature") or "") not in wanted:
                continue
            candidates.extend(parse_helius_tx(tx, address))
        if self._seen is None:
            self._seen = known_keys(self.st)
        kept, _report = clean_rows(candidates, self._seen)
        attach_coin_age(kept, launches_of(self.st))
        for row in kept:
            coin = self.st.get_latest("coins", {"mint": row["mint"]})
            annotate_trade(row, coin)
            if row.get("mcap_at_entry") is not None and row.get("block_utc_ms") is not None:
                stamp_coin(self.st, row["mint"], row["mcap_at_entry"], row["block_utc_ms"])
            self.st.upsert("whale_trades", _to_row(row))
            if row.get("side") == "buy" and self.on_buy:
                self.on_buy(row["mint"])
        self.cursors.set(address, newest)
        info["last_signature"] = newest
        return "parsed" if kept else "no_swaps"
