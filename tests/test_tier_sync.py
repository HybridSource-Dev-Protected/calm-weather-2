"""The page, alerts and saved record must carry the same tier."""
import json
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import app as A
from blueprints import preview_bp as B


def storm(**kw):
    now = datetime.now(timezone.utc)
    p = dict(id='ml-sync', tornado_probability=0.60, formation_chance=60, risk_level='moderate',
             risk='moderate', score_method='storm_score', significant_tornado=1.8, stp=1.8, cape=800,
             helicity=400, supercell_composite=3, scp=3, srh_01km=200, shear='45 knots', wind_shear=45,
             lat=35.0, lon=-95.0, location='Test', name='Test', is_ml_prediction=True, nws_alert=False,
             timestamp=now.isoformat(), valid_until_utc=(now + timedelta(hours=2)).isoformat())
    p.update(kw)
    return p


@pytest.fixture
def saved(monkeypatch):
    monkeypatch.setattr(A, '_attach_probsevere', lambda p: None)

    def clear():
        with sqlite3.connect(A.DB_PATH) as c:
            c.execute("DELETE FROM predictions WHERE id LIKE 'ml-sync%'")
    clear()

    def run(p):
        assert A.log_prediction(p)
        with sqlite3.connect(A.DB_PATH) as c:
            return c.execute('SELECT risk_level FROM predictions WHERE id = ?', (p['id'],)).fetchone()[0]
    yield run
    clear()


CASES = [
    ('low CAPE, new score', {}, 'moderate'),
    ('low CAPE, original score', dict(score_method='radar'), 'low'),
    ('STP under 0.5', dict(significant_tornado=0.4, tornado_probability=0.51, cape=2600), 'low'),
    ('tornado warning floor', dict(significant_tornado=0.2, tornado_probability=0.46, tor_warning_floor=True), 'moderate'),
    ('measured rotation', dict(significant_tornado=0.2, vrot_override=True), 'moderate'),
    ('no SCP, quiet day', dict(significant_tornado=0.4, tornado_probability=0.62, supercell_composite=0), 'low'),
    ('SCP missing', dict(supercell_composite=None), 'moderate'),
    ('high', dict(significant_tornado=6, tornado_probability=0.76, risk_level='high', risk='high'), 'high'),
]


@pytest.mark.parametrize('name,kw,tier', CASES, ids=[c[0] for c in CASES])
def test_saved_and_served_tier_match(saved, name, kw, tier):
    p = storm(**kw)
    assert saved(p) == p['risk_level'] == p['risk'] == tier


def test_later_scan_of_a_saved_storm_is_lowered_too(saved):
    kw = dict(significant_tornado=0.4, tornado_probability=0.51, cape=2600)
    saved(storm(**kw))
    again = storm(**kw)
    assert saved(again) == again['risk_level'] == 'low'


def test_nws_rows_are_not_changed_on_the_page():
    p = storm(is_ml_prediction=False, significant_tornado=0, helicity=50)
    A._sync_ingredient_tier(p)
    assert p['risk_level'] == 'moderate' and A._ingredient_tier(p) == 'low'


def test_page_shows_what_was_saved(saved, monkeypatch):
    p = storm()
    tier = saved(p)

    class Redis:
        def get(self, k):
            return json.dumps({'predictions': [p]}) if k == 'calm:predictions' else None

        def __getattr__(self, _):
            return lambda *a, **k: None
    monkeypatch.setattr(B, '_get_redis', lambda: Redis())
    monkeypatch.setattr(B, '_estimates_offline', lambda: False)
    j = A.app.test_client().get('/api/preview/data/predictions', base_url='https://localhost').get_json()
    assert [x['sev'] for x in j['predictions']] == [B._risk_to_sev(tier)]
