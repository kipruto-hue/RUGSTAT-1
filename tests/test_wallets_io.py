from rugstat.dashboard.wallets_io import append_wallets, parse_wallet_csv, valid_address

ADDR = "1" * 32
ADDR2 = "2" * 44


def test_address_rules():
    assert valid_address(ADDR)
    assert valid_address(ADDR2)
    assert not valid_address("0OIl" + "1" * 30)  # 0, O, I, l are not base58
    assert not valid_address("1" * 31)
    assert not valid_address("1" * 45)


def test_parse_and_append_dedupes(tmp_path):
    text = f"name,address\nNorth,{ADDR}\nBad,not-an-addr\nNorth,{ADDR}\nKestrel,{ADDR2}\n"
    rows, errors = parse_wallet_csv(text)
    assert [r["wallet"] for r in rows] == [ADDR, ADDR2]
    assert any("not-an-addr" in e for e in errors)
    assert any("duplicate" in e for e in errors)
    path = tmp_path / "tracked_wallets.csv"
    first = append_wallets(path, rows)
    assert [r["wallet"] for r in first["added"]] == [ADDR, ADDR2]
    second = append_wallets(path, rows)
    assert second["added"] == []
    assert set(second["skipped"]) == {ADDR, ADDR2}
    body = path.read_text(encoding="utf-8")
    assert body.count(ADDR) == 1
    assert "North" in body and "Kestrel" in body
