"""Regression tests for fetch_tvs_info NTV tab-page parsing.

Bug history (2026-06-12 audit): the module had no top-level `re` import --
`import re as _re` lived inside fetch_storm_tracking_info, so every call to
fetch_tvs_info raised NameError at `_re.compile(...)`.  The broad
`except Exception` swallowed it at DEBUG level, so TVS/ETVS parsing silently
returned [] in production.
"""
from datetime import datetime, timezone

import pytest

pytest.importorskip("metpy")

import utils.nexrad_fetcher as nf

RADAR_LAT, RADAR_LON = 35.333, -97.278  # KTLX
NOW = datetime(2026, 6, 12, 18, 0, tzinfo=timezone.utc)

# NTV product 61 tab page, columns:
#   STORM-ID  AZ/RAN  FEATURE  ELEV  BASE  TOP  DEPTH  LLDV  AVGDV  MXDV  MXDVHT
TAB_TEXT = (
    "                  TORNADO VORTEX SIGNATURE\n"
    "  STM-ID  AZ/RAN  FEATURE  ELEV  BASE  TOP  DEPTH  LLDV  AVGDV  MXDV  MXDVHT\n"
    "  B0     244/231   TVS     0.5   0.0   9.5   9.5   112    96   112    0.0\n"
)


class _FakeLevel3File:
    """Stands in for metpy.io.Level3File: serves a canned NTV tab page."""

    def __init__(self, fobj):
        self.lat = RADAR_LAT
        self.lon = RADAR_LON
        self.tab_pages = [TAB_TEXT]


def _patch(monkeypatch):
    monkeypatch.setattr('metpy.io.Level3File', _FakeLevel3File)

    def fake_fetch(site_ids, product, now):
        if product == 'NTV':
            return b'\x01', 'KTLX'
        return None, None

    monkeypatch.setattr(nf, 'fetch_nexrad_l3_bytes', fake_fetch)


def test_tvs_line_parsed(monkeypatch):
    """A standard TVS row must yield one signature -- not a swallowed NameError.

    The pre-fix code raised NameError on `_re` before parsing anything, so
    fetch_tvs_info always returned [].
    """
    _patch(monkeypatch)

    sigs = nf.fetch_tvs_info(['KTLX'], NOW)

    assert len(sigs) == 1
    sig = sigs[0]
    assert sig['storm_id'] == 'B0'
    assert sig['feature_type'] == 'TVS'
    assert sig['mxdv_kt'] == 112
    assert sig['lldv_kt'] == 112
    assert sig['site'] == 'KTLX'
    assert sig['raw_az'] == pytest.approx(244.0)
    assert sig['raw_ran'] == pytest.approx(231.0)
    # Position must be plausibly within range of the radar
    assert sig['lat'] != RADAR_LAT or sig['lon'] != RADAR_LON
