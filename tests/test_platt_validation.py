"""Tests for S0-1: Platt coefficient validation and bypass flag.

Targets the helpers in models/_platt_validation.py directly so tests run
without loading TensorFlow / Keras. The helpers are also re-exported from
models.tornado_ai; those re-exports stay under test in the integration
suite, not here.

Run with:
    pytest tests/test_platt_validation.py -v
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from models._platt_validation import (
    _PLATT_A_MAX,
    _PLATT_A_MIN,
    _PLATT_MIN_TRAIN_SAMPLES,
    _is_valid_platt,
    _platt_cohort_quality_gate,
    _platt_bypass_enabled,
)


class TestIsValidPlatt:
    def test_rejects_the_0113_regression(self):
        assert _is_valid_platt(0.113, 0.0) is False

    def test_rejects_negative_a(self):
        assert _is_valid_platt(-1.0, 0.0) is False

    def test_rejects_a_above_max(self):
        assert _is_valid_platt(2.5, 0.0) is False

    def test_rejects_nan_inf(self):
        assert _is_valid_platt(float("nan"), 0.0) is False
        assert _is_valid_platt(1.0, float("inf")) is False

    def test_rejects_non_numeric(self):
        assert _is_valid_platt("bad", 0.0) is False
        assert _is_valid_platt(None, 0.0) is False

    def test_accepts_typical_valid_fit(self):
        assert _is_valid_platt(1.0, -0.2) is True
        assert _is_valid_platt(0.8, 0.5) is True
        assert _is_valid_platt(1.5, -1.0) is True

    def test_accepts_range_boundaries(self):
        assert _is_valid_platt(_PLATT_A_MIN, 0.0) is True
        assert _is_valid_platt(_PLATT_A_MAX, 0.0) is True


class TestPlattBypassEnabled:
    def setup_method(self):
        self._saved = os.environ.pop("CALM_PLATT_BYPASS", None)

    def teardown_method(self):
        os.environ.pop("CALM_PLATT_BYPASS", None)
        if self._saved is not None:
            os.environ["CALM_PLATT_BYPASS"] = self._saved

    def test_defaults_to_bypassed(self):
        assert _platt_bypass_enabled() is True

    def test_false_opts_in(self):
        os.environ["CALM_PLATT_BYPASS"] = "false"
        assert _platt_bypass_enabled() is False

    def test_case_insensitive_false(self):
        os.environ["CALM_PLATT_BYPASS"] = "False"
        assert _platt_bypass_enabled() is False
        os.environ["CALM_PLATT_BYPASS"] = "FALSE"
        assert _platt_bypass_enabled() is False

    def test_true_keeps_bypass_on(self):
        os.environ["CALM_PLATT_BYPASS"] = "true"
        assert _platt_bypass_enabled() is True

    def test_garbage_value_keeps_bypass_on(self):
        os.environ["CALM_PLATT_BYPASS"] = "yes-please"
        assert _platt_bypass_enabled() is True

    def test_whitespace_tolerated(self):
        os.environ["CALM_PLATT_BYPASS"] = "  false  "
        assert _platt_bypass_enabled() is False


class TestConstants:
    def test_min_train_samples_is_at_least_200(self):
        assert _PLATT_MIN_TRAIN_SAMPLES >= 200

    def test_a_range_covers_unity(self):
        assert _PLATT_A_MIN <= 1.0 <= _PLATT_A_MAX

    def test_a_range_excludes_0113_regression(self):
        assert not (_PLATT_A_MIN <= 0.113 <= _PLATT_A_MAX)


class TestPlattQualityGate:
    def test_rejects_inverted_cohort_before_fit(self):
        raw_probs = [0.35] * 100 + [0.75] * 250
        labels = [1] * 100 + [0] * 250

        report = _platt_cohort_quality_gate(raw_probs, labels)

        assert report["ok"] is False
        assert report["reason"] == "separation_below_floor"
        assert report["mean_pos"] < report["mean_neg"]

    def test_rejects_out_of_range_probability(self):
        raw_probs = [0.70] * 100 + [0.20] * 99 + [3.16]
        labels = [1] * 100 + [0] * 100

        report = _platt_cohort_quality_gate(raw_probs, labels)

        assert report["ok"] is False
        assert report["reason"] == "prob_out_of_range"

    def test_train_platt_rejects_negative_slope_cohort(self, tmp_path):
        import pytest

        pytest.importorskip("tensorflow")
        pytest.importorskip("sklearn")
        from models.tornado_ai import TornadoAI

        ai = TornadoAI.__new__(TornadoAI)
        ai.model_path = str(tmp_path / "tornado_ai")
        ai._platt_a = None
        ai._platt_b = None
        raw_probs = [0.35] * 100 + [0.75] * 250
        labels = [1] * 100 + [0] * 250

        ok = ai.train_platt_calibrator_with_quality_gate(raw_probs, labels)

        assert ok is False
        assert not (tmp_path / "tornado_ai_platt.json").exists()
        attempt_log = tmp_path / "_platt_attempt_log.jsonl"
        assert attempt_log.exists()
        assert '"reason": "separation_below_floor"' in attempt_log.read_text()
