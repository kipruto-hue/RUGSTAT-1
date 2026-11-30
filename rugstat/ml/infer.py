"""Shadow / assist / primary. Gates are never skipped. One predict stays under 5 ms."""
from __future__ import annotations

import json
from pathlib import Path

from rugstat.ml.features import FEATURES, matrix

_MODEL = None
_VERSION = None


def load_model(model_dir: Path):
    global _MODEL, _VERSION
    current = model_dir / "current.json"
    if not current.exists():
        return None
    meta = json.loads(current.read_text(encoding="utf-8"))
    version = meta.get("version")
    path = model_dir / f"{version}.txt"
    if not path.exists():
        return None
    import lightgbm as lgb
    _MODEL = lgb.Booster(model_file=str(path))
    _VERSION = version
    return _MODEL


def predict_proba(row: dict, model_dir: Path | None = None) -> float | None:
    model = _MODEL
    if model is None and model_dir:
        model = load_model(model_dir)
    if model is None:
        return None
    vec = matrix([row])
    # Booster.predict returns probability for binary models trained via sklearn when raw_score is false
    pred = model.predict(vec)
    return float(pred[0])


def shadow_decision(prob: float | None, *, buy_prob: float = 0.55) -> dict:
    if prob is None:
        return {"ml_prob": None, "shadow_would_buy": None, "shadow_size_pct": None}
    # Map probability onto the conviction bands without replacing a gate.
    if prob < buy_prob:
        size = 0.0
    elif prob < 0.7:
        size = 0.03 + (prob - buy_prob) / (0.7 - buy_prob) * 0.02
    elif prob < 0.85:
        size = 0.06 + (prob - 0.7) / 0.15 * 0.04
    else:
        size = min(0.15, 0.10 + (prob - 0.85) / 0.15 * 0.05)
    return {"ml_prob": prob, "shadow_would_buy": prob >= buy_prob, "shadow_size_pct": round(size, 4)}


def apply_mode(mode: str, decision: str, passed: bool, prob: float | None, *, buy_prob: float = 0.55) -> str:
    """Primary can replace the score threshold. It cannot create a buy when gates failed."""
    if not passed:
        return "skip"
    if mode != "primary" or prob is None:
        return decision
    return "paper" if prob >= buy_prob else "watch"


def status_text(model_dir: Path) -> str:
    current = model_dir / "current.json"
    if not current.exists():
        return "ml model: none yet (need 500 labeled rows)"
    meta = json.loads(current.read_text(encoding="utf-8"))
    metrics = meta.get("metrics") or {}
    top = (metrics.get("features") or [])[:5]
    names = ", ".join(f"{item['feature']}={item['gain']:.0f}" for item in top) or "n/a"
    auc = metrics.get("auc")
    prec = metrics.get("precision_top_decile")
    return (
        f"model={meta.get('version')} auc={auc} precision_top_decile={prec} "
        f"n_train={metrics.get('n_train')} n_valid={metrics.get('n_valid')} top={names}"
    )


FEATURE_COUNT = len(FEATURES)
