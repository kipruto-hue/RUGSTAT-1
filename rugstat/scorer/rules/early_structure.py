"""early_structure: launch-slot sniping, dev buy size, bundle share."""
from rugstat.scorer.rules.common import lin


def dev_buy_score(dev_buy_sol: float) -> float:
    if dev_buy_sol is None:
        return 0.0
    if 0.2 <= dev_buy_sol <= 3:
        return 1.0
    if dev_buy_sol < 0.2:
        return 0.5
    return lin(8 - dev_buy_sol, 0, 5)


def compute(sniper, dev_buy_sol, bundle, params=None) -> float:
    p = params or {}
    if sniper is None or bundle is None:
        return 0.0   # unmeasured -> no credit
    return (0.4 * (1 - lin(sniper, 0, p.get("sniper_full", 0.15))) + 0.3 * dev_buy_score(dev_buy_sol)
            + 0.3 * (1 - lin(bundle, 0, p.get("bundle_full", 0.25))))
