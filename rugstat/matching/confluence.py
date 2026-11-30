"""Confluence: 2 or more independent quality clusters buy a $10K+ coin inside the window."""
from __future__ import annotations


def confluence_clusters(buys: list[dict], *, now_ms: int, window_ms: int = 600_000,
                        min_mcap: float = 10_000) -> dict:
    """buys: wallet, cluster_id, tier, ts, mcap. A cluster counts once. Excluded and bots add nothing."""
    recent = []
    for buy in buys:
        ts = int(buy.get("ts") or 0)
        mcap = buy.get("mcap")
        tier = buy.get("tier") or "Watch"
        if now_ms - ts > window_ms or ts > now_ms:
            continue
        if mcap is None or float(mcap) < min_mcap:
            continue
        if tier not in ("A", "B"):
            continue
        recent.append(buy)
    clusters = {}
    for buy in recent:
        cid = buy.get("cluster_id") or buy.get("wallet")
        clusters.setdefault(cid, buy.get("tier"))
    n = len(clusters)
    points = 8 if n >= 3 else 5 if n >= 2 else 0
    mult = 1.20 if n >= 3 else 1.10 if n >= 2 else 1.0
    return {"clusters_n": n, "clusters": sorted(clusters), "points": points, "size_mult": mult, "fired": n >= 2}
