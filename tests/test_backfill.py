"""Helius backfill and the live parser. Fixtures only — no network."""
import json
from pathlib import Path

import pytest

from rugstat.backfill.clean import clean_rows
from rugstat.backfill.client import CREDITS_PER_CALL, HeliusClient
from rugstat.backfill.parse import parse_helius_tx, parse_pumpportal
from rugstat.backfill.rounds import build_rounds, wallet_stats
from rugstat.backfill.runner import run_backfill_async
from rugstat.common.config import extract_helius_key
from rugstat.storage.csv_backend import CsvStorage
from rugstat.tracker.live import ingest_messages

FIX = Path(__file__).parent / "fixtures"
WALLET = "WALLET1"
MINT = "MINT1aaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaaa"


def test_extracts_key_from_pasted_url():
    assert extract_helius_key("abc123") == "abc123"
    url = "https://api-mainnet.helius-rpc.com/v0/addresses/X/transactions?api-key=secret-key&limit=100"
    assert extract_helius_key(url) == "secret-key"
    assert "secret-key" not in url.split("api-key=")[0]


def test_parse_fixture_flags_and_drops():
    page = json.loads((FIX / "helius_swap.json").read_text(encoding="utf-8"))
    candidates = []
    for tx in page:
        candidates.extend(parse_helius_tx(tx, WALLET))
    kept, report = clean_rows(candidates)
    assert report["rows_dropped"] >= 2
    assert "failed" in report["reasons"]
    buys = [r for r in kept if r["signature"] == "sig-buy-1"]
    assert len(buys) == 1
    assert buys[0]["side"] == "buy"
    assert buys[0]["venue"] == "bonding_curve"
    assert buys[0]["token_amount"] == pytest.approx(1.0)
    assert buys[0]["sol_amount"] == pytest.approx(0.5)
    assert buys[0]["price_sol"] == pytest.approx(0.5)
    assert buys[0]["slot"] == 250
    assert buys[0]["quality"] == "ok"
    flagged = [r for r in kept if r["quality"] == "flagged"]
    assert len(flagged) == 2
    assert {r["mint"][:5] for r in flagged} == {"MINTA", "MINTB"}
    again, second = clean_rows(candidates, {(r["signature"], r["wallet"], r["mint"]) for r in kept})
    assert again == []
    assert second["reasons"]["duplicate"] >= 1


def test_missing_price_stays_null_and_pumpportal():
    msg = json.loads((FIX / "pumpportal_account.json").read_text(encoding="utf-8"))
    row = parse_pumpportal(msg)
    assert row["venue"] == "bonding_curve"
    assert row["fees_sol"] is None and row["slot"] is None
    assert row["price_sol"] == pytest.approx(0.4 / 250)
    empty = parse_pumpportal({"txType": "create"})
    assert empty is None


def test_partial_rounds_and_stats():
    trades = [
        {"wallet": "W", "mint": "M", "side": "buy", "token_amount": 100, "sol_amount": 1.0,
         "block_utc_ms": 0, "mcap_at_trade_usd": 10_000, "price_sol": 0.01, "coin_age_s": 30, "signature": "b"},
        {"wallet": "W", "mint": "M", "side": "sell", "token_amount": 40, "sol_amount": 0.8,
         "block_utc_ms": 10_000, "mcap_at_trade_usd": 20_000, "price_sol": 0.02, "signature": "s1"},
        {"wallet": "W", "mint": "M", "side": "sell", "token_amount": 60, "sol_amount": 1.5,
         "block_utc_ms": 20_000, "mcap_at_trade_usd": 25_000, "price_sol": 0.025, "signature": "s2"},
    ]
    rounds = build_rounds(trades)
    assert len(rounds) == 2
    assert rounds[0]["partial"] is True
    assert rounds[0]["multiple"] == pytest.approx(2.0)
    assert rounds[0]["entry_age_s"] == 30
    assert rounds[1]["pnl_sol"] == pytest.approx(1.5 - 0.6)
    stats = wallet_stats(rounds)
    assert stats["n"] == 2
    assert stats["win_rate"] == 1
    assert stats["avg_entry_age_s"] == 30
    assert wallet_stats([])["n"] == 0
    assert wallet_stats([])["win_rate"] is None


def test_pager_backs_off_and_resumes(tmp_path, monkeypatch):
    monkeypatch.setattr("rugstat.backfill.runner.now_ms", lambda: 1_700_003_000_000)
    monkeypatch.setattr("rugstat.backfill.runner.load_config", lambda: type("C", (), {"data_dir": tmp_path})())
    page = json.loads((FIX / "helius_swap.json").read_text(encoding="utf-8"))
    calls = {"n": 0}

    async def get(url):
        calls["n"] += 1
        assert "api-key=fixture-key" in url
        if calls["n"] == 1:
            return 429, ""
        assert "before=already" in url
        return 200, json.dumps(page)

    async def sleep(_seconds):
        return None

    client = HeliusClient("fixture-key", rps=5, get=get, sleep=sleep, limit=100)
    storage = CsvStorage("admin", tmp_path / "csv")
    storage.upsert("tracked_wallets", {"wallet": WALLET, "active": True, "backfill_before": "already"})
    storage.upsert("coins", {"mint": MINT, "launch_utc_ms": 1_700_000_000_000})

    import asyncio
    report = asyncio.run(run_backfill_async(storage, client, days=30, archive_root=tmp_path))
    assert calls["n"] == 2
    assert client.pace.backoff == 0 or client.pace.waits
    assert report["credits_estimate"] == 2 * CREDITS_PER_CALL
    assert report["rows_kept"] >= 1
    stored = storage.latest_all("whale_trades")
    buy = next(r for r in stored if r["signature"] == "sig-buy-1")
    assert buy["coin_age_s"] == 1800
    assert buy["quality"] == "ok"
    assert (tmp_path / "helius_raw" / WALLET / "sig-buy-1.json").exists()
    cursor = storage.get_latest("tracked_wallets", {"wallet": WALLET})
    assert cursor["backfill_before"]
    assert "fixture-key" not in (tmp_path / "status" / "backfill.json").read_text(encoding="utf-8")


def test_live_ingest_writes_same_table(tmp_path):
    storage = CsvStorage("admin", tmp_path / "csv")
    storage.upsert("coins", {"mint": MINT, "launch_utc_ms": 1_700_000_000_000})
    msg = json.loads((FIX / "pumpportal_account.json").read_text(encoding="utf-8"))
    msg["block_utc_ms"] = 1_700_000_060_000
    report = ingest_messages(storage, [msg, msg])
    assert report["rows_kept"] == 1
    assert report["reasons"].get("duplicate") == 1
    row = storage.latest_all("whale_trades")[0]
    assert row["source"] == "pumpportal_account"
    assert row["coin_age_s"] == 60
    assert row["venue"] == "bonding_curve"
