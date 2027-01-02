"""The storm card's SHR tile gets 0-6 km wind shear as a number."""
import json
from datetime import datetime, timezone

import pytest

import app as A
from blueprints import preview_bp as B


@pytest.mark.parametrize('pred,want', [
    ({'wind_shear': 54, 'shear': '54 knots'}, 54),
    ({'wind_shear': 0}, 0),
    ({'shear': '61 knots'}, 61),
    ({'wind_shear': None, 'shear': 'None knots'}, None),
    ({}, None),
])
def test_shear_is_a_number_or_missing(pred, want):
    assert B._shear_knots(pred) == want


def test_panel_feed_sends_shear(monkeypatch):
    now = datetime.now(timezone.utc).isoformat()
    payload = json.dumps({'cache_time': now, 'predictions': [dict(
        id='ml-shear', lat=35.0, lon=-95.0, location='Test', risk_level='high', formation_chance=75,
        probability=.75, cape=1350, helicity=216, srh_01km=167, stp=1.45, wind_shear=54,
        shear='54 knots', is_ml_prediction=True, timestamp=now)]})

    class Redis:
        def get(self, key):
            return payload if key == 'calm:predictions' else None

        def __getattr__(self, _):
            return lambda *a, **k: None
    monkeypatch.setattr(B, '_get_redis', lambda: Redis())
    monkeypatch.setattr(B, '_estimates_offline', lambda: False)
    j = A.app.test_client().get('/api/preview/data/predictions', base_url='https://localhost').get_json()
    assert [x['shear_06km'] for x in j['predictions']] == [54]
