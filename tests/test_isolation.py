"""Isolation and safety: the Test Engine cannot reach trading code; no key material in the repo."""
import ast
import re
from pathlib import Path

from rugstat.gatekeeper.gatekeeper import live_lock
from rugstat.common.time import now_ms

ROOT = Path(__file__).resolve().parents[1]


def imports_of(pkg: Path) -> set[str]:
    out = set()
    for f in pkg.rglob("*.py"):
        for node in ast.walk(ast.parse(f.read_text(encoding="utf-8"))):
            if isinstance(node, ast.Import):
                out |= {a.name for a in node.names}
            elif isinstance(node, ast.ImportFrom) and node.module:
                out.add(node.module)
    return out


def test_paper_engine_cannot_import_trading_or_network():
    imps = imports_of(ROOT / "rugstat" / "paper")
    banned = ("rugstat.gatekeeper", "rugstat.collector", "httpx", "websockets", "requests", "solders", "subprocess")
    assert not [i for i in imps if i.startswith(banned)], imps
    src = "\n".join(f.read_text(encoding="utf-8") for f in (ROOT / "rugstat" / "paper").rglob("*.py"))
    assert "pumpportal.fun/api/trade" not in src and "order_requests" not in src


def test_no_private_keys_committed():
    pat = re.compile(r"\[\s*(\d{1,3}\s*,\s*){63}\d{1,3}\s*\]")
    for f in ROOT.rglob("*"):
        if any(p in f.parts for p in (".venv", "target", "data", "__pycache__", ".git")) or not f.is_file():
            continue
        if f.suffix in (".py", ".rs", ".json", ".yaml", ".toml", ".env", ".example", ".csv", ".md", ".txt"):
            assert not pat.search(f.read_text(encoding="utf-8", errors="ignore")), f
    gi = (ROOT / ".gitignore").read_text()
    for needle in ("*keypair*", ".env", "data/", "*.key"):
        assert needle in gi


def test_live_lock_defaults_locked():
    ok, why = live_lock({"live_size_sol": 0}, None, now_ms())
    assert not ok and any("0 (locked)" in w for w in why)
    gate = {"all_passed": True, "paper_trades_n": 210,
            "detail": {"progress": {"n": 210, "win_rate": 0.6, "net_pnl_sol": 1.2}}}
    ctl = {"live_enabled": True, "live_confirmed_utc_ms": now_ms(), "live_size_sol": 0.1, "live_max_size_sol": 0.25}
    assert live_lock(ctl, gate, now_ms())[0]
    assert not live_lock(dict(ctl, live_confirmed_utc_ms=now_ms() - 25 * 3600_000), gate, now_ms())[0]
    assert not live_lock(ctl, dict(gate, paper_trades_n=199), now_ms())[0]
    assert not live_lock(dict(ctl, live_size_sol=1.0), gate, now_ms())[0]


def test_gatekeeper_blocks_until_unlocked(make_csv):
    from rugstat.common.control import Controls
    from rugstat.common.ids import uuid7
    from rugstat.gatekeeper.gatekeeper import Gatekeeper
    gk = Gatekeeper(storage=make_csv("gatekeeper"))
    a = {"alert_id": uuid7(), "mint": "M", "payload": {"score": 80}}
    assert gk.on_alert(a) is None and not gk.st.latest_all("order_requests")
    make_csv("grader").append("gate_status", {"id": uuid7(), "all_passed": True, "paper_trades_n": 210,
                                              "detail": {"progress": {"n": 210, "win_rate": 0.6, "net_pnl_sol": 1.2}}})
    ui = Controls(make_csv("ui"))
    ui.set("live_enabled", True)
    ui.set("live_confirmed_utc_ms", now_ms())
    ui.set("live_size_sol", 0.05)
    gk.ctl._t = 0
    r = gk.on_alert(dict(a, alert_id=uuid7()))
    assert r and r["payload"]["amount_sol"] == 0.05 and r["payload"]["schema"] == "order_request.v1"
