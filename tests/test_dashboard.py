import errno
import socket

import pytest
from fastapi.testclient import TestClient

from rugstat.common.config import DEFAULT_DASHBOARD_PORT, DASHBOARD_PORT_IN_USE_EXIT, Config, load_config
from rugstat.dashboard.app import address_in_use, create_app, ensure_dashboard_port_free, normalize_profile
from tests.helpers import seed_coin


def test_pages_and_controls(make_csv):
    seed_coin(make_csv("collector"))
    ui = make_csv("ui")
    c = TestClient(create_app(ui))
    for path in ["/", "/evaluations", "/paper", "/wallets", "/matrix", "/ml", "/stats", "/weights", "/live", "/coin/MINTpump1",
                 "/timing", "/traders", "/help", "/settings", "/api/status", "/api/timing", "/api/feed"]:
        assert c.get(path).status_code == 200, path
    assert c.post("/settings", data={"key": "paper_size_sol", "value": "0.2"}, follow_redirects=False).status_code == 303
    assert ui.get_latest("control", {"key": "paper_size_sol"})["value"] == "0.2"
    assert c.post("/settings", data={"key": "live_enabled", "value": "true"}).status_code == 400
    assert c.post("/pause", follow_redirects=False).status_code == 303
    assert c.post("/live/size", data={"value": "5"}).status_code == 400            # above max
    assert c.post("/live/confirm", data={"phrase": "I ACCEPT LIVE TRADING RISK"}).status_code == 400  # gates not passed
    assert c.post("/reset-paper", data={"confirm": "RESET"}, follow_redirects=False).status_code == 303
    assert c.post("/weights/approve", data={"version": "w-9999"}).status_code == 400


def test_wallets_page_renders_sparse_profiles(make_csv):
    """Empty profiles, a name-only profile, and 337 wallets with no trades must not 500."""
    store = make_csv("profiler")
    ui = make_csv("ui")
    addresses = [f"W{i:043d}" for i in range(337)]
    for i, addr in enumerate(addresses):
        store.upsert("tracked_wallets", {"wallet": addr, "label": "Ada" if i == 1 else f"n{i}", "active": True})
    store.upsert("whale_profiles", {"wallet": addresses[0], "as_of_date": "2026-11-29"})
    store.upsert("whale_profiles", {"wallet": addresses[1], "as_of_date": "2026-11-29", "label": "Ada"})
    assert normalize_profile({})["win_rate_after_fees"] is None
    assert normalize_profile({"wallet": addresses[1], "label": "Ada"})["net_pnl_sol_30d"] is None
    response = TestClient(create_app(ui)).get("/wallets")
    assert response.status_code == 200, response.text
    assert response.text.count("no data yet") >= 337


def test_dashboard_port_default_and_env_override(monkeypatch):
    monkeypatch.delenv("RUGSTAT_DASHBOARD_PORT", raising=False)
    assert Config({}).dashboard_port == DEFAULT_DASHBOARD_PORT == 8790
    assert Config({"dashboard": {"port": 9000}}).dashboard_port == 9000
    assert load_config().get("dashboard.port") == 8790
    assert load_config().dashboard_port == 8790
    monkeypatch.setenv("RUGSTAT_DASHBOARD_PORT", "  8794 ")
    assert Config({"dashboard": {"port": 9000}}).dashboard_port == 8794
    assert load_config().dashboard_port == 8794
    monkeypatch.setenv("RUGSTAT_DASHBOARD_PORT", "   ")
    assert Config({"dashboard": {"port": 9000}}).dashboard_port == 9000


def test_address_in_use_covers_windows_10048():
    assert address_in_use(OSError(errno.EADDRINUSE, "Address already in use"))
    win = OSError(0, "Only one usage of each socket address (protocol/network address/port) is normally permitted")
    assert address_in_use(win)  # message match
    win.winerror = 10048
    assert address_in_use(win)
    assert address_in_use(OSError(10048, "WinError 10048"))
    assert not address_in_use(OSError(errno.EACCES, "Permission denied"))
    assert not address_in_use(RuntimeError("address already in use"))


def test_busy_port_exits_48_and_names_the_port(capsys, monkeypatch):
    monkeypatch.delenv("RUGSTAT_SUPERVISED", raising=False)
    held = socket.socket()
    held.bind(("127.0.0.1", 0))
    held.listen(1)
    port = held.getsockname()[1]
    try:
        with pytest.raises(SystemExit) as raised:
            ensure_dashboard_port_free("127.0.0.1", port)
        assert raised.value.code == DASHBOARD_PORT_IN_USE_EXIT == 48
    finally:
        held.close()
    err = capsys.readouterr().err
    assert f"port {port} is already in use" in err
    assert "RUGSTAT_DASHBOARD_PORT" in err
    assert "config/config.yaml" in err
    assert "collector" in err


def test_supervised_busy_port_is_silent(capsys, monkeypatch):
    monkeypatch.setenv("RUGSTAT_SUPERVISED", "1")
    held = socket.socket()
    held.bind(("127.0.0.1", 0))
    port = held.getsockname()[1]
    try:
        with pytest.raises(SystemExit) as raised:
            ensure_dashboard_port_free("127.0.0.1", port)
        assert raised.value.code == 48
    finally:
        held.close()
    assert capsys.readouterr().err == ""


def test_free_port_probe_succeeds():
    ensure_dashboard_port_free("127.0.0.1", 0)
