"""Local dashboard (FastAPI + plain HTML). Writes only the control table.

  python -m rugstat dashboard   ->  http://127.0.0.1:8790

The port is dashboard.port in config/config.yaml (default 8790).
RUGSTAT_DASHBOARD_PORT overrides it.
"""
from __future__ import annotations

import errno
import json
import os
import socket
import sys
from pathlib import Path

from fastapi import FastAPI, File, Form, Request, UploadFile
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.staticfiles import StaticFiles
from fastapi.templating import Jinja2Templates

from rugstat import __version__
from rugstat.common.config import DASHBOARD_PORT_IN_USE_EXIT, ROOT, dashboard_port_busy_message, load_config
from rugstat.common.control import SETTINGS_TYPES, Controls, coerce_setting
from rugstat.common.time import local_iso, now_ms, parse_local, tz_name
from rugstat.dashboard.data import coin_view, feed_cards, score_band, timing_for, today_pnl, trader_profile, trader_rows
from rugstat.dashboard.wallets_io import append_wallets, parse_wallet_csv, refresh_profiles, wallets_path
from rugstat.paper.market import latest_price
from rugstat.scorer.scorer import RULES
from rugstat.storage.base import open_storage

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
EDITABLE = ["paper_size_sol", "paper_bankroll_sol", "paper_starting_balance_usd", "paper_min_entry_mcap_usd",
            "paper_buy_threshold",
            "daily_loss_limit_enabled", "sizing_mode", "paper_max_total_exposure_pct", "paper_max_single_trade_pct",
            "paper_max_liquidity_pct", "auto_pct_of_equity", "auto_max_sol",
            "max_open_positions", "daily_loss_limit_pct", "max_consecutive_losses", "alert_threshold",
            "high_conviction", "weights_auto_apply"]


def fmt_ts(ms):
    return local_iso(int(ms))[:19].replace("T", " ") if ms else ""


def short(m, n=6):
    return f"{m[:n]}…{m[-4:]}" if m and len(m) > 12 else (m or "")


TEMPLATES.env.filters["ts"] = fmt_ts
TEMPLATES.env.filters["short"] = short
TEMPLATES.env.filters["n"] = lambda v, d=2: "" if v is None else (f"{v:,.{d}f}" if isinstance(v, (int, float)) else v)
TEMPLATES.env.filters["j"] = lambda v: json.dumps(v, indent=1, default=str)
TEMPLATES.env.filters["score"] = score_band

# Fields wallets.html reads off a profile. Missing keys become None so Jinja
# attribute lookup cannot raise on a partial row.
PROFILE_FIELDS = (
    "wallet", "label", "category", "win_rate_after_fees", "net_pnl_sol_30d",
    "x_handle", "active",
)


def normalize_profile(row: dict | None) -> dict:
    """Copy a profile and fill every field the wallets table displays."""
    out = {key: None for key in PROFILE_FIELDS}
    if row:
        out.update(row)
    return out


def create_app(storage=None) -> FastAPI:
    cfg = load_config()
    st = storage or open_storage("ui")
    ctl = Controls(st, ttl_s=0)
    app = FastAPI(title="RUGSTAT", version=__version__)
    app.mount("/static", StaticFiles(directory=str(Path(__file__).parent / "static")), name="static")

    def status_files() -> dict:
        out = {}
        d = cfg.data_dir / "status"
        if d.exists():
            for f in d.glob("*.json"):
                try:
                    j = json.loads(f.read_text(encoding="utf-8"))
                    j["age_s"] = int((now_ms() - j.get("ts", 0)) / 1000)
                    out[f.stem] = j
                except ValueError:
                    pass
        return out

    def last_event_ms():
        latest = 0
        now = now_ms()
        for table in ("snapshots", "scores", "coins"):
            rows = st.recent(table, now - 86_400_000) if table != "coins" else st.latest_all("coins")
            for row in rows:
                latest = max(latest, int(row.get("ts_utc_ms") or row.get("launch_utc_ms") or 0))
        return latest or None

    def page(request, name, active="", **ctx):
        status = status_files()
        col = status.get("collector") or {}
        shell = {
            "tz": tz_name(), "version": __version__, "now": fmt_ts(now_ms()), "now_ms": now_ms(),
            "active": active, "ctl": ctl.all(), "paused": bool(ctl.get("paused")),
            "collector_up": col.get("age_s", 10 ** 9) < 180,
            "last_event_ms": last_event_ms(),
            "today": today_pnl(st, ctl.get("engine_run_id")),
            "account": _read_account(),
            "status": status,
        }
        shell.update(ctx)
        return TEMPLATES.TemplateResponse(request, name, shell)

    def _read_account():
        path = cfg.data_dir / "paper_account.json"
        if not path.exists():
            return None
        try:
            data = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            return None
        cash = float(data.get("cash_usd") or 0)
        start = float(data.get("starting_balance_usd") or 0)
        curve = data.get("equity_curve") or []
        equity = float(curve[-1]["equity_usd"]) if curve else cash
        roi = (equity - start) / start if start else None
        return {"cash_usd": cash, "equity_usd": equity, "roi": roi, "starting_usd": start,
                "run_id": data.get("run_id")}

    def gate_latest():
        rows = st.latest_all("gate_status")
        return max(rows, key=lambda r: r["ts_utc_ms"]) if rows else None

    @app.get("/", response_class=HTMLResponse)
    def feed(request: Request):
        return page(request, "feed.html", active="feed", cards=feed_cards(st))

    @app.get("/feed", response_class=HTMLResponse)
    def alerts(request: Request):
        from rugstat.feed.load import fetch_remote_text, merged_feed
        remote = fetch_remote_text(ROOT, token=os.environ.get("GITHUB_TOKEN", ""))
        kind = request.query_params.get("kind") or "events"
        events = merged_feed(st, remote)
        if kind == "rejected":
            events = [e for e in events if e.get("source") == "rejected"]
        elif kind != "all":
            events = [e for e in events if e.get("source") != "rejected"]
        return page(request, "alerts.html", active="alerts", events=events, kind=kind)

    @app.get("/api/feed")
    def api_feed():
        return feed_cards(st)

    @app.get("/timing", response_class=HTMLResponse)
    def timing(request: Request, profitable: str = "1", per_month: float = 30, win: float = 0,
               start: str = "", end: str = "", tenk: str = "1", run: str = ""):
        report = _timing(profitable, per_month, win, start, end, tenk, run)
        return page(request, "timing.html", active="timing", report=report, start=start, end=end)

    @app.get("/api/timing")
    def api_timing(profitable: str = "1", per_month: float = 30, win: float = 0, start: str = "", end: str = "",
                   tenk: str = "1", run: str = ""):
        return _timing(profitable, per_month, win, start, end, tenk, run)

    def _timing(profitable, per_month, win, start, end, tenk="1", run=""):
        def ms(text):
            text = (text or "").strip()
            if not text:
                return None
            if text.isdigit():
                return int(text)
            return parse_local(text if "T" in text else text + "T00:00:00")
        return timing_for(st, date_from_ms=ms(start), date_to_ms=ms(end),
                          profitable_only=str(profitable) not in ("0", "false", ""),
                          min_trades_per_month=per_month, min_win_rate=win,
                          ten_k_only=str(tenk) not in ("0", "false", ""),
                          run_id=run or None)

    @app.get("/traders", response_class=HTMLResponse)
    def traders(request: Request):
        pins = ctl.get("pinned_wallets") or []
        return page(request, "traders.html", active="traders", rows=trader_rows(st, pins))

    @app.get("/traders/{wallet}", response_class=HTMLResponse)
    def trader(request: Request, wallet: str):
        pins = ctl.get("pinned_wallets") or []
        prof = trader_profile(st, wallet, pins)
        card = (prof or {}).get("card")
        return page(request, "trader.html", active="traders", card=card, history=(prof or {}).get("history") or [],
                    holds=(prof or {}).get("holds") or [], activity=(prof or {}).get("activity") or [],
                    timing=(prof or {}).get("timing"))

    @app.get("/api/traders")
    def api_traders():
        return trader_rows(st, ctl.get("pinned_wallets") or [])

    @app.get("/api/traders/{wallet}")
    def api_trader(wallet: str):
        prof = trader_profile(st, wallet, ctl.get("pinned_wallets") or [])
        if not prof:
            return {"error": "not tracked"}
        prof.pop("timing", None)
        return prof

    @app.post("/traders/pin")
    def pin(wallet: str = Form(...), next: str = Form("/traders")):
        cur = list(ctl.get("pinned_wallets") or [])
        if wallet in cur:
            cur = [w for w in cur if w != wallet]
        else:
            cur.append(wallet)
        ctl.set("pinned_wallets", cur)
        if not next.startswith("/") or next.startswith("//"):
            next = "/traders"
        return RedirectResponse(next, status_code=303)

    @app.get("/help", response_class=HTMLResponse)
    def help_page(request: Request):
        return page(request, "help.html", active="help")

    @app.get("/settings", response_class=HTMLResponse)
    def settings_page(request: Request):
        return page(request, "settings.html", active="settings", editable=EDITABLE, types=SETTINGS_TYPES)

    @app.get("/evaluations", response_class=HTMLResponse)
    def evaluations(request: Request, decision: str = "", hours: float = 2, passed: int = 0):
        rows = st.recent("scores", now_ms() - int(hours * 3600_000))
        if decision:
            rows = [r for r in rows if r.get("decision") == decision]
        if passed:
            rows = [r for r in rows if r.get("gates_passed")]
        rows = list(reversed(rows))[:300]
        coins = {c["mint"]: c for c in st.latest_all("coins")}
        fails: dict[str, int] = {}
        for r in st.recent("scores", now_ms() - int(hours * 3600_000)):
            fails[r.get("failed_gate") or "passed"] = fails.get(r.get("failed_gate") or "passed", 0) + 1
        return page(request, "evaluations.html", active="coin", rows=rows, coins=coins, rules=RULES, decision=decision,
                    hours=hours, fails=fails, passed=passed)

    @app.get("/coin/{mint}", response_class=HTMLResponse)
    def coin(request: Request, mint: str):
        now = now_ms()
        view = coin_view(st, mint)
        return page(request, "coin.html", active="coin", **view)

    @app.get("/paper", response_class=HTMLResponse)
    def paper(request: Request):
        acct_now = _read_account()
        rid = (acct_now or {}).get("run_id") or ctl.get("engine_run_id")
        trades = [t for t in st.latest_all("paper_trades") if t.get("engine_run_id") == rid]
        now = now_ms()
        opens = []
        for t in trades:
            if t.get("status") != "open":
                continue
            p = latest_price(st, t["mint"], now - 3600_000)
            spot = (t.get("exit_plan") or {}).get("entry_spot") or t.get("entry_price_sol")
            t = dict(t, now_price=p and p["price_sol"],
                     unreal_pct=((p["price_sol"] / spot - 1) * 100) if p and spot else None,
                     age_s=int((now - (t.get("entry_utc_ms") or now)) / 1000))
            opens.append(t)
        closed = sorted([t for t in trades if t.get("status") == "closed"], key=lambda t: -(t.get("exit_utc_ms") or 0))
        longs = [t for t in closed if t.get("side") == "long"]
        shorts = [t for t in closed if t.get("side") == "short_paper"]
        failed = [t for t in trades if t.get("status") == "failed_fill"]
        summ = {"closed": len(longs), "wins": sum(1 for t in longs if (t.get("pnl_sol_after_fees") or 0) > 0),
                "pnl": sum(t.get("pnl_sol_after_fees") or 0 for t in longs), "failed": len(failed),
                "short_n": len(shorts), "short_wins": sum(1 for t in shorts if (t.get("pnl_sol_after_fees") or 0) > 0)}
        from rugstat.paper.risk import describe

        acct = _read_account()
        rid = (acct or {}).get("run_id") or ctl.get("engine_run_id")
        sol = None
        prices = [r for r in st.latest_all("sol_prices") if r.get("sol_usd")]
        if prices:
            sol = float(sorted(prices, key=lambda r: r.get("ts_utc_ms") or 0)[-1]["sol_usd"])
        equity = (acct or {}).get("equity_usd")
        proposal = None
        proposal_path = cfg.data_dir / "status" / "exit_proposal.json"
        if proposal_path.exists():
            try:
                proposal = json.loads(proposal_path.read_text(encoding="utf-8"))
            except ValueError:
                proposal = None
        return page(request, "paper.html", active="paper", opens=opens, closed=longs[:200], shorts=shorts[:100],
                    summ=summ, rid=rid, risk=describe(cfg, ctl.all(), sol, equity), runs=_paper_runs(),
                    proposal=proposal)

    @app.get("/matrix", response_class=HTMLResponse)
    def matrix(request: Request):
        rows = st.latest_all("wallet_coin_positions")
        summary = []
        seen = {}
        for row in rows:
            wallet = row.get("wallet")
            if not wallet:
                continue
            seen.setdefault(wallet, {"wallet": wallet, "n": 0, "tier": "Watch"})
            seen[wallet]["n"] += 1
        summary = list(seen.values())[:50]
        return page(request, "matrix.html", active="matrix", rows=summary)

    @app.get("/ml", response_class=HTMLResponse)
    def ml_page(request: Request):
        path = cfg.data_dir / "ml" / "current.json"
        model = None
        if path.exists():
            try:
                model = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                model = None
        longs = [t for t in st.latest_all("paper_trades") if t.get("side") == "long" and t.get("status") == "closed"]
        shadow_buys = 0
        for trade in longs:
            sizing = trade.get("sizing") or {}
            if sizing.get("shadow_would_buy"):
                shadow_buys += 1
        return page(request, "ml.html", active="ml", model=model, mode=cfg.get("ml.mode", "shadow"),
                    long_n=len(longs), shadow_buys=shadow_buys)

    @app.get("/wallets", response_class=HTMLResponse)
    def wallets(request: Request):
        now = now_ms()
        profiles = {}
        for p in st.latest_all("whale_profiles"):
            wallet = p.get("wallet")
            if not wallet:
                continue
            prev = profiles.get(wallet)
            if prev is None or (p.get("as_of_date") or "") > (prev.get("as_of_date") or ""):
                profiles[wallet] = normalize_profile(p)
        tracked = sorted(st.latest_all("tracked_wallets"), key=lambda r: (not r.get("active"), r.get("label") or ""))
        for row in tracked:
            wallet = row.get("wallet")
            if wallet and wallet not in profiles:
                profiles[wallet] = normalize_profile({"wallet": wallet, "label": row.get("label")})
        trades = list(reversed(st.latest_all("whale_trades", since_utc_ms=now - 7 * 86_400_000)))[:200]
        return page(request, "wallets.html", active="wallets", tracked=tracked, profiles=profiles, trades=trades,
                    imported=request.query_params.get("imported"), errors=request.query_params.get("errors"),
                    quality=_quality(), backfill_error=request.query_params.get("backfill_error"))

    def _paper_runs() -> list:
        folder = cfg.data_dir / "paper_runs"
        rows = []
        if folder.exists():
            for path in sorted(folder.glob("*.json")):
                try:
                    rows.append(json.loads(path.read_text(encoding="utf-8")))
                except ValueError:
                    continue
        rows.sort(key=lambda r: r.get("ended_utc_ms") or 0, reverse=True)
        return rows

    def _quality() -> dict:
        rows = st.latest_all("whale_trades")
        flagged = sum(1 for r in rows if r.get("quality") == "flagged")
        path = cfg.data_dir / "status" / "backfill.json"
        last = {}
        if path.exists():
            try:
                last = json.loads(path.read_text(encoding="utf-8"))
            except ValueError:
                last = {}
        from rugstat.tracker.credits import CreditLedger, credit_plan

        n = len(st.latest_all("tracked_wallets")) or 337
        plan = credit_plan(n, float(cfg.get("collector.wallet_poll_s", 20)),
                           monthly=float(cfg.get("helius_backfill.monthly_credit_budget", 1_000_000)),
                           reserve=float(cfg.get("helius_backfill.backfill_credit_reserve", 250_000)))
        ledger = CreditLedger(cfg.data_dir / "status" / "helius_credits.json", plan["monthly_budget"])
        return {"rows": len(rows), "flagged": flagged, "last_ms": last.get("finished_utc_ms") or last.get("ts"),
                "credits": last.get("credits_estimate"), "reasons": last.get("reasons") or {},
                "status": last.get("status"), "plan": plan, "spent": ledger.spent,
                "account_trades": False}

    @app.post("/wallets/backfill")
    def wallets_backfill(days: int = Form(30)):
        if not cfg.helius_api_key:
            return RedirectResponse("/wallets?backfill_error=Set+HELIUS_API_KEY+in+.env", status_code=303)
        import subprocess
        subprocess.Popen([sys.executable, "-m", "rugstat", "backfill-wallets", "--days", str(days)], cwd=str(ROOT))
        return RedirectResponse("/wallets", status_code=303)

    @app.get("/stats", response_class=HTMLResponse)
    def stats(request: Request):
        def latest(rows, keys):
            out = {}
            for r in rows:
                k = tuple(r.get(x) for x in keys)
                if k not in out or r["as_of_date"] >= out[k]["as_of_date"]:
                    out[k] = r
            return sorted(out.values(), key=lambda r: tuple(str(r.get(x)) for x in keys))
        return page(request, "stats.html", active="stats", hts=latest(st.latest_all("hold_time_stats"), ["mcap_band", "cohort"]),
                    bands=latest(st.latest_all("band_stats"), ["mcap_band"]), gate=gate_latest())

    @app.get("/weights", response_class=HTMLResponse)
    def weights(request: Request):
        vers = sorted(st.latest_all("weights_versions"), key=lambda r: r["version"], reverse=True)
        from rugstat.scorer.scorer import Scorer
        sc = Scorer.__new__(Scorer)
        sc.cfg, sc.st, sc.ctl = cfg, st, ctl
        return page(request, "weights.html", active="weights", vers=vers, weights_active=sc.active_version(),
                    default=cfg.get("default_weights", {}), rules=RULES, labels=len(st.latest_all("score_labels")),
                    need=cfg.get("grader.min_labeled_rows", 2000))

    # ------------------------------------------------------------ controls (control table only)
    @app.post("/settings")
    def settings(request: Request, key: str = Form(...), value: str = Form(...), next: str = Form("/")):
        if key not in EDITABLE:
            return HTMLResponse("not editable", status_code=400)
        try:
            v = coerce_setting(key, value)
        except ValueError:
            return HTMLResponse("bad value", status_code=400)
        if key == "sizing_mode" and v not in ("manual", "auto"):
            return HTMLResponse("sizing_mode must be manual or auto", status_code=400)
        ctl.set(key, v)
        if not next.startswith("/") or next.startswith("//"):
            next = "/"
        return RedirectResponse(next, status_code=303)

    @app.post("/pause")
    def pause():
        ctl.set("paused", True)
        return RedirectResponse("/", status_code=303)

    @app.post("/resume")
    def resume():
        ctl.set("paused", False)
        ctl.set("kill_reset_utc_ms", now_ms())   # restart loss counters after a kill-switch stop
        return RedirectResponse("/", status_code=303)

    @app.post("/exits/approve")
    def approve_exits():
        path = cfg.data_dir / "status" / "exit_proposal.json"
        if not path.exists():
            return HTMLResponse("no exit proposal to approve", status_code=400)
        try:
            report = json.loads(path.read_text(encoding="utf-8"))
        except ValueError:
            return HTMLResponse("proposal file is not valid JSON", status_code=400)
        proposed = report.get("proposed") or {}
        ctl.set("exits_approved", proposed)
        ctl.set("exits_use_approved", True)
        return RedirectResponse("/paper", status_code=303)

    @app.post("/paper/reset-account")
    def reset_paper_account(confirm: str = Form("")):
        if confirm != "RESET ACCOUNT":
            return HTMLResponse("type RESET ACCOUNT to confirm", status_code=400)
        from rugstat.paper.account import PaperAccount

        start = float(ctl.get("paper_starting_balance_usd", cfg.get("paper.starting_balance_usd", 1000)))
        cur = ctl.get("engine_run_id", "run-0001")
        try:
            n = int(str(cur).split("-")[1]) + 1
        except (IndexError, ValueError):
            n = 2
        new_id = f"run-{n:04d}"
        PaperAccount(cfg.data_dir / "paper_account.json", start, cur).reset(new_id, start)
        ctl.set("engine_run_id", new_id)
        return RedirectResponse("/paper", status_code=303)

    @app.post("/reset-paper")
    def reset_paper(confirm: str = Form("")):
        if confirm != "RESET":
            return HTMLResponse("type RESET to confirm", status_code=400)
        cur = ctl.get("engine_run_id", "run-0001")
        try:
            n = int(cur.split("-")[1]) + 1
        except (IndexError, ValueError):
            n = 2
        ctl.set("engine_run_id", f"run-{n:04d}")
        return RedirectResponse("/paper", status_code=303)

    @app.post("/weights/approve")
    def approve(version: str = Form(...)):
        if version != "w-0001" and not st.get_latest("weights_versions", {"version": version}):
            return HTMLResponse("unknown version", status_code=400)
        ctl.set("weights_active_version", version)
        return RedirectResponse("/weights", status_code=303)

    # ------------------------------------------------------------ live (P7, hard-locked)
    @app.get("/live", response_class=HTMLResponse)
    def live(request: Request):
        from rugstat.gatekeeper.gatekeeper import live_lock
        c = ctl.all()
        ok, why = live_lock(c, gate_latest(), now_ms(), cfg)
        closed = [t for t in st.latest_all("paper_trades") if t.get("side") == "long" and t.get("status") == "closed"]
        wins = sum(1 for t in closed if (t.get("pnl_sol_after_fees") or 0) > 0)
        progress = {"n": len(closed), "wins": wins,
                    "win_rate": (wins / len(closed)) if closed else None,
                    "net_pnl_sol": sum(t.get("pnl_sol_after_fees") or 0 for t in closed)}
        return page(request, "live.html", active="live", ctl=c, ok=ok, why=why, gate=gate_latest(),
                    progress=progress, need_wr=cfg.get("live.min_win_rate", 0.55),
                    need_n=cfg.get("live.min_closed_trades", 50),
                    phrase=cfg.get("live.confirm_phrase", "I ACCEPT LIVE TRADING RISK"),
                    hard_max=cfg.get("live.max_size_sol", 0.25),
                    trades=list(reversed(st.latest_all("live_trades")))[:100],
                    orders=list(reversed(st.latest_all("order_requests")))[:50],
                    results={r["order_id"]: r for r in st.latest_all("order_results")})

    @app.post("/live/size")
    def live_size(value: str = Form(...)):
        try:
            v = float(value)
        except ValueError:
            return HTMLResponse("bad value", status_code=400)
        mx = min(float(ctl.get("live_max_size_sol") or 0), float(cfg.get("live.max_size_sol", 0.25)))
        if v < 0 or v > mx:
            return HTMLResponse(f"live size must be between 0 and {mx} SOL", status_code=400)
        ctl.set("live_size_sol", v)
        return RedirectResponse("/live", status_code=303)

    @app.post("/live/enable")
    def live_enable(enabled: str = Form(...)):
        on = enabled == "true"
        ctl.set("live_enabled", on)
        if not on:
            ctl.set("live_confirmed_utc_ms", 0)
        return RedirectResponse("/live", status_code=303)

    @app.post("/live/confirm")
    def live_confirm(phrase: str = Form("")):
        if phrase.strip() != cfg.get("live.confirm_phrase", "I ACCEPT LIVE TRADING RISK"):
            return HTMLResponse("confirmation phrase does not match", status_code=400)
        g = gate_latest()
        if not g or not g.get("all_passed"):
            return HTMLResponse("paper gates have not passed; confirmation refused", status_code=400)
        ctl.set("live_confirmed_utc_ms", now_ms())
        return RedirectResponse("/live", status_code=303)

    @app.post("/wallets/import")
    async def wallets_import(file: UploadFile | None = File(None), text: str = Form("")):
        raw = text or ""
        if file is not None and file.filename:
            raw = (await file.read()).decode("utf-8", errors="replace")
        rows, errors = parse_wallet_csv(raw)
        result = append_wallets(wallets_path(), rows)
        from rugstat.storage.csv_backend import CsvStorage

        prof = CsvStorage("profiler", st.root, getattr(st, "fsync_interval_s", 1.0)) if isinstance(st, CsvStorage) else open_storage("profiler")
        refresh_profiles(prof, result["added"])
        return RedirectResponse(f"/wallets?imported={len(result['added'])}&errors={len(errors)}", status_code=303)

    @app.get("/api/status")
    def api_status():
        return {"status": status_files(), "control": ctl.all(), "gate": gate_latest(), "version": __version__}

    @app.get("/api/coin/{mint}")
    def api_coin(mint: str):
        view = coin_view(st, mint)
        view["candles"] = view["candles"]
        return {"mint": mint, "coin": view["coin"], "curve": view["curve"], "mcap": view["mcap"],
                "holders": view["holders"], "traders": view["traders"], "candles": view["candles"],
                "latest_score": view["latest_score"]}

    return app


def address_in_use(exc: BaseException) -> bool:
    """True for Linux/macOS EADDRINUSE and Windows WinError 10048."""
    if not isinstance(exc, OSError):
        return False
    if exc.errno in (errno.EADDRINUSE, 10048):
        return True
    if getattr(exc, "winerror", None) == 10048:
        return True
    msg = str(exc).lower()
    return (
        "address already in use" in msg
        or "only one usage of each socket address" in msg
        or "winerror 10048" in msg
    )


def ensure_dashboard_port_free(host: str, port: int) -> None:
    """Fail fast when host:port is taken.

    uvicorn logs the OSError and exits 3 for every startup failure, which run-all
    cannot tell apart from a crash. Exit 48 is reserved for "port in use" so the
    supervisor can stop restarting the dashboard.
    """
    infos = socket.getaddrinfo(host, port, type=socket.SOCK_STREAM)
    seen: set[tuple] = set()
    for fam, typ, proto, _, addr in infos:
        if addr in seen:
            continue
        seen.add(addr)
        sock = socket.socket(fam, typ, proto)
        try:
            sock.bind(addr)
        except OSError as exc:
            if address_in_use(exc):
                # run-all prints the one operator message. A direct launch prints it here.
                if os.environ.get("RUGSTAT_SUPERVISED") != "1":
                    print(dashboard_port_busy_message(port), file=sys.stderr, flush=True)
                raise SystemExit(DASHBOARD_PORT_IN_USE_EXIT) from exc
            raise
        finally:
            sock.close()


def main():
    import uvicorn

    from rugstat.common.logs import setup

    setup("dashboard")
    cfg = load_config()
    host = cfg.get("dashboard.host", "127.0.0.1")
    port = cfg.dashboard_port
    ensure_dashboard_port_free(host, port)
    uvicorn.run(create_app(), host=host, port=port, log_level="warning")
