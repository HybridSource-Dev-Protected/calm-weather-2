"""Refresh stored NWS warning matches using the current CALM lead-time policy."""

import json
import os
import sqlite3
from datetime import datetime
from math import asin, cos, radians, sin, sqrt


DB_PATH = os.getenv("DB_PATH", "tornado_predictions.db")
MAX_LEAD_MINUTES = int(os.getenv("NWS_LEAD_TIME_MAX_MINUTES", "240"))
RADIUS_KM = float(os.getenv("NWS_MATCH_RADIUS_KM", "48"))


def haversine_km(lat1, lon1, lat2, lon2):
    r = 6371.0
    dlat = radians(lat2 - lat1)
    dlon = radians(lon2 - lon1)
    a = sin(dlat / 2) ** 2 + cos(radians(lat1)) * cos(radians(lat2)) * sin(dlon / 2) ** 2
    return 2 * r * asin(sqrt(a))


def min_prediction_distance(warn_lat, warn_lon, pred_lat, pred_lon, members_json):
    if members_json:
        try:
            members = json.loads(members_json)
            return min(haversine_km(warn_lat, warn_lon, float(m[0]), float(m[1])) for m in members)
        except Exception:
            pass
    return haversine_km(warn_lat, warn_lon, pred_lat, pred_lon)


def parse_dt(value):
    if not value:
        return None
    try:
        return datetime.fromisoformat(value.replace("Z", "+00:00"))
    except Exception:
        return None


def main():
    conn = sqlite3.connect(DB_PATH)
    cur = conn.cursor()

    warnings = cur.execute(
        """
        SELECT id, sent, lat, lon
        FROM nws_tornado_warnings
        WHERE sent IS NOT NULL
          AND lat IS NOT NULL
          AND lon IS NOT NULL
          AND COALESCE(maintenance_note, '') = ''
        """
    ).fetchall()

    # DATA LOSS FIX: this UPDATE had no WHERE clause, so it cleared EVERY row —
    # but the re-lock loop below only restores rows matching the SELECT above.
    # Any row excluded by that filter (null sent/lat/lon, or a maintenance_note)
    # had its match permanently wiped on every run. The predicate must mirror
    # the SELECT exactly.
    cur.execute(
        """
        UPDATE nws_tornado_warnings
        SET matched_prediction_id = NULL, locked_lead_minutes = NULL
        WHERE sent IS NOT NULL
          AND lat IS NOT NULL
          AND lon IS NOT NULL
          AND COALESCE(maintenance_note, '') = ''
        """
    )

    locked = skipped = 0
    deg_pad = (RADIUS_KM / 111.0) + 1.0

    for warn_id, sent, warn_lat, warn_lon in warnings:
        sent_dt = parse_dt(sent)
        if sent_dt is None:
            skipped += 1
            continue

        candidates = cur.execute(
            """
            SELECT id, timestamp, lat, lon, cluster_members
            FROM predictions
            WHERE is_ml_prediction = 1
              AND timestamp IS NOT NULL
              AND lat BETWEEN ? AND ?
              AND lon BETWEEN ? AND ?
            """,
            (
                warn_lat - deg_pad,
                warn_lat + deg_pad,
                warn_lon - deg_pad,
                warn_lon + deg_pad,
            ),
        ).fetchall()

        best_id = None
        best_dt = None
        best_dist = float("inf")

        for pred_id, pred_ts, pred_lat, pred_lon, members_json in candidates:
            pred_dt = parse_dt(pred_ts)
            if pred_dt is None:
                continue
            lead_minutes = (sent_dt - pred_dt).total_seconds() / 60
            if lead_minutes < 0 or lead_minutes > MAX_LEAD_MINUTES:
                continue
            dist = min_prediction_distance(warn_lat, warn_lon, pred_lat, pred_lon, members_json)
            if dist > RADIUS_KM:
                continue
            if dist < best_dist:
                best_id = pred_id
                best_dt = pred_dt
                best_dist = dist

        if best_id is None or best_dt is None:
            skipped += 1
            continue

        lead_minutes = round((sent_dt - best_dt).total_seconds() / 60)
        cur.execute(
            """
            UPDATE nws_tornado_warnings
            SET matched_prediction_id = ?, locked_lead_minutes = ?
            WHERE id = ?
            """,
            (best_id, lead_minutes, warn_id),
        )
        locked += 1

    conn.commit()
    conn.close()
    print(
        f"relocked={locked} skipped={skipped} total={len(warnings)} "
        f"max_lead_minutes={MAX_LEAD_MINUTES} radius_km={RADIUS_KM:g}"
    )


if __name__ == "__main__":
    main()
