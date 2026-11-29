from rugstat.common.ids import uuid7
from rugstat.common.time import now_ms


def seed_coin(col, mint="MINTpump1", now=None, liq=20000, mcap=60000, price=6e-8, rug_danger=False, top10=15, top1=4,
              cluster=8, dev_tokens=1e7, dev_balance=1e7, graduated=False, buys=(30, 25), sells=(10, 8)):
    now = now or now_ms()
    col.upsert("coins", {"mint": mint, "name": "Test", "ticker": "TST", "creator": "DEV1", "launch_utc_ms": now - 300_000,
                         "creator_first_buy_sol": 1.0, "creator_first_buy_tokens": dev_tokens, "eval_tier": 1,
                         "mint_authority_revoked": True, "freeze_authority_revoked": True, "supply_tokens": 1e9,
                         "graduated_utc_ms": now if graduated else None})
    col.append("snapshots", {"id": uuid7(), "mint": mint, "source": "curve", "price_sol": price, "market_cap_usd": mcap,
                             "liquidity_usd": liq, "curve_real_sol": 50, "v_sol_in_curve": 80, "v_tokens_in_curve": 80 / price,
                             "price_change_5m_pct": 20, "ts_utc_ms": now - 5000})
    col.append("snapshots", {"id": uuid7(), "mint": mint, "source": "dexscreener", "price_sol": price, "market_cap_usd": mcap,
                             "liquidity_usd": liq, "buy_count_5m": buys[1], "sell_count_5m": sells[1], "buy_volume_usd_5m": 3000,
                             "sell_volume_usd_5m": 800, "price_change_5m_pct": 20, "ts_utc_ms": now - 300_000})
    col.append("snapshots", {"id": uuid7(), "mint": mint, "source": "dexscreener", "price_sol": price, "market_cap_usd": mcap,
                             "liquidity_usd": liq, "buy_count_5m": buys[0], "sell_count_5m": sells[0], "buy_volume_usd_5m": 4000,
                             "sell_volume_usd_5m": 1000, "price_change_5m_pct": 20, "ts_utc_ms": now - 4000})
    col.append("rug_checks", {"id": uuid7(), "mint": mint, "danger": rug_danger, "top_1_holder_pct": top1,
                              "top_10_holder_pct": top10, "max_cluster_pct": cluster, "source": "rugcheck", "risks": [],
                              "ts_utc_ms": now - 3000})
    col.append("coin_events", {"id": uuid7(), "mint": mint, "kind": "dev_balance", "wallet": "DEV1",
                               "pct_of_holding": (1 - dev_balance / dev_tokens) * 100 if dev_tokens else 0,
                               "detail": {"age_s": 120}, "ts_utc_ms": now - 200_000})
    col.append("coin_events", {"id": uuid7(), "mint": mint, "kind": "early_structure",
                               "detail": {"sniper": 0.0, "bundle": 0.0}, "ts_utc_ms": now - 100_000})
    return now
