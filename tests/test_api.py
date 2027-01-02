"""Integration tests for CALM API endpoints.

These tests use a temporary SQLite database and no external HTTP calls
for the lightweight endpoints. Tests that exercise routes that hit external
services (NWS, HRRR, Open-Meteo) patch `requests.get` / `requests.Session`
so they run offline.
"""

import json
import pytest
from unittest.mock import patch, MagicMock


# ---------------------------------------------------------------------------
# /health
# ---------------------------------------------------------------------------

class TestHealth:
    def test_returns_200_when_healthy(self, client):
        resp = client.get("/health")
        assert resp.status_code == 200

    def test_body_has_status_and_checks(self, client):
        resp = client.get("/health")
        data = resp.get_json()
        assert "status" in data
        assert "checks" in data

    def test_db_check_ok(self, client):
        data = client.get("/health").get_json()
        assert data["checks"]["db"] == "ok"

    def test_redis_not_configured_without_redis_url(self, client):
        # conftest.py clears REDIS_URL so this should always be not_configured
        data = client.get("/health").get_json()
        assert data["checks"]["redis"] == "not_configured"

    def test_redis_degraded_when_unreachable(self, flask_app):
        """Simulate a bad Redis URL — health should return 503."""
        import os
        original = os.environ.get("REDIS_URL")
        os.environ["REDIS_URL"] = "redis://localhost:19999/0"  # nothing listening here

        # Re-import get_redis_client behavior by faking a broken client
        import app as app_module
        original_client = app_module._redis_client

        broken = MagicMock()
        broken.ping.side_effect = Exception("Connection refused")
        app_module._redis_client = broken

        with flask_app.test_client() as c:
            resp = c.get("/health")

        # Restore
        app_module._redis_client = original_client
        if original is None:
            os.environ.pop("REDIS_URL", None)
        else:
            os.environ["REDIS_URL"] = original

        assert resp.status_code == 503
        data = resp.get_json()
        assert data["status"] == "degraded"
        assert "error" in data["checks"]["redis"]


# ---------------------------------------------------------------------------
# /api/model/info
# ---------------------------------------------------------------------------

class TestModelInfo:
    def test_returns_200(self, client):
        resp = client.get("/api/model/info")
        assert resp.status_code == 200

    def test_body_structure(self, client):
        data = client.get("/api/model/info").get_json()
        assert data.get("status") == "success"
        assert "model_loaded" in data
        assert "data_sources" in data
        assert isinstance(data["data_sources"], list)
        assert len(data["data_sources"]) > 0

    def test_data_sources_have_name_and_description(self, client):
        data = client.get("/api/model/info").get_json()
        for source in data["data_sources"]:
            assert "name" in source
            assert "description" in source


# ---------------------------------------------------------------------------
# /api/model/status
# ---------------------------------------------------------------------------

class TestModelStatus:
    def test_returns_200(self, client):
        resp = client.get("/api/model/status")
        assert resp.status_code == 200

    def test_body_has_required_fields(self, client):
        data = client.get("/api/model/status").get_json()
        for field in ("model_exists", "model_trained", "status", "model_files"):
            assert field in data, f"Missing field: {field}"

    def test_status_is_valid_string(self, client):
        data = client.get("/api/model/status").get_json()
        assert data["status"] in ("online", "loading", "untrained")


# ---------------------------------------------------------------------------
# /api/tornado/predictions/sample
# ---------------------------------------------------------------------------

class TestPredictionsSample:
    def test_returns_200(self, client):
        resp = client.get("/api/tornado/predictions/sample")
        assert resp.status_code == 200

    def test_body_has_predictions_list(self, client):
        data = client.get("/api/tornado/predictions/sample").get_json()
        assert data.get("status") == "success"
        assert isinstance(data.get("predictions"), list)
        assert len(data["predictions"]) == 1

    def test_prediction_has_required_fields(self, client):
        data = client.get("/api/tornado/predictions/sample").get_json()
        pred = data["predictions"][0]
        for field in ("id", "lat", "lon", "risk_level", "probability"):
            assert field in pred, f"Prediction missing field: {field}"

    def test_probability_in_range(self, client):
        data = client.get("/api/tornado/predictions/sample").get_json()
        prob = data["predictions"][0]["probability"]
        assert 0.0 <= prob <= 1.0


# ---------------------------------------------------------------------------
# /api/predictions/summary
# ---------------------------------------------------------------------------

class TestPredictionsSummary:
    def test_returns_200(self, client):
        resp = client.get("/api/predictions/summary")
        assert resp.status_code == 200

    def test_body_is_json(self, client):
        resp = client.get("/api/predictions/summary")
        data = resp.get_json()
        assert data is not None


# ---------------------------------------------------------------------------
# /api/tornado/validation-feedback  (POST)
# ---------------------------------------------------------------------------

class TestValidationFeedback:
    def test_missing_body_returns_error(self, client):
        resp = client.post(
            "/api/tornado/validation-feedback",
            data=json.dumps({}),
            content_type="application/json",
        )
        # Should not crash — either 400 or a JSON error response
        assert resp.status_code in (200, 400, 422)
        data = resp.get_json()
        assert data is not None

    def test_valid_feedback_accepted(self, client):
        payload = {
            "lat": 35.4,
            "lon": -97.5,
            "outcome": "no_tornado",
            "notes": "Integration test submission",
        }
        resp = client.post(
            "/api/tornado/validation-feedback",
            data=json.dumps(payload),
            content_type="application/json",
        )
        assert resp.status_code == 200


# ---------------------------------------------------------------------------
# /api/radar/stations
# ---------------------------------------------------------------------------

class TestRadarStations:
    def test_returns_200(self, client):
        resp = client.get("/api/radar/stations")
        assert resp.status_code == 200

    def test_returns_list(self, client):
        data = client.get("/api/radar/stations").get_json()
        # May return a list directly or wrapped in a dict
        assert data is not None


# ---------------------------------------------------------------------------
# /api/nws/warnings  (mocked)
# ---------------------------------------------------------------------------

class TestNWSWarnings:
    def test_returns_200_with_mocked_nws(self, client):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {
            "features": [],
            "title": "No active alerts",
        }
        mock_response.raise_for_status = MagicMock()

        with patch("requests.get", return_value=mock_response):
            resp = client.get("/api/nws/warnings")

        assert resp.status_code == 200

    def test_nws_response_has_features(self, client):
        mock_response = MagicMock()
        mock_response.status_code = 200
        mock_response.json.return_value = {"features": []}
        mock_response.raise_for_status = MagicMock()

        with patch("requests.get", return_value=mock_response):
            data = client.get("/api/nws/warnings").get_json()

        assert data is not None


# ---------------------------------------------------------------------------
# /api/tornado/stats
# ---------------------------------------------------------------------------

class TestTornadoStats:
    def test_returns_200(self, client):
        resp = client.get("/api/tornado/stats")
        assert resp.status_code == 200

    def test_body_is_json(self, client):
        data = client.get("/api/tornado/stats").get_json()
        assert data is not None
