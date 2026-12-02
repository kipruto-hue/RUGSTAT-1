"""Alert feed: local RUGSTAT events plus an optional JSONL file on the private `feed` branch.

No token is required. Local events still show. Remote lines that are not objects are skipped.
"""
from __future__ import annotations

import json
import os
from pathlib import Path

FIELDS = ("ts", "source", "title", "body", "links", "tickers", "mint")


def parse_jsonl(text: str) -> list[dict]:
    rows = []
    for line in (text or "").splitlines():
        line = line.strip()
        if not line:
            continue
        try:
            raw = json.loads(line)
        except ValueError:
            continue
        if not isinstance(raw, dict):
            continue
        rows.append({
            "ts": int(raw.get("ts") or 0),
            "source": raw.get("source") or "external",
            "title": raw.get("title") or "",
            "body": raw.get("body") or "",
            "links": raw.get("links") or [],
            "tickers": raw.get("tickers") or [],
            "mint": raw.get("mint"),
        })
    return rows


def local_events(storage, *, limit: int = 80) -> list[dict]:
    events = []
    for alert in storage.latest_all("alerts")[-limit:]:
        payload = alert.get("payload") or {}
        events.append({
            "ts": int(alert.get("ts_utc_ms") or 0),
            "source": "rugstat",
            "title": f"Score {payload.get('score')}",
            "body": payload.get("tier") or "",
            "links": [],
            "tickers": [],
            "mint": alert.get("mint"),
        })
    for sig in storage.latest_all("exit_signals")[-limit:]:
        events.append({
            "ts": int(sig.get("ts_utc_ms") or 0),
            "source": "rugstat",
            "title": f"Exit {sig.get('reason')}",
            "body": sig.get("position_kind") or "",
            "links": [],
            "tickers": [],
            "mint": sig.get("mint"),
        })
    for trade in storage.latest_all("paper_trades")[-limit:]:
        if trade.get("side") != "long":
            continue
        title = "Paper buy" if trade.get("status") == "open" else f"Paper exit {trade.get('exit_reason') or ''}"
        why = trade.get("why") or (trade.get("fee_breakdown") or {}).get("why") or (trade.get("sizing") or {}).get("why") or ""
        events.append({
            "ts": int(trade.get("exit_utc_ms") or trade.get("entry_utc_ms") or trade.get("ts_utc_ms") or 0),
            "source": "rugstat",
            "title": title.strip(),
            "body": why,
            "links": [],
            "tickers": [],
            "mint": trade.get("mint"),
        })
    for rej in storage.latest_all("entry_rejections")[-limit:]:
        events.append({
            "ts": int(rej.get("ts_utc_ms") or 0),
            "source": "rejected",
            "title": f"Rejected {rej.get('reason') or ''}".strip(),
            "body": rej.get("why") or "",
            "links": [],
            "tickers": [],
            "mint": rej.get("mint"),
        })
    return events


def fetch_remote_text(repo_dir: Path, *, token: str = "", run=None) -> str:
    """Read feed/alerts.jsonl from the feed branch. `run` injects a fake git/API result in tests."""
    if run is not None:
        return run() or ""
    shown = ""
    try:
        import subprocess
        proc = subprocess.run(
            ["git", "show", "origin/feed:feed/alerts.jsonl"],
            cwd=str(repo_dir), capture_output=True, text=True, timeout=20,
        )
        if proc.returncode == 0:
            shown = proc.stdout
    except (OSError, subprocess.TimeoutExpired):
        shown = ""
    if shown or not token:
        return shown
    return ""


def merged_feed(storage, remote_text: str = "") -> list[dict]:
    rows = local_events(storage) + parse_jsonl(remote_text)
    rows.sort(key=lambda row: row.get("ts") or 0, reverse=True)
    return rows[:200]


def token_from_env() -> str:
    return os.environ.get("GITHUB_TOKEN", "").strip()
