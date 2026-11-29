"""Steady 30-day backfill for wallets that have not finished history. One wallet at a time."""
from __future__ import annotations

import asyncio
import logging

from rugstat.backfill.client import HeliusClient
from rugstat.backfill.runner import backfill_wallet, known_keys, launches_of, tracked_wallets, write_status
from rugstat.common.config import load_config
from rugstat.common.logs import setup
from rugstat.common.time import now_ms
from rugstat.storage.base import open_storage
from rugstat.wallets.seed import import_seed

log = logging.getLogger("rugstat.backfill.worker")


def needs_history(wallet: dict) -> bool:
    return not wallet.get("backfilled")


async def run_worker(storage=None, client: HeliusClient | None = None, *, once: bool = False) -> None:
    setup("backfill-worker")
    cfg = load_config()
    storage = storage or open_storage("backfill")
    import_seed(storage)
    archive = cfg.data_dir
    while True:
        if client is None and not cfg.helius_api_key:
            log.warning("backfill worker idle: HELIUS_API_KEY is empty")
            write_status(cfg.data_dir / "status" / "backfill.json", {"status": "idle", "reason": "no_key", "ts": now_ms()})
            if once:
                return
            await asyncio.sleep(60)
            continue
        owned = client is not None
        if client is None:
            client = HeliusClient(cfg.helius_api_key, rps=cfg.helius_rps)
        pending = [w for w in tracked_wallets(storage) if needs_history(w)]
        write_status(cfg.data_dir / "status" / "backfill.json",
                     {"status": "running" if pending else "caught_up", "pending": len(pending), "ts": now_ms()})
        if not pending:
            if once:
                return
            await asyncio.sleep(30)
            if not owned:
                client = None
            continue
        seen = known_keys(storage)
        launches = launches_of(storage)
        for wallet in pending:
            try:
                await backfill_wallet(storage, client, wallet, days=30, archive_root=archive, seen=seen, launches=launches)
            except Exception as exc:
                log.warning("backfill %s failed: %s", wallet.get("wallet"), exc)
                break
        if once:
            return
        await asyncio.sleep(2)


def main() -> None:
    asyncio.run(run_worker())
