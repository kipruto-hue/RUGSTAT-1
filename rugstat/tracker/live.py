"""Live tracked-wallet trades on the free path.

Helius `getSignaturesForAddress` (collector.wallet_poll_s, slowed to stay inside
~1M credits/month) plus one enhanced transaction page when the newest signature
changed. PumpPortal subscribeAccountTrade is paid and is not called.
`sources.pumpportal.subscribe_account_trades` stays false.
"""
from __future__ import annotations

import asyncio
import logging

from rugstat.backfill.clean import attach_coin_age, clean_rows
from rugstat.backfill.parse import parse_pumpportal
from rugstat.backfill.runner import _to_row, known_keys, launches_of, tracked_wallets
from rugstat.collector.solana import Rpc
from rugstat.common.budget import Budget
from rugstat.common.config import load_config
from rugstat.common.http import Http
from rugstat.common.logs import setup
from rugstat.common.mcap10k import annotate_trade
from rugstat.common.time import now_ms
from rugstat.storage.base import open_storage
from rugstat.tracker.poll import FreePoller
from rugstat.wallets.seed import import_seed

log = logging.getLogger("rugstat.wallet-tracker")


def ingest_messages(storage, messages: list[dict]) -> dict:
    """PumpPortal payloads are parsed only when a caller hands them in. Nothing here subscribes."""
    launches = launches_of(storage)
    seen = known_keys(storage)
    candidates = []
    for message in messages:
        row = parse_pumpportal(message)
        if row:
            if row.get("block_utc_ms") is None:
                row["block_utc_ms"] = now_ms()
            candidates.append(row)
    kept, report = clean_rows(candidates, seen)
    attach_coin_age(kept, launches)
    for row in kept:
        coin = storage.get_latest("coins", {"mint": row["mint"]})
        annotate_trade(row, coin)
        storage.upsert("whale_trades", _to_row(row))
        current = storage.get_latest("tracked_wallets", {"wallet": row["wallet"]}) or {"wallet": row["wallet"]}
        storage.upsert("tracked_wallets", {**current, "wallet": row["wallet"], "last_signature": row["signature"],
                                           "ts_utc_ms": None, "local_ts": None})
    return report


async def run_live(storage=None) -> None:
    log = setup("wallet-tracker")
    cfg = load_config()
    from rugstat.matching.parsed import load_capabilities, select_tracker_mode
    mode, reason = select_tracker_mode(cfg.get("tracker.mode", "stream"), load_capabilities(cfg.data_dir / "status" / "helius_capabilities.json"))
    if reason:
        log.warning(reason)
    log.info("wallet tracker mode=%s", mode)
    if cfg.get("sources.pumpportal.subscribe_account_trades"):
        log.warning("subscribe_account_trades is true in config but this process will not open that paid stream")
    storage = storage or open_storage("backfill")
    import_seed(storage)
    http = Http(Budget(cfg.get("budget", {}), storage))
    rpc = Rpc(http, cfg.rpc_url, cfg.rpc_provider)
    poller = FreePoller(cfg, storage, rpc)
    index = 0
    while True:
        try:
            import_seed(storage)
            wallets = {r["wallet"]: r for r in tracked_wallets(storage) if r.get("wallet")}
            poller.write_heartbeat(len(wallets))
            keys = list(wallets)
            if keys:
                address = keys[index % len(keys)]
                index += 1
                outcome = await poller.poll_wallet(address, wallets[address])
                if outcome == "parsed":
                    log.info("parsed new swaps for %s", address)
            await asyncio.sleep(poller.gap_s(len(keys) or 1))
        except Exception as exc:
            log.warning("wallet poll: %s", exc)
            await asyncio.sleep(max(poller.gap_s(1), 20))


def main() -> None:
    asyncio.run(run_live())
