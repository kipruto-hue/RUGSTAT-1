"""narrative_match = max(src * rec) over keyword matches."""
from rugstat.scorer.rules.common import lin

DEFAULT_SRC = {"manual_note": 1.0, "manual": 1.0, "pumpfun_tracked_callout": 1.0, "pumpfun_api": 1.0,
               "dexscreener_meta": 0.5}


def rec(time_delta_s: float) -> float:
    m = abs(time_delta_s) / 60
    if m <= 15:
        return 1.0
    return lin(120 - m, 0, 105)


def compute(matches: list[dict], params=None) -> float:
    p = params or {}
    srcmap = p.get("narrative_src") or DEFAULT_SRC
    best = 0.0
    for m in matches:
        src = srcmap.get(m.get("source"), 0.5)
        best = max(best, src * rec(m.get("time_delta_s") or 0))
    return best
