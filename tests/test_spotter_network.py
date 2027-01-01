import json
import os
import unittest
from datetime import datetime, timedelta, timezone
from unittest import mock

from calm.spotter_reports import BoundingBox, ReportType, SpotterNetworkRequest
from calm.spotter_reports import spotter_network as sn

NOW = datetime(2026, 5, 20, 21, 0, tzinfo=timezone.utc)
OKLAHOMA = BoundingBox(south=33.6, west=-103.0, north=37.0, east=-94.4)


def make_request(**options):
    return SpotterNetworkRequest(application_id="test-app", area=OKLAHOMA, **options)


def make_record(**overrides):
    record = {
        "id": "123",
        "type": "Funnel Cloud",
        "lat": 35.33,
        "lon": -97.48,
        "time": "2026-05-20T20:30:00+00:00",
        "narrative": "  Funnel cloud south of Moore  ",
    }
    record.update(overrides)
    return record


class SpotterNetworkRequestTest(unittest.TestCase):
    def test_rejects_blank_application_id(self):
        with self.assertRaises(ValueError):
            SpotterNetworkRequest(application_id="  ", area=OKLAHOMA)

    def test_rejects_lookback_over_24_hours(self):
        with self.assertRaises(ValueError):
            make_request(lookback=timedelta(hours=25))

    def test_rejects_empty_report_types(self):
        with self.assertRaises(ValueError):
            make_request(report_types=frozenset())

    def test_bounding_box_rejects_inverted_corners(self):
        with self.assertRaises(ValueError):
            BoundingBox(south=37.0, west=-103.0, north=33.6, east=-94.4)

    def test_payload_contains_window_and_area(self):
        payload = sn.build_payload(make_request(lookback=timedelta(hours=1)), NOW)

        self.assertEqual(payload["id"], "test-app")
        self.assertEqual(payload["since"], "2026-05-20T20:00:00+00:00")
        self.assertEqual(payload["bbox"], [33.6, -103.0, 37.0, -94.4])

    def test_request_from_env_reads_application_id(self):
        with mock.patch.dict(os.environ, {sn.APPLICATION_ID_ENV: "env-app"}):
            request = sn.request_from_env(OKLAHOMA)

        self.assertEqual(request.application_id, "env-app")

    def test_request_from_env_fails_without_application_id(self):
        with mock.patch.dict(os.environ, {}, clear=True):
            with self.assertRaises(RuntimeError):
                sn.request_from_env(OKLAHOMA)


class ParseReportTest(unittest.TestCase):
    def test_normalises_a_funnel_cloud_report(self):
        report = sn.parse_report(make_record(), NOW)

        self.assertEqual(report.report_id, "spotter_network:123")
        self.assertEqual(report.report_type, ReportType.FUNNEL_CLOUD)
        self.assertEqual(report.narrative, "Funnel cloud south of Moore")
        self.assertFalse(report.is_verified)

    def test_reads_hail_size(self):
        report = sn.parse_report(make_record(type="hail", hail_size="1.75"), NOW)

        self.assertEqual(report.report_type, ReportType.HAIL)
        self.assertEqual(report.hail_size_inches, 1.75)

    def test_unknown_type_becomes_other(self):
        report = sn.parse_report(make_record(type="dust devil"), NOW)

        self.assertEqual(report.report_type, ReportType.OTHER)

    def test_rejects_bad_records(self):
        cases = {
            "missing latitude": make_record(lat=None),
            "non-numeric longitude": make_record(lon="west"),
            "coordinates out of range": make_record(lat=95),
            "naive timestamp": make_record(time="2026-05-20T20:30:00"),
            "future timestamp": make_record(time="2026-05-20T22:00:00+00:00"),
            "implausible hail": make_record(type="hail", hail_size=12),
            "zero hail": make_record(type="hail", hail_size=0),
            "implausible wind": make_record(type="wind", wind_speed=500),
            "not an object": ["123"],
        }
        for name, record in cases.items():
            with self.subTest(name), self.assertRaises(ValueError):
                sn.parse_report(record, NOW)


class ParseReportsTest(unittest.TestCase):
    def test_keeps_good_reports_and_explains_rejections(self):
        records = [
            make_record(id="1"),
            make_record(id="1"),
            make_record(id="2", lat=40.0),
            make_record(id="3", time="2026-05-20T17:00:00+00:00"),
            make_record(id="4", type="hail", hail_size=20),
        ]

        accepted, rejected = sn.parse_reports(records, make_request(), NOW)

        self.assertEqual([r.report_id for r in accepted], ["spotter_network:1"])
        self.assertEqual(
            [r.reason for r in rejected],
            [
                "duplicate id",
                "outside area",
                "outside time window",
                "implausible hail size: 20.0",
            ],
        )

    def test_filters_by_requested_report_types(self):
        records = [make_record(id="1"), make_record(id="2", type="hail", hail_size=1)]
        request = make_request(report_types=frozenset({ReportType.HAIL}))

        accepted, rejected = sn.parse_reports(records, request, NOW)

        self.assertEqual([r.report_type for r in accepted], [ReportType.HAIL])
        self.assertEqual(rejected, [])


class FetchReportsTest(unittest.TestCase):
    def test_posts_payload_and_parses_response(self):
        calls = []

        def transport(url, body):
            calls.append((url, json.loads(body)))
            return json.dumps({"reports": [make_record()]}).encode()

        accepted, rejected = sn.fetch_reports(make_request(), NOW, transport)

        self.assertEqual(calls[0][0], sn.REPORTS_URL)
        self.assertEqual(calls[0][1]["id"], "test-app")
        self.assertEqual(len(accepted), 1)
        self.assertEqual(rejected, [])

    def test_raises_when_response_has_no_reports_list(self):
        with self.assertRaises(ValueError):
            sn.fetch_reports(make_request(), NOW, lambda url, body: b'{"error": "bad id"}')

    def test_propagates_transport_errors(self):
        def failing_transport(url, body):
            raise OSError("connection refused")

        with self.assertRaises(OSError):
            sn.fetch_reports(make_request(), NOW, failing_transport)


if __name__ == "__main__":
    unittest.main()
