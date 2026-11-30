"""Time-based LightGBM train. The newest 20% is the validation set. No shuffle."""
from __future__ import annotations

import json
import time
from pathlib import Path

from rugstat.ml.features import FEATURES, feature_row, matrix

MIN_ROWS_DEFAULT = 500


def _auc(labels: list[int], probs: list[float]) -> float | None:
    pairs = sorted(zip(probs, labels), key=lambda item: item[0])
    n_pos = sum(labels)
    n_neg = len(labels) - n_pos
    if not n_pos or not n_neg:
        return None
    rank_sum = 0.0
    for i, (_p, y) in enumerate(pairs, start=1):
        if y:
            rank_sum += i
    return (rank_sum - n_pos * (n_pos + 1) / 2) / (n_pos * n_neg)


def _top_decile_precision(labels: list[int], probs: list[float]) -> float | None:
    if not labels:
        return None
    order = sorted(range(len(probs)), key=lambda i: probs[i], reverse=True)
    k = max(1, len(order) // 10)
    picked = order[:k]
    return sum(labels[i] for i in picked) / k


def calibration_bins(labels: list[int], probs: list[float], bins: int = 10) -> list[dict]:
    buckets = [{"n": 0, "hits": 0, "p_sum": 0.0} for _ in range(bins)]
    for y, p in zip(labels, probs):
        idx = min(bins - 1, int(max(0.0, min(0.999, p)) * bins))
        buckets[idx]["n"] += 1
        buckets[idx]["hits"] += int(y)
        buckets[idx]["p_sum"] += p
    out = []
    for i, b in enumerate(buckets):
        out.append({
            "lo": i / bins,
            "hi": (i + 1) / bins,
            "n": b["n"],
            "mean_pred": (b["p_sum"] / b["n"]) if b["n"] else None,
            "empirical": (b["hits"] / b["n"]) if b["n"] else None,
        })
    return out


def train_rows(rows: list[dict], *, min_rows: int = MIN_ROWS_DEFAULT, model_dir: Path | None = None,
               version: str = "ml-0001") -> dict:
    labeled = [r for r in rows if r.get("label") in (0, 1)]
    labeled.sort(key=lambda r: int(r.get("ts") or 0))
    if len(labeled) < min_rows:
        return {"ok": False, "reason": f"need {min_rows} labeled rows", "n": len(labeled)}
    cut = int(len(labeled) * 0.8)
    if cut < 1 or cut >= len(labeled):
        return {"ok": False, "reason": "split too small", "n": len(labeled)}
    train, valid = labeled[:cut], labeled[cut:]
    if max(r["ts"] for r in train) > min(r["ts"] for r in valid):
        return {"ok": False, "reason": "time split leaked", "n": len(labeled)}
    try:
        import lightgbm as lgb
    except ImportError:
        return {"ok": False, "reason": "lightgbm is not installed", "n": len(labeled)}
    y_train = [int(r["label"]) for r in train]
    y_valid = [int(r["label"]) for r in valid]
    model = lgb.LGBMClassifier(
        n_estimators=40, learning_rate=0.08, num_leaves=15, min_child_samples=5, verbose=-1,
    )
    model.fit(matrix(train), y_train)
    probs = [float(p) for p in model.predict_proba(matrix(valid))[:, 1]]
    started = time.perf_counter()
    model.predict_proba(matrix(valid[:1] or valid))
    infer_ms = (time.perf_counter() - started) * 1000
    importance = sorted(
        ({"feature": name, "gain": float(score)} for name, score in zip(FEATURES, model.feature_importances_)),
        key=lambda item: -item["gain"],
    )
    metrics = {
        "n_train": len(train),
        "n_valid": len(valid),
        "auc": _auc(y_valid, probs),
        "precision_top_decile": _top_decile_precision(y_valid, probs),
        "calibration": calibration_bins(y_valid, probs),
        "infer_ms": infer_ms,
        "features": importance,
    }
    result = {"ok": True, "version": version, "metrics": metrics}
    if model_dir:
        model_dir.mkdir(parents=True, exist_ok=True)
        model.booster_.save_model(str(model_dir / f"{version}.txt"))
        (model_dir / "current.json").write_text(json.dumps(result), encoding="utf-8")
    return result


def dataset_from_storage(scores: list[dict], labels: dict[str, dict]) -> list[dict]:
    rows = []
    for score in scores:
        lab = labels.get(score.get("id"))
        if not lab or lab.get("label") not in (0, 1):
            continue
        row = feature_row(score)
        row["label"] = int(lab["label"])
        row["ts"] = int(score.get("ts_utc_ms") or lab.get("score_utc_ms") or 0)
        rows.append(row)
    return rows
