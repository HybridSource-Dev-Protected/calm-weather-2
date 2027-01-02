"""Regression tests for the production-hardening pass."""
from __future__ import annotations

import os
import re
import sqlite3
from pathlib import Path

import numpy as np
import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture
def app_module(flask_app):
    import app as m
    return m


def test_estimates_run_without_a_trained_model(app_module, monkeypatch):
    monkeypatch.setattr(app_module.tornado_ai, "_model_is_trained", False, raising=False)
    assert app_module.estimates_enabled() is True


def test_mock_model_never_publishes(app_module, monkeypatch):
    """The dev mock returns random 50-95% risks; it must never be served."""
    monkeypatch.setattr(app_module, "tornado_ai", app_module.MockTornadoAI())
    assert app_module.estimates_enabled() is False


def test_preview_payload_reports_offline(client, app_module, monkeypatch):
    monkeypatch.setattr(app_module, "estimates_enabled", lambda: False)
    assert client.get("/api/preview/data/predictions").get_json()["estimates_offline"] is True


def test_predict_ai_offline_returns_503(client, app_module, monkeypatch):
    monkeypatch.setattr(app_module, "estimates_enabled", lambda: False)
    resp = client.post("/api/predict/ai", json={"latitude": 35.0, "longitude": -97.0})
    assert resp.status_code == 503


@pytest.mark.parametrize("lat,lon", [("abc", 1), (95, 10), (10, 500), ("nan", 5)])
def test_predict_ai_rejects_bad_coordinates(client, app_module, monkeypatch, lat, lon):
    monkeypatch.setattr(app_module, "estimates_enabled", lambda: True)
    resp = client.post("/api/predict/ai", json={"latitude": lat, "longitude": lon})
    assert resp.status_code == 400


def test_predict_ai_does_not_write_predictions(client, app_module, monkeypatch):
    monkeypatch.setattr(app_module, "estimates_enabled", lambda: True)
    monkeypatch.setattr(app_module, "get_weather_data", lambda *a, **k: {})
    monkeypatch.setattr(app_module, "convert_weather_conditions_to_severity",
                        lambda *_: (None, None, {"cape": 3000, "helicity": 300}))
    monkeypatch.setattr(app_module, "_get_climo_prob", lambda *a: 0.01)
    monkeypatch.setattr(app_module.tornado_ai, "download_radar_image", lambda *a, **k: None)
    monkeypatch.setattr(app_module.tornado_ai, "predict",
                        lambda *a, **k: {"probability": 0.9, "severity": "extreme"})

    def count():
        with sqlite3.connect(os.environ["DB_PATH"]) as c:
            return c.execute("SELECT COUNT(*) FROM predictions").fetchone()[0]

    before = count()
    resp = client.post("/api/predict/ai", json={"latitude": 35.0, "longitude": -97.0})
    assert resp.status_code == 200, resp.get_json()
    assert count() == before


def test_radar_branch_loads_without_combined_model(app_module):
    ai = app_module.tornado_ai
    if ai.is_model_trained():
        pytest.skip("combined model present")
    assert ai._tornet_onnx is not None


def test_untrained_radar_score_uses_own_classifier(app_module, monkeypatch):
    """With no trained combined model the random fusion head must not be used."""
    ai = app_module.tornado_ai
    if ai._tornet_onnx is None:
        pytest.skip("ONNX radar branch not present")
    monkeypatch.setattr(ai, "_model_is_trained", False)
    monkeypatch.setattr(ai, "combined_model", None)   # would raise if touched
    monkeypatch.setattr(ai, "weather_model", None)
    prob = ai.predict_tornet(np.zeros((120, 120), np.float32), np.zeros((120, 120), np.float32),
                             weather_data={"cape": 1000})
    assert prob is not None and 0.0 <= prob <= 1.0


def test_rate_limit_key_ignores_spoofed_forwarded_for(flask_app):
    from blueprints import preview_bp as p
    with flask_app.test_request_context(headers={"X-Forwarded-For": "1.2.3.4", "X-Real-IP": "9.9.9.9"}):
        assert p._push_client_ip() == "9.9.9.9"


def test_security_headers_present(client):
    h = client.get("/health").headers
    assert h["X-Content-Type-Options"] == "nosniff"
    assert h["X-Frame-Options"] == "SAMEORIGIN"


def test_internal_validate_reports_failure(client, app_module, monkeypatch):
    def boom(**_):
        raise RuntimeError("db gone")
    monkeypatch.setattr(app_module, "validate_predictions", boom)
    body = client.post("/api/internal/validate").get_json()
    assert body["status"] == "error" and body["failed"] == 3


def test_worker_logs_failed_job_as_error(caplog):
    from utils import prediction_worker as w
    with caplog.at_level("INFO"):
        w._log_job("SPC-FETCH", {"status": "error", "failed": 1}, "x")
    assert any(r.levelname == "ERROR" and "FAILED" in r.message for r in caplog.records)


def test_nginx_blocks_all_internal_routes():
    conf = (ROOT / "nginx" / "nginx.conf").read_text(encoding="utf-8")
    block = re.search(r"location /api/internal/ \{(.*?)\}", conf, re.S).group(1)
    assert "deny all" in block and "allow" not in block
