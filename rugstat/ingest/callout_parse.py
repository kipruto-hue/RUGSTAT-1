"""Normalize a pump.fun Developer API callout. Missing fields stay missing."""
from __future__ import annotations

from datetime import datetime, timezone


def _num(value):
    if value is None or value == "":
        return None
    try:
        n = float(value)
    except (TypeError, ValueError):
        return None
    if n != n:
        return None
    return n


def _ms(value):
    if value is None or value == "":
        return None
    if isinstance(value, (int, float)):
        n = int(value)
        return n * 1000 if n < 10_000_000_000 else n
    text = str(value).strip()
    if text.isdigit():
        return _ms(int(text))
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except ValueError:
        return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return int(dt.timestamp() * 1000)


def feed_rows(payload) -> list:
    if payload is None:
        return []
    if isinstance(payload, list):
        return payload
    if not isinstance(payload, dict):
        return []
    for key in ("data", "items", "callouts", "feed", "results", "cards"):
        if isinstance(payload.get(key), list):
            return payload[key]
    return []


def normalize_callout(raw: dict) -> dict | None:
    if not isinstance(raw, dict):
        return None
    item = raw.get("callout") if isinstance(raw.get("callout"), dict) else raw
    author = item.get("author") or item.get("user") or {}
    if isinstance(author, str):
        author = {"username": author}
    if not isinstance(author, dict):
        author = {}
    coin = item.get("coin") or item.get("token") or {}
    if isinstance(coin, str):
        coin = {"mint": coin}
    if not isinstance(coin, dict):
        coin = {}
    source_id = item.get("calloutId") or item.get("id") or raw.get("calloutId")
    mint = item.get("mint") or item.get("coinMint") or coin.get("mint") or coin.get("address")
    if not source_id or not mint:
        return None
    position = item.get("position") if isinstance(item.get("position"), dict) else {}
    return {
        "source": "pumpfun_api",
        "source_id": str(source_id),
        "poster_wallet": author.get("wallet") or author.get("address") or item.get("wallet"),
        "poster_user_id": author.get("userId") or author.get("id") or item.get("userId"),
        "author": author.get("username") or author.get("name") or author.get("handle"),
        "mint": mint,
        "text": item.get("text") or item.get("thesis"),
        "posted_utc_ms": _ms(item.get("createdAt") or item.get("timestamp") or item.get("postedAt") or item.get("created_at")),
        "position_usd": _num(item.get("costBasisUsd") or item.get("positionUsd") or position.get("costBasisUsd") or position.get("usd")),
        "profit_multiple": _num(item.get("multiple") or item.get("currentMultiple") or item.get("profitMultiple")),
        "profit_usd": _num(item.get("pnlUsd") or item.get("profitUsd") or item.get("pnl")),
    }
