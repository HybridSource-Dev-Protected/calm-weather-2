from __future__ import annotations

import os
import sqlite3
from datetime import datetime, timedelta, timezone
from pathlib import Path


def _insert_preview_prediction(pred_id: str, *, minutes_old: int, validated: bool = False):
    import app as app_module
    import blueprints.preview_bp as preview_module

    app_module.DB_PATH = os.environ["DB_PATH"]
    preview_module.DB_PATH = os.environ["DB_PATH"]
    app_module._db_initialized = False
    app_module.initialize_db()

    ts = (datetime.now(timezone.utc) - timedelta(minutes=minutes_old)).isoformat()
    conn = sqlite3.connect(os.environ["DB_PATH"])
    conn.execute(
        """
        INSERT OR REPLACE INTO predictions
            (id, timestamp, prediction_time, lat, lon, location, risk_level,
             formation_chance, probability, cape, helicity, stp,
             is_ml_prediction, nws_alert, validated, validation_outcome)
        VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
        """,
        (
            pred_id,
            ts,
            ts,
            39.0,
            -89.0,
            "Expired Test, IL",
            "moderate",
            55,
            0.55,
            1200,
            150,
            1.2,
            True,
            False,
            validated,
            "hit" if validated else "pending",
        ),
    )
    conn.commit()
    conn.close()


def test_radar_snapshot_falls_back_to_snapshot_file(client, monkeypatch, tmp_path):
    snap_dir = tmp_path / "radar_snapshots" / "2026-04-27"
    snap_dir.mkdir(parents=True)
    png = snap_dir / "ml-missing_srv.png"
    png.write_bytes(
        b"\x89PNG\r\n\x1a\n"
        b"\x00\x00\x00\rIHDR"
        b"\x00\x00\x00\x01\x00\x00\x00\x01"
        b"\x08\x02\x00\x00\x00\x90wS\xde"
        b"\x00\x00\x00\x00IEND\xaeB`\x82"
    )

    monkeypatch.setenv("RADAR_SNAPSHOT_DIR", str(tmp_path / "radar_snapshots"))

    resp = client.get("/api/preview/radar-snapshot/ml-missing/srv")

    assert resp.status_code == 200
    assert resp.mimetype == "image/png"


def test_radar_snapshot_missing_file_still_404s(client, monkeypatch, tmp_path):
    monkeypatch.setenv("RADAR_SNAPSHOT_DIR", str(tmp_path / "radar_snapshots"))

    resp = client.get("/api/preview/radar-snapshot/ml-absent/srv")

    assert resp.status_code == 404


def test_expired_pending_prediction_detail_falls_off(client):
    _insert_preview_prediction("ml-expired-pending", minutes_old=90, validated=False)

    resp = client.get("/api/preview/data/prediction/ml-expired-pending")

    assert resp.status_code == 410
    assert resp.get_json()["reason"] == "expired_archived"


def test_expired_pending_prediction_detail_allows_archive_override(client):
    _insert_preview_prediction("ml-expired-archive", minutes_old=90, validated=False)

    resp = client.get("/api/preview/data/prediction/ml-expired-archive?archive=1")

    assert resp.status_code == 200
    assert resp.get_json()["is_expired"] is True


def test_expired_validated_prediction_detail_stays_available(client):
    _insert_preview_prediction("ml-expired-validated", minutes_old=90, validated=True)

    resp = client.get("/api/preview/data/prediction/ml-expired-validated?archive=1")

    assert resp.status_code == 200
    data = resp.get_json()
    assert data["is_expired"] is True
    assert data["validation_outcome"] == "hit"
