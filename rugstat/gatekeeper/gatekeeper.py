"""Gatekeeper (P7 live path). Writes only order_requests.

Forwards an alert as a BUY order_request only when every live lock holds:
  gate_status.all_passed (>= 200 paper trades) AND control.live_enabled AND a fresh dashboard
  confirmation (24 h) AND live_size_sol > 0 AND live_size_sol <= max.
Exit signals for open LIVE positions become SELL order_requests (selling is always allowed so
positions can be unwound). The Rust trader re-checks the same locks independently.
"""
from __future__ import annotations

import asyncio
import logging

from rugstat.common.config import load_config
from rugstat.common.control import Controls
from rugstat.common.ids import uuid7
from rugstat.common.time import now_ms
from rugstat.storage.base import open_storage

log = logging.getLogger("rugstat.gatekeeper")


def live_lock(ctl: dict, gate: dict | None, now: int, cfg=None) -> tuple[bool, list[str]]:
    cfg = cfg or load_config()
    why = []
    min_n = cfg.get("grader.min_trades_live", 200)
    if not gate or not gate.get("all_passed"):
        why.append("paper gates not passed")
    if not gate or (gate.get("paper_trades_n") or 0) < min_n:
        why.append(f"fewer than {min_n} paper trades")
    progress = ((gate or {}).get("detail") or {}).get("progress") or {}
    min_closed = int(cfg.get("live.min_closed_trades", 50))
    min_wr = float(cfg.get("live.min_win_rate", 0.55))
    closed_n = int(progress.get("n") or 0)
    win_rate = progress.get("win_rate")
    net = progress.get("net_pnl_sol")
    if closed_n < min_closed:
        why.append(f"fewer than {min_closed} closed longs for the win-rate gate ({closed_n})")
    elif win_rate is None or float(win_rate) < min_wr:
        shown = "n/a" if win_rate is None else f"{float(win_rate) * 100:.1f}%"
        why.append(f"win rate {shown} is below {min_wr * 100:.0f}%")
    if net is None or float(net) <= 0:
        why.append("net P&L after fees is not positive")
    if not ctl.get("live_enabled"):
        why.append("live_enabled is false")
    conf = int(ctl.get("live_confirmed_utc_ms") or 0)
    if not conf or now - conf > cfg.get("live.confirm_valid_h", 24) * 3600_000:
        why.append("no fresh dashboard confirmation")
    size = float(ctl.get("live_size_sol") or 0)
    mx = min(float(ctl.get("live_max_size_sol") or 0), float(cfg.get("live.max_size_sol", 0.25)))
    if size <= 0:
        why.append("live_size_sol is 0 (locked)")
    elif size > mx:
        why.append(f"live_size_sol {size} > max {mx}")
    return (not why, why)


class Gatekeeper:
    def __init__(self, storage=None, cfg=None):
        self.cfg = cfg or load_config()
        self.st = storage or open_storage("gatekeeper")
        self.ctl = Controls(self.st)
        self.done: set[str] = set()
        self.stats = {"forwarded": 0, "blocked": 0, "sells": 0}

    def gate(self) -> dict | None:
        rows = self.st.latest_all("gate_status")
        return max(rows, key=lambda r: r["ts_utc_ms"]) if rows else None

    def on_alert(self, a: dict, now: int | None = None) -> dict | None:
        now = now or now_ms()
        if a["alert_id"] in self.done:
            return None
        self.done.add(a["alert_id"])
        ctl = self.ctl.all()
        if ctl.get("paused"):
            self.stats["blocked"] += 1
            return None
        ok, why = live_lock(ctl, self.gate(), now, self.cfg)
        if not ok:
            self.stats["blocked"] += 1
            return None
        if any(t["mint"] == a["mint"] and t.get("status") in ("open", "simulated") for t in self.st.latest_all("live_trades")):
            return None
        g = self.gate()
        payload = {"schema": "order_request.v1", "order_id": None, "mint": a["mint"], "action": "buy",
                   "amount_sol": float(ctl.get("live_size_sol")), "alert_id": a["alert_id"],
                   "score": (a.get("payload") or {}).get("score"),
                   "gate_snapshot": {"all_passed": g["all_passed"], "paper_trades_n": g["paper_trades_n"], "checked_utc_ms": now}}
        oid = uuid7()
        payload["order_id"] = oid
        row = self.st.publish("order_requests", {"order_id": oid, "mint": a["mint"], "action": "buy", "payload": payload,
                                                 "status": "new"})
        self.stats["forwarded"] += 1
        log.info("ORDER REQUEST buy %s %.4f SOL", a["mint"], payload["amount_sol"])
        return row

    def on_exit(self, s: dict) -> dict | None:
        if s.get("position_kind") != "live" or s["signal_id"] in self.done:
            return None
        self.done.add(s["signal_id"])
        frac = float((s.get("payload") or {}).get("sell_frac", 1.0))
        oid = uuid7()
        payload = {"schema": "order_request.v1", "order_id": oid, "mint": s["mint"], "action": "sell",
                   "sell_pct": round(frac * 100, 2), "reason": s.get("reason"), "position_id": s.get("position_id")}
        self.stats["sells"] += 1
        return self.st.publish("order_requests", {"order_id": oid, "mint": s["mint"], "action": "sell",
                                                  "payload": payload, "status": "new"})

    def kill_all(self) -> int:
        """Kill switch for live: sell every open live position."""
        n = 0
        for t in self.st.latest_all("live_trades"):
            if t.get("status") == "open":
                oid = uuid7()
                self.st.publish("order_requests", {"order_id": oid, "mint": t["mint"], "action": "sell", "status": "new",
                                                   "payload": {"schema": "order_request.v1", "order_id": oid, "mint": t["mint"],
                                                               "action": "sell", "sell_pct": 100, "reason": "kill_switch"}})
                n += 1
        return n

    async def run(self):
        import json
        start = now_ms() - 60_000

        async def alerts():
            async for a in self.st.subscribe("alerts", since_utc_ms=start):
                self.on_alert(a)

        async def exits():
            async for s in self.st.subscribe("exit_signals", since_utc_ms=start):
                self.on_exit(s)

        async def beat():
            was_paused = False
            while True:
                ctl = self.ctl.all()
                if ctl.get("paused") and not was_paused:
                    self.kill_all()
                was_paused = bool(ctl.get("paused"))
                ok, why = live_lock(ctl, self.gate(), now_ms(), self.cfg)
                p = self.cfg.data_dir / "status"
                p.mkdir(parents=True, exist_ok=True)
                (p / "gatekeeper.json").write_text(json.dumps({"ts": now_ms(), "live_unlocked": ok, "locks": why,
                                                               **self.stats}), encoding="utf-8")
                await asyncio.sleep(5)

        await asyncio.gather(alerts(), exits(), beat())


def main():
    from rugstat.common.logs import setup

    setup("gatekeeper")
    asyncio.run(Gatekeeper().run())
