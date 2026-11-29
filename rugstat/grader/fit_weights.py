"""Weight refit: logistic regression (+ a depth-3 decision tree for interactions).

* Inputs: the 7 rule values of every gates-passed score; target: score_labels.label (2x before -35%).
* Time-based split: train on the oldest 80 %, test on the newest 20 % (never shuffled).
* New weights = positive logistic coefficients normalised to sum 100.
* Judged on after-fee replay PnL on the test period against the current weights.
* Saved as a NEW weights_versions row. Activated only if weights_auto_apply is on AND it beats
  the current weights; otherwise it waits for approval on the dashboard (/weights).
"""
from __future__ import annotations

from rugstat.scorer.scorer import RULES


def dataset(scores: list[dict], labels: dict) -> list[tuple[int, list[float], int, float | None]]:
    rows = []
    for s in scores:
        if not s.get("gates_passed"):
            continue
        lab = labels.get(s["id"])
        if not lab or lab.get("label") is None:
            continue
        x = [float(s.get(k) or 0) for k in RULES]
        rows.append((s["ts_utc_ms"], x, int(lab["label"]), lab.get("ret_1h")))
    rows.sort(key=lambda r: r[0])
    return rows


def replay_pnl(rows, weights: dict, threshold: float, cost_pct: float) -> dict:
    n, pnl = 0, 0.0
    for _, x, lab, r1h in rows:
        sc = sum(float(weights.get(k, 0)) * v for k, v in zip(RULES, x))
        if sc >= threshold:
            n += 1
            # outcome proxy: +100 % (TP half) when label=1, else stop -35 %, capped by realised 1h return
            ret = 1.0 if lab == 1 else max(-0.35, r1h if r1h is not None else -0.35)
            pnl += ret - cost_pct / 100
    return {"trades": n, "pnl_units": pnl, "avg": pnl / n if n else 0.0}


def fit(rows, current_weights: dict, threshold: float = 70, test_frac: float = 0.2, cost_pct: float = 3.5,
        min_rows: int = 2000) -> dict:
    if len(rows) < min_rows:
        return {"ok": False, "reason": f"need {min_rows} labeled rows, have {len(rows)}"}
    import numpy as np
    from sklearn.linear_model import LogisticRegression
    from sklearn.metrics import roc_auc_score
    from sklearn.tree import DecisionTreeClassifier, export_text

    cut = int(len(rows) * (1 - test_frac))
    train, test = rows[:cut], rows[cut:]
    Xtr = np.array([r[1] for r in train]); ytr = np.array([r[2] for r in train])
    Xte = np.array([r[1] for r in test]); yte = np.array([r[2] for r in test])
    if len(set(ytr)) < 2:
        return {"ok": False, "reason": "training labels have one class only"}
    lr = LogisticRegression(max_iter=1000).fit(Xtr, ytr)
    coefs = dict(zip(RULES, lr.coef_[0].tolist()))
    pos = {k: max(0.0, v) for k, v in coefs.items()}
    tot = sum(pos.values())
    if tot <= 0:
        return {"ok": False, "reason": "no positive coefficients", "coefs": coefs}
    new_w = {k: round(v / tot * 100, 2) for k, v in pos.items()}
    tree = DecisionTreeClassifier(max_depth=3, min_samples_leaf=max(5, len(train) // 50)).fit(Xtr, ytr)
    auc = None
    if len(set(yte)) > 1:
        auc = float(roc_auc_score(yte, lr.predict_proba(Xte)[:, 1]))
    rn = replay_pnl(test, new_w, threshold, cost_pct)
    rc = replay_pnl(test, current_weights, threshold, cost_pct)
    return {"ok": True, "weights": new_w, "metrics": {
        "n_train": len(train), "n_test": len(test), "auc_test": auc, "coefs": coefs,
        "intercept": float(lr.intercept_[0]), "tree": export_text(tree, feature_names=RULES),
        "tree_test_acc": float(tree.score(Xte, yte)) if len(test) else None,
        "replay_new": rn, "replay_current": rc, "beats_current": rn["pnl_units"] > rc["pnl_units"],
        "threshold": threshold, "split": "time 80/20"}}
