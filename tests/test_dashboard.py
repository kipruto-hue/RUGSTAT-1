from fastapi.testclient import TestClient

from rugstat.dashboard.app import create_app
from tests.helpers import seed_coin


def test_pages_and_controls(make_csv):
    seed_coin(make_csv("collector"))
    ui = make_csv("ui")
    c = TestClient(create_app(ui))
    for path in ["/", "/evaluations", "/paper", "/wallets", "/stats", "/weights", "/live", "/coin/MINTpump1", "/api/status"]:
        assert c.get(path).status_code == 200, path
    assert c.post("/settings", data={"key": "paper_size_sol", "value": "0.2"}, follow_redirects=False).status_code == 303
    assert ui.get_latest("control", {"key": "paper_size_sol"})["value"] == "0.2"
    assert c.post("/settings", data={"key": "live_enabled", "value": "true"}).status_code == 400
    assert c.post("/pause", follow_redirects=False).status_code == 303
    assert c.post("/live/size", data={"value": "5"}).status_code == 400            # above max
    assert c.post("/live/confirm", data={"phrase": "I ACCEPT LIVE TRADING RISK"}).status_code == 400  # gates not passed
    assert c.post("/reset-paper", data={"confirm": "RESET"}, follow_redirects=False).status_code == 303
    assert c.post("/weights/approve", data={"version": "w-9999"}).status_code == 400
