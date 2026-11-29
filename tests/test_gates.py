from rugstat.scorer.gates import evaluate

G = {"authorities_required": True, "rugcheck_danger_fails": True, "allow_missing_rugcheck_with_rpc": True,
     "max_cluster_pct": 25, "dev_dump_pct": 50, "liquidity_min_usd": 10000}


def ok(**kw):
    x = {"mint_authority_revoked": True, "freeze_authority_revoked": True, "rug_danger": False,
         "rpc_holders_ok": True, "max_cluster_pct": 10, "dev_sold_pct_10m": 0, "liquidity_usd": 12000}
    x.update(kw)
    return x


def test_all_pass():
    p, f, d = evaluate(ok(), G)
    assert p and f is None and d["failed"] == []


def test_authorities():
    assert evaluate(ok(mint_authority_revoked=False), G)[1] == "authorities"
    assert evaluate(ok(freeze_authority_revoked=False), G)[1] == "authorities"
    assert evaluate(ok(mint_authority_revoked=None), G)[1] == "authorities"  # missing fails closed


def test_rugcheck_danger_and_missing():
    assert evaluate(ok(rug_danger=True), G)[1] == "rugcheck_danger"
    p, f, d = evaluate(ok(rug_danger=None, rpc_holders_ok=True), G)
    assert p and d["rugcheck_danger"] == "missing_rpc_standin"
    assert evaluate(ok(rug_danger=None, rpc_holders_ok=False), G)[1] == "rugcheck_danger"


def test_cluster_edge():
    assert evaluate(ok(max_cluster_pct=25), G)[0]
    assert evaluate(ok(max_cluster_pct=25.01), G)[1] == "cluster"
    assert evaluate(ok(max_cluster_pct=None), G)[1] == "cluster"


def test_dev_dump_edge():
    assert evaluate(ok(dev_sold_pct_10m=50), G)[0]
    assert evaluate(ok(dev_sold_pct_10m=50.1), G)[1] == "dev_dump"
    assert evaluate(ok(dev_sold_pct_10m=None), G)[1] == "dev_dump"


def test_liquidity_edge():
    assert evaluate(ok(liquidity_usd=10000), G)[0]
    assert evaluate(ok(liquidity_usd=9999.99), G)[1] == "liquidity"
    assert evaluate(ok(liquidity_usd=None), G)[1] == "liquidity"


def test_first_failed_in_order_and_all_listed():
    p, f, d = evaluate(ok(liquidity_usd=1, mint_authority_revoked=False), G)
    assert f == "authorities" and d["failed"] == ["authorities", "liquidity"]
