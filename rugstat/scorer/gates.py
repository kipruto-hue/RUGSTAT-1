"""Step A - hard gates. Any failure -> score 0. Missing data fails closed."""
from __future__ import annotations

GATE_ORDER = ["authorities", "rugcheck_danger", "cluster", "dev_dump", "liquidity"]


def evaluate(x: dict, g: dict) -> tuple[bool, str | None, dict]:
    """x keys: mint_authority_revoked, freeze_authority_revoked, rug_danger, rug_report_missing,
    rpc_holders_ok, max_cluster_pct, dev_sold_pct_10m, liquidity_usd.
    Returns (passed, first_failed_gate, detail)."""
    d: dict = {}
    failed: list[str] = []

    ma, fa = x.get("mint_authority_revoked"), x.get("freeze_authority_revoked")
    if ma is None or fa is None:
        d["authorities"] = "missing"
        failed.append("authorities")
    elif g.get("authorities_required", True) and not (ma and fa):
        d["authorities"] = "not_revoked"
        failed.append("authorities")
    else:
        d["authorities"] = "ok"

    danger = x.get("rug_danger")
    if danger is True and g.get("rugcheck_danger_fails", True):
        d["rugcheck_danger"] = True
        failed.append("rugcheck_danger")
    elif danger is None:
        if g.get("allow_missing_rugcheck_with_rpc", True) and x.get("rpc_holders_ok"):
            d["rugcheck_danger"] = "missing_rpc_standin"
        else:
            d["rugcheck_danger"] = "missing"
            failed.append("rugcheck_danger")
    else:
        d["rugcheck_danger"] = False

    cl = x.get("max_cluster_pct")
    d["max_cluster_pct"] = cl
    if cl is None:
        failed.append("cluster")
    elif cl > g.get("max_cluster_pct", 25):
        failed.append("cluster")

    dev = x.get("dev_sold_pct_10m")
    d["dev_sold_pct_10m"] = dev
    if dev is None or dev > g.get("dev_dump_pct", 50):
        failed.append("dev_dump")

    liq = x.get("liquidity_usd")
    d["liquidity_usd"] = liq
    if liq is None or liq < g.get("liquidity_min_usd", 10_000):
        failed.append("liquidity")

    failed.sort(key=GATE_ORDER.index)
    d["failed"] = failed
    return (not failed, failed[0] if failed else None, d)
