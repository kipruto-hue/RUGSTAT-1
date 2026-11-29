"""pump.fun Developer API plug-in. Off until a key is approved.

Official docs (https://docs.pump.fun, content.read): GET /home-feed/new is the
global new-callouts feed. Every request needs a bearer key. This module never
loads pump.fun web pages.
"""
from __future__ import annotations

import os

from rugstat.ingest.callout_parse import feed_rows, normalize_callout

DOCUMENTED_BASE = "https://api.pump.fun/v1"


class PumpfunApi:
    def __init__(self, cfg, http):
        self.cfg, self.http = cfg, http
        self.key = os.environ.get("PUMPFUN_API_KEY", "").strip()
        self.base = (cfg.get("sources.pumpfun_api.base_url") or "").rstrip("/")
        self.paths = cfg.get("sources.pumpfun_api.paths", {
            "callouts": "/home-feed/new",
            "leaderboard": "/leaderboard/pnl",
        })

    @property
    def enabled(self) -> bool:
        return bool(self.cfg.get("sources.pumpfun_api.enabled", False) and self.key and self.base)

    async def _get(self, path: str, **params):
        if not self.enabled:
            return None
        return await self.http.get("pumpfun_api", f"{self.base}{path}", params=params,
                                   headers={"Authorization": f"Bearer {self.key}"})

    async def callouts(self, since_ms: int) -> list[dict]:
        chain = self.cfg.get("sources.pumpfun_api.callout_chain", "solana")
        j = await self._get(self.paths.get("callouts", "/home-feed/new"), chain=chain, pageSize=25)
        out = []
        for raw in feed_rows(j):
            row = normalize_callout(raw)
            if not row:
                continue
            posted = row.get("posted_utc_ms")
            if posted is not None and int(posted) < int(since_ms):
                continue
            out.append(row)
        return out

    async def leaderboard_wallets(self) -> list[str]:
        j = await self._get(self.paths["leaderboard"])
        return [r.get("wallet") for r in ((j or {}).get("data", j or []) if j else []) if r.get("wallet")]
