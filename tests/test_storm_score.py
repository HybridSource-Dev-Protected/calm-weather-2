"""STP + TorNet storm score used by both scan paths."""
import math

import numpy as np
import pytest

from models.tornado_ai import TornadoAI as T


def pred(echo=True):
    return {'status': 'success', 'probability': 0.33, 'severity': 'LOW',
            'raw_output': {'method': 'radar', 'has_reflectivity': echo}}


@pytest.fixture
def ai(tmp_path, monkeypatch):
    monkeypatch.delenv('CALM_ESTIMATE_MODE', raising=False)
    monkeypatch.delenv('CALM_STORM_SCORE_DISABLED', raising=False)
    monkeypatch.setattr(T, '_load_model', lambda self: False)
    return T(model_path=str(tmp_path / 'none'))


@pytest.mark.parametrize('raw,expected', [(2.4, 0.45), (2.8, 0.50), (3.8, 0.70)])
def test_cutoffs(raw, expected):
    assert T.storm_score((math.exp(raw - 1.0) - 1) / 4, 0.5) == pytest.approx(expected)


def test_rises_with_each_input_and_never_reaches_extreme():
    s = [T.storm_score(v, 0.5) for v in (0, 0.5, 1, 2, 4, 8)]
    assert s == sorted(s) and len(set(s)) == len(s)
    assert T.storm_score(1, 0.8) > T.storm_score(1, 0.2)
    assert T.severity_for(T.storm_score(50, 1.0)) == 'HIGH'


def test_radar_ai_alone_cannot_flag_a_storm():
    assert T.storm_score(0, 1.0) < 0.45
    assert T.storm_score_reachable(0) is False and T.storm_score_reachable(0.5) is True


@pytest.mark.parametrize('stp,tn', [(None, 0.5), (1, None), (float('nan'), 0.5), (1, float('nan'))])
def test_missing_input_leaves_the_prediction_alone(ai, stp, tn):
    p = pred()
    assert ai.rescore(p, stp, tn) is None and p == pred()


def test_no_echo_failed_prediction_or_switch_off_leave_it_alone(ai, monkeypatch):
    p = pred(echo=False)
    assert ai.rescore(p, 5, 0.9) is None and p['probability'] == 0.33
    assert ai.rescore({'status': 'error', 'probability': 0.1}, 5, 0.9) is None
    monkeypatch.setenv('CALM_STORM_SCORE_DISABLED', 'true')
    assert ai.rescore(pred(), 5, 0.9) is None
    monkeypatch.delenv('CALM_STORM_SCORE_DISABLED')
    monkeypatch.setenv('CALM_ESTIMATE_MODE', 'ingredients')
    assert ai.rescore(pred(), 5, 0.9) is None


def test_rescore_updates_score_and_tier_together(ai):
    p = pred()
    assert ai.rescore(p, 3, 0.7) == p['probability'] >= 0.7
    assert p['severity'] == 'HIGH'


def test_predict_reports_whether_there_is_a_storm(ai):
    img = np.zeros((224, 224, 3), np.float32)
    assert ai.predict(img, {'cape': 1000})['raw_output']['has_reflectivity'] is False
    img[60:160, 60:160, 0] = 0.7
    assert ai.predict(img, {'cape': 1000})['raw_output']['has_reflectivity'] is True
