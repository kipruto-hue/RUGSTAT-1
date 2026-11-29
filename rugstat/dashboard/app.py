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

from fastapi import FastAPI, Form, Request
from fastapi.responses import HTMLResponse, RedirectResponse
from fastapi.templating import Jinja2Templates

from rugstat import __version__
from rugstat.common.config import DASHBOARD_PORT_IN_USE_EXIT, dashboard_port_busy_message, load_config
from rugstat.common.control import SETTINGS_TYPES, Controls, coerce_setting
from rugstat.common.time import local_iso, now_ms, tz_name
from rugstat.paper.market import latest_price
from rugstat.scorer.scorer import RULES
from rugstat.storage.base import open_storage

TEMPLATES = Jinja2Templates(directory=str(Path(__file__).parent / "templates"))
EDITABLE = ["paper_size_sol", "paper_bankroll_sol", "sizing_mode", "auto_pct_of_equity", "auto_max_sol",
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


def create_app(storage=None) -> FastAPI:
    cfg = load_config()
    st = storage or open_storage("ui")
    ctl = Controls(st, ttl_s=0)
    app = FastAPI(title="RUGSTAT", version=__version__)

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

    def page(request, name, **ctx):
        return TEMPLATES.TemplateResponse(request, name, {"tz": tz_name(), "version": __version__,
                                                          "now": fmt_ts(now_ms()), **ctx})

    def gate_latest():
        rows = st.latest_all("gate_status")
        return max(rows, key=lambda r: r["ts_utc_ms"]) if rows else None

    @app.get("/", response_class=HTMLResponse)
    def overview(request: Request):
        now = now_ms()
        counts = {t: len(st.recent(t, now - 3600_000)) for t in ("snapshots", "scores", "alerts", "exit_signals", "rug_checks")}
        counts["coins (26h)"] = len([c for c in st.latest_all("coins") if (c.get("launch_utc_ms") or 0) > now - 26 * 3600_000])
        budget = {}
        for r in st.recent("budget_usage", now - 26 * 3600_000):
            budget[r["provider"]] = r
        return page(request, "overview.html", ctl=ctl.all(), editable=EDITABLE, status=status_files(), gate=gate_latest(),
                    counts=counts, budget=budget, need=cfg.get("grader", {}), types=SETTINGS_TYPES)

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
        return page(request, "evaluations.html", rows=rows, coins=coins, rules=RULES, decision=decision, hours=hours,
                    fails=fails, passed=passed)

    @app.get("/coin/{mint}", response_class=HTMLResponse)
    def coin(request: Request, mint: str):
        now = now_ms()
        return page(request, "coin.html", mint=mint, coin=st.get_latest("coins", {"mint": mint}),
                    scores=list(reversed(st.recent("scores", now - 26 * 3600_000, mint=mint)))[:50],
                    snaps=list(reversed(st.recent("snapshots", now - 26 * 3600_000, mint=mint)))[:60],
                    rugs=list(reversed(st.recent("rug_checks", now - 26 * 3600_000, mint=mint)))[:10],
                    events=list(reversed(st.recent("coin_events", now - 26 * 3600_000, mint=mint)))[:50],
                    whales=st.recent("whale_trades", now - 26 * 3600_000, mint=mint),
                    callouts=st.recent("callout_events", now - 30 * 86_400_000, mint=mint),
                    narr=st.recent("narrative_matches", now - 26 * 3600_000, mint=mint), rules=RULES)

    @app.get("/paper", response_class=HTMLResponse)
    def paper(request: Request):
        rid = ctl.get("engine_run_id")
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
        return page(request, "paper.html", opens=opens, closed=longs[:200], shorts=shorts[:100], summ=summ, rid=rid,
                    status=status_files().get("paper", {}), ctl=ctl.all())

    @app.get("/wallets", response_class=HTMLResponse)
    def wallets(request: Request):
        now = now_ms()
        profiles = {}
        for p in st.latest_all("whale_profiles"):
            if p["wallet"] not in profiles or p["as_of_date"] > profiles[p["wallet"]]["as_of_date"]:
                profiles[p["wallet"]] = p
        tracked = sorted(st.latest_all("tracked_wallets"), key=lambda r: (not r.get("active"), r.get("label") or ""))
        trades = list(reversed(st.latest_all("whale_trades", since_utc_ms=now - 7 * 86_400_000)))[:200]
        return page(request, "wallets.html", tracked=tracked, profiles=profiles, trades=trades,
                    cands=sorted(st.latest_all("discovery_candidates"), key=lambda r: -(r.get("runners_14d") or 0))[:100],
                    callouts=list(reversed(st.latest_all("callout_events")))[:100])

    @app.get("/stats", response_class=HTMLResponse)
    def stats(request: Request):
        def latest(rows, keys):
            out = {}
            for r in rows:
                k = tuple(r.get(x) for x in keys)
                if k not in out or r["as_of_date"] >= out[k]["as_of_date"]:
                    out[k] = r
            return sorted(out.values(), key=lambda r: tuple(str(r.get(x)) for x in keys))
        return page(request, "stats.html", hts=latest(st.latest_all("hold_time_stats"), ["mcap_band", "cohort"]),
                    bands=latest(st.latest_all("band_stats"), ["mcap_band"]), gate=gate_latest(),
                    budget=list(reversed(st.recent("budget_usage", now_ms() - 3 * 3600_000)))[:60])

    @app.get("/weights", response_class=HTMLResponse)
    def weights(request: Request):
        vers = sorted(st.latest_all("weights_versions"), key=lambda r: r["version"], reverse=True)
        from rugstat.scorer.scorer import Scorer
        sc = Scorer.__new__(Scorer)
        sc.cfg, sc.st, sc.ctl = cfg, st, ctl
        return page(request, "weights.html", vers=vers, active=sc.active_version(),
                    default=cfg.get("default_weights", {}), rules=RULES, labels=len(st.latest_all("score_labels")),
                    need=cfg.get("grader.min_labeled_rows", 2000))

    # ------------------------------------------------------------ controls (control table only)
    @app.post("/settings")
    def settings(request: Request, key: str = Form(...), value: str = Form(...)):
        if key not in EDITABLE:
            return HTMLResponse("not editable", status_code=400)
        try:
            v = coerce_setting(key, value)
        except ValueError:
            return HTMLResponse("bad value", status_code=400)
        if key == "sizing_mode" and v not in ("manual", "auto"):
            return HTMLResponse("sizing_mode must be manual or auto", status_code=400)
        ctl.set(key, v)
        return RedirectResponse("/", status_code=303)

    @app.post("/pause")
    def pause():
        ctl.set("paused", True)
        return RedirectResponse("/", status_code=303)

    @app.post("/resume")
    def resume():
        ctl.set("paused", False)
        ctl.set("kill_reset_utc_ms", now_ms())   # restart loss counters after a kill-switch stop
        return RedirectResponse("/", status_code=303)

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
        return page(request, "live.html", ctl=c, ok=ok, why=why, gate=gate_latest(),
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

    @app.get("/api/status")
    def api_status():
        return {"status": status_files(), "control": ctl.all(), "gate": gate_latest()}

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
