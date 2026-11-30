"""Helius Parsed Events probe. Enhanced Transactions stays the fallback parser.

Parsed Events is documented at 10 credits per 100 transactions on the free plan.
If the endpoint is missing or refused, callers keep the enhanced (100-credit) path.
"""
from __future__ import annotations

import json
from pathlib import Path

PARSED_HISTORY = "https://api-mainnet.helius-rpc.com/v1/parsed-events/transaction-history"
PARSED_STREAM = "wss://atlas-mainnet.helius-rpc.com"


def interpret_probe(status: int, body: str = "") -> dict:
    """Turn one HTTP result into a capability flag. No network here."""
    text = (body or "").lower()
    unavailable = status in (401, 403, 404, 410) or "not found" in text or "upgrade" in text or "not available" in text
    if status == 200 and not unavailable:
        return {"parsed_events": True, "parser": "parsed_events_v1", "note": "parsed events accepted"}
    return {
        "parsed_events": False,
        "parser": "enhanced_v0",
        "note": "Parsed Events is not available on this key; falling back to Enhanced Transactions",
        "status": status,
    }


def select_tracker_mode(preferred: str, capabilities: dict | None) -> tuple[str, str | None]:
    """Stream only after verify-helius has seen Parsed Streams. Otherwise poll and say why."""
    caps = capabilities or {}
    if preferred == "poll":
        return "poll", None
    if caps.get("parsed_streams") is True and caps.get("parsed_events") is True:
        return "stream", None
    if caps.get("parsed_streams") is False or caps.get("parsed_events") is False:
        return "poll", "Parsed Streams are not available on the free tier; using Helius signature polling"
    return "poll", "Parsed Streams have not been verified; using Helius signature polling until rugstat verify-helius"


def write_capabilities(path: Path, payload: dict) -> None:
    from rugstat.common.durable import atomic_write
    path.parent.mkdir(parents=True, exist_ok=True)
    atomic_write(path, json.dumps(payload))


def load_capabilities(path: Path) -> dict:
    if not path.exists():
        return {}
    try:
        return json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        return {}
