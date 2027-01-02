"""Lightweight lat/lon → US state and NWS-region lookup.

Used by the FP cohort pipeline (S0-4) to tag each false-positive prediction
with a state and a coarse NWS climatological region. Zero external
dependencies; uses a bundled table of state bounding boxes + centroids, with
a "closest centroid wins" tiebreaker for points on multi-state borders.

Not a substitute for a real reverse-geocode — accuracy at state borders is
approximate. Good enough for cohort aggregation (off-by-one-state on a
border doesn't meaningfully shift regional counts); not good enough for
anything user-facing.
"""
from __future__ import annotations

import math
from typing import Optional


# ---------------------------------------------------------------------------
# State bounding boxes (min_lat, min_lon, max_lat, max_lon) + centroid
# (lat, lon). Values sourced from the US Census Bureau 2020 TIGER/Line
# cartographic boundaries (state-level, low-resolution). Approximate — meant
# for interior-point classification, not border surveying.
# ---------------------------------------------------------------------------

_STATES: dict[str, tuple[float, float, float, float, float, float]] = {
    # code: (min_lat, min_lon, max_lat, max_lon, centroid_lat, centroid_lon)
    "AL": (30.14, -88.47, 35.01, -84.89, 32.81, -86.79),
    "AK": (51.21, -179.14, 71.44, 179.78, 64.20, -149.49),
    "AZ": (31.33, -114.82, 37.00, -109.05, 34.29, -111.66),
    "AR": (33.00, -94.62, 36.50, -89.64, 34.75, -92.38),
    "CA": (32.53, -124.48, 42.01, -114.13, 36.78, -119.42),
    "CO": (36.99, -109.06, 41.00, -102.04, 39.06, -105.31),
    "CT": (40.98, -73.73, 42.05, -71.79, 41.60, -72.73),
    "DE": (38.45, -75.79, 39.84, -75.05, 39.32, -75.51),
    "DC": (38.79, -77.12, 38.99, -76.91, 38.91, -77.01),
    "FL": (24.52, -87.63, 31.00, -79.97, 27.66, -81.52),
    "GA": (30.36, -85.61, 35.00, -80.84, 32.63, -83.44),
    "HI": (18.91, -160.25, 22.24, -154.81, 20.80, -156.33),
    "ID": (41.99, -117.24, 49.00, -111.04, 44.24, -114.48),
    "IL": (36.97, -91.51, 42.51, -87.02, 40.05, -89.20),
    "IN": (37.77, -88.10, 41.76, -84.78, 39.85, -86.28),
    "IA": (40.38, -96.64, 43.50, -90.14, 42.05, -93.49),
    "KS": (36.99, -102.05, 40.00, -94.59, 38.51, -98.38),
    "KY": (36.50, -89.57, 39.15, -81.96, 37.83, -84.67),
    "LA": (28.93, -94.04, 33.02, -88.82, 31.17, -91.87),
    "ME": (42.98, -71.08, 47.46, -66.95, 45.37, -69.24),
    "MD": (37.89, -79.49, 39.72, -75.05, 39.06, -76.79),
    "MA": (41.19, -73.51, 42.89, -69.93, 42.23, -71.53),
    "MI": (41.70, -90.42, 48.31, -82.12, 44.31, -85.60),
    "MN": (43.50, -97.24, 49.38, -89.49, 46.28, -94.31),
    "MS": (30.17, -91.66, 34.99, -88.10, 32.74, -89.68),
    "MO": (35.99, -95.77, 40.61, -89.10, 38.46, -92.29),
    "MT": (44.35, -116.05, 49.00, -104.04, 46.92, -110.36),
    "NE": (40.00, -104.05, 43.00, -95.31, 41.13, -98.27),
    "NV": (35.00, -120.01, 42.00, -114.04, 38.31, -117.06),
    "NH": (42.70, -72.56, 45.31, -70.61, 43.45, -71.57),
    "NJ": (38.93, -75.56, 41.36, -73.89, 40.30, -74.52),
    "NM": (31.33, -109.05, 37.00, -103.00, 34.84, -106.25),
    "NY": (40.49, -79.76, 45.02, -71.86, 42.17, -74.95),
    "NC": (33.84, -84.32, 36.59, -75.46, 35.63, -79.81),
    "ND": (45.94, -104.05, 49.00, -96.55, 47.53, -99.78),
    "OH": (38.40, -84.82, 41.98, -80.52, 40.39, -82.76),
    "OK": (33.62, -103.00, 37.00, -94.43, 35.57, -96.93),
    "OR": (41.99, -124.57, 46.29, -116.46, 44.57, -122.07),
    "PA": (39.72, -80.52, 42.27, -74.69, 40.59, -77.21),
    "RI": (41.15, -71.91, 42.02, -71.12, 41.68, -71.51),
    "SC": (32.03, -83.35, 35.22, -78.54, 33.86, -80.95),
    "SD": (42.48, -104.06, 45.94, -96.44, 44.30, -99.44),
    "TN": (34.98, -90.31, 36.68, -81.65, 35.75, -86.70),
    "TX": (25.84, -106.65, 36.50, -93.51, 31.05, -97.56),
    "UT": (36.99, -114.05, 42.00, -109.04, 40.15, -111.86),
    "VT": (42.73, -73.43, 45.02, -71.50, 44.05, -72.71),
    "VA": (36.54, -83.68, 39.47, -75.24, 37.77, -78.17),
    "WA": (45.54, -124.73, 49.00, -116.92, 47.40, -121.49),
    "WV": (37.20, -82.64, 40.64, -77.72, 38.49, -80.95),
    "WI": (42.49, -92.89, 47.08, -86.25, 44.27, -89.62),
    "WY": (41.00, -111.06, 45.01, -104.05, 42.76, -107.30),
}


# ---------------------------------------------------------------------------
# NWS climatological regions — simplified split aligned with the S2 program
# plan. Not identical to the official NOAA 9-region split.
# ---------------------------------------------------------------------------

NWS_REGION_BY_STATE: dict[str, str] = {
    # Plains — traditional Tornado Alley core
    **{s: "Plains" for s in ("KS", "NE", "OK", "ND", "SD", "TX", "IA", "MO")},
    # South / Dixie Alley
    **{s: "South" for s in ("AR", "LA", "MS", "AL")},
    # Southeast / Mid-Atlantic
    **{s: "Southeast" for s in ("GA", "FL", "SC", "NC", "TN", "KY", "VA", "WV")},
    # Midwest / Great Lakes
    **{s: "Midwest" for s in ("IL", "IN", "OH", "MI", "WI", "MN")},
    # Northeast
    **{s: "Northeast" for s in (
        "PA", "NY", "NJ", "CT", "RI", "MA", "VT", "NH", "ME", "DE", "MD", "DC",
    )},
    # West — includes the CA orographic gap S4 is closing
    **{s: "West" for s in (
        "CA", "OR", "WA", "NV", "AZ", "NM", "UT", "CO", "ID", "MT", "WY",
    )},
    # Other — non-contiguous; low-priority for the FP mitigation program
    **{s: "Other" for s in ("AK", "HI")},
}


def lookup_state(lat: float, lon: float) -> Optional[str]:
    """Return the 2-letter USPS state code containing (lat, lon), or None.

    Resolution strategy:
      1. Collect states whose bounding box contains (lat, lon).
      2. If exactly one matches, return it.
      3. If more than one matches (common on borders), return the state whose
         centroid is closest by haversine distance.
      4. If none match, return None (point outside CONUS + AK/HI).
    """
    if lat is None or lon is None:
        return None
    if not (math.isfinite(lat) and math.isfinite(lon)):
        return None

    candidates: list[str] = []
    for code, (min_lat, min_lon, max_lat, max_lon, _cl, _cn) in _STATES.items():
        if min_lat <= lat <= max_lat and min_lon <= lon <= max_lon:
            candidates.append(code)

    if not candidates:
        return None
    if len(candidates) == 1:
        return candidates[0]

    # Multiple bounding-box hits — pick the state with the nearest centroid.
    def _dist(code: str) -> float:
        _, _, _, _, clat, clon = _STATES[code]
        return _haversine_km(lat, lon, clat, clon)

    return min(candidates, key=_dist)


def lookup_nws_region(lat: float, lon: float) -> str:
    """Return the NWS climatological region for (lat, lon).

    Returns the literal string "Other" for points outside CONUS + AK/HI,
    matching the schema defined in docs/FP-COHORT-SCHEMA.md.
    """
    state = lookup_state(lat, lon)
    if state is None:
        return "Other"
    return NWS_REGION_BY_STATE.get(state, "Other")


def time_of_day_bucket(hour_utc: Optional[int]) -> Optional[str]:
    """Coarse hour-of-day bucket for cohort aggregation.

    Values must match the schema doc and the notebook groupby keys.
    """
    if hour_utc is None:
        return None
    h = int(hour_utc) % 24
    if h < 6:
        return "overnight"
    if h < 12:
        return "morning"
    if h < 18:
        return "afternoon"
    return "evening"


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def _haversine_km(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in km. Good enough for centroid tiebreaking."""
    r = 6371.0
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return 2 * r * math.asin(math.sqrt(a))
