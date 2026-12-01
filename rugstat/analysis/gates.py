"""How coins rejected by each gate did afterwards. Report only. Gates are not changed."""
from __future__ import annotations


def _outcome(price0: float, later: list[float], rugged_flag: bool) -> str:
    if not price0 or not later:
        return "unknown"
    peak = max(later)
    trough = min(later)
    if peak >= 2 * price0:
        return "plus_100"
    if rugged_flag or trough <= 0.65 * price0:
        return "rugged"
    return "neither"


def audit(scores: list[dict], prices_after: dict[str, list[float]], rugged_mints: set[str] | None = None) -> dict:
    """prices_after maps score id -> prices after the score. Missing paths stay unknown."""
    rugged_mints = rugged_mints or set()
    by_gate: dict[str, dict] = {}
    for score in scores:
        if score.get("gates_passed"):
            continue
        gate = score.get("failed_gate") or "unknown"
        bucket = by_gate.setdefault(gate, {"n": 0, "plus_100": 0, "rugged": 0, "neither": 0, "unknown": 0})
        bucket["n"] += 1
        path = prices_after.get(score.get("id")) or []
        outcome = _outcome(float(score.get("price_sol") or 0), path, score.get("mint") in rugged_mints)
        bucket[outcome] += 1
    return {"gates": by_gate, "rejected": sum(b["n"] for b in by_gate.values()), "loosened": False}
