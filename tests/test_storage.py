import gzip
import os

import pytest

from rugstat.common.ids import uuid7
from rugstat.common.time import now_ms, stamp
from rugstat.storage.base import WriteForbidden
from rugstat.storage.csv_backend import gzip_old_days, iter_csv_file
from rugstat.storage.registry import SHARED, T, ddl
from rugstat.storage.writers import WRITERS, can_write


def test_every_table_has_double_timestamps():
    for name, t in T.items():
        cols = t.column_names
        for c, _ in SHARED:
            assert c in cols, (name, c)
        assert any("local_ts" in s for s in ddl(name)), name


def test_stamp_local_time_nairobi():
    s = stamp(1764424980123)  # 2025-11-29T14:03:00.123Z
    assert s["local_ts"] == "2025-11-29T17:03:00.123+03:00"
    assert s["local_hour"] == 17 and s["local_dow"] == 6


def test_ddl_partitioned_tables_have_ts_in_pk():
    for name, t in T.items():
        if t.partitioned:
            assert "ts_utc_ms" in (t.pk or t.key)


def test_writer_matrix_live_trades_only_trader():
    for w, tables in WRITERS.items():
        if w not in ("admin", "trader"):
            assert "live_trades" not in tables and "order_results" not in tables, w
    assert not can_write("paper", "scores")
    assert can_write("paper", "paper_trades")


def test_roundtrip_and_latest_version(make_any):
    col = make_any("collector")
    col.upsert("coins", {"mint": "M1", "name": "a", "eval_tier": 0, "creator_first_buy_sol": 0.5})
    col.upsert("coins", {"mint": "M1", "name": "b", "eval_tier": 1, "creator_first_buy_sol": 0.5})
    sid = uuid7()
    col.append("snapshots", {"id": sid, "mint": "M1", "source": "curve", "price_sol": 2.8e-8, "curve_complete": False,
                             "market_cap_usd": 1234.5})
    col.append("rug_checks", {"id": uuid7(), "mint": "M1", "risks": [{"name": "x", "level": "warn"}], "danger": False})
    reader = make_any("reader")
    c = reader.get_latest("coins", {"mint": "M1"})
    assert c["name"] == "b" and c["eval_tier"] == 1 and c["creator_first_buy_sol"] == 0.5
    s = reader.recent("snapshots", 0, mint="M1")
    assert len(s) == 1 and s[0]["price_sol"] == 2.8e-8 and s[0]["curve_complete"] is False
    assert s[0]["local_ts"] and s[0]["ts_utc_ms"] > 0
    r = reader.recent("rug_checks", 0, mint="M1")[0]
    assert r["risks"][0]["level"] == "warn"
    assert len(reader.latest_all("coins")) == 1
    assert reader.count("snapshots") == 1


def test_forbidden_writes_refused(make_any):
    p = make_any("paper")
    with pytest.raises(WriteForbidden):
        p.append("scores", {"id": uuid7(), "mint": "x", "gates_passed": False, "total_score": 0})
    with pytest.raises(WriteForbidden):
        p.append("live_trades", {"id": uuid7(), "mint": "x", "side": "long", "status": "open"})
    ui = make_any("ui")
    with pytest.raises(WriteForbidden):
        ui.append("paper_trades", {"id": uuid7(), "mint": "x", "side": "long", "status": "open"})


def test_unknown_column_rejected(make_csv):
    s = make_csv("collector")
    with pytest.raises(KeyError):
        s.append("coins", {"mint": "x", "bogus": 1})


def test_csv_layout_and_torn_line(make_csv, csv_root):
    s = make_csv("collector")
    s.append("sol_prices", {"id": uuid7(), "sol_usd": 71.79, "source": "t"})
    files = list((csv_root / "sol_prices").rglob("*.csv"))
    assert len(files) == 1 and files[0].name.startswith("sol_prices__collector__")
    with open(files[0], "a", encoding="utf-8") as f:
        f.write("torn,partial")  # no newline: crash mid-write
    rows = list(iter_csv_file("sol_prices", files[0]))
    assert len(rows) == 1 and rows[0]["sol_usd"] == 71.79


def test_csv_gzip_rotation_readable(make_csv, csv_root):
    s = make_csv("collector")
    old = now_ms() - 3 * 86_400_000
    s.append("sol_prices", {"id": uuid7(), "sol_usd": 70.0, "source": "t", "ts_utc_ms": old})
    s.close()
    assert gzip_old_days(csv_root) == 1
    assert list((csv_root / "sol_prices").rglob("*.csv.gz"))
    r = make_csv("reader")
    assert [x["sol_usd"] for x in r.scan("sol_prices", old - 1, old + 1)] == [70.0]


def test_parity_csv_vs_pg(make_csv, make_pg):
    rows = [{"id": uuid7(), "mint": f"M{i}", "source": "curve", "price_sol": 1e-8 * (i + 1),
             "curve_real_sol": 1.5 * i, "curve_complete": i % 2 == 0, "ts_utc_ms": now_ms() - 1000 + i} for i in range(5)]
    a, b = make_csv("collector"), make_pg("collector")
    a.append_many("snapshots", rows)
    b.append_many("snapshots", rows)
    ra = sorted(make_csv("reader").recent("snapshots", 0), key=lambda r: r["mint"])
    rb = sorted(b.recent("snapshots", 0), key=lambda r: r["mint"])
    assert ra == rb


@pytest.mark.asyncio
async def test_subscribe_csv(make_csv):
    import asyncio
    sc = make_csv("scorer")
    sub = make_csv("paper")
    got = []

    async def consume():
        async for r in sub.subscribe("alerts", since_utc_ms=now_ms() - 1000, poll_s=0.05):
            got.append(r)
            break
    t = asyncio.create_task(consume())
    await asyncio.sleep(0.1)
    sc.publish("alerts", {"alert_id": uuid7(), "mint": "M", "tier": "normal", "payload": {"a": 1}})
    await asyncio.wait_for(t, 5)
    assert got and got[0]["payload"] == {"a": 1}
