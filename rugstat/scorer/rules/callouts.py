"""callout_signal: unique callers in the recent window. Weight stays 0 until the grader shows it helps."""
from rugstat.scorer.rules.common import lin


def compute(unique_callers, params=None) -> float:
    p = params or {}
    if unique_callers is None:
        return 0.0
    return lin(float(unique_callers), 0, p.get("callout_full_unique", 5))
