"""Regression tests for nexrad_l3_to_array unit handling in the tensor path.

Bug history (2026-06-12 audit, sibling of the compute_vrot fix): the model-input
tensor builders (build_nexrad_radar_tensor, tornado_ai.download_radar_image)
prefer N0S for the velocity field and normalize it with clip(vel / 30.0),
which assumes m/s.  N0S (product 56) is decoded by MetPy's LegacyMapper in
KNOTS, so whenever N0S was the product that succeeded the velocity channel ran
~1.94x hot and saturated the /30 normalization.  N0U/N0V (product 99) decode
in m/s and must pass through unchanged.  The conversion now lives in
nexrad_l3_to_array, keyed on prod_desc.prod_code == 56.
"""
from collections import namedtuple
from datetime import datetime, timezone

import numpy as np
import pytest

pytest.importorskip("metpy")
pytest.importorskip("scipy")

import utils.nexrad_fetcher as nf

_ProdDesc = namedtuple('_ProdDesc', ['prod_code'])

RADAR_LAT, RADAR_LON = 35.333, -97.278  # KTLX
NAZ = 360          # 1.0 deg rays (legacy N0S scan geometry)
NRNG = 230
MAX_RANGE_KM = 230.0  # -> 1.0 km gate spacing
NOW = datetime(2026, 6, 12, 18, 0, tzinfo=timezone.utc)

KT_PER_MS = nf.KT_PER_MS


class _FakeLevel3File:
    """Stands in for metpy.io.Level3File: serves a pre-decoded value array.

    map_data is the identity -- the test array IS the "decoded" output, so the
    N0S array is in knots (as LegacyMapper returns) and the N0U array is in
    m/s (as DigitalVelMapper returns).
    """
    _data = None
    _prod_code = None

    def __init__(self, fobj):
        self.lat = RADAR_LAT
        self.lon = RADAR_LON
        self.max_range = MAX_RANGE_KM
        self.prod_desc = _ProdDesc(prod_code=self._prod_code)
        self.sym_block = [[{
            'data': self._data,
            'start_az': list(np.arange(NAZ, dtype=float)),
            'end_az': list(np.arange(NAZ, dtype=float) + 1.0),
        }]]

    def map_data(self, raw):
        return raw


def _patch_l3(monkeypatch, data, prod_code):
    fake_cls = type('FakeL3', (_FakeLevel3File,),
                    {'_data': data, '_prod_code': prod_code})
    monkeypatch.setattr('metpy.io.Level3File', fake_cls)


def _uniform_scan(value):
    """A scan where every gate holds the same velocity value.

    griddata with a uniform field interpolates to that same value across the
    whole +/-0.5 deg output grid (well inside the 230 km scan), so the array
    returned by nexrad_l3_to_array directly exposes any unit conversion.
    """
    return np.full((NAZ, NRNG), value, dtype=np.float32)


def _interior(arr):
    """Trim the outermost rows/cols where grid-edge interpolation can ring."""
    return arr[10:-10, 10:-10]


def test_n0s_knots_converted_to_ms(monkeypatch):
    """N0S (product 56) decodes in knots: 38.88 kt must come back as 20 m/s."""
    _patch_l3(monkeypatch, _uniform_scan(20.0 * KT_PER_MS), prod_code=56)

    arr = nf.nexrad_l3_to_array(b'\x01', RADAR_LAT, RADAR_LON, size=64)

    assert arr is not None
    assert _interior(arr) == pytest.approx(20.0, abs=0.1)


def test_n0u_ms_passes_through_unchanged(monkeypatch):
    """N0U/N0V (product 99) already decode in m/s -- no conversion."""
    _patch_l3(monkeypatch, _uniform_scan(20.0), prod_code=99)

    arr = nf.nexrad_l3_to_array(b'\x01', RADAR_LAT, RADAR_LON, size=64)

    assert arr is not None
    assert _interior(arr) == pytest.approx(20.0, abs=0.1)


def test_model_velocity_products_prefers_base_velocity(monkeypatch):
    """2026-08-15 fix: model tensors must lead with N0U (digital BASE velocity).

    The TorNet branch trained on raw Level 2 VEL; N0S is storm-relative and
    16-level quantized, so it is the LAST resort for model input.  compute_vrot
    and the SRV imagery endpoint keep their own N0S-first order.
    """
    monkeypatch.delenv('CALM_MODEL_VEL_SRM_FIRST', raising=False)
    assert nf.model_velocity_products() == ('N0G', 'N0U', 'N0V', 'N0S')


def test_model_velocity_products_rollback_env(monkeypatch):
    """CALM_MODEL_VEL_SRM_FIRST=true restores the legacy N0S-first order."""
    monkeypatch.setenv('CALM_MODEL_VEL_SRM_FIRST', 'true')
    assert nf.model_velocity_products() == ('N0S', 'N0G', 'N0U', 'N0V')


def test_tensor_prefers_base_velocity_over_srm(monkeypatch):
    """When N0G and N0S are both available the tensor must be built from N0G,
    and N0S must never even be requested (it sorts last)."""
    _patch_l3(monkeypatch, _uniform_scan(20.0), prod_code=154)

    served = []

    def fake_fetch(site_ids, product, now):
        served.append(product)
        if product in ('N0G', 'N0S'):
            return b'\x01', 'KTLX'
        return None, None

    monkeypatch.delenv('CALM_MODEL_VEL_SRM_FIRST', raising=False)
    monkeypatch.setattr(nf, 'fetch_nexrad_l3_bytes', fake_fetch)
    monkeypatch.setattr(nf, 'get_nearest_nexrad_sites', lambda lat, lon, n=3: ['KTLX'])
    monkeypatch.setattr(
        nf, 'get_nearest_nexrad_site_info',
        lambda lat, lon, n=3: [{'id': 'KTLX', 'lat': RADAR_LAT, 'lon': RADAR_LON,
                                'distance_km': 30.0}],
    )

    result = nf.build_nexrad_radar_tensor(RADAR_LAT, RADAR_LON, NOW, size=64)

    assert result is not None
    assert result['products_used']['velocity'] == 'N0G'
    assert 'N0S' not in served, "N0S was requested despite N0G being available"
    inner = _interior(result['normalized_fields']['velocity_inbound'])
    assert inner == pytest.approx(20.0 / 30.0, abs=0.02)


def test_tensor_velocity_channel_not_saturated_by_n0s(monkeypatch):
    """End-to-end: an N0S scan at 25 m/s (48.6 kt) must normalize to ~0.83.

    The pre-fix code fed knots into clip(vel / 30.0): 48.6 / 30 clipped to a
    fully saturated 1.0 velocity channel.  Post-fix the channel reads the
    physical 25 / 30 = 0.833.
    """
    _patch_l3(monkeypatch, _uniform_scan(25.0 * KT_PER_MS), prod_code=56)

    def fake_fetch(site_ids, product, now):
        if product == 'N0S':
            return b'\x01', 'KTLX'
        return None, None

    monkeypatch.setattr(nf, 'fetch_nexrad_l3_bytes', fake_fetch)
    monkeypatch.setattr(nf, 'get_nearest_nexrad_sites', lambda lat, lon, n=3: ['KTLX'])
    monkeypatch.setattr(
        nf, 'get_nearest_nexrad_site_info',
        lambda lat, lon, n=3: [{'id': 'KTLX', 'lat': RADAR_LAT, 'lon': RADAR_LON,
                                'distance_km': 30.0}],
    )

    result = nf.build_nexrad_radar_tensor(RADAR_LAT, RADAR_LON, NOW, size=64)

    assert result is not None
    assert result['products_used']['velocity'] == 'N0S'
    vel_pos = result['normalized_fields']['velocity_inbound']
    inner = _interior(vel_pos)
    assert inner == pytest.approx(25.0 / 30.0, abs=0.02)
    assert float(inner.max()) < 0.95, "velocity channel saturated: knots fed into /30 m/s norm"
