"""Build wallet × coin rounds from swap legs. Re-running on the same legs is a no-op."""
from __future__ import annotations

from collections import defaultdict


def _time(row: dict) -> int:
    return int(row.get("block_time_ms") or row.get("block_utc_ms") or row.get("ts_utc_ms") or 0)


def build_positions(trades: list[dict], *, dust: float = 1e-6) -> list[dict]:
    """One round per wallet and mint, from the first buy while flat until the balance is dust."""
    groups: dict[tuple, list] = defaultdict(list)
    for row in trades:
        if row.get("side") not in ("buy", "sell"):
            continue
        if not row.get("wallet") or not row.get("mint"):
            continue
        groups[(row["wallet"], row["mint"])].append(row)
    out = []
    for (wallet, mint), rows in groups.items():
        rows.sort(key=_time)
        balance = 0.0
        sol_in = 0.0
        sol_out = 0.0
        buys = sells = 0
        first_buy = None
        round_no = 0
        open_row = None
        for row in rows:
            tokens = float(row.get("token_amount") or 0)
            sol = float(row.get("sol_amount") or 0)
            if row["side"] == "buy":
                if balance <= dust:
                    round_no += 1
                    first_buy = row
                    sol_in = sol_out = 0.0
                    buys = sells = 0
                    open_row = {
                        "position_id": f"{wallet}:{mint}:{round_no}",
                        "wallet": wallet,
                        "mint": mint,
                        "round_no": round_no,
                        "first_buy_ms": _time(row),
                        "first_buy_sig": row.get("sig") or row.get("signature"),
                        "entry_mcap_usd": row.get("mcap_usd") if row.get("mcap_usd") is not None else row.get("mcap_at_trade_usd"),
                        "status": "open",
                        "confidence": "full",
                    }
                balance += tokens
                sol_in += sol
                buys += 1
            else:
                if balance <= dust and open_row is None:
                    out.append({
                        "position_id": f"{wallet}:{mint}:unknown:{_time(row)}",
                        "wallet": wallet, "mint": mint, "round_no": 0,
                        "status": "closed", "confidence": "partial",
                        "flags": "unknown_cost_basis",
                        "realized_pnl_sol": None, "net_multiple": None,
                    })
                    continue
                balance = max(0.0, balance - tokens)
                sol_out += sol
                sells += 1
                if open_row and balance <= dust:
                    multiple = (sol_out / sol_in) if sol_in else None
                    open_row.update(
                        status="closed",
                        buy_sol_total=sol_in,
                        sell_sol_total=sol_out,
                        buys_n=buys,
                        sells_n=sells,
                        last_sell_ms=_time(row),
                        hold_secs=int((_time(row) - open_row["first_buy_ms"]) / 1000) if open_row.get("first_buy_ms") else None,
                        realized_pnl_sol=(sol_out - sol_in) if sol_in else None,
                        net_multiple=multiple,
                    )
                    out.append(open_row)
                    open_row = None
                    balance = 0.0
        if open_row:
            open_row.update(buy_sol_total=sol_in, sell_sol_total=sol_out, buys_n=buys, sells_n=sells,
                            realized_pnl_sol=None, net_multiple=None, status="open")
            out.append(open_row)
    out.sort(key=lambda r: (r.get("first_buy_ms") or 0, r["position_id"]))
    return out
