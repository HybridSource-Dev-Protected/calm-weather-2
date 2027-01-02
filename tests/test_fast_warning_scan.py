from __future__ import annotations

import app


def test_fast_warning_mode_triggers_on_tornado_warning(monkeypatch):
    monkeypatch.setattr(app, "FAST_WARNING_SCAN_ENABLED", True)

    assert app._is_fast_warning_mode(tor_warning_count=1, svr_warning_count=0)


def test_fast_warning_mode_triggers_on_svr_warning(monkeypatch):
    monkeypatch.setattr(app, "FAST_WARNING_SCAN_ENABLED", True)

    assert app._is_fast_warning_mode(tor_warning_count=0, svr_warning_count=1)


def test_fast_warning_mode_does_not_trigger_without_tor_or_svr(monkeypatch):
    monkeypatch.setattr(app, "FAST_WARNING_SCAN_ENABLED", True)

    assert not app._is_fast_warning_mode(tor_warning_count=0, svr_warning_count=0)


def test_fast_warning_mode_can_be_disabled(monkeypatch):
    monkeypatch.setattr(app, "FAST_WARNING_SCAN_ENABLED", False)

    assert not app._is_fast_warning_mode(tor_warning_count=1, svr_warning_count=1)


def test_warning_first_pass_areas_prioritizes_tor_then_svr_and_dedupes():
    tor = [
        (39.50, -88.80, "Tornado Warning Area"),
    ]
    svr = [
        (39.55, -88.75, "Near duplicate SVR"),
        (40.20, -88.10, "Separate SVR"),
    ]

    areas = app._warning_first_pass_areas(tor, svr, max_locations=10)

    assert [area["name"] for area in areas] == [
        "Tornado Warning Area",
        "Separate SVR",
    ]
    assert all(area["priority"] == 8 for area in areas)


def test_warning_first_pass_areas_respects_max_locations():
    tor = [(39.0, -88.0, "TOR 1")]
    svr = [
        (40.0, -88.0, "SVR 1"),
        (41.0, -88.0, "SVR 2"),
    ]

    areas = app._warning_first_pass_areas(tor, svr, max_locations=2)

    assert [area["name"] for area in areas] == ["TOR 1", "SVR 1"]


def test_cap_fast_warning_hotspots_keeps_nws_priority_first():
    points = [
        (39.0, -88.0, "background-a", False),
        (39.1, -88.1, "warning-a", True),
        (39.2, -88.2, "background-b", False),
        (39.3, -88.3, "warning-b", True),
    ]

    capped = app._cap_fast_warning_hotspots(points, max_hotspots=2)

    assert len(capped) == 2
    assert all(point[3] is True for point in capped)
    assert {point[2] for point in capped} == {"warning-a", "warning-b"}


def test_cap_fast_warning_hotspots_preserves_small_lists():
    points = [
        (39.0, -88.0, "warning-a", True),
        (39.1, -88.1, "background-a", False),
    ]

    assert app._cap_fast_warning_hotspots(points, max_hotspots=8) == points
