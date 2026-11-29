"""Paper account: USD cash that survives restarts.

The file is only created once. Later opens resume the saved cash. $1,000 comes
back only from reset(), which archives the previous run first.
"""
from __future__ import annotations

import json
from pathlib import Path

from rugstat.common.durable import atomic_write
from rugstat.common.time import now_ms


class PaperAccount:
    def __init__(self, path: Path, starting_usd: float, run_id: str):
        self.path = Path(path)
        self.starting_usd = float(starting_usd)
        self.run_id = run_id
        self.state = self._load()

    def _fresh(self, run_id: str, starting: float) -> dict:
        return {
            "run_id": run_id,
            "starting_balance_usd": starting,
            "cash_usd": starting,
            "equity_curve": [],
            "day": None,
            "day_start_equity_usd": starting,
            "started_utc_ms": now_ms(),
        }

    def _load(self) -> dict:
        if self.path.exists():
            return json.loads(self.path.read_text(encoding="utf-8"))
        state = self._fresh(self.run_id, self.starting_usd)
        self.state = state
        self.save()
        return state

    def save(self) -> None:
        atomic_write(self.path, json.dumps(self.state))

    @property
    def cash_usd(self) -> float:
        return float(self.state.get("cash_usd") or 0)

    def can_afford(self, usd: float) -> bool:
        return usd >= 0 and self.cash_usd + 1e-9 >= usd

    def debit(self, usd: float) -> None:
        self.state["cash_usd"] = self.cash_usd - float(usd)
        self.save()

    def credit(self, usd: float) -> None:
        self.state["cash_usd"] = self.cash_usd + float(usd)
        self.save()

    def mark(self, positions_usd: float, day: str | None = None) -> dict:
        equity = self.cash_usd + float(positions_usd)
        if day and self.state.get("day") != day:
            self.state["day"] = day
            self.state["day_start_equity_usd"] = equity
        start = float(self.state.get("starting_balance_usd") or self.starting_usd)
        roi = (equity - start) / start if start else None
        curve = list(self.state.get("equity_curve") or [])
        curve.append({"ts": now_ms(), "cash_usd": self.cash_usd, "positions_usd": float(positions_usd),
                      "equity_usd": equity})
        self.state["equity_curve"] = curve[-2000:]
        self.save()
        day_start = self.state.get("day_start_equity_usd")
        return {"cash_usd": self.cash_usd, "positions_usd": float(positions_usd), "equity_usd": equity,
                "roi": roi, "starting_usd": start,
                "day_pnl_usd": None if day_start is None else equity - float(day_start)}

    def reset(self, new_run_id: str, starting_usd: float) -> Path | None:
        archived = None
        if self.path.exists():
            folder = self.path.parent / "paper_account_archive"
            folder.mkdir(parents=True, exist_ok=True)
            archived = folder / f"{self.state.get('run_id', 'run')}-{now_ms()}.json"
            atomic_write(archived, json.dumps(self.state))
        self.starting_usd = float(starting_usd)
        self.run_id = new_run_id
        self.state = self._fresh(new_run_id, self.starting_usd)
        self.save()
        return archived
