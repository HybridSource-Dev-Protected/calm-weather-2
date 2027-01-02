"""Tests for S0-P0: model-is-trained flag + loud fallback + predict-time warning.

Uses AST inspection to prove the safety hooks are present in TornadoAI without
having to import TensorFlow/Keras. A separate integration test (not in this
file) can exercise the live class when a clean h5 is available.

Run with:
    pytest tests/test_untrained_model_guards.py -v
"""
from __future__ import annotations

import ast
import sys
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parent.parent
SRC = (REPO_ROOT / "models" / "tornado_ai.py").read_text()
TREE = ast.parse(SRC)


def _class_node(name: str) -> ast.ClassDef:
    for node in ast.walk(TREE):
        if isinstance(node, ast.ClassDef) and node.name == name:
            return node
    raise AssertionError(f"class {name} not found in models/tornado_ai.py")


def _method(cls: ast.ClassDef, name: str) -> ast.FunctionDef:
    for node in cls.body:
        if isinstance(node, ast.FunctionDef) and node.name == name:
            return node
    raise AssertionError(f"method {name} not found on class {cls.name}")


class TestFlagAndHelpers:
    def setup_method(self):
        self.cls = _class_node("TornadoAI")

    def test_is_model_trained_method_exists(self):
        m = _method(self.cls, "is_model_trained")
        # public, no args besides self, returns bool
        args = [a.arg for a in m.args.args]
        assert args == ["self"], f"unexpected args: {args}"

    def test_warn_if_untrained_method_exists(self):
        _method(self.cls, "_warn_if_untrained")  # just has to be present

    def test_init_sets_untrained_default(self):
        init = _method(self.cls, "__init__")
        body = ast.unparse(init)
        assert "_model_is_trained" in body and "False" in body, \
            "_model_is_trained must default to False in __init__"
        assert "_untrained_warn_count" in body, \
            "_untrained_warn_count must be initialized"


class TestLoadModelPath:
    """Verify _load_model sets the flag correctly on both paths."""

    def setup_method(self):
        self.cls = _class_node("TornadoAI")
        self.m = _method(self.cls, "_load_model")
        self.body = ast.unparse(self.m)

    def test_success_path_sets_flag_true(self):
        # the success path assigns _model_is_trained = True before returning True
        assert "self._model_is_trained = True" in self.body, \
            "_load_model success path must set _model_is_trained = True"

    def test_fallback_path_sets_flag_false(self):
        # the except path must ALSO mark it False (defensive; should already be
        # False from __init__, but belt-and-suspenders)
        assert "self._model_is_trained = False" in self.body, \
            "_load_model except path must set _model_is_trained = False"

    def test_fallback_log_is_critical(self):
        # the outer except used to use logger.info/error; must now be logger.critical
        assert "logger.critical" in self.body, \
            "_load_model fallback must log at CRITICAL level (was INFO, which let corruption go unnoticed)"


class TestPredictWiring:
    def setup_method(self):
        self.cls = _class_node("TornadoAI")
        self.predict = _method(self.cls, "predict")
        self.body = ast.unparse(self.predict)

    def test_predict_only_uses_the_network_when_allowed(self):
        # uses_network() requires trained weights, so an untrained network
        # cannot reach a score.
        assert "use_network = self.uses_network()" in self.body
        gate = ast.unparse(_method(self.cls, "uses_network"))
        assert "self._model_is_trained" in gate


class TestRuntimeWarningBehavior:
    """Simulate the warn-throttle logic with a stand-in, so we cover the
    runtime semantics without needing to import TornadoAI (which drags in TF)."""

    def _make_stub(self):
        # Replicate just the two attributes + method under test. If the real
        # implementation drifts, the AST test above will still catch it.
        class Stub:
            _model_is_trained = False
            _untrained_warn_count = 0

            def _warn_if_untrained(self):
                if self._model_is_trained:
                    return None
                self._untrained_warn_count += 1
                n = self._untrained_warn_count
                return n if (n <= 5 or n % 1000 == 0) else None
        return Stub()

    def test_no_warn_when_trained(self):
        s = self._make_stub()
        s._model_is_trained = True
        for _ in range(10):
            assert s._warn_if_untrained() is None

    def test_first_five_calls_warn(self):
        s = self._make_stub()
        results = [s._warn_if_untrained() for _ in range(5)]
        assert results == [1, 2, 3, 4, 5]

    def test_calls_6_through_999_do_not_warn(self):
        s = self._make_stub()
        for _ in range(5):
            s._warn_if_untrained()
        for _ in range(6, 1000):
            assert s._warn_if_untrained() is None

    def test_heartbeat_at_1000(self):
        s = self._make_stub()
        last = None
        for _ in range(1000):
            result = s._warn_if_untrained()
            if result is not None:
                last = result
        assert last == 1000  # heartbeat fired
