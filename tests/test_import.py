from rugstat.common.ids import uuid7
from rugstat.tools.import_csv import import_csv


def test_import_idempotent_and_latest_version(make_csv, csv_root, make_pg):
    c = make_csv("collector")
    c.upsert("coins", {"mint": "M1", "name": "old", "ts_utc_ms": 1764424980000})
    c.upsert("coins", {"mint": "M1", "name": "new", "ts_utc_ms": 1764424990000})
    for i in range(3):
        c.append("snapshots", {"id": uuid7(), "mint": "M1", "source": "curve", "price_sol": 1e-8 * (i + 1),
                               "ts_utc_ms": 1764424980000 + i})
    c.close()
    pg = make_pg("admin")
    r1 = import_csv(csv_root, pg)
    assert r1["snapshots"]["rows_written"] == 3
    assert pg.get_latest("coins", {"mint": "M1"})["name"] == "new"
    r2 = import_csv(csv_root, pg)
    assert r2["snapshots"]["files_skipped"] == 1 and r2["snapshots"]["rows_written"] == 0
    assert pg.count("snapshots") == 3


def test_import_dry_run(make_csv, csv_root, make_pg):
    c = make_csv("collector")
    c.append("sol_prices", {"id": uuid7(), "sol_usd": 71.0, "source": "t"})
    c.close()
    pg = make_pg("admin")
    r = import_csv(csv_root, pg, dry_run=True)
    assert r["sol_prices"]["rows_read"] == 1 and pg.count("sol_prices") == 0
