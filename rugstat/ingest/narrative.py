"""Keyword matching of coin name/ticker against narrative sources."""
from __future__ import annotations

import re

STOP = {"the", "of", "a", "and", "coin", "token", "sol", "inu", "on", "in", "to", "for", "is", "pump", "fun", "x"}


def words(text: str | None) -> set[str]:
    return {w for w in re.findall(r"[a-z0-9]+", (text or "").lower()) if len(w) >= 3 and w not in STOP}


def match_coin(coin: dict, notes: list[dict], keyword_lists: dict, trending: list[dict]) -> list[dict]:
    """Return narrative match rows (without ids/timestamps) for one coin."""
    hay = " ".join(filter(None, [coin.get("name"), coin.get("ticker"), coin.get("description")])).lower()
    cw = words(hay)
    launch = coin.get("launch_utc_ms") or 0
    out = []
    for n in notes:
        for kw in n.get("keywords") or []:
            if kw and (kw in cw or (" " in kw and kw in hay)):
                out.append({"mint": coin["mint"], "keyword": kw, "source": n.get("source") or "manual_note",
                            "source_account": n.get("source_account"), "source_post_id": n.get("id"),
                            "source_utc_ms": n.get("source_utc_ms"),
                            "time_delta_s": int((launch - (n.get("source_utc_ms") or launch)) / 1000),
                            "weight": n.get("weight", 1.0)})
                break
    for lst, kws in (keyword_lists or {}).items():
        for kw in kws or []:
            if str(kw).lower() in cw:
                out.append({"mint": coin["mint"], "keyword": f"{lst}:{kw}", "source": "keyword_list",
                            "time_delta_s": 0, "weight": 0.3})
                break
    seen = set()
    for t in trending:
        name = (t.get("detail") or {}).get("name") or ""
        base = name.split("/")[0]
        for w in words(base):
            if w in cw and w not in seen and t.get("mint") != coin["mint"]:
                seen.add(w)
                out.append({"mint": coin["mint"], "keyword": w, "source": "dexscreener_meta",
                            "source_account": t.get("source"), "source_post_id": t.get("id"),
                            "source_utc_ms": t["ts_utc_ms"], "time_delta_s": int((launch - t["ts_utc_ms"]) / 1000),
                            "weight": 0.5})
    return out
