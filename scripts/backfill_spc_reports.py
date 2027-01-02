#!/usr/bin/env python3
"""
scripts/backfill_spc_reports.py — rebuild spc_reports from the SPC public archive.

SPC publishes one tornado-report CSV per day at
https://www.spc.noaa.gov/climo/reports/<yymmdd>_rpts_torn.csv and keeps them
indefinitely, so this table is always reconstructible from the authoritative
source. `get_nws_tornado_reports()` in app.py already fetches and parses exactly
this file, but refuses any date more than 30 days old; this walks a date range
and reuses the app's own parsing and storage so rows land identically to the
live path (comment enrichment, dedupe on UNIQUE(report_date, lat, lon,
report_time), and the maintenance-window stamp).

Writes are INSERT OR IGNORE, so it only ever adds rows that are missing.

    # rebuild into a scratch database (default, safe)
    python scripts/backfill_spc_reports.py --since 2026-03-08 --db /tmp/staging.db

    # write into the live database (requires the explicit flag)
    python scripts/backfill_spc_reports.py --since 2026-03-08 \
        --db tornado_predictions.db --yes-write-production

Run it inside the app container, which has the dependencies:
    docker compose exec -T app python scripts/backfill_spc_reports.py ...
"""

import argparse
import csv
import datetime as dt
import io
import os
import sqlite3
import sys
import time
import urllib.error
import urllib.request

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

PROD_DB = os.path.join(ROOT, "tornado_predictions.db")
UA = {"User-Agent": "CALM/1.0 (+https://calmweather.io)"}

SCHEMA = """
CREATE TABLE IF NOT EXISTS spc_reports (
    id INTEGER PRIMARY KEY AUTOINCREMENT,
    report_date TEXT NOT NULL,
    report_time TEXT,
    lat REAL NOT NULL,
    lon REAL NOT NULL,
    state TEXT,
    county TEXT,
    ef_rating TEXT,
    path_length_mi REAL DEFAULT 0,
    path_width_yd REAL DEFAULT 0,
    fatalities INTEGER DEFAULT 0,
    injuries INTEGER DEFAULT 0,
    comments TEXT,
    matched_prediction_id TEXT,
    fetched_at TEXT DEFAULT CURRENT_TIMESTAMP,
    maintenance_note TEXT,
    UNIQUE(report_date, lat, lon, report_time)
)
"""


def fetch_day(day):
    """Return parsed report dicts for one date, or [] if SPC has none."""
    yymmdd = day.strftime("%y%m%d")
    urls = [
        f"https://www.spc.noaa.gov/climo/reports/{yymmdd}_rpts_torn.csv",
        f"https://www.spc.noaa.gov/climo/reports/{yymmdd}_rpts_raw_torn.csv",
        f"https://origin-west-www-spc.woc.noaa.gov/climo/reports/{yymmdd}_rpts_torn.csv",
    ]
    try:
        from app import _parse_spc_comment
    except Exception:
        _parse_spc_comment = None

    for url in urls:
        try:
            req = urllib.request.Request(url, headers=UA)
            with urllib.request.urlopen(req, timeout=25) as resp:
                text = resp.read().decode("utf-8", "replace")
        except (urllib.error.URLError, OSError):
            continue

        lines = text.splitlines()
        start = 0
        for i, line in enumerate(lines):
            if "Time" in line and "," in line:
                start = i
                break
        reader = csv.DictReader(io.StringIO("\n".join(lines[start:])))

        out = []
        for row in reader:
            try:
                lat = float(row.get("Lat") or row.get("LAT") or "")
                lon = float(row.get("Lon") or row.get("LON") or "")
            except (ValueError, TypeError):
                continue
            ef = (row.get("F_Scale") or row.get("EF_Scale") or row.get("Mag") or row.get("EF") or "").strip()

            def num(*keys, cast=float, default=0):
                for k in keys:
                    v = row.get(k)
                    if v not in (None, ""):
                        try:
                            return cast(v)
                        except (ValueError, TypeError):
                            pass
                return default

            path_len = num("Length", "PATH_LEN")
            path_wid = num("Width", "PATH_WID")
            fat = num("Fat.", "FATALITIES", cast=int, default=0)
            inj = num("Inj.", "INJURIES", cast=int, default=0)
            comment = row.get("Comments") or ""

            if _parse_spc_comment:
                e = _parse_spc_comment(comment, existing_ef=ef, existing_fat=fat,
                                       existing_inj=inj, existing_path=path_len,
                                       existing_width=path_wid)
                ef, path_len, path_wid = e["ef_rating"], e["path_length"], e["path_width"]
                fat, inj = e["fatalities"], e["injuries"]

            out.append((row.get("Time") or row.get("TIME") or "", lat, lon,
                        row.get("State") or row.get("ST") or "",
                        row.get("County") or row.get("CNTY") or "",
                        ef, path_len, path_wid, fat, inj, comment))
        if out:
            return out
    return []


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--since", required=True, help="first date, YYYY-MM-DD")
    ap.add_argument("--until", default=None, help="last date, YYYY-MM-DD (default: today UTC)")
    ap.add_argument("--db", required=True, help="database to write into")
    ap.add_argument("--yes-write-production", action="store_true",
                    help="required to write to the live database")
    ap.add_argument("--sleep", type=float, default=0.4, help="seconds between requests")
    args = ap.parse_args()

    db_path = os.path.abspath(args.db)
    is_prod = db_path == os.path.abspath(PROD_DB) or (
        os.path.exists(db_path) and os.path.exists(PROD_DB) and os.path.samefile(db_path, PROD_DB))
    if is_prod and not args.yes_write_production:
        sys.exit("refusing to write to the production database without --yes-write-production")

    since = dt.datetime.strptime(args.since, "%Y-%m-%d").date()
    until = (dt.datetime.strptime(args.until, "%Y-%m-%d").date() if args.until
             else dt.datetime.now(dt.timezone.utc).date())

    conn = sqlite3.connect(db_path)
    conn.execute(SCHEMA)
    conn.commit()
    before = conn.execute("SELECT COUNT(*) FROM spc_reports").fetchone()[0]

    day, days, added, with_data = since, 0, 0, 0
    while day <= until:
        rows = fetch_day(day)
        if rows:
            with_data += 1
            ds = day.strftime("%Y-%m-%d")
            for r in rows:
                cur = conn.execute(
                    "INSERT OR IGNORE INTO spc_reports "
                    "(report_date, report_time, lat, lon, state, county, ef_rating, "
                    " path_length_mi, path_width_yd, fatalities, injuries, comments) "
                    "VALUES (?,?,?,?,?,?,?,?,?,?,?,?)",
                    (ds, r[0], r[1], r[2], r[3], r[4], r[5], r[6], r[7], r[8], r[9], r[10]))
                added += cur.rowcount
            conn.commit()
        days += 1
        if days % 20 == 0:
            print(f"  {day} ... {added} rows added so far", flush=True)
        day += dt.timedelta(days=1)
        time.sleep(args.sleep)

    # Re-apply maintenance labels so restored rows are excluded from the ratios
    # exactly like freshly fetched ones.
    try:
        import utils.maintenance as maintenance
        maintenance.stamp(conn)
        conn.commit()
        stamped = conn.execute(
            "SELECT COUNT(*) FROM spc_reports WHERE COALESCE(maintenance_note,'') != ''").fetchone()[0]
    except Exception as e:
        stamped = f"skipped ({e})"

    after = conn.execute("SELECT COUNT(*) FROM spc_reports").fetchone()[0]
    lo, hi = conn.execute("SELECT MIN(report_date), MAX(report_date) FROM spc_reports").fetchone()
    conn.close()
    print(f"\n{days} days checked, {with_data} had reports")
    print(f"spc_reports: {before} -> {after} rows (+{added}), {lo} .. {hi}")
    print(f"rows inside a maintenance window: {stamped}")
    print(f"database: {db_path}")


if __name__ == "__main__":
    main()
