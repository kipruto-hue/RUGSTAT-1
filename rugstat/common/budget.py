"""Free-tier budget guard: token bucket + daily cap per provider, usage logged to budget_usage."""
from __future__ import annotations

import asyncio
import time

from rugstat.common.time import now_ms, utc_day


class BudgetExceeded(RuntimeError):
    pass


class Bucket:
    def __init__(self, rps: float, burst: float, daily_cap: int):
        self.rps = float(rps)
        self.burst = float(burst)
        self.tokens = float(burst)
        self.daily_cap = int(daily_cap)
        self.t = time.monotonic()
        self.day = utc_day(now_ms())
        self.requests = 0
        self.errors = 0
        self.rate_limited = 0
        self.cooldown_until = 0.0

    def _refill(self) -> None:
        n = time.monotonic()
        self.tokens = min(self.burst, self.tokens + (n - self.t) * self.rps)
        self.t = n
        d = utc_day(now_ms())
        if d != self.day:
            self.day, self.requests, self.errors, self.rate_limited = d, 0, 0, 0

    def try_take(self, cost: float = 1.0) -> float:
        """Return 0 if taken, else seconds to wait."""
        self._refill()
        if self.requests >= self.daily_cap:
            raise BudgetExceeded("daily cap reached")
        now = time.monotonic()
        if now < self.cooldown_until:
            return self.cooldown_until - now
        if self.tokens >= cost:
            self.tokens -= cost
            self.requests += 1
            return 0.0
        return (cost - self.tokens) / self.rps if self.rps > 0 else 1.0


class Budget:
    def __init__(self, cfg: dict, storage=None, flush_s: float = 60.0):
        self.buckets = {k: Bucket(v.get("rps", 1), v.get("burst", 1), v.get("daily_cap", 10_000))
                        for k, v in (cfg or {}).items()}
        self.storage = storage
        self.flush_s = flush_s
        self._last_flush = time.monotonic()

    def bucket(self, provider: str) -> Bucket:
        if provider not in self.buckets:
            self.buckets[provider] = Bucket(1, 1, 10_000)
        return self.buckets[provider]

    async def acquire(self, provider: str, cost: float = 1.0, max_wait_s: float = 60.0) -> None:
        b = self.bucket(provider)
        waited = 0.0
        while True:
            w = b.try_take(cost)
            if w <= 0:
                break
            if waited > max_wait_s:
                raise BudgetExceeded(f"{provider}: waited too long")
            w = min(w, 2.0)
            await asyncio.sleep(w)
            waited += w
        self.maybe_flush()

    def note_error(self, provider: str, rate_limited: bool = False, backoff_s: float = 0) -> None:
        b = self.bucket(provider)
        b.errors += 1
        if rate_limited:
            b.rate_limited += 1
            b.cooldown_until = time.monotonic() + max(backoff_s, 5.0)

    def snapshot(self) -> list[dict]:
        return [{"provider": k, "day_utc": b.day, "requests": b.requests, "errors": b.errors,
                 "rate_limited": b.rate_limited, "cap": b.daily_cap} for k, b in self.buckets.items()]

    def maybe_flush(self, force: bool = False) -> None:
        if self.storage is None:
            return
        if not force and time.monotonic() - self._last_flush < self.flush_s:
            return
        self._last_flush = time.monotonic()
        from rugstat.common.ids import uuid7

        rows = [dict(r, id=uuid7()) for r in self.snapshot() if r["requests"] or r["errors"]]
        if rows:
            try:
                self.storage.append_many("budget_usage", rows)
            except Exception:
                pass
