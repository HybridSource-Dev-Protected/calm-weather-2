"""Platt-scaling safety rails (Sprint 0 story S0-1).

The prior production calibrator was fit on only 500 samples and produced
``a = 0.113``, which collapsed all high-confidence model outputs toward ~73%.
These guardrails make that failure mode impossible to re-introduce silently,
whether via a stale ``*_platt.json`` on disk or a small retrain window.

While Sprint 1 (S1-1) stands up a proper isotonic/calibration module in
``models/calibration.py``, all Platt paths in ``models/tornado_ai.py``
default to bypassed so raw sigmoid continues to ship. Operators can opt in
with ``CALM_PLATT_BYPASS=false`` once a validated calibrator is in place.

This module is deliberately import-cheap: it has no TensorFlow / sklearn
dependency, so tests can import it without loading the heavy model stack.
"""
from __future__ import annotations

import os
from typing import Any, Dict, Iterable

import numpy as np

# --------------------------------------------------------------------------- #
# Constants
# --------------------------------------------------------------------------- #
# a < 0.5 is suspiciously flat (signal collapse toward the mean probability);
# a > 2.0 is suspiciously steep (over-correction, numerically unstable).
# A well-behaved Platt fit typically lands near a ~ 1.0.
_PLATT_A_MIN: float = 0.5
_PLATT_A_MAX: float = 2.0

# The a=0.113 regression came from a 500-sample fit. 10 (the prior minimum) is
# how that slipped through. 200 is still a floor, not a target.
_PLATT_MIN_TRAIN_SAMPLES: int = 200
_PLATT_MIN_CLASS_SAMPLES: int = 30
_PLATT_MIN_SEPARATION: float = 0.05
_PLATT_MIN_AUC: float = 0.55


# --------------------------------------------------------------------------- #
# Helpers
# --------------------------------------------------------------------------- #
def _is_valid_platt(a: Any, b: Any) -> bool:
    """Return True iff ``(a, b)`` are safe to use as Platt scaling coefficients.

    Rejects the a=0.113 / degenerate-fit case that caused all high-confidence
    outputs to collapse to ~73% in the prior production calibrator. Also
    rejects NaN/Inf, negative slopes (which invert monotonicity), and any
    non-numeric input.
    """
    try:
        a = float(a)
        b = float(b)
    except (TypeError, ValueError):
        return False
    if not (np.isfinite(a) and np.isfinite(b)):
        return False
    return _PLATT_A_MIN <= a <= _PLATT_A_MAX


def _platt_bypass_enabled() -> bool:
    """Return True iff Platt scaling should be bypassed in predict paths.

    Defaults to True until Sprint 1 (S1-1) ships a validated calibrator.
    Operators can set ``CALM_PLATT_BYPASS=false`` to opt in to Platt output.
    Anything other than an explicit ``"false"`` keeps the bypass on.
    """
    return os.environ.get("CALM_PLATT_BYPASS", "true").strip().lower() != "false"


def _auc_score(raw_probs: np.ndarray, labels: np.ndarray) -> float:
    """Compute ROC AUC without importing sklearn."""
    pos = labels == 1
    neg = labels == 0
    n_pos = int(pos.sum())
    n_neg = int(neg.sum())
    if n_pos == 0 or n_neg == 0:
        return float("nan")

    order = np.argsort(raw_probs, kind="mergesort")
    sorted_scores = raw_probs[order]
    ranks = np.empty(len(raw_probs), dtype=np.float64)
    i = 0
    while i < len(sorted_scores):
        j = i + 1
        while j < len(sorted_scores) and sorted_scores[j] == sorted_scores[i]:
            j += 1
        avg_rank = (i + 1 + j) / 2.0
        ranks[order[i:j]] = avg_rank
        i = j

    rank_sum_pos = float(ranks[pos].sum())
    return (rank_sum_pos - n_pos * (n_pos + 1) / 2.0) / (n_pos * n_neg)


def _platt_cohort_quality_gate(raw_probs: Iterable[Any], labels: Iterable[Any]) -> Dict[str, Any]:
    """Return a quality report for a candidate Platt calibration cohort."""
    try:
        probs = np.asarray(list(raw_probs), dtype=np.float64)
        y = np.asarray(list(labels), dtype=np.int32)
    except (TypeError, ValueError) as exc:
        return {"ok": False, "reason": "cohort_parse_failed", "error": str(exc)}

    report: Dict[str, Any] = {
        "ok": False,
        "reason": None,
        "n": int(probs.size),
        "n_pos": int((y == 1).sum()) if y.size else 0,
        "n_neg": int((y == 0).sum()) if y.size else 0,
        "auc": None,
        "mean_pos": None,
        "mean_neg": None,
        "separation": None,
        "prob_min": None,
        "prob_max": None,
    }

    if probs.size != y.size:
        report["reason"] = "cohort_size_mismatch"
        return report
    if probs.size < _PLATT_MIN_TRAIN_SAMPLES:
        report["reason"] = "n_below_floor"
        return report
    if not np.isfinite(probs).all():
        report["reason"] = "prob_non_finite"
        return report

    report["prob_min"] = float(probs.min())
    report["prob_max"] = float(probs.max())
    if report["prob_min"] < 0.0 or report["prob_max"] > 1.0:
        report["reason"] = "prob_out_of_range"
        return report
    if not np.isin(y, [0, 1]).all():
        report["reason"] = "label_out_of_range"
        return report
    if report["n_pos"] < _PLATT_MIN_CLASS_SAMPLES:
        report["reason"] = "n_positives_below_floor"
        return report
    if report["n_neg"] < _PLATT_MIN_CLASS_SAMPLES:
        report["reason"] = "n_negatives_below_floor"
        return report

    pos_probs = probs[y == 1]
    neg_probs = probs[y == 0]
    report["mean_pos"] = float(pos_probs.mean())
    report["mean_neg"] = float(neg_probs.mean())
    report["separation"] = report["mean_pos"] - report["mean_neg"]
    if report["separation"] <= _PLATT_MIN_SEPARATION:
        report["reason"] = "separation_below_floor"
        return report

    auc = float(_auc_score(probs, y))
    report["auc"] = auc
    if not np.isfinite(auc) or auc < _PLATT_MIN_AUC:
        report["reason"] = "auc_below_floor"
        return report

    report["ok"] = True
    report["reason"] = "passed"
    return report
