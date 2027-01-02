"""
lightning_bp.py — GOES GLM (Geostationary Lightning Mapper) lightning feed.

Replaces the former Blitzortung WebSocket proxy. That feed was unofficial —
deliberately obfuscated protocol, server-side connections blocked — and is
permanently dead. GLM is an official NOAA L2 product on the AWS Open Data
program (anonymous access, no key), served as 20-second netCDF granules
(~3/min, ~250 KB each) with sub-minute latency.

GLM detects TOTAL lightning — in-cloud + cloud-to-ground flashes. In-cloud
activity is exactly what ground strike networks miss, but note GLM does NOT
classify individual flashes as IC vs CG (that requires a commercial ground
network), so the API never claims a flash type.

Endpoints:
  /api/lightning/recent — map overlay feed. Same response shape the frontend
      already polls ({strikes:[{lat,lon,t}], count, source_ok, ...}); optional
      ?since=<epoch> returns only flashes newer than that (minus a 60 s
      overlap) for cheap delta polling.
  /api/lightning/near?lat=..&lon=.. — "lightning near you": nearest flash
      (distance / bearing / age), cumulative counts within 10/30/50 mi,
      5-minute count trend, and a crude approaching/departing signal.

Ops:
  Kill-switch: CALM_LIGHTNING_DISABLED=true  (worker never starts; endpoints
      keep answering with source_ok=false).
  Bucket override: CALM_GLM_BUCKET (default noaa-goes19 = GOES-East, which
      covers all of CONUS; noaa-goes18 = GOES-West if Pacific coverage ever
      matters more).
"""
import logging
import math
import os
import re
import threading
import time
from collections import deque
from datetime import datetime, timedelta, timezone

from flask import Blueprint, jsonify, request

logger = logging.getLogger(__name__)

lightning_bp = Blueprint('lightning', __name__)

# Rolling buffer of (lat, lon, t_epoch) tuples, append order ≈ time order.
# Sized for outbreak days: GLM total-lightning rates over CONUS can sustain
# tens of flashes/second, so 15 min can genuinely reach tens of thousands.
_STRIKE_WINDOW_S = 900  # 15 min
_flashes: deque = deque(maxlen=60000)
_flashes_lock = threading.Lock()

# Cap the map payload — the overlay doesn't benefit from >4k points and the
# JSON stays comfortably small. /near always uses the full buffer.
_MAP_PAYLOAD_CAP = 4000

# CONUS + buffer — same box the Blitzortung proxy used.
_LAT_MIN, _LAT_MAX = 20.0, 55.0
_LON_MIN, _LON_MAX = -130.0, -55.0

_GLM_BUCKET = os.environ.get('CALM_GLM_BUCKET', 'noaa-goes19')
_DISABLED = os.environ.get('CALM_LIGHTNING_DISABLED', 'false').lower() in ('1', 'true', 'yes')
_POLL_INTERVAL_S = 20  # matches the granule cadence

# Worker health, read by both endpoints. last_ok_poll = last successful S3
# listing cycle; last_granule_t = start epoch of newest granule parsed
# (granules always contain flashes somewhere in the hemisphere, so this
# advances even when CONUS is quiet).
_state = {
    'thread': None,
    'running': False,
    'last_ok_poll': 0.0,
    'last_granule_t': 0,
    'granules_processed': 0,
}

# GLM key names embed the scan start: ..._G19_s20262272135000_e..._c....nc
#                                             sYYYYDDDHHMMSSt (t = tenths)
_KEY_START_RE = re.compile(r'_s(\d{4})(\d{3})(\d{2})(\d{2})(\d{2})\d_')


def _key_start_epoch(key: str) -> int | None:
    m = _KEY_START_RE.search(key)
    if not m:
        return None
    year, doy, hh, mm, ss = (int(g) for g in m.groups())
    dt = datetime(year, 1, 1, tzinfo=timezone.utc) + timedelta(days=doy - 1, hours=hh, minutes=mm, seconds=ss)
    return int(dt.timestamp())


def _hour_prefix(dt: datetime) -> str:
    return f"GLM-L2-LCFA/{dt.year}/{dt.timetuple().tm_yday:03d}/{dt.hour:02d}/"


def _parse_granule(body: bytes) -> list:
    """Extract good-quality CONUS flash (lat, lon) pairs from a GLM netCDF granule."""
    import netCDF4
    import numpy as np

    out = []
    ds = netCDF4.Dataset('glm_inmem.nc', mode='r', memory=body)
    try:
        lats = np.ma.filled(ds.variables['flash_lat'][:], 999.0)
        lons = np.ma.filled(ds.variables['flash_lon'][:], 999.0)
        if 'flash_quality_flag' in ds.variables:
            # DQF: 0 = good. Masked/undecodable → treat as bad.
            q = np.ma.filled(ds.variables['flash_quality_flag'][:], 1)
        else:
            q = np.zeros(len(lats), dtype='i1')
        for la, lo, dq in zip(lats, lons, q):
            if dq != 0:
                continue
            if not (_LAT_MIN <= la <= _LAT_MAX and _LON_MIN <= lo <= _LON_MAX):
                continue
            out.append((round(float(la), 4), round(float(lo), 4)))
    finally:
        ds.close()
    return out


def _glm_worker():
    """Background thread: poll the GLM bucket, keep _flashes populated."""
    import boto3
    from botocore import UNSIGNED
    from botocore.config import Config

    s3 = boto3.client(
        's3', region_name='us-east-1',
        config=Config(signature_version=UNSIGNED, connect_timeout=10, read_timeout=60,
                      retries={'max_attempts': 2}),
    )
    seen_keys: set = set()
    seen_order: deque = deque()

    while _state['running']:
        try:
            now_epoch = time.time()
            cutoff = now_epoch - _STRIKE_WINDOW_S
            now_dt = datetime.now(timezone.utc)
            # Current hour + the hour containing (now - window) covers both the
            # initial 15-min backfill and the hour-boundary rollover.
            prefixes = {_hour_prefix(now_dt), _hour_prefix(now_dt - timedelta(seconds=_STRIKE_WINDOW_S))}

            new_keys = []
            for prefix in sorted(prefixes):
                resp = s3.list_objects_v2(Bucket=_GLM_BUCKET, Prefix=prefix)
                for obj in resp.get('Contents', []):
                    key = obj['Key']
                    if key in seen_keys:
                        continue
                    t = _key_start_epoch(key)
                    if t is None or t < cutoff:
                        continue
                    new_keys.append((key, t))

            for key, t in sorted(new_keys):
                body = s3.get_object(Bucket=_GLM_BUCKET, Key=key)['Body'].read()
                pts = _parse_granule(body)
                if pts:
                    with _flashes_lock:
                        for la, lo in pts:
                            _flashes.append((la, lo, t))
                seen_keys.add(key)
                seen_order.append(key)
                _state['last_granule_t'] = max(_state['last_granule_t'], t)
                _state['granules_processed'] += 1

            # Prune expired flashes from the left (append order ≈ time order).
            with _flashes_lock:
                while _flashes and _flashes[0][2] < cutoff:
                    _flashes.popleft()
            while len(seen_order) > 4000:
                seen_keys.discard(seen_order.popleft())

            _state['last_ok_poll'] = time.time()
        except Exception as e:
            logger.warning('GLM lightning worker: poll failed (%s: %s)', type(e).__name__, e)
        time.sleep(_POLL_INTERVAL_S)


def start_lightning_worker():
    """Start the background GLM poller (called from app startup)."""
    if _DISABLED:
        logger.warning('GLM lightning worker disabled via CALM_LIGHTNING_DISABLED')
        return
    if _state['thread'] and _state['thread'].is_alive():
        return
    _state['running'] = True
    _state['thread'] = threading.Thread(target=_glm_worker, daemon=True, name='glm-lightning')
    _state['thread'].start()
    logger.info('GLM lightning worker started (bucket=%s)', _GLM_BUCKET)


def _source_ok() -> bool:
    t = _state['thread']
    return bool(t and t.is_alive() and (time.time() - _state['last_ok_poll']) < 180)


def _data_age_s():
    return int(time.time() - _state['last_granule_t']) if _state['last_granule_t'] else None


_SOURCE_LABEL = f"GOES-East GLM ({_GLM_BUCKET})"
_TOTAL_LIGHTNING_NOTE = ('Total lightning — in-cloud + cloud-to-ground flashes. '
                         'GLM does not classify individual flashes as IC vs CG.')


@lightning_bp.route('/api/lightning/recent', methods=['GET'])
def lightning_recent():
    """Map overlay feed: flashes from the last 15 minutes (optionally ?since=)."""
    now = time.time()
    cutoff = now - _STRIKE_WINDOW_S
    since = request.args.get('since', type=int)
    # 60 s overlap so delta polls can't lose a granule that landed while the
    # previous response was being built; the client dedupes.
    min_t = max(cutoff, since - 60) if since else cutoff

    with _flashes_lock:
        pts = [p for p in _flashes if p[2] >= min_t]

    truncated = len(pts) > _MAP_PAYLOAD_CAP
    if truncated:
        pts = pts[-_MAP_PAYLOAD_CAP:]

    return jsonify({
        'strikes': [{'lat': p[0], 'lon': p[1], 't': p[2]} for p in pts],
        'count': len(pts),
        'truncated': truncated,
        'source_ok': _source_ok(),
        'source': _SOURCE_LABEL,
        'note': _TOTAL_LIGHTNING_NOTE,
        'window_s': _STRIKE_WINDOW_S,
        'data_age_s': _data_age_s(),
        'generated_utc': datetime.now(timezone.utc).isoformat(),
    })


_EARTH_R_MI = 3958.8
_COMPASS = ['N', 'NNE', 'NE', 'ENE', 'E', 'ESE', 'SE', 'SSE',
            'S', 'SSW', 'SW', 'WSW', 'W', 'WNW', 'NW', 'NNW']


def _haversine_mi(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dp, dl = math.radians(lat2 - lat1), math.radians(lon2 - lon1)
    a = math.sin(dp / 2) ** 2 + math.cos(p1) * math.cos(p2) * math.sin(dl / 2) ** 2
    return 2 * _EARTH_R_MI * math.asin(math.sqrt(a))


def _compass(lat1, lon1, lat2, lon2):
    p1, p2 = math.radians(lat1), math.radians(lat2)
    dl = math.radians(lon2 - lon1)
    y = math.sin(dl) * math.cos(p2)
    x = math.cos(p1) * math.sin(p2) - math.sin(p1) * math.cos(p2) * math.cos(dl)
    brg = (math.degrees(math.atan2(y, x)) + 360) % 360
    return _COMPASS[int((brg + 11.25) // 22.5) % 16]


@lightning_bp.route('/api/lightning/near', methods=['GET'])
def lightning_near():
    """Proximity summary for a point: nearest flash, ring counts, trend."""
    lat = request.args.get('lat', type=float)
    lon = request.args.get('lon', type=float)
    if lat is None or lon is None or not (-90 <= lat <= 90) or not (-180 <= lon <= 180):
        return jsonify({'error': 'lat and lon query params required'}), 400

    now = time.time()
    base = {
        'source_ok': _source_ok(),
        'source': _SOURCE_LABEL,
        'note': _TOTAL_LIGHTNING_NOTE,
        'window_s': _STRIKE_WINDOW_S,
        'data_age_s': _data_age_s(),
        'generated_utc': datetime.now(timezone.utc).isoformat(),
    }

    if not (_LAT_MIN <= lat <= _LAT_MAX and _LON_MIN <= lon <= _LON_MAX):
        return jsonify({**base, 'outside_coverage': True, 'level': 'none',
                        'nearest': None, 'counts': {'r10': 0, 'r30': 0, 'r50': 0},
                        'trend': None, 'motion': None, 'total_conus': 0})

    cutoff = now - _STRIKE_WINDOW_S
    with _flashes_lock:
        snapshot = [p for p in _flashes if p[2] >= cutoff]

    # Cheap bbox prefilter (~80 mi) before haversine.
    dlat = 80.0 / 69.0
    dlon = 80.0 / (69.0 * max(0.3, math.cos(math.radians(lat))))
    local = [p for p in snapshot
             if abs(p[0] - lat) <= dlat and abs(p[1] - lon) <= dlon]

    nearest = None
    r10 = r30 = r50 = 0
    recent5_r30 = prev5_r30 = 0
    old_half_min = new_half_min = None
    old_half_n = new_half_n = 0
    half_t = now - _STRIKE_WINDOW_S / 2

    for la, lo, t in local:
        d = _haversine_mi(lat, lon, la, lo)
        if nearest is None or d < nearest[0]:
            nearest = (d, la, lo, t)
        if d <= 50:
            r50 += 1
            if d <= 30:
                r30 += 1
                if d <= 10:
                    r10 += 1
                if t >= now - 300:
                    recent5_r30 += 1
                elif t >= now - 600:
                    prev5_r30 += 1
            # Approach signal: min distance in each half of the window.
            if t >= half_t:
                new_half_n += 1
                new_half_min = d if new_half_min is None else min(new_half_min, d)
            else:
                old_half_n += 1
                old_half_min = d if old_half_min is None else min(old_half_min, d)

    nearest_out = None
    if nearest:
        d, la, lo, t = nearest
        nearest_out = {
            'dist_mi': round(d, 1),
            'bearing': _compass(lat, lon, la, lo),
            'age_s': int(now - t),
            'lat': la, 'lon': lo,
        }

    if not nearest or nearest[0] > 50:
        level = 'none'
    elif nearest[0] > 30:
        level = 'distant'
    elif nearest[0] > 10:
        level = 'nearby'
    else:
        level = 'close'

    trend = None
    if recent5_r30 or prev5_r30:
        step = max(3, 0.3 * prev5_r30)
        direction = ('increasing' if recent5_r30 >= prev5_r30 + step
                     else 'decreasing' if recent5_r30 <= prev5_r30 - step
                     else 'steady')
        trend = {'recent5_r30': recent5_r30, 'prev5_r30': prev5_r30, 'dir': direction}

    motion = None
    if old_half_n >= 3 and new_half_n >= 3:
        if new_half_min <= old_half_min - 5:
            motion = 'approaching'
        elif new_half_min >= old_half_min + 5:
            motion = 'departing'

    return jsonify({**base,
                    'level': level,
                    'nearest': nearest_out,
                    'counts': {'r10': r10, 'r30': r30, 'r50': r50},
                    'trend': trend,
                    'motion': motion,
                    'total_conus': len(snapshot)})
