"""Nightly retrain. Sleeps when there are fewer than 500 labeled rows."""
from __future__ import annotations

import asyncio
import logging

from rugstat.common.config import load_config
from rugstat.common.logs import setup
from rugstat.ml.train import dataset_from_storage, train_rows
from rugstat.storage.base import open_storage

log = logging.getLogger("rugstat.ml")


def retrain_once(storage=None, cfg=None) -> dict:
    cfg = cfg or load_config()
    storage = storage or open_storage("grader")
    min_rows = int(cfg.get("ml.min_rows", 500))
    scores = storage.latest_all("scores")
    labels = {row["score_id"]: row for row in storage.latest_all("score_labels")}
    rows = dataset_from_storage(scores, labels)
    result = train_rows(rows, min_rows=min_rows, model_dir=cfg.data_dir / "ml")
    if result.get("ok"):
        log.info("ml trained %s auc=%s", result.get("version"), (result.get("metrics") or {}).get("auc"))
    else:
        log.info("ml train skipped: %s", result.get("reason"))
    return result


async def run() -> None:
    setup("ml")
    cfg = load_config()
    while True:
        try:
            retrain_once(cfg=cfg)
        except Exception as exc:
            log.warning("ml retrain: %s", exc)
        await asyncio.sleep(float(cfg.get("ml.every_s", 86400)))


def main() -> None:
    asyncio.run(run())
