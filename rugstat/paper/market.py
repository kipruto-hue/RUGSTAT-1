"""Read-only market view used by the Test Engine and Exit Manager."""
from __future__ import annotations


def latest_price(st, mint: str, since_ms: int) -> dict | None:
    """Most recent snapshot with a price (curve preferred while not graduated)."""
    snaps = [s for s in st.recent("snapshots", since_ms, mint=mint) if s.get("price_sol")]
    if not snaps:
        return None
    last = snaps[-1]
    return {"ts": last["ts_utc_ms"], "price_sol": last["price_sol"], "mcap_usd": last.get("market_cap_usd"),
            "liquidity_usd": last.get("liquidity_usd"),
            "v_sol": last.get("v_sol_in_curve"), "v_tokens": last.get("v_tokens_in_curve"),
            "graduated": bool(last.get("curve_complete")) or (last["source"] == "dexscreener" and not last.get("v_sol_in_curve")
                                                              and not any(s["source"] in ("curve", "pumpportal") for s in snaps[-5:])),
            "sol_usd": last.get("sol_usd"), "source": last["source"]}


def first_price_after(st, mint: str, after_ms: int) -> dict | None:
    snaps = [s for s in st.recent("snapshots", after_ms, mint=mint) if s.get("price_sol")]
    if not snaps:
        return None
    s = snaps[0]
    curve = next((x for x in snaps if x["source"] in ("curve", "pumpportal")), None)
    return {"ts": s["ts_utc_ms"], "price_sol": s["price_sol"], "mcap_usd": s.get("market_cap_usd"),
            "liquidity_usd": s.get("liquidity_usd"),
            "v_sol": (curve or s).get("v_sol_in_curve"), "v_tokens": (curve or s).get("v_tokens_in_curve"),
            "graduated": bool(s.get("curve_complete")), "sol_usd": s.get("sol_usd"), "source": s["source"]}
