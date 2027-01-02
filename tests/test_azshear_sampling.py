"""Tests for MRMS rotation-product sampling (2026-07-16 FAR-discrimination
data collection).

sample_rotation_products() feeds azshear_observations, the measured-rotation
time series that the late-July backtest will compare against the snapshot-Vrot
couplet history. These tests pin down the parts that would fail silently in
production: point sampling on the regular MRMS grid, missing-data handling,
the kill switch, and the S3 key → valid-time parse.
"""
import os
from datetime import timezone

import numpy as np
import pytest

import utils.mrms_fetcher as mf


def _regular_entry(grid, lat0=55.0, lon0=-130.0, dlat=-0.01, dlon=0.01):
    """Build a cache entry with a regular 1-D lat/lon grid (MRMS layout:
    latitudes descending from the north edge)."""
    nrows, ncols = grid.shape
    lats = lat0 + dlat * np.arange(nrows, dtype=np.float32)
    lons = lon0 + dlon * np.arange(ncols, dtype=np.float32)
    return {'lats': lats, 'lons': lons, 'grid': grid.astype(np.float32),
            'valid_utc': '2026-07-16T20:00:00+00:00', 'ts': 0.0}


class TestSampleGridMax:
    def test_finds_peak_within_radius(self):
        grid = np.zeros((500, 500), dtype=np.float32)
        grid[250, 250] = 0.012                     # peak at lat=52.5, lon=-127.5
        entry = _regular_entry(grid)
        val = mf._sample_grid_max(entry, 52.5, -127.5, radius_km=15)
        assert val == pytest.approx(0.012)

    def test_peak_outside_radius_not_sampled(self):
        grid = np.zeros((500, 500), dtype=np.float32)
        grid[250, 250] = 0.012
        entry = _regular_entry(grid)
        # 100 km south of the peak, 15 km radius: window sees only zeros
        val = mf._sample_grid_max(entry, 52.5 - 0.9, -127.5, radius_km=15)
        assert val == pytest.approx(0.0)

    def test_all_nan_window_returns_none(self):
        grid = np.full((500, 500), np.nan, dtype=np.float32)
        entry = _regular_entry(grid)
        assert mf._sample_grid_max(entry, 52.5, -127.5, radius_km=15) is None

    def test_nan_ignored_in_max(self):
        grid = np.zeros((500, 500), dtype=np.float32)
        grid[248:253, 248:253] = np.nan
        grid[251, 251] = 0.008
        entry = _regular_entry(grid)
        val = mf._sample_grid_max(entry, 52.5, -127.5, radius_km=15)
        assert val == pytest.approx(0.008)

    def test_point_off_grid_returns_none(self):
        entry = _regular_entry(np.zeros((500, 500), dtype=np.float32))
        assert mf._sample_grid_max(entry, 10.0, -60.0, radius_km=15) is None


class TestBlockMaxDownsample:
    def test_peak_preserved_and_shape_reduced(self):
        grid = np.zeros((800, 1200), dtype=np.float32)
        grid[401, 603] = 0.02
        lats = 55.0 - 0.005 * np.arange(800, dtype=np.float32)
        lons = -130.0 + 0.005 * np.arange(1200, dtype=np.float32)
        dl, dn, dg = mf._block_max_downsample(lats, lons, grid, factor=4)
        assert dg.shape == (200, 300)
        assert float(np.nanmax(dg)) == pytest.approx(0.02)

    def test_all_nan_blocks_stay_nan(self):
        grid = np.full((8, 8), np.nan, dtype=np.float32)
        lats = np.arange(8, dtype=np.float32)
        lons = np.arange(8, dtype=np.float32)
        _, _, dg = mf._block_max_downsample(lats, lons, grid, factor=4)
        assert np.isnan(dg).all()

    def test_sampling_still_finds_peak_after_downsample(self):
        grid = np.zeros((2000, 2000), dtype=np.float32)
        grid[1000, 1000] = 0.015                   # lat=50.0, lon=-125.0 at 0.005°
        lats = 55.0 - 0.005 * np.arange(2000, dtype=np.float32)
        lons = -130.0 + 0.005 * np.arange(2000, dtype=np.float32)
        dl, dn, dg = mf._block_max_downsample(lats, lons, grid, factor=4)
        entry = {'lats': dl, 'lons': dn, 'grid': dg, 'valid_utc': None, 'ts': 0.0}
        val = mf._sample_grid_max(entry, 50.0, -125.0, radius_km=15)
        assert val == pytest.approx(0.015)


class TestSentinelFiltering:
    def test_raw_range_masks_sentinels_keeps_physical_values(self):
        # MRMS stores azshear as integers in 10^-3 s^-1; sentinels are -999/-99900/3.4e38.
        lo, hi = mf._AZSHEAR_RAW_VALID
        vals = np.array([-99900.0, -999.0, -20.0, 0.0, 48.0, 3.4e38], dtype=np.float32)
        masked = np.where((vals < lo) | (vals > hi), np.nan, vals)
        assert np.isnan(masked[0]) and np.isnan(masked[1]) and np.isnan(masked[5])
        # Raw 48 (a violent 0.048 s^-1 couplet) must survive — the original ±0.15
        # filter in physical units silently NaNed every real observation.
        assert masked[2] == pytest.approx(-20.0)
        assert masked[4] == pytest.approx(48.0)

    def test_scale_converts_raw_to_per_second(self):
        assert 48.0 * mf._AZSHEAR_SCALE == pytest.approx(0.048)


class TestSampleRotationProducts:
    def test_kill_switch_returns_none(self, monkeypatch):
        monkeypatch.setenv('CALM_AZSHEAR_DISABLED', 'true')
        # Must not touch S3 at all when disabled
        monkeypatch.setattr(mf, '_get_rotation_grid',
                            lambda p: pytest.fail('fetched despite kill switch'))
        assert mf.sample_rotation_products(35.0, -97.0) is None

    def test_all_products_unavailable_returns_none(self, monkeypatch):
        monkeypatch.delenv('CALM_AZSHEAR_DISABLED', raising=False)
        monkeypatch.setattr(mf, '_get_rotation_grid', lambda p: None)
        assert mf.sample_rotation_products(35.0, -97.0) is None

    def test_sample_fields_and_valid_time(self, monkeypatch):
        monkeypatch.delenv('CALM_AZSHEAR_DISABLED', raising=False)
        grid = np.zeros((500, 500), dtype=np.float32)
        grid[250, 250] = 0.01
        entry = _regular_entry(grid)
        monkeypatch.setattr(mf, '_get_rotation_grid', lambda p: entry)
        out = mf.sample_rotation_products(52.5, -127.5, radius_km=15)
        assert out is not None
        assert out['azshear_02km'] == pytest.approx(0.01)
        assert out['rt30_max'] == pytest.approx(0.01)
        assert out['rt60_max'] == pytest.approx(0.01)
        assert out['radius_km'] == 15
        assert out['grid_valid_utc'] == '2026-07-16T20:00:00+00:00'
        # Tier-A fields ride the same sampler (mocked grid returns same value)
        for k in ('azshear_36km', 'mesh_mm', 'echotop50_km', 'vil_density', 'rqi'):
            assert k in out and out[k] == pytest.approx(0.01)

    def test_never_raises_on_internal_error(self, monkeypatch):
        monkeypatch.delenv('CALM_AZSHEAR_DISABLED', raising=False)
        def _boom(p):
            raise RuntimeError('boom')
        monkeypatch.setattr(mf, '_get_rotation_grid', _boom)
        assert mf.sample_rotation_products(35.0, -97.0) is None


class TestTierAProductSpecs:
    def test_azshear_products_scaled_mesh_and_friends_not(self):
        # Empirically verified 2026-07-23: azshear family is integer 1e-3 s^-1;
        # MESH (mm), EchoTop (km), VIL density (g/m^3), RQI (0-1) are plain
        # physical units. A wrong scale here silently corrupts weeks of data.
        assert mf.GRID_PRODUCT_SPECS[mf.AZSHEAR_36KM_PRODUCT]['scale'] == 0.001
        assert mf.GRID_PRODUCT_SPECS[mf.MESH_PRODUCT]['scale'] == 1.0
        assert mf.GRID_PRODUCT_SPECS[mf.ECHOTOP50_PRODUCT]['scale'] == 1.0
        assert mf.GRID_PRODUCT_SPECS[mf.VIL_DENSITY_PRODUCT]['scale'] == 1.0
        assert mf.GRID_PRODUCT_SPECS[mf.RQI_PRODUCT]['scale'] == 1.0

    def test_missing_sentinel_rejected_by_validity(self):
        # All Tier-A products use -3 as missing; (0, hi) windows must reject it.
        for prod in (mf.MESH_PRODUCT, mf.ECHOTOP50_PRODUCT,
                     mf.VIL_DENSITY_PRODUCT, mf.RQI_PRODUCT):
            lo, hi = mf.GRID_PRODUCT_SPECS[prod]['valid']
            assert lo >= 0.0 and -3.0 < lo

    def test_loader_applies_per_product_scale(self, monkeypatch):
        import time as _time
        def fake_fetch(product):
            return b'x', 'CONUS/p/20260723/MRMS_p_20260723-180000.grib2.gz'
        def fake_parse(data, lo, hi):
            lats = (43.0 - 0.01 * np.arange(8)).astype(np.float32)
            lons = (-96.0 + 0.01 * np.arange(8)).astype(np.float32)
            g = np.full((8, 8), 30.0, dtype=np.float32)   # raw value 30
            return lats, lons, g
        monkeypatch.setattr(mf, '_fetch_latest_product_bytes', fake_fetch)
        monkeypatch.setattr(mf, '_parse_grib2_values', fake_parse)
        monkeypatch.setattr(mf, '_rotation_cache', {})
        mesh = mf._get_rotation_grid(mf.MESH_PRODUCT)
        az36 = mf._get_rotation_grid(mf.AZSHEAR_36KM_PRODUCT)
        assert float(np.nanmax(mesh['grid'])) == pytest.approx(30.0)     # mm, unscaled
        assert float(np.nanmax(az36['grid'])) == pytest.approx(0.030)    # 1e-3 s^-1


class TestSampleProbsevere:
    OBJECTS = [
        {'id': '101', 'lat': 41.00, 'lon': -94.00, 'probtor': 23.0,
         'probsevere': 80.0, 'probhail': 60.0, 'probwind': 55.0},
        {'id': '102', 'lat': 41.05, 'lon': -94.05, 'probtor': 3.0,
         'probsevere': 40.0, 'probhail': 20.0, 'probwind': 30.0},
    ]

    def test_nearest_object_within_radius(self, monkeypatch):
        monkeypatch.delenv('CALM_PROBSEVERE_DISABLED', raising=False)
        monkeypatch.setattr(mf, '_get_probsevere_objects', lambda: self.OBJECTS)
        out = mf.sample_probsevere(41.001, -94.001)
        assert out is not None and out['ps_object_id'] == '101'
        assert out['probtor'] == pytest.approx(23.0)
        assert out['ps_distance_km'] < 1.0

    def test_no_object_within_radius(self, monkeypatch):
        monkeypatch.delenv('CALM_PROBSEVERE_DISABLED', raising=False)
        monkeypatch.setattr(mf, '_get_probsevere_objects', lambda: self.OBJECTS)
        assert mf.sample_probsevere(35.0, -100.0) is None   # ~700 km away

    def test_kill_switch(self, monkeypatch):
        monkeypatch.setenv('CALM_PROBSEVERE_DISABLED', 'true')
        monkeypatch.setattr(mf, '_get_probsevere_objects',
                            lambda: pytest.fail('fetched despite kill switch'))
        assert mf.sample_probsevere(41.0, -94.0) is None

    def test_feed_down_returns_none(self, monkeypatch):
        monkeypatch.delenv('CALM_PROBSEVERE_DISABLED', raising=False)
        monkeypatch.setattr(mf, '_get_probsevere_objects', lambda: None)
        assert mf.sample_probsevere(41.0, -94.0) is None


class TestRenderRotationTrackPng:
    def _prime_cache(self, monkeypatch, peak=0.015):
        import time as _time
        grid = np.zeros((400, 400), dtype=np.float32)
        grid[200, 200] = peak                      # peak at lat=41.0, lon=-94.0
        lats = 43.0 - 0.01 * np.arange(400, dtype=np.float32)
        lons = -96.0 + 0.01 * np.arange(400, dtype=np.float32)
        entry = {'ts': _time.time(), 'lats': lats, 'lons': lons, 'grid': grid,
                 'valid_utc': '2026-07-20T22:00:00+00:00'}
        monkeypatch.setattr(mf, '_rotation_cache', {
            mf.ROTATION_TRACK_60MIN_PRODUCT: entry,
            mf.AZSHEAR_02KM_PRODUCT: entry,
            mf.ROTATION_TRACK_30MIN_PRODUCT: entry,
        })

    def test_renders_png_with_rotation(self, monkeypatch):
        monkeypatch.delenv('CALM_AZSHEAR_PANEL_DISABLED', raising=False)
        self._prime_cache(monkeypatch)
        out = mf.render_rotation_track_png(41.0, -94.0, persistent_run=4)
        assert out is not None and out[:8] == b'\x89PNG\r\n\x1a\n'
        assert len(out) > 10000  # a real rendered figure, not a stub

    def test_no_meaningful_rotation_returns_none(self, monkeypatch):
        monkeypatch.delenv('CALM_AZSHEAR_PANEL_DISABLED', raising=False)
        self._prime_cache(monkeypatch, peak=0.002)  # below the 0.004 mask floor
        assert mf.render_rotation_track_png(41.0, -94.0) is None

    def test_panel_kill_switch(self, monkeypatch):
        monkeypatch.setenv('CALM_AZSHEAR_PANEL_DISABLED', 'true')
        self._prime_cache(monkeypatch)
        assert mf.render_rotation_track_png(41.0, -94.0) is None

    def test_never_raises_when_grids_missing(self, monkeypatch):
        monkeypatch.delenv('CALM_AZSHEAR_PANEL_DISABLED', raising=False)
        monkeypatch.setattr(mf, '_get_rotation_grid', lambda p: None)
        assert mf.render_rotation_track_png(41.0, -94.0) is None


class TestKeyValidUtc:
    def test_parses_standard_key(self):
        key = ('CONUS/MergedAzShear_0-2kmAGL_00.50/20260716/'
               'MRMS_MergedAzShear_0-2kmAGL_00.50_20260716-203642.grib2.gz')
        iso = mf._key_valid_utc(key)
        assert iso is not None
        assert iso.startswith('2026-07-16T20:36:42')

    def test_garbage_key_returns_none(self):
        assert mf._key_valid_utc('not-a-key') is None
