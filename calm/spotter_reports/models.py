"""Source-neutral types for public storm spotter reports.

Spotter reports are unverified observations from the public. They are shown
beside official NWS alerts, never in place of them, and never feed CALM's
risk scores.
"""

from __future__ import annotations

import enum
from dataclasses import dataclass
from datetime import datetime, timedelta, timezone

MIN_LATITUDE = -90.0
MAX_LATITUDE = 90.0
MIN_LONGITUDE = -180.0
MAX_LONGITUDE = 180.0
MAX_LOOKBACK = timedelta(hours=24)


class ReportType(enum.Enum):
    TORNADO = "tornado"
    FUNNEL_CLOUD = "funnel_cloud"
    WALL_CLOUD = "wall_cloud"
    ROTATION = "rotation"
    HAIL = "hail"
    WIND = "wind"
    FLOODING = "flooding"
    OTHER = "other"


@dataclass(frozen=True)
class BoundingBox:
    south: float
    west: float
    north: float
    east: float

    def __post_init__(self) -> None:
        for lat in (self.south, self.north):
            if not MIN_LATITUDE <= lat <= MAX_LATITUDE:
                raise ValueError(f"latitude out of range: {lat}")
        for lon in (self.west, self.east):
            if not MIN_LONGITUDE <= lon <= MAX_LONGITUDE:
                raise ValueError(f"longitude out of range: {lon}")
        if self.south >= self.north:
            raise ValueError("south must be less than north")
        if self.west >= self.east:
            raise ValueError("west must be less than east")

    def contains(self, latitude: float, longitude: float) -> bool:
        return (
            self.south <= latitude <= self.north
            and self.west <= longitude <= self.east
        )


@dataclass(frozen=True)
class SpotterReport:
    """One observation, normalised from any public source."""

    report_id: str
    source: str
    report_type: ReportType
    latitude: float
    longitude: float
    observed_at: datetime
    hail_size_inches: float | None = None
    wind_speed_mph: float | None = None
    narrative: str = ""
    # Public reports are unverified until an NWS office confirms them.
    is_verified: bool = False


@dataclass(frozen=True)
class RejectedReport:
    """A raw record that was dropped, kept so the drop can be audited."""

    raw: object
    reason: str


@dataclass(frozen=True)
class SpotterNetworkRequest:
    """Parameters for one Spotter Network reports fetch.

    The application ID is issued by Spotter Network. Read it from the
    environment; never commit it.
    """

    application_id: str
    area: BoundingBox
    lookback: timedelta = timedelta(hours=2)
    report_types: frozenset[ReportType] = frozenset(ReportType)

    def __post_init__(self) -> None:
        if not self.application_id.strip():
            raise ValueError("application_id is required")
        if not timedelta(0) < self.lookback <= MAX_LOOKBACK:
            raise ValueError(f"lookback must be between 0 and {MAX_LOOKBACK}")
        if not self.report_types:
            raise ValueError("report_types must not be empty")

    def since(self, now: datetime) -> datetime:
        return now.astimezone(timezone.utc) - self.lookback
