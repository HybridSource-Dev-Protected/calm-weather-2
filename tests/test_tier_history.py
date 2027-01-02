"""A storm that strengthens keeps its first-detection time and records each increase."""
import contextlib
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

import app as A
from blueprints import preview_bp as B
from utils import tier_history as H

NOW = datetime.now(timezone.utc)


def storm(tier, chance, **kw):
    p = dict(id='ml-hist', tornado_probability=chance / 100, formation_chance=chance, risk_level=tier,
             risk=tier, score_method='storm_score', significant_tornado=3.0, stp=3.0, cape=2500,
             helicity=400, supercell_composite=8, scp=8, srh_01km=200, shear='45 knots', wind_shear=45,
             lat=35.0, lon=-95.0, location='Test', name='Test', is_ml_prediction=True, nws_alert=False,
             timestamp=NOW.isoformat())
    p.update(kw)
    return p


@pytest.fixture
def db(monkeypatch):
    monkeypatch.setattr(A, '_attach_probsevere', lambda p: None)
    monkeypatch.setattr(A, '_night_demotion_for', lambda p: None)
    conn = sqlite3.connect(A.DB_PATH)
    conn.row_factory = sqlite3.Row

    def clear():
        for t, c in (('predictions', 'id'), ('prediction_tier_history', 'prediction_id'),
                     ('validation_results', 'prediction_id')):
            conn.execute(f"DELETE FROM {t} WHERE {c} LIKE 'ml-hist%'")
        conn.commit()
    clear()
    yield conn
    clear()
    conn.close()


def row(db):
    return db.execute("SELECT * FROM predictions WHERE id='ml-hist'").fetchone()


def test_each_increase_is_recorded_and_first_time_kept(db):
    A.log_prediction(storm('low', 47))
    first = row(db)['timestamp']
    A.log_prediction(storm('moderate', 60))
    A.log_prediction(storm('high', 75))
    r = row(db)
    assert (r['risk_level'], r['formation_chance'], r['probability']) == ('high', 75, 0.75)
    assert r['timestamp'] == first
    assert [(c[1], c[2], c[3], c[4]) for c in H.load(db)['ml-hist']] == [
        ('low', 'moderate', 47, 60), ('moderate', 'high', 60, 75)]


def test_same_or_weaker_scan_keeps_the_peak(db):
    A.log_prediction(storm('moderate', 60))
    A.log_prediction(storm('moderate', 65))
    A.log_prediction(storm('low', 46))
    assert row(db)['risk_level'] == 'moderate' and row(db)['formation_chance'] == 60
    assert 'ml-hist' not in H.load(db)


def test_measured_rotation_keeps_the_first_time_too(db):
    A.log_prediction(storm('low', 47))
    first = row(db)['timestamp']
    A.log_prediction(storm('extreme', 85, vrot_override=True))
    assert row(db)['risk_level'] == 'extreme' and row(db)['timestamp'] == first


def test_overnight_rule_holds_a_strengthening_storm_then_releases_it(db, monkeypatch):
    A.log_prediction(storm('low', 47))
    monkeypatch.setattr(A, '_night_demotion_for', lambda p: 'low')
    p = storm('moderate', 60)
    A.log_prediction(p)
    assert p['risk_level'] == row(db)['risk_level'] == 'low'
    monkeypatch.setattr(A, '_night_demotion_for', lambda p: None)
    p = storm('moderate', 60)
    A.log_prediction(p)
    assert p['risk_level'] == row(db)['risk_level'] == 'moderate'
    assert row(db)['pre_demotion_risk'] is None and len(H.load(db)['ml-hist']) == 1


def test_state_at():
    t = lambda m: (NOW + timedelta(minutes=m))
    ch = [(t(10).isoformat(), 'low', 'moderate', 47, 60), (t(20).isoformat(), 'moderate', 'high', 60, 75)]
    assert H.state_at(ch, t(5), 'high', 75) == ('low', 47)
    assert H.state_at(ch, t(15), 'high', 75) == ('moderate', 60)
    assert H.state_at(ch, t(25), 'high', 75) == ('high', 75)
    assert H.state_at(None, t(5), 'low', 47) == ('low', 47)


@pytest.mark.parametrize('sent_after_raise,tier', [(-10, 'low'), (10, 'moderate')])
def test_flagged_early_shows_the_tier_at_the_time_of_the_warning(db, sent_after_raise, tier):
    A.log_prediction(storm('low', 47))
    first = NOW - timedelta(minutes=60)
    raised = NOW - timedelta(minutes=30)
    db.execute("UPDATE predictions SET timestamp=? WHERE id='ml-hist'", (first.isoformat(),))
    H.record_increase(db, 'ml-hist', 'moderate', 60, raised.isoformat())
    db.commit()
    alert = {'id': 'x', 'centroid_lat': 35.0, 'centroid_lon': -95.0,
             'sent': (raised + timedelta(minutes=sent_after_raise)).isoformat()}
    B._attach_calm_flagged([alert])
    assert alert['calm_flagged']['tier'] == tier
    assert alert['calm_flagged']['minutes'] == 30 + sent_after_raise


def test_page_fallback_reads_a_recently_raised_storm(db, monkeypatch):
    A.log_prediction(storm('low', 47))
    db.execute("UPDATE predictions SET timestamp=? WHERE id='ml-hist'",
               ((NOW - timedelta(hours=5)).isoformat(),))
    H.record_increase(db, 'ml-hist', 'high', 75, datetime.now(timezone.utc).isoformat())
    db.commit()
    monkeypatch.setattr(B, '_get_redis', lambda: None)
    monkeypatch.setattr(B, '_estimates_offline', lambda: False)
    j = A.app.test_client().get('/api/preview/data/predictions', base_url='https://localhost').get_json()
    assert 'ml-hist' in [x['id'] for x in j['predictions']]


@pytest.mark.parametrize('raised,outcome', [(False, 'false_alarm'), (True, 'hit')])
def test_validation_also_counts_from_the_time_a_storm_was_raised(db, monkeypatch, raised, outcome):
    day = (datetime.now(timezone.utc) - timedelta(days=1)).replace(hour=2, minute=0, second=0, microsecond=0)
    A.log_prediction(storm('low' if raised else 'moderate', 47, timestamp=day.isoformat()))
    if raised:
        H.record_increase(db, 'ml-hist', 'moderate', 60, (day + timedelta(hours=9)).isoformat())
        db.commit()
    monkeypatch.setattr(A, 'get_nws_tornado_reports',
                        lambda d: [{'id': 1, 'lat': 35.0, 'lon': -95.0, 'time': '1130', 'ef_rating': 'EF1'}])
    A.validate_predictions(1)
    assert row(db)['validation_outcome'] == outcome


def test_stats_page_builds(db):
    assert A.app.test_client().get('/api/preview/data/stats?range=30d', base_url='https://localhost').status_code == 200
