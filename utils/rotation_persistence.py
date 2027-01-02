"""rotation_persistence.py — display-only persistent-rotation check (2026-07-20).

Reads the azshear_observations time series (written by the scan loop since
2026-07-16) and answers: has this storm shown persistent measured rotation —
the PRE-REGISTERED rule from reports/azshear-first-validation-2026-07-20.md:
>= MIN_RUN consecutive samples at >= THRESHOLD s^-1.

Used ONLY to annotate alerts ("Persistent rotation — detected across multiple
radar scans") and to persist a flag on predictions for the confirmatory
late-July backtest. It must NOT change what fires, probabilities, tiers, or
urgency — the thresholds were tuned post-hoc on 4 days of data and are not yet
validated on unseen storms.

Never raises. Kill switch: CALM_PERSISTENT_ROT_SIGNAL_DISABLED=true.
"""
import logging
import math
import os
import sqlite3
from datetime import datetime, timedelta, timezone

logger = logging.getLogger(__name__)

# Pre-registered rule (do not tune before the confirmatory backtest)
THRESHOLD_S = 0.008      # s^-1, 0-2 km merged azimuthal shear
MIN_RUN = 3              # consecutive scan-cycle buckets at/above threshold
RADIUS_KM = 40.0         # same storm-association radius as the backtest
WINDOW_MIN = 75          # lookback long enough for 3+ scan cycles (10-15 min cadence)
BUCKET_MIN = 5           # near-simultaneous samples from adjacent scan areas
                         # collapse into one bucket so they can't fake a "run"


def max_consecutive_run(values, threshold):
    """Length of the longest run of consecutive values >= threshold."""
    best = cur = 0
    for v in values:
        cur = cur + 1 if (v is not None and v >= threshold) else 0
        best = max(best, cur)
    return best


def _haversine_km(lat1, lon1, lat2, lon2):
    R = 6371.0
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp = p2 - p1
    dl = math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * R * math.asin(math.sqrt(a))


def check_persistent_rotation(db_path, lat, lon, now=None):
    """
    Check the recent azshear time series near (lat, lon) for persistent rotation.

    Returns a dict:
        {'persistent': bool, 'run': int, 'n_samples': int, 'max_az': float}
    or None when disabled, on any error, or when no observations exist nearby
    (callers treat None and persistent=False identically — no signal shown).
    """
    try:
        if os.getenv('CALM_PERSISTENT_ROT_SIGNAL_DISABLED', 'false').strip().lower() in ('1', 'true', 'yes'):
            return None
        now = now or datetime.now(timezone.utc)
        since = (now - timedelta(minutes=WINDOW_MIN)).isoformat()

        # Bounding-box prefilter (cheap, index on observed_utc), haversine to finish.
        dlat = RADIUS_KM / 111.0
        dlon = RADIUS_KM / (111.0 * max(0.2, math.cos(math.radians(lat))))
        conn = sqlite3.connect(db_path, timeout=5.0)
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            rows = conn.execute(
                '''SELECT observed_utc, lat, lon, azshear_02km FROM azshear_observations
                   WHERE observed_utc >= ? AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?
                   ORDER BY observed_utc''',
                (since, lat - dlat, lat + dlat, lon - dlon, lon + dlon)).fetchall()
        finally:
            conn.close()

        # Collapse near-simultaneous samples (adjacent scan areas sampling the
        # same storm in one cycle) into BUCKET_MIN-wide buckets, keeping the max.
        buckets = {}
        n = 0
        for t, olat, olon, az in rows:
            if az is None or _haversine_km(lat, lon, olat, olon) > RADIUS_KM:
                continue
            n += 1
            dt = datetime.fromisoformat(t)
            key = int(dt.timestamp() // (BUCKET_MIN * 60))
            buckets[key] = max(buckets.get(key, 0.0), float(az))
        if not buckets:
            return None

        series = [buckets[k] for k in sorted(buckets)]
        run = max_consecutive_run(series, THRESHOLD_S)
        return {
            'persistent': run >= MIN_RUN,
            'run': run,
            'n_samples': n,
            'max_az': max(series),
        }
    except Exception as exc:
        logger.debug("check_persistent_rotation failed at (%.3f, %.3f): %s", lat, lon, exc)
        return None
