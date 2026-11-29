"""Helius free-tier credit plan. The monthly ceiling is 1,000,000 credits.

Signature polls are 1 credit. An enhanced transaction page is 100. A reserve is
held for the 30-day backfill. The poll gap slows down so the plan stays inside
the ceiling for the wallet count being rotated.
"""
from __future__ import annotations

import json
from datetime import datetime, timezone
from pathlib import Path

from rugstat.common.durable import atomic_write
from rugstat.common.time import now_ms

MONTH_S = 30 * 24 * 3600
RPC_CREDIT = 1
ENHANCED_CREDIT = 100


def credit_plan(n_wallets: int, wallet_poll_s: float = 20, *, monthly: float = 1_000_000,
                reserve: float = 250_000, enhanced_share: float = 0.5) -> dict:
    """One signature poll per gap, rotating through the wallets. Enhanced calls are a cap, not a forecast."""
    n = max(int(n_wallets or 0), 1)
    monthly = float(monthly)
    reserve = min(float(reserve), monthly)
    live = monthly - reserve
    sig_budget = live * (1.0 - enhanced_share)
    polls = sig_budget / RPC_CREDIT if sig_budget > 0 else 0
    min_gap = (MONTH_S / polls) if polls else float(MONTH_S)
    gap = max(float(wallet_poll_s or 0), min_gap)
    sig_credits = MONTH_S / gap * RPC_CREDIT
    enhanced_credits = max(0.0, live - sig_credits)
    enhanced_calls = enhanced_credits / ENHANCED_CREDIT
    total = sig_credits + enhanced_credits + reserve
    return {
        "wallets": int(n_wallets or 0),
        "gap_s": round(gap, 3),
        "rotation_s": round(gap * n, 1),
        "signature_credits_month": round(sig_credits),
        "enhanced_credits_month": round(enhanced_credits),
        "enhanced_calls_month": int(enhanced_calls),
        "enhanced_per_day": max(1, int(enhanced_calls / 30)) if enhanced_calls else 0,
        "backfill_reserve": round(reserve),
        "monthly_budget": round(monthly),
        "total_credits_month": round(total),
        "within_budget": total <= monthly + 1,
        "account_trades": False,
    }


def month_key(ms: int | None = None) -> str:
    return datetime.fromtimestamp((ms or now_ms()) / 1000, timezone.utc).strftime("%Y-%m")


class CreditLedger:
    """Spent credits for the current UTC month. Refuses a call that would pass the ceiling."""

    def __init__(self, path: Path, monthly: float = 1_000_000):
        self.path = Path(path)
        self.monthly = float(monthly)
        self.state = self._load()

    def _load(self) -> dict:
        if self.path.exists():
            try:
                data = json.loads(self.path.read_text(encoding="utf-8"))
            except ValueError:
                data = {}
        else:
            data = {}
        if data.get("month") != month_key():
            data = {"month": month_key(), "spent": 0, "signature": 0, "enhanced": 0,
                    "enhanced_today": 0, "day": month_key()[:0]}
        data.setdefault("spent", 0)
        data.setdefault("signature", 0)
        data.setdefault("enhanced", 0)
        data.setdefault("enhanced_today", 0)
        data.setdefault("day", "")
        return data

    def _roll_day(self) -> None:
        day = datetime.fromtimestamp(now_ms() / 1000, timezone.utc).strftime("%Y-%m-%d")
        if self.state.get("day") != day:
            self.state["day"] = day
            self.state["enhanced_today"] = 0

    def allow(self, cost: float, kind: str = "enhanced", per_day: int | None = None) -> bool:
        self._roll_day()
        if float(self.state.get("spent") or 0) + cost > self.monthly:
            return False
        if kind == "enhanced" and per_day is not None and int(self.state.get("enhanced_today") or 0) >= int(per_day):
            return False
        return True

    def charge(self, cost: float, kind: str) -> None:
        self._roll_day()
        self.state["spent"] = float(self.state.get("spent") or 0) + float(cost)
        self.state[kind] = float(self.state.get(kind) or 0) + float(cost)
        if kind == "enhanced":
            self.state["enhanced_today"] = int(self.state.get("enhanced_today") or 0) + 1
        self.path.parent.mkdir(parents=True, exist_ok=True)
        atomic_write(self.path, json.dumps(self.state))

    @property
    def spent(self) -> float:
        return float(self.state.get("spent") or 0)
