from __future__ import annotations

import numpy as np


def multilabel_prf(golds, preds, labels):
    """Per-label P/R/F1 + macro/micro (same definition as WikiSTAR reproduce/benchmark.py)."""
    rows, TP, FP, FN = {}, 0, 0, 0
    for lab in labels:
        tp = sum(lab in g and lab in p for g, p in zip(golds, preds))
        fp = sum(lab not in g and lab in p for g, p in zip(golds, preds))
        fn = sum(lab in g and lab not in p for g, p in zip(golds, preds))
        pr = tp / (tp + fp) if tp + fp else 0.0
        rc = tp / (tp + fn) if tp + fn else 0.0
        rows[lab] = {"support": tp + fn, "P": pr, "R": rc, "F1": 2 * pr * rc / (pr + rc) if pr + rc else 0.0}
        TP, FP, FN = TP + tp, FP + fp, FN + fn
    # macro over labels that actually occur in gold (tiny samples have empty labels)
    present = [r for r in rows.values() if r["support"] > 0] or list(rows.values())
    macro = {k: float(np.mean([r[k] for r in present])) for k in ("P", "R", "F1")}
    mp = TP / (TP + FP) if TP + FP else 0.0
    mr = TP / (TP + FN) if TP + FN else 0.0
    micro = {"P": mp, "R": mr, "F1": 2 * mp * mr / (mp + mr) if mp + mr else 0.0}
    return rows, macro, micro


def binary_metrics(y_true, scores, threshold=0.5):
    """y_true: 1 = inconsistent. Returns AUROC / accuracy / F1 (positive = inconsistent)."""
    from sklearn.metrics import accuracy_score, f1_score, roc_auc_score

    y, s = np.asarray(y_true), np.asarray(scores, dtype=float)
    pred = (s >= threshold).astype(int)
    out = {"n": int(len(y)), "accuracy": float(accuracy_score(y, pred)), "F1": float(f1_score(y, pred, zero_division=0))}
    out["AUROC"] = float(roc_auc_score(y, s)) if len(set(y.tolist())) == 2 else float("nan")
    return out
