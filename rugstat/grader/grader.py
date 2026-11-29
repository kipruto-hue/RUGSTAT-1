"""Grader / learning job. Writes only: hold_time_stats, band_stats, weights_versions, gate_status, score_labels."""
from __future__ import annotations

import asyncio
import json
import logging

from rugstat.common.config import load_config
from rugstat.common.control import Controls
from rugstat.common.time import now_ms
from rugstat.grader import fit_weights, labels, stats
from rugstat.paper.fees import round_trip_cost_pct
from rugstat.storage.base import open_storage

log = logging.getLogger("rugstat.grader")


class Grader:
    def __init__(self, storage=None, cfg=None):
        self.cfg = cfg or load_config()
        self.st = storage or open_storage("grader")
        self.ctl = Controls(self.st)
        self.last_fit_ms = 0

    def closed_paper(self) -> list[dict]:
        rid = self.ctl.get("engine_run_id", "run-0001")
        return [t for t in self.st.latest_all("paper_trades") if t.get("status") == "closed"
                and t.get("side") == "long" and t.get("engine_run_id") == rid]

    def run_once(self, now: int | None = None, fit: bool | None = None) -> dict:
        now = now or now_ms()
        out = {}
        out["labels_updated"] = labels.update_labels(self.st, now)
        as_of = stats.today()
        wp = stats.whale_positions(self.st, now)
        rugs = stats.rugs_from_signals(self.st.latest_all("exit_signals"))
        closed = self.closed_paper()
        self.st.append_many("hold_time_stats", stats.hold_time_rows(wp, rugs, closed, self.cfg.get("exits", {}), as_of))
        self.st.append_many("band_stats", stats.band_rows(closed, as_of, self.cfg.get("bands.min_trades_to_disable", 30)))
        gs = stats.gate_status_row(closed, self.cfg.get("grader", {}), now)
        self.st.append("gate_status", gs)
        out["gate_status"] = {k: gs[k] for k in ("paper_trades_n", "net_pnl_sol", "worst_streak", "weeks_stable", "all_passed")}
        if fit or (fit is None and now - self.last_fit_ms > 6 * 3600_000):
            self.last_fit_ms = now
            out["fit"] = self.fit(now)
        return out

    def current_weights(self) -> tuple[str, dict]:
        from rugstat.scorer.scorer import Scorer

        sc = Scorer.__new__(Scorer)
        sc.cfg, sc.st, sc.ctl, sc._weights_cache = self.cfg, self.st, self.ctl, (None, None, None)
        ver, w, _ = sc.weights()
        return ver, w

    def fit(self, now: int, min_rows: int | None = None) -> dict:
        scores = list(self.st.scan("scores", now - 60 * 86_400_000, now))
        labs = {l["score_id"]: l for l in self.st.latest_all("score_labels")}
        rows = fit_weights.dataset(scores, labs)
        ver, cur = self.current_weights()
        res = fit_weights.fit(rows, cur, threshold=float(self.ctl.get("alert_threshold", 70)),
                              test_frac=self.cfg.get("grader.test_frac", 0.2),
                              cost_pct=round_trip_cost_pct(self.cfg.get("fees", {})),
                              min_rows=min_rows if min_rows is not None else self.cfg.get("grader.min_labeled_rows", 2000))
        if not res.get("ok"):
            log.info("weight fit skipped: %s", res.get("reason"))
            return res
        existing = sorted(w["version"] for w in self.st.latest_all("weights_versions"))
        nums = [int(v.split("-")[1]) for v in existing + ["w-0001"] if v.startswith("w-")]
        new_ver = f"w-{max(nums) + 1:04d}"
        params = self.cfg.get("default_weights", {}).get("params", {})
        auto = bool(self.ctl.get("weights_auto_apply", False)) and res["metrics"]["beats_current"]
        self.st.upsert("weights_versions", {"version": new_ver, "weights": {"weights": res["weights"], "params": params},
                                            "source": f"grader (vs {ver})", "metrics": res["metrics"], "active": auto})
        log.info("new weights %s beats_current=%s auto_applied=%s", new_ver, res["metrics"]["beats_current"], auto)
        res["version"], res["auto_applied"] = new_ver, auto
        return res

    async def run(self):
        while True:
            try:
                out = self.run_once()
                p = self.cfg.data_dir / "status"
                p.mkdir(parents=True, exist_ok=True)
                (p / "grader.json").write_text(json.dumps({"ts": now_ms(), **out}, default=str), encoding="utf-8")
            except Exception as e:
                log.exception("grader pass failed: %s", e)
            await asyncio.sleep(self.cfg.get("grader.every_s", 900))


def main():
    from rugstat.common.logs import setup

    setup("grader")
    asyncio.run(Grader().run())
