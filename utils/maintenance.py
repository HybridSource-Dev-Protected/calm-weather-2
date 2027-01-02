"""Maintenance windows — the stretches when CALM was blind.

A window is a period the system was not scanning (deploy, outage, hardware
move). Ground truth that lands inside one — an NWS tornado warning, an SPC
storm report, the false negative that report would generate — is labelled
"Under maintenance" instead of "missed" and drops out of the denominators.
CALM never had a chance to see those storms, so scoring them as misses
understates skill just as counting them as hits would overstate it.

`maintenance_windows` is the single source of truth. This module stamps a
per-row `maintenance_note` onto the ground-truth tables so the scoring paths
(api_spc_reports, /api/nws/warnings, /api/model/accuracy, the preview stats
endpoint and scripts/verify_skill.py) only need a cheap column check.

Windows are declared by hand — with scripts/mark_maintenance.py or
POST /api/admin/nws-maintenance — never inferred, so a quiet night with no
storms can never be mistaken for downtime.
"""
from datetime import datetime, timedelta, timezone

DEFAULT_NOTE = "System down for maintenance"

# Ground-truth tables that carry a maintenance_note column.
NOTE_TABLES = ("spc_reports", "labeled_events")


# ── schema ───────────────────────────────────────────────────────────────────
def ensure_schema(cursor):
    """Create the windows table and add maintenance_note where it's missing."""
    cursor.execute('''
    CREATE TABLE IF NOT EXISTS maintenance_windows (
        id INTEGER PRIMARY KEY AUTOINCREMENT,
        start_utc TEXT NOT NULL,
        end_utc TEXT NOT NULL,
        note TEXT NOT NULL,
        created_at TEXT DEFAULT CURRENT_TIMESTAMP
    )
    ''')
    for table in NOTE_TABLES:
        try:
            cursor.execute(f"SELECT maintenance_note FROM {table} LIMIT 1")
        except Exception:
            try:
                cursor.execute(f"ALTER TABLE {table} ADD COLUMN maintenance_note TEXT")
            except Exception:
                pass


# ── time helpers ─────────────────────────────────────────────────────────────
def parse_utc(value):
    """ISO-8601 with any offset (or none, read as UTC) → aware UTC datetime.

    The DB mixes forms: NWS `sent` carries a local offset
    ("2026-09-09T20:08:00-04:00"), predictions are stored with "+00:00".
    Comparing those as strings sorts by wall clock, not by instant — always
    compare through this.
    """
    if value is None or value == "":
        return None
    if isinstance(value, datetime):
        dt = value
    else:
        try:
            dt = datetime.fromisoformat(str(value).strip().replace("Z", "+00:00"))
        except (ValueError, TypeError):
            return None
    return dt.astimezone(timezone.utc) if dt.tzinfo else dt.replace(tzinfo=timezone.utc)


def spc_report_utc(report_date, report_time):
    """SPC rows carry a date plus an HHMM time that the Stats UI reads as UTC."""
    hhmm = str(report_time or "0000").strip().zfill(4)[:4]
    if not hhmm.isdigit():
        hhmm = "0000"
    return parse_utc(f"{report_date}T{hhmm[:2]}:{hhmm[2:]}:00Z")


def spc_report_instants(report_date, report_time):
    """Every instant an SPC report's HHMM could mean.

    CALM has never settled which zone SPC's HHMM is in: the Stats surfaces read
    it as UTC, while validate_predictions() hedges and also tries it as central
    time (UTC-5 in DST, UTC-6 otherwise). Maintenance matching inherits the
    ambiguity, so a report is only excluded when *every* reading falls inside
    the same window — the conservative direction, since the cost of wrongly
    excluding a real miss is a flattered POD.
    """
    base = spc_report_utc(report_date, report_time)
    if base is None:
        return []
    offset_h = 5 if 3 <= base.month <= 11 else 6
    return [base, base + timedelta(hours=offset_h)]


# ── windows ──────────────────────────────────────────────────────────────────
def load_windows(conn):
    """Every declared window, oldest first. Malformed rows are skipped."""
    try:
        rows = conn.execute(
            "SELECT id, start_utc, end_utc, note FROM maintenance_windows ORDER BY start_utc"
        ).fetchall()
    except Exception:
        return []
    windows = []
    for row in rows:
        wid, start, end, note = row[0], row[1], row[2], row[3]
        start_dt, end_dt = parse_utc(start), parse_utc(end)
        if start_dt and end_dt and end_dt >= start_dt:
            windows.append({"id": wid, "start": start_dt, "end": end_dt,
                            "note": note or DEFAULT_NOTE})
    return windows


def add_window(conn, start, end, note=DEFAULT_NOTE):
    """Declare a window. Returns its row id. Caller commits."""
    start_dt, end_dt = parse_utc(start), parse_utc(end)
    if start_dt is None or end_dt is None:
        raise ValueError("start and end must be ISO-8601 timestamps")
    if end_dt < start_dt:
        raise ValueError("end must not precede start")
    cur = conn.cursor()
    ensure_schema(cur)
    cur.execute(
        "INSERT INTO maintenance_windows (start_utc, end_utc, note, created_at) VALUES (?, ?, ?, ?)",
        (start_dt.isoformat(), end_dt.isoformat(), note or DEFAULT_NOTE,
         datetime.now(timezone.utc).isoformat()),
    )
    return cur.lastrowid


def note_for(windows, when):
    """The note of the first window containing `when`, else None."""
    dt = parse_utc(when)
    if dt is None:
        return None
    for w in windows:
        if w["start"] <= dt <= w["end"]:
            return w["note"]
    return None


def note_for_all(windows, instants):
    """The note of a single window containing *every* instant, else None."""
    if not instants:
        return None
    for w in windows:
        if all(w["start"] <= dt <= w["end"] for dt in instants if dt is not None):
            return w["note"]
    return None


# ── stamping ─────────────────────────────────────────────────────────────────
def stamp(conn, windows=None, dry_run=False):
    """Apply notes to ground truth inside declared windows.

    Add-only: rows already carrying a note are left alone, so notes written
    before this table existed survive. Use clear_window() to undo.
    Returns {'nws_warnings': n, 'spc_reports': n, 'labeled_events': n}.
    """
    windows = load_windows(conn) if windows is None else windows
    counts = {"nws_warnings": 0, "spc_reports": 0, "labeled_events": 0}
    if not windows:
        return counts

    cur = conn.cursor()
    # Cheap date pre-filter (with a day of slack for local-offset timestamps);
    # the real containment test below runs on instants.
    since = min(w["start"] for w in windows).strftime("%Y-%m-%d")

    # NWS tornado warnings — matched on the instant the warning was sent.
    try:
        rows = cur.execute(
            "SELECT id, sent FROM nws_tornado_warnings "
            "WHERE COALESCE(maintenance_note,'') = '' AND warning_date >= date(?, '-1 day')",
            (since,),
        ).fetchall()
    except Exception:
        rows = []
    for warn_id, sent in rows:
        note = note_for(windows, sent)
        if note:
            counts["nws_warnings"] += 1
            if not dry_run:
                cur.execute("UPDATE nws_tornado_warnings SET maintenance_note = ? WHERE id = ?",
                            (note, warn_id))

    # SPC storm reports — matched on report_date + HHMM.
    try:
        rows = cur.execute(
            "SELECT id, report_date, report_time, lat, lon FROM spc_reports "
            "WHERE COALESCE(maintenance_note,'') = '' AND report_date >= date(?, '-1 day')",
            (since,),
        ).fetchall()
    except Exception:
        rows = []
    stamped_reports = []
    for rpt_id, report_date, report_time, lat, lon in rows:
        note = note_for_all(windows, spc_report_instants(report_date, report_time))
        if note:
            counts["spc_reports"] += 1
            stamped_reports.append((report_date, lat, lon, note))
            if not dry_run:
                cur.execute("UPDATE spc_reports SET maintenance_note = ? WHERE id = ?",
                            (note, rpt_id))

    # The false negatives those reports generated. labeled_events keeps only a
    # date, so they're matched back to the report they came from by position.
    for report_date, lat, lon, note in stamped_reports:
        try:
            hit = cur.execute(
                "SELECT COUNT(*) FROM labeled_events WHERE source='spc_fn' "
                "AND event_date = ? AND lat = ? AND lon = ? AND COALESCE(maintenance_note,'') = ''",
                (report_date, lat, lon),
            ).fetchone()
        except Exception:
            continue
        n = int(hit[0] or 0) if hit else 0
        if not n:
            continue
        counts["labeled_events"] += n
        if not dry_run:
            cur.execute(
                "UPDATE labeled_events SET maintenance_note = ? WHERE source='spc_fn' "
                "AND event_date = ? AND lat = ? AND lon = ? AND COALESCE(maintenance_note,'') = ''",
                (note, report_date, lat, lon),
            )

    if not dry_run:
        conn.commit()
    return counts


def clear_window(conn, window_id, dry_run=False):
    """Delete a window and clear the notes it put on ground truth."""
    row = conn.execute(
        "SELECT id, start_utc, end_utc, note FROM maintenance_windows WHERE id = ?",
        (window_id,),
    ).fetchone()
    if not row:
        return None
    window = {"id": row[0], "start": parse_utc(row[1]), "end": parse_utc(row[2]),
              "note": row[3] or DEFAULT_NOTE}
    counts = {"nws_warnings": 0, "spc_reports": 0, "labeled_events": 0}
    cur = conn.cursor()
    since = window["start"].strftime("%Y-%m-%d")

    warn_rows = cur.execute(
        "SELECT id, sent FROM nws_tornado_warnings WHERE maintenance_note = ? "
        "AND warning_date >= date(?, '-1 day')", (window["note"], since)).fetchall()
    for warn_id, sent in warn_rows:
        if note_for([window], sent):
            counts["nws_warnings"] += 1
            if not dry_run:
                cur.execute("UPDATE nws_tornado_warnings SET maintenance_note = NULL WHERE id = ?",
                            (warn_id,))

    rpt_rows = cur.execute(
        "SELECT id, report_date, report_time, lat, lon FROM spc_reports "
        "WHERE maintenance_note = ? AND report_date >= date(?, '-1 day')",
        (window["note"], since)).fetchall()
    for rpt_id, report_date, report_time, lat, lon in rpt_rows:
        if note_for_all([window], spc_report_instants(report_date, report_time)):
            counts["spc_reports"] += 1
            if not dry_run:
                cur.execute("UPDATE spc_reports SET maintenance_note = NULL WHERE id = ?", (rpt_id,))
                cur.execute(
                    "UPDATE labeled_events SET maintenance_note = NULL WHERE source='spc_fn' "
                    "AND event_date = ? AND lat = ? AND lon = ? AND maintenance_note = ?",
                    (report_date, lat, lon, window["note"]),
                )
                counts["labeled_events"] += cur.rowcount or 0

    if not dry_run:
        cur.execute("DELETE FROM maintenance_windows WHERE id = ?", (window_id,))
        conn.commit()
    return counts
