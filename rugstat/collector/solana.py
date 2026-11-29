"""Minimal Solana JSON-RPC client + pump.fun account/transaction parsers (free RPC / Helius free)."""
from __future__ import annotations

import base64
import re
import struct
from functools import lru_cache

from rugstat.common.http import Http

PUMP_PROGRAM = "6EF8rrecthR5Dkzon8Nwu78hRvfCKubJ14M5uBEwF6P"
TOKEN_PROGRAM = "TokenkegQfeZyiNwAJbNbGKPFXCWuBvf9Ss623VQ5DA"
TOKEN_2022 = "TokenzQdBNbLqP5VEhdkAS6EPFLC1PHnBqCXEpPxuEb"
ATA_PROGRAM = "ATokenGPvbdGVxr1b2hvZbsiqW5xWH25efTNsLJA8knL"
WSOL = "So11111111111111111111111111111111111111112"
LAMPORTS = 1_000_000_000


@lru_cache(maxsize=200_000)
def bonding_curve_pda(mint: str) -> str:
    from solders.pubkey import Pubkey

    pda, _ = Pubkey.find_program_address([b"bonding-curve", bytes(Pubkey.from_string(mint))],
                                         Pubkey.from_string(PUMP_PROGRAM))
    return str(pda)


@lru_cache(maxsize=200_000)
def ata(owner: str, mint: str, token_program: str = TOKEN_PROGRAM) -> str:
    from solders.pubkey import Pubkey

    pda, _ = Pubkey.find_program_address(
        [bytes(Pubkey.from_string(owner)), bytes(Pubkey.from_string(token_program)), bytes(Pubkey.from_string(mint))],
        Pubkey.from_string(ATA_PROGRAM))
    return str(pda)


def parse_bonding_curve(data_b64: str) -> dict | None:
    """pump.fun BondingCurve: 8-byte discriminator, 5 x u64, bool complete (+ creator in newer layouts)."""
    try:
        d = base64.b64decode(data_b64)
        vt, vs, rt, rs, supply, complete = struct.unpack_from("<QQQQQ?", d, 8)
    except Exception:
        return None
    return {"v_tokens": vt / 1e6, "v_sol": vs / LAMPORTS, "real_tokens": rt / 1e6, "real_sol": rs / LAMPORTS,
            "curve_supply": supply / 1e6, "complete": bool(complete)}


def curve_price_sol(v_sol: float, v_tokens: float) -> float | None:
    if not v_tokens:
        return None
    return v_sol / v_tokens


def cp_buy(v_sol: float, v_tokens: float, sol_in: float) -> tuple[float, float]:
    """Constant-product buy on virtual reserves -> (tokens_out, avg_price_sol)."""
    k = v_sol * v_tokens
    new_tokens = k / (v_sol + sol_in)
    out = v_tokens - new_tokens
    return out, (sol_in / out if out > 0 else float("inf"))


def cp_sell(v_sol: float, v_tokens: float, tokens_in: float) -> tuple[float, float]:
    k = v_sol * v_tokens
    new_sol = k / (v_tokens + tokens_in)
    out = v_sol - new_sol
    return out, (out / tokens_in if tokens_in > 0 else 0.0)


class Rpc:
    def __init__(self, http: Http, url: str, provider: str):
        self.http, self.url, self.provider = http, url, provider
        self._id = 0
        self.max_tx_version = 1   # Solana now emits version-1 txs; we fall back to 0 if an RPC rejects 1

    async def call(self, method: str, params: list, cost: float = 1.0):
        self._id += 1
        j = await self.http.post(self.provider, self.url, cost=cost,
                                 json={"jsonrpc": "2.0", "id": self._id, "method": method, "params": params})
        if "error" in j:
            err = j["error"]
            if isinstance(err, dict) and err.get("code") in (429, -32429):
                self.http.budget.note_error(self.provider, rate_limited=True, backoff_s=10)
            raise RuntimeError(f"rpc {method}: {err}")
        return j.get("result")

    async def multiple_accounts(self, keys: list[str], encoding: str = "base64") -> list:
        out = []
        for i in range(0, len(keys), 100):
            res = await self.call("getMultipleAccounts", [keys[i:i + 100], {"encoding": encoding}])
            out.extend((res or {}).get("value") or [None] * len(keys[i:i + 100]))
        return out

    async def signatures(self, address: str, limit: int = 100, before: str | None = None,
                         until: str | None = None) -> list[dict]:
        opts: dict = {"limit": limit}
        if before:
            opts["before"] = before
        if until:
            opts["until"] = until
        return await self.call("getSignaturesForAddress", [address, opts]) or []

    async def transaction(self, sig: str) -> dict | None:
        for _ in range(2):
            try:
                return await self.call("getTransaction", [sig, {"encoding": "jsonParsed",
                                                                "maxSupportedTransactionVersion": self.max_tx_version,
                                                                "commitment": "confirmed"}])
            except RuntimeError as e:
                msg = str(e)
                m = re.search(r'"maxSupportedTransactionVersion": ?(\d+)', msg)
                if m and int(m.group(1)) != self.max_tx_version:
                    self.max_tx_version = int(m.group(1))      # RPC told us the version it needs
                    continue
                if self.max_tx_version > 0 and "maxSupportedTransactionVersion" in msg and "invalid" in msg.lower():
                    self.max_tx_version = 0                     # older RPC: does not accept 1
                    continue
                raise
        return None

    async def largest_accounts(self, mint: str) -> list[dict]:
        res = await self.call("getTokenLargestAccounts", [mint])
        return (res or {}).get("value") or []


def parse_mint_account(acc: dict | None) -> dict | None:
    if not acc:
        return None
    try:
        info = acc["data"]["parsed"]["info"]
    except (KeyError, TypeError):
        return None
    meta = {}
    for ext in info.get("extensions") or []:
        if ext.get("extension") == "tokenMetadata":
            meta = ext.get("state") or {}
    return {
        "mint_authority": info.get("mintAuthority"),
        "freeze_authority": info.get("freezeAuthority"),
        "supply_tokens": int(info.get("supply", "0")) / (10 ** int(info.get("decimals", 6))),
        "decimals": int(info.get("decimals", 6)),
        "token_program": acc.get("owner"),
        "name": meta.get("name"), "symbol": meta.get("symbol"), "uri": meta.get("uri"),
    }


def parse_token_account_amount(acc: dict | None) -> float | None:
    """jsonParsed token account -> ui amount; None if account missing (closed)."""
    if not acc:
        return None
    try:
        return float(acc["data"]["parsed"]["info"]["tokenAmount"]["uiAmount"] or 0)
    except (KeyError, TypeError):
        return None


def parse_wallet_trades(tx: dict, wallet: str) -> list[dict]:
    """Token/SOL balance deltas of `wallet` in a confirmed transaction -> buys/sells per mint."""
    if not tx or not tx.get("meta") or tx["meta"].get("err") is not None:
        return []
    meta = tx["meta"]
    msg = tx["transaction"]["message"]
    keys = [k["pubkey"] if isinstance(k, dict) else k for k in msg.get("accountKeys", [])]
    sol_delta = 0.0
    if wallet in keys:
        i = keys.index(wallet)
        sol_delta = (meta["postBalances"][i] - meta["preBalances"][i]) / LAMPORTS
    fee = meta.get("fee", 0) / LAMPORTS if keys and keys[0] == wallet else 0.0

    def bal(lst):
        out = {}
        for b in lst or []:
            if b.get("owner") != wallet:
                continue
            out[b["mint"]] = out.get(b["mint"], 0.0) + float(b["uiTokenAmount"].get("uiAmount") or 0)
        return out

    pre, post = bal(meta.get("preTokenBalances")), bal(meta.get("postTokenBalances"))
    # wrapped SOL counts as SOL
    wsol_delta = post.pop(WSOL, 0.0) - pre.pop(WSOL, 0.0)
    sol_total = sol_delta + wsol_delta
    trades = []
    mints = set(pre) | set(post)
    deltas = {m: post.get(m, 0.0) - pre.get(m, 0.0) for m in mints}
    deltas = {m: d for m, d in deltas.items() if abs(d) > 0}
    if not deltas:
        return []
    for m, d in deltas.items():
        side = "buy" if d > 0 else "sell"
        sol_amt = abs(sol_total + fee) / max(len(deltas), 1)
        if sol_amt == 0:
            continue  # transfer / airdrop, not a trade
        trades.append({"mint": m, "side": side, "token_amount": abs(d), "sol_amount": sol_amt,
                       "price_sol": sol_amt / abs(d), "fees_sol": fee,
                       "block_utc_ms": int((tx.get("blockTime") or 0) * 1000), "slot": tx.get("slot")})
    return trades


def tx_signer(tx: dict) -> str | None:
    try:
        k = tx["transaction"]["message"]["accountKeys"][0]
        return k["pubkey"] if isinstance(k, dict) else k
    except (KeyError, IndexError, TypeError):
        return None
