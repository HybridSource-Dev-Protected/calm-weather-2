"""FP cohort pipeline (S0-4).

Materializes a tagged, queryable table of validated false-positive predictions
with environmental context (CAPE, SRH, STP, SCP, lapse rate, 0-1 km SRH),
region (state + NWS climatological region), time-of-day, risk tier, and a
TorNet-available flag.

Design notes — see docs/FP-COHORT-SCHEMA.md for the full schema reference.
Data flow:

    predictions  ────┐
                      ├─► fp_cohort
    validation_results ┘

A full refresh runs under a second on typical DB sizes (≤10k FPs). The daily
worker calls ``refresh_fp_cohort(incremental=True)`` which only tags
predictions not already in the table. Pass ``rebuild=True`` to drop and
repopulate (e.g. after changing the state-lookup tables).
"""
from __future__ import annotations

import logging
import sqlite3
from datetime import datetime, timezone
from typing import Any, Optional

from utils.region_lookup import (
    NWS_REGION_BY_STATE,
    lookup_nws_region,
    lookup_state,
    time_of_day_bucket,
)

logger = logging.getLogger(__name__)


FP_COHORT_DDL = """
CREATE TABLE IF NOT EXISTS fp_cohort (
    prediction_id       TEXT PRIMARY KEY,
    prediction_time     TEXT,
    validated_at        TEXT,
    lat                 REAL,
    lon                 REAL,
    state               TEXT,
    nws_region          TEXT,
    location_label      TEXT,
    hour_utc            INTEGER,
    time_of_day         TEXT,
    risk_tier           TEXT,
    probability         REAL,
    confidence_rating   TEXT,
    cape                INTEGER,
    helicity            INTEGER,
    srh_01km            REAL,
    shear_text          TEXT,
    stp                 REAL,
    scp                 REAL,
    lapse_rate          REAL,
    tornet_available    INTEGER,
    distance_error_km   REAL,
    validation_outcome  TEXT,
    cohort_built_at     TEXT,
    FOREIGN KEY (prediction_id) REFERENCES predictions (id)
)
"""

FP_COHORT_INDEXES = [
    "CREATE INDEX IF NOT EXISTS idx_fp_cohort_state ON fp_cohort(state)",
    "CREATE INDEX IF NOT EXISTS idx_fp_cohort_nws_region ON fp_cohort(nws_region)",
    "CREATE INDEX IF NOT EXISTS idx_fp_cohort_tier ON fp_cohort(risk_tier)",
    "CREATE INDEX IF NOT EXISTS idx_fp_cohort_prediction_time ON fp_cohort(prediction_time)",
    "CREATE INDEX IF NOT EXISTS idx_fp_cohort_tornet ON fp_cohort(tornet_available)",
]

# Column order must match the INSERT statement below. Keep in one place so
# the schema doc, the migration, and the insert can't drift.
FP_COHORT_COLS = (
    "prediction_id", "prediction_time", "validated_at", "lat", "lon",
    "state", "nws_region", "location_label", "hour_utc", "time_of_day",
    "risk_tier", "probability", "confidence_rating",
    "cape", "helicity", "srh_01km", "shear_text", "stp", "scp", "lapse_rate",
    "tornet_available", "distance_error_km", "validation_outcome",
    "cohort_built_at",
)


def ensure_fp_cohort_table(conn: sqlite3.Connection) -> None:
    """Create the fp_cohort table and its indexes if they don't exist.

    Safe to call repeatedly — used both by initialize_db() and as a
    defensive guard at the top of refresh_fp_cohort().
    """
    cursor = conn.cursor()
    cursor.execute(FP_COHORT_DDL)
    for stmt in FP_COHORT_INDEXES:
        cursor.execute(stmt)
    conn.commit()


def _parse_hour_utc(prediction_time: Optional[str]) -> Optional[int]:
    """Extract the hour-of-day (UTC) from an ISO 8601 prediction_time.

    Stored values vary — some have 'Z', some '+00:00', some are naive. Parse
    defensively; return None on failure so NULL propagates into the cohort
    instead of a garbage bucket.
    """
    if not prediction_time:
        return None
    s = str(prediction_time).strip().replace("Z", "+00:00")
    try:
        dt = datetime.fromisoformat(s)
    except Exception:
        # Fall back to just yanking the hour from a YYYY-MM-DDTHH:... prefix.
        try:
            return int(s[11:13])
        except Exception:
            return None
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).hour


def _fetch_candidate_fps(
    conn: sqlite3.Connection,
    *,
    only_missing: bool,
) -> list[dict[str, Any]]:
    """Pull the rows that should be tagged into fp_cohort.

    ``only_missing=True`` skips prediction_ids already present in fp_cohort
    (the incremental path). ``only_missing=False`` returns every FP in the
    DB regardless of cohort membership — used when rebuild=True.
    """
    cursor = conn.cursor()
    cursor.row_factory = sqlite3.Row

    base_sql = """
        SELECT
            p.id                AS prediction_id,
            p.prediction_time   AS prediction_time,
            vr.validated_at     AS validated_at,
            p.lat               AS lat,
            p.lon               AS lon,
            p.location          AS location_label,
            p.risk_level        AS risk_tier,
            p.probability       AS probability,
            p.confidence_rating AS confidence_rating,
            p.cape              AS cape,
            p.helicity          AS helicity,
            p.srh_01km          AS srh_01km,
            p.shear             AS shear_text,
            p.stp               AS stp,
            p.scp               AS scp,
            p.lapse_rate        AS lapse_rate,
            p.tornet_available  AS tornet_available,
            vr.distance_error_km AS distance_error_km,
            p.validation_outcome AS validation_outcome
        FROM predictions p
        LEFT JOIN validation_results vr ON vr.prediction_id = p.id
        WHERE p.validation_outcome = 'false_alarm'
    """
    if only_missing:
        base_sql += " AND p.id NOT IN (SELECT prediction_id FROM fp_cohort)"

    try:
        cursor.execute(base_sql)
    except sqlite3.OperationalError as e:
        # p.tornet_available may not exist on pre-S0-4 DBs that haven't run
        # the migration yet. Retry with a NULL placeholder.
        if "tornet_available" in str(e):
            logger.info("fp_cohort: tornet_available column absent, using NULL placeholder")
            cursor.execute(base_sql.replace("p.tornet_available", "NULL"))
        else:
            raise
    return [dict(r) for r in cursor.fetchall()]


def _tag_row(raw: dict[str, Any], built_at: str) -> tuple:
    """Apply derived columns (state, nws_region, hour, time_of_day) to a raw
    FP row and return a tuple matching FP_COHORT_COLS order.
    """
    lat = raw.get("lat")
    lon = raw.get("lon")
    state = lookup_state(lat, lon) if lat is not None and lon is not None else None
    nws_region = (
        NWS_REGION_BY_STATE.get(state, "Other") if state else
        lookup_nws_region(lat, lon) if lat is not None and lon is not None else "Other"
    )
    hour_utc = _parse_hour_utc(raw.get("prediction_time"))

    return (
        raw.get("prediction_id"),
        raw.get("prediction_time"),
        raw.get("validated_at"),
        lat,
        lon,
        state,
        nws_region,
        raw.get("location_label"),
        hour_utc,
        time_of_day_bucket(hour_utc),
        raw.get("risk_tier"),
        raw.get("probability"),
        raw.get("confidence_rating"),
        raw.get("cape"),
        raw.get("helicity"),
        raw.get("srh_01km"),
        raw.get("shear_text"),
        raw.get("stp"),
        raw.get("scp"),
        raw.get("lapse_rate"),
        raw.get("tornet_available"),
        raw.get("distance_error_km"),
        raw.get("validation_outcome"),
        built_at,
    )


def refresh_fp_cohort(
    conn: sqlite3.Connection,
    *,
    incremental: bool = True,
    rebuild: bool = False,
) -> dict[str, int]:
    """Populate the fp_cohort table from predictions + validation_results.

    Args:
        conn: an open sqlite3 connection.
        incremental: when True (default), only tag prediction_ids not already
            in fp_cohort. When False, re-tag every matching FP.
        rebuild: when True, drop the table first and rebuild from scratch.
            Overrides ``incremental`` (rebuild implies a full repopulation).

    Returns:
        dict with keys ``inserted``, ``skipped``, ``total_in_cohort``.
    """
    ensure_fp_cohort_table(conn)

    if rebuild:
        logger.warning("fp_cohort refresh: rebuild=True — dropping table")
        conn.execute("DROP TABLE IF EXISTS fp_cohort")
        conn.commit()
        ensure_fp_cohort_table(conn)
        incremental = False

    built_at = datetime.now(timezone.utc).isoformat(timespec="seconds")
    candidates = _fetch_candidate_fps(conn, only_missing=incremental)

    inserted = 0
    skipped = 0
    rows_to_insert: list[tuple] = []
    for raw in candidates:
        if raw.get("prediction_id") is None:
            skipped += 1
            continue
        rows_to_insert.append(_tag_row(raw, built_at))

    if rows_to_insert:
        placeholders = ", ".join("?" * len(FP_COHORT_COLS))
        cols_clause = ", ".join(FP_COHORT_COLS)
        cursor = conn.cursor()
        cursor.executemany(
            f"INSERT OR REPLACE INTO fp_cohort ({cols_clause}) VALUES ({placeholders})",
            rows_to_insert,
        )
        conn.commit()
        inserted = cursor.rowcount if cursor.rowcount >= 0 else len(rows_to_insert)

    # Total — cheap, and useful for the refresh endpoint response body.
    total = conn.execute("SELECT COUNT(*) FROM fp_cohort").fetchone()[0]

    logger.info(
        "fp_cohort refresh complete: inserted=%d skipped=%d total_in_cohort=%d incremental=%s rebuild=%s",
        inserted, skipped, total, incremental, rebuild,
    )

    return {
        "inserted": int(inserted),
        "skipped": int(skipped),
        "total_in_cohort": int(total),
    }
