"""Outcome labels for every gates-passed score: returns at 30 m / 1 h / 24 h, peak in 1 h,
and label = 1 if 2x was reached before -35% (within 24 h), else 0."""
from __future__ import annotations

H = 3600_000


def compute_label(p0: float, series: list[tuple[int, float]], t0: int, now: int) -> dict:
    """series: [(ts, price)] after t0 (sorted)."""
    out = {"ret_30m": None, "ret_1h": None, "ret_24h": None, "peak_1h": None, "label": None, "complete": False}
    if not p0:
        return out

    def at(dt):
        if now < t0 + dt:
            return None
        cands = [p for ts, p in series if t0 + dt <= ts <= t0 + dt + max(dt * 0.25, 600_000)]
        if cands:
            return cands[0] / p0 - 1
        before = [p for ts, p in series if ts <= t0 + dt]
        return (before[-1] / p0 - 1) if before else None

    out["ret_30m"], out["ret_1h"], out["ret_24h"] = at(H // 2), at(H), at(24 * H)
    in1h = [p for ts, p in series if ts <= t0 + H]
    if now >= t0 + H and in1h:
        out["peak_1h"] = max(in1h) / p0 - 1
    for ts, p in series:
        if ts > t0 + 24 * H:
            break
        if p >= 2 * p0:
            out["label"] = 1
            break
        if p <= 0.65 * p0:
            out["label"] = 0
            break
    if out["label"] is None and now >= t0 + 24 * H:
        out["label"] = 0
    out["complete"] = now >= t0 + 24 * H or out["label"] is not None and now >= t0 + 24 * H
    if now >= t0 + 25 * H:
        out["complete"] = True
    return out


def update_labels(st, now: int) -> int:
    done = {l["score_id"]: l for l in st.latest_all("score_labels")}
    n = 0
    scores = [s for s in st.recent("scores", now - 26 * H) if s.get("gates_passed") and s.get("price_sol")]
    for s in scores:
        prev = done.get(s["id"])
        if prev and prev.get("complete"):
            continue
        t0 = s["ts_utc_ms"]
        if now - t0 < H // 2:
            continue
        series = [(x["ts_utc_ms"], x["price_sol"]) for x in st.recent("snapshots", t0, mint=s["mint"]) if x.get("price_sol")]
        res = compute_label(s["price_sol"], series, t0, now)
        if prev and all(prev.get(k) == res[k] for k in res):
            continue
        st.upsert("score_labels", {"score_id": s["id"], "mint": s["mint"], "score_utc_ms": t0,
                                   "price_sol_at_score": s["price_sol"], **res})
        n += 1
    return n
