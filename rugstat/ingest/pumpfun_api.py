"""pump.fun Developer API plug-in - DISABLED until Erick's application is approved.

Turns on only when PUMPFUN_API_KEY is set AND sources.pumpfun_api.enabled is true AND a base_url
from the official docs is configured. It never loads pump.fun web pages (ToS).
Adds: callouts feed -> callout_events; PnL leaderboard wallets -> discovery candidates.
Respects the API limits (default 2 req/s, 50,000/day) via the budget guard.
"""
from __future__ import annotations

import os


class PumpfunApi:
    def __init__(self, cfg, http):
        self.cfg, self.http = cfg, http
        self.key = os.environ.get("PUMPFUN_API_KEY", "").strip()
        self.base = (cfg.get("sources.pumpfun_api.base_url") or "").rstrip("/")
        self.paths = cfg.get("sources.pumpfun_api.paths", {"callouts": "/callouts", "leaderboard": "/leaderboard/pnl"})

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.get("sources.pumpfun_api.enabled", False) and self.key and self.base)

    async def _get(self, path: str, **params):
        if not self.enabled:
            return None
        return await self.http.get("pumpfun_api", f"{self.base}{path}", params=params,
                                   headers={"Authorization": f"Bearer {self.key}"})

    async def callouts(self, since_ms: int) -> list[dict]:
        j = await self._get(self.paths["callouts"], since=since_ms)
        out = []
        for c in (j or {}).get("data", j or []) if j else []:
            out.append({"source": "pumpfun_api", "source_id": str(c.get("id")), "poster_wallet": c.get("wallet"),
                        "poster_user_id": c.get("userId"), "mint": c.get("mint"), "text": c.get("text"),
                        "posted_utc_ms": c.get("createdAt") or c.get("timestamp")})
        return out

    async def leaderboard_wallets(self) -> list[str]:
        j = await self._get(self.paths["leaderboard"])
        return [r.get("wallet") for r in ((j or {}).get("data", j or []) if j else []) if r.get("wallet")]
