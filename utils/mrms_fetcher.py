"""
mrms_fetcher.py — MRMS Composite Reflectivity fetch and CONUS storm cluster extraction.

Downloads the latest MRMS MergedBaseReflectivity product from NOAA S3, finds
contiguous storm clusters ≥ 40 dBZ across CONUS, and returns their centroids.

Used as Phase 0 of the prediction scan to replace (or supplement) the static
city list with actual storm locations, eliminating the blind-spot between named
cities on active weather days.
"""
import gzip
import logging
import math
import os
import tempfile
import threading
import time
import warnings
from datetime import datetime, timezone, timedelta

import numpy as np

logger = logging.getLogger(__name__)

# ---------------------------------------------------------------------------
# Module-level cache (3 min TTL — MRMS updates every 2 min)
# ---------------------------------------------------------------------------
_mrms_cache = {'centroids': None, 'ts': 0.0}
_mrms_lock = threading.Lock()
MRMS_TTL = 180

MRMS_BUCKET = 'noaa-mrms-pds'
# QC composite at 0.50° — ~1.8 MB/file, 2-min updates.
# Full path: CONUS/MergedReflectivityQCComposite_00.50/YYYYMMDD/MRMS_MergedReflectivityQCComposite_00.50_YYYYMMDD-HHmmss.grib2.gz
MRMS_PRODUCT = 'MergedReflectivityQCComposite_00.50'

# CONUS bounding box used when subsetting the grid
_LAT_LO, _LAT_HI = 20.0, 55.0
_LON_LO, _LON_HI = -130.0, -60.0

# ---------------------------------------------------------------------------
# Rotation products (2026-07-16): merged low-level azimuthal shear and
# time-accumulated rotation tracks, sampled at storm points during the scan.
# Data collection for the FAR-discrimination work — nothing in the live
# prediction path reads these values yet.
# Units for all three products: s^-1 (azimuthal shear).
# ---------------------------------------------------------------------------
AZSHEAR_02KM_PRODUCT = 'MergedAzShear_0-2kmAGL_00.50'
ROTATION_TRACK_30MIN_PRODUCT = 'RotationTrack30min_00.50'
ROTATION_TRACK_60MIN_PRODUCT = 'RotationTrack60min_00.50'
# Tier-A additions (2026-07-23): mid-level rotation + storm-mode discriminators
AZSHEAR_36KM_PRODUCT = 'MergedAzShear_3-6kmAGL_00.50'
MESH_PRODUCT         = 'MESH_00.50'
ECHOTOP50_PRODUCT    = 'EchoTop_50_00.50'
VIL_DENSITY_PRODUCT  = 'VIL_Density_00.50'
RQI_PRODUCT          = 'RadarQualityIndex_00.00'

# MRMS encodes azimuthal-shear products as integers in 10^-3 s^-1 (verified
# 2026-07-16 against the live feed: raw values -44..48 with GRIB units
# 'unknown'; a raw 48 is 0.048 s^-1, i.e. violent low-level rotation).
# Values are converted to physical units on load per the spec table below.
# The raw validity windows reject sentinel encodings (-3/-999/-99900/3.4e38)
# while keeping the full physical range.
_AZSHEAR_RAW_VALID = (-500.0, 500.0)
_AZSHEAR_SCALE = 0.001

# Per-product raw validity + physical scale — EMPIRICALLY verified against the
# live feed 2026-07-23 (the AzShear ×1000 integer encoding lesson: never trust
# assumed units). MESH is plain mm (raw max 49.8 = 2" hail), EchoTop plain km,
# VIL density plain g/m^3, RQI plain 0-1; all use −3 as a missing sentinel,
# which the (0, hi) windows reject.
GRID_PRODUCT_SPECS = {
    AZSHEAR_02KM_PRODUCT:         {'valid': _AZSHEAR_RAW_VALID, 'scale': _AZSHEAR_SCALE},
    ROTATION_TRACK_30MIN_PRODUCT: {'valid': _AZSHEAR_RAW_VALID, 'scale': _AZSHEAR_SCALE},
    ROTATION_TRACK_60MIN_PRODUCT: {'valid': _AZSHEAR_RAW_VALID, 'scale': _AZSHEAR_SCALE},
    AZSHEAR_36KM_PRODUCT:         {'valid': _AZSHEAR_RAW_VALID, 'scale': _AZSHEAR_SCALE},
    MESH_PRODUCT:                 {'valid': (0.0, 500.0), 'scale': 1.0},   # mm
    ECHOTOP50_PRODUCT:            {'valid': (0.0, 30.0),  'scale': 1.0},   # km MSL
    VIL_DENSITY_PRODUCT:          {'valid': (0.0, 50.0),  'scale': 1.0},   # g/m^3
    RQI_PRODUCT:                  {'valid': (0.0, 1.01),  'scale': 1.0},   # 0-1
}

# Per-product grid cache. Fetch happens under that product's lock
# (double-checked) so a threaded scan can't stampede S3, while DIFFERENT
# products can download in parallel (prefetch_mrms_products relies on this).
_rotation_cache = {}          # product -> {'ts', 'lats', 'lons', 'grid', 'valid_utc'}
_rotation_cache_lock = threading.Lock()   # guards cache dict + unknown-product fallback
_rotation_locks = {p: threading.Lock() for p in GRID_PRODUCT_SPECS}
_rotation_locks_guard = threading.Lock()
# Products update every ~2 min, but a scan runs 171-373 s. At the old 180 s the
# grids expired MID-SCAN and every CONUS product was decoded twice per scan
# (16 decodes observed for one scan). Must exceed a worst-case scan.
_ROTATION_TTL = int(os.getenv('CALM_MRMS_GRID_TTL', '420'))
_ROTATION_NEG_TTL = 60        # back off on a failed fetch instead of retrying per area


def _lock_for_product(product):
    """Per-product lock, created on demand.

    Previously this fell back to _rotation_cache_lock for any product not in
    GRID_PRODUCT_SPECS — and the body then re-acquired that same non-reentrant
    lock nested inside itself, which would deadlock the thread permanently AND
    poison the lock every other product needs. MRMS_PRODUCT is not in the spec
    dict, so that was one line of future code away from freezing all MRMS work.
    """
    lock = _rotation_locks.get(product)
    if lock is None:
        with _rotation_locks_guard:
            lock = _rotation_locks.setdefault(product, threading.Lock())
    return lock


# ---------------------------------------------------------------------------
# S3 helpers
# ---------------------------------------------------------------------------

def _s3_client():
    import boto3
    import botocore
    from botocore.config import Config
    return boto3.client(
        's3',
        config=Config(signature_version=botocore.UNSIGNED, region_name='us-east-1'),
    )


def _fetch_latest_product_bytes(product):
    """List the MRMS S3 prefix for the current and previous two hours, return
    (decompressed_bytes, key) for the most recent file, or (None, None) on failure."""
    s3 = _s3_client()
    now = datetime.now(timezone.utc)
    for delta_hours in range(3):
        dt = now - timedelta(hours=delta_hours)
        prefix = (
            f"CONUS/{product}/{dt.strftime('%Y%m%d')}/"
            f"MRMS_{product}_{dt.strftime('%Y%m%d')}-{dt.strftime('%H')}"
        )
        try:
            resp = s3.list_objects_v2(Bucket=MRMS_BUCKET, Prefix=prefix, MaxKeys=40)
            contents = resp.get('Contents') or []
            if not contents:
                continue
            key = sorted(contents, key=lambda x: x['Key'])[-1]['Key']
            raw = s3.get_object(Bucket=MRMS_BUCKET, Key=key)['Body'].read()
            data = gzip.decompress(raw) if key.endswith('.gz') else raw
            logger.debug("MRMS fetched %s (%.1f MB)", key, len(data) / 1e6)
            return data, key
        except Exception as exc:
            logger.debug("MRMS S3 attempt failed (%s, delta=%dh): %s", product, delta_hours, exc)
    return None, None


def _fetch_latest_grib2_bytes():
    """Most recent reflectivity-composite bytes, or None on failure.
    Stashes the S3 key on the function so callers can identify the frame."""
    data, key = _fetch_latest_product_bytes(MRMS_PRODUCT)
    _fetch_latest_grib2_bytes.last_key = key
    return data


_fetch_latest_grib2_bytes.last_key = None


def _key_valid_utc(key):
    """Extract the file's valid time from an MRMS S3 key (…_YYYYMMDD-HHMMSS.grib2.gz)."""
    try:
        stamp = key.rsplit('_', 1)[-1].split('.')[0]  # 'YYYYMMDD-HHMMSS'
        return datetime.strptime(stamp, '%Y%m%d-%H%M%S').replace(tzinfo=timezone.utc).isoformat()
    except Exception:
        return None


# ---------------------------------------------------------------------------
# GRIB2 parsing
# ---------------------------------------------------------------------------

def _parse_grib2_to_grid(grib2_bytes):
    """
    Parse MRMS GRIB2 bytes via cfgrib/xarray.
    Returns (lats_1d, lons_1d, dbz_2d) or None on failure.
    lats and lons may be 1-D (regular grid) or 2-D (curvilinear).
    dbz_2d is float32 with NaN where data is missing.
    """
    import xarray as xr

    tmp = tempfile.NamedTemporaryFile(suffix='.grib2', delete=False)
    try:
        tmp.write(grib2_bytes)
        tmp.close()
        ds = xr.open_dataset(
            tmp.name,
            engine='cfgrib',
            backend_kwargs={'indexpath': ''},
        )
        # cfgrib maps MRMS reflectivity to 'unknown' or a product-specific name
        varname = None
        for candidate in ('unknown', 'ReflectivityQC', 'MergedBaseReflectivity',
                          'reflectivity', 'composite_reflectivity'):
            if candidate in ds:
                varname = candidate
                break
        if varname is None:
            data_vars = list(ds.data_vars)
            if not data_vars:
                logger.warning("MRMS: no data variables found in GRIB2")
                return None
            varname = data_vars[0]

        dbz = ds[varname].values.astype(np.float32)
        # Sentinel values (typically < -30 or > 90) → NaN
        dbz = np.where((dbz < -30) | (dbz > 90), np.nan, dbz)

        lats = ds['latitude'].values.astype(np.float32)
        lons = ds['longitude'].values.astype(np.float32)
        # Normalise 0–360 longitudes to -180–180
        lons = np.where(lons > 180, lons - 360, lons)

        return lats, lons, dbz
    except Exception as exc:
        logger.warning("MRMS GRIB2 parse failed: %s", exc)
        return None
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


def _parse_grib2_values(grib2_bytes, valid_lo, valid_hi):
    """
    Parse MRMS GRIB2 bytes via cfgrib/xarray for an arbitrary scalar product.
    Values outside [valid_lo, valid_hi] (MRMS missing sentinels −999/−99900) → NaN.
    Returns (lats, lons, grid_2d) or None on failure; coordinates may be 1-D or 2-D.
    """
    import xarray as xr

    tmp = tempfile.NamedTemporaryFile(suffix='.grib2', delete=False)
    try:
        tmp.write(grib2_bytes)
        tmp.close()
        # Context-managed so the ecCodes handle and fd close promptly rather than
        # waiting on cyclic GC (the temp file is unlinked while still open, so a
        # late close pins the inode too).
        with xr.open_dataset(tmp.name, engine='cfgrib',
                             backend_kwargs={'indexpath': ''}) as ds:
            data_vars = list(ds.data_vars)
            if not data_vars:
                logger.warning("MRMS: no data variables found in GRIB2")
                return None
            # MRMS products map to 'unknown' in cfgrib; take the sole data variable
            # In-place masking: a 7000x14000 grid is 392 MB, so each extra full
            # copy here is another 392 MB of peak. np.where() allocated two bool
            # masks plus a fresh output array; this mutates one buffer instead.
            grid = np.asarray(ds[data_vars[0]].values, dtype=np.float32)
            if not grid.flags.owndata or not grid.flags.writeable:
                grid = grid.copy()
            np.putmask(grid, (grid < valid_lo) | (grid > valid_hi), np.nan)

            lats = ds['latitude'].values.astype(np.float32)
            lons = ds['longitude'].values.astype(np.float32)
            lons = np.where(lons > 180, lons - 360, lons)
            return lats, lons, grid
    except Exception as exc:
        logger.warning("MRMS GRIB2 parse failed: %s", exc)
        return None
    finally:
        try:
            os.unlink(tmp.name)
        except OSError:
            pass


# ---------------------------------------------------------------------------
# Rotation-product sampling
# ---------------------------------------------------------------------------

def _block_max_downsample(lats, lons, grid, factor=4):
    """Max-pool a regular-grid product by `factor` in each dimension.

    The sampler only ever takes the max within a radius, so block-max preserves
    every sampled value exactly while cutting the cached AzShear grid from
    ~392 MB (7000×14000 float32) to ~25 MB. Coordinates become block centers
    (≤ ~1 km offset at factor 4 — negligible against a 15 km sample radius).
    Returns inputs unchanged for curvilinear (2-D) coordinates or grids that
    don't divide evenly enough to matter.
    """
    if lats.ndim != 1 or lons.ndim != 1 or grid.ndim != 2 or factor <= 1:
        return lats, lons, grid
    nr = (grid.shape[0] // factor) * factor
    nc = (grid.shape[1] // factor) * factor
    if nr == 0 or nc == 0:
        return lats, lons, grid
    blocks = grid[:nr, :nc].reshape(nr // factor, factor, nc // factor, factor)
    with warnings.catch_warnings():
        warnings.simplefilter('ignore', category=RuntimeWarning)  # all-NaN blocks → NaN
        pooled = np.nanmax(blocks, axis=(1, 3))
    lat_c = lats[:nr].reshape(-1, factor).mean(axis=1)
    lon_c = lons[:nc].reshape(-1, factor).mean(axis=1)
    return lat_c.astype(np.float32), lon_c.astype(np.float32), pooled.astype(np.float32)


def _get_rotation_grid(product):
    """Cached (lats, lons, grid, valid_utc) for an MRMS grid product, or None.
    Fetch runs under the product's own lock (double-checked) so concurrent scan
    threads wait for one download per product while different products can
    download in parallel. Raw validity + physical scale come from
    GRID_PRODUCT_SPECS (default: azshear encoding)."""
    spec = GRID_PRODUCT_SPECS.get(product, {'valid': _AZSHEAR_RAW_VALID,
                                            'scale': _AZSHEAR_SCALE})
    now = time.time()
    entry = _rotation_cache.get(product)
    if entry and (now - entry['ts']) < (_ROTATION_TTL if entry.get('grid') is not None
                                        else _ROTATION_NEG_TTL):
        return entry if entry.get('grid') is not None else None

    with _lock_for_product(product):
        entry = _rotation_cache.get(product)
        now = time.time()
        if entry and (now - entry['ts']) < (_ROTATION_TTL if entry.get('grid') is not None
                                            else _ROTATION_NEG_TTL):
            return entry if entry.get('grid') is not None else None

        t0 = time.time()
        data, key = _fetch_latest_product_bytes(product)
        parsed = _parse_grib2_values(data, *spec['valid']) if data else None
        if parsed is None:
            with _rotation_cache_lock:
                _rotation_cache[product] = {'ts': time.time(), 'grid': None}
            logger.warning("MRMS product %s unavailable — negative-cached %ds",
                           product, _ROTATION_NEG_TTL)
            return None

        lats, lons, raw = parsed
        # Scale in place — `raw * scale` kept both arrays alive (another 392 MB
        # at full resolution) purely to produce a value we immediately downsample.
        if spec['scale'] != 1.0:
            raw *= spec['scale']
        lats, lons, grid = _block_max_downsample(lats, lons, raw)
        del raw, parsed
        entry = {
            'ts': time.time(), 'lats': lats, 'lons': lons, 'grid': grid,
            'valid_utc': _key_valid_utc(key) if key else None,
        }
        with _rotation_cache_lock:
            _rotation_cache[product] = entry
        logger.info("MRMS %s loaded in %.1f s (grid %s)", product, time.time() - t0, grid.shape)
        return entry


# Bounds how many CONUS GRIB grids decode at once. Each full-resolution decode
# transiently needs ~0.5-1 GB, so the original 8-way fan-out spiked RSS by
# ~3.4 GB against a 10 GiB container limit — and measured 8x SLOWER per product
# than staggered loading (45.6 s vs 6.0 s) because of memory/IO thrash.
# Nothing blocks on the prefetch, so a longer wall-clock warm is free.
_PREFETCH_CONCURRENCY = int(os.getenv('CALM_MRMS_PREFETCH_CONCURRENCY', '2'))
_prefetch_sem = threading.BoundedSemaphore(max(1, _PREFETCH_CONCURRENCY))
_prefetch_active = threading.Event()


def _prefetch_worker():
    """Warm every grid product, at most _PREFETCH_CONCURRENCY at a time."""
    try:
        threads = []
        for product in GRID_PRODUCT_SPECS:
            def _one(p=product):
                with _prefetch_sem:
                    _get_rotation_grid(p)
            t = threading.Thread(target=_one, name=f'mrms-pf-{product[:16]}', daemon=True)
            t.start()
            threads.append(t)
        for t in threads:
            t.join()
    except Exception as exc:
        logger.debug("prefetch worker failed: %s", exc)
    finally:
        _prefetch_active.clear()


def prefetch_mrms_products():
    """Warm the grid caches in the background, bounded concurrency.
    Re-entrant-safe: a second call while a prefetch is in flight is a no-op
    rather than spawning another full set of threads. Never raises."""
    try:
        if _prefetch_active.is_set():
            return                      # already warming; don't pile on
        _prefetch_active.set()
        threading.Thread(target=_prefetch_worker, name='mrms-prefetch', daemon=True).start()
        threading.Thread(target=_get_probsevere_objects,
                         name='mrms-prefetch-probsevere', daemon=True).start()
    except Exception as exc:
        _prefetch_active.clear()
        logger.debug("prefetch_mrms_products failed: %s", exc)


def _sample_grid_max(entry, lat, lon, radius_km):
    """Max finite value within radius_km of (lat, lon), or None if no finite data.
    Fast path for the regular 1-D lat/lon MRMS grid; coarse mask fallback for 2-D."""
    lats, lons, grid = entry['lats'], entry['lons'], entry['grid']
    dlat = radius_km / 111.0
    dlon = radius_km / (111.0 * max(0.2, math.cos(math.radians(lat))))

    if lats.ndim == 1 and lons.ndim == 1 and grid.ndim == 2:
        rmask = np.abs(lats - lat) <= dlat
        cmask = np.abs(lons - lon) <= dlon
        if not rmask.any() or not cmask.any():
            return None
        window = grid[np.ix_(rmask, cmask)]
    elif lats.ndim == 2:
        step = 3  # coarse subsample keeps the curvilinear fallback cheap
        mask = ((np.abs(lats[::step, ::step] - lat) <= dlat) &
                (np.abs(lons[::step, ::step] - lon) <= dlon))
        if not mask.any():
            return None
        window = grid[::step, ::step][mask]
    else:
        return None

    if window.size == 0 or not np.isfinite(window).any():
        return None
    return float(np.nanmax(window))


def sample_rotation_products(lat, lon, radius_km=None):
    """
    Sample MRMS merged rotation products at a storm point.

    Returns a dict with the max value (s^-1) within radius_km for each product —
    {'azshear_02km', 'rt30_max', 'rt60_max', 'radius_km', 'grid_valid_utc'} —
    or None when disabled or no product is available. Values are None
    individually when that product had no finite data at the point.

    Never raises. Kill switch: CALM_AZSHEAR_DISABLED=true.
    """
    try:
        if os.getenv('CALM_AZSHEAR_DISABLED', 'false').strip().lower() in ('1', 'true', 'yes'):
            return None
        if radius_km is None:
            radius_km = float(os.getenv('CALM_AZSHEAR_SAMPLE_RADIUS_KM', '15'))

        out = {'radius_km': radius_km, 'grid_valid_utc': None,
               'azshear_02km': None, 'rt30_max': None, 'rt60_max': None,
               'azshear_36km': None, 'mesh_mm': None, 'echotop50_km': None,
               'vil_density': None, 'rqi': None}
        got_any = False
        # RQI note: max-within-radius is a best-observed-pixel proxy for how
        # well the radar network sees this storm — used to weight, not predict.
        for field, product in (('azshear_02km', AZSHEAR_02KM_PRODUCT),
                               ('rt30_max', ROTATION_TRACK_30MIN_PRODUCT),
                               ('rt60_max', ROTATION_TRACK_60MIN_PRODUCT),
                               ('azshear_36km', AZSHEAR_36KM_PRODUCT),
                               ('mesh_mm', MESH_PRODUCT),
                               ('echotop50_km', ECHOTOP50_PRODUCT),
                               ('vil_density', VIL_DENSITY_PRODUCT),
                               ('rqi', RQI_PRODUCT)):
            entry = _get_rotation_grid(product)
            if entry is None:
                continue
            got_any = True
            out[field] = _sample_grid_max(entry, lat, lon, radius_km)
            if field == 'azshear_02km':
                out['grid_valid_utc'] = entry.get('valid_utc')
        return out if got_any else None
    except Exception as exc:
        logger.debug("sample_rotation_products failed at (%.3f, %.3f): %s", lat, lon, exc)
        return None


# ---------------------------------------------------------------------------
# NOAA ProbSevere v2 (JSON) — per-storm objects with ProbTor (2026-07-23)
# ---------------------------------------------------------------------------
# Operational NCEP product: tracked storm objects updated every ~2 min with
# ProbTor/ProbSevere/ProbHail/ProbWind + centroid (MLAT/MLON) + motion.
# Logged as both a candidate feature and the benchmark the future
# discriminator has to beat. Data collection only — nothing live reads it.

PROBSEVERE_DIR_URL = 'https://mrms.ncep.noaa.gov/ProbSevere/PROBSEVERE/'
_probsevere_cache = {'ts': 0.0, 'objects': None, 'valid_utc': None}
_probsevere_lock = threading.Lock()
_PROBSEVERE_TTL = 120
_PROBSEVERE_NEG_TTL = 60


def _get_probsevere_objects():
    """Cached list of ProbSevere storm objects:
    [{'id', 'lat', 'lon', 'probtor', 'probsevere', 'probhail', 'probwind'}, ...]
    or None on failure. Never raises."""
    try:
        now = time.time()
        entry = _probsevere_cache
        if entry['objects'] is not None and (now - entry['ts']) < _PROBSEVERE_TTL:
            return entry['objects']
        if entry['objects'] is None and entry['ts'] and (now - entry['ts']) < _PROBSEVERE_NEG_TTL:
            return None

        with _probsevere_lock:
            entry = _probsevere_cache
            now = time.time()
            if entry['objects'] is not None and (now - entry['ts']) < _PROBSEVERE_TTL:
                return entry['objects']
            if entry['objects'] is None and entry['ts'] and (now - entry['ts']) < _PROBSEVERE_NEG_TTL:
                return None

            import re as _re
            import requests as _rq
            listing = _rq.get(PROBSEVERE_DIR_URL, timeout=15).text
            names = _re.findall(r'MRMS_PROBSEVERE_\d{8}_\d{6}\.json', listing)
            if not names:
                raise RuntimeError('no ProbSevere files in listing')
            latest = sorted(set(names))[-1]
            payload = _rq.get(PROBSEVERE_DIR_URL + latest, timeout=30).json()

            objects = []
            for f in payload.get('features', []):
                p = f.get('properties', {}) or {}
                try:
                    objects.append({
                        'id': str(p.get('ID')),
                        'lat': float(p.get('MLAT')),
                        'lon': float(p.get('MLON')),
                        'probtor': float(p.get('ProbTor')),
                        'probsevere': float(p.get('ProbSevere')),
                        'probhail': float(p.get('ProbHail')) if p.get('ProbHail') is not None else None,
                        'probwind': float(p.get('ProbWind')) if p.get('ProbWind') is not None else None,
                    })
                except (TypeError, ValueError):
                    continue
            valid = (payload.get('validTime') or '').split(' ')[0]  # 'YYYYMMDD_HHMMSS'
            _probsevere_cache.update({'ts': time.time(), 'objects': objects, 'valid_utc': valid})
            logger.info("ProbSevere loaded: %d storm objects (%s)", len(objects), latest)
            return objects
    except Exception as exc:
        with _probsevere_lock:
            _probsevere_cache.update({'ts': time.time(), 'objects': None})
        logger.debug("ProbSevere fetch failed: %s", exc)
        return None


def sample_probsevere(lat, lon, max_km=None):
    """Nearest ProbSevere storm object within max_km of (lat, lon).

    Returns {'probtor', 'probsevere', 'probhail', 'probwind', 'ps_object_id',
    'ps_distance_km'} (probabilities in percent, as published) or None when
    disabled, unavailable, or no object is close enough. Never raises.
    Kill switch: CALM_PROBSEVERE_DISABLED=true.
    """
    try:
        if os.getenv('CALM_PROBSEVERE_DISABLED', 'false').strip().lower() in ('1', 'true', 'yes'):
            return None
        if max_km is None:
            max_km = float(os.getenv('CALM_PROBSEVERE_MATCH_KM', '40'))
        objects = _get_probsevere_objects()
        if not objects:
            return None
        best, best_d = None, None
        for o in objects:
            dlat = abs(o['lat'] - lat)
            dlon = abs(o['lon'] - lon)
            if dlat > 1.0 or dlon > 1.5:   # cheap prefilter
                continue
            d = 6371.0 * 2 * math.asin(math.sqrt(
                math.sin(math.radians(dlat) / 2) ** 2 +
                math.cos(math.radians(lat)) * math.cos(math.radians(o['lat'])) *
                math.sin(math.radians(dlon) / 2) ** 2))
            if d <= max_km and (best_d is None or d < best_d):
                best, best_d = o, d
        if best is None:
            return None
        return {'probtor': best['probtor'], 'probsevere': best['probsevere'],
                'probhail': best['probhail'], 'probwind': best['probwind'],
                'ps_object_id': best['id'], 'ps_distance_km': round(best_d, 1)}
    except Exception as exc:
        logger.debug("sample_probsevere failed at (%.3f, %.3f): %s", lat, lon, exc)
        return None


# ---------------------------------------------------------------------------
# Rotation-track panel rendering (2026-07-20)
# ---------------------------------------------------------------------------

# Rendering thresholds: mask below the noise floor so the swath reads as a
# clean track, not speckle. NOT the pre-registered analysis thresholds.
_PANEL_MASK_FLOOR = 0.005    # s^-1 — hide background shear noise
_PANEL_VMAX = 0.020          # s^-1 — saturate at violent-rotation levels
_PANEL_NOW_CONTOUR = 0.008   # s^-1 — outline current strong cores

def render_rotation_track_png(lat, lon, persistent_run=None):
    """
    Render the MRMS 60-min rotation-track swath around a storm as PNG bytes.

    Visual story: the colored swath is WHERE low-level rotation has tracked
    over the past hour (RotationTrack60min); the outlined contour is where
    instantaneous 0-2 km AzShear is strong RIGHT NOW. A '⟳ persistent
    rotation' annotation is added when persistent_run >= 3 (the display badge).

    Returns PNG bytes, or None when: the panel kill switch is set
    (CALM_AZSHEAR_PANEL_DISABLED=true), grids are unavailable, or there is no
    meaningful rotation (< 0.004 s^-1) in the crop — callers hide the panel.
    Never raises.
    """
    try:
        if os.getenv('CALM_AZSHEAR_PANEL_DISABLED', 'false').strip().lower() in ('1', 'true', 'yes'):
            return None
        rt = _get_rotation_grid(ROTATION_TRACK_60MIN_PRODUCT)
        az = _get_rotation_grid(AZSHEAR_02KM_PRODUCT)
        if rt is None or rt['lats'].ndim != 1:
            return None

        half = 0.65  # degrees — ≈130 km box, matches the storm-scale zoom of REF/SRV panels
        rmask = np.abs(rt['lats'] - lat) <= half
        cmask = np.abs(rt['lons'] - lon) <= half
        if not rmask.any() or not cmask.any():
            return None
        lats_c = rt['lats'][rmask]
        lons_c = rt['lons'][cmask]
        grid_c = rt['grid'][np.ix_(rmask, cmask)]
        if not np.isfinite(grid_c).any() or float(np.nanmax(grid_c)) < _PANEL_MASK_FLOOR:
            return None  # nothing meaningful to show — hide rather than render blank

        import matplotlib
        matplotlib.use('Agg')
        import matplotlib.pyplot as plt
        from matplotlib import colors as mcolors

        swath = np.ma.masked_less(np.ma.masked_invalid(grid_c), _PANEL_MASK_FLOOR)
        norm = mcolors.Normalize(vmin=_PANEL_MASK_FLOOR, vmax=_PANEL_VMAX)

        use_cartopy = True
        try:
            import cartopy.crs as ccrs
            from utils.map_features import us_counties
            fig = plt.figure(figsize=(10, 10), facecolor='none')
            crs = ccrs.LambertConformal(central_longitude=lon, central_latitude=lat)
            ax = fig.add_subplot(1, 1, 1, projection=crs)
            ax.set_facecolor('none')
            ax.add_feature(us_counties(), linewidth=0.5)
            tf = {'transform': ccrs.PlateCarree()}
            ax.set_extent([lon - half, lon + half, lat - half, lat + half],
                          crs=ccrs.PlateCarree())
        except Exception:
            use_cartopy = False
            fig, ax = plt.subplots(figsize=(10, 10), facecolor='none')
            ax.set_facecolor('none')
            tf = {}
            ax.set_xlim(lon - half, lon + half)
            ax.set_ylim(lat - half, lat + half)
            ax.set_xlabel('Longitude')
            ax.set_ylabel('Latitude')

        pm = ax.pcolormesh(lons_c, lats_c, swath, cmap='plasma', norm=norm,
                           alpha=0.9, **tf)

        # Outline where rotation is strong RIGHT NOW (instantaneous AzShear).
        if az is not None and az['lats'].ndim == 1:
            armask = np.abs(az['lats'] - lat) <= half
            acmask = np.abs(az['lons'] - lon) <= half
            if armask.any() and acmask.any():
                az_c = az['grid'][np.ix_(armask, acmask)]
                if np.isfinite(az_c).any() and float(np.nanmax(az_c)) >= _PANEL_NOW_CONTOUR:
                    ax.contour(az['lons'][acmask], az['lats'][armask],
                               np.where(np.isfinite(az_c), az_c, 0.0),
                               levels=[_PANEL_NOW_CONTOUR], colors='#00E5FF',
                               linewidths=2.0, **tf)
                    ax.plot([], [], color='#00E5FF', linewidth=2,
                            label='strong rotation now (≥0.008 s⁻¹)')
                    ax.legend(loc='lower right', fontsize=9, framealpha=0.85)

        # Storm anchor
        ax.plot(lon, lat, marker='v', markersize=13, markerfacecolor='none',
                markeredgecolor='white', markeredgewidth=2.5, **tf)
        ax.plot(lon, lat, marker='v', markersize=13, markerfacecolor='none',
                markeredgecolor='black', markeredgewidth=1.0, **tf)

        cb = fig.colorbar(pm, ax=ax, orientation='horizontal', pad=0.04,
                          fraction=0.045, aspect=40)
        cb.set_label('rotation strength — 0–2 km azimuthal shear (s⁻¹), 60-min track',
                     fontsize=10)

        ax.set_title('MRMS Rotation Track — merged multi-radar low-level rotation',
                     fontsize=13, pad=26)
        _valid = rt.get('valid_utc')
        _sub = 'Colored swath = path of rotation over the past 60 min · experimental'
        if _valid:
            _sub += f' · valid {_valid[11:16]}Z'
        ax.text(0.5, 1.006, _sub, transform=ax.transAxes, ha='center', va='bottom',
                fontsize=9.5, color='#666666')

        if persistent_run and persistent_run >= 3:
            ax.text(0.02, 0.975,
                    f'⟳ persistent rotation · {int(persistent_run)} consecutive scans',
                    transform=ax.transAxes, ha='left', va='top', fontsize=11,
                    fontweight='bold', color='white',
                    bbox=dict(boxstyle='round,pad=0.45', facecolor='#7B2D8B',
                              edgecolor='none', alpha=0.92))

        import io as _io
        buf = _io.BytesIO()
        fig.savefig(buf, format='png', dpi=90, bbox_inches='tight', transparent=True)
        plt.close(fig)
        buf.seek(0)
        return buf.read()
    except Exception as exc:
        logger.debug("render_rotation_track_png failed at (%.3f, %.3f): %s", lat, lon, exc)
        try:
            import matplotlib.pyplot as _plt
            _plt.close('all')
        except Exception:
            pass
        return None


# ---------------------------------------------------------------------------
# MRMS reflectivity tiles (2026-07-28) — RainViewer replacement at high zoom
# ---------------------------------------------------------------------------
# RainViewer's tile API hard-stops at z7 (verified: z8+ returns a byte-identical
# "Zoom Level Not Supported" placeholder), so every deeper zoom was an upscaled
# z7 bitmap. MRMS MergedReflectivityQCComposite is 0.01 deg (~1 km) native and
# we already fetch it, so we render our own XYZ tiles by resampling the source
# grid — real detail to ~z11 instead of a stretched image.
#
# The cached grid is quantised to uint8 (0.5 dBZ steps, -32..+95.5 dBZ):
# 24.5 MB instead of 98 MB as float32, which matters because the app container
# runs close to its memory ceiling.

# NOTE: there is deliberately no synchronous "load the grid now" helper here.
# Tiles and status are served from the frame store only; decoding happens in
# the background worker or is donated by the prediction scan. A blocking
# loader used to sit here and cost ~10 s inside page-load requests.

# ── Animation frame store ────────────────────────────────────────────────────
# MRMS S3 keeps every 2-min composite, so a loop IS possible — the constraint is
# that GRIB decode costs ~10 s/frame. Frames are therefore decoded once by a
# background thread and kept zlib-compressed: the quantised grid squeezes ~20x
# (echo covers only ~4% of CONUS), so 10 frames cost ~12 MB, not ~250 MB.
# Decompression is ~30 ms, cheap enough to do per tile render.
_MRMS_FRAME_COUNT = int(os.getenv('CALM_MRMS_FRAMES', '10'))
_MRMS_FRAME_STRIDE = int(os.getenv('CALM_MRMS_FRAME_STRIDE', '1'))  # 2 = every ~4 min
_MRMS_IDLE_STOP_S = 600      # stop decoding when nobody has asked for tiles
_frames = {}                 # stamp -> {'comp', 'shape', geo..., 'valid_utc'}
_frames_lock = threading.Lock()
_frame_thread = None
_frame_last_use = 0.0
_decomp_cache = {}           # stamp -> ndarray (small LRU)
_DECOMP_MAX = 2
_REFL_Q_OFFSET = 32.0    # dBZ = q / 2 - 32
_REFL_Q_SCALE = 2.0
_REFL_MIN_DBZ = 5.0      # below this: transparent
_REFL_MAX_DBZ = 75.0

# NWS-style reflectivity ramp. Interpolated (not banded) on purpose — RainViewer's
# palettised scheme is what makes stretched tiles look stair-stepped.
_REFL_STOPS = [
    (5, '#04e9e7'), (10, '#019ff4'), (15, '#0300f4'), (20, '#02fd02'),
    (25, '#01c501'), (30, '#008e00'), (35, '#fdf802'), (40, '#e5bc00'),
    (45, '#fd9500'), (50, '#fd0000'), (55, '#d40000'), (60, '#bc0000'),
    (65, '#f800fd'), (70, '#9854c6'), (75, '#fdfdfd'),
]
_REFL_LUT = None


def _reflectivity_lut():
    """256-entry RGBA lookup table over _REFL_MIN_DBZ.._REFL_MAX_DBZ."""
    global _REFL_LUT
    if _REFL_LUT is not None:
        return _REFL_LUT
    from matplotlib.colors import LinearSegmentedColormap, to_rgb
    lo, hi = _REFL_MIN_DBZ, _REFL_MAX_DBZ
    anchors = [((d - lo) / (hi - lo), to_rgb(c)) for d, c in _REFL_STOPS]
    cmap = LinearSegmentedColormap.from_list('calm_refl', anchors)
    idx = np.linspace(0.0, 1.0, 256)
    lut = (cmap(idx) * 255).astype(np.uint8)
    # Alpha ramp across the first 8 dBZ so echo edges fade instead of hard-cutting
    dbz = lo + idx * (hi - lo)
    lut[:, 3] = (np.clip((dbz - lo) / 8.0, 0.0, 1.0) * 235).astype(np.uint8)
    _REFL_LUT = lut
    return _REFL_LUT


def _list_recent_frame_keys(limit):
    """Newest-last list of recent composite S3 keys (this hour + previous)."""
    s3 = _s3_client()
    now = datetime.now(timezone.utc)
    keys = []
    for delta in (1, 0):                      # previous hour first, then current
        dt = now - timedelta(hours=delta)
        prefix = (f"CONUS/{MRMS_PRODUCT}/{dt.strftime('%Y%m%d')}/"
                  f"MRMS_{MRMS_PRODUCT}_{dt.strftime('%Y%m%d')}-{dt.strftime('%H')}")
        try:
            resp = s3.list_objects_v2(Bucket=MRMS_BUCKET, Prefix=prefix, MaxKeys=60)
            keys.extend(o['Key'] for o in (resp.get('Contents') or []))
        except Exception as exc:
            logger.debug("frame listing failed (%s): %s", prefix, exc)
    keys.sort()
    if _MRMS_FRAME_STRIDE > 1:
        keys = keys[::-1][::_MRMS_FRAME_STRIDE][::-1]
    return keys[-limit:]


def _pack_frame(lats, lons, dbz, stamp, valid_utc):
    """Quantise + compress a parsed grid into a frame-store entry."""
    if lats.ndim != 1 or lons.ndim != 1 or dbz.ndim != 2:
        return None
    q = np.clip((np.nan_to_num(dbz, nan=-_REFL_Q_OFFSET) + _REFL_Q_OFFSET)
                * _REFL_Q_SCALE, 0, 255).astype(np.uint8)
    import zlib
    return {
        'comp': zlib.compress(q.tobytes(), 1), 'shape': q.shape,
        'lat0': float(lats[0]), 'dlat': float(lats[1] - lats[0]),
        'lon0': float(lons[0]), 'dlon': float(lons[1] - lons[0]),
        'lat_min': float(lats.min()), 'lat_max': float(lats.max()),
        'lon_min': float(lons.min()), 'lon_max': float(lons.max()),
        'valid_utc': valid_utc, 'stamp': stamp,
    }


def offer_scan_grid(lats, lons, dbz, key):
    """Donate the grid the prediction scan just parsed to the frame store.

    The scan decodes this exact product every cycle and used to discard it,
    while the tile path decoded it again (~10 s) — so tiles were paying for
    work that had just been done. Feeding it here keeps the store warm for
    free and means a page load never triggers a GRIB parse. Never raises.
    """
    try:
        stamp = key.rsplit('_', 1)[-1].split('.')[0]
        with _frames_lock:
            if stamp in _frames:
                return
        fr = _pack_frame(lats, lons, dbz, stamp, _key_valid_utc(key))
        if fr is None:
            return
        with _frames_lock:
            _frames[stamp] = fr
            for old in sorted(_frames)[:-_MRMS_FRAME_COUNT]:
                _frames.pop(old, None)
                _decomp_cache.pop(old, None)
        logger.debug("scan donated MRMS frame %s (%d in store)", stamp, len(_frames))
    except Exception as exc:
        logger.debug("offer_scan_grid failed: %s", exc)


def _decode_frame(key):
    """Fetch + decode + quantise + compress one frame. ~10 s. None on failure."""
    try:
        s3 = _s3_client()
        raw = s3.get_object(Bucket=MRMS_BUCKET, Key=key)['Body'].read()
        data = gzip.decompress(raw) if key.endswith('.gz') else raw
        parsed = _parse_grib2_to_grid(data)
        if parsed is None:
            return None
        lats, lons, dbz = parsed
        return _pack_frame(lats, lons, dbz,
                           key.rsplit('_', 1)[-1].split('.')[0], _key_valid_utc(key))
    except Exception as exc:
        logger.debug("frame decode failed (%s): %s", key, exc)
        return None


def _frame_worker():
    """Keep the newest _MRMS_FRAME_COUNT frames decoded. Idles (no S3, no CPU)
    when nobody has requested tiles for _MRMS_IDLE_STOP_S."""
    global _frame_thread
    while True:
        try:
            if time.time() - _frame_last_use > _MRMS_IDLE_STOP_S:
                with _frames_lock:
                    _frames.clear()
                    _decomp_cache.clear()
                    _frame_thread = None
                logger.info("MRMS frame prefetcher idle — stopped")
                return
            keys = _list_recent_frame_keys(_MRMS_FRAME_COUNT)
            wanted = {k.rsplit('_', 1)[-1].split('.')[0]: k for k in keys}
            with _frames_lock:
                have = set(_frames)
            # newest first so the loop becomes usable from the live end
            for stamp in sorted(set(wanted) - have, reverse=True):
                if time.time() - _frame_last_use > _MRMS_IDLE_STOP_S:
                    break
                fr = _decode_frame(wanted[stamp])
                if fr is None:
                    continue
                with _frames_lock:
                    _frames[stamp] = fr
                    for old in sorted(set(_frames) - set(wanted)):
                        _frames.pop(old, None)
                        _decomp_cache.pop(old, None)
                logger.info("MRMS frame %s decoded (%d in store, %.1f MB)",
                            stamp, len(_frames),
                            sum(len(f['comp']) for f in _frames.values()) / 1e6)
            time.sleep(45)
        except Exception as exc:
            logger.debug("frame worker error: %s", exc)
            time.sleep(60)


def _touch_frames():
    """Mark tiles as in use and make sure the prefetcher is running."""
    global _frame_thread, _frame_last_use
    _frame_last_use = time.time()
    if _frame_thread is None:
        with _frames_lock:
            if _frame_thread is None:
                _frame_thread = threading.Thread(target=_frame_worker,
                                                 name='mrms-frames', daemon=True)
                _frame_thread.start()


def newest_frame_stamp():
    """Stamp of the newest decoded frame, or None. Non-blocking."""
    with _frames_lock:
        stamps = sorted(_frames)
    return stamps[-1] if stamps else None


def get_frame_list():
    """[{'stamp', 'valid_utc'}] oldest->newest for the animation loop."""
    _touch_frames()
    with _frames_lock:
        return [{'stamp': s, 'valid_utc': _frames[s].get('valid_utc')}
                for s in sorted(_frames)]


def _frame_array(stamp):
    """Decompressed grid for a stamp (small LRU), or None."""
    with _frames_lock:
        if stamp in _decomp_cache:
            return _decomp_cache[stamp], _frames.get(stamp)
        fr = _frames.get(stamp)
    if fr is None:
        return None, None
    import zlib
    arr = np.frombuffer(zlib.decompress(fr['comp']), dtype=np.uint8).reshape(fr['shape'])
    with _frames_lock:
        _decomp_cache[stamp] = arr
        while len(_decomp_cache) > _DECOMP_MAX:
            _decomp_cache.pop(next(iter(_decomp_cache)))
    return arr, fr


def reflectivity_status():
    """{'available': bool, 'valid_utc': str|None, 'frames_ready': int}.

    NON-BLOCKING by contract: this runs on page load, so it must never trigger
    a GRIB decode (~10 s). It reports what the frame store already holds and
    kicks the background worker; the client stays on RainViewer and upgrades
    to MRMS on a later poll once a frame is ready. Never raises.
    """
    try:
        if os.getenv('CALM_MRMS_TILES_DISABLED', 'false').strip().lower() in ('1', 'true', 'yes'):
            return {'available': False, 'reason': 'disabled'}
        _touch_frames()          # start/refresh the background decoder
        with _frames_lock:
            stamps = sorted(_frames)
            newest = _frames[stamps[-1]] if stamps else None
        if newest is None:
            return {'available': False, 'reason': 'warming', 'frames_ready': 0}
        return {'available': True, 'valid_utc': newest.get('valid_utc'),
                'frames_ready': len(stamps)}
    except Exception:
        return {'available': False, 'reason': 'error'}


def render_reflectivity_tile(z, x, y, size=512, stamp=None):
    """Render one XYZ tile from the MRMS composite.

    Bilinear-resamples the source grid onto the tile's Web Mercator pixel grid,
    so detail comes from the data rather than from upscaling a rendered image.
    `stamp` selects an animation frame ('YYYYMMDD-HHMMSS'); omitted = latest.
    Returns (png_bytes, valid_utc) or (None, None) — None means "no data here",
    and callers should serve a transparent tile. Never raises.
    Kill switch: CALM_MRMS_TILES_DISABLED=true.
    """
    try:
        if os.getenv('CALM_MRMS_TILES_DISABLED', 'false').strip().lower() in ('1', 'true', 'yes'):
            return None, None
        _touch_frames()
        if not stamp:
            # "live" = newest frame in the store. Never decode inline: a tile
            # request must not block a page load on a ~10 s GRIB parse.
            with _frames_lock:
                stamps = sorted(_frames)
            if not stamps:
                return None, None
            stamp = stamps[-1]
        arr, fr = _frame_array(stamp)
        if arr is None:
            return None, None
        g = dict(fr)
        g['q'] = arr

        n = 2.0 ** z
        # Pixel-centre coordinates in tile space -> lon/lat (inverse Mercator)
        px = x + (np.arange(size, dtype=np.float64) + 0.5) / size
        py = y + (np.arange(size, dtype=np.float64) + 0.5) / size
        lon = px / n * 360.0 - 180.0
        lat = np.degrees(np.arctan(np.sinh(np.pi * (1.0 - 2.0 * py / n))))

        if (lon.max() < g['lon_min'] or lon.min() > g['lon_max'] or
                lat.max() < g['lat_min'] or lat.min() > g['lat_max']):
            return None, g.get('valid_utc')          # tile is entirely off-grid

        rows = (lat - g['lat0']) / g['dlat']         # sign-agnostic: works for
        cols = (lon - g['lon0']) / g['dlon']         # ascending or descending axes

        from scipy.ndimage import map_coordinates
        coords = np.empty((2, size, size), dtype=np.float32)
        coords[0] = rows[:, None]
        coords[1] = cols[None, :]
        # cval=0 -> quantised -32 dBZ outside the grid, i.e. transparent
        qi = map_coordinates(g['q'], coords, order=1, mode='constant', cval=0,
                             output=np.float32)
        dbz = qi / _REFL_Q_SCALE - _REFL_Q_OFFSET
        if float(dbz.max()) < _REFL_MIN_DBZ:
            return None, g.get('valid_utc')          # nothing to draw

        idx = np.clip((dbz - _REFL_MIN_DBZ) / (_REFL_MAX_DBZ - _REFL_MIN_DBZ) * 255.0,
                      0, 255).astype(np.uint8)

        # Emit an 8-bit palette PNG straight from the LUT indices. The LUT is
        # exactly 256 entries, so this is lossless — and ~3x smaller than the
        # expanded RGBA image (≈50 KB vs ≈160 KB per tile), which matters on
        # mobile. Per-index alpha rides in the PNG tRNS chunk.
        lut = _reflectivity_lut()
        from PIL import Image
        import io as _io
        im = Image.fromarray(idx, mode='P')
        im.putpalette(lut[:, :3].reshape(-1).tolist())
        buf = _io.BytesIO()
        im.save(buf, format='PNG', optimize=True,
                transparency=bytes(lut[:, 3].tolist()))
        return buf.getvalue(), g.get('valid_utc')
    except Exception as exc:
        logger.debug("render_reflectivity_tile(%s/%s/%s) failed: %s", z, x, y, exc)
        return None, None


# ---------------------------------------------------------------------------
# CONUS rotation-track map overlay (2026-07-28)
# ---------------------------------------------------------------------------
# Renders the cached RotationTrack60 grid as a transparent RGBA PNG for a
# Leaflet imageOverlay on the live map. No matplotlib figure machinery — the
# colormap is applied directly to the array, so a CONUS render takes ~100 ms.

_overlay_cache = {'ts': 0.0, 'png': None, 'bounds': None, 'valid_utc': None}
_overlay_lock = threading.Lock()
_OVERLAY_TTL = 120
_OVERLAY_MASK_FLOOR = 0.005   # match the per-storm panel display floor
_OVERLAY_VMAX = 0.020


def render_conus_rotation_overlay():
    """(png_bytes, bounds, valid_utc) for the 60-min rotation-track swath, or
    (None, None, None). bounds = [[lat_s, lon_w], [lat_n, lon_e]] for Leaflet.
    Never raises. Kill switch: CALM_AZSHEAR_DISABLED (no grids -> no overlay)."""
    try:
        now = time.time()
        if _overlay_cache['png'] is not None and (now - _overlay_cache['ts']) < _OVERLAY_TTL:
            return _overlay_cache['png'], _overlay_cache['bounds'], _overlay_cache['valid_utc']
        with _overlay_lock:
            now = time.time()
            if _overlay_cache['png'] is not None and (now - _overlay_cache['ts']) < _OVERLAY_TTL:
                return _overlay_cache['png'], _overlay_cache['bounds'], _overlay_cache['valid_utc']

            entry = _get_rotation_grid(ROTATION_TRACK_60MIN_PRODUCT)
            if entry is None or entry['lats'].ndim != 1:
                return None, None, None
            lats, lons, grid = entry['lats'], entry['lons'], entry['grid']

            from matplotlib import colormaps, colors as mcolors
            norm = mcolors.Normalize(vmin=_OVERLAY_MASK_FLOOR, vmax=_OVERLAY_VMAX)
            vals = np.where(np.isfinite(grid), grid, 0.0)
            rgba = (colormaps['plasma'](norm(vals)) * 255).astype(np.uint8)
            rgba[..., 3] = np.where(vals >= _OVERLAY_MASK_FLOOR, 215, 0)  # transparent below floor

            # Leaflet imageOverlay expects north-up top row; MRMS lats are
            # already descending (north first), so row order is correct as-is.
            from PIL import Image
            import io as _io
            buf = _io.BytesIO()
            Image.fromarray(rgba, mode='RGBA').save(buf, format='PNG', optimize=True)
            png = buf.getvalue()
            bounds = [[float(lats.min()), float(lons.min())],
                      [float(lats.max()), float(lons.max())]]
            _overlay_cache.update({'ts': time.time(), 'png': png, 'bounds': bounds,
                                   'valid_utc': entry.get('valid_utc')})
            logger.info("Rotation overlay rendered: %.0f KB", len(png) / 1024)
            return png, bounds, _overlay_cache['valid_utc']
    except Exception as exc:
        logger.debug("render_conus_rotation_overlay failed: %s", exc)
        return None, None, None


# ---------------------------------------------------------------------------
# Cluster extraction
# ---------------------------------------------------------------------------

def _find_storm_clusters(lats, lons, dbz, min_dbz=40.0, min_pixels=10, max_clusters=60):
    """
    Find contiguous ≥ min_dbz storm clusters in the MRMS grid.

    Downsamples by 5× first (~0.01° → ~0.05°, ≈ 5-6 km/pixel) so that
    scipy.ndimage.label runs on ~700×1400 rather than 3500×7000.

    Returns a list of dicts {name, lat, lon, mrms_confirmed, priority}, sorted
    by max_dbz descending.
    """
    from scipy.ndimage import label, find_objects

    # ── Build 2-D lat/lon arrays ─────────────────────────────────────────────
    if lats.ndim == 1 and lons.ndim == 1 and dbz.ndim == 2:
        # Regular grid: broadcast to full 2-D shape
        lat2d = np.broadcast_to(lats[:, None], dbz.shape).copy()
        lon2d = np.broadcast_to(lons[None, :], dbz.shape).copy()
    elif lats.ndim == 2 and lons.ndim == 2:
        lat2d, lon2d = lats, lons
    else:
        logger.warning("MRMS: unexpected coordinate shape lats=%s lons=%s dbz=%s",
                       lats.shape, lons.shape, dbz.shape)
        return []

    # ── Downsample 5× ────────────────────────────────────────────────────────
    step = 5
    dbz_ds = dbz[::step, ::step]
    lat_ds = lat2d[::step, ::step]
    lon_ds = lon2d[::step, ::step]

    # ── CONUS mask ────────────────────────────────────────────────────────────
    conus = (
        (lat_ds >= _LAT_LO) & (lat_ds <= _LAT_HI) &
        (lon_ds >= _LON_LO) & (lon_ds <= _LON_HI)
    )

    storm_mask = (dbz_ds >= min_dbz) & conus & np.isfinite(dbz_ds)

    labeled, num_features = label(storm_mask)
    if num_features == 0:
        logger.info("MRMS: no storm clusters found above %.0f dBZ", min_dbz)
        return []

    clusters = []
    for i, slc in enumerate(find_objects(labeled)):
        if slc is None:
            continue
        cell_mask = labeled[slc] == (i + 1)
        if cell_mask.sum() < min_pixels:
            continue

        cell_dbz = dbz_ds[slc][cell_mask]
        cell_lat = lat_ds[slc][cell_mask]
        cell_lon = lon_ds[slc][cell_mask]

        max_dbz = float(np.nanmax(cell_dbz))
        # Weighted centroid: weight toward highest-dBZ core
        weights = np.maximum(cell_dbz - min_dbz, 0)
        if weights.sum() == 0:
            weights = np.ones_like(cell_dbz)
        centroid_lat = float(np.average(cell_lat, weights=weights))
        centroid_lon = float(np.average(cell_lon, weights=weights))

        clusters.append({'lat': centroid_lat, 'lon': centroid_lon, 'max_dbz': max_dbz})

    clusters.sort(key=lambda c: c['max_dbz'], reverse=True)
    clusters = clusters[:max_clusters]

    # ── Convert to scan-area dicts (land only) ───────────────────────────────
    from utils.geometry import is_over_land
    result = []
    skipped = 0
    for c in clusters:
        if not is_over_land(c['lat'], c['lon']):
            skipped += 1
            continue
        idx = len(result) + 1
        priority = min(10, max(5, int((c['max_dbz'] - 40) / 5) + 5))
        result.append({
            'name': f"MRMS Cell {idx} ({c['max_dbz']:.0f} dBZ)",
            'lat': round(c['lat'], 4),
            'lon': round(c['lon'], 4),
            'mrms_confirmed': True,
            'priority': priority,
        })

    if skipped:
        logger.info("MRMS: dropped %d ocean/water cluster(s)", skipped)
    return result


# ---------------------------------------------------------------------------
# Public API
# ---------------------------------------------------------------------------

def get_conus_storm_centroids(max_clusters=50):
    """
    Return list of CONUS storm cluster centroids from the latest MRMS composite.
    Each entry: {name, lat, lon, mrms_confirmed=True, priority}.

    Returns an empty list if MRMS shows no significant echoes.
    Returns None if the fetch or parse failed (caller should fall back to city list).
    Caches the result for MRMS_TTL seconds to avoid redundant S3 fetches.
    """
    global _mrms_cache
    now = time.time()
    with _mrms_lock:
        if (_mrms_cache['centroids'] is not None
                and (now - _mrms_cache['ts']) < MRMS_TTL):
            logger.debug("MRMS cache hit: %d clusters", len(_mrms_cache['centroids']))
            return _mrms_cache['centroids']

    try:
        t0 = time.time()
        grib2_bytes = _fetch_latest_grib2_bytes()
        if grib2_bytes is None:
            logger.warning("MRMS: S3 fetch returned nothing — falling back to city list")
            return None

        parsed = _parse_grib2_to_grid(grib2_bytes)
        if parsed is None:
            logger.warning("MRMS: GRIB2 parse returned nothing — falling back to city list")
            return None

        lats, lons, dbz = parsed
        # Hand the freshly-parsed grid to the tile frame store before we drop
        # it — same product, already decoded, so tiles get a warm cache free.
        try:
            _key = _fetch_latest_grib2_bytes.last_key  # set by the fetch above
        except AttributeError:
            _key = None
        if _key:
            offer_scan_grid(lats, lons, dbz, _key)
        centroids = _find_storm_clusters(lats, lons, dbz, max_clusters=max_clusters)
        elapsed = time.time() - t0
        logger.info("MRMS pre-scan complete: %d storm clusters in %.1f s", len(centroids), elapsed)

        with _mrms_lock:
            _mrms_cache = {'centroids': centroids, 'ts': time.time()}

        return centroids

    except Exception as exc:
        logger.warning("MRMS pre-scan failed: %s", exc, exc_info=True)
        return None
