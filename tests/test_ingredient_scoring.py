"""CALM_ESTIMATE_MODE=ingredients: weather and measured radar, no network."""
import numpy as np
import pytest

from models.tornado_ai import TornadoAI

OUTBREAK = dict(cape=3500, helicity=400, wind_shear=60, significant_tornado=6, supercell_composite=15,
                srh_01km=300, lapse_rate=7.5, _climo_prob=0.01)
MARGINAL = dict(cape=900, helicity=120, wind_shear=30, significant_tornado=0.2, supercell_composite=1,
                srh_01km=60, lapse_rate=6.5, _climo_prob=0.01)
WINTER = dict(cape=0, helicity=250, wind_shear=60, significant_tornado=0, supercell_composite=0,
              srh_01km=180, lapse_rate=6.0, _climo_prob=0.001)


class _Forbidden:
    def __getattr__(self, name):
        raise AssertionError(f"network used: {name}")

    def __call__(self, *a, **k):
        raise AssertionError("network called")


@pytest.fixture
def ai(tmp_path, monkeypatch):
    monkeypatch.setenv("CALM_ESTIMATE_MODE", "ingredients")
    monkeypatch.setattr(TornadoAI, "_load_model", lambda self: False)
    scorer = TornadoAI(model_path=str(tmp_path / "none"))
    scorer.model = scorer.combined_model = scorer.weather_model = scorer.radar_model = _Forbidden()
    scorer._model_is_trained = True   # even a "trained" file is ignored by default
    return scorer


def storm():
    img = np.zeros((224, 224, 3), np.float32)
    img[60:160, 60:160, 0] = 0.7
    return img


def score(ai, radar, weather):
    out = ai.predict(radar, dict(weather))
    assert out["status"] == "success", out
    assert out["raw_output"]["method"] == "ingredients"
    return out["probability"]


def test_network_is_never_used(ai):
    assert ai.uses_network() is False
    score(ai, storm(), OUTBREAK)


def test_network_needs_both_the_setting_and_trained_weights(ai, monkeypatch):
    monkeypatch.setenv("CALM_ESTIMATE_MODE", "model")
    assert ai.uses_network() is True
    ai._model_is_trained = False
    assert ai.uses_network() is False


def test_scores_rank_environments_and_cross_the_publish_threshold(ai):
    outbreak, marginal, winter = (score(ai, storm(), w) for w in (OUTBREAK, MARGINAL, WINTER))
    assert outbreak >= 0.65
    assert max(marginal, winter) < 0.45


def test_no_storm_means_no_alert(ai):
    assert score(ai, np.zeros((224, 224, 3), np.float32), OUTBREAK) < 0.45


def test_same_input_gives_the_same_score(ai):
    assert len({score(ai, storm(), OUTBREAK) for _ in range(5)}) == 1


def test_missing_weather_scores_zero(ai):
    assert ai.predict(storm(), None)["probability"] == 0


def test_risk_rises_with_stp(ai):
    s = [score(ai, storm(), {**OUTBREAK, "significant_tornado": v}) for v in (1, 2, 3, 4)]
    assert s == sorted(s) and s[0] < s[-1]


@pytest.fixture
def radar_mode(ai, monkeypatch):
    monkeypatch.delenv("CALM_ESTIMATE_MODE")
    return ai


def test_default_uses_the_radar_ai_but_never_the_combined_network(radar_mode):
    radar_mode._tornet_onnx = object()
    assert radar_mode.uses_radar_ai() is True and radar_mode.uses_network() is False
    out = radar_mode.predict(storm(), dict(OUTBREAK))      # _Forbidden raises if touched
    assert out["status"] == "success" and out["raw_output"]["method"] == "radar"


def test_ingredients_mode_leaves_the_radar_ai_out(ai):
    ai._tornet_onnx = object()
    assert ai.uses_radar_ai() is False


def test_default_blend_matches_the_original_formula(radar_mode):
    # 20% of the old network's usual 0.55 + 80% of the STP formula (0.25 + 1.6/4*0.5)
    wx = {**OUTBREAK, "significant_tornado": 1.6, "supercell_composite": 0, "srh_01km": 0}
    assert radar_mode.predict(storm(), wx)["probability"] == pytest.approx(0.2 * 0.55 + 0.8 * 0.45, abs=1e-6)


def test_strong_radar_ai_signal_raises_the_score(radar_mode):
    low = radar_mode.predict(storm(), {**MARGINAL, "cape": 1600, "helicity": 210}, tornet_prob=0.1)
    high = radar_mode.predict(storm(), {**MARGINAL, "cape": 1600, "helicity": 210}, tornet_prob=0.8)
    assert high["probability"] > low["probability"]


def test_missing_weather_scores_zero_by_default(radar_mode):
    assert radar_mode.predict(storm(), None)["probability"] == 0


def test_empty_tornado_history_does_not_lower_scores(radar_mode, flask_app, monkeypatch):
    import app as m
    monkeypatch.setattr(m, "_CLIMO_CACHE", {})
    monkeypatch.setattr(m, "_refresh_climo_cache", lambda: None)
    unknown = m._get_climo_prob(35, -97, 5)
    full = radar_mode.predict(storm(), {**OUTBREAK, "_climo_prob": 0.5})["probability"]
    assert radar_mode.predict(storm(), {**OUTBREAK, "_climo_prob": unknown})["probability"] == full
    monkeypatch.setattr(m, "_CLIMO_CACHE", {(1, 1, 1): 1.0})
    monkeypatch.setattr(m, "_CLIMO_CACHE_TS", 9e12)
    assert m._get_climo_prob(35, -97, 5) == 0.0
