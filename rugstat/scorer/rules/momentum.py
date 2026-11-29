"""momentum: holder growth over 10 min + 5-min price change, capped when overextended."""
from rugstat.scorer.rules.common import lin


def compute(holders_now, holders_10m_ago, price_change_5m_pct, params=None, growth=None) -> float:
    p = params or {}
    if growth is None:
        if holders_now is None or holders_10m_ago is None:
            g = 0.0
        else:
            g = (holders_now - holders_10m_ago) / max(holders_10m_ago, 1)
    else:
        g = growth
    pc5 = price_change_5m_pct or 0.0
    m = 0.5 * lin(g, 0, p.get("holders_growth_full", 0.30)) + 0.5 * lin(pc5, 0, p.get("pc5_full", 25))
    if pc5 > p.get("overextended_pc5", 150):
        m = min(m, 0.5)
    return m
