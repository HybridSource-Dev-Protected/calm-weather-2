#!/usr/bin/env python3
"""
scripts/restore_ground_truth.py — put the Stats page's ground truth back.

On 2026-09-12 a non-isolated test emptied spc_reports and
nws_tornado_warnings on the production host. This merges recovered rows back
in. Every write is additive:

  1. snapshot the target database first
  2. remove the four fixture rows the test left behind (exact match only)
  3. INSERT OR IGNORE rebuilt spc_reports from the SPC public archive
  4. INSERT OR IGNORE nws_tornado_warnings recovered from an older copy
  5. re-run the maintenance-window stamp so restored rows are excluded from
     the ratios the same way freshly fetched ones are

Nothing is deleted except those four fixture rows, and the UNIQUE keys mean
re-running it is a no-op. Dry run by default.

    # see what it would do
    python scripts/restore_ground_truth.py --spc-from recovered/spc_rebuilt.db

    # actually write
    python scripts/restore_ground_truth.py --spc-from recovered/spc_rebuilt.db \
        --nws-from /path/to/older_copy.db --yes-write-production
"""

import argparse
import datetime as dt
import os
import shutil
import sqlite3
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

DEFAULT_DB = os.path.join(ROOT, "tornado_predictions.db")

# The rows tests/test_maintenance_windows.py::_seed inserted on 2026-09-12.
FIXTURE_SPC = (
    "DELETE FROM spc_reports WHERE state='IA' AND county IN ('Story','Linn') "
    "AND ef_rating IS NULL AND lat IN (41.0, 42.0) AND lon IN (-90.0, -91.0) "
    "AND report_time IN ('1200','1300')"
)
FIXTURE_NWS = "DELETE FROM nws_tornado_warnings WHERE id IN ('w-awake','w-down')"


def counts(conn):
    out = {}
    for t, col in (("spc_reports", "report_date"), ("nws_tornado_warnings", "warning_date")):
        try:
            out[t] = conn.execute(
                f"SELECT COUNT(*), MIN({col}), MAX({col}) FROM {t}").fetchone()
        except Exception as e:
            out[t] = (f"error: {e}", None, None)
    return out


def show(label, c):
    print(f"  {label}")
    for t, (n, lo, hi) in c.items():
        print(f"    {t:24} {n:>6}   {lo} .. {hi}")


def merge(dst, src_path, table, dry):
    """INSERT OR IGNORE every row of `table` from src into dst. Returns added."""
    if not src_path:
        return 0
    if not os.path.exists(src_path):
        print(f"    {table}: source not found, skipped ({src_path})")
        return 0
    src = sqlite3.connect(f"file:{src_path}?mode=ro", uri=True)
    try:
        src_cols = [r[1] for r in src.execute(f"PRAGMA table_info({table})")]
    except Exception as e:
        print(f"    {table}: unreadable in source ({e})")
        return 0
    if not src_cols:
        print(f"    {table}: absent from source, skipped")
        return 0
    dst_cols = [r[1] for r in dst.execute(f"PRAGMA table_info({table})")]
    # Never carry the surrogate key across: let the target assign its own.
    cols = [c for c in src_cols if c in dst_cols and c != "id" or (c == "id" and table == "nws_tornado_warnings")]
    cols = [c for c in cols if c in dst_cols]
    rows = src.execute(f"SELECT {','.join(cols)} FROM {table}").fetchall()
    src.close()
    if dry:
        print(f"    {table}: would merge {len(rows)} candidate rows on columns {cols}")
        return 0
    ph = ",".join("?" * len(cols))
    added = 0
    for r in rows:
        cur = dst.execute(
            f"INSERT OR IGNORE INTO {table} ({','.join(cols)}) VALUES ({ph})", r)
        added += cur.rowcount
    dst.commit()
    print(f"    {table}: +{added} new rows (of {len(rows)} candidates)")
    return added


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=DEFAULT_DB, help="target database")
    ap.add_argument("--spc-from", help="database holding rebuilt spc_reports")
    ap.add_argument("--nws-from", help="database holding recoverable nws_tornado_warnings")
    ap.add_argument("--snapshot-dir", default=os.path.join(os.path.expanduser("~"), "CALM-db-snapshots"))
    ap.add_argument("--yes-write-production", action="store_true",
                    help="perform the writes (otherwise this is a dry run)")
    args = ap.parse_args()

    dry = not args.yes_write_production
    db = os.path.abspath(args.db)
    print(f"target: {db}")
    print("MODE: DRY RUN (pass --yes-write-production to write)\n" if dry else "MODE: WRITING\n")

    conn = sqlite3.connect(db)
    show("before:", counts(conn))

    if not dry:
        os.makedirs(args.snapshot_dir, exist_ok=True)
        stamp = dt.datetime.now(dt.timezone.utc).strftime("%Y%m%dT%H%M%SZ")
        dest = os.path.join(args.snapshot_dir, f"tornado_predictions-{stamp}-prerestore.db")
        out = sqlite3.connect(dest)
        with out:
            conn.backup(out)
        out.close()
        print(f"\n  snapshot: {dest} ({os.path.getsize(dest)/1e6:.1f} MB)")

    print("\n  fixture rows left by the test:")
    for sql, label in ((FIXTURE_SPC, "spc_reports"), (FIXTURE_NWS, "nws_tornado_warnings")):
        sel = sql.replace("DELETE FROM", "SELECT COUNT(*) FROM", 1)
        n = conn.execute(sel).fetchone()[0]
        if dry:
            print(f"    {label}: would delete {n}")
        else:
            conn.execute(sql)
            conn.commit()
            print(f"    {label}: deleted {n}")

    print("\n  merges:")
    merge(conn, args.spc_from, "spc_reports", dry)
    merge(conn, args.nws_from, "nws_tornado_warnings", dry)

    # Warnings restored from an older copy carry no matched_prediction_id, so
    # they would all score as misses. nws_lead_backup_240 kept that linkage for
    # every warning that had a match when the lead-time window was changed on
    # 2026-08-01, so put it back. A warning absent from that table never had a
    # match and is a genuine miss.
    print("\n  relink restored warnings to their predictions:")
    relink = (
        "UPDATE nws_tornado_warnings "
        "   SET matched_prediction_id = (SELECT b.matched_prediction_id FROM nws_lead_backup_240 b WHERE b.id = nws_tornado_warnings.id), "
        "       locked_lead_minutes   = (SELECT b.locked_lead_minutes   FROM nws_lead_backup_240 b WHERE b.id = nws_tornado_warnings.id) "
        " WHERE COALESCE(matched_prediction_id,'') = '' "
        "   AND EXISTS (SELECT 1 FROM nws_lead_backup_240 b WHERE b.id = nws_tornado_warnings.id)"
    )
    try:
        n = conn.execute(
            "SELECT COUNT(*) FROM nws_tornado_warnings w "
            "WHERE COALESCE(w.matched_prediction_id,'')='' "
            "AND EXISTS (SELECT 1 FROM nws_lead_backup_240 b WHERE b.id = w.id)").fetchone()[0]
        if dry:
            print(f"    would relink {n} warnings")
        else:
            conn.execute(relink)
            conn.commit()
            print(f"    relinked {n} warnings")
    except Exception as e:
        print(f"    skipped: {e}")

    if not dry:
        try:
            import utils.maintenance as maintenance
            maintenance.stamp(conn)
            conn.commit()
            n = conn.execute(
                "SELECT COUNT(*) FROM spc_reports WHERE COALESCE(maintenance_note,'') != ''").fetchone()[0]
            print(f"\n  maintenance stamp re-applied: {n} spc rows inside a window")
        except Exception as e:
            print(f"\n  maintenance stamp skipped: {e}")

    print()
    show("after:" if not dry else "after (unchanged, dry run):", counts(conn))
    conn.close()
    if dry:
        print("\nNothing was written. Re-run with --yes-write-production to apply.")
    else:
        print("\nDone. Restart the app so the 10-minute stats cache is rebuilt:")
        print("  docker compose up -d app")


if __name__ == "__main__":
    main()
