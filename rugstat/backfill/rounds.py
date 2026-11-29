"""FIFO rounds with partial exits. One closed slice per sell that consumes a buy."""
from __future__ import annotations

from collections import defaultdict, deque


def _time(row: dict) -> int:
    return int(row.get("block_utc_ms") or row.get("ts_utc_ms") or 0)


def build_rounds(trades: list[dict]) -> list[dict]:
    groups = defaultdict(list)
    for row in trades:
        if row.get("wallet") and row.get("mint") and row.get("side") in ("buy", "sell"):
            groups[(row["wallet"], row["mint"])].append(row)
    out = []
    for (wallet, mint), rows in groups.items():
        rows.sort(key=_time)
        lots: deque = deque()
        for row in rows:
            tokens = float(row.get("token_amount") or 0)
            sol = float(row.get("sol_amount") or 0)
            if tokens <= 0:
                continue
            if row["side"] == "buy":
                lots.append({
                    "tokens": tokens,
                    "sol": sol,
                    "entry_ms": _time(row),
                    "entry_mcap": row.get("mcap_at_entry") if row.get("mcap_at_entry") is not None else row.get("mcap_at_trade_usd"),
                    "entry_price": row.get("price_sol"),
                    "entry_age_s": row.get("coin_age_s"),
                    "crossed_10k_utc_ms": row.get("crossed_10k_utc_ms"),
                })
                continue
            remaining = tokens
            while remaining > 1e-12 and lots:
                lot = lots[0]
                take = min(lot["tokens"], remaining)
                frac_lot = take / lot["tokens"] if lot["tokens"] else 0
                frac_sell = take / tokens if tokens else 0
                cost = lot["sol"] * frac_lot
                proceeds = sol * frac_sell
                fee = float(row.get("fees_sol") or 0) * frac_sell
                entry_mcap = lot["entry_mcap"]
                exit_mcap = row.get("mcap_at_trade_usd")
                multiple = None
                if entry_mcap and exit_mcap and float(entry_mcap) > 0 and float(exit_mcap) > 0:
                    multiple = float(exit_mcap) / float(entry_mcap)
                elif lot["entry_price"] and row.get("price_sol") and float(lot["entry_price"]) > 0:
                    multiple = float(row["price_sol"]) / float(lot["entry_price"])
                hold_s = int((_time(row) - lot["entry_ms"]) / 1000) if lot["entry_ms"] else None
                lot["tokens"] -= take
                lot["sol"] -= cost
                remaining -= take
                closed = lot["tokens"] <= 1e-9
                if closed:
                    lots.popleft()
                out.append({
                    "wallet": wallet,
                    "mint": mint,
                    "entry_ms": lot["entry_ms"],
                    "exit_ms": _time(row),
                    "hold_s": hold_s,
                    "entry_mcap_usd": entry_mcap,
                    "size_sol": cost,
                    "pnl_sol": proceeds - cost - fee,
                    "multiple": multiple,
                    "entry_age_s": lot["entry_age_s"],
                    "mcap_at_entry": lot["entry_mcap"],
                    "crossed_10k_utc_ms": lot.get("crossed_10k_utc_ms"),
                    "partial": not closed or remaining > 1e-9,
                    "sell_signature": row.get("signature"),
                })
    return out


def wallet_stats(rounds: list[dict], span_ms: int | None = None) -> dict:
    """Per-wallet figures. None when there is nothing to divide by. n is always real."""
    closed = [r for r in rounds if r.get("exit_ms")]
    n = len(closed)
    if not n:
        return {"n": 0, "trades_per_month": None, "win_rate": None, "median_multiple": None,
                "mean_multiple": None, "median_hold_s": None, "avg_entry_age_s": None}
    times = [r["entry_ms"] for r in closed if r.get("entry_ms")]
    if span_ms is None and times:
        span_ms = max(times) - min(times)
    months = max((span_ms or 0) / (30.44 * 86_400_000), 1.0)
    multiples = [r["multiple"] for r in closed if r.get("multiple")]
    holds = [r["hold_s"] for r in closed if r.get("hold_s") is not None]
    ages = [r["entry_age_s"] for r in closed if r.get("entry_age_s") is not None]
    wins = sum(1 for r in closed if (r.get("pnl_sol") or 0) > 0)

    def med(xs):
        if not xs:
            return None
        s = sorted(xs)
        n_ = len(s)
        return s[n_ // 2] if n_ % 2 else 0.5 * (s[n_ // 2 - 1] + s[n_ // 2])

    return {
        "n": n,
        "trades_per_month": n / months,
        "win_rate": wins / n,
        "median_multiple": med(multiples),
        "mean_multiple": (sum(multiples) / len(multiples)) if multiples else None,
        "median_hold_s": med(holds),
        "avg_entry_age_s": (sum(ages) / len(ages)) if ages else None,
    }
