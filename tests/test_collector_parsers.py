import base64
import struct

from rugstat.collector import solana as sol
from rugstat.collector.main import Coin, Collector
from rugstat.ingest import narrative


def test_parse_bonding_curve():
    raw = b"\x00" * 8 + struct.pack("<QQQQQ?", 1_000_000_000_000_000, 40_000_000_000, 7e14.__int__(), 10_000_000_000,
                                    1_000_000_000_000_000, False) + b"\x00" * 32
    cv = sol.parse_bonding_curve(base64.b64encode(raw).decode())
    assert cv["v_tokens"] == 1e9 and cv["v_sol"] == 40 and cv["real_sol"] == 10 and cv["complete"] is False
    assert sol.curve_price_sol(cv["v_sol"], cv["v_tokens"]) == 4e-8


def test_bonding_curve_pda_known_value():
    assert sol.bonding_curve_pda("So11111111111111111111111111111111111111112") == "6PiyjiAPkp2KdZtqkyQYzVsD1Prv7t8v4TaYd8ip4YFd"


def test_parse_wallet_trades():
    W = "Wallet1111111111111111111111111111111111111"
    tx = {"slot": 5, "blockTime": 1764424980, "meta": {"err": None, "fee": 5000,
          "preBalances": [2_000_000_000, 0], "postBalances": [999_995_000, 0],
          "preTokenBalances": [], "postTokenBalances": [{"owner": W, "mint": "MINTpump", "uiTokenAmount": {"uiAmount": 1000.0}}]},
          "transaction": {"message": {"accountKeys": [{"pubkey": W}, {"pubkey": "X"}]}}}
    t = sol.parse_wallet_trades(tx, W)
    assert len(t) == 1 and t[0]["side"] == "buy" and abs(t[0]["sol_amount"] - 1.0) < 1e-9 and t[0]["token_amount"] == 1000


def test_rugcheck_parse_excludes_curve():
    c = Collector.__new__(Collector)
    coin = Coin("So11111111111111111111111111111111111111112", curve="CURVE")
    j = {"score_normalised": 10, "risks": [{"name": "x", "level": "danger"}], "token": {"supply": 1e15},
         "topHolders": [{"owner": "CURVE", "pct": 70}, {"owner": "A", "pct": 10, "insider": True}, {"owner": "B", "pct": 5}],
         "knownAccounts": {}, "insiderNetworks": [{"currentHolding": 2e14}], "totalHolders": 50}
    r = c.parse_rugcheck(coin, j)
    assert r["danger"] and r["top_1_holder_pct"] == 10 and r["top_10_holder_pct"] == 15 and r["max_cluster_pct"] == 20


def test_narrative_match():
    coin = {"mint": "M", "name": "Grok Agent", "ticker": "GAG", "launch_utc_ms": 1000_000}
    notes = [{"id": "n", "keywords": ["grok"], "source": "manual_note", "source_utc_ms": 400_000}]
    m = narrative.match_coin(coin, notes, {"ai": ["agent"]}, [])
    srcs = {x["source"]: x for x in m}
    assert srcs["manual_note"]["time_delta_s"] == 600 and "keyword_list" in srcs
