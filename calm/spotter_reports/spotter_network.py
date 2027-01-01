"""Sample client for Spotter Network storm reports.

NOT CONFIRMED: the endpoint and the raw field names below are placeholders.
Spotter Network issues application IDs and documents its feed to approved
developers. Before this runs against the real service:

1. Get an application ID and the current feed documentation.
2. Confirm their terms allow use in a paid hosted service (see VISION.md,
   "Before charging anyone").
3. Update REPORTS_URL and RAW_FIELDS to match.
"""

from __future__ import annotations

import json
import os
import urllib.request
from collections.abc import Callable, Iterable
from datetime import datetime, timedelta, timezone

from .models import (
    MAX_LATITUDE,
    MAX_LONGITUDE,
    MIN_LATITUDE,
    MIN_LONGITUDE,
    BoundingBox,
    RejectedReport,
    ReportType,
    SpotterNetworkRequest,
    SpotterReport,
)

SOURCE_NAME = "spotter_network"
APPLICATION_ID_ENV = "CALM_SPOTTER_NETWORK_APP_ID"
REPORTS_URL = "https://www.spotternetwork.org/feeds/reports"  # placeholder
REQUEST_TIMEOUT_SECONDS = 10

# Largest hail on record in the US is 8.0 in (Vivian, SD, 2010); the
# strongest measured tornado winds are about 300 mph. Anything above these is
# treated as a bad reading, not an extreme event.
MAX_HAIL_SIZE_INCHES = 8.5
MAX_WIND_SPEED_MPH = 320.0
MAX_CLOCK_SKEW = timedelta(minutes=5)

# Raw field name -> meaning. Placeholder until the feed docs are confirmed.
RAW_FIELDS = {
    "id": "id",
    "type": "type",
    "latitude": "lat",
    "longitude": "lon",
    "observed_at": "time",
    "hail_size_inches": "hail_size",
    "wind_speed_mph": "wind_speed",
    "narrative": "narrative",
}

RAW_TYPE_NAMES = {
    "tornado": ReportType.TORNADO,
    "funnel cloud": ReportType.FUNNEL_CLOUD,
    "wall cloud": ReportType.WALL_CLOUD,
    "rotation": ReportType.ROTATION,
    "hail": ReportType.HAIL,
    "wind": ReportType.WIND,
    "damaging wind": ReportType.WIND,
    "flooding": ReportType.FLOODING,
    "flood": ReportType.FLOODING,
}

Transport = Callable[[str, bytes], bytes]


def request_from_env(area: BoundingBox, **options) -> SpotterNetworkRequest:
    application_id = os.environ.get(APPLICATION_ID_ENV, "")
    if not application_id:
        raise RuntimeError(f"{APPLICATION_ID_ENV} is not set")
    return SpotterNetworkRequest(application_id=application_id, area=area, **options)


def build_payload(request: SpotterNetworkRequest, now: datetime) -> dict:
    area = request.area
    return {
        "id": request.application_id,
        "since": request.since(now).isoformat(),
        "bbox": [area.south, area.west, area.north, area.east],
    }


def http_transport(url: str, body: bytes) -> bytes:
    http_request = urllib.request.Request(
        url,
        data=body,
        headers={"Content-Type": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(http_request, timeout=REQUEST_TIMEOUT_SECONDS) as response:
        return response.read()


def fetch_reports(
    request: SpotterNetworkRequest,
    now: datetime | None = None,
    transport: Transport = http_transport,
) -> tuple[list[SpotterReport], list[RejectedReport]]:
    """Fetch, validate and filter reports for one request.

    Network and decoding errors are raised, not hidden, so callers can show
    that spotter data is unavailable instead of showing an empty map.
    """
    now = (now or datetime.now(timezone.utc)).astimezone(timezone.utc)
    body = json.dumps(build_payload(request, now)).encode("utf-8")
    raw = json.loads(transport(REPORTS_URL, body))
    records = raw.get("reports") if isinstance(raw, dict) else None
    if not isinstance(records, list):
        raise ValueError("Spotter Network response has no 'reports' list")
    return parse_reports(records, request, now)


def parse_reports(
    records: Iterable[object],
    request: SpotterNetworkRequest,
    now: datetime,
) -> tuple[list[SpotterReport], list[RejectedReport]]:
    accepted: list[SpotterReport] = []
    rejected: list[RejectedReport] = []
    seen_ids: set[str] = set()
    since = request.since(now)

    for record in records:
        try:
            report = parse_report(record, now)
        except ValueError as error:
            rejected.append(RejectedReport(raw=record, reason=str(error)))
            continue
        if report.report_id in seen_ids:
            rejected.append(RejectedReport(raw=record, reason="duplicate id"))
            continue
        if report.observed_at < since:
            rejected.append(RejectedReport(raw=record, reason="outside time window"))
            continue
        if not request.area.contains(report.latitude, report.longitude):
            rejected.append(RejectedReport(raw=record, reason="outside area"))
            continue
        if report.report_type not in request.report_types:
            continue
        seen_ids.add(report.report_id)
        accepted.append(report)

    return accepted, rejected


def parse_report(record: object, now: datetime) -> SpotterReport:
    if not isinstance(record, dict):
        raise ValueError("record is not an object")

    report_id = _required(record, "id")
    latitude = _number(_required(record, "latitude"), "latitude")
    longitude = _number(_required(record, "longitude"), "longitude")
    if not (
        MIN_LATITUDE <= latitude <= MAX_LATITUDE
        and MIN_LONGITUDE <= longitude <= MAX_LONGITUDE
    ):
        raise ValueError("coordinates out of range")

    observed_at = _timestamp(_required(record, "observed_at"))
    if observed_at > now + MAX_CLOCK_SKEW:
        raise ValueError("observed_at is in the future")

    report_type = _report_type(_required(record, "type"))
    hail_size = _optional_number(record, "hail_size_inches")
    wind_speed = _optional_number(record, "wind_speed_mph")
    if hail_size is not None and not 0 < hail_size <= MAX_HAIL_SIZE_INCHES:
        raise ValueError(f"implausible hail size: {hail_size}")
    if wind_speed is not None and not 0 < wind_speed <= MAX_WIND_SPEED_MPH:
        raise ValueError(f"implausible wind speed: {wind_speed}")

    narrative = record.get(RAW_FIELDS["narrative"]) or ""
    return SpotterReport(
        report_id=f"{SOURCE_NAME}:{report_id}",
        source=SOURCE_NAME,
        report_type=report_type,
        latitude=latitude,
        longitude=longitude,
        observed_at=observed_at,
        hail_size_inches=hail_size,
        wind_speed_mph=wind_speed,
        narrative=str(narrative).strip(),
    )


def _required(record: dict, field: str) -> object:
    value = record.get(RAW_FIELDS[field])
    if value is None or value == "":
        raise ValueError(f"missing {field}")
    return value


def _number(value: object, field: str) -> float:
    if isinstance(value, bool):
        raise ValueError(f"{field} is not a number")
    try:
        return float(value)
    except (TypeError, ValueError):
        raise ValueError(f"{field} is not a number") from None


def _optional_number(record: dict, field: str) -> float | None:
    value = record.get(RAW_FIELDS[field])
    if value is None or value == "":
        return None
    return _number(value, field)


def _timestamp(value: object) -> datetime:
    try:
        parsed = datetime.fromisoformat(str(value))
    except ValueError:
        raise ValueError("observed_at is not an ISO 8601 timestamp") from None
    if parsed.tzinfo is None:
        raise ValueError("observed_at has no time zone")
    return parsed.astimezone(timezone.utc)


def _report_type(value: object) -> ReportType:
    name = str(value).strip().lower().replace("_", " ")
    return RAW_TYPE_NAMES.get(name, ReportType.OTHER)
