"""Auth and input-validation tests for the model training endpoints.

Covers the 2026-06-12 audit findings: /api/model/retrain-from-validation must
require admin auth, /api/model/train must be disabled when MODEL_TRAIN_TOKEN
is unset, data_path must be confined to allowlisted directories, and
retrain_model_with_validation_data must honor CALM_RETRAIN_DISABLED.
"""

import os
from unittest.mock import patch


# ---------------------------------------------------------------------------
# POST /api/model/retrain-from-validation
# ---------------------------------------------------------------------------

class TestRetrainFromValidationAuth:
    def test_blocked_with_503_when_admin_token_unset(self, client, monkeypatch):
        monkeypatch.delenv("ADMIN_TOKEN", raising=False)
        resp = client.post("/api/model/retrain-from-validation")
        assert resp.status_code == 503

    def test_missing_token_rejected(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_TOKEN", "right-token")
        resp = client.post("/api/model/retrain-from-validation")
        assert resp.status_code == 403

    def test_wrong_token_rejected(self, client, monkeypatch):
        monkeypatch.setenv("ADMIN_TOKEN", "right-token")
        resp = client.post(
            "/api/model/retrain-from-validation",
            headers={"X-Admin-Token": "wrong-token"},
        )
        assert resp.status_code == 403

    def test_kill_switch_blocks_retrain_even_with_valid_token(self, client, monkeypatch):
        """With CALM_RETRAIN_DISABLED set, an authorized request must not retrain."""
        monkeypatch.setenv("ADMIN_TOKEN", "right-token")
        monkeypatch.setenv("CALM_RETRAIN_DISABLED", "true")
        resp = client.post(
            "/api/model/retrain-from-validation",
            headers={"X-Admin-Token": "right-token"},
        )
        assert resp.status_code == 400
        assert resp.get_json()["status"] == "error"


class TestRetrainKillSwitch:
    def test_retrain_function_respects_disable_flag(self, flask_app, monkeypatch):
        import app as app_module

        monkeypatch.setenv("CALM_RETRAIN_DISABLED", "true")
        assert app_module.retrain_model_with_validation_data() is False


# ---------------------------------------------------------------------------
# POST /api/model/train
# ---------------------------------------------------------------------------

class TestModelTrainAuth:
    def test_disabled_with_503_when_token_unset(self, client, monkeypatch):
        monkeypatch.delenv("MODEL_TRAIN_TOKEN", raising=False)
        resp = client.post("/api/model/train", json={"data_path": "data"})
        assert resp.status_code == 503

    def test_missing_token_rejected(self, client, monkeypatch):
        monkeypatch.setenv("MODEL_TRAIN_TOKEN", "secret")
        resp = client.post("/api/model/train", json={"data_path": "data"})
        assert resp.status_code == 403

    def test_wrong_token_rejected(self, client, monkeypatch):
        monkeypatch.setenv("MODEL_TRAIN_TOKEN", "secret")
        resp = client.post(
            "/api/model/train",
            json={"train_token": "nope", "data_path": "data"},
        )
        assert resp.status_code == 403


class TestModelTrainDataPath:
    def test_relative_traversal_rejected(self, client, monkeypatch):
        monkeypatch.setenv("MODEL_TRAIN_TOKEN", "secret")
        monkeypatch.delenv("TORNET_ROOT", raising=False)
        resp = client.post(
            "/api/model/train",
            json={"train_token": "secret", "data_path": "../../etc"},
        )
        assert resp.status_code == 400
        assert "data_path" in resp.get_json()["error"]

    def test_absolute_path_outside_repo_rejected(self, client, monkeypatch):
        monkeypatch.setenv("MODEL_TRAIN_TOKEN", "secret")
        monkeypatch.delenv("TORNET_ROOT", raising=False)
        resp = client.post(
            "/api/model/train",
            json={"train_token": "secret", "data_path": "/etc/passwd"},
        )
        assert resp.status_code == 400

    def test_traversal_out_of_data_dir_rejected(self, client, monkeypatch):
        monkeypatch.setenv("MODEL_TRAIN_TOKEN", "secret")
        monkeypatch.delenv("TORNET_ROOT", raising=False)
        resp = client.post(
            "/api/model/train",
            json={"train_token": "secret", "data_path": "data/../app.py"},
        )
        assert resp.status_code == 400

    def test_path_under_data_dir_passes_allowlist(self, client, monkeypatch):
        """A path inside data/ must clear validation (training itself is mocked)."""
        import app as app_module

        monkeypatch.setenv("MODEL_TRAIN_TOKEN", "secret")
        data_dir = os.path.join(
            os.path.dirname(os.path.abspath(app_module.__file__)), "data"
        )
        with patch.object(
            app_module.tornado_ai,
            "generate_training_data",
            return_value={"status": "error", "message": "sentinel"},
        ):
            resp = client.post(
                "/api/model/train",
                json={"train_token": "secret", "data_path": data_dir},
            )
        assert resp.status_code == 400
        assert resp.get_json()["error"] == "sentinel"
