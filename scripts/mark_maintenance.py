#!/usr/bin/env python3
"""Declare the stretches CALM was down so they stop counting as misses.

Ground truth that arrives while CALM isn't scanning - an NWS tornado warning,
an SPC storm report, the false negative it generates - is not a miss: the model
never got to see the storm. This tool records those stretches in the
`maintenance_windows` table and labels the affected rows "Under maintenance",
which drops them from the metric denominators (POD/CSI, detection rate,
prediction rate) while keeping them visible on the Stats page.

Windows are declared by hand and nothing is inferred: a quiet night with no
predictions must never be mistaken for downtime. Find the real bounds in the
app log - the last line before the gap and the first scan after it:

    grep -n "SCAN\\] Done" tornado_predictions.log | tail -40

Usage
  python scripts/mark_maintenance.py list
  python scripts/mark_maintenance.py add --start 2026-09-09T04:28:48Z \\
                                          --end   2026-09-11T17:49:00Z \\
                                          --note "Host offline" [--apply]
  python scripts/mark_maintenance.py restamp [--apply]
  python scripts/mark_maintenance.py clear --id 3 [--apply]

Every command is a dry run until --apply is passed.
"""
import argparse
import os
import sqlite3
import sys

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from utils import maintenance  # noqa: E402


def _connect(db_path):
    conn = sqlite3.connect(db_path)
    maintenance.ensure_schema(conn.cursor())
    conn.commit()
    return conn


def _fmt_counts(counts):
    return (f"{counts['nws_warnings']} NWS warnings, "
            f"{counts['spc_reports']} SPC reports, "
            f"{counts['labeled_events']} false negatives")


def cmd_list(conn, _args):
    windows = maintenance.load_windows(conn)
    if not windows:
        print("No maintenance windows declared.")
        return 0
    for w in windows:
        hours = (w["end"] - w["start"]).total_seconds() / 3600
        warnings = conn.execute(
            "SELECT COUNT(*) FROM nws_tornado_warnings WHERE maintenance_note = ?",
            (w["note"],)).fetchone()[0]
        reports = conn.execute(
            "SELECT COUNT(*) FROM spc_reports WHERE maintenance_note = ?",
            (w["note"],)).fetchone()[0]
        fns = conn.execute(
            "SELECT COUNT(*) FROM labeled_events WHERE maintenance_note = ?",
            (w["note"],)).fetchone()[0]
        print(f"[{w['id']}] {w['start']:%Y-%m-%d %H:%M}Z -> {w['end']:%Y-%m-%d %H:%M}Z "
              f"({hours:.1f}h)  {w['note']}")
        print(f"      labelled: {warnings} NWS warnings, {reports} SPC reports, {fns} false negatives")
    return 0


def cmd_add(conn, args):
    try:
        start = maintenance.parse_utc(args.start)
        end = maintenance.parse_utc(args.end)
    except ValueError:
        start = end = None
    if start is None or end is None:
        print("error: --start and --end must be ISO-8601 timestamps "
              "(e.g. 2026-09-09T04:28:48Z)", file=sys.stderr)
        return 2
    if end < start:
        print("error: --end precedes --start", file=sys.stderr)
        return 2

    hours = (end - start).total_seconds() / 3600
    preview = [{"id": None, "start": start, "end": end, "note": args.note}]
    counts = maintenance.stamp(conn, windows=preview, dry_run=True)
    print(f"window {start:%Y-%m-%d %H:%M}Z -> {end:%Y-%m-%d %H:%M}Z ({hours:.1f}h): {args.note}")
    print(f"  would label: {_fmt_counts(counts)}")

    if not args.apply:
        print("\n(dry run - re-run with --apply to write)")
        return 0

    window_id = maintenance.add_window(conn, start, end, args.note)
    conn.commit()
    applied = maintenance.stamp(conn)
    print(f"\napplied as window {window_id}: {_fmt_counts(applied)}")
    return 0


def cmd_restamp(conn, args):
    """Re-apply every declared window - for ground truth backfilled after the fact."""
    counts = maintenance.stamp(conn, dry_run=not args.apply)
    verb = "labelled" if args.apply else "would label"
    print(f"{verb}: {_fmt_counts(counts)}")
    if not args.apply:
        print("\n(dry run - re-run with --apply to write)")
    return 0


def cmd_clear(conn, args):
    counts = maintenance.clear_window(conn, args.id, dry_run=not args.apply)
    if counts is None:
        print(f"error: no window with id {args.id}", file=sys.stderr)
        return 2
    verb = "cleared" if args.apply else "would clear"
    print(f"{verb} window {args.id}: {_fmt_counts(counts)}")
    if not args.apply:
        print("\n(dry run - re-run with --apply to write)")
    return 0


def main():
    ap = argparse.ArgumentParser(description=__doc__,
                                 formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("--db", default=os.getenv("DB_PATH", "tornado_predictions.db"))
    sub = ap.add_subparsers(dest="command", required=True)

    sub.add_parser("list", help="show declared windows and what they label")

    p_add = sub.add_parser("add", help="declare a window and label the ground truth inside it")
    p_add.add_argument("--start", required=True, help="ISO-8601 UTC, inclusive")
    p_add.add_argument("--end", required=True, help="ISO-8601 UTC, inclusive")
    p_add.add_argument("--note", default=maintenance.DEFAULT_NOTE)
    p_add.add_argument("--apply", action="store_true")

    p_re = sub.add_parser("restamp", help="re-apply all windows to newly backfilled rows")
    p_re.add_argument("--apply", action="store_true")

    p_clear = sub.add_parser("clear", help="delete a window and its labels")
    p_clear.add_argument("--id", type=int, required=True)
    p_clear.add_argument("--apply", action="store_true")

    args = ap.parse_args()
    conn = _connect(args.db)
    try:
        return {"list": cmd_list, "add": cmd_add,
                "restamp": cmd_restamp, "clear": cmd_clear}[args.command](conn, args)
    finally:
        conn.close()


if __name__ == "__main__":
    raise SystemExit(main())
