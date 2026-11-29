"""Small HTTP helper with budget guard, retries and backoff on 429/5xx."""
from __future__ import annotations

import asyncio
import logging

import httpx

from rugstat.common.budget import Budget, BudgetExceeded

log = logging.getLogger("rugstat.http")


class ApiError(RuntimeError):
    def __init__(self, provider: str, status: int, msg: str = ""):
        super().__init__(f"{provider} HTTP {status} {msg}")
        self.provider, self.status = provider, status


class Http:
    def __init__(self, budget: Budget, timeout: float = 15.0):
        self.budget = budget
        self.client = httpx.AsyncClient(timeout=timeout, headers={"User-Agent": "rugstat/1.0 (+research; paper only)"},
                                        follow_redirects=True)
        self.failures: dict[str, int] = {}
        self.last_error: dict[str, str] = {}

    async def request(self, provider: str, method: str, url: str, *, retries: int = 2, cost: float = 1.0,
                      ok_statuses: tuple = (200,), **kw):
        last = None
        for attempt in range(retries + 1):
            try:
                await self.budget.acquire(provider, cost)
            except BudgetExceeded as e:
                self.last_error[provider] = str(e)
                raise
            try:
                r = await self.client.request(method, url, **kw)
            except (httpx.HTTPError, OSError) as e:
                self.budget.note_error(provider)
                self.failures[provider] = self.failures.get(provider, 0) + 1
                self.last_error[provider] = f"{type(e).__name__}: {e}"
                last = e
                await asyncio.sleep(1.5 * (attempt + 1))
                continue
            if r.status_code == 429:
                ra = r.headers.get("retry-after")
                back = float(ra) if ra and ra.replace(".", "").isdigit() else 10.0 * (attempt + 1)
                self.budget.note_error(provider, rate_limited=True, backoff_s=back)
                self.failures[provider] = self.failures.get(provider, 0) + 1
                self.last_error[provider] = "429 rate limited"
                log.warning("%s rate limited, backing off %.0fs", provider, back)
                last = ApiError(provider, 429)
                await asyncio.sleep(min(back, 30))
                continue
            if r.status_code >= 500:
                self.budget.note_error(provider)
                self.failures[provider] = self.failures.get(provider, 0) + 1
                self.last_error[provider] = f"HTTP {r.status_code}"
                last = ApiError(provider, r.status_code)
                await asyncio.sleep(2 * (attempt + 1))
                continue
            if r.status_code not in ok_statuses:
                if r.status_code not in (400, 404):
                    self.budget.note_error(provider)
                    self.failures[provider] = self.failures.get(provider, 0) + 1
                self.last_error[provider] = f"HTTP {r.status_code}"
                raise ApiError(provider, r.status_code, r.text[:200])
            return r.json()
        raise last if last else ApiError(provider, 0, "unknown")

    async def get(self, provider: str, url: str, **kw):
        return await self.request(provider, "GET", url, **kw)

    async def post(self, provider: str, url: str, **kw):
        return await self.request(provider, "POST", url, **kw)

    async def close(self):
        await self.client.aclose()
