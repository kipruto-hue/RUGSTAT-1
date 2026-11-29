"""Helius Enhanced Transactions pager. Inject `get` and `sleep` in tests; no network then."""
from __future__ import annotations

import json
from pathlib import Path
from urllib.parse import urlencode

ENHANCED = "https://api-mainnet.helius-rpc.com/v0/addresses/{address}/transactions"
# Helius prices the enhanced address-history call at 100 credits. Free plan is 1M credits / month and 10 RPS.
CREDITS_PER_CALL = 100


class HeliusError(RuntimeError):
    def __init__(self, status: int, body: str = ""):
        super().__init__(f"helius HTTP {status}")
        self.status = status
        self.body = body


class HeliusBudget(HeliusError):
    def __init__(self):
        super().__init__(429, "monthly credit budget")


class Pace:
    def __init__(self, rps: float = 5, sleep=None):
        self.interval = 1.0 / rps if rps > 0 else 0
        self.sleep = sleep
        self._next = 0.0
        self.backoff = 0.0
        self.waits: list[float] = []

    async def wait(self) -> None:
        delay = max(self.interval, self.backoff)
        self.waits.append(delay)
        if self.sleep and delay:
            await self.sleep(delay)
        self.backoff = 0.0

    def on_429(self) -> float:
        self.backoff = 1.0 if self.backoff <= 0 else min(60.0, self.backoff * 2)
        return self.backoff


class HeliusClient:
    def __init__(self, key: str, *, rps: float = 5, get=None, sleep=None, limit: int = 100, ledger=None):
        if not key:
            raise HeliusError(0, "HELIUS_API_KEY is empty")
        self.key = key
        self.limit = limit
        self.pace = Pace(rps, sleep)
        self.get = get or _httpx_get
        self.calls = 0
        self.ledger = ledger

    async def transactions(self, address: str, before: str | None = None) -> list[dict]:
        if self.ledger and not self.ledger.allow(CREDITS_PER_CALL, "enhanced"):
            raise HeliusBudget()
        params = {"api-key": self.key, "limit": self.limit, "type": "SWAP"}
        if before:
            params["before"] = before
        url = ENHANCED.format(address=address) + "?" + urlencode(params)
        attempt = 0
        while True:
            await self.pace.wait()
            status, body = await self.get(url)
            self.calls += 1
            if status == 429:
                attempt += 1
                self.pace.on_429()
                if attempt >= 6:
                    raise HeliusError(429, "still rate limited")
                continue
            if status != 200:
                raise HeliusError(status, body[:200] if isinstance(body, str) else "")
            if isinstance(body, str):
                body = json.loads(body)
            if not isinstance(body, list):
                body = []
            if self.ledger:
                self.ledger.charge(CREDITS_PER_CALL, "enhanced")
            return body


async def _httpx_get(url: str):
    import httpx
    async with httpx.AsyncClient(timeout=30) as client:
        response = await client.get(url)
        return response.status_code, response.text


def archive_page(root: Path, wallet: str, page: list[dict]) -> Path | None:
    """Write the raw page under data/ (gitignored). Returns the path."""
    if not page:
        return None
    sig = page[0].get("signature") or "page"
    dest = root / "helius_raw" / wallet
    dest.mkdir(parents=True, exist_ok=True)
    path = dest / f"{sig}.json"
    path.write_text(json.dumps(page), encoding="utf-8")
    return path
