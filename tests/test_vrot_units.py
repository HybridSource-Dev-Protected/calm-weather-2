"""Regression tests for compute_vrot unit handling and couplet adjacency.

Bug history (2026-06-12 audit): N0S (product 56, Storm-Relative Mean Radial
Velocity) is decoded by MetPy's LegacyMapper in KNOTS per the Level 3 ICD,
but compute_vrot treated all decoded values as m/s -- every N0S-derived Vrot
was inflated ~1.94x (DB median 68 kt, min exactly 38.9 = 2x the 20 m/s gate
floor).  Separately, a fixed 4 km couplet window accepted a "97 kt" couplet
with 3.5 km gate separation at 14 km range -- many beamwidths apart, not
gate-to-gate.
"""
from collections import namedtuple
from datetime import datetime, timezone

import numpy as np
import pytest

pytest.importorskip("metpy")

import utils.nexrad_fetcher as nf

_ProdDesc = namedtuple('_ProdDesc', ['prod_code'])

RADAR_LAT, RADAR_LON = 35.333, -97.278  # KTLX
NAZ = 360          # 1.0 deg rays (legacy N0S scan geometry)
NRNG = 230
MAX_RANGE_KM = 230.0  # -> 1.0 km gate spacing
NOW = datetime(2026, 6, 12, 18, 0, tzinfo=timezone.utc)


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


def _make_scan(gates):
    """Build a (NAZ, NRNG) velocity field; gates = [(az_idx, rng_idx, value)]."""
    data = np.zeros((NAZ, NRNG), dtype=np.float32)
    for az_idx, rng_idx, value in gates:
        data[az_idx, rng_idx] = value
    return data


def _lobe(az_idx, rng_idx, value, support):
    """An extremum with two same-sign neighbors — a spatially coherent lobe.

    The speckle guard (2026-07-31) requires >=2 supporting neighbors per
    extremum, because real rotation is coherent while quantized N0S noise is
    single pixels. Supports are placed at rng±1 on the same ray: inside the
    8-neighborhood, but weak enough (below MIN_GATE_MS after unit conversion)
    that they can never win the pair search themselves.
    """
    return [(az_idx, rng_idx, value),
            (az_idx, rng_idx - 1, support),
            (az_idx, rng_idx + 1, support)]


def _latlon_at(az_deg, rng_km):
    """Lat/lon of a point at (azimuth, range) from the fake radar."""
    from metpy.calc import azimuth_range_to_lat_lon
    from metpy.units import units
    lons, lats = azimuth_range_to_lat_lon(
        units.Quantity(np.array([az_deg], dtype=float), 'degrees'),
        units.Quantity(np.array([rng_km], dtype=float), 'kilometers'),
        RADAR_LON, RADAR_LAT,
    )
    return float(np.ravel(lats)[0]), float(np.ravel(lons)[0])


def _patch(monkeypatch, data, prod_code, product_with_data):
    fake_cls = type('FakeL3', (_FakeLevel3File,),
                    {'_data': data, '_prod_code': prod_code})
    monkeypatch.setattr('metpy.io.Level3File', fake_cls)

    def fake_fetch(site_ids, product, now):
        if product == product_with_data:
            return b'\x01', 'KTLX'
        return None, None

    monkeypatch.setattr(nf, 'fetch_nexrad_l3_bytes', fake_fetch)


def test_n0s_knots_not_double_converted(monkeypatch):
    """N0S decodes in knots: a +50/-46 kt couplet must yield Vrot 48 kt, not ~93.

    Gate values are knots (LegacyMapper output).  The couplet sits at 29.5 km
    range on adjacent 1 deg rays (0.5 km apart -- true gate-to-gate).  A +70 kt
    lone gate 10 km away keeps the local Nyquist estimate above the couplet so
    the aliasing guard doesn't fire; it has no adjacent inbound so it can't
    win the pair search.
    """
    data = _make_scan(
        _lobe(0, 29, 50.0, 30.0)      # outbound lobe, knots
        + _lobe(1, 29, -46.0, -30.0)  # inbound lobe, knots
        + [(20, 29, 70.0)]            # Nyquist decoy, no adjacent inbound
    )
    _patch(monkeypatch, data, prod_code=56, product_with_data='N0S')
    cen_lat, cen_lon = _latlon_at(0.5, 29.5)

    res = nf.compute_vrot(['KTLX'], cen_lat, cen_lon, NOW)

    assert res is not None
    # Vrot = (50 - (-46)) / 2 = 48 kt.  The pre-fix code treated knots as m/s
    # and multiplied by 1.94384 again -> 93.3 kt.
    assert res['vrot_kt'] == pytest.approx(48.0, abs=1.0)
    assert res['vrot_kt'] < 60.0, "double-converted: knots treated as m/s"
    assert res['outbound_kt'] == pytest.approx(50.0, abs=0.5)
    assert res['inbound_kt'] == pytest.approx(-46.0, abs=0.5)
    assert res['product'] == 'N0S'
    assert res['gate_separation_km'] <= 1.0


def test_n0u_ms_passes_through_unchanged(monkeypatch):
    """N0U/N0V decode in m/s already -- the knots conversion must NOT apply."""
    data = _make_scan(
        _lobe(0, 29, 25.72, 15.0)      # outbound lobe, m/s (= 50 kt)
        + _lobe(1, 29, -23.66, -15.0)  # inbound lobe, m/s (= -46 kt)
        + [(20, 29, 36.0)]             # Nyquist decoy
    )
    _patch(monkeypatch, data, prod_code=99, product_with_data='N0U')
    cen_lat, cen_lon = _latlon_at(0.5, 29.5)

    res = nf.compute_vrot(['KTLX'], cen_lat, cen_lon, NOW)

    assert res is not None
    assert res['vrot_kt'] == pytest.approx(48.0, abs=1.0)
    assert res['product'] == 'N0U'


def test_wide_couplet_rejected_at_close_range(monkeypatch):
    """A 3.5 km 'couplet' at ~14 km range is not gate-to-gate -- reject it.

    At 13.5 km range adjacent 1 deg rays are ~0.24 km apart, so the allowed
    separation is the 1.5 km floor.  These gates are 15 rays (3.5 km) apart;
    the old fixed 4.0 km window accepted them.
    """
    data = _make_scan(
        _lobe(0, 13, 50.0, 30.0)       # outbound lobe, knots
        + _lobe(15, 13, -50.0, -30.0)  # "inbound" lobe 3.5 km away -- different storm feature
        + [(60, 13, 70.0)]             # Nyquist decoy so a None can't come from aliasing
    )
    _patch(monkeypatch, data, prod_code=56, product_with_data='N0S')
    # Centroid midway between the two gates
    cen_lat, cen_lon = _latlon_at(8.0, 13.5)

    res = nf.compute_vrot(['KTLX'], cen_lat, cen_lon, NOW)

    assert res is None


def test_isolated_speckle_pair_rejected(monkeypatch):
    """The KPUX 52.5-kt case: two isolated opposing pixels in a quiet field.

    This is the exact fixture the unit tests used to consider a valid couplet —
    and exactly what quantized N0S noise produces. With the neighbor-support
    guard (2026-07-31) an extremum with zero same-sign neighbors is speckle,
    not rotation, and the whole detection must be rejected.
    """
    data = _make_scan([
        (0, 29, 50.0),    # isolated outbound pixel, knots
        (1, 29, -46.0),   # isolated inbound pixel
        (20, 29, 70.0),   # Nyquist decoy
    ])
    _patch(monkeypatch, data, prod_code=56, product_with_data='N0S')
    cen_lat, cen_lon = _latlon_at(0.5, 29.5)

    res = nf.compute_vrot(['KTLX'], cen_lat, cen_lon, NOW)

    assert res is None, "isolated single-pixel pair must be rejected as speckle"


def test_one_sided_speckle_rejected(monkeypatch):
    """A coherent outbound lobe next to an ISOLATED inbound pixel: still noise.

    Both sides of the couplet must be spatially coherent — a real mesocyclone
    has organized flow on both flanks.
    """
    data = _make_scan(
        _lobe(0, 29, 50.0, 30.0)   # real-looking outbound lobe
        + [(1, 29, -46.0)]         # single inbound pixel, no support
        + [(20, 29, 70.0)]
    )
    _patch(monkeypatch, data, prod_code=56, product_with_data='N0S')
    cen_lat, cen_lon = _latlon_at(0.5, 29.5)

    res = nf.compute_vrot(['KTLX'], cen_lat, cen_lon, NOW)

    assert res is None, "inbound side lacks coherence — reject"


def test_n0g_flow_removal_recovers_fast_mover_couplet(monkeypatch):
    """N0G is BASE velocity: bulk storm motion rides on every gate (2026-08-17).

    A storm receding at 15 m/s turns a ±25 m/s couplet into raw +40/−10 —
    the inbound gate no longer clears the −20 m/s threshold and the couplet
    is invisible without flow removal. The local-median subtraction must
    recover it, and Vrot must equal the flow-invariant (out−in)/2 = 25 m/s.
    """
    # Broad background of gates at exactly the bulk flow (+15 m/s) so the
    # local median equals the storm motion. After subtraction they sit at 0
    # and can never enter the gate pools.
    background = [(az, rng, 15.0) for az in range(30, 55) for rng in (24, 28, 32, 36)]
    data = _make_scan(
        background
        + _lobe(0, 29, 40.0, 27.0)     # outbound: 25 m/s couplet + 15 flow
        + _lobe(1, 29, -10.0, -2.0)    # inbound: −25 m/s couplet + 15 flow
        + [(20, 29, 51.0)]             # Nyquist decoy (isolated — never wins)
    )
    _patch(monkeypatch, data, prod_code=154, product_with_data='N0G')
    cen_lat, cen_lon = _latlon_at(0.5, 29.5)

    res = nf.compute_vrot(['KTLX'], cen_lat, cen_lon, NOW)

    assert res is not None, "flow removal failed — fast-mover couplet lost"
    assert res['product'] == 'N0G'
    assert res['flow_removed_ms'] == pytest.approx(15.0, abs=1.0)
    # Vrot is invariant to the flow subtraction: (25 − (−25)) / 2 = 25 m/s.
    assert res['vrot_ms'] == pytest.approx(25.0, abs=1.0)
    assert res['vrot_kt'] == pytest.approx(48.6, abs=1.5)


def test_srm_never_flow_adjusted(monkeypatch):
    """N0S is already storm-relative — the median subtraction must not apply."""
    data = _make_scan(
        _lobe(0, 29, 50.0, 30.0)
        + _lobe(1, 29, -46.0, -30.0)
        + [(20, 29, 70.0)]
    )
    _patch(monkeypatch, data, prod_code=56, product_with_data='N0S')
    cen_lat, cen_lon = _latlon_at(0.5, 29.5)

    res = nf.compute_vrot(['KTLX'], cen_lat, cen_lon, NOW)

    assert res is not None
    assert res['flow_removed_ms'] == 0.0


def _noisy_patch(rng_lo, rng_hi, az_lo, az_hi, seed=3):
    """Random +/- velocities: what weak echo close to the radar looks like."""
    noise = np.random.default_rng(seed).uniform(-35, 35, (az_hi - az_lo, rng_hi - rng_lo))
    data = np.zeros((NAZ, NRNG), dtype=np.float32)
    data[az_lo:az_hi, rng_lo:rng_hi] = noise
    return data


def _smooth_storm_with_couplet(speed=62.0):
    """Organized flow (weak shear) around one very strong, coherent couplet."""
    data = np.full((NAZ, NRNG), 2.0, dtype=np.float32)
    for r in (58, 59, 60):
        data[99, r], data[100, r] = speed, speed
        data[101, r], data[102, r] = -speed, -speed
    data[130, 59] = 80.0   # isolated decoy, keeps the aliasing guard quiet
    return data


def test_noise_near_radar_is_not_rotation(monkeypatch):
    """Tillman County, 2026-12-22: noise near the radar read as 123 kt."""
    data = _noisy_patch(5, 40, 0, NAZ)
    data[90, 17:20] = 74.0     # unfolded far past what the scan can measure
    data[91, 17:20] = -52.5
    _patch(monkeypatch, data, prod_code=154, product_with_data='N0G')
    lat, lon = _latlon_at(90.5, 18.5)

    assert nf.compute_vrot(['KTLX'], lat, lon, NOW) is None

    monkeypatch.setenv('CALM_VROT_NOISE_GATE_DISABLED', 'true')
    old = nf.compute_vrot(['KTLX'], lat, lon, NOW)
    assert old is not None and old['vrot_kt'] > 100, "fixture no longer reproduces the bug"


def test_violent_rotation_in_organized_storm_is_kept(monkeypatch):
    """The gate judges the surroundings, never the speed: 120 kt must survive."""
    _patch(monkeypatch, _smooth_storm_with_couplet(), prod_code=154, product_with_data='N0G')
    lat, lon = _latlon_at(101.0, 59.5)

    res = nf.compute_vrot(['KTLX'], lat, lon, NOW)

    assert res is not None
    assert res['vrot_kt'] == pytest.approx(120.5, abs=2.0)


def test_noise_does_not_hide_real_rotation_nearby(monkeypatch):
    """Stronger noise in the window must not crowd out a real couplet."""
    data = _smooth_storm_with_couplet(speed=30.0)
    noise = _noisy_patch(48, 53, 92, 100) * 2
    data[noise != 0] = noise[noise != 0]
    _patch(monkeypatch, data, prod_code=154, product_with_data='N0G')
    lat, lon = _latlon_at(101.0, 59.5)

    res = nf.compute_vrot(['KTLX'], lat, lon, NOW)

    assert res is not None
    assert res['vrot_ms'] == pytest.approx(30.0, abs=1.0)
