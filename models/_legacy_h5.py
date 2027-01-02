"""Open .h5 models saved by Keras 2 (TensorFlow <= 2.15) under Keras 3.

Keras 2 counted a nested model's own graph as call 0, so the first real call to
it was recorded as call 1. Keras 3 counts from 0, and refuses such files with
"Invalid Functional model configuration". This rewrites the recorded call
numbers in a temporary copy; the original file is never modified.

Keras 2 training settings (losses, metrics, optimizer) do not carry over, so
converted models are returned uncompiled: compile them before training.
"""
import json
import logging
import os
import shutil
import tempfile

import h5py
from tensorflow.keras.models import load_model

logger = logging.getLogger(__name__)

_NESTED = ("Functional", "Model", "Sequential")


def _fix_graph(cfg):
    """Renumber calls to nested models in a Keras 2 functional config, in place."""
    layers = cfg.get("layers", [])
    nested = {l["config"]["name"] for l in layers if l.get("class_name") in _NESTED}

    def walk(node):
        if not isinstance(node, list):
            return
        if (len(node) >= 3 and isinstance(node[0], str)
                and isinstance(node[1], int) and isinstance(node[2], int)):
            if node[0] in nested and node[1] > 0:
                node[1] -= 1
            return
        for child in node:
            walk(child)

    for layer in layers:
        walk(layer.get("inbound_nodes", []))
        if layer.get("class_name") in _NESTED:
            _fix_graph(layer["config"])
    walk(cfg.get("output_layers", []))
    # A one-item list means "returns a list" to Keras 3, but "returns a tensor"
    # to Keras 2, so unwrap it.
    for key in ("input_layers", "output_layers"):
        if len(cfg.get(key, [])) == 1 and isinstance(cfg[key][0], list):
            cfg[key] = cfg[key][0]


def load_h5_model(path, custom_objects=None):
    """load_model() that also accepts files saved by Keras 2."""
    try:
        with h5py.File(path, "r") as f:
            version = f.attrs.get("keras_version", b"")
            raw = f.attrs.get("model_config")
    except OSError:
        return load_model(path, custom_objects=custom_objects)
    version = version.decode() if isinstance(version, bytes) else str(version)
    if raw is None or not version.startswith("2."):
        return load_model(path, custom_objects=custom_objects)

    cfg = json.loads(raw)
    _fix_graph(cfg["config"])
    logger.info("Converting Keras %s model for this version: %s", version, path)
    with tempfile.TemporaryDirectory() as tmp:
        copy = os.path.join(tmp, os.path.basename(path))
        shutil.copyfile(path, copy)
        with h5py.File(copy, "r+") as f:
            f.attrs["model_config"] = json.dumps(cfg).encode()
        return load_model(copy, custom_objects=custom_objects, compile=False)
