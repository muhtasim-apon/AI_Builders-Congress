"""Evaluation metrics (statistics.md sec 4-5). Pure numpy; every function validates its input.

y: int labels (n,), p: probabilities (n, k) with rows summing to 1.
"""

from __future__ import annotations

from collections.abc import Callable
from itertools import pairwise
from typing import Any

import numpy as np
import numpy.typing as npt

IntArr = npt.NDArray[np.int64]
FloatArr = npt.NDArray[np.float64]


def _check(y: IntArr, p: FloatArr) -> None:
    if p.ndim != 2 or y.ndim != 1 or len(y) != len(p) or len(y) == 0:
        raise ValueError("need y (n,) and p (n, k) with n > 0")
    if y.min() < 0 or y.max() >= p.shape[1]:
        raise ValueError("label out of range")


def confusion(y: IntArr, pred: IntArr, k: int) -> IntArr:
    m = np.zeros((k, k), dtype=np.int64)
    np.add.at(m, (y, pred), 1)
    return m


def per_class(y: IntArr, pred: IntArr, k: int) -> dict[str, FloatArr]:
    m = confusion(y, pred, k).astype(np.float64)
    tp = np.diag(m)
    with np.errstate(divide="ignore", invalid="ignore"):
        precision = np.where(m.sum(0) > 0, tp / m.sum(0), 0.0)
        recall = np.where(m.sum(1) > 0, tp / m.sum(1), 0.0)
        f1 = np.where(precision + recall > 0, 2 * precision * recall / (precision + recall), 0.0)
    return {"precision": precision, "recall": recall, "f1": f1, "support": m.sum(1)}


def macro_f1(y: IntArr, pred: IntArr, k: int) -> float:
    """Mean F1 over classes present in y (absent classes would only add zeros)."""
    pc = per_class(y, pred, k)
    present = pc["support"] > 0
    return float(pc["f1"][present].mean())


def balanced_accuracy(y: IntArr, pred: IntArr, k: int) -> float:
    pc = per_class(y, pred, k)
    return float(pc["recall"][pc["support"] > 0].mean())


def ece(y: IntArr, p: FloatArr, bins: int = 15) -> float:
    """Expected calibration error of the top-1 confidence, equal-width bins."""
    _check(y, p)
    conf = p.max(1)
    correct = (p.argmax(1) == y).astype(np.float64)
    edges = np.linspace(0, 1, bins + 1)
    total = 0.0
    for lo, hi in pairwise(edges):
        mask = (conf > lo) & (conf <= hi)
        if mask.any():
            total += mask.mean() * abs(correct[mask].mean() - conf[mask].mean())
    return float(total)


def softmax(logits: FloatArr, temperature: float = 1.0) -> FloatArr:
    if temperature <= 0:
        raise ValueError("temperature must be > 0")
    z = logits / temperature
    z = z - z.max(1, keepdims=True)
    e = np.exp(z)
    return e / e.sum(1, keepdims=True)


def nll(y: IntArr, p: FloatArr) -> float:
    _check(y, p)
    return float(-np.log(np.clip(p[np.arange(len(y)), y], 1e-12, None)).mean())


def fit_temperature(y: IntArr, logits: FloatArr) -> float:
    """Scalar T minimising validation NLL (Guo et al. 2017). Log-grid then golden-section refine."""
    grid = np.exp(np.linspace(np.log(0.05), np.log(20), 120))
    losses = [nll(y, softmax(logits, t)) for t in grid]
    i = int(np.argmin(losses))
    lo, hi = grid[max(0, i - 1)], grid[min(len(grid) - 1, i + 1)]
    g = (np.sqrt(5) - 1) / 2
    for _ in range(60):
        a, b = hi - g * (hi - lo), lo + g * (hi - lo)
        if nll(y, softmax(logits, a)) < nll(y, softmax(logits, b)):
            hi = b
        else:
            lo = a
    return float((lo + hi) / 2)


def risk_coverage(y: IntArr, p: FloatArr) -> dict[str, Any]:
    """Coverage/selective-accuracy at every confidence threshold, and AURC (lower is better)."""
    _check(y, p)
    conf = p.max(1)
    order = np.argsort(-conf, kind="stable")
    correct = (p.argmax(1) == y)[order].astype(np.float64)
    n = len(y)
    sel_acc = np.cumsum(correct) / np.arange(1, n + 1)
    return {
        "thresholds": conf[order],
        "coverage": np.arange(1, n + 1) / n,
        "selective_accuracy": sel_acc,
        "aurc": float(np.mean(1 - sel_acc)),
    }


def threshold_for(y: IntArr, p: FloatArr, target_accuracy: float) -> float:
    """Lowest confidence threshold whose selective accuracy on (y, p) is >= target. 1.0 if none."""
    if not 0 < target_accuracy <= 1:
        raise ValueError("target must be in (0, 1]")
    rc = risk_coverage(y, p)
    ok = np.nonzero(rc["selective_accuracy"] >= target_accuracy)[0]
    if len(ok) == 0:
        return 1.0
    # keep a prefix only if every larger prefix that we accept is also fine: take the largest index
    return float(rc["thresholds"][ok.max()])


def at_threshold(y: IntArr, p: FloatArr, tau: float) -> dict[str, float]:
    _check(y, p)
    keep = p.max(1) >= tau
    cov = float(keep.mean())
    acc = float((p.argmax(1)[keep] == y[keep]).mean()) if keep.any() else float("nan")
    return {"tau": tau, "coverage": cov, "selective_accuracy": acc}


def bootstrap_ci(
    y: IntArr,
    pred: IntArr,
    stat: Callable[[IntArr, IntArr], float],
    *,
    n: int = 1000,
    seed: int = 0,
    alpha: float = 0.05,
) -> tuple[float, float, float]:
    """(point, low, high) percentile bootstrap over test items."""
    if len(y) != len(pred) or len(y) == 0:
        raise ValueError("y and pred must be non-empty and equal length")
    rng = np.random.default_rng(seed)
    idx = rng.integers(0, len(y), size=(n, len(y)))
    values = np.array([stat(y[i], pred[i]) for i in idx])
    lo, hi = np.quantile(values, [alpha / 2, 1 - alpha / 2])
    return float(stat(y, pred)), float(lo), float(hi)


def mcnemar(y: IntArr, pred_a: IntArr, pred_b: IntArr) -> dict[str, float]:
    """Exact two-sided McNemar test on paired predictions."""
    from math import comb

    a_ok, b_ok = pred_a == y, pred_b == y
    b01 = int((a_ok & ~b_ok).sum())
    b10 = int((~a_ok & b_ok).sum())
    m = b01 + b10
    if m == 0:
        return {"a_only": 0, "b_only": 0, "p_value": 1.0}
    tail = sum(comb(m, i) for i in range(min(b01, b10) + 1)) / 2**m
    return {"a_only": b01, "b_only": b10, "p_value": float(min(1.0, 2 * tail))}
