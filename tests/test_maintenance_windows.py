"""Tests for maintenance windows (utils/maintenance.py).

A window marks a stretch CALM was not scanning. Ground truth inside one is
labelled "Under maintenance" and leaves the metric denominators — it measures
downtime, not skill. These tests pin the three properties that keep that
honest:

  1. containment is decided on instants, never on timestamp strings. NWS `sent`
     carries a local offset ("...T20:08:00-04:00"); string comparison sorts by
     wall clock and silently mislabels rows in other time zones.
  2. stamping is confined to the window — a storm either side of it stays a
     miss.
  3. SPC reports, whose HHMM has no zone, are only excluded when every reading
     of that time falls inside the window. Wrongly excluding a real miss
     flatters POD, so ambiguity resolves against exclusion.
"""
import sqlite3

import pytest

from utils import maintenance


WINDOW_START = "2026-09-09T04:28:48Z"
WINDOW_END = "2026-09-11T17:44:52Z"
NOTE = "System offline - no scans"


@pytest.fixture
def conn():
    c = sqlite3.connect(":memory:")
    c.executescript('''
        CREATE TABLE nws_tornado_warnings (
            id TEXT PRIMARY KEY, sent TEXT, warning_date TEXT, maintenance_note TEXT);
        CREATE TABLE spc_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT, report_date TEXT, report_time TEXT,
            lat REAL, lon REAL, maintenance_note TEXT);
        CREATE TABLE labeled_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT, source TEXT, event_date TEXT,
            lat REAL, lon REAL, maintenance_note TEXT);
    ''')
    maintenance.ensure_schema(c.cursor())
    maintenance.add_window(c, WINDOW_START, WINDOW_END, NOTE)
    c.commit()
    yield c
    c.close()


def add_warning(conn, warn_id, sent, warning_date):
    conn.execute("INSERT INTO nws_tornado_warnings (id, sent, warning_date) VALUES (?, ?, ?)",
                 (warn_id, sent, warning_date))
    conn.commit()


def add_report(conn, report_date, report_time, lat=41.0, lon=-90.0, with_fn=False):
    conn.execute("INSERT INTO spc_reports (report_date, report_time, lat, lon) VALUES (?, ?, ?, ?)",
                 (report_date, report_time, lat, lon))
    if with_fn:
        conn.execute("INSERT INTO labeled_events (source, event_date, lat, lon) VALUES ('spc_fn', ?, ?, ?)",
                     (report_date, lat, lon))
    conn.commit()


def note_of(conn, table, where=""):
    return conn.execute(f"SELECT maintenance_note FROM {table} {where}").fetchone()[0]


# ── instants, not strings ────────────────────────────────────────────────────
def test_parse_utc_normalises_local_offsets():
    # 20:08 EDT is 00:08 UTC the next day — the case a string compare gets wrong
    assert maintenance.parse_utc("2026-09-09T20:08:00-04:00").isoformat() == "2026-09-10T00:08:00+00:00"
    assert maintenance.parse_utc("2026-09-10T00:08:00Z").isoformat() == "2026-09-10T00:08:00+00:00"
    assert maintenance.parse_utc("not a timestamp") is None
    assert maintenance.parse_utc(None) is None


def test_warning_with_local_offset_inside_window_is_stamped(conn):
    add_warning(conn, "oh-1", "2026-09-09T20:08:00-04:00", "2026-09-10")  # 00:08Z, inside
    counts = maintenance.stamp(conn)
    assert counts["nws_warnings"] == 1
    assert note_of(conn, "nws_tornado_warnings") == NOTE


def test_warning_before_the_window_stays_a_miss(conn):
    # 20:50 CDT on the 8th = 01:50Z on the 9th — CALM was still scanning
    add_warning(conn, "ia-1", "2026-09-08T20:50:00-05:00", "2026-09-09")
    counts = maintenance.stamp(conn)
    assert counts["nws_warnings"] == 0
    assert note_of(conn, "nws_tornado_warnings") is None


def test_warning_after_the_window_stays_a_miss(conn):
    add_warning(conn, "late-1", "2026-09-11T18:30:00Z", "2026-09-11")
    maintenance.stamp(conn)
    assert note_of(conn, "nws_tornado_warnings") is None


def test_existing_notes_are_never_overwritten(conn):
    add_warning(conn, "old-1", "2026-09-10T00:08:00Z", "2026-09-10")
    conn.execute("UPDATE nws_tornado_warnings SET maintenance_note = 'hand-written' WHERE id='old-1'")
    conn.commit()
    counts = maintenance.stamp(conn)
    assert counts["nws_warnings"] == 0
    assert note_of(conn, "nws_tornado_warnings") == "hand-written"


# ── SPC reports and the false negatives they generate ───────────────────────
def test_spc_report_and_its_false_negative_are_stamped_together(conn):
    # 20:35 on the 10th: 20:35Z and the central-time reading (01:35Z on the 11th)
    # both sit inside the window
    add_report(conn, "2026-09-10", "2035", with_fn=True)
    counts = maintenance.stamp(conn)
    assert counts["spc_reports"] == 1
    assert counts["labeled_events"] == 1
    assert note_of(conn, "spc_reports") == NOTE
    assert note_of(conn, "labeled_events") == NOTE


def test_ambiguous_spc_time_is_not_excluded(conn):
    # 14:00 on the 11th reads as 14:00Z (inside) or 19:00Z (after CALM was back).
    # One reading outside the window is enough to keep it scoreable.
    add_report(conn, "2026-09-11", "1400", with_fn=True)
    counts = maintenance.stamp(conn)
    assert counts["spc_reports"] == 0
    assert note_of(conn, "spc_reports") is None
    assert note_of(conn, "labeled_events") is None


def test_report_outside_the_window_is_untouched(conn):
    add_report(conn, "2026-09-02", "2100", with_fn=True)
    counts = maintenance.stamp(conn)
    assert counts == {"nws_warnings": 0, "spc_reports": 0, "labeled_events": 0}


def test_dry_run_writes_nothing(conn):
    add_warning(conn, "oh-1", "2026-09-10T00:08:00Z", "2026-09-10")
    add_report(conn, "2026-09-10", "2035", with_fn=True)
    counts = maintenance.stamp(conn, dry_run=True)
    assert counts["nws_warnings"] == 1 and counts["spc_reports"] == 1
    assert note_of(conn, "nws_tornado_warnings") is None
    assert note_of(conn, "spc_reports") is None


# ── undo ─────────────────────────────────────────────────────────────────────
def test_clear_window_removes_the_window_and_its_labels(conn):
    add_warning(conn, "oh-1", "2026-09-10T00:08:00Z", "2026-09-10")
    add_report(conn, "2026-09-10", "2035", with_fn=True)
    maintenance.stamp(conn)

    window_id = maintenance.load_windows(conn)[0]["id"]
    counts = maintenance.clear_window(conn, window_id)

    assert counts["nws_warnings"] == 1 and counts["spc_reports"] == 1
    assert note_of(conn, "nws_tornado_warnings") is None
    assert note_of(conn, "spc_reports") is None
    assert note_of(conn, "labeled_events") is None
    assert maintenance.load_windows(conn) == []


def test_clear_unknown_window_is_a_no_op(conn):
    assert maintenance.clear_window(conn, 999) is None


def test_add_window_rejects_a_backwards_window(conn):
    with pytest.raises(ValueError):
        maintenance.add_window(conn, WINDOW_END, WINDOW_START, NOTE)


# ── the scoring endpoints ────────────────────────────────────────────────────
class TestScoringEndpointsExcludeMaintenance:
    """A labelled storm still appears on the Stats page, but out of the ratios.

    Needs the Flask app, so it runs where the app's deps are installed
    (`docker compose exec app python -m pytest tests/test_maintenance_windows.py`).
    """

    @staticmethod
    def _seed(flask_app):
        from datetime import datetime, timedelta, timezone as tz
        import app as app_module

        # This helper DELETEs from two tables. On 2026-09-12 it ran against the
        # production database and emptied the live SPC ground truth and NWS
        # warning history, because a module-level `import app` during collection
        # had bound app.DB_PATH to the real file before any fixture could
        # redirect it. conftest now redirects DB_PATH at import time; this call
        # is the last line of defence and aborts the run if it is ever pointed
        # at the live database again.
        import os
        import sqlite3 as sq

        db_path = app_module.DB_PATH
        prod = os.path.join(os.path.dirname(os.path.dirname(os.path.abspath(__file__))),
                            "tornado_predictions.db")
        same = os.path.abspath(db_path) == os.path.abspath(prod)
        if not same and os.path.exists(db_path) and os.path.exists(prod):
            try:
                same = os.path.samefile(db_path, prod)
            except OSError:
                same = False
        if same:
            pytest.exit(
                "REFUSING TO SEED: app.DB_PATH points at the production database "
                f"({db_path}). This helper deletes every row in spc_reports and "
                "nws_tornado_warnings.",
                returncode=3,
            )

        today = datetime.now(tz.utc)
        recent = (today - timedelta(days=2)).strftime("%Y-%m-%d")
        db = sq.connect(db_path)
        db.execute("DELETE FROM spc_reports")
        db.execute("DELETE FROM nws_tornado_warnings")
        # one storm CALM was awake for, one it was down for
        db.execute("INSERT INTO spc_reports (report_date, report_time, lat, lon, state, county) "
                   "VALUES (?, '1200', 41.0, -90.0, 'IA', 'Story')", (recent,))
        db.execute("INSERT INTO spc_reports (report_date, report_time, lat, lon, state, county, maintenance_note) "
                   "VALUES (?, '1300', 42.0, -91.0, 'IA', 'Linn', 'System offline')", (recent,))
        db.execute("INSERT INTO nws_tornado_warnings (id, event, sent, warning_date, lat, lon, area_desc, state) "
                   "VALUES ('w-awake', 'Tornado Warning', ?, ?, 41.0, -90.0, 'Story, IA', 'IA')",
                   (f"{recent}T12:00:00Z", recent))
        db.execute("INSERT INTO nws_tornado_warnings (id, event, sent, warning_date, lat, lon, area_desc, state, maintenance_note) "
                   "VALUES ('w-down', 'Tornado Warning', ?, ?, 42.0, -91.0, 'Linn, IA', 'IA', 'System offline')",
                   (f"{recent}T13:00:00Z", recent))
        db.commit()
        db.close()

    def test_spc_reports_scores_only_what_calm_was_up_for(self, flask_app, client):
        self._seed(flask_app)
        data = client.get("/api/spc/reports?days=7").get_json()

        assert data["maintenance"] == 1
        assert data["total"] == 1                      # the labelled storm is out of the ratio
        assert len(data["reports"]) == 2               # but still listed
        statuses = {r["status"] for r in data["reports"]}
        assert "maintenance" in statuses

    def test_nws_warnings_scores_only_what_calm_was_up_for(self, flask_app, client):
        self._seed(flask_app)
        data = client.get("/api/nws/warnings?days=7").get_json()

        assert data["maintenance"] == 1
        assert data["total"] == 1
        assert any(w["status"] == "maintenance" for w in data["warnings"])
