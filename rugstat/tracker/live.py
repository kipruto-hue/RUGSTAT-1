"""Live tracked-wallet trades.

PumpPortal `subscribeAccountTrade` is the free stream. Helius pages fill any gap
after a disconnect, using the same cleaner as the history backfill.
"""
from __future__ import annotations

import asyncio
import json

from rugstat.backfill.clean import attach_coin_age, clean_rows
from rugstat.backfill.client import HeliusClient
from rugstat.backfill.parse import parse_pumpportal
from rugstat.backfill.runner import _to_row, known_keys, launches_of, tracked_wallets, write_status
from rugstat.common.config import load_config
from rugstat.common.logs import setup
from rugstat.common.time import now_ms
from rugstat.storage.base import open_storage


def ingest_messages(storage, messages: list[dict]) -> dict:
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
        storage.upsert("whale_trades", _to_row(row))
        current = storage.get_latest("tracked_wallets", {"wallet": row["wallet"]}) or {"wallet": row["wallet"]}
        storage.upsert("tracked_wallets", {**current, "wallet": row["wallet"], "last_signature": row["signature"],
                                           "ts_utc_ms": None, "local_ts": None})
    return report


async def gap_fill(storage, client: HeliusClient, wallet: str, pages: int = 2) -> dict:
    """A few Helius pages from the head, for trades missed while the socket was down."""
    from rugstat.backfill.parse import parse_helius_tx

    seen = known_keys(storage)
    launches = launches_of(storage)
    kept_n = 0
    before = None
    for _ in range(pages):
        page = await client.transactions(wallet, before=before)
        if not page:
            break
        candidates = []
        for tx in page:
            candidates.extend(parse_helius_tx(tx, wallet))
        kept, _report = clean_rows(candidates, seen)
        attach_coin_age(kept, launches)
        for row in kept:
            storage.upsert("whale_trades", _to_row(row))
            kept_n += 1
        before = page[-1].get("signature")
        if len(page) < client.limit:
            break
    return {"wallet": wallet, "kept": kept_n}


async def run_live(storage=None, url: str | None = None) -> None:
    import websockets

    log = setup("wallet-tracker")
    cfg = load_config()
    storage = storage or open_storage("backfill")
    url = url or cfg.get("sources.pumpportal.ws_url", "wss://pumpportal.fun/api/data")
    backoff = 2
    while True:
        try:
            wallets = [r["wallet"] for r in tracked_wallets(storage)]
            async with websockets.connect(url, ping_interval=20, ping_timeout=20) as ws:
                if wallets:
                    await ws.send(json.dumps({"method": "subscribeAccountTrade", "keys": wallets}))
                backoff = 2
                log.info("subscribed %d wallets", len(wallets))
                async for raw in ws:
                    try:
                        msg = json.loads(raw)
                    except json.JSONDecodeError:
                        continue
                    report = ingest_messages(storage, [msg])
                    if report["rows_kept"]:
                        log.info("live kept %s", report["rows_kept"])
        except Exception as exc:
            log.warning("wallet stream down: %s", exc)
            key = cfg.helius_api_key
            if key:
                try:
                    client = HeliusClient(key, rps=cfg.helius_rps)
                    for wallet in [r["wallet"] for r in tracked_wallets(storage)]:
                        await gap_fill(storage, client, wallet)
                except Exception as gap_exc:
                    log.warning("helius gap-fill skipped: %s", gap_exc)
            write_status(cfg.data_dir / "status" / "wallet-tracker.json", {"ts": now_ms(), "error": str(exc)})
            await asyncio.sleep(backoff)
            backoff = min(backoff * 2, 60)


def main() -> None:
    asyncio.run(run_live())
