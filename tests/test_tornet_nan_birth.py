from __future__ import annotations

import numpy as np
import pytest

pytest.importorskip("tensorflow")

from models.tornado_ai import TornadoAI  # noqa: E402


def test_current_tornet_checkpoint_returns_finite_high_reflectivity_probability():
    ai = TornadoAI("models/saved/tornado_ai")
    if not ai.is_model_trained() or ai.combined_model is None:
        pytest.skip("current combined checkpoint is not available")

    dbz = np.full((120, 120), 0.85, dtype=np.float32)
    vel_pos = np.full((120, 120), 0.70, dtype=np.float32)
    vel_neg = np.full((120, 120), 0.30, dtype=np.float32)
    tile = np.stack([dbz, vel_pos, vel_neg], axis=-1)
    weather = {
        "cape": 2000.0,
        "helicity": 150.0,
        "wind_shear": 30.0,
        "storm_motion": 35.0,
        "temperature": 78.0,
        "dewpoint": 68.0,
        "humidity": 70.0,
        "pressure": 1005.0,
        "precipitable_water": 1.5,
        "lapse_rate": 7.0,
        "significant_tornado": 2.0,
        "supercell_composite": 8.0,
    }

    prob = ai.predict_tornet({"tensor_3ch": tile}, weather_data=weather)

    assert prob is not None
    assert isinstance(prob, float)
    assert np.isfinite(prob)
    assert 0.0 <= prob <= 1.0
