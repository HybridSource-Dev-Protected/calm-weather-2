"""Tests for the display-only persistent-rotation check (2026-07-20).

check_persistent_rotation() implements the PRE-REGISTERED rule from the
07-20 preliminary backtest (>=3 consecutive scan-cycle samples >=0.008 s^-1)
and only annotates alerts — these tests pin the rule exactly so it cannot
drift before the confirmatory backtest, and pin the failure modes (missing
table, kill switch, far-away samples) to "no signal", never an exception.
"""
import sqlite3
from datetime import datetime, timedelta, timezone

import pytest

from utils.rotation_persistence import (
    THRESHOLD_S, MIN_RUN, check_persistent_rotation, max_consecutive_run,
)

NOW = datetime(2026, 7, 20, 22, 0, tzinfo=timezone.utc)


@pytest.fixture
def db(tmp_path):
    path = str(tmp_path / 'test.db')
    conn = sqlite3.connect(path)
    conn.execute('''CREATE TABLE azshear_observations (
        id INTEGER PRIMARY KEY AUTOINCREMENT, observed_utc TEXT,
        lat REAL, lon REAL, azshear_02km REAL, rt30_max REAL, rt60_max REAL,
        radius_km REAL, grid_valid_utc TEXT, vrot_kt REAL, area_name TEXT)''')
    conn.commit()
    conn.close()
    return path


def _insert(path, rows):
    conn = sqlite3.connect(path)
    conn.executemany(
        'INSERT INTO azshear_observations (observed_utc, lat, lon, azshear_02km) VALUES (?, ?, ?, ?)',
        [((NOW - timedelta(minutes=m)).isoformat(), la, lo, az) for m, la, lo, az in rows])
    conn.commit()
    conn.close()


class TestMaxConsecutiveRun:
    def test_basic_runs(self):
        assert max_consecutive_run([0.01, 0.01, 0.01], 0.008) == 3
        assert max_consecutive_run([0.01, 0.001, 0.01, 0.01], 0.008) == 2
        assert max_consecutive_run([], 0.008) == 0
        assert max_consecutive_run([None, 0.01], 0.008) == 1


class TestCheckPersistentRotation:
    def test_three_consecutive_scans_is_persistent(self, db, monkeypatch):
        monkeypatch.delenv('CALM_PERSISTENT_ROT_SIGNAL_DISABLED', raising=False)
        _insert(db, [(30, 35.0, -97.0, 0.010), (18, 35.05, -97.0, 0.009), (6, 35.1, -97.0, 0.012)])
        out = check_persistent_rotation(db, 35.0, -97.0, now=NOW)
        assert out is not None and out['persistent'] is True
        assert out['run'] == MIN_RUN
        assert out['max_az'] == pytest.approx(0.012)

    def test_broken_run_not_persistent(self, db, monkeypatch):
        monkeypatch.delenv('CALM_PERSISTENT_ROT_SIGNAL_DISABLED', raising=False)
        _insert(db, [(30, 35.0, -97.0, 0.010), (18, 35.0, -97.0, 0.002), (6, 35.0, -97.0, 0.012)])
        out = check_persistent_rotation(db, 35.0, -97.0, now=NOW)
        assert out is not None and out['persistent'] is False
        assert out['run'] == 1

    def test_same_scan_duplicates_cannot_fake_a_run(self, db, monkeypatch):
        # Three adjacent scan areas sampling the same storm within one 5-min
        # bucket must collapse to ONE sample, not a persistent "run" of 3.
        monkeypatch.delenv('CALM_PERSISTENT_ROT_SIGNAL_DISABLED', raising=False)
        _insert(db, [(3, 35.0, -97.0, 0.010), (2, 35.1, -97.1, 0.011), (1, 35.05, -97.05, 0.012)])
        out = check_persistent_rotation(db, 35.0, -97.0, now=NOW)
        assert out is not None and out['persistent'] is False

    def test_far_samples_ignored(self, db, monkeypatch):
        monkeypatch.delenv('CALM_PERSISTENT_ROT_SIGNAL_DISABLED', raising=False)
        _insert(db, [(30, 36.0, -99.0, 0.02), (18, 36.0, -99.0, 0.02), (6, 36.0, -99.0, 0.02)])
        assert check_persistent_rotation(db, 35.0, -97.0, now=NOW) is None  # ~200 km away

    def test_old_samples_ignored(self, db, monkeypatch):
        monkeypatch.delenv('CALM_PERSISTENT_ROT_SIGNAL_DISABLED', raising=False)
        _insert(db, [(120, 35.0, -97.0, 0.02), (100, 35.0, -97.0, 0.02), (90, 35.0, -97.0, 0.02)])
        assert check_persistent_rotation(db, 35.0, -97.0, now=NOW) is None  # outside 75-min window

    def test_kill_switch(self, db, monkeypatch):
        monkeypatch.setenv('CALM_PERSISTENT_ROT_SIGNAL_DISABLED', 'true')
        _insert(db, [(30, 35.0, -97.0, 0.010), (18, 35.0, -97.0, 0.010), (6, 35.0, -97.0, 0.010)])
        assert check_persistent_rotation(db, 35.0, -97.0, now=NOW) is None

    def test_missing_table_returns_none(self, tmp_path, monkeypatch):
        monkeypatch.delenv('CALM_PERSISTENT_ROT_SIGNAL_DISABLED', raising=False)
        empty = str(tmp_path / 'empty.db')
        sqlite3.connect(empty).close()
        assert check_persistent_rotation(empty, 35.0, -97.0, now=NOW) is None

    def test_preregistered_constants_unchanged(self):
        # Guard: these exact values are pre-registered for the confirmatory
        # backtest — changing them before it invalidates the test design.
        assert THRESHOLD_S == 0.008
        assert MIN_RUN == 3
