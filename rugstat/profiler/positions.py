"""Rebuild closed positions FIFO from a wallet's trades (fees deducted)."""
from __future__ import annotations

from collections import defaultdict, deque


def fifo_positions(trades: list[dict]) -> list[dict]:
    """trades: whale_trades rows (any wallets). Returns closed position chunks:
    {wallet, mint, entry_ms, exit_ms, hold_s, cost_sol, proceeds_sol, pnl_sol, entry_mcap_usd, size_sol, sell_signature}
    A position = buys of one mint matched FIFO against later sells; closed when fully sold."""
    by = defaultdict(list)
    for t in trades:
        by[(t["wallet"], t["mint"])].append(t)
    out = []
    for (w, m), ts in by.items():
        ts.sort(key=lambda t: (t.get("block_utc_ms") or t["ts_utc_ms"]))
        lots: deque = deque()   # [tokens, sol_cost, ts, mcap]
        cur = None
        for t in ts:
            tok = float(t.get("token_amount") or 0)
            sol = float(t.get("sol_amount") or 0)
            tms = t.get("block_utc_ms") or t["ts_utc_ms"]
            if tok <= 0:
                continue
            if t["side"] == "buy":
                if cur is None:
                    cur = {"wallet": w, "mint": m, "entry_ms": tms, "cost_sol": 0.0, "proceeds_sol": 0.0,
                           "entry_mcap_usd": t.get("mcap_at_trade_usd"), "tokens_bought": 0.0}
                lots.append([tok, sol, tms])
                cur["cost_sol"] += sol
                cur["tokens_bought"] += tok
            else:
                if cur is None:
                    continue   # sell without a known buy (history before tracking)
                remaining = tok
                cur["proceeds_sol"] += sol
                while remaining > 1e-9 and lots:
                    lot = lots[0]
                    take = min(lot[0], remaining)
                    lot[0] -= take
                    remaining -= take
                    if lot[0] <= 1e-9:
                        lots.popleft()
                if not lots or sum(l[0] for l in lots) <= cur["tokens_bought"] * 0.001:
                    cur.update(exit_ms=tms, hold_s=int((tms - cur["entry_ms"]) / 1000),
                               pnl_sol=cur["proceeds_sol"] - cur["cost_sol"], size_sol=cur["cost_sol"],
                               sell_signature=t.get("signature"))
                    out.append(cur)
                    cur = None
                    lots.clear()
    return out
