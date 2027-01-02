"""New warnings must not wait on the quiet-day timers or a failed NWS check."""
import time
from datetime import datetime, timedelta, timezone

import pytest

import app


def _alert(event, minutes_left=30):
    ends = datetime.now(timezone.utc) + timedelta(minutes=minutes_left)
    return {'properties': {'event': event, 'id': event, 'expires': ends.isoformat()}}


class _Reply:
    def __init__(self, features):
        self._features = features

    def raise_for_status(self):
        pass

    def json(self):
        return {'features': self._features}


@pytest.fixture(autouse=True)
def nws(monkeypatch):
    monkeypatch.setattr(app, '_nws_state', {'data': None, 'at': 0.0, 'failed': False, 'warnings': 0})

    def answer(features=None):
        def get(*_a, **_k):
            if features is None:
                raise TimeoutError('read timed out')
            return _Reply(features)
        monkeypatch.setattr(app.requests, 'get', get)
    return answer


def test_severe_thunderstorm_warnings_use_the_short_scan_interval():
    assert app._model_scan_interval([], ['svr']) == 180
    assert app._model_scan_interval(['tor'], []) == 180
    assert app._model_scan_interval([], []) == app.ML_SCAN_INTERVAL_SECONDS


@pytest.mark.parametrize('event', app._WARNING_EVENTS)
def test_active_warnings_shorten_the_wait(nws, event):
    nws([_alert(event)])
    assert app._fetch_scan_alerts()[1] is True
    assert app._warmer_sleep_seconds() == 120


def test_quiet_weather_keeps_the_normal_wait(nws):
    nws([_alert('Flood Advisory')])
    app._fetch_scan_alerts()
    assert app._warmer_sleep_seconds() == app.PREDICTIONS_REFRESH_SECONDS


def test_timeout_keeps_unexpired_warnings_and_retries_soon(nws):
    nws([_alert('Tornado Warning'), _alert('Severe Thunderstorm Warning', minutes_left=-1)])
    app._fetch_scan_alerts()
    nws(None)
    data, fresh = app._fetch_scan_alerts()
    assert fresh is False
    assert [f['properties']['event'] for f in data['features']] == ['Tornado Warning']
    assert app._warmer_sleep_seconds() == 30


def test_timeout_does_not_reuse_an_old_answer(nws):
    nws([_alert('Tornado Warning', minutes_left=600)])
    app._fetch_scan_alerts()
    app._nws_state['at'] = time.time() - app.NWS_REUSE_SECONDS - 1
    nws(None)
    assert app._fetch_scan_alerts()[0] == {'features': []}
    assert app._warmer_sleep_seconds() == 30


def test_carry_count_follows_time_not_scan_count():
    first, second, third = {}, {}, {}
    app._count_carry(first, {}, 1000)
    assert first == {'carry_count': 1, 'carry_counted_at': 1000}
    second.update(first)
    app._count_carry(second, first, 1120)
    assert second['carry_count'] == 1
    third.update(second)
    app._count_carry(third, second, 1300)
    assert third['carry_count'] == 2
