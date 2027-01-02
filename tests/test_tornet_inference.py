"""S0-2: Regression tests for predict_tornet numpy/TF coercion.

The Apr 22–23 incident: ``predict_tornet`` called ``.numpy()`` on values that
were already ``numpy.ndarray`` (depending on how the model was saved/loaded
and on whether a head layer silently failed). 6 predictions fell back to
HRRR-only inference, hurting precision.

These tests exercise the coercion path end-to-end without requiring the
~500 MB production TorNet weights on disk.
"""
from __future__ import annotations

import threading

import numpy as np
import pytest

# Importing tensorflow is expensive; gate every test on it being present.
tf = pytest.importorskip("tensorflow")

from models.tornado_ai import TornadoAI, _to_np  # noqa: E402


# ---------------------------------------------------------------------------
# _to_np() unit coverage — the helper that replaced the bare .numpy() calls.
# ---------------------------------------------------------------------------

def test_to_np_passes_through_ndarray():
    """An ndarray input must round-trip without raising."""
    arr = np.array([[0.1, 0.2, 0.3]], dtype=np.float32)
    out = _to_np(arr)
    assert isinstance(out, np.ndarray)
    np.testing.assert_array_equal(out, arr)


def test_to_np_converts_eager_tensor():
    """An EagerTensor input must be converted, not thrown away."""
    t = tf.constant([[0.42, 0.58]], dtype=tf.float32)
    out = _to_np(t)
    assert isinstance(out, np.ndarray)
    np.testing.assert_allclose(out, [[0.42, 0.58]], rtol=1e-6)


def test_to_np_handles_list_scalar():
    """Defensive: a Python list should also be coerced (via np.asarray)."""
    out = _to_np([0.1, 0.2])
    assert isinstance(out, np.ndarray)


# ---------------------------------------------------------------------------
# predict_tornet end-to-end — uses tiny in-memory stand-in models so the test
# runs in CI without the production weights.
# ---------------------------------------------------------------------------

def _build_tiny_tornet_branch() -> tf.keras.Model:
    """A 120x120x2 → 128-d embedding model, architecturally like the real one."""
    inp = tf.keras.Input(shape=(120, 120, 2))
    x = tf.keras.layers.Conv2D(8, 3, activation="relu")(inp)
    x = tf.keras.layers.GlobalAveragePooling2D()(x)
    out = tf.keras.layers.Dense(128, activation="relu")(x)
    return tf.keras.Model(inp, out)


def _build_tiny_weather_model() -> tf.keras.Model:
    """A 12 → 32 embedding model standing in for the weather branch."""
    inp = tf.keras.Input(shape=(12,))
    out = tf.keras.layers.Dense(32, activation="relu")(inp)
    return tf.keras.Model(inp, out)


def _build_tiny_combined_model() -> tf.keras.Model:
    """Minimal combined model with a concatenate + dense head, so the
    head-layer loop in predict_tornet has something meaningful to iterate."""
    a = tf.keras.Input(shape=(128,))
    b = tf.keras.Input(shape=(32,))
    concat = tf.keras.layers.Concatenate(name="concatenate")([a, b])
    h = tf.keras.layers.Dense(16, activation="relu")(concat)
    prob = tf.keras.layers.Dense(1, activation="sigmoid", name="prob_head")(h)
    return tf.keras.Model([a, b], prob)


@pytest.fixture
def ai_with_stubs() -> TornadoAI:
    ai = TornadoAI.__new__(TornadoAI)  # skip __init__ — avoid disk I/O
    import threading
    ai._model_lock = threading.Lock()
    ai._tornet_branch = _build_tiny_tornet_branch()
    ai._tornet_onnx = None
    ai._tornet_status_lock = threading.Lock()
    ai._tornet_counters = {}
    ai._tornet_last_reason = None
    ai._tornet_last_error = None
    ai._tornet_last_success_utc = None
    ai._model_is_trained = True
    ai.uses_network = lambda: True
    ai._temp_T = None
    ai._tornet_meta = {"dbz_mean": 0.0, "dbz_std": 1.0, "vel_mean": 0.0, "vel_std": 1.0}
    ai.weather_model = _build_tiny_weather_model()
    ai.combined_model = _build_tiny_combined_model()
    ai._platt_a = None
    ai._platt_b = None
    ai.weather_scaler = None  # preprocess_weather_data handles None scaler
    return ai


def test_predict_tornet_returns_valid_probability(ai_with_stubs):
    """Happy path: real TF tensors flow through the whole pipeline."""
    dbz = np.random.uniform(-10, 60, size=(120, 120)).astype(np.float32)
    vel = np.random.uniform(-30, 30, size=(120, 120)).astype(np.float32)
    weather = {
        "temperature": 72.0, "humidity": 65.0, "pressure": 1010.0,
        "wind_speed": 15.0, "wind_direction": 180.0, "cape": 1500.0,
        "cin": -50.0, "lcl": 800.0, "lifted_index": -3.0,
        "precipitation": 0.2, "dewpoint": 60.0, "cloud_cover": 70.0,
    }

    prob = ai_with_stubs.predict_tornet(dbz, vel, weather_data=weather)

    assert prob is not None, "predict_tornet returned None — branch path bailed"
    assert isinstance(prob, float)
    assert 0.0 <= prob <= 1.0, f"probability {prob} outside [0, 1]"


def test_predict_tornet_survives_ndarray_weather_output(ai_with_stubs, monkeypatch):
    """Regression: if the weather model returns a bare ndarray (as some
    tf.saved_model exports do), predict_tornet must still produce a float —
    not raise "numpy.ndarray object has no attribute numpy"."""
    real_weather = ai_with_stubs.weather_model

    class NdarrayReturningModel:
        """Mimics a Keras model whose __call__ returns a plain ndarray."""
        input = real_weather.input
        layers = real_weather.layers

        def __call__(self, x, training=False):
            out = real_weather(x, training=training)
            return np.asarray(out)  # strip the EagerTensor wrapper

    ai_with_stubs.weather_model = NdarrayReturningModel()

    dbz = np.zeros((120, 120), dtype=np.float32)
    vel = np.zeros((120, 120), dtype=np.float32)
    weather = {k: 0.0 for k in [
        "temperature", "humidity", "pressure", "wind_speed", "wind_direction",
        "cape", "cin", "lcl", "lifted_index", "precipitation", "dewpoint",
        "cloud_cover",
    ]}

    prob = ai_with_stubs.predict_tornet(dbz, vel, weather_data=weather)

    assert prob is not None
    assert isinstance(prob, float)
    assert 0.0 <= prob <= 1.0


def test_predict_tornet_returns_none_when_branch_missing():
    """Sanity: the documented fallback — returns None when the branch is
    not loaded — must still hold so callers can fall back to predict()."""
    ai = TornadoAI.__new__(TornadoAI)
    import threading
    ai._model_lock = threading.Lock()
    ai._tornet_branch = None
    ai._tornet_onnx = None
    ai._tornet_status_lock = threading.Lock()
    ai._tornet_counters = {}
    assert ai.predict_tornet(np.zeros((120, 120)), np.zeros((120, 120))) is None
