"""
nexrad_fetcher.py — Shared NEXRAD Level 3 fetch utilities.
No Flask dependency; importable by both app.py and models/tornado_ai.py.
"""
import ctypes
import hashlib
import io
import math
import os
import re
import time
import logging
import threading
from collections import OrderedDict

import requests

logger = logging.getLogger(__name__)

# Knots per meter-per-second.  Level 3 products are NOT uniform in velocity
# units: legacy products (N0S, product 56) decode in knots, digital products
# (N0U/N0V, product 99) decode in m/s.
KT_PER_MS = 1.94384

RADAR_TENSOR_CHANNELS = [
    'reflectivity',
    'velocity_inbound',
    'velocity_outbound',
    'spectrum_width',
    'zdr',
    'cc',
    'kdp',
]


def _resize_array(arr, size: int):
    """Resize a 2D float array with bilinear interpolation."""
    import numpy as np
    from PIL import Image

    if arr is None:
        return None
    clean = np.nan_to_num(np.asarray(arr, dtype=np.float32), nan=0.0, posinf=0.0, neginf=0.0)
    img = Image.fromarray(clean)
    img = img.resize((size, size), Image.BILINEAR)
    return np.asarray(img, dtype=np.float32)


def _norm(arr, vmin: float, vmax: float):
    """Normalize a physical radar field to [0, 1]."""
    import numpy as np

    clean = np.nan_to_num(np.asarray(arr, dtype=np.float32), nan=0.0, posinf=vmax, neginf=vmin)
    clipped = np.clip(clean, vmin, vmax)
    if vmax <= vmin:
        return np.zeros_like(clipped, dtype=np.float32)
    return ((clipped - vmin) / (vmax - vmin)).astype(np.float32)


def estimate_beam_height_m(range_km: float, elevation_deg: float = 0.5) -> float:
    """Estimate radar beam centerline height above radar level.

    Uses the standard 4/3-earth-radius approximation. This is not terrain
    corrected, but it is good enough to distinguish low, mid, and overshooting
    scans for quality control.
    """
    earth_radius_m = 6371000.0
    k = 4.0 / 3.0
    r = max(0.0, float(range_km)) * 1000.0
    elev = math.radians(float(elevation_deg))
    height = math.sqrt(r * r + (k * earth_radius_m) ** 2 + 2 * r * k * earth_radius_m * math.sin(elev)) - k * earth_radius_m
    return float(max(0.0, height))

# ---------------------------------------------------------------------------
# Station lookup (cached)
# ---------------------------------------------------------------------------
_stations_cache = {'data': None, 'ts': 0}
_stations_lock = threading.Lock()
STATIONS_TTL = 3600  # 1 hour


def get_nexrad_stations():
    """Return list of NEXRAD WSR-88D radar stations {id, lat, lon} from NWS API (cached 1 h).
    Excludes TDWR so only sites with Level III data in AWS are returned."""
    global _stations_cache
    now = time.time()
    with _stations_lock:
        if _stations_cache['data'] is None or (now - _stations_cache['ts']) > STATIONS_TTL:
            try:
                r = requests.get(
                    "https://api.weather.gov/radar/stations",
                    headers={"User-Agent": "CALM-Tornado/1.0"},
                    timeout=10,
                )
                r.raise_for_status()
                data = r.json()
                stations = []
                for f in data.get('features', []):
                    props = f.get('properties') or {}
                    coords = f.get('geometry', {}).get('coordinates')
                    sid = props.get('id')
                    if not coords or not sid:
                        continue
                    stype = props.get('stationType', '')
                    if stype != 'WSR-88D' and not (sid.startswith('K') and len(sid) == 4):
                        continue
                    stations.append({'id': sid, 'lon': float(coords[0]), 'lat': float(coords[1])})
                _stations_cache = {'data': stations, 'ts': now}
            except Exception as e:
                logger.warning("Failed to fetch NWS radar stations: %s", e)
                return []
        return _stations_cache['data'] or []


def _haversine_km(lat1, lon1, lat2, lon2):
    R = 6371
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def get_nearest_nexrad_sites(lat, lon, n=3):
    """Return up to n nearest NEXRAD WSR-88D site ids sorted by great-circle distance."""
    stations = get_nexrad_stations()
    if not stations:
        return []
    lat, lon = float(lat), float(lon)
    sorted_stations = sorted(stations, key=lambda s: _haversine_km(lat, lon, s['lat'], s['lon']))
    return [s['id'] for s in sorted_stations[:n]]


def get_nearest_nexrad_site_info(lat, lon, n=3):
    """Return nearest NEXRAD site dicts with distance_km attached."""
    stations = get_nexrad_stations()
    if not stations:
        return []
    lat, lon = float(lat), float(lon)
    rows = []
    for s in stations:
        d = _haversine_km(lat, lon, s['lat'], s['lon'])
        row = dict(s)
        row['distance_km'] = float(d)
        rows.append(row)
    return sorted(rows, key=lambda s: s['distance_km'])[:n]


# ---------------------------------------------------------------------------
# S3 byte fetch
# ---------------------------------------------------------------------------

# Scan-level cache: avoids re-fetching the same NEXRAD product from S3 multiple
# times within a single scan cycle (echo check + TorNet + Vrot all need N0Q/N0S).
# TTL = 300 s (5 min) — matches typical NEXRAD scan cadence.
import time as _time
_l3_cache: dict = {}
_L3_CACHE_TTL = 300  # seconds
# The cache had NO eviction path: entries were written on success and the TTL
# was only consulted on read, so raw L3 bodies accumulated for the process
# lifetime as the scan visited new geography.
_L3_CACHE_MAX = int(os.getenv('CALM_L3_CACHE_MAX', '400'))
# Misses were never recorded, so structurally-doomed lookups (see below) re-ran
# their full ~42-call S3 sweep for every area, every scan. A short negative TTL
# collapses that to one sweep per product per cycle.
_L3_NEG_TTL = int(os.getenv('CALM_L3_NEG_TTL', '120'))
_l3_miss_cache: dict = {}


def _l3_cache_store(key, value):
    """Insert and bound the L3 body cache (oldest-first eviction)."""
    _l3_cache[key] = value
    if len(_l3_cache) > _L3_CACHE_MAX:
        _now = _time.monotonic()
        for _k in [k for k, v in list(_l3_cache.items()) if (_now - v[0]) > _L3_CACHE_TTL]:
            _l3_cache.pop(_k, None)
        if len(_l3_cache) > _L3_CACHE_MAX:
            for _k, _ in sorted(_l3_cache.items(), key=lambda kv: kv[1][0])[
                    :len(_l3_cache) - _L3_CACHE_MAX]:
                _l3_cache.pop(_k, None)

def fetch_nexrad_l3_bytes(site_ids: list, product: str, now) -> tuple:
    """Fetch the most recent Level 3 scan from the unidata-nexrad-level3 S3 bucket.

    Args:
        site_ids: Ordered list of NEXRAD site ids to try (e.g. ['KTBW', 'KTLH']).
        product:  L3 product code, e.g. 'N0B', 'N0Q', 'N0S', 'N0U'.
        now:      datetime with tzinfo=UTC representing the current time.

    Returns:
        (raw_bytes, site_id) on success, or (None, None) on failure.
    """
    # Check scan-level cache first
    _cache_key = (tuple(site_ids), product)
    _cached = _l3_cache.get(_cache_key)
    if _cached and (_time.monotonic() - _cached[0]) < _L3_CACHE_TTL:
        return _cached[1], _cached[2]
    _missed = _l3_miss_cache.get(_cache_key)
    if _missed is not None and (_time.monotonic() - _missed) < _L3_NEG_TTL:
        return None, None

    from datetime import timedelta
    try:
        import boto3
        from botocore.client import Config
        import botocore
        s3 = boto3.client(
            's3',
            config=Config(
                signature_version=botocore.UNSIGNED,
                user_agent_extra='CALM-Tornado/1.0',
                connect_timeout=5,
                read_timeout=10,
                retries={'max_attempts': 1},
            ),
            region_name='us-east-1',
        )
    except ImportError:
        logger.warning("boto3 not available — cannot fetch NEXRAD L3 from S3")
        return None, None

    bucket = 'unidata-nexrad-level3'

    for site_id in site_ids:
        site_3 = site_id if len(site_id) == 3 else (site_id[1:] if site_id.startswith('K') else site_id[:3])
        # Only the 3-char spelling exists in this bucket (keys look like
        # 'TLX_N0B_...'). The 4-char form ('KTLX_...') was verified to return
        # KeyCount 0 for every site tested, so trying it doubled the listing
        # cost of every lookup for nothing.
        stations_to_try = [s for s in (site_3,) if s]

        # Hour-based listing (last 5 hours to account for S3 ingestion lag)
        objs = []
        for station in stations_to_try:
            for delta_h in range(0, 5):
                t = now - timedelta(hours=delta_h)
                prefix = f'{station}_{product}_{t.year}_{t.month:02d}_{t.day:02d}_{t.hour:02d}_'
                try:
                    pag = s3.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=50)
                    objs.extend(pag.get('Contents') or [])
                except Exception:
                    pass
                # Hours are listed newest first and only the newest key is
                # used, so older hours cannot change the answer.
                if objs:
                    break

        if objs:
            try:
                latest = max(objs, key=lambda x: x['Key'])
                body = s3.get_object(Bucket=bucket, Key=latest['Key'])['Body'].read()
                _l3_cache_store(_cache_key, (_time.monotonic(), body, site_id))
                return body, site_id
            except Exception as e:
                logger.debug("NEXRAD S3 get %s/%s: %s", site_id, product, e)

        # Day-level fallback (station may have been down for several hours)
        for station in stations_to_try:
            yesterday_dt = now - timedelta(days=1)
            for (y, m, d) in ((now.year, now.month, now.day),
                              (yesterday_dt.year, yesterday_dt.month, yesterday_dt.day)):
                prefix = f'{station}_{product}_{y}_{m:02d}_{d:02d}_'
                try:
                    pag = s3.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=200)
                    day_objs = pag.get('Contents') or []
                    while pag.get('NextContinuationToken') and len(day_objs) < 500:
                        pag = s3.list_objects_v2(
                            Bucket=bucket, Prefix=prefix, MaxKeys=200,
                            ContinuationToken=pag['NextContinuationToken'],
                        )
                        day_objs.extend(pag.get('Contents') or [])
                    if day_objs:
                        latest = max(day_objs, key=lambda x: x['Key'])
                        body = s3.get_object(Bucket=bucket, Key=latest['Key'])['Body'].read()
                        _l3_cache_store(_cache_key, (_time.monotonic(), body, site_id))
                        return body, site_id
                except Exception:
                    pass

    # Remember the miss. Some (site, product) pairs can never succeed — e.g.
    # N0Q is not published in this bucket at all — and without this the full
    # listing sweep re-ran for every area on every scan.
    _l3_miss_cache[_cache_key] = _time.monotonic()
    if len(_l3_miss_cache) > 2000:
        _now = _time.monotonic()
        for _k in [k for k, t in list(_l3_miss_cache.items()) if (_now - t) > _L3_NEG_TTL]:
            _l3_miss_cache.pop(_k, None)
    logger.debug("NEXRAD S3: no data for sites=%s product=%s", site_ids, product)
    return None, None


# ---------------------------------------------------------------------------
# Parse L3 bytes → uniform float32 grid
# ---------------------------------------------------------------------------

# Triangulating a radar file takes 1-3 s of CPU and holds the GIL, so extra
# threads do not help. The triangulation depends only on the file, not on the
# box being drawn, so scan points that share a radar reuse it. It covers the
# whole file on purpose: cropping to the box first is faster but changes the
# grid wherever echoes are sparse, which would change scores.
_L3_INTERP_CACHE_MAX = int(os.getenv('CALM_L3_INTERP_CACHE_MAX', '6'))
_l3_interp_cache: OrderedDict = OrderedDict()
_l3_interp_lock = threading.Lock()
# Each build needs a few hundred MB while it runs, and the GIL keeps parallel
# builds from finishing sooner, so running many at once only costs memory.
_L3_BUILD_SLOTS = threading.BoundedSemaphore(max(1, int(os.getenv('CALM_L3_BUILD_SLOTS', '1'))))


class _L3InterpEntry:
    __slots__ = ('lock', 'ready', 'interp')

    def __init__(self):
        self.lock = threading.Lock()
        self.ready = False
        self.interp = None


def clear_l3_interp_cache():
    """Free the cached triangulations (tens of MB each)."""
    with _l3_interp_lock:
        _l3_interp_cache.clear()
    # glibc keeps freed memory for reuse unless asked to hand it back.
    try:
        ctypes.CDLL(None).malloc_trim(0)
    except (AttributeError, OSError):
        pass


def _build_l3_interpolator(level3_bytes: bytes):
    """Return an interpolator over every valid gate in the file.

    None means the file has no data block; False means too few valid gates.
    """
    import numpy as np
    from metpy.io import Level3File
    from metpy.calc import azimuth_range_to_lat_lon
    from metpy.units import units
    from scipy.interpolate import LinearNDInterpolator

    l3 = Level3File(io.BytesIO(level3_bytes))
    if not getattr(l3, 'sym_block', None) or not l3.sym_block:
        return None

    datadict = l3.sym_block[0][0]
    data = l3.map_data(datadict['data'])

    # ── Unit normalization (mirrors compute_vrot) ───────────────────────
    # N0S (product 56, Storm-Relative Mean Radial Velocity) is decoded by
    # MetPy's LegacyMapper whose threshold table is in KNOTS per the Level 3
    # ICD; N0U/N0V (product 99 family) use DigitalVelMapper and decode in
    # m/s.  Callers (build_nexrad_radar_tensor, download_radar_image)
    # normalize velocity by 30 m/s, so an unconverted N0S field ran ~1.94x
    # hot and saturated the channel.  Product 56 is the only knots-decoded
    # product routed through here, so keying on prod_code is safe for
    # reflectivity/CC/ZDR/KDP callers.
    prod_code = getattr(getattr(l3, 'prod_desc', None), 'prod_code', None)
    if prod_code == 56:
        data = np.asarray(data, dtype=np.float32) / KT_PER_MS

    az = units.Quantity(
        np.array(datadict['start_az'] + [datadict['end_az'][-1]]), 'degrees'
    )
    rng = units.Quantity(
        np.linspace(0, l3.max_range, data.shape[-1] + 1), 'kilometers'
    )
    # azimuth_range_to_lat_lon returns corner coords (N_az+1, N_rng+1);
    # data is (N_az, N_rng), so trim to match before flattening.
    xlocs, ylocs = azimuth_range_to_lat_lon(az, rng, l3.lon, l3.lat)
    xlocs = np.asarray(xlocs, dtype=float)
    ylocs = np.asarray(ylocs, dtype=float)
    naz, nrng = data.shape[0], data.shape[-1]
    lons_flat = xlocs[:naz, :nrng].ravel()
    lats_flat = ylocs[:naz, :nrng].ravel()
    vals_flat = np.asarray(data, dtype=np.float32).ravel()

    valid = ~np.isnan(vals_flat)
    if valid.sum() < 10:
        return False
    return LinearNDInterpolator(
        np.stack([lons_flat[valid], lats_flat[valid]], axis=1),
        vals_flat[valid],
        fill_value=0.0,
    )


def nexrad_l3_to_array(level3_bytes: bytes, center_lat: float, center_lon: float, size: int = 224):
    """Parse a Level3File and interpolate onto a uniform (size × size) lat/lon grid.

    The output grid is centered on (center_lat, center_lon) with a ±0.5° radius.
    Values outside the radar beam or fill values become 0.

    Returns:
        np.ndarray of shape (size, size) and dtype float32, or None on failure.
    """
    try:
        import numpy as np

        key = hashlib.sha1(level3_bytes).digest()
        with _l3_interp_lock:
            entry = _l3_interp_cache.get(key)
            if entry is None:
                entry = _l3_interp_cache[key] = _L3InterpEntry()
            _l3_interp_cache.move_to_end(key)
            while len(_l3_interp_cache) > max(1, _L3_INTERP_CACHE_MAX):
                _l3_interp_cache.popitem(last=False)

        half = 0.5
        grid_lons = np.linspace(center_lon - half, center_lon + half, size)
        grid_lats = np.linspace(center_lat - half, center_lat + half, size)
        glon2d, glat2d = np.meshgrid(grid_lons, grid_lats)

        # One thread builds; the others wait for it instead of repeating it.
        with entry.lock:
            if not entry.ready:
                with _L3_BUILD_SLOTS:
                    entry.interp = _build_l3_interpolator(level3_bytes)
                entry.ready = True
            if entry.interp is None:
                return None
            if entry.interp is False:
                return np.zeros((size, size), np.float32)
            result = entry.interp(
                np.stack([glon2d.ravel(), glat2d.ravel()], axis=1)
            ).reshape(size, size).astype(np.float32)

        return np.nan_to_num(result, nan=0.0)

    except Exception as e:
        logger.warning("nexrad_l3_to_array failed: %s", e)
        return None


def model_velocity_products() -> tuple:
    """Velocity product preference for MODEL input tensors.

    The radar CNN (TorNet branch + legacy dual-branch) was trained on raw
    Level 2 base radial velocity (TorNet 'VEL', ±60 m/s, continuous).  Serving
    N0S first fed it Storm-Relative Mean Radial Velocity instead — base
    velocity MINUS storm motion (a 10–25 m/s field shift on severe days, i.e.
    most of the ±30 m/s normalization window) quantized to 16 legacy data
    levels.  N0G is the super-res digital BASE velocity product — the velocity
    sibling of the N0B reflectivity already used here: same physical field as
    training, 256 data levels, native m/s (2026-08-15 fix).

    Bucket reality check (2026-08-15, unidata-nexrad-level3): N0U and N0V have
    ZERO keys — exactly like N0Q — so the old ('N0S','N0U','N0V') chain meant
    every model tensor ever built used storm-relative N0S.  N0G publishes at
    the same cadence as N0B/N0S.  N0U/N0V stay as middle fallbacks in case
    feed contents change.

    Scope: model tensors only.  compute_vrot and the SRV imagery endpoint keep
    their own N0S-first order — storm-relative is the operationally correct
    field for couplet detection and human display.

    Rollback: CALM_MODEL_VEL_SRM_FIRST=true restores the legacy N0S-first
    order (then `docker compose up -d app`).
    """
    if os.getenv('CALM_MODEL_VEL_SRM_FIRST', 'false').strip().lower() in ('1', 'true', 'yes'):
        return ('N0S', 'N0G', 'N0U', 'N0V')
    return ('N0G', 'N0U', 'N0V', 'N0S')


def build_nexrad_radar_tensor(lat: float, lon: float, now, size: int = 224,
                              site_ids: list | None = None) -> dict | None:
    """Build a canonical NEXRAD-derived radar tensor and metadata contract.

    The returned object preserves physical fields separately and also exposes
    a TorNet-compatible 3-channel tensor:

    - channel 0: reflectivity normalized from -20..60 dBZ
    - channel 1: positive radial/SRV velocity normalized by 30 m/s
    - channel 2: negative radial/SRV velocity sign-flipped and normalized by 30 m/s

    Optional polarimetric/quality fields are included when Level III products
    are available; otherwise they are zero arrays and marked unavailable.
    RainViewer should remain a display layer. This contract is the model-input
    path for TorNet-aligned inference.
    """
    try:
        import numpy as np
    except ImportError:
        return None

    lat = float(lat)
    lon = float(lon)
    sites = site_ids or get_nearest_nexrad_sites(lat, lon, n=3)
    if not sites:
        return None

    site_info = get_nearest_nexrad_site_info(lat, lon, n=3)
    site_meta = next((s for s in site_info if s.get('id') in sites), site_info[0] if site_info else {})
    primary_site = site_meta.get('id') or sites[0]
    range_km = float(site_meta.get('distance_km') or 0.0)
    elevation_deg = 0.5
    beam_height_m = estimate_beam_height_m(range_km, elevation_deg)

    # N0B first: N0Q was verified to have ZERO keys in unidata-nexrad-level3 for
    # every site tested, so leading with it spent a full ~15-call listing sweep
    # to guarantee a miss on every single lookup.
    product_plan = {
        'reflectivity': ('N0B', 'N0Q'),
        'velocity': model_velocity_products(),
    }
    # The deployed model declares input_shape [120,120,2] (see
    # models/saved/tornet_radar_*_meta.json), so preprocess_l3_for_tornet takes
    # the 2-channel branch and slices arr[:, :, :2] — spectrum width, ZDR, CC
    # and KDP were fetched (8 extra S3 lookups) and Delaunay-interpolated
    # (~1-3 s each) purely to fill a tensor nothing reads. Re-enable with
    # CALM_RADAR_EXTRA_FIELDS=1 if a >2-channel model is ever deployed.
    if os.getenv('CALM_RADAR_EXTRA_FIELDS', '0').strip().lower() in ('1', 'true', 'yes'):
        product_plan.update({
            'spectrum_width': ('N0W', 'N1W'),
            'zdr': ('N0X', 'N1X'),
            'cc': ('N0C', 'N1C'),
            'kdp': ('N0K', 'N1K'),
        })

    raw_fields = {}
    products_used = {}
    sites_used = {}
    availability = {}

    for field, products in product_plan.items():
        arr = None
        found_product = None
        found_site = None
        for product in products:
            body, site = fetch_nexrad_l3_bytes(sites, product, now)
            if body is None:
                continue
            arr = nexrad_l3_to_array(body, lat, lon, size=size)
            if arr is not None:
                found_product = product
                found_site = site
                break
        raw_fields[field] = arr
        products_used[field] = found_product
        sites_used[field] = found_site
        availability[field] = arr is not None

    ref = raw_fields.get('reflectivity')
    vel = raw_fields.get('velocity')
    if ref is None and vel is None:
        return None

    zeros = np.zeros((size, size), dtype=np.float32)
    ref = _resize_array(ref, size) if ref is not None else zeros
    vel = _resize_array(vel, size) if vel is not None else zeros

    ref_norm = _norm(ref, -20.0, 60.0)
    vel_pos = np.clip(vel / 30.0, 0.0, 1.0).astype(np.float32)
    vel_neg = np.clip(-vel / 30.0, 0.0, 1.0).astype(np.float32)

    normalized_fields = {
        'reflectivity': ref_norm,
        'velocity_inbound': vel_pos,
        'velocity_outbound': vel_neg,
        'spectrum_width': _norm(raw_fields['spectrum_width'], 0.0, 30.0) if raw_fields.get('spectrum_width') is not None else zeros,
        'zdr': _norm(raw_fields['zdr'], -1.0, 8.0) if raw_fields.get('zdr') is not None else zeros,
        'cc': _norm(raw_fields['cc'], 0.5, 1.0) if raw_fields.get('cc') is not None else zeros,
        'kdp': _norm(raw_fields['kdp'], -2.0, 8.0) if raw_fields.get('kdp') is not None else zeros,
    }
    tensor_3ch = np.stack([ref_norm, vel_pos, vel_neg], axis=-1).astype(np.float32)
    tensor_7ch = np.stack([normalized_fields[c] for c in RADAR_TENSOR_CHANNELS], axis=-1).astype(np.float32)

    quality = 'good'
    if range_km >= 160 or beam_height_m >= 2500:
        quality = 'far'
    elif range_km >= 100 or beam_height_m >= 1500:
        quality = 'degraded'

    return {
        'source': 'nexrad_level3',
        'tensor_3ch': tensor_3ch,
        'tensor_7ch': tensor_7ch,
        'channels': list(RADAR_TENSOR_CHANNELS),
        'raw_fields': raw_fields,
        'normalized_fields': normalized_fields,
        'availability': availability,
        'products_used': products_used,
        'sites_used': sites_used,
        'metadata': {
            'site': primary_site,
            'site_lat': site_meta.get('lat'),
            'site_lon': site_meta.get('lon'),
            'range_km': round(range_km, 1),
            'elevation_deg': elevation_deg,
            'beam_height_m': round(beam_height_m, 1),
            'quality': quality,
            'valid_time_utc': now.isoformat() if hasattr(now, 'isoformat') else str(now),
            'size': size,
            'channels': list(RADAR_TENSOR_CHANNELS),
            'available_fields': [k for k, v in availability.items() if v],
            'missing_fields': [k for k, v in availability.items() if not v],
        },
    }


# ---------------------------------------------------------------------------
# Rotational Velocity (Vrot) from Level 3 Storm-Relative Velocity
# ---------------------------------------------------------------------------

def compute_vrot(site_ids: list, lat: float, lon: float, now,
                 radius_km: float = 40.0) -> dict | None:
    """Compute rotational velocity (Vrot) from NEXRAD Level 3 velocity.

    Vrot = (max(outbound) − min(inbound)) / 2 within a search radius around the
    point, mirroring the NWS operational technique for rotation strength.

    Product: N0G super-res digital BASE velocity first (256 data levels — the
    legacy N0S SRM product's 16 levels collapsed all measured Vrot onto ~6
    values), with a local-median flow removal standing in for the storm-motion
    subtraction SRM does; N0S remains the fallback and the
    CALM_VROT_BASEVEL_DISABLED=true rollback path.

    Args:
        site_ids:  Ordered list of NEXRAD site ids to try.
        lat, lon:  Storm centroid to evaluate.
        now:       datetime with tzinfo=UTC.
        radius_km: Search radius around centroid (default 40 km).

    Returns:
        {
            'vrot_kt':      float,   # rotational velocity in knots
            'vrot_ms':      float,   # rotational velocity in m/s
            'inbound_kt':   float,   # max inbound (most negative) in knots
            'outbound_kt':  float,   # max outbound (most positive) in knots
            'site':         str,     # station that provided the data
            'range_km':     float,   # distance from station to centroid
            'quality':      str,     # 'good' | 'degraded' | 'far'
        }
        or None if data is unavailable.
    """
    try:
        import numpy as np
    except ImportError:
        return None

    # Velocity product preference (2026-08-17): N0G first. Legacy N0S is
    # quantized to 16 data levels, which collapsed every measured Vrot onto a
    # handful of values (32 detections since Aug 4 → six distinct numbers) —
    # rotation STRENGTH was unmeasurable. N0G is the super-res digital BASE
    # velocity (256 levels, 0.5° × 0.25 km, native m/s). Base velocity keeps
    # bulk storm motion in the field, so a local-median flow removal below
    # restores the symmetric couplet before gate selection; the gate-to-gate
    # DELTA (and therefore Vrot) is invariant to that subtraction.
    # Rollback: CALM_VROT_BASEVEL_DISABLED=true restores the legacy N0S-first
    # chain. couplet_observations carries `product` per row either way.
    if os.getenv('CALM_VROT_BASEVEL_DISABLED', 'false').strip().lower() in ('1', 'true', 'yes'):
        _vrot_products = ('N0S', 'N0U', 'N0V')
    else:
        _vrot_products = ('N0G', 'N0S', 'N0U', 'N0V')
    srv_bytes, srv_site, srv_product = None, None, None
    for product in _vrot_products:
        srv_bytes, srv_site = fetch_nexrad_l3_bytes(site_ids, product, now)
        if srv_bytes:
            srv_product = product
            break
    if srv_bytes is None:
        logger.debug("compute_vrot: no SRV product for sites=%s", site_ids)
        return None

    # Parse using MetPy Level3File
    try:
        from metpy.io import Level3File
        from metpy.calc import azimuth_range_to_lat_lon
        from metpy.units import units
        l3 = Level3File(io.BytesIO(srv_bytes))
    except Exception as e:
        logger.debug("compute_vrot: L3 parse failed: %s", e)
        return None

    if not getattr(l3, 'sym_block', None) or not l3.sym_block:
        return None

    try:
        datadict = l3.sym_block[0][0]
        data = np.asarray(l3.map_data(datadict['data']), dtype=np.float32)

        # ── Unit normalization ──────────────────────────────────────────────
        # N0S (product 56, Storm-Relative Mean Radial Velocity) is decoded by
        # MetPy's LegacyMapper whose threshold table is in KNOTS per the Level 3
        # ICD; N0U/N0V (product 99 family) use DigitalVelMapper and decode in
        # m/s.  Everything downstream (MIN_GATE_MS, the Nyquist check, the final
        # knot conversion) assumes m/s, so convert N0S here.  Without this every
        # N0S-derived Vrot was inflated 1.94x.
        prod_code = getattr(getattr(l3, 'prod_desc', None), 'prod_code', None)
        if prod_code == 56 or (prod_code is None and srv_product == 'N0S'):
            data = data / KT_PER_MS

        naz, nrng = data.shape[0], data.shape[-1]

        # Gate-CENTER coordinates for couplet localization.
        # The fence-post grid (start_az + end_az[-1], linspace with nrng+1 points)
        # gives gate left-edges — pixels are rendered at gate centers by pcolormesh
        # but the stored couplet coords would be offset by ~half a gate width
        # (125–500 m depending on range).  Compute true centers here instead.
        gate_spacing_km = float(l3.max_range) / nrng
        az_center_deg = np.array([(s + e) / 2.0
                                  for s, e in zip(datadict['start_az'], datadict['end_az'])],
                                 dtype=np.float64)
        az_centers = units.Quantity(az_center_deg, 'degrees')
        rng_center_km = np.arange(nrng) * gate_spacing_km + gate_spacing_km / 2.0
        rng_centers = units.Quantity(rng_center_km, 'kilometers')
        xlocs_c, ylocs_c = azimuth_range_to_lat_lon(az_centers, rng_centers, l3.lon, l3.lat)
        xlocs_c = np.asarray(xlocs_c, dtype=np.float64)
        ylocs_c = np.asarray(ylocs_c, dtype=np.float64)

        # Azimuth step (deg) of this scan — needed to scale the gate-to-gate
        # couplet window with range.  Legacy products scan at 1.0°, digital at
        # 0.5°; derive it from the data and fall back to 1.0°.
        az_diffs = np.diff(np.sort(az_center_deg % 360.0))
        az_diffs = az_diffs[az_diffs > 1e-6]
        az_step_deg = float(np.median(az_diffs)) if az_diffs.size else 1.0
        if not np.isfinite(az_step_deg) or az_step_deg <= 0 or az_step_deg > 2.0:
            az_step_deg = 1.0

        lons_flat = xlocs_c.ravel()
        lats_flat = ylocs_c.ravel()
        vals_flat = data.ravel()
        # Range from the radar for every gate, aligned with the flattened grids
        rngs_flat = np.broadcast_to(rng_center_km, (naz, nrng)).ravel()
    except Exception as e:
        logger.debug("compute_vrot: data extraction failed: %s", e)
        return None

    # Build spatial mask: keep gates within radius_km of the storm centroid
    R = 6371.0
    dlat = np.radians(lats_flat - lat)
    dlon = np.radians(lons_flat - lon)
    a = (np.sin(dlat / 2) ** 2
         + np.cos(np.radians(lat)) * np.cos(np.radians(lats_flat)) * np.sin(dlon / 2) ** 2)
    dist_km = R * 2 * np.arctan2(np.sqrt(a), np.sqrt(1 - a))
    mask = (dist_km <= radius_km) & np.isfinite(vals_flat) & (vals_flat != 0)

    if not np.any(mask):
        logger.debug("compute_vrot: no valid gates within %.0f km of (%.3f, %.3f)", radius_km, lat, lon)
        return None

    local_vals = vals_flat[mask]
    local_lats = lats_flat[mask]
    local_lons = lons_flat[mask]
    local_rngs = rngs_flat[mask]

    # ── Local flow removal (base-velocity products only) ────────────────────
    # N0G/N0U/N0V are BASE velocity: bulk storm motion rides on every gate, so
    # a fast mover can push both couplet gates to the same sign and fail the
    # ±MIN_GATE_MS opposite-sign requirement. Subtracting the local median
    # (robust to the couplet's own extremes) recenters the field the way SRM
    # does operationally. Vrot = (out − in)/2 is unchanged by the subtraction;
    # only gate SELECTION and the reported in/out components shift.
    # N0S (prod 56) is already storm-relative — never adjusted.
    flow_ms = 0.0
    if prod_code != 56 and local_vals.size >= 50:
        _med = float(np.median(local_vals))
        if abs(_med) >= 3.0:
            flow_ms = _med
            local_vals = local_vals - flow_ms
    # Flat indices back into the (naz, nrng) grid — needed by the neighbor-
    # support check so an extremum can be tested for coherent surroundings.
    local_flat_idx = np.where(mask)[0]

    # ── Neighbor support (speckle guard) ────────────────────────────────────
    # N0S is quantized into a handful of discrete levels, and max-picking in a
    # speckled field will always find SOME high-level pixel pair — which is how
    # 202 logged couplets collapsed onto ~8 distinct Vrot values (57.0 kt x74,
    # 50.0 x61, 52.5 x22...), including rings drawn around two isolated pixels
    # of noise. A real rotation lobe is spatially coherent: the extremum gate
    # must have same-sign neighbors that are themselves significant. Require
    # >= VROT_MIN_SUPPORT of the 8 surrounding gates (azimuth wraps) at the
    # same sign and >= half MIN_GATE_MS.
    VROT_MIN_SUPPORT = int(os.getenv('CALM_VROT_MIN_SUPPORT', '2'))
    _SUPPORT_MS = 10.0
    _support_cache: dict = {}

    def _has_neighbor_support(local_i) -> bool:
        cached = _support_cache.get(local_i)
        if cached is not None:
            return cached
        flat = int(local_flat_idx[local_i])
        az_i, rng_i = divmod(flat, nrng)
        v = float(local_vals[local_i])
        sign = 1.0 if v > 0 else -1.0
        cnt = 0
        for da in (-1, 0, 1):
            a2 = (az_i + da) % naz
            for dr in (-1, 0, 1):
                if da == 0 and dr == 0:
                    continue
                r2 = rng_i + dr
                if r2 < 0 or r2 >= nrng:
                    continue
                nv = data[a2, r2]
                # Raw 0 is the no-data convention in these products — it must
                # not gain a fake sign once flow_ms is subtracted.
                if not np.isfinite(nv) or nv == 0:
                    continue
                if sign * (float(nv) - flow_ms) >= _SUPPORT_MS:
                    cnt += 1
                    if cnt >= VROT_MIN_SUPPORT:
                        _support_cache[local_i] = True
                        return True
        _support_cache[local_i] = False
        return False

    # ── Noisy surroundings (2026-12-22) ─────────────────────────────────────
    # The speckle guard above only asks for two like-signed neighbors, which
    # random noise supplies easily. In weak echo close to the radar the
    # dealiaser also unfolds noise to speeds the scan cannot measure, which is
    # how Tillman County, OK was flagged EXTREME on "123 kt". Real rotation
    # sits inside organized storm flow, so look at the ring AROUND a gate: the
    # share of gates that disagree with their own 3x3 median by > 10 m/s.
    # The inner 2 km is left out, because a tornado's own core and debris are
    # legitimately rough. The speed itself is never capped: violent tornadoes
    # do reach these values.
    # Rollback: CALM_VROT_NOISE_GATE_DISABLED=true.
    NOISE_MAX_SHARE  = float(os.getenv('CALM_VROT_NOISE_MAX_SHARE', '0.08'))
    NOISE_RING_KM    = (2.0, 6.0)
    NOISE_JUMP_MS    = 10.0
    NOISE_MIN_GATES  = 50     # too few gates to judge -> keep the reading
    NOISE_MAX_TESTED = 300    # bound the work in a very noisy field
    _noise_gate_on = os.getenv('CALM_VROT_NOISE_GATE_DISABLED',
                               'false').strip().lower() not in ('1', 'true', 'yes')
    _rough_local = None
    if _noise_gate_on:
        _n_col = min(nrng, int((local_flat_idx % nrng).max()) + 2)
        _field = np.where(data[:, :_n_col] == 0, np.nan, data[:, :_n_col])
        _padded = np.pad(np.pad(_field, ((1, 1), (0, 0)), mode='wrap'),
                         ((0, 0), (1, 1)), constant_values=np.nan)
        _hood = np.stack([_padded[1 + i:1 + i + naz, 1 + j:1 + j + _n_col]
                          for i in (-1, 0, 1) for j in (-1, 0, 1)])
        # nanmedian without its all-NaN warnings: NaNs sort last.
        _hood = np.sort(_hood, axis=0)
        _n_ok = np.isfinite(_hood).sum(axis=0)
        _lo = np.take_along_axis(_hood, (np.maximum(_n_ok - 1, 0) // 2)[None], axis=0)[0]
        _hi = np.take_along_axis(_hood, np.minimum(_n_ok // 2, 8)[None], axis=0)[0]
        _rough = np.abs(_field - (_lo + _hi) / 2.0) > NOISE_JUMP_MS
        _rough_local = _rough[local_flat_idx // nrng, local_flat_idx % nrng]
        _x_km = (local_lons - lon) * 111.2 * math.cos(math.radians(lat))
        _y_km = (local_lats - lat) * 111.2

    def _in_noise(local_i) -> bool:
        if _rough_local is None:
            return False
        _d = np.hypot(_x_km - _x_km[local_i], _y_km - _y_km[local_i])
        ring = (_d >= NOISE_RING_KM[0]) & (_d < NOISE_RING_KM[1])
        if np.count_nonzero(ring) < NOISE_MIN_GATES:
            return False
        return float(_rough_local[ring].mean()) >= NOISE_MAX_SHARE

    # ── Gate-to-gate adjacency ──────────────────────────────────────────────
    # A real tornadic couplet requires two *adjacent* gates with OPPOSING
    # radial velocities — one gate moving TOWARD the radar (inbound, negative
    # SRV) and one moving AWAY (outbound, positive SRV).
    #
    # Three failure modes this block guards against:
    #   A. Remote pairing: old code searched the full 40-km radius and could
    #      pair an outbound gate from one cell with an inbound from a completely
    #      different storm 40 km away. Fix: outbound peak must sit within
    #      CENTROID_LOCK_KM of the prediction centroid.
    #   B. Same-sign pairing: abs(max_in) check accepted a weaker *outbound*
    #      gate as "inbound" — i.e., it measured a velocity gradient inside a
    #      uniform outbound field, not rotation. Fix: require max_in < 0.
    #   C. Nyquist aliasing: global data_range across the full scan could be
    #      inflated by unrelated strong gates, raising the rejection threshold
    #      and letting aliased pairs through. Fix: compute Nyquist from the
    #      local_vals search area rather than the full scan.
    # Gate-to-gate separation is range-dependent: at range r the azimuthal gate
    # width is r·Δaz, so two diagonally adjacent gates sit ≈ 2·r·Δaz + gate
    # spacing apart.  A fixed 4 km window accepted a "couplet" with 3.5 km
    # separation at 14 km range — ~14 beamwidths apart, not gate-to-gate.
    # COUPLET_SEARCH_KM remains the absolute ceiling at far range; the floor
    # keeps the window usable close to the radar where gates are tiny.
    COUPLET_SEARCH_KM  = 4.0   # absolute max gate-to-gate separation
    COUPLET_MIN_SEP_KM = 1.5   # floor so the window never collapses near the radar
    MIN_GATE_MS        = 20.0  # each gate must individually exceed this (≈39 kt)
    # Expanded 10 → 15 km: 10 km was too tight — the mesocyclone in a supercell
    # typically sits 10–20 km from the reflectivity centroid (rear-right flank).
    # 10 km caused the algorithm to anchor on the broad uniform outflow lobe
    # and pair it with a near-zero velocity artifact rather than finding the
    # actual gate-to-gate rotational couplet.  15 km covers the realistic meso
    # offset while still preventing cross-storm pairing.
    CENTROID_LOCK_KM  = 15.0
    # Maximum candidate outbound gates to evaluate.  Taking only the single
    # strongest outbound was the primary failure mode: in a uniform outbound
    # field the "strongest" gate is just the lobe peak, not the rotation core.
    # Evaluating the top MAX_OUT_CANDIDATES by magnitude and scoring every valid
    # (outbound, inbound) pair by Vrot = (out - |in|) / 2 finds the true couplet
    # regardless of where in the search window it sits.
    MAX_OUT_CANDIDATES = 30

    # ── Centroid distance for all local gates ───────────────────────────────
    _R0 = 6371.0
    _dlat0 = np.radians(local_lats - lat)
    _dlon0 = np.radians(local_lons - lon)
    _a0 = (np.sin(_dlat0 / 2) ** 2
           + np.cos(np.radians(lat)) * np.cos(np.radians(local_lats)) * np.sin(_dlon0 / 2) ** 2)
    centroid_dist_km = _R0 * 2 * np.arctan2(np.sqrt(_a0), np.sqrt(1 - _a0))

    # ── Best-pair search ────────────────────────────────────────────────────
    # Enumerate the top MAX_OUT_CANDIDATES outbound gates within CENTROID_LOCK_KM
    # that individually exceed MIN_GATE_MS.  For each, find the strongest inbound
    # gate (value ≤ −MIN_GATE_MS) within COUPLET_SEARCH_KM.  Score every valid
    # pair by Vrot = (out_val − in_val) / 2 and keep the highest-scoring pair.
    # This prevents the single-peak selection from latching onto the uniform
    # outflow lobe instead of the actual rotation core.
    centroid_mask = centroid_dist_km <= CENTROID_LOCK_KM
    if not np.any(centroid_mask):
        logger.debug("compute_vrot: no gates within %.0f km of centroid (%.3f, %.3f)",
                     CENTROID_LOCK_KM, lat, lon)
        return None

    # Outbound candidates: within centroid lock, positive, above MIN_GATE_MS
    out_candidate_mask = centroid_mask & (local_vals >= MIN_GATE_MS)
    if not np.any(out_candidate_mask):
        logger.debug("compute_vrot: no outbound gates ≥%.0f m/s within %.0f km of centroid",
                     MIN_GATE_MS, CENTROID_LOCK_KM)
        return None

    candidate_indices = np.where(out_candidate_mask)[0]
    # Drop gates that sit in noise BEFORE taking the strongest ones, so a noisy
    # patch can't crowd out real rotation elsewhere in the window.
    if _rough_local is not None:
        _ranked = candidate_indices[np.argsort(local_vals[candidate_indices])[::-1]]
        _clean, _n_noisy = [], 0
        for i in _ranked[:NOISE_MAX_TESTED]:
            if _in_noise(i):
                _n_noisy += 1
                continue
            _clean.append(i)
            if len(_clean) >= MAX_OUT_CANDIDATES:
                break
        if _n_noisy:
            logger.info(
                "compute_vrot: ignored %d outbound gate(s) in noisy radar data at "
                "(%.3f, %.3f) site=%s", _n_noisy, lat, lon, srv_site)
        if not _clean:
            return None
        candidate_indices = np.array(_clean, dtype=int)
    # Take the top MAX_OUT_CANDIDATES by outbound magnitude
    if len(candidate_indices) > MAX_OUT_CANDIDATES:
        top_order = np.argsort(local_vals[candidate_indices])[::-1][:MAX_OUT_CANDIDATES]
        candidate_indices = candidate_indices[top_order]

    # Speckle guard: drop isolated outbound extremes with no coherent lobe
    _n_out_before = len(candidate_indices)
    candidate_indices = np.array([i for i in candidate_indices if _has_neighbor_support(i)],
                                 dtype=int)
    if len(candidate_indices) == 0:
        logger.info(
            "compute_vrot: rejected %d isolated outbound gate(s) at (%.3f, %.3f) — "
            "no neighbor support (speckle guard)", _n_out_before, lat, lon)
        return None

    # Inbound pool: any gate with value ≤ −MIN_GATE_MS anywhere in the search area
    inbound_pool_mask = local_vals <= -MIN_GATE_MS
    if not np.any(inbound_pool_mask):
        logger.debug("compute_vrot: no inbound gates ≥%.0f m/s within search radius",
                     MIN_GATE_MS)
        return None

    inbound_indices = np.where(inbound_pool_mask)[0]
    # Speckle guard, inbound side: same coherence requirement
    _n_in_before = len(inbound_indices)
    inbound_indices = np.array([i for i in inbound_indices if _has_neighbor_support(i)],
                               dtype=int)
    if len(inbound_indices) == 0:
        logger.info(
            "compute_vrot: rejected %d isolated inbound gate(s) at (%.3f, %.3f) — "
            "no neighbor support (speckle guard)", _n_in_before, lat, lon)
        return None
    inbound_lats = local_lats[inbound_indices]
    inbound_lons = local_lons[inbound_indices]
    inbound_vals = local_vals[inbound_indices]

    best_vrot = 0.0
    best_out_idx = best_in_idx = None
    best_sep_km = 0.0

    for oi in candidate_indices:
        o_lat = float(local_lats[oi])
        o_lon = float(local_lons[oi])
        o_val = float(local_vals[oi])

        # Range-scaled adjacency window for this outbound gate (see comment
        # at COUPLET_SEARCH_KM above)
        o_rng_km = float(local_rngs[oi])
        max_sep_km = min(
            COUPLET_SEARCH_KM,
            max(COUPLET_MIN_SEP_KM,
                2.0 * o_rng_km * math.radians(az_step_deg) + gate_spacing_km),
        )

        # Gate separation from this outbound to every inbound candidate
        _dlat_i = np.radians(inbound_lats - o_lat)
        _dlon_i = np.radians(inbound_lons - o_lon)
        _a_i = (np.sin(_dlat_i / 2) ** 2
                + np.cos(np.radians(o_lat)) * np.cos(np.radians(inbound_lats))
                * np.sin(_dlon_i / 2) ** 2)
        sep_i = 6371.0 * 2 * np.arctan2(np.sqrt(_a_i), np.sqrt(1 - _a_i))

        adjacent = sep_i <= max_sep_km
        if not np.any(adjacent):
            continue

        # Most-inbound (most negative) within the adjacency window
        adj_vals = np.where(adjacent, inbound_vals, np.inf)
        ii_local = int(np.argmin(adj_vals))
        i_val = float(inbound_vals[ii_local])

        vrot_candidate = (o_val - i_val) / 2.0
        if vrot_candidate > best_vrot:
            best_vrot = vrot_candidate
            best_out_idx = oi
            best_in_idx = inbound_indices[ii_local]
            best_sep_km = float(sep_i[ii_local])

    if best_out_idx is None:
        logger.debug(
            "compute_vrot: no valid couplet pair found within %.0f km of centroid "
            "(%.3f, %.3f) — all outbound gates lacked an adjacent inbound ≥ %.0f m/s",
            CENTROID_LOCK_KM, lat, lon, MIN_GATE_MS,
        )
        return None

    max_out = float(local_vals[best_out_idx])
    max_in  = float(local_vals[best_in_idx])
    out_lat = float(local_lats[best_out_idx])
    out_lon = float(local_lons[best_out_idx])
    in_lat  = float(local_lats[best_in_idx])
    in_lon  = float(local_lons[best_in_idx])

    # Gate separation for logging / return value
    _pair_sep_km = best_sep_km
    logger.debug(
        "compute_vrot couplet: out=+%.1f in=%.1f m/s, gate separation=%.1f km "
        "centroid offset=%.1f km at (%.3f, %.3f)",
        max_out, max_in, _pair_sep_km, float(centroid_dist_km[best_out_idx]), lat, lon,
    )

    # ── Fix C: Nyquist aliasing check (local context) ───────────────────────
    # Estimate Nyquist from the LOCAL search area rather than the full scan so
    # that unrelated high-velocity gates elsewhere can't raise the threshold and
    # let aliased pairs slip through.
    local_range = float(np.nanmax(np.abs(local_vals[np.isfinite(local_vals)]))) if np.any(np.isfinite(local_vals)) else 0
    if local_range > 0:
        nyquist_estimate = local_range
        one_sided  = 0.95
        both_sided = 0.90
        if ((max_out >= nyquist_estimate * one_sided and
             abs(max_in) >= nyquist_estimate * both_sided) or
            (abs(max_in) >= nyquist_estimate * one_sided and
             max_out >= nyquist_estimate * both_sided)):
            logger.warning(
                "Vrot aliasing detected at (%.3f, %.3f): max_out=+%.1f max_in=%.1f "
                "near local Nyquist=±%.1f m/s — discarding",
                lat, lon, max_out, max_in, nyquist_estimate,
            )
            return None

    vrot_ms = (max_out - max_in) / 2.0
    vrot_kt = vrot_ms * KT_PER_MS

    # Station distance → quality flag
    station_dist = float(_haversine_km(lat, lon, l3.lat, l3.lon))
    elevation_deg = 0.5
    beam_height_m = estimate_beam_height_m(station_dist, elevation_deg)
    if station_dist < 100 and beam_height_m < 1500:
        quality = 'good'
    elif station_dist < 160 and beam_height_m < 2500:
        quality = 'degraded'
    else:
        quality = 'far'

    logger.info(
        "Vrot at (%.3f, %.3f): %.1f kt (in=%.1f out=%.1f m/s, flow=%.1f) site=%s product=%s dist=%.0f km quality=%s",
        lat, lon, vrot_kt, max_in, max_out, flow_ms, srv_site, srv_product, station_dist, quality
    )

    return {
        'vrot_kt':     round(vrot_kt, 1),
        'vrot_ms':     round(vrot_ms, 1),
        'inbound_kt':  round(max_in * KT_PER_MS, 1),
        'outbound_kt': round(max_out * KT_PER_MS, 1),
        'couplet_in_lat':  round(in_lat, 4),
        'couplet_in_lon':  round(in_lon, 4),
        'couplet_out_lat': round(out_lat, 4),
        'couplet_out_lon': round(out_lon, 4),
        'site':        srv_site,
        'product':     srv_product,
        'range_km':    round(station_dist, 1),
        'elevation_deg': round(elevation_deg, 2),
        'beam_height_m': round(beam_height_m, 1),
        'gate_separation_km': round(_pair_sep_km, 2),
        'quality':     quality,
        # Bulk along-beam flow subtracted before gate selection (0.0 for N0S).
        'flow_removed_ms': round(flow_ms, 1),
        # Pass the already-fetched SRV bytes through so the snapshot renderer
        # can reuse them — prevents the independent second fetch that could
        # select a different radar site and put the couplet ring on the wrong image.
        '_srv_bytes': srv_bytes,
        '_srv_site':  srv_site,
    }


# ---------------------------------------------------------------------------
# Storm echo check via raw Level 3 reflectivity (dBZ)
# ---------------------------------------------------------------------------

def get_storm_echo_dbz(site_ids: list, lat: float, lon: float, now,
                       radius_km: float = 150.0) -> dict | None:
    """Return max dBZ within radius_km of (lat, lon) from Level 3 reflectivity.

    Uses N0Q (0.5° base reflectivity, 0.5 dBZ resolution) with N0B fallback.
    Returns a dict: { 'max_dbz': float, 'pct_above_35': float, 'site': str }
    or None if data is unavailable.

    Gate thresholds (NWS operational reference):
        max_dbz >= 40 dBZ  → convective echo present (use this for prediction gate)
        pct_above_35 > 2%  → confirms areal coverage, not isolated speckle
    """
    try:
        import numpy as np
    except ImportError:
        return None

    ref_bytes, ref_site = fetch_nexrad_l3_bytes(site_ids, 'N0Q', now)
    if ref_bytes is None:
        ref_bytes, ref_site = fetch_nexrad_l3_bytes(site_ids, 'N0B', now)
    if ref_bytes is None:
        return None

    try:
        from metpy.io import Level3File
        from metpy.calc import azimuth_range_to_lat_lon
        from metpy.units import units
        l3 = Level3File(io.BytesIO(ref_bytes))
    except Exception as e:
        logger.debug("get_storm_echo_dbz: parse failed: %s", e)
        return None

    if not getattr(l3, 'sym_block', None) or not l3.sym_block:
        return None

    try:
        datadict = l3.sym_block[0][0]
        data = np.asarray(l3.map_data(datadict['data']), dtype=np.float32)
        az = units.Quantity(
            np.array(datadict['start_az'] + [datadict['end_az'][-1]]), 'degrees'
        )
        rng = units.Quantity(
            np.linspace(0, l3.max_range, data.shape[-1] + 1), 'kilometers'
        )
        xlocs, ylocs = azimuth_range_to_lat_lon(az, rng, l3.lon, l3.lat)
        xlocs = np.asarray(xlocs, dtype=np.float64)
        ylocs = np.asarray(ylocs, dtype=np.float64)
        naz, nrng = data.shape[0], data.shape[-1]
        lons_flat = xlocs[:naz, :nrng].ravel()
        lats_flat = ylocs[:naz, :nrng].ravel()
        vals_flat = data.ravel()
    except Exception as e:
        logger.debug("get_storm_echo_dbz: data extraction failed: %s", e)
        return None

    # Spatial mask: gates within radius_km of target point
    R = 6371.0
    dlat = np.radians(lats_flat - lat)
    dlon = np.radians(lons_flat - lon)
    a = (np.sin(dlat / 2) ** 2
         + np.cos(np.radians(lat)) * np.cos(np.radians(lats_flat)) * np.sin(dlon / 2) ** 2)
    dist_km = R * 2 * np.arctan2(np.sqrt(a), np.sqrt(1 - a))

    # Valid gates: within radius, finite, and above noise floor (> -20 dBZ)
    mask = (dist_km <= radius_km) & np.isfinite(vals_flat) & (vals_flat > -20)

    if not np.any(mask):
        return {'max_dbz': -99.0, 'pct_above_35': 0.0, 'site': ref_site}

    local_vals = vals_flat[mask]
    max_dbz = float(np.max(local_vals))
    pct_above_35 = float(np.mean(local_vals > 35.0) * 100)

    logger.debug(
        "storm echo at (%.3f, %.3f): max=%.1f dBZ pct35=%.1f%% site=%s",
        lat, lon, max_dbz, pct_above_35, ref_site,
    )
    return {'max_dbz': max_dbz, 'pct_above_35': pct_above_35, 'site': ref_site}


# ---------------------------------------------------------------------------
# Tornado Debris Signature (TDS) detection via Level 3 Correlation Coefficient
# ---------------------------------------------------------------------------

def check_tds_signature(site_ids: list, lat: float, lon: float, now) -> dict:
    """Check for Tornado Debris Signature using dual-pol Correlation Coefficient + ZDR.

    True TDS (debris): CC (N0C) < 0.80 AND ZDR (N0X) near 0 dB (−1 to +2 dB) AND Z > 40 dBZ.
    Hail false positive: CC < 0.80 but ZDR elevated (>2 dB) → not debris, discard.

    NEXRAD L3 product codes:
        N0C = Correlation Coefficient ρhv (0.5° tilt)  — product 165
        N0X = Differential Reflectivity ZDR (0.5° tilt) — product 163
        N0K = Specific Differential Phase KDP (0.5° tilt) — product 166

    Args:
        site_ids: Ordered list of NEXRAD site ids to try.
        lat, lon: Point of interest.
        now:      datetime with tzinfo=UTC.

    Returns:
        {'has_tds': bool, 'cc_min': float, 'tds_strength': float 0-1,
         'zdr_median': float|None, 'hail_contamination': bool}
        or None if CC data is unavailable.
    """
    try:
        import numpy as np
    except ImportError:
        return None

    # --- fetch correlation coefficient (N0C = ρhv, product 165) ---
    cc_bytes, cc_site = fetch_nexrad_l3_bytes(site_ids, 'N0C', now)
    if cc_bytes is None:
        cc_bytes, cc_site = fetch_nexrad_l3_bytes(site_ids, 'N1C', now)
    if cc_bytes is None:
        logger.debug("TDS check: no CC product available for sites=%s", site_ids)
        return None

    cc_arr = nexrad_l3_to_array(cc_bytes, lat, lon, size=112)
    if cc_arr is None:
        return None

    # --- fetch reflectivity for co-location (prefer same site for alignment) ---
    ref_arr = None
    ref_sites = [cc_site] if cc_site else site_ids
    ref_bytes, _ = fetch_nexrad_l3_bytes(ref_sites, 'N0Q', now)
    if ref_bytes is None:
        ref_bytes, _ = fetch_nexrad_l3_bytes(ref_sites, 'N0B', now)
    if ref_bytes is not None:
        ref_arr = nexrad_l3_to_array(ref_bytes, lat, lon, size=112)

    # --- fetch ZDR (N0X = differential reflectivity, product 163) ---
    # Used to discriminate debris (ZDR ≈ 0) from hail (ZDR elevated).
    zdr_arr = None
    zdr_bytes, _ = fetch_nexrad_l3_bytes(ref_sites, 'N0X', now)
    if zdr_bytes is None:
        zdr_bytes, _ = fetch_nexrad_l3_bytes(ref_sites, 'N1X', now)
    if zdr_bytes is not None:
        zdr_arr = nexrad_l3_to_array(zdr_bytes, lat, lon, size=112)

    # --- spatial mask: inner 0.25° radius around (lat, lon) ---
    # Grid covers ±0.5° in 112 pixels; centre = pixel 56; 0.25° = 28 px radius.
    cx = cy = 56
    yy, xx = np.ogrid[:112, :112]
    mask_radius = (xx - cx) ** 2 + (yy - cy) ** 2 <= 28 ** 2

    if ref_arr is not None:
        storm_mask = (ref_arr > 40.0) & mask_radius
    else:
        # Without reflectivity use all valid (non-zero) CC pixels in radius as proxy
        storm_mask = (cc_arr > 0.0) & mask_radius

    if not np.any(storm_mask):
        return {'has_tds': False, 'cc_min': 1.0, 'tds_strength': 0.0,
                'zdr_median': None, 'hail_contamination': False}

    cc_storm = cc_arr[storm_mask]
    cc_min = float(np.min(cc_storm))

    # --- TDS detection criteria (2026-06-28 tightening) ---
    # A real Tornado Debris Signature is a COHERENT patch of depressed CC inside the
    # storm core. The old test (a single pixel with CC < 0.80 anywhere in the high-dBZ
    # area) fired on ground clutter, biological scatterers, velocity-dealiasing noise,
    # and the melting layer — TDS was ANTI-predictive in validation (191 detections, only
    # 9 near a tornado, FAR 0.95). We now require CC below a stricter threshold over a
    # minimum patch of pixels, and check ZDR for hail in the low-CC region specifically.
    TDS_CC_THRESHOLD = 0.75    # real debris CC is typically < 0.70-0.75 (was 0.80)
    TDS_MIN_PIXELS   = 4       # reject single-pixel noise — require a small debris patch
    low_cc_mask = storm_mask & (cc_arr < TDS_CC_THRESHOLD)
    low_cc_count = int(np.count_nonzero(low_cc_mask))

    # --- ZDR hail discrimination, co-located with the low-CC patch ---
    # Debris scatterers are randomly oriented → ZDR near 0 dB; hail also depresses CC but
    # ZDR is typically > 2 dB (oblate tumbling), so elevated ZDR in the low-CC patch = hail.
    zdr_median = None
    hail_contamination = False
    if zdr_arr is not None and low_cc_count > 0:
        zdr_vals = zdr_arr[low_cc_mask]
        zdr_valid = zdr_vals[np.isfinite(zdr_vals) & (zdr_vals != 0.0)]
        if zdr_valid.size > 0:
            zdr_median = float(np.median(zdr_valid))
            hail_contamination = zdr_median > 2.0

    if cc_min < TDS_CC_THRESHOLD and low_cc_count >= TDS_MIN_PIXELS:
        if hail_contamination:
            # CC dropped over a patch but ZDR is elevated: hail signature, not TDS
            logger.info(
                "TDS suppressed (hail contamination) at (%.3f, %.3f): "
                "cc_min=%.3f zdr_median=%.2f low_cc_px=%d site=%s",
                lat, lon, cc_min, zdr_median, low_cc_count, cc_site,
            )
            return {'has_tds': False, 'cc_min': cc_min, 'tds_strength': 0.0,
                    'zdr_median': zdr_median, 'hail_contamination': True}

        # Strength: 0.0 at CC=0.75, 1.0 at CC=0.50 (very low CC = strong debris signature)
        tds_strength = min(1.0, max(0.0, (TDS_CC_THRESHOLD - cc_min) / 0.25))
        logger.info(
            "TDS detected at (%.3f, %.3f): cc_min=%.3f zdr_median=%s low_cc_px=%d strength=%.2f site=%s",
            lat, lon, cc_min,
            f"{zdr_median:.2f}" if zdr_median is not None else "N/A",
            low_cc_count, tds_strength, cc_site,
        )
        return {'has_tds': True, 'cc_min': cc_min, 'tds_strength': tds_strength,
                'zdr_median': zdr_median, 'hail_contamination': False}

    return {'has_tds': False, 'cc_min': cc_min, 'tds_strength': 0.0,
            'zdr_median': zdr_median, 'hail_contamination': False}


# ---------------------------------------------------------------------------
# Storm Tracking Information (NST — NEXRAD L3 product code 58)
# ---------------------------------------------------------------------------

def fetch_storm_tracking_info(site_ids: list, now) -> list:
    """Fetch NEXRAD L3 Storm Tracking Information (NST) for the given sites.

    The NST product is generated every volume scan (~5 min) by the WSR-88D
    Storm Cell Identification and Tracking (SCIT) algorithm.  It contains:
      - Current storm cell centroid (azimuth + range from radar, in deg/nm)
      - Storm motion vector  (direction in deg, speed in kt)
      - Forecast positions at 15/30/45/60 min
      - Max dBZ and storm top height

    Tries each site in order, merging cells from all sites that have active
    storms (a cell may be in range of multiple radars).

    Returns list of dicts:
    [
      {
        'id':            'Z4',          # WSR-88D storm cell ID
        'lat':           44.5,
        'lon':          -98.1,          # current centroid position
        'direction_deg': 212.0,         # motion direction (° from N)
        'speed_kt':      36.0,
        'speed_kmh':     66.7,
        'speed_mph':     41.4,
        'max_dbz':       50.0,          # max reflectivity (dBZ)
        'top_kft':       23.1,          # storm top (kft)
        'forecast_15m':  {'lat': ..., 'lon': ...},
        'forecast_30m':  {'lat': ..., 'lon': ...},
        'site':          'KABR',        # reporting radar
      }
    ]
    Returns [] when no data is available or no active storms.
    """
    import math as _math

    def _azran_to_latlon(site_lat, site_lon, az_deg, range_nm):
        """Convert azimuth (° CW from N) + range (nautical miles) → (lat, lon)."""
        range_km = range_nm * 1.852
        d   = range_km / 6371.0
        la1 = _math.radians(site_lat)
        lo1 = _math.radians(site_lon)
        az  = _math.radians(az_deg)
        la2 = _math.asin(_math.sin(la1) * _math.cos(d)
                         + _math.cos(la1) * _math.sin(d) * _math.cos(az))
        lo2 = lo1 + _math.atan2(_math.sin(az) * _math.sin(d) * _math.cos(la1),
                                  _math.cos(d) - _math.sin(la1) * _math.sin(la2))
        return round(_math.degrees(la2), 4), round(_math.degrees(lo2), 4)

    all_cells: list[dict] = []
    seen_ids: set = set()      # deduplicate by (id, rounded-position)

    for site_id in site_ids:
        body, found_site = fetch_nexrad_l3_bytes([site_id], 'NST', now)
        if body is None:
            continue

        try:
            from metpy.io import Level3File
            l3 = Level3File(io.BytesIO(body))
        except Exception as e:
            logger.debug("NST %s: MetPy parse failed: %s", site_id, e)
            continue

        num_storms = (l3.metadata or {}).get('num_storms', 0)
        if num_storms == 0:
            logger.debug("NST %s: 0 active storms", site_id)
            continue

        site_lat = float(getattr(l3, 'lat', 0) or 0)
        site_lon = float(getattr(l3, 'lon', 0) or 0)
        if abs(site_lat) < 0.1:
            continue

        cells: dict[str, dict] = {}

        # ── tab_pages[0]: Storm Position/Forecast table ─────────────────
        # Line format (fields separated by whitespace):
        #   Z4    57/149   212/ 36   56/157   54/166   53/174   51/182
        # = id   curr_az/ran  dir/spd  fc15   fc30     fc45     fc60
        try:
            tab_text = (l3.tab_pages or [''])[0] if l3.tab_pages else ''

            # ── Cells with an established motion vector ──────────────────
            # Line: id  az/ran  dir/spd  fc15_az/ran  fc30_az/ran ...
            storm_re = re.compile(
                r'^\s{1,4}([A-Z]\d+)\s+'       # storm ID: 1-4 leading spaces + id
                r'(\d+)/\s*(\d+)\s+'            # current az/ran
                r'(\d+)/\s*(\d+)\s+'            # direction/speed
                r'(\d+)/\s*(\d+)\s+'            # 15-min az/ran
                r'(\d+)/\s*(\d+)',              # 30-min az/ran
                re.MULTILINE,
            )
            for m in storm_re.finditer(tab_text):
                sid = m.group(1)
                curr = _azran_to_latlon(site_lat, site_lon,
                                        float(m.group(2)), float(m.group(3)))
                # NST MOVEMENT field uses meteorological "from" convention:
                # e.g. 265° means the storm came FROM 265° (west) → heading EAST (85°).
                # Add 180° to convert to the actual direction of travel (bearing).
                from_deg = float(m.group(4))
                dir_deg  = (from_deg + 180) % 360
                spd_kt  = float(m.group(5))
                fc15    = _azran_to_latlon(site_lat, site_lon,
                                           float(m.group(6)), float(m.group(7)))
                fc30    = _azran_to_latlon(site_lat, site_lon,
                                           float(m.group(8)), float(m.group(9)))
                cells[sid] = {
                    'id':            sid,
                    'lat':           curr[0],
                    'lon':           curr[1],
                    'direction_deg': dir_deg,
                    'speed_kt':      spd_kt,
                    'speed_kmh':     round(spd_kt * 1.852, 1),
                    'speed_mph':     round(spd_kt * 1.15078, 1),
                    'max_dbz':       None,
                    'top_kft':       None,
                    'forecast_15m':  {'lat': fc15[0], 'lon': fc15[1]},
                    'forecast_30m':  {'lat': fc30[0], 'lon': fc30[1]},
                    'new_cell':      False,
                    'site':          found_site or site_id,
                }

            # ── NEW cells — just detected, no motion vector yet ──────────
            # Line: id  az/ran  NEW  NO DATA  NO DATA ...
            # These are real developing storms worth showing as position dots.
            new_re = re.compile(
                r'^\s{1,4}([A-Z]\d+)\s+'       # storm ID
                r'(\d+)/\s*(\d+)\s+'            # current az/ran
                r'NEW',                          # no motion established
                re.MULTILINE,
            )
            for m in new_re.finditer(tab_text):
                sid = m.group(1)
                if sid in cells:
                    continue  # already have a motion entry
                curr = _azran_to_latlon(site_lat, site_lon,
                                        float(m.group(2)), float(m.group(3)))
                cells[sid] = {
                    'id':            sid,
                    'lat':           curr[0],
                    'lon':           curr[1],
                    'direction_deg': None,
                    'speed_kt':      0,
                    'speed_kmh':     0.0,
                    'speed_mph':     0.0,
                    'max_dbz':       None,
                    'top_kft':       None,
                    'forecast_15m':  None,
                    'forecast_30m':  None,
                    'new_cell':      True,  # flag: SCIT hasn't established motion yet
                    'site':          found_site or site_id,
                }

        except Exception as e:
            logger.debug("NST %s: tab_pages parse: %s", site_id, e)

        # ── graph_pages[0]: max dBZ + storm top ──────────────────────────
        # Text rows in the graphical summary table:
        #   " STORM ID        Z4        I6        B5"
        #   " DBZM HGT   50 23.1   47 24.6   44  8.4"
        try:
            if l3.graph_pages:
                items = l3.graph_pages[0]
                texts = [it.get('text', '') for it in items
                         if isinstance(it, dict) and 'text' in it]
                id_line   = next((t for t in texts if 'STORM ID' in t), '')
                dbzm_line = next((t for t in texts if 'DBZM' in t), '')

                ids_order = re.findall(r'\b([A-Z]\d+)\b', id_line)
                # Parse pairs "50 23.1" (dbz + kft), skipping "DBZM HGT" prefix
                dbz_pairs = re.findall(r'(\d+)\s+([\d.]+)',
                                        dbzm_line.replace('DBZM', '').replace('HGT', ''))
                for i, sid in enumerate(ids_order):
                    if i < len(dbz_pairs) and sid in cells:
                        cells[sid]['max_dbz'] = float(dbz_pairs[i][0])
                        cells[sid]['top_kft'] = float(dbz_pairs[i][1])
        except Exception as e:
            logger.debug("NST %s: graph_pages dBZ parse: %s", site_id, e)

        # Merge into output, deduplicating by rounded cell position
        for cell in cells.values():
            dedup_key = (cell['id'], round(cell['lat'], 1), round(cell['lon'], 1))
            if dedup_key not in seen_ids:
                seen_ids.add(dedup_key)
                all_cells.append(cell)

    if all_cells:
        # Detail each cell so staleness is diagnosable from logs alone:
        #   id@lat,lon site dBZ mov=dir/spd   (or "NEW" when motion not yet set)
        # Grep-compatible with the older "NST: N storm cell(s)" prefix so any
        # existing dashboards still match.
        def _fmt(c):
            tag = 'NEW' if c.get('new_cell') else f"mov={int(c.get('direction_deg') or 0)}/{int(c.get('speed_kt') or 0)}kt"
            dbz = f"{int(c['max_dbz'])}dBZ" if c.get('max_dbz') is not None else 'dBZ=?'
            return f"{c.get('id','?')}@{c['lat']:.2f},{c['lon']:.2f} {c.get('site','?')} {dbz} {tag}"
        detail = ' | '.join(_fmt(c) for c in all_cells)
        logger.info("NST: %d storm cell(s) from sites %s — %s",
                    len(all_cells), site_ids, detail)
    else:
        logger.debug("NST: no active cells for sites %s", site_ids)
    return all_cells


# ---------------------------------------------------------------------------
# Tornadic Vortex Signature (NTV — NEXRAD L3 product code 61)
# ---------------------------------------------------------------------------

def fetch_tvs_info(site_ids: list, now) -> list:
    """Fetch NEXRAD L3 Tornadic Vortex Signature (TVS/NTV) for the given sites.

    Only called with sites that already returned active NST cells — so we
    never waste S3 round-trips on quiet radars.

    The TVS product is generated by the WSR-88D SCIT algorithm when it detects
    gate-to-gate azimuthal shear at tornadic scale.  Two feature types exist:
      • TVS  — signature extends to or near the surface (most significant)
      • ETVS — elevated TVS; rotation aloft, may not yet be surface-based

    Tab-page columns (NTV product 61):
      STORM-ID  AZ/RAN  FEATURE  ELEV  BASE  TOP  DEPTH  LLDV  AVGDV  MXDV  MXDVHT
      (example)
        B0     244/231   TVS     0.5   0.0   9.5   9.5   112    96   112    0.0
        C0     244/243  ETVS     1.5   4.2   8.1   3.9    54    48    54    5.1

    Returns list of dicts:
        { storm_id, lat, lon, feature_type ('TVS'|'ETVS'),
          elev_deg, base_kft, top_kft, depth_kft,
          lldv_kt, mxdv_kt, mxdv_ht_kft, site, raw_az, raw_ran }
    """
    all_sigs: list  = []
    seen: set       = set()

    def _azran_to_latlon(site_lat, site_lon, az_deg, range_nm):
        import math
        R   = 6371.0
        rng = range_nm * 1.852          # nm → km
        az  = math.radians(az_deg)
        lat1, lon1 = math.radians(site_lat), math.radians(site_lon)
        lat2 = math.asin(math.sin(lat1) * math.cos(rng / R) +
                         math.cos(lat1) * math.sin(rng / R) * math.cos(az))
        lon2 = lon1 + math.atan2(math.sin(az) * math.sin(rng / R) * math.cos(lat1),
                                 math.cos(rng / R) - math.sin(lat1) * math.sin(lat2))
        return round(math.degrees(lat2), 4), round(math.degrees(lon2), 4)

    for site_id in site_ids:
        body, found_site = fetch_nexrad_l3_bytes([site_id], 'NTV', now)
        if body is None:
            continue

        try:
            from metpy.io import Level3File
            import io as _io
            l3 = Level3File(_io.BytesIO(body))
        except Exception as e:
            logger.warning("TVS %s: MetPy parse failed: %s", site_id, e)
            continue

        site_lat = float(getattr(l3, 'lat', 0) or 0)
        site_lon = float(getattr(l3, 'lon', 0) or 0)
        if abs(site_lat) < 0.1:
            continue

        # Dump raw tab text for debugging (visible at DEBUG log level)
        tab_text = ''
        try:
            tab_text = (l3.tab_pages or [''])[0] if l3.tab_pages else ''
            logger.debug("TVS %s raw tab:\n%s", found_site or site_id, tab_text[:2000])
        except Exception:
            pass

        try:
            # Match lines like:
            #   B0     244/231   TVS     0.5   0.0   9.5   9.5   112    96   112    0.0
            #   C0     244/243  ETVS     1.5   4.2   8.1   3.9    54    48    54    5.1
            # Some products omit the storm-id column when the TVS is associated
            # with a cell implicitly; we tolerate both formats.
            tvs_re = re.compile(
                r'^\s{0,6}([A-Z]\d+)?\s+'          # optional storm ID
                r'(\d{1,3})/\s*(\d{1,3})\s+'        # az / ran (deg / nm)
                r'(E?TVS)\s+'                        # feature type
                r'([\d.]+)\s+'                       # elev (deg)
                r'([\d.]+)\s+'                       # base (kft AGL)
                r'([\d.]+)\s+'                       # top  (kft AGL)
                r'([\d.]+)\s+'                       # depth (kft)
                r'(\d+)\s+'                          # LLDV (kt)
                r'(\d+)\s+'                          # AVGDV (kt)
                r'(\d+)',                            # MXDV (kt)
                re.MULTILINE,
            )
            for m in tvs_re.finditer(tab_text):
                storm_id  = m.group(1) or ''
                az_deg    = float(m.group(2))
                range_nm  = float(m.group(3))
                feat_type = m.group(4)              # 'TVS' or 'ETVS'
                elev      = float(m.group(5))
                base_kft  = float(m.group(6))
                top_kft   = float(m.group(7))
                depth_kft = float(m.group(8))
                lldv_kt   = int(m.group(9))
                mxdv_kt   = int(m.group(11))

                lat, lon = _azran_to_latlon(site_lat, site_lon, az_deg, range_nm)
                dedup = (found_site or site_id, round(lat, 1), round(lon, 1))
                if dedup in seen:
                    continue
                seen.add(dedup)

                all_sigs.append({
                    'storm_id':    storm_id,
                    'lat':         lat,
                    'lon':         lon,
                    'feature_type': feat_type,      # 'TVS' = surface, 'ETVS' = elevated
                    'elev_deg':    elev,
                    'base_kft':    base_kft,
                    'top_kft':     top_kft,
                    'depth_kft':   depth_kft,
                    'lldv_kt':     lldv_kt,         # low-level delta velocity (rotation strength)
                    'mxdv_kt':     mxdv_kt,         # max delta velocity
                    'site':        found_site or site_id,
                    'raw_az':      az_deg,
                    'raw_ran':     range_nm,
                })
        except Exception as e:
            logger.warning("TVS %s: tab_pages parse: %s", site_id, e)

    if all_sigs:
        logger.info("TVS: %d signature(s) from sites %s", len(all_sigs), site_ids)
    else:
        logger.debug("TVS: no signatures for sites %s", site_ids)
    return all_sigs
