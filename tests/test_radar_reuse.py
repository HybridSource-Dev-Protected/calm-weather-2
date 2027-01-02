"""Scan points that share a radar file must share its triangulation."""
import types
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone

import numpy as np
import pytest

pytest.importorskip("metpy")
pytest.importorskip("scipy")

import utils.nexrad_fetcher as nf
from tests.test_radar_tensor_units import NAZ, NRNG, RADAR_LAT, RADAR_LON, _patch_l3


@pytest.fixture
def builds(monkeypatch):
    calls = []
    real = nf._build_l3_interpolator
    monkeypatch.setattr(nf, '_build_l3_interpolator',
                        lambda body: calls.append(body) or real(body))
    return calls


def _patchy_scan():
    data = np.random.default_rng(0).uniform(0, 60, (NAZ, NRNG)).astype(np.float32)
    data[:, ::3] = np.nan
    return data


def test_nearby_points_build_once_and_match_a_fresh_build(monkeypatch, builds):
    _patch_l3(monkeypatch, _patchy_scan(), prod_code=153)
    points = [(RADAR_LAT, RADAR_LON), (RADAR_LAT + 0.6, RADAR_LON), (RADAR_LAT, RADAR_LON - 0.7)]
    with ThreadPoolExecutor(3) as pool:
        shared = list(pool.map(lambda p: nf.nexrad_l3_to_array(b'a', *p, size=48), points))
    assert len(builds) == 1
    for point, grid in zip(points, shared):
        nf.clear_l3_interp_cache()
        assert np.array_equal(grid, nf.nexrad_l3_to_array(b'a', *point, size=48))


def test_different_files_do_not_mix(monkeypatch, builds):
    _patch_l3(monkeypatch, np.full((NAZ, NRNG), 10.0, np.float32), prod_code=153)
    first = nf.nexrad_l3_to_array(b'a', RADAR_LAT, RADAR_LON, size=16)
    _patch_l3(monkeypatch, np.full((NAZ, NRNG), 30.0, np.float32), prod_code=153)
    second = nf.nexrad_l3_to_array(b'b', RADAR_LAT, RADAR_LON, size=16)
    assert first[8, 8] == pytest.approx(10.0) and second[8, 8] == pytest.approx(30.0)


def test_cache_is_bounded(monkeypatch, builds):
    monkeypatch.setattr(nf, '_L3_INTERP_CACHE_MAX', 2)
    _patch_l3(monkeypatch, np.full((NAZ, NRNG), 10.0, np.float32), prod_code=153)
    for body in (b'a', b'b', b'c'):
        nf.nexrad_l3_to_array(body, RADAR_LAT, RADAR_LON, size=16)
    assert len(nf._l3_interp_cache) == 2


def test_reflectivity_only_skips_velocity_and_is_not_cached(monkeypatch):
    from models.tornado_ai import TornadoAI
    asked = []
    monkeypatch.setattr(nf, 'get_nearest_nexrad_sites', lambda *a: ['KTLX'])
    monkeypatch.setattr(nf, 'fetch_nexrad_l3_bytes',
                        lambda sites, product, now: asked.append(product) or (b'a', 'KTLX'))
    monkeypatch.setattr(nf, 'nexrad_l3_to_array',
                        lambda body, lat, lon, size: np.full((size, size), 30.0, np.float32))
    ai = types.SimpleNamespace(_radar_cache={}, _radar_cache_ttl_seconds=300,
                               _radar_cache_max=10, radar_image_size=(8, 8))
    img = TornadoAI.download_radar_image(ai, 35.0, -97.0, reflectivity_only=True)
    assert asked == ['N0B'] and not ai._radar_cache
    assert img[:, :, 0].min() > 0 and not img[:, :, 1:].any()
    full = TornadoAI.download_radar_image(ai, 35.0, -97.0)
    assert full[:, :, 1].min() > 0 and len(ai._radar_cache) == 1


def test_newest_hour_with_data_ends_the_listing(monkeypatch):
    listed = []

    class FakeS3:
        def list_objects_v2(self, Bucket, Prefix, MaxKeys):
            listed.append(Prefix)
            return {'Contents': [{'Key': Prefix + '30_00'}]} if len(listed) == 2 else {}

        def get_object(self, Bucket, Key):
            return {'Body': types.SimpleNamespace(read=lambda: Key.encode())}

    monkeypatch.setattr('boto3.client', lambda *a, **k: FakeS3())
    nf._l3_cache.clear()
    nf._l3_miss_cache.clear()
    try:
        body, site = nf.fetch_nexrad_l3_bytes(
            ['KTLX'], 'N0B', datetime(2026, 5, 1, 20, 10, tzinfo=timezone.utc))
    finally:
        nf._l3_cache.clear()
    assert (body, site) == (b'TLX_N0B_2026_05_01_19_30_00', 'KTLX')
    assert len(listed) == 2


def test_only_one_radar_file_is_built_at_a_time(monkeypatch):
    """Parallel builds do not finish sooner, they only use more memory."""
    import threading
    import time
    lock, running, most = threading.Lock(), [0], [0]

    def slow_build(body):
        with lock:
            running[0] += 1
            most[0] = max(most[0], running[0])
        time.sleep(0.02)
        with lock:
            running[0] -= 1
        return False

    monkeypatch.setattr(nf, '_build_l3_interpolator', slow_build)
    bodies = [bytes([i]) for i in range(8)]
    with ThreadPoolExecutor(8) as pool:
        grids = list(pool.map(lambda b: nf.nexrad_l3_to_array(b, RADAR_LAT, RADAR_LON, size=4), bodies))
    assert most[0] == 1 and len(grids) == 8
