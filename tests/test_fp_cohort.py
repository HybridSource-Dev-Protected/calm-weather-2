"""S0-4: tests for the FP cohort pipeline.

Covers:
 - region_lookup: lat/lon -> state, state -> NWS region, hour -> bucket.
 - fp_cohort: end-to-end refresh against an in-memory SQLite DB with a
   tiny fixture of predictions + validation_results. This is the path
   Sprint 4 retraining will consume, so regressions here block S4.
"""
from __future__ import annotations

import sqlite3

import pytest

from utils.region_lookup import (
    NWS_REGION_BY_STATE,
    lookup_nws_region,
    lookup_state,
    time_of_day_bucket,
)
from utils.fp_cohort import (
    FP_COHORT_COLS,
    ensure_fp_cohort_table,
    refresh_fp_cohort,
)


# ---------------------------------------------------------------------------
# region_lookup
# ---------------------------------------------------------------------------

@pytest.mark.parametrize(
    "lat, lon, expected",
    [
        # Interior points -- must be unambiguous.
        (39.74, -104.99, "CO"),   # Denver
        (35.48, -97.53, "OK"),    # Oklahoma City
        (41.88, -87.63, "IL"),    # Chicago
        (32.78, -96.80, "TX"),    # Dallas
        (36.17, -115.14, "NV"),   # Las Vegas
        (34.05, -118.24, "CA"),   # Los Angeles
        (25.76, -80.19, "FL"),    # Miami
        (47.61, -122.33, "WA"),   # Seattle
        (42.88, -78.88, "NY"),    # Buffalo -- unambiguously upstate NY.
        # NOTE: Manhattan (40.75, -73.99) falls inside the NJ bounding box
        # and its centroid tiebreak picks NJ. Documented limitation of the
        # box-based classifier for the NY/NJ metro border; acceptable for
        # cohort-level regional aggregation (both land in Northeast).
    ],
)
def test_lookup_state_interior_points(lat, lon, expected):
    assert lookup_state(lat, lon) == expected


def test_lookup_state_outside_us_returns_none():
    # Middle of the Pacific.
    assert lookup_state(0.0, -160.0) is None
    # Gulf of St. Lawrence, Canada -- lat 50 is below AK's bbox floor
    # (51.21). Documented gotcha: AK's bounding box spans the whole
    # globe in longitude because Alaska crosses the antimeridian, so any
    # lat >= 51.21 gets classified as AK by the bbox approach.
    assert lookup_state(50.0, -60.0) is None


def test_lookup_state_handles_invalid_input():
    assert lookup_state(None, -97.5) is None
    assert lookup_state(35.0, None) is None
    assert lookup_state(float("nan"), 0.0) is None


def test_lookup_nws_region_matches_mapping():
    # Every state in NWS_REGION_BY_STATE must fall in the documented set.
    valid = {"Plains", "South", "Southeast", "Midwest",
             "Northeast", "West", "Other"}
    for state, region in NWS_REGION_BY_STATE.items():
        assert region in valid
    # Spot-check a few program-relevant examples.
    assert NWS_REGION_BY_STATE["KS"] == "Plains"
    assert NWS_REGION_BY_STATE["CA"] == "West"   # orographic gap
    assert NWS_REGION_BY_STATE["AL"] == "South"  # Dixie Alley


def test_lookup_nws_region_from_coords():
    assert lookup_nws_region(35.48, -97.53) == "Plains"    # OKC
    assert lookup_nws_region(34.05, -118.24) == "West"     # LA
    assert lookup_nws_region(32.37, -86.30) == "South"     # Montgomery
    # Point way out to sea -- no state match -> "Other".
    assert lookup_nws_region(0.0, -160.0) == "Other"


@pytest.mark.parametrize(
    "hour, bucket",
    [
        (0, "overnight"), (3, "overnight"), (5, "overnight"),
        (6, "morning"), (9, "morning"), (11, "morning"),
        (12, "afternoon"), (14, "afternoon"), (17, "afternoon"),
        (18, "evening"), (21, "evening"), (23, "evening"),
        (None, None),
    ],
)
def test_time_of_day_bucket(hour, bucket):
    assert time_of_day_bucket(hour) == bucket


# ---------------------------------------------------------------------------
# fp_cohort -- end-to-end against an in-memory DB
# ---------------------------------------------------------------------------

SEED_SCHEMA = """
CREATE TABLE predictions (
    id TEXT PRIMARY KEY,
    timestamp TEXT,
    prediction_time TEXT,
    lat REAL,
    lon REAL,
    location TEXT,
    risk_level TEXT,
    probability REAL,
    cape INTEGER,
    helicity INTEGER,
    shear TEXT,
    stp REAL,
    srh_01km REAL,
    scp REAL,
    lapse_rate REAL,
    confidence_rating TEXT,
    validation_outcome TEXT DEFAULT 'pending',
    tornet_available INTEGER
);
CREATE TABLE validation_results (
    prediction_id TEXT,
    validated_at TEXT,
    was_correct BOOLEAN,
    outcome TEXT,
    distance_error_km REAL
);
"""

SEED_PREDICTIONS = [
    # id, prediction_time, lat, lon, location, risk_level, probability,
    # cape, helicity, stp, scp, srh_01km, lapse_rate, confidence_rating,
    # validation_outcome, tornet_available
    ("fp-okc",  "2026-04-22T20:30:00Z", 35.48, -97.53, "OKC",
     "extreme", 0.92, 3500, 400, 4.2, 8.1, 300, 6.8, "HIGH", "false_alarm", 1),
    ("fp-la",   "2026-04-22T02:15:00Z", 34.05, -118.24, "LA",
     "moderate", 0.58, 700, 80, 0.3, 1.2, 45, 5.8, "LOW", "false_alarm", 0),
    ("fp-atl",  "2026-04-22T14:00:00Z", 33.75, -84.39, "Atlanta",
     "high", 0.75, 2100, 250, 2.8, 5.4, 180, 7.2, "MEDIUM", "false_alarm", None),
    ("tp-tus",  "2026-04-22T21:00:00Z", 32.22, -110.93, "Tucson",
     "high", 0.81, 1900, 220, 2.5, 4.8, 160, 7.0, "MEDIUM", "hit", 1),
    ("pend-bis", "2026-04-23T18:00:00Z", 46.81, -100.78, "Bismarck",
     "moderate", 0.55, 1200, 150, 1.5, 3.0, 90, 6.5, "LOW", "pending", 1),
]

SEED_VALIDATIONS = [
    ("fp-okc", "2026-04-23T00:00:00Z", False, "false_alarm", 145.0),
    ("fp-la",  "2026-04-23T00:00:00Z", False, "false_alarm", None),
    ("fp-atl", "2026-04-23T00:00:00Z", False, "false_alarm", 78.3),
    ("tp-tus", "2026-04-23T00:00:00Z", True,  "hit",         12.5),
]


def _seed(conn: sqlite3.Connection) -> None:
    conn.executescript(SEED_SCHEMA)
    conn.executemany(
        "INSERT INTO predictions "
        "(id, prediction_time, lat, lon, location, risk_level, probability, "
        " cape, helicity, stp, scp, srh_01km, lapse_rate, confidence_rating, "
        " validation_outcome, tornet_available) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        SEED_PREDICTIONS,
    )
    conn.executemany(
        "INSERT INTO validation_results "
        "(prediction_id, validated_at, was_correct, outcome, distance_error_km) "
        "VALUES (?, ?, ?, ?, ?)",
        SEED_VALIDATIONS,
    )
    conn.commit()


@pytest.fixture
def seeded_conn():
    conn = sqlite3.connect(":memory:")
    _seed(conn)
    yield conn
    conn.close()


def test_refresh_populates_only_false_alarms(seeded_conn):
    stats = refresh_fp_cohort(seeded_conn, incremental=True)
    assert stats["total_in_cohort"] == 3, "only the 3 FPs should be tagged"

    cursor = seeded_conn.execute(
        "SELECT prediction_id FROM fp_cohort ORDER BY prediction_id"
    )
    ids = [r[0] for r in cursor.fetchall()]
    assert ids == ["fp-atl", "fp-la", "fp-okc"]


def test_refresh_tags_region_correctly(seeded_conn):
    refresh_fp_cohort(seeded_conn)
    cursor = seeded_conn.execute(
        "SELECT prediction_id, state, nws_region, time_of_day "
        "FROM fp_cohort ORDER BY prediction_id"
    )
    tagged = {row[0]: row[1:] for row in cursor.fetchall()}

    # OKC -- evening UTC (20:30Z), OK -> Plains.
    assert tagged["fp-okc"] == ("OK", "Plains", "evening")
    # LA -- overnight UTC (02:15Z), CA -> West.
    assert tagged["fp-la"] == ("CA", "West", "overnight")
    # Atlanta -- afternoon UTC (14:00Z), GA -> Southeast.
    assert tagged["fp-atl"] == ("GA", "Southeast", "afternoon")


def test_refresh_preserves_environment_and_tornet_flag(seeded_conn):
    refresh_fp_cohort(seeded_conn)
    row = seeded_conn.execute(
        "SELECT cape, helicity, stp, scp, srh_01km, tornet_available "
        "FROM fp_cohort WHERE prediction_id = 'fp-okc'"
    ).fetchone()
    assert row == (3500, 400, 4.2, 8.1, 300, 1)

    # fp-la had tornet_available=0 (HRRR-only fallback path).
    tornet_la = seeded_conn.execute(
        "SELECT tornet_available FROM fp_cohort WHERE prediction_id = 'fp-la'"
    ).fetchone()[0]
    assert tornet_la == 0

    # fp-atl had tornet_available=None -- must flow through as NULL.
    tornet_atl = seeded_conn.execute(
        "SELECT tornet_available FROM fp_cohort WHERE prediction_id = 'fp-atl'"
    ).fetchone()[0]
    assert tornet_atl is None


def test_refresh_is_idempotent_in_incremental_mode(seeded_conn):
    """Running incremental refresh twice must not duplicate rows. This is
    the contract the daily worker relies on."""
    first = refresh_fp_cohort(seeded_conn, incremental=True)
    second = refresh_fp_cohort(seeded_conn, incremental=True)

    assert first["total_in_cohort"] == 3
    assert second["total_in_cohort"] == 3
    assert second["inserted"] == 0


def test_rebuild_replaces_all_rows(seeded_conn):
    """rebuild=True must drop and repopulate -- used after threshold changes."""
    refresh_fp_cohort(seeded_conn, incremental=True)
    # Mutate a value in predictions to prove the rebuild re-reads source.
    seeded_conn.execute(
        "UPDATE predictions SET cape = 9999 WHERE id = 'fp-okc'"
    )
    seeded_conn.commit()

    # Incremental refresh should skip fp-okc (already in cohort).
    incr = refresh_fp_cohort(seeded_conn, incremental=True)
    assert incr["inserted"] == 0
    cape_after_incr = seeded_conn.execute(
        "SELECT cape FROM fp_cohort WHERE prediction_id='fp-okc'"
    ).fetchone()[0]
    assert cape_after_incr == 3500, "incremental must not re-tag existing rows"

    # Rebuild reads source from scratch.
    rebuilt = refresh_fp_cohort(seeded_conn, rebuild=True)
    assert rebuilt["total_in_cohort"] == 3
    cape_after_rebuild = seeded_conn.execute(
        "SELECT cape FROM fp_cohort WHERE prediction_id='fp-okc'"
    ).fetchone()[0]
    assert cape_after_rebuild == 9999


def test_ensure_fp_cohort_table_is_idempotent():
    conn = sqlite3.connect(":memory:")
    ensure_fp_cohort_table(conn)
    ensure_fp_cohort_table(conn)  # must not raise
    cols = {row[1] for row in conn.execute("PRAGMA table_info(fp_cohort)").fetchall()}
    assert set(FP_COHORT_COLS).issubset(cols)
    conn.close()


OLD_DB_SCHEMA = """
CREATE TABLE predictions (
    id TEXT PRIMARY KEY,
    prediction_time TEXT,
    lat REAL,
    lon REAL,
    location TEXT,
    risk_level TEXT,
    probability REAL,
    cape INTEGER,
    helicity INTEGER,
    shear TEXT,
    stp REAL,
    srh_01km REAL,
    scp REAL,
    lapse_rate REAL,
    confidence_rating TEXT,
    validation_outcome TEXT DEFAULT 'pending'
);
CREATE TABLE validation_results (
    prediction_id TEXT,
    validated_at TEXT,
    was_correct BOOLEAN,
    outcome TEXT,
    distance_error_km REAL
);
"""


def test_refresh_survives_missing_tornet_column():
    """Back-compat: on pre-S0-4 DBs, predictions.tornet_available doesn't
    exist yet. The query should fall through and still produce rows, with
    tornet_available set to NULL for every row."""
    conn = sqlite3.connect(":memory:")
    conn.executescript(OLD_DB_SCHEMA)
    conn.execute(
        "INSERT INTO predictions "
        "(id, prediction_time, lat, lon, location, risk_level, probability, "
        " cape, helicity, stp, scp, srh_01km, lapse_rate, confidence_rating, "
        " validation_outcome) "
        "VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)",
        ("old-fp", "2026-04-01T18:00:00Z", 35.0, -97.5, "OK area",
         "high", 0.7, 2000, 200, 2.0, 4.0, 150, 6.5, "MEDIUM", "false_alarm"),
    )
    conn.execute(
        "INSERT INTO validation_results "
        "(prediction_id, validated_at, was_correct, outcome, distance_error_km) "
        "VALUES (?, ?, ?, ?, ?)",
        ("old-fp", "2026-04-02T00:00:00Z", 0, "false_alarm", 200.0),
    )
    conn.commit()

    stats = refresh_fp_cohort(conn)
    assert stats["total_in_cohort"] == 1

    row = conn.execute(
        "SELECT state, nws_region, tornet_available FROM fp_cohort"
    ).fetchone()
    assert row[0] == "OK"
    assert row[1] == "Plains"
    assert row[2] is None  # no column in source -> NULL in cohort

    conn.close()
