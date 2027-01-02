"""Keras 3 upgrade: old model files must open, and training must still work."""
import json
import os

import h5py
import numpy as np
import pytest

keras = pytest.importorskip("keras")

from models._legacy_h5 import load_h5_model  # noqa: E402
from models.tornado_ai import CriticalSuccessIndex, TornadoAI  # noqa: E402


def _nested_model():
    inner_in = keras.Input((3,), name="inner_in")
    inner = keras.Model(inner_in, keras.layers.Dense(4, name="d1")(inner_in), name="inner")
    x = keras.Input((3,), name="x")
    return keras.Model(x, keras.layers.Dense(1, name="d2")(inner(x)))


def _as_keras2_file(model, path):
    """Write `model` the way Keras 2.13 did: list-style nodes, nested call = 1."""
    model.save(path)
    names = [l.name for l in model.layers]

    def layer(cls, name, cfg, inbound):
        return {"class_name": cls, "name": name, "config": {"name": name, **cfg},
                "inbound_nodes": inbound}

    dense = {"activation": "linear", "use_bias": True}
    inner = {"name": "inner", "trainable": True, "layers": [
        layer("InputLayer", "inner_in", {"batch_input_shape": [None, 3], "dtype": "float32"}, []),
        layer("Dense", "d1", {**dense, "units": 4}, [[["inner_in", 0, 0, {}]]])],
        "input_layers": [["inner_in", 0, 0]], "output_layers": [["d1", 0, 0]]}
    outer = {"name": "outer", "trainable": True, "layers": [
        layer("InputLayer", "x", {"batch_input_shape": [None, 3], "dtype": "float32"}, []),
        {"class_name": "Functional", "name": "inner", "config": inner,
         "inbound_nodes": [[["x", 0, 0, {}]]]},
        layer("Dense", "d2", {**dense, "units": 1}, [[["inner", 1, 0, {}]]])],
        "input_layers": [["x", 0, 0]], "output_layers": [["d2", 0, 0]]}
    assert names == ["x", "inner", "d2"]
    with h5py.File(path, "r+") as f:
        f.attrs["keras_version"] = b"2.13.1"
        f.attrs["model_config"] = json.dumps({"class_name": "Functional", "config": outer}).encode()


def test_keras2_file_with_nested_model_opens_and_is_not_modified(tmp_path):
    model, path = _nested_model(), str(tmp_path / "old.h5")
    _as_keras2_file(model, path)
    before = open(path, "rb").read()
    x = np.random.rand(5, 3).astype("float32")
    loaded = load_h5_model(path)
    got = loaded.predict(x, verbose=0)
    assert isinstance(got, np.ndarray) and got.shape == (5, 1)
    np.testing.assert_allclose(got, model.predict(x, verbose=0), atol=1e-6)
    assert open(path, "rb").read() == before


def test_weather_training_runs_and_reloads(tmp_path):
    ai = TornadoAI(model_path=str(tmp_path / "m"))
    labels = [{"tornado": int(i % 4 == 0), "severity": i % 4} for i in range(80)]
    metrics = [{"cape": 500 + 3000 * l["tornado"], "helicity": 50 + 300 * l["tornado"],
                "wind_shear": 20 + 30 * l["tornado"]} for l in labels]
    ai._post_train_sanity_check_weather = lambda *a, **k: (True, "skipped")
    result = ai.train({"validation_based": True, "weather_metrics": metrics, "labels": labels},
                      epochs=1, batch_size=16)
    assert result["status"] == "success", result
    assert os.path.exists(tmp_path / "m_combined.h5")
    assert TornadoAI(model_path=str(tmp_path / "m")).is_model_trained()


def test_csi_metric_counts():
    m = CriticalSuccessIndex()
    m.update_state(np.array([[1.], [0.], [1.], [0.]]), np.array([[.9], [.8], [.1], [.2]]))
    assert float(m.result()) == pytest.approx(1 / 3)
