"""
False Alarm Investigator — CALM
Queries recent false-alarm predictions from SQLite and prints structured JSON
to stdout. The /false-alarm-review slash command feeds this output to Claude
for analysis — no separate API key required.

Usage:
    python scripts/false_alarm_investigator.py [--days N] [--min-prob F] [--db PATH]
"""

import argparse
import json
import os
import sqlite3
import sys
from datetime import datetime, timedelta, timezone


def fetch_false_alarms(db_path: str, days: int, min_prob: float) -> list[dict]:
    cutoff = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
    conn = sqlite3.connect(db_path)
    conn.row_factory = sqlite3.Row
    cur = conn.cursor()
    cur.execute("""
        SELECT
            p.id, p.timestamp, p.lat, p.lon, p.location,
            p.risk_level, p.probability, p.formation_chance,
            p.cape, p.helicity, p.shear, p.stp, p.scp,
            p.srh_01km, p.lapse_rate,
            p.nws_alert, p.tds_detected, p.tornet_available,
            p.radar_ref_path, p.radar_srv_path,
            vr.distance_error_km, vr.time_error_minutes, vr.notes AS vr_notes
        FROM predictions p
        LEFT JOIN validation_results vr ON vr.prediction_id = p.id
        WHERE p.validation_outcome = 'false_alarm'
          AND p.probability >= ?
          AND p.timestamp >= ?
        ORDER BY p.probability DESC
    """, (min_prob, cutoff))
    rows = [dict(r) for r in cur.fetchall()]

    for row in rows:
        cur.execute("""
            SELECT event, sent, expires, area_desc, state
            FROM nws_tornado_warnings
            WHERE ABS(lat - ?) < 1.5 AND ABS(lon - ?) < 1.5
              AND sent <= ? AND (expires IS NULL OR expires >= ?)
            LIMIT 3
        """, (row["lat"], row["lon"], row["timestamp"], row["timestamp"]))
        row["nearby_nws_alerts"] = [dict(r) for r in cur.fetchall()]

    conn.close()
    return rows


def main():
    parser = argparse.ArgumentParser(description="CALM false alarm data fetcher")
    parser.add_argument("--days",     type=int,   default=1)
    parser.add_argument("--min-prob", type=float, default=0.5)
    parser.add_argument("--db",       type=str,   default=os.getenv("DB_PATH", "tornado_predictions.db"))
    args = parser.parse_args()

    if not os.path.exists(args.db):
        print(json.dumps({"error": f"Database not found: {args.db}"}))
        sys.exit(1)

    rows = fetch_false_alarms(args.db, args.days, args.min_prob)
    print(json.dumps(rows, indent=2, default=str))


if __name__ == "__main__":
    main()
