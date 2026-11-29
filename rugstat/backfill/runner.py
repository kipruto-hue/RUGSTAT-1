"""Page Helius for tracked wallets and write the clean trade table."""
from __future__ import annotations

import asyncio
import json
from pathlib import Path

from rugstat.backfill.clean import attach_coin_age, clean_rows
from rugstat.backfill.client import CREDITS_PER_CALL, HeliusClient, archive_page
from rugstat.backfill.parse import parse_helius_tx
from rugstat.common.config import load_config
from rugstat.common.ids import uuid7
from rugstat.common.time import now_ms
from rugstat.storage.base import open_storage

DAY_MS = 86_400_000


def tracked_wallets(storage, only: str | None = None) -> list[dict]:
    rows = [r for r in storage.latest_all("tracked_wallets") if r.get("wallet") and r.get("active", True)]
    if only:
        rows = [r for r in rows if r["wallet"] == only]
    return rows


def launches_of(storage) -> dict[str, int]:
    out = {}
    for coin in storage.latest_all("coins"):
        if coin.get("mint") and coin.get("launch_utc_ms"):
            out[coin["mint"]] = int(coin["launch_utc_ms"])
    return out


def known_keys(storage) -> set[tuple]:
    return {(r.get("signature"), r.get("wallet"), r.get("mint")) for r in storage.latest_all("whale_trades")}


def _to_row(clean: dict) -> dict:
    return {
        "id": uuid7(),
        "signature": clean["signature"],
        "wallet": clean["wallet"],
        "mint": clean["mint"],
        "side": clean["side"],
        "token_amount": clean.get("token_amount"),
        "sol_amount": clean.get("sol_amount"),
        "price_sol": clean.get("price_sol"),
        "block_utc_ms": clean.get("block_utc_ms"),
        "slot": clean.get("slot"),
        "fees_sol": clean.get("fees_sol"),
        "venue": clean.get("venue"),
        "quality": clean.get("quality") or "ok",
        "quality_reason": clean.get("quality_reason"),
        "coin_age_s": clean.get("coin_age_s"),
        "mcap_at_entry": clean.get("mcap_at_entry"),
        "crossed_10k_utc_ms": clean.get("crossed_10k_utc_ms"),
        "source": clean.get("source") or "helius",
        "is_callout": False,
    }


async def backfill_wallet(storage, client: HeliusClient, wallet: dict, *, days: int, archive_root: Path,
                          seen: set[tuple], launches: dict[str, int]) -> dict:
    address = wallet["wallet"]
    cutoff = now_ms() - days * DAY_MS
    cursor = wallet.get("backfill_before") or None
    report = {"wallet": address, "rows_in": 0, "rows_kept": 0, "rows_flagged": 0, "rows_dropped": 0, "reasons": {}, "pages": 0}
    while True:
        page = await client.transactions(address, before=cursor)
        report["pages"] += 1
        archive_page(archive_root, address, page)
        if not page:
            current = storage.get_latest("tracked_wallets", {"wallet": address}) or wallet
            storage.upsert("tracked_wallets", {**current, "wallet": address, "backfilled": True,
                                               "backfill_before": cursor, "ts_utc_ms": None, "local_ts": None})
            break
        candidates = []
        for tx in page:
            candidates.extend(parse_helius_tx(tx, address))
        kept, one = clean_rows(candidates, seen)
        attach_coin_age(kept, launches)
        report["rows_in"] += one["rows_in"]
        report["rows_kept"] += one["rows_kept"]
        report["rows_flagged"] += one["rows_flagged"]
        report["rows_dropped"] += one["rows_dropped"]
        for reason, count in one["reasons"].items():
            report["reasons"][reason] = report["reasons"].get(reason, 0) + count
        from rugstat.common.mcap10k import annotate_trade, stamp_coin

        for row in kept:
            coin = storage.get_latest("coins", {"mint": row["mint"]})
            annotate_trade(row, coin)
            if row.get("mcap_at_entry") is not None and row.get("block_utc_ms") is not None:
                stamp_coin(storage, row["mint"], row["mcap_at_entry"], row["block_utc_ms"])
            storage.upsert("whale_trades", _to_row(row))
        oldest = page[-1]
        cursor = oldest.get("signature")
        ts = oldest.get("timestamp")
        finished = (not ts) or int(float(ts) * 1000) < cutoff or len(page) < client.limit
        current = storage.get_latest("tracked_wallets", {"wallet": address}) or wallet
        storage.upsert("tracked_wallets", {**current, "wallet": address, "backfill_before": cursor,
                                           "backfilled": finished, "ts_utc_ms": None, "local_ts": None})
        wallet = {**current, "backfill_before": cursor, "backfilled": finished}
        if finished:
            break
    return report


def merge_reports(parts: list[dict], credits: int) -> dict:
    total = {"rows_in": 0, "rows_kept": 0, "rows_flagged": 0, "rows_dropped": 0, "reasons": {}, "wallets": len(parts),
             "credits_estimate": credits, "pages": 0}
    for part in parts:
        for key in ("rows_in", "rows_kept", "rows_flagged", "rows_dropped", "pages"):
            total[key] += part.get(key, 0)
        for reason, count in (part.get("reasons") or {}).items():
            total["reasons"][reason] = total["reasons"].get(reason, 0) + count
    return total


def write_status(path: Path, payload: dict) -> None:
    from rugstat.common.durable import atomic_write

    atomic_write(path, json.dumps(payload))


async def run_backfill_async(storage, client: HeliusClient, *, days: int = 30, wallet: str | None = None,
                             archive_root: Path | None = None) -> dict:
    cfg = load_config()
    archive_root = archive_root or (cfg.data_dir)
    wallets = tracked_wallets(storage, wallet)
    seen = known_keys(storage)
    launches = launches_of(storage)
    parts = []
    for item in wallets:
        parts.append(await backfill_wallet(storage, client, item, days=days, archive_root=archive_root,
                                           seen=seen, launches=launches))
    report = merge_reports(parts, client.calls * CREDITS_PER_CALL)
    report["finished_utc_ms"] = now_ms()
    report["days"] = days
    report["status"] = "done"
    write_status(cfg.data_dir / "status" / "backfill.json", report)
    return report


def run_backfill(days: int = 30, wallet: str | None = None, client: HeliusClient | None = None) -> dict:
    cfg = load_config()
    storage = open_storage("backfill")
    if client is None:
        client = HeliusClient(cfg.helius_api_key, rps=cfg.helius_rps)
    return asyncio.run(run_backfill_async(storage, client, days=days, wallet=wallet, archive_root=cfg.data_dir))


def print_report(report: dict) -> None:
    print(
        f"backfill wallets={report.get('wallets')} in={report.get('rows_in')} kept={report.get('rows_kept')} "
        f"flagged={report.get('rows_flagged')} dropped={report.get('rows_dropped')} "
        f"credits~{report.get('credits_estimate')} reasons={report.get('reasons')}"
    )
