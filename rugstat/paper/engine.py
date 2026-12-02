"""Test Engine - isolated paper trading process.

* Receives the same alerts live would (alerts channel).
* Simulates fills with fees, slippage, latency and failed fills.
* Writes ONLY paper_trades. Imports nothing that can place an order (tested).
"""
from __future__ import annotations

import asyncio
import logging
import random

from pathlib import Path

from rugstat.common.config import load_config
from rugstat.common.control import Controls
from rugstat.common.ids import uuid7
from rugstat.common.time import local_day, now_ms
from rugstat.paper import fees as F
from rugstat.paper.account import PaperAccount
from rugstat.paper import killswitch
from rugstat.paper.market import first_price_after, latest_price
from rugstat.paper.sizing import conviction_size
from rugstat.storage.base import open_storage

log = logging.getLogger("rugstat.paper")


class PaperEngine:
    def __init__(self, storage=None, cfg=None, rng: random.Random | None = None):
        self.cfg = cfg or load_config()
        self.st = storage or open_storage("paper")
        self.ctl = Controls(self.st)
        self.fees = self.cfg.get("fees", {})
        self.rng = rng or random.Random()
        self.killed, self.kill_reason = False, ""
        self.handled_signals: set[str] = set()
        self.handled_alerts: set[str] = set()
        self.stats = {"alerts": 0, "opened": 0, "closed": 0, "failed_fills": 0, "skipped": 0, "shorts": 0}

    # ---------------------------------------------------------------- state
    def trades(self) -> list[dict]:
        return self.st.latest_all("paper_trades")

    def run_id(self) -> str:
        path = self.account_path()
        if path.exists():
            try:
                import json
                rid = json.loads(path.read_text(encoding="utf-8")).get("run_id")
                if rid:
                    return str(rid)
            except (OSError, ValueError):
                pass
        return self.ctl.get("engine_run_id", "run-0001")

    def open_positions(self, side: str | None = "long") -> list[dict]:
        rid = self.run_id()
        return [t for t in self.trades() if t.get("status") == "open" and t.get("engine_run_id") == rid
                and (side is None or t.get("side") == side)]

    def account_path(self) -> Path:
        if hasattr(self.st, "root"):
            return Path(self.st.root).parent / "paper_account.json"
        return self.cfg.data_dir / "paper_account.json"

    def sol_usd(self) -> float | None:
        rows = self.st.latest_all("sol_prices")
        rows = [r for r in rows if r.get("sol_usd")]
        if not rows:
            return None
        rows.sort(key=lambda r: r.get("ts_utc_ms") or 0)
        return float(rows[-1]["sol_usd"])

    def starting_usd(self) -> float:
        return float(self.ctl.get("paper_starting_balance_usd", self.cfg.get("paper.starting_balance_usd", 1000)))

    def account(self) -> PaperAccount:
        acct = getattr(self, "_acct", None)
        if acct is None:
            acct = self._acct = PaperAccount(self.account_path(), self.starting_usd(), self.run_id())
        return acct

    def positions_usd(self, sol_usd: float) -> float:
        total = 0.0
        now = now_ms()
        for t in self.open_positions():
            plan = t.get("exit_plan") or {}
            frac = float(t.get("remaining_frac") or 0)
            cost = float(t.get("size_sol") or 0) * frac * sol_usd
            mark = latest_price(self.st, t["mint"], now - 3600_000)
            left = float(plan.get("tokens_left") or 0)
            if mark and mark.get("price_sol") and left > 0:
                total += left * float(mark["price_sol"]) * sol_usd
            else:
                total += cost
        return total

    def equity(self) -> float:
        """SOL equity. Uses the USD account when a logged SOL price exists, else the legacy bankroll."""
        sol = self.sol_usd()
        if sol and self.account_path().exists():
            return self.account().cash_usd / sol + self.positions_usd(sol) / sol
        rid = self.run_id()
        bank = float(self.ctl.get("paper_bankroll_sol", 1.4))
        return bank + sum(t.get("pnl_sol_after_fees") or 0 for t in self.trades()
                          if t.get("engine_run_id") == rid and t.get("status") == "closed" and t.get("side") == "long")

    def size(self) -> float:
        c = self.ctl.all()
        sol = self.sol_usd()
        if c.get("sizing_mode") == "auto" and sol and self.account_path().exists():
            equity_usd = self.account().cash_usd + self.positions_usd(sol)
            size_usd = min(float(c.get("auto_max_sol", 0.5)) * sol, equity_usd * float(c.get("auto_pct_of_equity", 0.05)))
            return round(size_usd / sol, 4) if sol else 0.0
        if c.get("sizing_mode") == "auto":
            return round(min(float(c.get("auto_max_sol", 0.5)), self.equity() * float(c.get("auto_pct_of_equity", 0.05))), 4)
        return float(c.get("paper_size_sol", self.cfg.get("paper.position_size_sol", 0.14)))

    def _traders(self, wallets: list) -> list[dict]:
        profiles = {}
        for p in self.st.latest_all("whale_profiles"):
            w = p.get("wallet")
            if w and (w not in profiles or (p.get("as_of_date") or "") > (profiles[w].get("as_of_date") or "")):
                profiles[w] = p
        out = []
        for w in wallets or []:
            if isinstance(w, dict):
                out.append(w)
                continue
            p = profiles.get(w) or {}
            out.append({"wallet": w, "win_rate": p.get("win_rate_after_fees"),
                        "closes_30d": p.get("closed_positions_30d"), "category": p.get("category")})
        return out

    def _open_exposure_usd(self, sol: float | None) -> float:
        total = 0.0
        for t in self.open_positions():
            plan = t.get("exit_plan") or {}
            px = plan.get("sol_usd") or sol
            if not px:
                continue
            total += float(t.get("size_sol") or 0) * float(t.get("remaining_frac") or 1) * float(px)
        return total

    def _entry_size(self, payload: dict, price: dict, sol: float | None) -> tuple[float, dict]:
        mode = self.ctl.get("sizing_mode") or self.cfg.get("paper.sizing_mode", "conviction")
        if mode != "conviction":
            size = self.size()
            return size, {"mode": mode, "size_sol": size}
        equity = self.starting_usd()
        if sol and self.account_path().exists():
            equity = self.account().cash_usd + self.positions_usd(sol)
        mcap = price.get("mcap_usd")
        holding = bool(payload.get("holding_above_10k")) or (mcap is not None and float(mcap) >= 10000)
        clusters = int(payload.get("confluence_clusters") or 0)
        conf_mult = 1.2 if clusters >= 3 else 1.1 if clusters >= 2 else 1.0
        avg_entry = payload.get("tracked_avg_entry_mcap")
        chase_mult = 0.5 if avg_entry and mcap and float(mcap) > 1.5 * float(avg_entry) else 1.0
        breakdown = conviction_size(
            score=float(payload.get("score") or 0),
            equity_usd=equity,
            sol_usd=sol,
            liquidity_usd=price.get("liquidity_usd") if price.get("liquidity_usd") is not None else (payload.get("market") or {}).get("liquidity_usd"),
            open_exposure_usd=self._open_exposure_usd(sol),
            traders=self._traders(payload.get("trigger_wallets") or []),
            rule_values=payload.get("rule_values") or {},
            holding_above_10k=holding,
            max_single_pct=float(self.ctl.get("paper_max_single_trade_pct", self.cfg.get("paper.max_single_trade_pct", 15))),
            max_total_pct=float(self.ctl.get("paper_max_total_exposure_pct", self.cfg.get("paper.max_total_exposure_pct", 50))),
            max_liquidity_pct=float(self.ctl.get("paper_max_liquidity_pct", self.cfg.get("paper.max_liquidity_pct", 2))),
            confluence_mult=conf_mult,
            chase_mult=chase_mult,
        )
        from rugstat.ml.infer import shadow_decision
        shadow = shadow_decision(payload.get("ml_prob"), buy_prob=float(self.cfg.get("ml.buy_prob", 0.55)))
        breakdown.update(shadow)
        breakdown["ml_mode"] = self.cfg.get("ml.mode", "shadow")
        mode = breakdown["ml_mode"]
        if mode == "assist" and shadow.get("ml_prob") is not None and sol and breakdown.get("size_sol"):
            scaled = float(breakdown["size_sol"]) * (0.7 + 0.6 * float(shadow["ml_prob"]))
            single = float(self.ctl.get("paper_max_single_trade_pct", self.cfg.get("paper.max_single_trade_pct", 15))) / 100
            equity = float(breakdown.get("equity_usd") or 0)
            cap = (equity * single / float(sol)) if sol else scaled
            room = float(breakdown.get("exposure_room_usd") or 0) / float(sol)
            breakdown["size_sol"] = round(max(0.0, min(scaled, cap, room)), 6)
            breakdown["size_usd"] = round(breakdown["size_sol"] * float(sol), 2)
        if mode == "primary" and shadow.get("ml_prob") is not None and shadow.get("shadow_would_buy") is False:
            breakdown["size_sol"] = 0.0
            breakdown["binding"] = "ml_primary"
        return float(breakdown.get("size_sol") or 0), breakdown

    def _usd_blocked(self, size_sol: float, sol: float) -> str | None:
        acct = self.account()
        cost = size_sol * sol
        if not acct.can_afford(cost):
            return "insufficient_cash"
        if not self.ctl.get("daily_loss_limit_enabled"):
            return None
        snap = acct.mark(self.positions_usd(sol), local_day(now_ms()))
        start = float(acct.state.get("day_start_equity_usd") or snap["starting_usd"])
        limit = start * float(self.ctl.get("daily_loss_limit_pct", 20)) / 100
        day_pnl = snap["equity_usd"] - start
        if day_pnl <= -limit:
            return "daily_loss_limit"
        return None

    def _archive_run(self, reason: str) -> None:
        import json
        from rugstat.common.durable import atomic_write

        sol = self.sol_usd()
        acct = self.account()
        rid = acct.state.get("run_id") or self.run_id()
        closed = [t for t in self.trades() if t.get("engine_run_id") == rid and t.get("status") == "closed" and t.get("side") == "long"]
        wins = sum(1 for t in closed if (t.get("pnl_sol_after_fees") or 0) > 0)
        snap = acct.mark(self.positions_usd(sol) if sol else 0.0, local_day(now_ms())) if sol else None
        equity = snap["equity_usd"] if snap else acct.cash_usd
        start = float(acct.state.get("starting_balance_usd") or self.starting_usd())
        curve = acct.state.get("equity_curve") or []
        peak = None
        dd = 0.0
        for pt in curve:
            eq = float(pt.get("equity_usd") or 0)
            peak = eq if peak is None else max(peak, eq)
            if peak:
                dd = max(dd, (peak - eq) / peak)
        record = {
            "run_id": rid,
            "started_utc_ms": acct.state.get("started_utc_ms"),
            "ended_utc_ms": now_ms(),
            "starting_balance_usd": start,
            "final_equity_usd": equity,
            "final_cash_usd": acct.cash_usd,
            "trade_count": len(closed),
            "wins": wins,
            "win_rate": (wins / len(closed)) if closed else None,
            "roi": ((equity - start) / start) if start else None,
            "max_drawdown": dd if curve else None,
            "reason": reason,
        }
        folder = self.account_path().parent / "paper_runs"
        folder.mkdir(parents=True, exist_ok=True)
        atomic_write(folder / f"{rid}-{record['ended_utc_ms']}.json", json.dumps(record))
        try:
            n = int(str(rid).split("-")[1]) + 1
        except (IndexError, ValueError):
            n = 2
        acct.reset(f"run-{n:04d}", self.starting_usd())

    def _maybe_refill(self, size_sol: float, sol: float) -> None:
        acct = self.account()
        cost = size_sol * sol
        equity = acct.cash_usd + self.positions_usd(sol)
        if acct.can_afford(cost) and equity + 1e-9 >= cost:
            return
        log.info("PAPER REFILL cash=%.2f equity=%.2f need=%.2f", acct.cash_usd, equity, cost)
        for t in list(self.open_positions()):
            self.close(t, reason="auto_refill", frac=1.0)
        self._archive_run("auto_refill")

    def exit_window_s(self, band: str | None) -> int:
        ex = self.cfg.get("exits", {})
        rows = [r for r in self.st.latest_all("hold_time_stats") if r.get("mcap_band") == band]
        if rows:
            latest_date = max(r["as_of_date"] for r in rows)
            for r in rows:
                if r["as_of_date"] == latest_date and r.get("cohort") == "combined" and r.get("exit_window_s"):
                    return int(r["exit_window_s"])
        return int(ex.get("default_window_s", 1200))

    # ---------------------------------------------------------------- entries
    def check_kill(self) -> None:
        killed, reason = killswitch.check(self.ctl.all(), self.trades())
        if killed and not self.killed:
            log.warning("KILL SWITCH: %s - closing all paper positions", reason)
            for t in self.open_positions(side=None):
                self.close(t, reason="kill_switch", frac=1.0)
        self.killed, self.kill_reason = killed, reason

    def _reject(self, mint: str, code: str, text: str, detail: dict) -> None:
        self.st.upsert("entry_rejections", {"id": uuid7(), "mint": mint, "reason": code, "why": text, "detail": detail})

    def on_alert(self, a: dict, now: int | None = None) -> dict | None:
        aid = a["alert_id"]
        if aid in self.handled_alerts:
            return None
        self.handled_alerts.add(aid)
        self.stats["alerts"] += 1
        payload = a.get("payload") or {}
        mint = a["mint"]
        self.check_kill()
        if self.killed:
            self.stats["skipped"] += 1
            return None
        opens = self.open_positions()
        if any(t["mint"] == mint for t in opens):
            self.stats["skipped"] += 1
            return None
        if len(opens) >= int(self.ctl.get("max_open_positions", 5)):
            self.stats["skipped"] += 1
            return None
        if any(t.get("alert_id") == aid for t in self.trades()):
            return None
        return self.enter(a, payload, now)

    def enter(self, a: dict, payload: dict, now: int | None = None, price: dict | None = None) -> dict:
        created = payload.get("created_utc_ms") or a.get("ts_utc_ms") or now_ms()
        latency = int(self.fees.get("latency_ms", 2000))
        if price is None:
            price = first_price_after(self.st, a["mint"], created + latency)
        size = self.size()
        mkt = payload.get("market") or {}
        base = {"id": uuid7(), "alert_id": a["alert_id"], "engine_run_id": self.run_id(), "mint": a["mint"],
                "side": "long", "size_sol": size, "score_at_entry": payload.get("score"),
                "all_rule_values": payload.get("rule_values"), "weights_version": payload.get("weights_version"),
                "mcap_band": mkt.get("mcap_band"), "trigger_wallets": payload.get("trigger_wallets")}
        if price is None:
            row = dict(base, status="failed_fill", exit_reason="no_price_after_latency")
            self.st.upsert("paper_trades", row)
            self.stats["failed_fills"] += 1
            return row
        if self.rng.random() < float(self.fees.get("failed_fill_rate", 0.05)):
            row = dict(base, status="failed_fill", exit_reason="simulated_dropped_tx", entry_utc_ms=price["ts"])
            self.st.upsert("paper_trades", row)
            self.stats["failed_fills"] += 1
            return row
        sol_usd = self.sol_usd()
        mcap = price.get("mcap_usd")
        from rugstat.exits.rules import load_active
        from rugstat.paper.costs import expected_move_pct, hurdle_pct
        from rugstat.paper.explain import entry_why
        from rugstat.paper.filters import check_entry, entries_in_window, fee_share_pct, momentum_view
        exits = load_active(self.cfg, self.ctl)
        snaps = self.st.recent("snapshots", (price.get("ts") or now_ms()) - 3_600_000, mint=a["mint"])
        momentum = momentum_view(snaps, windows=int(self.cfg.get("entry.volume_windows", 2)))
        if momentum.get("price_change_5m_pct") is not None:
            price = dict(price, price_change_5m_pct=momentum["price_change_5m_pct"])
        move = expected_move_pct(payload, price, exits)
        size_guess = self.size()
        hurdle = hurdle_pct(self.fees, size_guess, edge=float(self.ctl.get(
            "paper_min_edge_over_fees", self.cfg.get("paper.min_edge_over_fees", 2.0))))
        share = fee_share_pct(self.fees, size_guess)
        ok, code, reject_text = check_entry(
            mcap=mcap, momentum=momentum, move_pct=move, hurdle=hurdle, size_sol=size_guess, fee_share=share,
            entries_last_hour=entries_in_window(self.trades(), price.get("ts") or now_ms()), cfg=self.cfg,
        )
        if not ok:
            self.stats["skipped"] += 1
            self._reject(a["mint"], code, reject_text, {"mcap": mcap, "momentum": momentum, "move_pct": move, "hurdle": hurdle})
            log.info("PAPER SKIP %s %s", code, a["mint"])
            return None
        size, sizing = self._entry_size(payload, price, sol_usd)
        if not size or size <= 0:
            self.stats["skipped"] += 1
            log.info("PAPER SKIP size %s %s", a["mint"], (sizing or {}).get("binding"))
            return None
        if sol_usd:
            self._maybe_refill(size, sol_usd)
            size, sizing = self._entry_size(payload, price, sol_usd)
            if not size or size <= 0:
                self.stats["skipped"] += 1
                return None
            reason = self._usd_blocked(size, sol_usd)
            if reason:
                self.stats["skipped"] += 1
                log.info("PAPER REFUSED %s %s", a["mint"], reason)
                return None
            self.account().debit(size * sol_usd)
        if isinstance(sizing, dict):
            sizing["expected_move_pct"] = move
            sizing["fee_hurdle_pct"] = round(hurdle, 3)
            sizing["why"] = entry_why(
                score=payload.get("score"), threshold=self.ctl.get("paper_buy_threshold", self.cfg.get("paper.buy_threshold", 60)),
                mcap=mcap, momentum=momentum, move_pct=move, hurdle=hurdle, sizing=sizing,
                values=payload.get("rule_values"), weights=payload.get("weights"),
            )
        base["size_sol"] = size
        base["sizing"] = sizing
        base["why"] = (sizing or {}).get("why")
        log.info("PAPER SIZE %s %s", a["mint"], sizing)
        fill = F.buy(size, price["price_sol"], self.fees, v_sol=price.get("v_sol"), v_tokens=price.get("v_tokens"),
                     graduated=price["graduated"], mcap_usd=price.get("mcap_usd"))
        window = int(exits.get("max_hold_s", 86400))
        ex = exits
        plan = {"tokens": fill.tokens, "entry_spot": fill.spot_price_sol, "tp_pct": ex.get("take_profit_pct", 100),
                "sl_pct": ex.get("stop_loss_pct", -35), "trail_pct": ex.get("trail_drop_pct", 25),
                "window_s": window, "tp_done": False, "realized_sol": 0.0, "realized_fees": fill.fees_sol,
                "tokens_left": fill.tokens, "sol_usd": sol_usd}
        row = dict(base, status="open", remaining_frac=1.0, entry_utc_ms=price["ts"],
                   entry_price_sol=fill.avg_price_sol, entry_mcap_usd=price.get("mcap_usd"),
                   entry_slippage_pct=fill.slippage_pct, entry_fees_sol=fill.fees_sol, exit_plan=plan, peak_pct=0.0)
        self.st.upsert("paper_trades", row)
        self.stats["opened"] += 1
        if sol_usd:
            self.account().mark(self.positions_usd(sol_usd), local_day(now_ms()))
        log.info("PAPER OPEN %s size=%.3f price=%.3g slip=%.2f%%", a["mint"], size, fill.avg_price_sol, fill.slippage_pct)
        return row

    # ---------------------------------------------------------------- exits
    def close(self, t: dict, reason: str, frac: float = 1.0, price: dict | None = None, now: int | None = None) -> dict:
        now = now or now_ms()
        price = price or latest_price(self.st, t["mint"], now - 3600_000)
        plan = dict(t.get("exit_plan") or {})
        if t.get("side") == "short_paper":
            return self._close_short(t, reason, price, now)
        tokens_left = float(plan.get("tokens_left") or 0)
        sell_tokens = tokens_left if frac >= 0.999 else tokens_left * frac
        if price is None:
            fill = F.Fill(0.0, sell_tokens, 0.0, 0.0, 100.0, F.fixed_fee(self.fees))  # no price: assume total loss
        else:
            fill = F.sell(sell_tokens, price["price_sol"], self.fees, v_sol=price.get("v_sol"),
                          v_tokens=price.get("v_tokens"), graduated=price["graduated"], mcap_usd=price.get("mcap_usd"))
        plan["realized_sol"] = float(plan.get("realized_sol") or 0) + fill.sol
        plan["realized_fees"] = float(plan.get("realized_fees") or 0) + fill.fees_sol
        plan["tokens_left"] = tokens_left - sell_tokens
        if reason == "take_profit":
            plan["tp_done"] = True
        row = dict(t)
        row["exit_plan"] = plan
        size = float(t.get("size_sol") or 0)
        entry_spot = float(plan.get("entry_spot") or t.get("entry_price_sol") or 0)
        if price and entry_spot:
            move = (price["price_sol"] / entry_spot - 1) * 100
            row["peak_pct"] = max(float(t.get("peak_pct") or 0), move)
            plan["mfe_pct"] = max(float(plan.get("mfe_pct") or 0), move)
            plan["mae_pct"] = min(float(plan.get("mae_pct") or 0), move)
        if plan["tokens_left"] <= 1e-12:
            pnl = plan["realized_sol"] - size
            from rugstat.paper.costs import fee_breakdown
            from rugstat.paper.fees import fixed_fee
            hold = int(((price["ts"] if price else now) - (t.get("entry_utc_ms") or now)) / 1000)
            from rugstat.paper.explain import exit_why
            why = exit_why(reason, pnl_pct=(pnl / size * 100) if size else None, hold_s=hold,
                           buy_ratio=None, peak_pct=row.get("peak_pct"), mfe=plan.get("mfe_pct"), mae=plan.get("mae_pct"))
            row["fee_breakdown"] = fee_breakdown(
                size_sol=size, entry_fees=float(t.get("entry_fees_sol") or 0),
                exit_fees=float(plan["realized_fees"] - (t.get("entry_fees_sol") or 0)),
                entry_slip_pct=float(t.get("entry_slippage_pct") or 0),
                exit_slip_pct=float(fill.slippage_pct or 0),
                net_sol=pnl, hold_s=hold, exit_reason=reason, priority_sol=fixed_fee(self.fees),
            )
            row["fee_breakdown"]["why"] = why
            row["why"] = why
            row.update(status="closed", remaining_frac=0.0, exit_utc_ms=price["ts"] if price else now,
                       exit_price_sol=fill.avg_price_sol, exit_mcap_usd=(price or {}).get("mcap_usd"),
                       exit_slippage_pct=fill.slippage_pct, exit_fees_sol=plan["realized_fees"] - (t.get("entry_fees_sol") or 0),
                       pnl_sol_after_fees=pnl, pnl_pct_after_fees=pnl / size * 100 if size else None,
                       pnl_sol_gross=pnl + plan["realized_fees"],
                       hold_time_s=int(((price["ts"] if price else now) - (t.get("entry_utc_ms") or now)) / 1000),
                       exit_reason=reason)
            self.stats["closed"] += 1
            log.info("PAPER CLOSE %s reason=%s pnl=%.4f SOL", t["mint"], reason, pnl)
        else:
            row["remaining_frac"] = plan["tokens_left"] / float(plan.get("tokens") or 1)
            row["exit_reason"] = f"partial:{reason}"
        sol_usd = plan.get("sol_usd") or self.sol_usd()
        if sol_usd and fill.sol:
            self.account().credit(float(fill.sol) * float(sol_usd))
            self.account().mark(self.positions_usd(float(sol_usd)), local_day(now))
        self.st.upsert("paper_trades", row)
        return row

    def open_short(self, mint: str, signal: dict, now: int | None = None) -> dict | None:
        """short_paper: log every rug-detector firing as a paper-only short to measure its precision."""
        now = now or now_ms()
        if any(t["mint"] == mint and t.get("side") == "short_paper" for t in self.open_positions(side=None)):
            return None
        price = latest_price(self.st, mint, now - 600_000)
        if not price:
            return None
        row = {"id": uuid7(), "engine_run_id": self.run_id(), "mint": mint, "side": "short_paper", "size_sol": self.size(),
               "status": "open", "remaining_frac": 1.0, "entry_utc_ms": price["ts"], "entry_price_sol": price["price_sol"],
               "entry_mcap_usd": price.get("mcap_usd"), "exit_reason": None,
               "exit_plan": {"window_s": self.cfg.get("paper.short_window_s", 600), "signal": signal.get("reason"),
                             "research": True, "counts_toward_bankroll": False}}
        self.st.upsert("paper_trades", row)
        self.stats["shorts"] += 1
        return row

    def _close_short(self, t, reason, price, now):
        size = float(t.get("size_sol") or 0)
        entry = float(t.get("entry_price_sol") or 0)
        exitp = price["price_sol"] if price else 0.0
        gross_ret = (entry / exitp - 1) if exitp else 1.0     # short: profit when price falls
        gross_ret = max(-1.0, min(gross_ret, 1.0))
        fee = 2 * size * F.pct_fee(self.fees, False, None) + 2 * F.fixed_fee(self.fees)
        pnl = size * gross_ret - fee
        row = dict(t, status="closed", remaining_frac=0.0, exit_utc_ms=price["ts"] if price else now,
                   exit_price_sol=exitp, pnl_sol_gross=size * gross_ret, pnl_sol_after_fees=pnl,
                   pnl_pct_after_fees=pnl / size * 100 if size else None,
                   hold_time_s=int(((price["ts"] if price else now) - t["entry_utc_ms"]) / 1000), exit_reason=reason)
        self.st.upsert("paper_trades", row)
        return row

    def on_exit_signal(self, s: dict, now: int | None = None) -> dict | None:
        sid = s["signal_id"]
        if sid in self.handled_signals:
            return None
        self.handled_signals.add(sid)
        p = s.get("payload") or {}
        if s.get("position_kind") == "short_paper":
            return self.open_short(s["mint"], {"reason": s.get("reason")}, now)
        t = next((x for x in self.open_positions() if x["id"] == s.get("position_id")), None)
        if not t:
            return None
        return self.close(t, s.get("reason") or "signal", float(p.get("sell_frac", 1.0)), now=now)

    def housekeeping(self, now: int | None = None) -> None:
        now = now or now_ms()
        self.check_kill()
        for t in self.open_positions(side="short_paper"):
            w = int((t.get("exit_plan") or {}).get("window_s", 600))
            if now - (t.get("entry_utc_ms") or now) >= w * 1000:
                self.close(t, "short_window")

    # ---------------------------------------------------------------- run
    async def run(self):
        import json
        start = now_ms() - 60_000

        async def alerts():
            async for a in self.st.subscribe("alerts", since_utc_ms=start):
                try:
                    await asyncio.sleep(0)
                    created = (a.get("payload") or {}).get("created_utc_ms") or a["ts_utc_ms"]
                    wait = created + int(self.fees.get("latency_ms", 2000)) - now_ms() + 500
                    if wait > 0:
                        await asyncio.sleep(wait / 1000)
                    for _ in range(30):   # wait for the first price after alert + latency
                        if first_price_after(self.st, a["mint"], created + int(self.fees.get("latency_ms", 2000))):
                            break
                        await asyncio.sleep(3)
                    self.on_alert(a)
                except Exception as e:
                    log.exception("alert failed: %s", e)

        async def signals():
            async for s in self.st.subscribe("exit_signals", since_utc_ms=start):
                try:
                    self.on_exit_signal(s)
                except Exception as e:
                    log.exception("signal failed: %s", e)

        async def house():
            while True:
                try:
                    self.housekeeping()
                    p = self.cfg.data_dir / "status"
                    p.mkdir(parents=True, exist_ok=True)
                    from rugstat.common.durable import atomic_write

                    atomic_write(p / "paper.json", json.dumps({"ts": now_ms(), "killed": self.killed,
                                                              "kill_reason": self.kill_reason, **self.stats}))
                except Exception as e:
                    log.exception("housekeeping: %s", e)
                await asyncio.sleep(5)

        await asyncio.gather(alerts(), signals(), house())


def main():
    from rugstat.common.logs import setup

    setup("paper")
    asyncio.run(PaperEngine().run())
