"""Turn one Helius enhanced transaction, or one PumpPortal account trade, into trade rows.

Missing numbers stay None. This module does not drop or dedupe; see clean.py.
"""
from __future__ import annotations

import math

SOL_MINT = "So11111111111111111111111111111111111111112"
PUMP = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
PUMPSWAP = "pAMMBay6oceH9fJKBRHGP5D4bD4sWpmSwMn52FMfXEA"
RAYDIUM = {
    "675kPX9MHTjS2zt1qfr1NYHuzeLXfQM9H24wFSUt1Mp8",
    "CPMMoo8L3F4NbTegBCKVNunggL7H1ZpdTHKxQB5qKP1C",
}
LAMPORTS = 1_000_000_000


def _num(value):
    if value is None or value == "":
        return None
    try:
        number = float(value)
    except (TypeError, ValueError):
        return None
    if not math.isfinite(number):
        return None
    return number


def _token_amount(item: dict) -> float | None:
    raw = item.get("rawTokenAmount") or {}
    if raw.get("tokenAmount") is not None:
        base = _num(raw.get("tokenAmount"))
        decimals = raw.get("decimals")
        if base is None:
            return None
        try:
            return base / (10 ** int(decimals or 0))
        except (TypeError, ValueError):
            return None
    return _num(item.get("tokenAmount"))


def venue_of(tx: dict) -> str:
    source = str(tx.get("source") or "").upper()
    if "PUMP_AMM" in source or "PUMPSWAP" in source:
        return "pumpswap"
    if source in ("PUMP_FUN", "PUMP"):
        return "bonding_curve"
    if "RAYDIUM" in source:
        return "raydium"
    accounts = set()
    for row in tx.get("accountData") or []:
        if isinstance(row, dict) and row.get("account"):
            accounts.add(row["account"])
    for inst in tx.get("instructions") or []:
        if isinstance(inst, dict) and inst.get("programId"):
            accounts.add(inst["programId"])
    if PUMPSWAP in accounts:
        return "pumpswap"
    if PUMP in accounts:
        return "bonding_curve"
    if accounts & RAYDIUM:
        return "raydium"
    return "other"


def _swap_legs(tx: dict, wallet: str) -> tuple[list[dict], list[dict], float | None, float | None]:
    """Token in, token out (non-SOL), SOL spent, SOL received. Amounts from the wallet's point of view."""
    event = ((tx.get("events") or {}).get("swap")) or {}
    token_in, token_out = [], []
    sol_spent = sol_got = None
    native_in = event.get("nativeInput") or {}
    native_out = event.get("nativeOutput") or {}
    if native_in.get("account") == wallet:
        sol_spent = _num(native_in.get("amount"))
        if sol_spent is not None and sol_spent > 1_000:  # lamports, not SOL
            sol_spent = sol_spent / LAMPORTS
    if native_out.get("account") == wallet:
        sol_got = _num(native_out.get("amount"))
        if sol_got is not None and sol_got > 1_000:
            sol_got = sol_got / LAMPORTS
    for item in event.get("tokenInputs") or []:
        mint = item.get("mint")
        if not mint or mint == SOL_MINT:
            continue
        if item.get("userAccount") in (None, wallet):
            token_in.append({"mint": mint, "amount": _token_amount(item)})
    for item in event.get("tokenOutputs") or []:
        mint = item.get("mint")
        if not mint or mint == SOL_MINT:
            continue
        if item.get("userAccount") in (None, wallet):
            token_out.append({"mint": mint, "amount": _token_amount(item)})
    if token_in or token_out or sol_spent or sol_got:
        return token_in, token_out, sol_spent, sol_got
    # Fallback: transfers.
    for item in tx.get("tokenTransfers") or []:
        mint = item.get("mint")
        if not mint or mint == SOL_MINT:
            continue
        amount = _num(item.get("tokenAmount"))
        if item.get("fromUserAccount") == wallet:
            token_in.append({"mint": mint, "amount": amount})
        elif item.get("toUserAccount") == wallet:
            token_out.append({"mint": mint, "amount": amount})
    for item in tx.get("nativeTransfers") or []:
        amount = _num(item.get("amount"))
        if amount is None:
            continue
        sol = amount / LAMPORTS if amount > 1_000 else amount
        if item.get("fromUserAccount") == wallet:
            sol_spent = (sol_spent or 0) + sol
        elif item.get("toUserAccount") == wallet:
            sol_got = (sol_got or 0) + sol
    return token_in, token_out, sol_spent, sol_got


def parse_helius_tx(tx: dict, wallet: str) -> list[dict]:
    """One enhanced transaction → zero or more candidate rows (not yet filtered)."""
    if not isinstance(tx, dict):
        return []
    signature = tx.get("signature") or None
    ts = tx.get("timestamp")
    block_ms = int(float(ts) * 1000) if _num(ts) is not None else None
    fee = _num(tx.get("fee"))
    fee_sol = fee / LAMPORTS if fee is not None and fee > 1_000 else fee
    slot = tx.get("slot")
    try:
        slot = int(slot) if slot is not None else None
    except (TypeError, ValueError):
        slot = None
    failed = tx.get("transactionError") not in (None, "")
    token_in, token_out, sol_spent, sol_got = _swap_legs(tx, wallet)
    mints = {item["mint"] for item in token_in + token_out}
    multi = len(mints) > 1
    venue = venue_of(tx)
    rows = []
    # Buys: tokens received.
    for item in token_out:
        rows.append(_row(signature, wallet, item["mint"], "buy", item["amount"], sol_spent, fee_sol, block_ms, slot, venue, failed, multi))
    for item in token_in:
        rows.append(_row(signature, wallet, item["mint"], "sell", item["amount"], sol_got, fee_sol, block_ms, slot, venue, failed, multi))
    if not rows and signature:
        rows.append(_row(signature, wallet, None, None, None, sol_spent or sol_got, fee_sol, block_ms, slot, venue, failed, True))
    return rows


def _row(signature, wallet, mint, side, token_amount, sol_amount, fee_sol, block_ms, slot, venue, failed, multi) -> dict:
    price = None
    if token_amount and sol_amount and token_amount > 0 and sol_amount > 0:
        price = sol_amount / token_amount
    quality, reason = "ok", None
    if multi or side is None or mint is None:
        quality, reason = "flagged", "multi-hop or ambiguous swap"
    return {
        "signature": signature,
        "wallet": wallet,
        "mint": mint,
        "side": side,
        "token_amount": token_amount,
        "sol_amount": sol_amount,
        "price_sol": price,
        "block_utc_ms": block_ms,
        "slot": slot,
        "fees_sol": fee_sol,
        "venue": venue,
        "quality": quality,
        "quality_reason": reason,
        "failed": failed,
        "source": "helius",
    }


def parse_pumpportal(msg: dict) -> dict | None:
    """Account-trade websocket payload. Returns one candidate row, or None if it is not a trade."""
    if not isinstance(msg, dict):
        return None
    side = (msg.get("txType") or "").lower()
    if side not in ("buy", "sell"):
        return None
    pool = str(msg.get("pool") or "").lower()
    if "amm" in pool or pool in ("pump-amm", "pumpswap"):
        venue = "pumpswap"
    elif "raydium" in pool:
        venue = "raydium"
    elif pool in ("pump", "bonding", ""):
        venue = "bonding_curve"
    else:
        venue = "other"
    token_amount = _num(msg.get("tokenAmount"))
    sol_amount = _num(msg.get("solAmount") if msg.get("solAmount") is not None else msg.get("sol_amount"))
    price = None
    if token_amount and sol_amount and token_amount > 0 and sol_amount > 0:
        price = sol_amount / token_amount
    return {
        "signature": msg.get("signature"),
        "wallet": msg.get("traderPublicKey") or msg.get("wallet"),
        "mint": msg.get("mint"),
        "side": side,
        "token_amount": token_amount,
        "sol_amount": sol_amount,
        "price_sol": price,
        "block_utc_ms": _num(msg.get("block_utc_ms")),
        "slot": None,
        "fees_sol": None,
        "venue": venue,
        "quality": "ok",
        "quality_reason": None,
        "failed": False,
        "source": "pumpportal_account",
    }
