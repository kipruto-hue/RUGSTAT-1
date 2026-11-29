"""Paper account resume and crash recovery. No network."""
import json
from pathlib import Path

from rugstat.common.durable import backup_data, flush_all, repair_truncated_csv
from rugstat.common.ids import uuid7
from rugstat.paper.account import PaperAccount
from rugstat.paper.engine import PaperEngine
from rugstat.storage.csv_backend import CsvStorage
from tests.helpers import seed_coin
from tests.test_paper import alert, engine


def test_account_resumes_and_resets_only_on_purpose(tmp_path):
    path = tmp_path / "paper_account.json"
    first = PaperAccount(path, 1000, "run-0001")
    assert first.cash_usd == 1000
    first.debit(40)
    again = PaperAccount(path, 1000, "run-0001")
    assert again.cash_usd == 960
    archived = again.reset("run-0002", 1000)
    assert again.cash_usd == 1000
    assert archived is not None and json.loads(archived.read_text(encoding="utf-8"))["cash_usd"] == 960
    assert json.loads(path.read_text(encoding="utf-8"))["run_id"] == "run-0002"


def test_refills_when_cash_is_short(make_csv):
    col = make_csv("collector")
    seed_coin(col)
    col.append("sol_prices", {"id": uuid7(), "sol_usd": 100, "source": "test"})
    e = engine(make_csv)
    acct = PaperAccount(e.account_path(), 1000, e.run_id())
    acct.state["cash_usd"] = 1
    acct.save()
    e._acct = acct
    opened = e.on_alert(alert())
    assert opened and opened["status"] == "open"
    assert abs(e.account().cash_usd - (1000 - 0.14 * 100)) < 0.05
    assert e.run_id() == "run-0002"
    assert any((e.account_path().parent / "paper_runs").glob("*.json"))


def test_sizes_from_equity_when_sol_price_is_logged(make_csv):
    col = make_csv("collector")
    seed_coin(col)
    col.append("sol_prices", {"id": uuid7(), "sol_usd": 100, "source": "test"})
    e = engine(make_csv)
    PaperAccount(e.account_path(), 1000, e.run_id())
    from rugstat.common.control import Controls
    Controls(make_csv("ui")).set("sizing_mode", "auto")
    e.ctl._t = 0
    # 5% of $1000 = $50 = 0.5 SOL, capped by auto_max_sol 0.5
    assert e.size() == 0.5


def test_torn_csv_line_is_repaired(tmp_path):
    st = CsvStorage("collector", tmp_path)
    st.append("sol_prices", {"id": uuid7(), "sol_usd": 150, "source": "test"})
    st.close()
    path = next(tmp_path.rglob("*.csv"))
    path.write_bytes(path.read_bytes() + b"torn-partial")
    assert repair_truncated_csv(path)
    assert b"torn-partial" not in path.read_bytes()
    assert path.read_bytes().endswith(b"\n")
    reopened = CsvStorage("reader", tmp_path)
    assert len(reopened.latest_all("sol_prices")) == 1
    assert reopened.latest_all("sol_prices")[0]["sol_usd"] == 150


def test_kill_mid_write_recovers_complete_rows_only(tmp_path):
    folder = tmp_path / "sol_prices" / "2026-01-01"
    folder.mkdir(parents=True)
    path = folder / "sol_prices__collector__1.csv"
    header = "id,sol_usd,source,ts_utc_ms,local_ts,local_hour,local_dow\n"
    from rugstat.common.time import now_ms
    ts = now_ms()
    good = f"aaaaaaaa-aaaa-aaaa-aaaa-aaaaaaaaaaaa,150,test,{ts},t,0,1\n"
    path.write_bytes((header + good + "bbbbbbbb-bbbb-bbbb-bbbb-bbbbbbbbbbbb,999,cut").encode())
    st = CsvStorage("reader", tmp_path)
    rows = st.latest_all("sol_prices")
    assert len(rows) == 1
    assert rows[0]["sol_usd"] == 150
    assert b"cut" not in path.read_bytes()


def test_backup_keeps_seven(tmp_path):
    data = tmp_path / "data"
    (data / "csv").mkdir(parents=True)
    (data / "csv" / "note.txt").write_text("keep", encoding="utf-8")
    made = []
    for _ in range(8):
        made.append(backup_data(data, keep=7))
    left = list((data / "backups").glob("rugstat-*.zip"))
    assert len(left) == 7
    import zipfile
    with zipfile.ZipFile(made[-1]) as zf:
        assert "csv/note.txt" in zf.namelist()
        assert all(not name.startswith("backups/") for name in zf.namelist())


def test_flush_logs_saved_line(tmp_path, caplog):
    st = CsvStorage("collector", tmp_path)
    st.append("sol_prices", {"id": uuid7(), "sol_usd": 10, "source": "test"})
    import logging
    caplog.set_level(logging.INFO)
    n = flush_all()
    assert n >= 1
    assert "saved" in caplog.text and "state flushed" in caplog.text
