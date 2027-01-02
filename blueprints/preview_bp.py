"""
blueprints/preview_bp.py

Serves the CALM design-preview UI at /preview/ and exposes lightweight
data endpoints that pull from the same Redis cache and SQLite DB as the
main app.  Registered in app.py with:

    from blueprints.preview_bp import preview_bp
    app.register_blueprint(preview_bp)

Routes:
  GET /preview/             → serves design-preview/index.html
  GET /api/preview/data/predictions   → top predictions from cache
  GET /api/preview/data/alerts        → live NWS alerts
  GET /api/preview/data/stats         → accuracy stats + SPC table
  GET /api/preview/data/prediction/<id> → single prediction detail
"""

import os
import re
import json
import math
import time
import sqlite3
import logging
import threading
import contextlib
from datetime import datetime, timezone, timedelta
from pathlib import Path

import base64
import requests
from urllib.parse import unquote
from flask import Blueprint, jsonify, send_file, request, current_app, Response

from utils import tier_history

logger = logging.getLogger(__name__)

# Keep preview scoring aligned with the main NWS warning validation policy.
NWS_LEAD_TIME_MAX_MINUTES = int(os.getenv("NWS_LEAD_TIME_MAX_MINUTES", "240"))
SCAN_METRICS_KEY = os.getenv("SCAN_METRICS_KEY", "calm:scan_metrics")

# Dev/debug routes: disabled in production unless CALM_DEV_ROUTES=1
_DEV_ROUTES_ENABLED = os.getenv("CALM_DEV_ROUTES", "0").strip().lower() in {"1", "true", "yes"}

# Push kill-switch: set CALM_PUSH_ENABLED=1 to re-enable once distance filter is verified
_PUSH_ENABLED = os.getenv("CALM_PUSH_ENABLED", "0").strip().lower() in {"1", "true", "yes"}

# VAPID key encryption: set VAPID_FERNET_KEY to a Fernet key to encrypt the private key at rest.
# Generate with: python -c "from cryptography.fernet import Fernet; print(Fernet.generate_key().decode())"
# If unset, the private key is stored as plaintext (backward-compatible but less secure).
_VAPID_FERNET_KEY = os.getenv("VAPID_FERNET_KEY", "").strip()


def _fernet_encrypt(plaintext: str) -> str:
    """Encrypt a string with Fernet. Returns ciphertext prefixed with 'fernet:' marker."""
    from cryptography.fernet import Fernet
    f = Fernet(_VAPID_FERNET_KEY.encode())
    return "fernet:" + f.encrypt(plaintext.encode()).decode()


def _fernet_decrypt(value: str) -> str:
    """Decrypt a 'fernet:'-prefixed value. Returns plaintext unchanged if not encrypted."""
    if not value.startswith("fernet:"):
        return value
    from cryptography.fernet import Fernet
    f = Fernet(_VAPID_FERNET_KEY.encode())
    return f.decrypt(value[7:].encode()).decode()

# Thread locks for shared mutable module-level state
_vapid_lock = threading.Lock()
_stats_lock = threading.Lock()


class _SimpleRateLimiter:
    """Thread-safe in-memory sliding-window rate limiter (no external deps)."""

    def __init__(self, max_calls: int, window_seconds: int):
        self._max = max_calls
        self._window = window_seconds
        self._lock = threading.Lock()
        self._hits: dict[str, list[float]] = {}

    def is_allowed(self, key: str) -> bool:
        now = time.time()
        with self._lock:
            times = self._hits.get(key, [])
            times = [t for t in times if now - t < self._window]
            if len(times) >= self._max:
                self._hits[key] = times
                return False
            times.append(now)
            self._hits[key] = times
            return True


# 10 push-subscribe/location calls per IP per minute
_push_limiter = _SimpleRateLimiter(max_calls=10, window_seconds=60)

# ── Web Push / VAPID ──────────────────────────────────────────────────────────
try:
    from pywebpush import webpush, WebPushException
    _PUSH_AVAILABLE = True
except ImportError:
    _PUSH_AVAILABLE = False
    logger.warning("pywebpush not installed — push notifications disabled")

VAPID_MAILTO = os.getenv("VAPID_MAILTO", "mailto:admin@example.com")
_vapid_cache: dict = {}  # populated lazily by _init_vapid()


def _init_vapid() -> dict:
    """Return {"private": ..., "public": ...} VAPID keys, auto-generating if needed."""
    global _vapid_cache
    # Fast path: already populated (lock-free read is safe for dict identity check)
    if _vapid_cache:
        return _vapid_cache

    with _vapid_lock:
        # Re-check inside lock in case another thread populated it while we waited
        if _vapid_cache:
            return _vapid_cache

        priv = os.getenv("VAPID_PRIVATE_KEY", "")
        pub  = os.getenv("VAPID_PUBLIC_KEY",  "")
        if priv and pub:
            _vapid_cache = {"private": priv, "public": pub}
            return _vapid_cache

        if not _PUSH_AVAILABLE:
            return {}

        # Try DB-stored keys (generated on a previous run)
        try:
            with contextlib.closing(_get_db()) as conn:
                r1 = conn.execute("SELECT value FROM push_config WHERE key='vapid_private'").fetchone()
                r2 = conn.execute("SELECT value FROM push_config WHERE key='vapid_public'").fetchone()
            if r1 and r2:
                priv_stored = r1["value"]
                # Decrypt if stored with Fernet encryption
                if _VAPID_FERNET_KEY:
                    try:
                        priv_stored = _fernet_decrypt(priv_stored)
                    except Exception as e:
                        logger.error("VAPID private key decryption failed: %s", e)
                        return {}
                _vapid_cache = {"private": priv_stored, "public": r2["value"]}
                return _vapid_cache
        except Exception:
            pass

        # Auto-generate a new key pair and persist it
        try:
            from cryptography.hazmat.primitives.asymmetric import ec
            from cryptography.hazmat.primitives.serialization import Encoding, PublicFormat
            key = ec.generate_private_key(ec.SECP256R1())
            priv_bytes = key.private_numbers().private_value.to_bytes(32, 'big')
            pub_bytes  = key.public_key().public_bytes(Encoding.X962, PublicFormat.UncompressedPoint)
            priv = base64.urlsafe_b64encode(priv_bytes).decode().rstrip("=")
            pub  = base64.urlsafe_b64encode(pub_bytes).decode().rstrip("=")

            # Encrypt private key before storing if a Fernet key is configured
            priv_to_store = _fernet_encrypt(priv) if _VAPID_FERNET_KEY else priv

            with contextlib.closing(_get_db()) as conn:
                conn.execute("CREATE TABLE IF NOT EXISTS push_config (key TEXT PRIMARY KEY, value TEXT)")
                # INSERT OR IGNORE then SELECT ensures one canonical key even under race
                conn.execute("INSERT OR IGNORE INTO push_config VALUES ('vapid_private', ?)", (priv_to_store,))
                conn.execute("INSERT OR IGNORE INTO push_config VALUES ('vapid_public',  ?)", (pub,))
                conn.commit()
                r1 = conn.execute("SELECT value FROM push_config WHERE key='vapid_private'").fetchone()
                r2 = conn.execute("SELECT value FROM push_config WHERE key='vapid_public'").fetchone()
            if r1 and r2:
                _vapid_cache = {"private": priv, "public": r2["value"]}
                logger.info("CALM push: VAPID key pair ready%s",
                            " (private key encrypted at rest)" if _VAPID_FERNET_KEY else " (plaintext — set VAPID_FERNET_KEY to encrypt)")
            else:
                logger.error("VAPID key generation failed: DB read-back returned nothing")
                return {}
        except Exception as e:
            logger.error("VAPID key generation failed: %s", e)
            return {}

    return _vapid_cache


def _ensure_push_tables():
    try:
        conn = _get_db()
        conn.execute("""
            CREATE TABLE IF NOT EXISTS push_subscriptions (
                endpoint  TEXT PRIMARY KEY,
                p256dh    TEXT NOT NULL,
                auth      TEXT NOT NULL,
                lat       REAL,
                lon       REAL,
                created_at TEXT DEFAULT CURRENT_TIMESTAMP
            )
        """)
        # Migrate existing table — add lat/lon if not present
        existing = {r[1] for r in conn.execute("PRAGMA table_info(push_subscriptions)").fetchall()}
        if "lat" not in existing:
            conn.execute("ALTER TABLE push_subscriptions ADD COLUMN lat REAL")
        if "lon" not in existing:
            conn.execute("ALTER TABLE push_subscriptions ADD COLUMN lon REAL")
        conn.execute("""
            CREATE TABLE IF NOT EXISTS push_config (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)
        conn.commit()
        conn.close()
    except Exception as e:
        logger.warning("push table init failed: %s", e)


def send_push_for_prediction(prediction: dict):
    """Send a browser push notification to all subscribers for a high/extreme prediction.
    Called from app.py after scan_complete — safe to call from any thread.

    Gated by CALM_PUSH_ENABLED=1. Disabled by default due to Vrot-override false positives
    sending nationwide alerts. Re-enable only after verifying per-subscription lat/lon storage.
    """
    if not _PUSH_ENABLED:
        logger.debug("Push notification skipped (disabled): %s", prediction.get("location", "?"))
        return
    if not _PUSH_AVAILABLE:
        return
    keys = _init_vapid()
    if not keys:
        return

    risk = (prediction.get("risk_level") or "").lower()
    fc   = prediction.get("formation_chance", 0)
    loc  = prediction.get("location", "Unknown area")
    title = f"CALM · {'Extreme' if risk == 'extreme' else 'High'} elevated risk area"
    body  = f"{loc} — {fc}% estimated tornado risk (CALM ML)"

    payload = json.dumps({
        "title": title,
        "body":  body,
        "icon":  "/preview/logo",
        "badge": "/preview/favicon",
        "data":  {"url": "/preview", "id": prediction.get("id")},
        "tag":   f"calm-{prediction.get('id', 'pred')}",
    })

    pred_lat = prediction.get("lat")
    pred_lon = prediction.get("lon")
    RADIUS_MI = 30  # send push only to subscribers within this distance

    try:
        with contextlib.closing(_get_db()) as conn:
            subs = [dict(r) for r in conn.execute(
                "SELECT endpoint, p256dh, auth, lat, lon FROM push_subscriptions"
            ).fetchall()]
    except Exception:
        return

    def _within(sub):
        if pred_lat is None or pred_lon is None:
            return True  # no prediction coords → send to everyone
        if sub.get("lat") is None or sub.get("lon") is None:
            return True  # subscriber has no location → send (opt-in-safe)
        dlat = (sub["lat"] - pred_lat) * 69
        dlon = (sub["lon"] - pred_lon) * 69 * math.cos(math.radians(pred_lat))
        return math.sqrt(dlat * dlat + dlon * dlon) <= RADIUS_MI

    subs = [s for s in subs if _within(s)]

    dead = []
    for sub in subs:
        try:
            webpush(
                subscription_info={
                    "endpoint": sub["endpoint"],
                    "keys": {"p256dh": sub["p256dh"], "auth": sub["auth"]},
                },
                data=payload,
                vapid_private_key=keys["private"],
                vapid_claims={"sub": VAPID_MAILTO},
            )
        except WebPushException as e:
            if e.response and e.response.status_code in (404, 410):
                dead.append(sub["endpoint"])
            else:
                logger.warning("Push send failed for %s: %s", sub["endpoint"][:40], e)
        except Exception as e:
            logger.warning("Push error: %s", e)

    if dead:
        try:
            with contextlib.closing(_get_db()) as conn:
                for ep in dead:
                    conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (ep,))
                conn.commit()
        except Exception:
            pass

preview_bp = Blueprint("preview", __name__)

# ── Config pulled from env (same values used by main app) ─────────────────────
DB_PATH    = os.getenv("DB_PATH", "tornado_predictions.db")
REDIS_URL  = os.getenv("REDIS_URL")
HTML_PATH  = Path(__file__).parent.parent / "design-preview" / "index.html"

# Stats cache — keyed by range string; recomputation is expensive (N SQL queries per SPC report)
_stats_cache: dict = {}  # range_key → {"data": ..., "ts": float}
STATS_CACHE_TTL = 10 * 60  # 10 minutes

# ── Helpers ───────────────────────────────────────────────────────────────────

def _get_redis():
    """Return a Redis client or None if Redis is unavailable."""
    if not REDIS_URL:
        return None
    try:
        import redis
        rc = redis.Redis.from_url(REDIS_URL, decode_responses=True, socket_timeout=2)
        rc.ping()
        return rc
    except Exception:
        return None


def _get_db():
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _risk_to_sev(risk_level: str) -> str:
    """Map CALM risk_level → design severity token."""
    return {
        "extreme": "extreme",
        "high":    "high",
        "moderate": "moderate",
    }.get((risk_level or "low").lower(), "low")


def _risk_to_label(risk_level: str, formation_chance: int) -> str:
    m = {
        "extreme": "EXTREME · very high risk estimate",
        "high":    "HIGH · elevated risk",
        "moderate": "MODERATE · favorable env.",
        "low":     "LOW · watch-level signal",
    }
    return m.get((risk_level or "low").lower(), "LOW · watch-level signal")


def _shear_knots(pred: dict):
    """0-6 km wind shear in knots as a number, or None.

    Live scans carry a numeric wind_shear; DB rows only have text ("54 knots").
    """
    raw = pred.get("wind_shear")
    if raw is None:
        raw = pred.get("shear")
    m = re.match(r"\s*(\d+(?:\.\d+)?)", str(raw)) if raw is not None else None
    return float(m.group(1)) if m else None


def _fmt_time(iso: str) -> str:
    """Convert ISO UTC string to 'H:MM AM CDT' display string."""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        cdt = dt.astimezone(timezone(timedelta(hours=-5)))  # CDT = UTC-5
        # Use int() to strip leading zero cross-platform (%-I is Linux-only)
        hour = int(cdt.strftime("%I"))
        return f"{hour}:{cdt.strftime('%M %p')} CDT"
    except Exception:
        return iso[:16] if iso else ""


def _fmt_date(iso: str) -> str:
    """Convert ISO UTC string to 'Mon DD, YYYY' display string."""
    try:
        dt = datetime.fromisoformat(iso.replace("Z", "+00:00"))
        cdt = dt.astimezone(timezone(timedelta(hours=-5)))
        return cdt.strftime("%b %-d, %Y")
    except Exception:
        return iso[:10] if iso else ""


def _haversine_km(lat1, lon1, lat2, lon2) -> float:
    R = 6371.0
    dlat = math.radians(lat2 - lat1)
    dlon = math.radians(lon2 - lon1)
    a = math.sin(dlat / 2) ** 2 + math.cos(math.radians(lat1)) * math.cos(math.radians(lat2)) * math.sin(dlon / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


# ── Projected storm path (dashed wedge on the live map) ───────────────────────
# Kill-switch: set CALM_PATH_POLYGONS_DISABLED=true and restart the app
# container — the wedge drops out of the API payload and the frontend
# falls back to dot-only rendering. No frontend change needed.

PATH_WINDOW_MINUTES     = 40    # how far ahead the wedge projects
PATH_MIN_SPEED_KMH      = 8     # below this the storm is ~stationary → no wedge
PATH_MAX_SPEED_KMH      = 130   # above this the chain matched the wrong cell
# Predictions for the same cell are NOT written every scan — dedup/cooldown
# spaces them 25-85 min apart in practice. Hops therefore accept a wide time
# window but gate on the implied speed so we still refuse to chain two
# different storms into one fake track.
PATH_HOP_MIN_MINUTES    = 5     # ignore same-scan siblings
PATH_HOP_MAX_MINUTES    = 50    # max lookback per hop
PATH_HOP_MAX_KM         = 90    # hard cap on hop displacement
PATH_HOP_MAX_KMH        = 140   # implied-speed cap per hop
PATH_MIN_SPAN_MINUTES   = 15    # min time span across chained positions
PATH_CHAIN_MAX_SPEED_KMH = 100  # chained-DB motion above this is distrusted
PATH_CHAIN_MAX_BEARING_DEV = 45 # max hop deviation from overall bearing (deg)
PATH_SCIT_MATCH_KM      = 40    # max distance detection ↔ SCIT cell centroid
PATH_NEAR_HALF_WIDTH_KM = 4.0   # wedge half-width at the detection point
PATH_FLARE              = math.tan(math.radians(15))  # ±15° bearing uncertainty
PATH_FAR_HALF_WIDTH_MAX_KM = 13.0


def _path_polygons_disabled() -> bool:
    return os.getenv("CALM_PATH_POLYGONS_DISABLED", "false").strip().lower() in {"1", "true", "yes"}


def _bearing_deg(lat1, lon1, lat2, lon2) -> float:
    """Bearing FROM point1 TO point2 in degrees (0=N, 90=E)."""
    la1, lo1, la2, lo2 = map(math.radians, [lat1, lon1, lat2, lon2])
    x = math.sin(lo2 - lo1) * math.cos(la2)
    y = math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(lo2 - lo1)
    return (math.degrees(math.atan2(x, y)) + 360) % 360


def _move_point(lat, lon, bearing_deg, dist_km):
    """Destination point given start, bearing (deg), and distance (km)."""
    R = 6371.0
    d = dist_km / R
    la1, lo1, brng = math.radians(lat), math.radians(lon), math.radians(bearing_deg)
    la2 = math.asin(math.sin(la1) * math.cos(d) + math.cos(la1) * math.sin(d) * math.cos(brng))
    lo2 = lo1 + math.atan2(math.sin(brng) * math.sin(d) * math.cos(la1),
                           math.cos(d) - math.sin(la1) * math.sin(la2))
    return round(math.degrees(la2), 4), round(math.degrees(lo2), 4)


_PATH_WARM_LOCK = threading.Lock()
_PATH_WARMING: set = set()


def _scit_cells_near(lat, lon):
    """Radar-truth cell motions (NEXRAD NST / SCIT) near a point, from Redis.

    Never blocks on S3: a cold cache kicks off a background warm and returns
    None — the wedge simply appears on a later poll (UI polls every ~60 s,
    cache TTL 5 min). Quiet radars cache an empty list so they don't re-warm
    on every poll."""
    rc = _get_redis()
    if not rc:
        return None
    key = f"calm:path_cells:{round(lat, 1):.1f}:{round(lon, 1):.1f}"
    try:
        cached = rc.get(key)
        if cached is not None:
            return json.loads(cached)
    except Exception:
        return None

    with _PATH_WARM_LOCK:
        if key in _PATH_WARMING:
            return None
        _PATH_WARMING.add(key)

    def _warm(wlat=lat, wlon=lon, wkey=key):
        try:
            from utils.nexrad_fetcher import fetch_storm_tracking_info, get_nearest_nexrad_sites
            sites = get_nearest_nexrad_sites(wlat, wlon, 3)
            cells = fetch_storm_tracking_info(sites, datetime.now(timezone.utc)) if sites else []
            rc2 = _get_redis()
            if rc2:
                rc2.setex(wkey, 300, json.dumps(cells))
        except Exception as e:
            logger.warning("preview: SCIT warm failed for %s: %s", wkey, e)
        finally:
            with _PATH_WARM_LOCK:
                _PATH_WARMING.discard(wkey)

    threading.Thread(target=_warm, daemon=True, name=f"scit-warm-{key}").start()
    return None


def _angle_diff(a, b):
    """Smallest signed angular difference a-b in degrees (-180, 180]."""
    return ((a - b + 180) % 360) - 180


def _prediction_history(now_utc):
    """Recent ML prediction positions (last 90 min) used for motion chaining."""
    try:
        conn = _get_db()
        rows = conn.execute(
            """SELECT lat, lon, COALESCE(prediction_time, timestamp) AS ts
               FROM predictions
               WHERE timestamp >= datetime('now', '-90 minutes')
                 AND is_ml_prediction = 1
                 AND lat IS NOT NULL AND lon IS NOT NULL
               ORDER BY timestamp DESC LIMIT 400"""
        ).fetchall()
        conn.close()
    except Exception as e:
        logger.warning("preview: path history read failed: %s", e)
        return []
    out = []
    for r in rows:
        try:
            ts = datetime.fromisoformat(str(r["ts"]).replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            out.append((float(r["lat"]), float(r["lon"]), ts))
        except Exception:
            continue
    return out


def _chain_motion(lat, lon, ts, history):
    """Fallback motion from chained DB predictions. Deliberately strict —
    sparse write cadence means a loose nearest-neighbor happily chains two
    DIFFERENT cells in the same squall line into a fake 80-mph track (seen
    live 2026-07-31). Requires ≥3 positions with consistent hop bearings."""
    positions = [(float(lat), float(lon), ts)]
    for _ in range(4):
        ref_lat, ref_lon, ref_ts = positions[-1]
        best, best_d = None, PATH_HOP_MAX_KM
        for hlat, hlon, hts in history:
            dt_min = (ref_ts - hts).total_seconds() / 60
            if dt_min < PATH_HOP_MIN_MINUTES or dt_min > PATH_HOP_MAX_MINUTES:
                continue
            d = _haversine_km(ref_lat, ref_lon, hlat, hlon)
            if d / (dt_min / 60) > PATH_HOP_MAX_KMH:
                continue  # would imply an impossible cell speed
            if d < best_d:
                best_d, best = d, (hlat, hlon, hts)
        if not best:
            break
        positions.append(best)

    if len(positions) < 3:
        return None
    newest, oldest = positions[0], positions[-1]
    span_min = (newest[2] - oldest[2]).total_seconds() / 60
    if span_min < PATH_MIN_SPAN_MINUTES:
        return None
    dist_km = _haversine_km(oldest[0], oldest[1], newest[0], newest[1])
    speed_kmh = dist_km / (span_min / 60)
    if not (PATH_MIN_SPEED_KMH <= speed_kmh <= PATH_CHAIN_MAX_SPEED_KMH):
        return None
    brng = _bearing_deg(oldest[0], oldest[1], newest[0], newest[1])
    # Every hop must roughly agree with the overall bearing — a zigzag
    # means the chain jumped between cells, not that a storm turned 90°.
    for i in range(len(positions) - 1):
        nwr, oldr = positions[i], positions[i + 1]
        hop_b = _bearing_deg(oldr[0], oldr[1], nwr[0], nwr[1])
        if abs(_angle_diff(hop_b, brng)) > PATH_CHAIN_MAX_BEARING_DEV:
            return None
    return speed_kmh, brng, len(positions)


def _project_storm_path(lat, lon, ts_raw, now_utc, history, scit_cells=None):
    """Return an NWS-style projected wedge dict for a detection, or None when
    motion can't be established (dot-only fallback).

    Motion source priority:
      1. nexrad_scit — nearest SCIT cell with established motion within 40 km
         (radar truth, same vector NWS forecasters see)
      2. prediction_chain — strict chained-DB fallback
    """
    if lat is None or lon is None:
        return None
    try:
        ts = datetime.fromisoformat(str(ts_raw).replace("Z", "+00:00"))
        if ts.tzinfo is None:
            ts = ts.replace(tzinfo=timezone.utc)
    except Exception:
        ts = now_utc

    speed_kmh = brng = None
    motion_source = None
    n_positions = 1
    if scit_cells:
        best, best_d = None, PATH_SCIT_MATCH_KM
        for c in scit_cells:
            try:
                if c.get("new_cell") or c.get("direction_deg") is None:
                    continue
                d = _haversine_km(float(lat), float(lon), float(c["lat"]), float(c["lon"]))
            except Exception:
                continue
            if d < best_d:
                best_d, best = d, c
        if best and (best.get("speed_kmh") or 0) > 0:
            speed_kmh = float(best["speed_kmh"])
            brng = float(best["direction_deg"])
            motion_source = "nexrad_scit"

    if speed_kmh is None and history:
        chained = _chain_motion(lat, lon, ts, history)
        if chained:
            speed_kmh, brng, n_positions = chained
            motion_source = "prediction_chain"

    if speed_kmh is None:
        return None
    if not (PATH_MIN_SPEED_KMH <= speed_kmh <= PATH_MAX_SPEED_KMH):
        return None

    # Truncated wedge: starts 3 km behind the detection, extends 40 min
    # downstream (clamped 24–48 km ≈ 15–30 mi), flaring ±15° with distance.
    fwd_km = min(max(speed_kmh * PATH_WINDOW_MINUTES / 60, 24.0), 48.0)
    far_half = min(PATH_NEAR_HALF_WIDTH_KM + fwd_km * PATH_FLARE, PATH_FAR_HALF_WIDTH_MAX_KM)
    back_lat, back_lon = _move_point(lat, lon, (brng + 180) % 360, 3.0)
    tip_lat, tip_lon = _move_point(lat, lon, brng, fwd_km)
    left, right = (brng - 90) % 360, (brng + 90) % 360
    poly = [
        _move_point(back_lat, back_lon, left, PATH_NEAR_HALF_WIDTH_KM),
        _move_point(back_lat, back_lon, right, PATH_NEAR_HALF_WIDTH_KM),
        _move_point(tip_lat, tip_lon, right, far_half),
        _move_point(tip_lat, tip_lon, left, far_half),
    ]
    return {
        "polygon": [[a, b] for a, b in poly],
        "bearing_deg": round(brng, 1),
        "speed_mph": round(speed_kmh * 0.621371),
        "speed_kmh": round(speed_kmh, 1),
        "distance_mi": round(fwd_km * 0.621371),
        "minutes": PATH_WINDOW_MINUTES,
        "motion_source": motion_source,
        "n_positions": n_positions,
    }


def _alert_sev(event: str) -> str:
    ev = (event or "").lower()
    if "tornado warning" in ev:  return "warning"
    if "tornado watch"   in ev:  return "watch"
    if "thunderstorm"    in ev:  return "svr"
    if "flood"           in ev:  return "flood"
    return "watch"


def _parse_utc(value):
    if not value:
        return None
    try:
        dt = datetime.fromisoformat(str(value).replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        return None


def _iso_or_none(dt):
    return dt.isoformat() if dt else None


def _prediction_freshness(pred: dict, now: datetime | None = None) -> dict:
    """Return a per-prediction freshness contract for the preview UI."""
    now = now or datetime.now(timezone.utc)
    issued = _parse_utc(pred.get("timestamp") or pred.get("prediction_time"))
    valid_until = _parse_utc(pred.get("valid_until_utc"))
    if not valid_until and issued:
        valid_until = issued + timedelta(minutes=45)
    radar_meta = pred.get("radar_metadata") or {}
    radar_valid = _parse_utc(
        pred.get("radar_valid_time_utc")
        or radar_meta.get("valid_time_utc")
        or pred.get("timestamp")
    )
    env_valid = _parse_utc(
        pred.get("environment_valid_time_utc")
        or pred.get("indices_valid_time_utc")
        or pred.get("timestamp")
    )
    stale_reasons = []
    if valid_until and valid_until <= now:
        stale_reasons.append("prediction_window_expired")
    if issued and not pred.get("valid_until_utc"):
        _tds_vrot = bool(pred.get("vrot_override")) and bool(pred.get("tds_detected"))
        _vrot_only = bool(pred.get("vrot_override")) and not bool(pred.get("tds_detected"))
        _stale_sec = 90 * 60 if _tds_vrot else (60 * 60 if _vrot_only else 45 * 60)
        if (now - issued).total_seconds() > _stale_sec:
            stale_reasons.append("fallback_age_window_expired")
    if not issued:
        stale_reasons.append("prediction_issue_time_missing")
    if radar_meta.get("quality") == "far" or pred.get("radar_quality") == "far":
        stale_reasons.append("radar_sampling_far_range")
    return {
        "generated_at_utc": now.isoformat(),
        "prediction_issued_utc": _iso_or_none(issued),
        "prediction_valid_until_utc": _iso_or_none(valid_until),
        "radar_valid_time_utc": _iso_or_none(radar_valid),
        "environment_valid_time_utc": _iso_or_none(env_valid),
        "spc_outlook_valid_time_utc": None,
        "nws_alerts_fetched_utc": None,
        "is_stale": bool(stale_reasons),
        "stale_reasons": stale_reasons,
    }



def _prediction_operational_basis(pred: dict) -> dict:
    """Separate experimental CALM probability from actionable urgency."""
    prob_raw = pred.get("calm_probability")
    if prob_raw is None:
        prob_raw = pred.get("probability")
    if prob_raw is None:
        prob_raw = pred.get("tornado_probability")
    if prob_raw is None and pred.get("formation_chance") is not None:
        try:
            prob_raw = float(pred.get("formation_chance")) / 100.0
        except Exception:
            prob_raw = None
    try:
        prob = float(prob_raw or 0.0)
    except Exception:
        prob = 0.0
    if prob > 1.0:
        prob = prob / 100.0
    prob = max(0.0, min(1.0, prob))

    risk = (pred.get("risk_level") or pred.get("risk") or "").lower()
    radar_rotation = bool(pred.get("vrot_override") or (float(pred.get("vrot_kt") or 0) >= 50))
    nws_overlap = bool(pred.get("nws_alert") or pred.get("nws_warning_overlap") or pred.get("official_warning_overlap"))
    spc_overlap = bool(pred.get("spc_outlook_overlap") or pred.get("spc_overlap") or pred.get("spc_risk"))

    try:
        stp = float(pred.get("stp") or pred.get("significant_tornado") or 0)
        srh = float(pred.get("srh_01km") or pred.get("helicity") or 0)
        cape = float(pred.get("cape") or 0)
        shear_raw = pred.get("wind_shear") or pred.get("shear") or 0
        shear = float(str(shear_raw).replace("knots", "").strip() or 0)
    except Exception:
        stp = srh = cape = shear = 0.0
    environment_support = bool(
        risk in ("moderate", "high", "extreme")
        or stp >= 0.5
        or (cape >= 1000 and srh >= 100)
        or (shear >= 35 and srh >= 100)
    )

    signals = []
    if environment_support:
        signals.append({"key": "environment", "label": "Environment support"})
    if radar_rotation:
        signals.append({"key": "radar_rotation", "label": "Radar rotation detected"})
    if nws_overlap:
        signals.append({"key": "nws_warning_overlap", "label": "Official NWS warning/watch overlap"})
    if spc_overlap:
        signals.append({"key": "spc_outlook_overlap", "label": "SPC outlook overlap"})

    count = len(signals)
    if count >= 3 or (radar_rotation and nws_overlap):
        urgency, urgency_rank, basis = "immediate", 4, "Multi-signal agreement"
    elif count >= 2:
        urgency, urgency_rank, basis = "significant", 3, "Multi-signal agreement"
    elif radar_rotation:
        urgency, urgency_rank, basis = "elevated", 2, "Radar rotation detected"
    elif nws_overlap:
        urgency, urgency_rank, basis = "elevated", 2, "NWS warning overlap"
    elif spc_overlap:
        urgency, urgency_rank, basis = "monitor", 1, "SPC outlook overlap"
    elif environment_support:
        urgency, urgency_rank, basis = "monitor", 1, "Environment-only"
    else:
        urgency, urgency_rank, basis = "informational", 0, "Model-only"

    return {
        "calm_probability": round(prob, 4),
        "calm_probability_percent": int(round(prob * 100)),
        "probability_label": "Experimental CALM probability",
        "basis": basis,
        "basis_signals": signals,
        "signal_count": count,
        "urgency_level": urgency,
        "urgency_rank": urgency_rank,
        "urgency_label": {
            "immediate": "Immediate",
            "significant": "Significant",
            "elevated": "Elevated",
            "monitor": "Monitor",
            "informational": "Informational",
        }.get(urgency, "Informational"),
        "official_overlap": {"nws": nws_overlap, "spc": spc_overlap},
        "is_official_warning": False,
    }


# ── Routes ────────────────────────────────────────────────────────────────────

# ── Push notification endpoints ───────────────────────────────────────────────

@preview_bp.route("/api/preview/push/vapid-key")
def push_vapid_key():
    _ensure_push_tables()
    keys = _init_vapid()
    if not keys:
        return jsonify({"error": "push not configured"}), 503
    return jsonify({"public_key": keys["public"]})


def _push_client_ip() -> str:
    # nginx overwrites X-Real-IP with the peer address. X-Forwarded-For is
    # client-controlled (nginx only appends), so it must not key a rate limit.
    return (request.headers.get("X-Real-IP") or request.remote_addr or "unknown").strip()


def _validate_push_endpoint(endpoint: str) -> bool:
    """Accept only https:// endpoints within a reasonable length."""
    return (
        isinstance(endpoint, str)
        and endpoint.startswith("https://")
        and len(endpoint) <= 512
    )


@preview_bp.route("/api/preview/push/subscribe", methods=["POST"])
def push_subscribe():
    ip = _push_client_ip()
    if not _push_limiter.is_allowed(ip):
        return jsonify({"error": "rate limit exceeded"}), 429

    _ensure_push_tables()
    data     = request.get_json(silent=True) or {}
    endpoint = data.get("endpoint") or ""
    keys_obj = data.get("keys") or {}
    p256dh   = keys_obj.get("p256dh") or ""
    auth     = keys_obj.get("auth") or ""

    if not _validate_push_endpoint(endpoint):
        return jsonify({"error": "invalid endpoint"}), 400
    if not p256dh or len(p256dh) > 512:
        return jsonify({"error": "invalid p256dh"}), 400
    if not auth or len(auth) > 512:
        return jsonify({"error": "invalid auth"}), 400

    try:
        with contextlib.closing(_get_db()) as conn:
            conn.execute(
                "INSERT OR REPLACE INTO push_subscriptions (endpoint, p256dh, auth) VALUES (?, ?, ?)",
                (endpoint, p256dh, auth),
            )
            conn.commit()
        return jsonify({"ok": True})
    except Exception as e:
        logger.error("push subscribe error: %s", e)
        return jsonify({"error": "internal error"}), 500


@preview_bp.route("/api/preview/push/unsubscribe", methods=["POST"])
def push_unsubscribe():
    data     = request.get_json(silent=True) or {}
    endpoint = data.get("endpoint") or ""
    if _validate_push_endpoint(endpoint):
        try:
            with contextlib.closing(_get_db()) as conn:
                conn.execute("DELETE FROM push_subscriptions WHERE endpoint = ?", (endpoint,))
                conn.commit()
        except Exception:
            pass
    return jsonify({"ok": True})


@preview_bp.route("/api/preview/push/location", methods=["POST"])
def push_location():
    """Store the subscriber's lat/lon so push can be filtered by distance."""
    ip = _push_client_ip()
    if not _push_limiter.is_allowed(ip):
        return jsonify({"ok": False, "error": "rate limit exceeded"}), 429

    data     = request.get_json(silent=True) or {}
    endpoint = data.get("endpoint") or ""
    lat      = data.get("lat")
    lon      = data.get("lon")

    if not _validate_push_endpoint(endpoint) or lat is None or lon is None:
        return jsonify({"ok": False, "error": "missing or invalid fields"}), 400

    try:
        lat_f = float(lat)
        lon_f = float(lon)
    except (TypeError, ValueError):
        return jsonify({"ok": False, "error": "lat/lon must be numeric"}), 400

    if not (-90.0 <= lat_f <= 90.0) or not (-180.0 <= lon_f <= 180.0):
        return jsonify({"ok": False, "error": "lat/lon out of range"}), 400

    try:
        with contextlib.closing(_get_db()) as conn:
            conn.execute(
                "UPDATE push_subscriptions SET lat = ?, lon = ? WHERE endpoint = ?",
                (lat_f, lon_f, endpoint)
            )
            conn.commit()
    except Exception as e:
        logger.warning("push_location update failed: %s", e)
        return jsonify({"ok": False}), 500
    return jsonify({"ok": True})



@preview_bp.route("/preview/favicon")
def serve_preview_favicon():
    img_path = Path(__file__).parent.parent / "static" / "images" / "tab-logo.jpeg"
    if not img_path.exists():
        return "", 404
    return send_file(str(img_path), mimetype="image/jpeg")

@preview_bp.route("/preview/logo")
def serve_preview_logo():
    img_path = Path(__file__).parent.parent / "static" / "images" / "calm-logo.png"
    if not img_path.exists():
        return "", 404
    return send_file(str(img_path), mimetype="image/png")


# ── Command Center UI (design-preview-v2) ─────────────────────────────────────
# The 2026-09 "Command Center" restyle lives in design-preview-v2/ and is served
# side-by-side at /preview2 so it can be compared against the live UI without
# touching it. Flip CALM_UI_V2=1 (+ `docker compose up -d app`) to make /preview
# — and therefore / via the nginx rewrite — serve the new UI. Rollback is the
# reverse: unset the flag and restart; the original bundle is never modified.
# The v2 index references /preview2/js/... absolutely, so it renders identically
# from either route.
_UI_V2_ENABLED = os.getenv("CALM_UI_V2", "0").strip().lower() in {"1", "true", "yes"}
HTML_V2_PATH = Path(__file__).parent.parent / "design-preview-v2" / "index.html"
JS_V2_DIR = Path(__file__).parent.parent / "design-preview-v2" / "js"


def _serve_html(path: Path, *, max_age: int, noindex: bool = False):
    from flask import make_response
    resp = make_response(send_file(str(path)))
    resp.headers["Cache-Control"] = f"public, max-age={max_age}, stale-while-revalidate=60"
    if noindex:
        resp.headers["X-Robots-Tag"] = "noindex, nofollow"
    return resp


@preview_bp.route("/preview/")
@preview_bp.route("/preview")
def serve_preview():
    """Serve the self-contained design-preview HTML (v2 when CALM_UI_V2=1)."""
    if _UI_V2_ENABLED and HTML_V2_PATH.exists():
        return _serve_html(HTML_V2_PATH, max_age=300)
    if not HTML_PATH.exists():
        return "design-preview/index.html not found", 404
    return _serve_html(HTML_PATH, max_age=300)


@preview_bp.route("/preview2/")
@preview_bp.route("/preview2")
def serve_preview_v2():
    """Serve the Command Center UI for side-by-side review (never indexed)."""
    if not HTML_V2_PATH.exists():
        return "design-preview-v2/index.html not found", 404
    return _serve_html(HTML_V2_PATH, max_age=60, noindex=True)


@preview_bp.route("/preview2/js/<path:filename>")
def serve_preview_v2_js(filename):
    """Serve JS component files from design-preview-v2/js/ (Babel Standalone data-src)."""
    js_path = (JS_V2_DIR / filename).resolve()
    if not str(js_path).startswith(str(JS_V2_DIR.resolve())):
        return "", 403
    if not js_path.exists() or not js_path.suffix == ".js":
        return f"design-preview-v2/js/{filename} not found", 404
    from flask import make_response
    resp = make_response(send_file(str(js_path), mimetype="application/javascript"))
    resp.headers["Cache-Control"] = "public, max-age=3600, stale-while-revalidate=60"
    return resp


JS_DIR = Path(__file__).parent.parent / "design-preview" / "js"

@preview_bp.route("/preview/js/<path:filename>")
def serve_preview_js(filename):
    """Serve JS component files from design-preview/js/ for Babel Standalone data-src loading."""
    # Only allow .js files from the js/ directory (no path traversal)
    js_path = (JS_DIR / filename).resolve()
    if not str(js_path).startswith(str(JS_DIR.resolve())):
        return "", 403
    if not js_path.exists() or not js_path.suffix == ".js":
        return f"design-preview/js/{filename} not found", 404
    from flask import make_response
    resp = make_response(send_file(str(js_path), mimetype="application/javascript"))
    resp.headers["Cache-Control"] = "public, max-age=3600, stale-while-revalidate=60"
    return resp


# ── Dev / test pages (not linked from production UI) ──────────────────────────

DEV_STORM_PATH = Path(__file__).parent.parent / "design-preview" / "dev-storm.html"

@preview_bp.route("/dev/storm")
@preview_bp.route("/dev/storm/")
def serve_dev_storm():
    """Dev test page for storm tracks (NST) + TVS overlay. Not linked from production."""
    if not _DEV_ROUTES_ENABLED:
        return "", 404
    if not DEV_STORM_PATH.exists():
        return "design-preview/dev-storm.html not found", 404
    from flask import make_response
    resp = make_response(send_file(str(DEV_STORM_PATH)))
    resp.headers["Cache-Control"] = "no-store, no-cache, must-revalidate, max-age=0"
    resp.headers["Pragma"] = "no-cache"
    return resp


@preview_bp.route("/api/dev/storm-overview")
def api_dev_storm_overview():
    """Combined NST + TVS data endpoint for the dev storm test page.

    Returns storm cells from NEXRAD NST (product 58) and Tornadic Vortex
    Signatures from NTV (product 61).  TVS is only fetched from sites that
    already returned active NST cells — no wasted S3 calls on quiet radars.

    Query params:
        lat, lon   – map center (default CONUS center)
        n_sites    – how many nearest sites to check for NST (default 5)
    """
    from datetime import datetime, timezone
    from utils.nexrad_fetcher import (
        fetch_storm_tracking_info,
        fetch_tvs_info,
        get_nearest_nexrad_sites,
    )

    # This is a dev endpoint and was missing the guard both sibling dev routes
    # have — without it a public request could fan out to every WSR-88D site.
    if not _DEV_ROUTES_ENABLED:
        return jsonify({"error": "not found"}), 404

    lat     = request.args.get('lat', type=float) or 37.0
    lon     = request.args.get('lon', type=float) or -97.0
    # Clamped: n_sites flows into one sequential S3 sweep per site, so an
    # unclamped value turned a single request into a network-wide fan-out.
    n_sites = max(1, min(10, request.args.get('n_sites', type=int) or 5))

    # ── Redis cache (5-min TTL — same as storm-cells) ─────────────────────────
    import json as _json
    rc = _get_redis()
    cache_key = f"calm:dev_storm:{round(lat, 1):.1f}:{round(lon, 1):.1f}"
    if rc:
        try:
            cached = rc.get(cache_key)
            if cached:
                return jsonify(_json.loads(cached))
        except Exception:
            pass

    now   = datetime.now(timezone.utc)
    sites = get_nearest_nexrad_sites(lat, lon, n_sites)

    # ── NST cells ─────────────────────────────────────────────────────────────
    nst_cells = fetch_storm_tracking_info(sites, now) if sites else []

    # ── TVS — only from sites that had active cells ────────────────────────────
    active_sites = list({ c['site'] for c in nst_cells if c.get('site') })
    tvs_sigs     = fetch_tvs_info(active_sites, now) if active_sites else []

    result = {
        'nst_cells':     nst_cells,
        'tvs_sigs':      tvs_sigs,
        'sites_checked': sites,
        'active_sites':  active_sites,
        'generated_at':  now.isoformat(),
    }
    if rc:
        try: rc.setex(cache_key, 300, _json.dumps(result))
        except Exception: pass
    return jsonify(result)


def _estimates_offline() -> bool:
    """True when the app is withholding CALM estimates (no trained model)."""
    try:
        from app import estimates_enabled
        return not estimates_enabled()
    except Exception as e:
        logger.warning("preview: model state unknown: %s", e)
        return True


@preview_bp.route("/api/preview/data/predictions")
def api_predictions():
    """
    Return active predictions from the Redis cache (same payload as
    /api/tornado/predictions) reshaped for the design's StormPanel.
    Falls back to the 50 most recent DB rows if Redis is empty.
    """
    preds = []
    source_payload = {}
    partial_payload = {}
    scan_metrics = {}

    # 1 — try Redis cache first (fastest, always fresh)
    rc = _get_redis()
    if rc:
        try:
            raw = rc.get("calm:predictions")
            if raw:
                payload = json.loads(raw)
                source_payload = payload
                preds = payload.get("predictions", [])
            partial_raw = rc.get("calm:predictions:partial")
            if partial_raw:
                partial_payload = json.loads(partial_raw)
            metrics_raw = rc.get(SCAN_METRICS_KEY)
            if metrics_raw:
                scan_metrics = json.loads(metrics_raw)
        except Exception as e:
            logger.warning("preview: redis read failed: %s", e)

    # 2 — fall back to DB (only last 45 minutes — tighter than the old 90-min
    # window to prevent stale predictions bleeding through when valid_until_utc
    # is not stored in the DB schema. The age-based expiry check below uses the
    # same 45-min threshold so the two windows always agree).
    if not preds:
        try:
            conn = _get_db()
            rows = conn.execute(
                """
                SELECT id, lat, lon, location, risk_level, formation_chance,
                       probability, cape, helicity, shear, stp, srh_01km, scp, lapse_rate,
                       confidence_rating, nws_alert, validated, validation_outcome,
                       {last_change} AS timestamp, is_ml_prediction,
                       radar_source, radar_site, radar_range_km, radar_elevation_deg,
                       radar_beam_height_m, radar_quality, radar_channels,
                       tds_detected, vrot_kt, vrot_site, vrot_override
                FROM predictions
                WHERE {last_change} >= datetime('now', '-90 minutes')
                ORDER BY {last_change} DESC
                LIMIT 50
                """.format(last_change=tier_history.LAST_CHANGE_SQL)
            ).fetchall()
            conn.close()
            preds = [dict(r) for r in rows]
        except Exception as e:
            logger.warning("preview: db read failed: %s", e)

    # 3 — batch-fetch NWS lead times for these predictions (single query)
    lead_map: dict = {}
    pred_ids = [p.get("id") for p in preds if p.get("id")]
    if pred_ids:
        try:
            conn = _get_db()
            ph = ",".join("?" * len(pred_ids))
            lead_rows = conn.execute(
                f"SELECT matched_prediction_id, locked_lead_minutes "
                f"FROM nws_tornado_warnings "
                f"WHERE matched_prediction_id IN ({ph}) "
                f"AND locked_lead_minutes BETWEEN 1 AND ?",
                [*pred_ids, NWS_LEAD_TIME_MAX_MINUTES],
            ).fetchall()
            conn.close()
            for lr in lead_rows:
                lead_map[lr["matched_prediction_id"]] = int(lr["locked_lead_minutes"])
        except Exception:
            pass

    # 4 — shape for the design
    panel_predictions = []
    panel_alerts = []

    _now_utc = datetime.now(timezone.utc)
    _now_iso = _now_utc.isoformat()
    # Motion-chaining history for projected-path wedges; fetched lazily once
    # per request, only if at least one prediction survives the filters.
    _path_history = None
    for i, p in enumerate(preds):
        rl   = (p.get("risk_level") or "low").lower()
        if rl == "low":
            continue  # filter out low-risk predictions per user preference

        # Expiry filter — drop predictions whose risk window has closed.
        # Prefer `valid_until_utc` (set at prediction time); fall back to a
        # 60-minute age window (matching the DetailScreen risk-window UI).
        # Previously this endpoint would happily return 3-hour-old stale
        # predictions because it only checked `age_hrs <= 3` for the "active"
        # badge — it never *excluded* them, so the Predictions tab kept
        # growing until the 6-hour DB filter finally pruned them.
        vu = p.get("valid_until_utc")
        expired = False
        if vu:
            try:
                vu_dt = datetime.fromisoformat(str(vu).replace("Z", "+00:00"))
                if vu_dt.tzinfo is None:
                    vu_dt = vu_dt.replace(tzinfo=timezone.utc)
                if vu_dt <= _now_utc:
                    expired = True
            except Exception:
                # If we can't parse valid_until, fall through to age check
                vu = None
        if not vu:
            # No stored valid_until_utc → tiered fallback based on signal strength.
            # Mirrors the window set at scan time so DB-path and Redis-path agree.
            _tds_vrot = bool(p.get("vrot_override")) and bool(p.get("tds_detected"))
            _vrot_only = bool(p.get("vrot_override")) and not bool(p.get("tds_detected"))
            _fallback_sec = 90 * 60 if _tds_vrot else (60 * 60 if _vrot_only else 45 * 60)
            ts_raw = p.get("timestamp") or p.get("prediction_time") or ""
            try:
                pred_dt = datetime.fromisoformat(ts_raw.replace("Z", "+00:00")) if ts_raw else None
                if pred_dt and pred_dt.tzinfo is None:
                    pred_dt = pred_dt.replace(tzinfo=timezone.utc)
                if pred_dt and (_now_utc - pred_dt).total_seconds() > _fallback_sec:
                    expired = True
            except Exception:
                pass
        if expired:
            continue

        fc   = int(p.get("formation_chance") or round((p.get("probability") or 0) * 100))
        loc  = p.get("location") or f"{p.get('lat',0):.2f},{p.get('lon',0):.2f}"
        ts   = p.get("timestamp") or p.get("prediction_time") or ""
        try:
            pred_dt = datetime.fromisoformat(ts.replace("Z", "+00:00")) if ts else None
            age_hrs = (_now_utc - pred_dt).total_seconds() / 3600 if pred_dt else 99
        except Exception:
            age_hrs = 99
        is_ml = bool(p.get("is_ml_prediction", True))
        if not is_ml:
            if p.get("nws_alert"):
                panel_alerts.append({
                    "id":       p.get("id") or f"T{i+1}",
                    "where":    loc,
                    "label":    "NWS Alert",
                    "sev":      "warning" if rl in ("extreme", "high") else "watch",
                    "time":     _fmt_time(ts),
                    "expires":  "",
                    "distance": None,
                    "active":   False,
                    "detection_source": "nws_warning",
                })
            continue
        freshness = _prediction_freshness(p, _now_utc)
        operational = _prediction_operational_basis(p)

        # Option 4: Suppress NWS-overlap predictions where CALM's independent
        # signal contribution would only reach Monitor-level without NWS.
        # These add no information beyond what the Alerts tab already shows,
        # and create a confusing LOW-risk + Significant-urgency contradiction.
        # Vrot-override predictions are exempt — direct radar rotation is
        # independent confirmation that belongs in the Predictions tab.
        if p.get("nws_alert") and not bool(p.get("vrot_override")):
            _non_nws = [s for s in operational.get("basis_signals", [])
                        if s.get("key") != "nws_warning_overlap"]
            _rank_without_nws = (
                2 if any(s["key"] == "radar_rotation" for s in _non_nws) else
                1 if _non_nws else 0
            )
            if _rank_without_nws <= 1:
                continue  # NWS tab has this covered

        active = is_ml and operational["urgency_rank"] >= 3 and not freshness["is_stale"]

        # Projected storm path — NWS-style wedge downstream of the detection.
        # None (dot-only) when motion can't be established or the kill-switch
        # CALM_PATH_POLYGONS_DISABLED is set.
        projected_path = None
        if not _path_polygons_disabled():
            if _path_history is None:
                _path_history = _prediction_history(_now_utc)
            try:
                scit = (_scit_cells_near(p["lat"], p["lon"])
                        if p.get("lat") is not None and p.get("lon") is not None else None)
                projected_path = _project_storm_path(
                    p.get("lat"), p.get("lon"), ts, _now_utc, _path_history, scit)
            except Exception as e:
                logger.warning("preview: projected path failed for %s: %s", p.get("id"), e)

        panel_predictions.append({
            "id":               p.get("id") or f"P{i+1}",
            "where":            loc,
            "label":            f"{operational['urgency_label'].upper()} · {operational['basis']}",
            "sev":              _risk_to_sev(rl),
            "time":             _fmt_time(ts),
            "conf":             operational["calm_probability_percent"],
            "calm_probability": operational["calm_probability"],
            "calm_probability_percent": operational["calm_probability_percent"],
            "probability_label": operational["probability_label"],
            "basis":            operational["basis"],
            "basis_signals":    operational["basis_signals"],
            "signal_count":     operational["signal_count"],
            "urgency_level":    operational["urgency_level"],
            "urgency_rank":     operational["urgency_rank"],
            "urgency_label":    operational["urgency_label"],
            "official_overlap": operational["official_overlap"],
            "is_official_warning": False,
            "distance":         None,
            "active":           active,
            "is_ml_prediction": is_ml,
            # Explicit provenance so consumers never have to infer "did CALM detect
            # this, or are we relaying an NWS warning" from is_ml/nws_alert combos.
            #   calm_radar  — radar-velocity (Vrot) couplet override
            #   calm_model  — ML model / environmental indices
            #   nws_warning — echoed NWS alert (these live in nws_from_predictions)
            "detection_source": ("calm_radar" if bool(p.get("vrot_override"))
                                 else "calm_model" if is_ml else "nws_warning"),
            "lat":              p.get("lat"),
            "lon":              p.get("lon"),
            "cape":             p.get("cape"),
            "helicity":         p.get("helicity"),
            "stp":              p.get("stp"),
            "srh_01km":         p.get("srh_01km"),
            "scp":              p.get("scp"),
            "shear_06km":       _shear_knots(p),
            "lead_minutes":     lead_map.get(p.get("id")),
            # Vrot / couplet overlay — only populated on radar-velocity
            # override predictions. UI renders a red ring on the live map
            # and exposes a "View SRV scan" link when these are present.
            "vrot_kt":          p.get("vrot_kt"),
            "vrot_site":        p.get("vrot_site"),
            "vrot_override":    bool(p.get("vrot_override")),
            "tds_detected":     bool(p.get("tds_detected")),
            "couplet_in_lat":   p.get("couplet_in_lat"),
            "couplet_in_lon":   p.get("couplet_in_lon"),
            "couplet_out_lat":  p.get("couplet_out_lat"),
            "couplet_out_lon":  p.get("couplet_out_lon"),
            # Dashed wedge along the storm's projected path (next ~40 min);
            # null when motion is unknown → map renders the dot only.
            "projected_path":   projected_path,
            "has_radar_snapshot": bool(p.get("radar_srv_path") or p.get("radar_ref_path")),
            "has_rotation_snapshot": bool(p.get("radar_rot_path")),
            "persistent_rotation": bool(p.get("persistent_rotation")),
            "persistent_rotation_run": p.get("persistent_rotation_run"),
            "radar_source":      p.get("radar_source"),
            "radar_site":        p.get("radar_site"),
            "radar_range_km":    p.get("radar_range_km"),
            "radar_elevation_deg": p.get("radar_elevation_deg"),
            "radar_beam_height_m": p.get("radar_beam_height_m"),
            "radar_quality":     p.get("radar_quality"),
            "radar_channels":    p.get("radar_channels"),
            "valid_until_utc":   freshness.get("prediction_valid_until_utc"),
            "freshness":         freshness,
            "is_stale":          freshness["is_stale"],
            "stale_reasons":     freshness["stale_reasons"],
            # Frequency framing — computed lazily from the scorecard cache
            "frequency_frame":   (_get_scorecard().get('periods', [{}])[1]  # 30d window
                                  .get('freq_frames', {})
                                  .get(rl, {})
                                  .get('text')),
        })

        # If prediction has an NWS alert flag, expose it in the NWS tab too
        if p.get("nws_alert"):
            panel_alerts.append({
                "id":       p.get("id") or f"T{i+1}",
                "where":    loc,
                "label":    "NWS Alert",
                "sev":      "warning" if rl in ("extreme", "high") else "watch",
                "time":     _fmt_time(ts),
                "expires":  "",
                "distance": None,
                "active":   active,
            })

    panel_predictions.sort(key=lambda p: (p.get("urgency_rank", 0), p.get("calm_probability", 0)), reverse=True)
    visible_freshness = [p.get("freshness") for p in panel_predictions if p.get("freshness")]
    stale_reasons = sorted({
        reason
        for f in visible_freshness
        for reason in (f.get("stale_reasons") or [])
    })
    issued_times = [_parse_utc(f.get("prediction_issued_utc")) for f in visible_freshness]
    issued_times = [dt for dt in issued_times if dt]
    valid_untils = [_parse_utc(f.get("prediction_valid_until_utc")) for f in visible_freshness]
    valid_untils = [dt for dt in valid_untils if dt]
    response_generated = datetime.now(timezone.utc)
    partial_predictions = partial_payload.get("predictions") or []
    partial_ml_count = sum(1 for p in partial_predictions if p.get("is_ml_prediction") is not False)
    partial_nws_count = sum(1 for p in partial_predictions if p.get("is_ml_prediction") is False)
    complete_predictions = source_payload.get("predictions") or preds
    complete_ml_count = sum(1 for p in complete_predictions if p.get("is_ml_prediction") is not False)
    complete_nws_count = sum(1 for p in complete_predictions if p.get("is_ml_prediction") is False)
    scan_in_progress = bool(scan_metrics.get("scan_in_progress"))
    partial_available = bool(partial_payload.get("partial"))
    return jsonify({
        "predictions": panel_predictions,
        "nws_from_predictions": panel_alerts,
        "cached_at": response_generated.isoformat(),
        "cache_time": source_payload.get("cache_time"),
        "scan_complete": True,
        "partial": False,
        "scan_phase": source_payload.get("scan_phase") or "complete",
        "scan_in_progress": scan_in_progress,
        "partial_available": partial_available,
        "partial_scan_phase": partial_payload.get("scan_phase"),
        "partial_cache_time": partial_payload.get("cache_time"),
        "estimates_offline": _estimates_offline(),
        "counts": {
            "calm_clusters": len(panel_predictions),
            "calm_active": sum(1 for p in panel_predictions if p.get("active")),
            "official_context": complete_nws_count,
            "complete_total": len(complete_predictions),
            "complete_ml": complete_ml_count,
            "partial_total": len(partial_predictions),
            "partial_ml": partial_ml_count,
            "partial_nws": partial_nws_count,
        },
        "scan": {
            "phase": scan_metrics.get("phase"),
            "scan_in_progress": scan_in_progress,
            "last_complete_at_utc": scan_metrics.get("completed_at_utc"),
            "last_early_flush_at_utc": scan_metrics.get("early_flush_at_utc"),
            "last_early_flush_elapsed_seconds": scan_metrics.get("early_flush_elapsed_seconds"),
            "last_prediction_count": scan_metrics.get("prediction_count"),
            "last_ml_count": scan_metrics.get("ml_count"),
            "last_nws_count": scan_metrics.get("nws_count"),
            "last_error": scan_metrics.get("last_error"),
        },
        "freshness": {
            "generated_at_utc": response_generated.isoformat(),
            "prediction_issued_utc": _iso_or_none(max(issued_times) if issued_times else None),
            "prediction_valid_until_utc": _iso_or_none(min(valid_untils) if valid_untils else None),
            "radar_valid_time_utc": None,
            "environment_valid_time_utc": None,
            "spc_outlook_valid_time_utc": None,
            "nws_alerts_fetched_utc": None,
            "is_stale": bool(stale_reasons),
            "stale_reasons": stale_reasons,
        },
    })


def _extract_polygon(geom: dict):
    """Extract [[lat,lon], ...] list and centroid from a NWS GeoJSON geometry dict."""
    if not geom:
        return [], None, None
    g_type = geom.get("type", "")
    raw_c = []
    if g_type == "Polygon":
        raw_c = (geom.get("coordinates") or [[]])[0]
    elif g_type == "MultiPolygon":
        coords = geom.get("coordinates") or [[[]]]
        raw_c = coords[0][0] if coords and coords[0] else []
    if not raw_c:
        return [], None, None
    ll = [[c[1], c[0]] for c in raw_c]   # NWS is [lon,lat] → convert to [lat,lon]
    c_lat = sum(p[0] for p in ll) / len(ll)
    c_lon = sum(p[1] for p in ll) / len(ll)
    return ll, c_lat, c_lon


# ── SPC Watch polygon fallback (Iowa State Mesonet) ───────────────────────────
# The NWS /alerts/active endpoint returns `geometry: null` for most Tornado
# Watches — watches are SPC-issued and cover large multi-state regions via UGC
# county codes rather than polygons.  To render watches on the map we enrich
# them with polygon geometry from Iowa State Mesonet (IEM), which mirrors SPC's
# watch products as clean GeoJSON.  Matched by watch number (1:1 between SPC
# and IEM; SPC numbers every watch sequentially regardless of type).

# IEM sometimes reorganises URLs; try known-good paths in order.
# First URL that returns 200 + valid JSON wins, even if 0 features.
_IEM_WATCH_URLS = (
    "https://mesonet.agron.iastate.edu/json/spcwatch.py?fmt=geojson",   # primary — confirmed working
    "https://mesonet.agron.iastate.edu/geojson/spcwatch.geojson",       # classic path, occasionally redirects
    "https://mesonet.agron.iastate.edu/api/1/spcwatch.geojson",         # v1 API without /nws/ prefix
)
_IEM_CACHE_KEY   = "calm:preview:iem_watches"
_IEM_CACHE_TTL   = 300   # 5 min — matches front-end poll cadence

# Watch-number extraction regex.  Covers the real-world variants that show up
# in NWS alert headlines/descriptions and SPC parameter headers:
#   "Tornado Watch 143"
#   "Tornado Watch Number 143"
#   "Tornado Watch Box Number 143"
#   "Watch, number 143, in effect…"   (comma punctuation)
#   "Watch: 143"  "Watch #143"  "Watch - 143"
#   "WW 143"  "WW#143"  (SPC shorthand)
_WATCH_NUM_RE = re.compile(
    # Allows both "Watch Box Number 143" and "Watch 143".  The `{0,3}` on the
    # inner qualifier loop means 0–3 of {box,number} can appear between
    # "watch" and the digits, which covers every SPC prose variant I've seen.
    r"\b(?:watch|WW)[\s,:#.\-]*(?:(?:box|number)[\s,:#.\-]+){0,3}(\d{1,4})\b",
    re.IGNORECASE,
)


def _fetch_iem_watches() -> dict:
    """Fetch active SPC watches from IEM as GeoJSON polygons.

    Returns dict: `{ "143": { polygon, centroid_lat, centroid_lon, type } }`
    where type ∈ {"TOR", "SVR"}.  Returns `{}` if every IEM URL fails — the
    caller treats this as "no enrichment available" so alerts still render
    without polygons (the original behaviour) instead of breaking.

    Logs at INFO so grep `IEM` in tornado_predictions.log tells you exactly
    which URL worked, which failed, and how many watches came back.
    """
    rc = _get_redis()
    if rc:
        try:
            cached = rc.get(_IEM_CACHE_KEY)
            if cached:
                parsed = json.loads(cached)
                logger.debug("IEM watches: served %d from Redis cache", len(parsed))
                return parsed
        except Exception:
            pass

    watches: dict = {}
    last_err = None
    got_valid_response = False  # True once any URL returns 200 + valid JSON
    for url in _IEM_WATCH_URLS:
        try:
            resp = requests.get(
                url, timeout=5,
                headers={"User-Agent": "CALM/1.0 (+mesonet-watch-fallback)"},
            )
            if not resp.ok:
                logger.info("IEM watches: %s → HTTP %s", url, resp.status_code)
                last_err = f"HTTP {resp.status_code}"
                continue
            try:
                payload = resp.json()
            except Exception as e:
                logger.info("IEM watches: %s → JSON parse failed: %s", url, e)
                last_err = f"json: {e}"
                continue
            # Valid 200 + JSON — IEM answered; stop trying further URLs regardless of feature count
            got_valid_response = True
            for f in payload.get("features", []):
                props = f.get("properties") or {}
                geom  = f.get("geometry") or {}
                num   = (props.get("num")
                         or props.get("number")
                         or props.get("WW_NUM")
                         or props.get("ww_num"))
                if num is None:
                    continue
                try:
                    num = int(num)
                except (TypeError, ValueError):
                    continue
                ll, c_lat, c_lon = _extract_polygon(geom)
                if not ll:
                    continue
                wtype = (props.get("type")
                         or props.get("watch_type")
                         or props.get("ww_type") or "").upper()
                watches[str(num)] = {
                    "polygon":      ll,
                    "centroid_lat": c_lat,
                    "centroid_lon": c_lon,
                    "type":         wtype,
                }
            if watches:
                logger.info("IEM watches: %s → %d active watches (%s)",
                            url, len(watches),
                            ",".join(sorted(watches.keys())))
            else:
                logger.info("IEM watches: %s → 0 active watches", url)
            break   # valid response received — stop trying fallback URLs
        except Exception as e:
            logger.info("IEM watches: %s → exception: %s", url, e)
            last_err = str(e)
            continue

    if not got_valid_response and last_err:
        logger.warning("IEM watches: all URLs failed; last error: %s", last_err)

    if rc and watches:
        try:
            rc.setex(_IEM_CACHE_KEY, _IEM_CACHE_TTL, json.dumps(watches))
        except Exception:
            pass
    return watches


def _extract_watch_number(alert: dict):
    """Parse the SPC watch number from an NWS alert payload.

    Checks `parameters.NWSheadline` first (most reliable — SPC formally
    stamps the watch number here as a structured field), then falls back to
    scanning the free-text headline / description / event fields.
    Returns int, or None if no number can be found.
    """
    # Pass 1: parameters.NWSheadline is an array like ["Tornado Watch 143"]
    params = alert.get("parameters") or {}
    nwsh   = params.get("NWSheadline")
    if nwsh:
        if isinstance(nwsh, list):
            nwsh = " ".join(str(x) for x in nwsh)
        m = _WATCH_NUM_RE.search(nwsh)
        if m:
            try:
                return int(m.group(1))
            except (TypeError, ValueError):
                pass

    # Pass 2: free-text fields
    for field in ("headline", "description", "event"):
        txt = alert.get(field) or ""
        m = _WATCH_NUM_RE.search(txt)
        if m:
            try:
                return int(m.group(1))
            except (TypeError, ValueError):
                pass
    return None


@preview_bp.route("/api/preview/data/alerts")
def api_alerts():
    """
    Return live NWS alerts reshaped for the design's AlertsScreen.
    Pulls from Redis calm:alerts:v2 for metadata; always fetches NWS for polygon geometry.
    """
    alerts_raw = []
    polygon_map = {}   # alert_id → {polygon, centroid_lat, centroid_lon}
    nws_ok = False

    # Short-lived fresh-cache: serve the last successful NWS fetch if it's
    # under 45 s old. This protects against 60 s front-end polls × N users
    # all hammering api.weather.gov and each blocking a Flask thread for up
    # to 6 s. 45 s is short enough that a new tornado warning still surfaces
    # within one client poll interval, but removes >90% of outbound calls.
    _rc_fresh = _get_redis()
    if _rc_fresh:
        try:
            _fresh_raw = _rc_fresh.get("calm:preview:nws_alerts_fresh")
            if _fresh_raw:
                _fresh = json.loads(_fresh_raw)
                alerts_raw = _fresh.get("alerts", [])
                polygon_map = _fresh.get("polygon_map", {})
                nws_ok = True
        except Exception:
            pass

    if nws_ok:
        # Fall through to the shaping logic below using the cached payload.
        resp = None
    else:
        try:
            resp = requests.get(
                "https://api.weather.gov/alerts/active",
                params={"event": "Tornado Warning,Tornado Watch,Severe Thunderstorm Warning,Flash Flood Warning"},
                headers={"User-Agent": "CALM/1.0"},
                timeout=6,
            )
        except Exception as _ne:
            logger.warning("preview: NWS fetch failed: %s", _ne)
            resp = None

    # Parse the live NWS response when available; skip entirely on cache hit or fetch failure.
    if resp is not None and resp.ok:
        try:
            nws_ok = True
            for f in resp.json().get("features", []):
                props = f.get("properties", {})
                aid   = props.get("id", "")
                ll, c_lat, c_lon = _extract_polygon(f.get("geometry") or {})
                if aid and ll:
                    polygon_map[aid] = {"polygon": ll, "centroid_lat": c_lat, "centroid_lon": c_lon}
                alerts_raw.append({
                    "id":          aid,
                    "event":       props.get("event", ""),
                    "headline":    props.get("headline", ""),
                    "description": (props.get("description") or "")[:300],
                    "area":        props.get("areaDesc", ""),
                    "sent":        props.get("sent", ""),
                    "effective":   props.get("effective", ""),
                    "expires":     props.get("expires", ""),
                    "severity":    props.get("severity", ""),
                    # Preserve SPC watch metadata for IEM polygon matching.
                    # `parameters.NWSheadline` is where SPC embeds the watch
                    # number (e.g. ["Tornado Watch 143"]); far more reliable
                    # than scraping the prose description.
                    "parameters":  props.get("parameters") or {},
                })
            # Cache the successful fetch for 45 s so subsequent polls short-
            # circuit without another outbound NWS request.
            if _rc_fresh:
                try:
                    _rc_fresh.set(
                        "calm:preview:nws_alerts_fresh",
                        json.dumps({"alerts": alerts_raw, "polygon_map": polygon_map}),
                        ex=45,
                    )
                except Exception:
                    pass
        except Exception as e:
            logger.warning("preview: NWS parse failed: %s", e)

    # Fallback to Redis cache if live NWS was unreachable
    if not nws_ok:
        rc = _get_redis()
        if rc:
            try:
                raw = rc.get("calm:alerts:v2")
                if raw:
                    alerts_raw = json.loads(raw).get("alerts", [])
            except Exception:
                pass

    # Enrich watches with polygon geometry from IEM — only if at least one
    # watch in the payload is missing a polygon (so we skip the outbound HTTP
    # call entirely on quiet days when all alerts are warnings with geometry).
    _watches_missing_poly = [
        a for a in alerts_raw
        if ("watch" in (a.get("event") or "").lower())
        and not polygon_map.get(a.get("id") or "", {}).get("polygon")
    ]
    iem_watches = _fetch_iem_watches() if _watches_missing_poly else {}
    if _watches_missing_poly:
        logger.info("IEM enrichment: %d watch(es) missing polygon; IEM map has %d entries",
                    len(_watches_missing_poly), len(iem_watches))

    shaped = []
    iem_hits = iem_misses = 0
    for i, a in enumerate(alerts_raw):
        event = a.get("event", "")
        sev   = _alert_sev(event)
        aid   = a.get("id") or f"T{i+1}"
        geo   = polygon_map.get(aid, {})
        polygon = geo.get("polygon", [])
        c_lat   = geo.get("centroid_lat")
        c_lon   = geo.get("centroid_lon")

        # IEM fallback: if this is a watch with no polygon, try to match it
        # to an IEM feature by watch number parsed from the alert text.
        if not polygon and ("watch" in event.lower()):
            wnum = _extract_watch_number(a)
            if wnum is None:
                iem_misses += 1
                logger.info("IEM enrichment: %r has no parseable watch number "
                            "(headline=%r, NWSheadline=%r)",
                            event, (a.get("headline") or "")[:80],
                            (a.get("parameters") or {}).get("NWSheadline"))
            elif not iem_watches:
                iem_misses += 1  # IEM unavailable — already logged upstream
            else:
                match = iem_watches.get(str(wnum))
                if match:
                    polygon = match.get("polygon", [])
                    c_lat   = match.get("centroid_lat")
                    c_lon   = match.get("centroid_lon")
                    iem_hits += 1
                    logger.info("IEM enrichment: %r matched WW #%d (%d-point polygon)",
                                event, wnum, len(polygon))
                else:
                    iem_misses += 1
                    logger.info("IEM enrichment: %r parsed as WW #%d but not in IEM map "
                                "(available: %s)",
                                event, wnum, ",".join(sorted(iem_watches.keys())[:10]))

        _sent_iso    = a.get("sent") or a.get("effective", "") or ""
        _expires_iso = a.get("expires", "") or ""
        shaped.append({
            "id":           aid,
            "where":        a.get("area") or a.get("areaDesc", ""),
            "label":        event,
            "body":         a.get("headline") or a.get("description", ""),
            "sev":          sev,
            # Display (formatted local time) vs. raw ISO (for sorting on FE)
            "issued":       _fmt_time(_sent_iso),
            "expires":      _fmt_time(_expires_iso),
            "sent":         _sent_iso,       # raw ISO — frontend tiebreak
            "expires_iso":  _expires_iso,    # raw ISO — frontend tiebreak
            "distance":     None,
            "active":       sev == "warning",
            "polygon":      polygon,
            "centroid_lat": c_lat,
            "centroid_lon": c_lon,
        })

    if _watches_missing_poly:
        logger.info("IEM enrichment: done — %d hit(s), %d miss(es)", iem_hits, iem_misses)

    _attach_calm_flagged(shaped)

    return jsonify({
        "alerts":     shaped,
        "count":      len(shaped),
        "fetched_at": datetime.now(timezone.utc).isoformat(),
    })


def _attach_calm_flagged(shaped):
    """Live "CALM flagged early" enrichment (2026-08-17).

    For each alert with a centroid, find CALM's OWN earliest estimate within
    30 mi issued 1–120 min before the alert was sent and attach
    ``calm_flagged: {minutes, dist_mi, tier}``. Mirrors the stats page's
    flagged-early rule; the nightly locked lead-time numbers remain the stat
    of record — this is the in-the-moment view of the same claim.

    Only ml-/grid- prediction rows count: ``urn:`` rows are NWS-derived
    echoes, and crediting CALM for re-emitting an NWS product would be
    circular. All tiers count — a LOW that precedes a warning is exactly the
    signal this badge exists to surface.
    """
    try:
        sent_dts = {}
        for s in shaped:
            if s.get("centroid_lat") is None or not s.get("sent"):
                continue
            try:
                dt = datetime.fromisoformat(s["sent"])
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
                sent_dts[s["id"]] = dt.astimezone(timezone.utc)
            except Exception:
                continue
        if not sent_dts:
            return
        lo = (min(sent_dts.values()) - timedelta(minutes=120)).isoformat()
        hi = max(sent_dts.values()).isoformat()
        with contextlib.closing(_get_db()) as conn:
            rows = conn.execute(
                "SELECT id, timestamp, lat, lon, risk_level FROM predictions "
                "WHERE timestamp >= ? AND timestamp <= ? "
                "AND id NOT LIKE 'urn:%' AND lat IS NOT NULL",
                (lo, hi),
            ).fetchall()
            raised = tier_history.load(conn)
        preds = []
        for r in rows:
            try:
                ts = datetime.fromisoformat(r["timestamp"])
                if ts.tzinfo is None:
                    ts = ts.replace(tzinfo=timezone.utc)
                preds.append((ts.astimezone(timezone.utc), float(r["lat"]),
                              float(r["lon"]), r["risk_level"] or "low", r["id"]))
            except Exception:
                continue
        if not preds:
            return
        for s in shaped:
            sent = sent_dts.get(s.get("id"))
            if sent is None:
                continue
            c_lat, c_lon = s["centroid_lat"], s["centroid_lon"]
            best = None  # earliest qualifying estimate = maximum honest lead
            for ts, plat, plon, tier, pid in preds:
                lead_min = (sent - ts).total_seconds() / 60.0
                if not (1.0 <= lead_min <= 120.0):
                    continue
                dlat = (plat - c_lat) * 69.0
                dlon = (plon - c_lon) * 69.0 * math.cos(math.radians(c_lat))
                if math.sqrt(dlat * dlat + dlon * dlon) > 30.0:
                    continue
                if best is None or ts < best[0]:
                    # The tier shown is the one CALM had when the warning came out.
                    best = (ts, lead_min, math.sqrt(dlat * dlat + dlon * dlon),
                            tier_history.state_at(raised.get(pid), sent, tier)[0])
            if best:
                s["calm_flagged"] = {
                    "minutes": int(round(best[1])),
                    "dist_mi": round(best[2], 1),
                    "tier":    best[3],
                }
    except Exception as e:
        # Enrichment is strictly additive — never let it break the alerts feed.
        logger.debug("calm_flagged enrichment skipped: %s", e)


# ── Local single-site radar overlays (2026-08-25) ───────────────────────────
# RR-Weather-style "Local radar": one NEXRAD site rendered as a transparent
# georeferenced PNG for Leaflet imageOverlay, product-switchable. VEL renders
# BASE velocity (N0G first) with the honest product label — same fidelity
# rules as the model/Vrot work. Latest scan only; the national mosaic keeps
# the animation timeline.
_SITE_PRODUCTS = {
    "REF": ("N0B", "N0Q"),
    "VEL": ("N0G", "N0U", "N0V", "N0S"),
    "CC":  ("N0C",),
    "ZDR": ("N0X",),
}
_overlay_cache: dict = {}
_overlay_lock = threading.Lock()


def _overlay_cmap(product, prod_code):
    """(masking_fn, norm, cmap, value_label) per product."""
    import numpy as np
    import matplotlib.colors as mcolors
    from metpy.plots import colortables

    if product == "REF":
        norm, cmap = colortables.get_with_steps("NWSReflectivity", 5, 5)
        return (lambda d: np.ma.masked_where(~np.isfinite(d) | (d < 5.0), d),
                norm, cmap, "dBZ 5–75")
    if product == "VEL":
        vmax = 40.0
        norm, cmap = colortables.get_with_steps("NWSVelocity", -vmax, (2 * vmax) / 15.0)
        return (lambda d: np.ma.masked_where(~np.isfinite(d) | (d == 0.0), d),
                norm, cmap, "m/s ±40")
    if product == "CC":
        cmap = mcolors.LinearSegmentedColormap.from_list("calm_cc", [
            (0.00, "#7a5ea8"), (0.35, "#4f6fbf"), (0.55, "#3fa0a0"),
            (0.72, "#67c26b"), (0.85, "#d9d84f"), (0.93, "#e6953f"), (1.00, "#c43b3b"),
        ])
        norm = mcolors.Normalize(vmin=0.45, vmax=1.05)
        return (lambda d: np.ma.masked_where(~np.isfinite(d) | (d < 0.2), d),
                norm, cmap, "CC 0.45–1.05")
    # ZDR
    cmap = mcolors.LinearSegmentedColormap.from_list("calm_zdr", [
        (0.000, "#54566b"), (0.300, "#4f79c9"), (0.333, "#57a26d"),
        (0.500, "#d8d24e"), (0.667, "#e2903c"), (0.833, "#c8433c"), (1.000, "#8d3fa8"),
    ])
    norm = mcolors.Normalize(vmin=-4.0, vmax=8.0)
    return (lambda d: np.ma.masked_where(~np.isfinite(d), d),
            norm, cmap, "ZDR −4…+8 dB")


_CODE_TO_STYLE = {"N0B": "REF", "N0Q": "REF", "N0G": "VEL", "N0U": "VEL",
                  "N0V": "VEL", "N0S": "VEL", "N0C": "CC", "N0X": "ZDR"}
_L3_BUCKET = "unidata-nexrad-level3"
_l3_s3_client = None


def _l3_s3():
    global _l3_s3_client
    if _l3_s3_client is None:
        import boto3
        import botocore
        from botocore.config import Config as _BConf
        _l3_s3_client = boto3.client(
            "s3", region_name="us-east-1",
            config=_BConf(signature_version=botocore.UNSIGNED, connect_timeout=5,
                          read_timeout=20, retries={"max_attempts": 2}))
    return _l3_s3_client


def _site3(site):
    return site[1:] if len(site) == 4 and site.upper().startswith(("K", "P", "T")) else site[:3]


def _list_recent_scans(site, code, n=8):
    """Last n bucket keys for (site, product code), oldest→newest."""
    now = datetime.now(timezone.utc)
    keys = []
    for dh in (1, 0):
        t = now - timedelta(hours=dh)
        prefix = f"{_site3(site)}_{code}_{t.year}_{t.month:02d}_{t.day:02d}_{t.hour:02d}_"
        try:
            r = _l3_s3().list_objects_v2(Bucket=_L3_BUCKET, Prefix=prefix, MaxKeys=200)
            keys += [o["Key"] for o in (r.get("Contents") or [])]
        except Exception:
            pass
    keys.sort()
    return keys[-n:]


def _stamp_of(key):
    """SITE_CODE_YYYY_MM_DD_HH_MM_SS → 'YYYY_MM_DD_HH_MM_SS'."""
    return "_".join(key.split("_")[2:])


def _stamp_dt(stamp):
    try:
        p = [int(x) for x in stamp.split("_")]
        return datetime(p[0], p[1], p[2], p[3], p[4], p[5], tzinfo=timezone.utc)
    except Exception:
        return None


def _render_site_scan(site, code, stamp):
    """Render one specific archived scan to PNG; cached per (site, code, stamp)."""
    style = _CODE_TO_STYLE.get(code)
    if style is None:
        return None
    with _overlay_lock:
        cached = _overlay_cache.get((site, code, stamp))
        if cached:
            return cached
    try:
        body = _l3_s3().get_object(
            Bucket=_L3_BUCKET, Key=f"{_site3(site)}_{code}_{stamp}")["Body"].read()
    except Exception as e:
        logger.debug("site-frame fetch failed %s/%s/%s: %s", site, code, stamp, e)
        return None
    meta = _render_l3_png(body, style, site=site, code=code)
    if meta:
        meta["stamp"] = stamp
        with _overlay_lock:
            _overlay_cache[(site, code, stamp)] = meta
            while len(_overlay_cache) > 48:
                _overlay_cache.pop(next(iter(_overlay_cache)))
    return meta


def _render_l3_png(body, product, site="?", code="?"):
    """Polar Level3 bytes → {png, bounds, scan_utc, value_label, ...}."""
    import io as _io
    import numpy as np
    from metpy.io import Level3File
    from metpy.calc import azimuth_range_to_lat_lon
    from metpy.units import units as mpunits

    now = datetime.now(timezone.utc)
    try:
        l3 = Level3File(_io.BytesIO(body))
        prod_time = (getattr(l3, "metadata", None) or {}).get("prod_time")
        scan_key = prod_time.strftime("%Y%m%d%H%M") if prod_time else "na"
    except Exception as e:
        logger.warning("site-frame parse failed %s/%s: %s", site, code, e)
        return None

    try:
        datadict = l3.sym_block[0][0]
        data = np.asarray(l3.map_data(datadict["data"]), dtype=np.float32)
        prod_code = getattr(getattr(l3, "prod_desc", None), "prod_code", None)
        if product == "VEL" and prod_code == 56:
            data = data / 1.94384  # legacy SRM decodes in knots; display in m/s

        az = mpunits.Quantity(np.array(datadict["start_az"] + [datadict["end_az"][-1]]), "degrees")
        rng = mpunits.Quantity(np.linspace(0, l3.max_range, data.shape[-1] + 1), "kilometers")
        xlocs, ylocs = azimuth_range_to_lat_lon(az, rng, l3.lon, l3.lat)

        # Fixed equirectangular box centred on the radar — these are the
        # imageOverlay corner coordinates.
        rng_km = float(l3.max_range)
        dlat = rng_km / 111.045
        dlon = rng_km / (111.045 * max(0.2, math.cos(math.radians(l3.lat))))
        lat_s, lat_n = l3.lat - dlat, l3.lat + dlat
        lon_w, lon_e = l3.lon - dlon, l3.lon + dlon

        mask_fn, norm, cmap, value_label = _overlay_cmap(product, prod_code)
        masked = mask_fn(data)

        import matplotlib
        matplotlib.use("Agg")
        import matplotlib.pyplot as plt
        fig = plt.figure(figsize=(9.6, 9.6), dpi=100)
        ax = fig.add_axes([0, 0, 1, 1])
        ax.axis("off")
        ax.set_xlim(lon_w, lon_e)
        ax.set_ylim(lat_s, lat_n)
        ax.set_aspect("auto")
        ax.pcolormesh(np.asarray(xlocs), np.asarray(ylocs), masked,
                      norm=norm, cmap=cmap, shading="auto")
        buf = _io.BytesIO()
        fig.savefig(buf, format="png", transparent=True, dpi=100, pad_inches=0)
        plt.close(fig)
    except Exception as e:
        logger.warning("site-frame render failed %s/%s: %s", site, code, e)
        return None

    return {
        "scan_key":     scan_key,
        "scan_utc":     prod_time.replace(tzinfo=timezone.utc).isoformat() if prod_time else None,
        "age_s":        max(0, int((now - prod_time.replace(tzinfo=timezone.utc)).total_seconds())) if prod_time else None,
        "bounds":       [[round(lat_s, 4), round(lon_w, 4)], [round(lat_n, 4), round(lon_e, 4)]],
        "product_used": code,
        "value_label":  value_label,
        "png":          buf.getvalue(),
    }


def _resolve_local_radar(product):
    """Shared request parsing for the local-radar endpoints.

    Site comes from an explicit ?site= pin when given (validated), else the
    nearest site to ?lat/?lon. Returns (err_response, site, nearby, code,
    keys) — err_response is a ready (json, status) tuple when resolution
    fails. `code` is the first product code in the chain that actually has
    scans in the bucket (N0Q/N0U-style ghosts resolve to None here).
    """
    lat = request.args.get("lat", type=float)
    lon = request.args.get("lon", type=float)
    site_param = (request.args.get("site") or "").strip().upper()
    nearby = []
    if lat is not None and lon is not None:
        from utils.nexrad_fetcher import get_nearest_nexrad_site_info
        info = get_nearest_nexrad_site_info(lat, lon, n=3) or []
        nearby = [{"id": s.get("id"), "distance_km": round(float(s.get("distance_km") or 0), 1)}
                  for s in info if s.get("id")]
    if site_param:
        if not re.fullmatch(r"[A-Z]{3,4}", site_param):
            return (jsonify({"error": "bad site"}), 400), None, None, None, None
        site = site_param
    elif nearby:
        site = nearby[0]["id"]
    else:
        return (jsonify({"error": "site or lat/lon required"}), 400), None, None, None, None
    n = min(max(request.args.get("n", type=int) or 8, 1), 12)
    code = keys = None
    for c in _SITE_PRODUCTS[product]:
        ks = _list_recent_scans(site, c, n)
        if ks:
            code, keys = c, ks
            break
    return None, site, nearby, code, keys


@preview_bp.route("/api/preview/radar/site-frames")
def api_radar_site_frames():
    """Frame list for the local-radar animation: the last n scans of the
    nearest (or pinned) site, oldest→newest. Frames render lazily — each
    image_url renders on first fetch and is cached per scan thereafter; only
    the newest frame is rendered here (it supplies bounds + labels)."""
    product = (request.args.get("product") or "REF").upper()
    if product not in _SITE_PRODUCTS:
        return jsonify({"error": "unknown product"}), 400
    err, site, nearby, code, keys = _resolve_local_radar(product)
    if err:
        return err
    if not code:
        return jsonify({"error": "no data", "site": site, "nearby_sites": nearby}), 404
    latest = _render_site_scan(site, code, _stamp_of(keys[-1]))
    if not latest:
        return jsonify({"error": "render failed", "site": site, "nearby_sites": nearby}), 404
    now = datetime.now(timezone.utc)
    frames = []
    for k in keys:
        stamp = _stamp_of(k)
        dt = _stamp_dt(stamp)
        frames.append({
            "stamp":     stamp,
            "scan_utc":  dt.isoformat() if dt else None,
            "age_s":     max(0, int((now - dt).total_seconds())) if dt else None,
            "image_url": f"/api/preview/radar/site-frame/{site}/{code}/{stamp}",
        })
    return jsonify({
        "site": site,
        "nearby_sites": nearby,
        "product": product,
        "product_used": code,
        "value_label": latest["value_label"],
        "bounds": latest["bounds"],
        "scan_utc": latest["scan_utc"],
        "age_s": latest["age_s"],
        "frames": frames,
    })


@preview_bp.route("/api/preview/radar/site-frame/<site>/<code>/<stamp>")
def api_radar_site_frame(site, code, stamp):
    code = code.upper()
    if code not in _CODE_TO_STYLE or not re.fullmatch(r"\d{4}(_\d{2}){5}", stamp):
        return "", 404
    meta = _render_site_scan(site.upper(), code, stamp)
    if not meta:
        return "", 404
    resp = Response(meta["png"], mimetype="image/png")
    # A stamp names one immutable archived scan — cache hard.
    resp.headers["Cache-Control"] = "public, max-age=86400, immutable"
    return resp


@preview_bp.route("/api/preview/radar/site-overlay")
def api_radar_site_overlay():
    """Back-compat: latest scan only, original response shape."""
    product = (request.args.get("product") or "REF").upper()
    if product not in _SITE_PRODUCTS:
        return jsonify({"error": "unknown product"}), 400
    err, site, nearby, code, keys = _resolve_local_radar(product)
    if err:
        return err
    meta = _render_site_scan(site, code, _stamp_of(keys[-1])) if code else None
    if not meta:
        return jsonify({"error": "no data", "site": site}), 404
    return jsonify({
        **{k: v for k, v in meta.items() if k not in ("png", "stamp")},
        "site": site,
        "site_distance_km": (nearby[0]["distance_km"] if nearby else None),
        "nearby_sites": nearby,
        "image_url": f"/api/preview/radar/site-frame/{site}/{code}/{meta['stamp']}",
    })


@preview_bp.route("/api/preview/radar/site-image/<site>/<product>")
def api_radar_site_image(site, product):
    """Back-compat: latest PNG for (site, friendly product)."""
    product = product.upper()
    if product not in _SITE_PRODUCTS:
        return "", 404
    site = site.upper()
    for c in _SITE_PRODUCTS[product]:
        keys = _list_recent_scans(site, c, 1)
        if keys:
            meta = _render_site_scan(site, c, _stamp_of(keys[-1]))
            if meta:
                resp = Response(meta["png"], mimetype="image/png")
                resp.headers["Cache-Control"] = "public, max-age=300"
                return resp
    return "", 404


# ── SEO plumbing (2026-08-17) ────────────────────────────────────────────────
# Served by Flask because nginx's SPA catch-all would otherwise rewrite these
# to /preview and hand crawlers HTML for robots.txt. nginx has exact-match
# locations proxying both paths here.
_SITE_BASE = os.getenv("CALM_PUBLIC_BASE_URL", "https://calmweather.io")


@preview_bp.route("/robots.txt")
def robots_txt():
    return Response(
        "User-agent: *\n"
        "Allow: /\n"
        "Disallow: /api/\n"
        "Disallow: /dev/\n"
        f"\nSitemap: {_SITE_BASE}/sitemap.xml\n",
        mimetype="text/plain")


@preview_bp.route("/sitemap.xml")
def sitemap_xml():
    # The hash routes (#map, #stats…) are one URL to crawlers — only real
    # server-rendered paths belong here.
    pages = ["/", "/tornado", "/stats", "/model", "/about", "/privacy"]
    urls = "\n".join(
        f"  <url><loc>{_SITE_BASE}{p if p != '/' else '/'}</loc></url>" for p in pages)
    return Response(
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        f"{urls}\n</urlset>\n",
        mimetype="application/xml")


# ── CALM monitoring zones — smoothed density contours ───────────────────────
# Replaces the original overlapping-circles field (2026-08-26). Contours read
# as coherent zones instead of lumpy blobs, but they are deliberately NOT
# drawn in SPC's visual language: SPC polygons are meteorologist-drawn risk
# boundaries carrying real authority, while this is an aggregate of low-tier
# signals that verify ~0.7% of the time. Soft dashed edges + neutral colour +
# the legend caveat keep it reading as a FIELD, never a forecast.
_WF_LAT0, _WF_LAT1 = 20.0, 55.0
_WF_LON0, _WF_LON1 = -130.0, -55.0
_WF_STEP = 0.1                 # grid resolution in degrees
_WF_SIGMA_LAT = 4.0            # kernel sigma in cells (~44 km)
# Thresholds in "overlapping scan points". Calibrated 2026-08-26 against
# real quiet-day data: a single isolated scan peaks at exactly 1.0 and must
# never draw, while a coherent multi-hour track (5 scans drifting SW down the
# Missouri bootheel) peaked at 1.89 — a genuine "CALM is watching here"
# signal that 2.0 was silently discarding. 1.5 keeps isolated scans and mere
# pairs out while letting sustained tracks through.
_WF_LEVEL_WATCH = 1.5
_WF_LEVEL_FOCUS = 5.0
_WF_MIN_RING_PTS = 8
_WF_MIN_AREA_CELLS = 20.0      # ~1,900 km² — drop specks
_WF_MAX_RINGS = 40


def _watch_field_contours(points):
    """Kernel-density contours from scan points. Returns [{level, ring}]."""
    import numpy as np
    from scipy import ndimage
    from skimage import measure

    if len(points) < 3:
        return []
    nlat = int((_WF_LAT1 - _WF_LAT0) / _WF_STEP) + 1
    nlon = int((_WF_LON1 - _WF_LON0) / _WF_STEP) + 1
    grid = np.zeros((nlat, nlon), dtype=np.float32)
    for la, lo in points:
        r = int(round((la - _WF_LAT0) / _WF_STEP))
        c = int(round((lo - _WF_LON0) / _WF_STEP))
        if 0 <= r < nlat and 0 <= c < nlon:
            grid[r, c] += 1.0

    # A degree of longitude is shorter than a degree of latitude, so stretch
    # the longitude sigma to keep the kernel round in KILOMETRES.
    sig_lon = _WF_SIGMA_LAT / max(0.3, math.cos(math.radians(38.0)))
    dens = ndimage.gaussian_filter(grid, sigma=(_WF_SIGMA_LAT, sig_lon), mode="constant")
    # Rescale so one isolated scan point peaks at ~1.0 — thresholds then read
    # literally as "this many overlapping scan points".
    dens *= 2.0 * math.pi * _WF_SIGMA_LAT * sig_lon

    peak = float(dens.max()) if dens.size else 0.0
    if peak < _WF_LEVEL_WATCH:
        return []          # nothing coherent — draw nothing rather than specks

    out = []
    for level, name in ((_WF_LEVEL_WATCH, "watch"), (_WF_LEVEL_FOCUS, "focus")):
        if peak < level:
            continue
        for ring in measure.find_contours(dens, level):
            if len(ring) < _WF_MIN_RING_PTS:
                continue
            rr, cc = ring[:, 0], ring[:, 1]
            area = 0.5 * abs(float(np.dot(rr, np.roll(cc, 1)) - np.dot(cc, np.roll(rr, 1))))
            if area < _WF_MIN_AREA_CELLS:
                continue
            stride = 2 if len(ring) > 80 else 1
            coords = [[round(float(_WF_LAT0 + r * _WF_STEP), 3),
                       round(float(_WF_LON0 + c * _WF_STEP), 3)]
                      for r, c in ring[::stride]]
            if len(coords) >= _WF_MIN_RING_PTS:
                out.append({"level": name, "ring": coords})
            if len(out) >= _WF_MAX_RINGS:
                return out
    return out


@preview_bp.route("/api/preview/data/watch-field")
def api_watch_field():
    """Aggregate "monitoring zones" field (2026-08-17, contours 2026-08-26).

    Where CALM's own estimates (any tier — in practice overwhelmingly lows)
    clustered over the last 6 h, as smoothed kernel-density contours at two
    levels. Individual lows run ~0.7% precision and must never render as
    point markers; as an aggregate field they communicate "CALM is watching
    here" at the honest altitude. urn: rows (NWS-derived echoes) are
    excluded — this field is CALM's signal, not a re-shade of NWS.
    """
    pts = []
    try:
        cutoff = (datetime.now(timezone.utc) - timedelta(hours=6)).isoformat()
        with contextlib.closing(_get_db()) as conn:
            rows = conn.execute(
                "SELECT lat, lon FROM predictions "
                "WHERE timestamp >= ? AND id NOT LIKE 'urn:%' "
                "AND lat IS NOT NULL AND lon IS NOT NULL",
                (cutoff,),
            ).fetchall()
        for r in rows:
            la, lo = float(r["lat"]), float(r["lon"])
            if _WF_LAT0 <= la <= _WF_LAT1 and _WF_LON0 <= lo <= _WF_LON1:
                pts.append((la, lo))
    except Exception as e:
        logger.warning("watch-field query failed: %s", e)

    try:
        contours = _watch_field_contours(pts)
    except Exception as e:
        logger.warning("watch-field contouring failed: %s", e)
        contours = []

    return jsonify({
        "contours":      contours,
        "count":         len(contours),
        "points_used":   len(pts),
        "levels":        {"watch": _WF_LEVEL_WATCH, "focus": _WF_LEVEL_FOCUS},
        "window_hours":  6,
        "generated_utc": datetime.now(timezone.utc).isoformat(),
    })


@preview_bp.route("/api/preview/debug/iem-watches")
def api_debug_iem_watches():
    """Dev-only diagnostic: dump the current IEM watch cache so you can see
    what numbers are available for polygon enrichment.  Hit /api/preview/
    debug/iem-watches?refresh=1 to force a live re-fetch (bypass Redis)."""
    if not _DEV_ROUTES_ENABLED:
        return "", 404
    if request.args.get("refresh"):
        rc = _get_redis()
        if rc:
            try: rc.delete(_IEM_CACHE_KEY)
            except Exception: pass
    watches = _fetch_iem_watches()
    return jsonify({
        "count":   len(watches),
        "numbers": sorted(watches.keys()),
        # Polygon bodies omitted to keep response small; include a centroid
        # so you can confirm the geography without a 500KB payload.
        "summary": {
            k: {
                "type": v.get("type"),
                "centroid": [v.get("centroid_lat"), v.get("centroid_lon")],
                "polygon_points": len(v.get("polygon") or []),
            }
            for k, v in watches.items()
        },
    })


@preview_bp.route("/api/preview/data/stats")
def api_stats():
    """
    Return model accuracy stats + recent SPC report rows for the Stats screen.
    Reads from SQLite — same tables as /api/model/accuracy and /api/spc/reports.
    Cached for 10 minutes because SPC spatial-matching runs N SQL queries (one per report).
    """
    from flask import request as freq
    global _stats_cache
    range_key = freq.args.get('range', '30d')
    now = time.time()
    cached = _stats_cache.get(range_key)
    if cached and cached["data"] is not None and (now - cached["ts"]) < STATS_CACHE_TTL:
        return jsonify(cached["data"])

    # Map range key to since_date
    _days_map = {'7d': 7, '30d': 30, '90d': 90}
    if range_key in _days_map:
        since_date = (datetime.now(timezone.utc) - timedelta(days=_days_map[range_key])).strftime('%Y-%m-%d')
    else:  # YTD
        since_date = datetime.now(timezone.utc).strftime('%Y-01-01')

    try:
        conn = _get_db()

        # Ensure index exists for the spatial+date candidate query (one-time, fast if already present)
        try:
            conn.execute("""
                CREATE INDEX IF NOT EXISTS idx_pred_spatial
                ON predictions (is_ml_prediction, lat, lon, prediction_time)
            """)
            conn.commit()
        except Exception:
            pass

        # ── Summary stats ────────────────────────────────────────────────────
        row = conn.execute("""
            SELECT
                COUNT(*) AS total_ml,
                SUM(CASE WHEN validated=1 THEN 1 ELSE 0 END) AS validated,
                SUM(CASE WHEN validation_outcome='hit' THEN 1 ELSE 0 END) AS hits,
                SUM(CASE WHEN validation_outcome='false_alarm' THEN 1 ELSE 0 END) AS false_alarms
            FROM predictions
            WHERE is_ml_prediction=1
              AND date(timestamp) >= ?
        """, (since_date,)).fetchone()

        total     = int(row["total_ml"] or 0)
        validated = int(row["validated"] or 0)
        hits      = int(row["hits"] or 0)
        fas       = int(row["false_alarms"] or 0)
        # 2026-06-27 fix: FN = real missed SPC events (matches /api/model/accuracy), not
        # (validated - hits - fas) which counted correct no-event predictions as false
        # negatives and crushed POD/CSI. (This `overall` block isn't currently rendered by
        # the Stats UI; corrected for API consumers. POD still approximate until row-level
        # hits are event-deduped.)
        try:
            _fn = conn.execute(
                "SELECT COUNT(*) AS n FROM labeled_events WHERE source='spc_fn' AND event_date >= ? "
                "AND COALESCE(maintenance_note,'') = ''",
                (since_date,)).fetchone()
            fns = int(_fn["n"] or 0) if _fn else 0
        except Exception:
            fns = max(0, validated - hits - fas)
        pod = round(hits / (hits + fns), 3) if (hits + fns) > 0 else 0
        far = round(fas  / (hits + fas),  3) if (hits + fas)  > 0 else 0
        csi = round(hits / (hits + fas + fns), 3) if (hits + fas + fns) > 0 else 0

        # ── SPC reports: live spatial match (same logic as main app api_spc_reports) ──

        spc_rows_raw = conn.execute("""
            SELECT id, report_date, report_time, lat, lon, state, county,
                   ef_rating, comments, maintenance_note
            FROM spc_reports
            WHERE report_date >= ?
            ORDER BY report_date DESC, report_time DESC
        """, (since_date,)).fetchall()

        # Deduplicate: same county+state+date within a 10-min window → keep highest EF rating.
        # SPC logs each tornado segment separately so the same event often appears 2-4 times.
        def _spc_bucket(rt):
            s = str(rt or "0000").zfill(4)
            try: return int(s[:2]) * 60 + (int(s[2:]) // 10) * 10
            except: return 0

        def _ef_rank(ef):
            if ef and str(ef).upper().startswith("EF"):
                try: return int(str(ef)[2:])
                except: pass
            return -1

        _dedup = {}
        for r in spc_rows_raw:
            key = (r["report_date"], r["state"] or "", r["county"] or "", _spc_bucket(r["report_time"]))
            if key not in _dedup or _ef_rank(r["ef_rating"]) > _ef_rank(_dedup[key]["ef_rating"]):
                _dedup[key] = r
        spc_rows_raw = sorted(_dedup.values(), key=lambda r: (r["report_date"], r["report_time"]), reverse=True)

        spc_reports = []
        agg_caught = agg_near = agg_missed_spc = agg_maint_spc = 0

        for r in spc_rows_raw:
            r_lat, r_lon = r["lat"], r["lon"]
            r_date = r["report_date"]
            # CALM was down for this one — show it, don't score it.
            if r["maintenance_note"]:
                agg_maint_spc += 1
                rt_m = str(r["report_time"] or "0000").zfill(4)
                spc_reports.append({
                    "iso":  f"{r_date}T{rt_m[:2]}:{rt_m[2:]}:00Z",
                    "loc":  f"{r['county']}, {r['state']}" if r["county"] else (r["state"] or ""),
                    "ef":   r["ef_rating"] or "UNK",
                    "st":   "maintenance",
                    "pred": None,
                    "note": (r["comments"] or "")[:120],
                })
                continue
            try:
                dt_obj = datetime.strptime(r_date, '%Y-%m-%d')
                prev_date = (dt_obj - timedelta(days=1)).strftime('%Y-%m-%d')
                next_date = (dt_obj + timedelta(days=1)).strftime('%Y-%m-%d')
            except Exception:
                prev_date = next_date = r_date

            candidates = conn.execute("""
                SELECT id, location, risk_level, formation_chance, lat, lon, cluster_members
                FROM predictions
                WHERE date(prediction_time) BETWEEN ? AND ?
                  AND is_ml_prediction = 1
                  AND lat  BETWEEN ? AND ?
                  AND lon  BETWEEN ? AND ?
            """, (prev_date, next_date,
                  r_lat - 2.5, r_lat + 2.5,
                  r_lon - 2.5, r_lon + 2.5)).fetchall()

            best = None
            best_dist = float('inf')
            for cand in candidates:
                members_json = cand["cluster_members"] if "cluster_members" in cand.keys() else None
                if members_json:
                    try:
                        members = json.loads(members_json)
                        d = min(_haversine_km(r_lat, r_lon, m[0], m[1]) for m in members)
                    except Exception:
                        d = _haversine_km(r_lat, r_lon, cand["lat"], cand["lon"])
                else:
                    d = _haversine_km(r_lat, r_lon, cand["lat"], cand["lon"])
                if d < best_dist:
                    best_dist = d
                    best = cand

            if best_dist <= 48.0:
                st = "caught"; agg_caught += 1
            elif best_dist <= 121.0:
                st = "near"; agg_near += 1
            else:
                st = "missed"; agg_missed_spc += 1

            pred_data = None
            if best and best_dist <= 121.0:
                pred_data = {
                    "c":    (best["risk_level"] or "low").upper(),
                    "areas": best["location"] or "",
                    "d":    round(best_dist * 0.621, 1),  # km → miles (frontend labels this "mi")
                    "p":    int(best["formation_chance"] or 0),
                }

            # Build UTC ISO timestamp from SPC report_date (YYYY-MM-DD) + report_time (HHMM UTC)
            rt = str(r["report_time"] or "0000").zfill(4)
            try:
                spc_iso = f"{r['report_date']}T{rt[:2]}:{rt[2:]}:00Z"
            except Exception:
                spc_iso = None

            spc_reports.append({
                "iso":  spc_iso,
                "loc":  f"{r['county']}, {r['state']}" if r["county"] else (r["state"] or ""),
                "ef":   r["ef_rating"] or "UNK",
                "st":   st,
                "pred": pred_data,
                "note": (r["comments"] or "")[:120],
            })
            if len(spc_reports) >= 100:
                # Count remaining rows for aggregate without building display rows
                remaining = spc_rows_raw[len(spc_reports):]
                for rr in remaining:
                    if rr["maintenance_note"]:
                        agg_maint_spc += 1
                        continue
                    rr_lat, rr_lon = rr["lat"], rr["lon"]
                    rr_date = rr["report_date"]
                    try:
                        dt_obj = datetime.strptime(rr_date, '%Y-%m-%d')
                        p2 = (dt_obj - timedelta(days=1)).strftime('%Y-%m-%d')
                        n2 = (dt_obj + timedelta(days=1)).strftime('%Y-%m-%d')
                    except Exception:
                        p2 = n2 = rr_date
                    cands2 = conn.execute("""
                        SELECT lat, lon, cluster_members FROM predictions
                        WHERE date(prediction_time) BETWEEN ? AND ?
                          AND is_ml_prediction = 1
                          AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?
                    """, (p2, n2, rr_lat-2.5, rr_lat+2.5, rr_lon-2.5, rr_lon+2.5)).fetchall()
                    bd2 = float('inf')
                    for c2 in cands2:
                        mj = c2["cluster_members"] if "cluster_members" in c2.keys() else None
                        if mj:
                            try:
                                d2 = min(_haversine_km(rr_lat, rr_lon, m[0], m[1]) for m in json.loads(mj))
                            except Exception:
                                d2 = _haversine_km(rr_lat, rr_lon, c2["lat"], c2["lon"])
                        else:
                            d2 = _haversine_km(rr_lat, rr_lon, c2["lat"], c2["lon"])
                        if d2 < bd2:
                            bd2 = d2
                    if bd2 <= 48.0:   agg_caught      += 1
                    elif bd2 <= 121.0: agg_near        += 1
                    else:             agg_missed_spc  += 1
                break

        # Maintenance events stay out of the denominator — CALM wasn't running.
        agg_total_spc = agg_caught + agg_near + agg_missed_spc

        # ── NWS warnings — same logic as production get_nws_warnings() ──────────
        nws_rows_raw = []
        try:
            nws_rows_raw = conn.execute("""
                SELECT id, event, sent, expires, area_desc, state,
                       lat, lon, warning_date,
                       matched_prediction_id, locked_lead_minutes, maintenance_note
                FROM nws_tornado_warnings
                WHERE warning_date >= ?
                ORDER BY sent DESC
            """, (since_date,)).fetchall()
        except sqlite3.OperationalError:
            nws_rows_raw = []

        # Load ML predictions for spatial matching (same ±1-day window as production).
        # Derive this from since_date, not from _days_map: the map has no 'ytd'
        # key, so `.get(range_key, 30)` silently fell back to 30 days for the YTD
        # range. Warnings were then selected back to Jan 1 while the predictions
        # they are matched against only went back a month, so every warning older
        # than ~30 days scored as Missed and the YTD prediction rate collapsed
        # toward zero. since_date is already correct for every range.
        pred_since = (datetime.strptime(since_date, '%Y-%m-%d') - timedelta(days=1)).strftime('%Y-%m-%d')
        all_preds_raw = conn.execute("""
            SELECT id, location, risk_level, formation_chance, lat, lon, timestamp, cluster_members
            FROM predictions
            WHERE date(timestamp) >= ? AND is_ml_prediction = 1
        """, (pred_since,)).fetchall()
        raised = tier_history.load(conn)
        from collections import defaultdict as _dd
        preds_by_date = _dd(list)
        for p in all_preds_raw:
            dk = (p["timestamp"] or "")[:10]
            preds_by_date[dk].append(p)

        # Lead-time window: a prediction counts as "preceding" a warning when
        # issued within the configured validity window before it. A prediction issued after
        # warning is not allowed to count as a true positive.
        # this stops later predictions from being spuriously paired with
        # an unrelated warning across a stale cross-event gap. Before this
        # window was ±1 day, which produced cross-event false matches.
        _MAX_LEAD_MIN = NWS_LEAD_TIME_MAX_MINUTES
        _MIN_LEAD_MIN = 0

        def _min_dist_pred(wlat, wlon, cand):
            mb = cand["cluster_members"]
            if mb:
                try:
                    import json as _j
                    return min(_haversine_km(wlat, wlon, m[0], m[1]) for m in _j.loads(mb))
                except Exception:
                    pass
            return _haversine_km(wlat, wlon, cand["lat"], cand["lon"])

        warnings_out = []
        for r in nws_rows_raw:
            warn_id      = r["id"]
            sent         = r["sent"] or ""
            warning_date = r["warning_date"] or ""
            wlat, wlon   = r["lat"], r["lon"]

            if r["maintenance_note"]:
                try:
                    maint_iso = (datetime.fromisoformat(sent.replace("Z", "+00:00"))
                                         .astimezone(timezone.utc)
                                         .strftime("%Y-%m-%dT%H:%M:%SZ"))
                except Exception:
                    maint_iso = None
                warnings_out.append({"st": "maintenance", "iso": maint_iso,
                                     "lat": wlat, "lon": wlon,
                                     "warning_date": warning_date, "sent": sent,
                                     "area": r["area_desc"] or "", "state": r["state"] or "",
                                     "lead": "—", "pred": None})
                continue

            try:
                dt_obj    = datetime.strptime(warning_date, '%Y-%m-%d')
                prev_date = (dt_obj - timedelta(days=1)).strftime('%Y-%m-%d')
                next_date = (dt_obj + timedelta(days=1)).strftime('%Y-%m-%d')
            except Exception:
                prev_date = next_date = warning_date

            candidates = []
            for dk in (prev_date, warning_date, next_date):
                for p in preds_by_date.get(dk, []):
                    if wlat and wlon and p["lat"] and p["lon"]:
                        if abs(p["lat"] - wlat) <= 2.5 and abs(p["lon"] - wlon) <= 2.5:
                            candidates.append(p)

            try:
                sent_dt = datetime.fromisoformat(sent.replace("Z", "+00:00"))
            except Exception:
                sent_dt = None

            # Candidate matching.  `best_window` = closest prediction whose
            # timestamp falls inside [_MIN_LEAD_MIN, _MAX_LEAD_MIN] minutes of
            # the warning — this is the temporally-plausible match.  `best`
            # falls back to nearest-by-distance only when nothing within the
            # window qualifies (preserves the existing "near miss" / "missed"
            # categorisation for warnings with no nearby-in-time prediction).
            best, best_dist = None, float('inf')
            best_window, best_dist_window = None, float('inf')
            for cand in candidates:
                if not wlat or not wlon:
                    continue
                d = _min_dist_pred(wlat, wlon, cand)
                if d < best_dist:
                    best_dist = d; best = cand
                if sent_dt and cand["timestamp"]:
                    try:
                        cand_dt  = datetime.fromisoformat(cand["timestamp"].replace("Z", "+00:00"))
                        lead_min = (sent_dt - cand_dt).total_seconds() / 60
                        # Inside the temporal window AND spatially closest
                        # within that window → our real match.
                        if _MIN_LEAD_MIN <= lead_min <= _MAX_LEAD_MIN and d < best_dist_window:
                            best_dist_window = d; best_window = cand
                    except Exception:
                        pass

            if best_window is not None:
                best = best_window; best_dist = best_dist_window

            has_valid_predicted_match = best_window is not None and best_dist_window <= 48.0
            if has_valid_predicted_match:
                st = "predicted"
            elif best_dist <= 121.0:
                st = "near"
            else:
                st = "missed"

            # Prefer locked lead time if already stored; otherwise compute
            # from the matched prediction. Stale or late leads
            # are rendered without lead-time credit.
            locked_lead = r["locked_lead_minutes"]
            lead_minutes = locked_lead if locked_lead is not None and 0 <= locked_lead <= _MAX_LEAD_MIN else None
            if lead_minutes is None and st == "predicted" and best and sent_dt and best["timestamp"]:
                try:
                    cand_dt  = datetime.fromisoformat(best["timestamp"].replace("Z", "+00:00"))
                    computed = round((sent_dt - cand_dt).total_seconds() / 60)
                    if _MIN_LEAD_MIN <= computed <= _MAX_LEAD_MIN:
                        lead_minutes = computed
                except Exception:
                    pass

            pred_data = None
            if best and best_dist <= 121.0:
                _tier, _chance = best["risk_level"], best["formation_chance"]
                if sent_dt:  # as it stood when the warning came out
                    _tier, _chance = tier_history.state_at(
                        raised.get(best["id"]), sent_dt, _tier, _chance)
                pred_data = {
                    "c":     (_tier or "low").upper(),
                    "areas": best["location"] or "",
                    "d":     round(best_dist * 0.621, 1),  # km → miles
                    "p":     int(_chance or 0),
                }

            # TIME BUG FIX: the DB stores `sent` with a timezone offset
            # (e.g. "2026-04-23T14:13:00-05:00" = 2:13 PM CDT).  The previous
            # code did `.strftime("%Y-%m-%dT%H:%M:%SZ")` which wrote out the
            # LOCAL-time components and slapped "Z" on, causing the frontend
            # to treat 2:13 PM CDT as 2:13 PM UTC and display it as 9:13 AM
            # CDT after its own UTC→local conversion.  astimezone(utc) first
            # converts the value to real UTC before formatting.
            nws_iso = None
            try:
                nws_iso = (datetime.fromisoformat(sent.replace("Z", "+00:00"))
                                    .astimezone(timezone.utc)
                                    .strftime("%Y-%m-%dT%H:%M:%SZ"))
            except Exception:
                pass

            # Lead-time string.  Positive leads: "+N min" (CALM predicted
            # before NWS).  Negative leads: "−Nm" or "−Hh Mm" so the user
            # can see when CALM matched the storm but didn't lead.
            if lead_minutes is None:
                lead_str = "—"
            elif lead_minutes > 0:
                lead_str = f"+{lead_minutes} min"
            elif lead_minutes == 0:
                lead_str = "0 min"
            else:
                m = abs(lead_minutes)
                lead_str = (f"−{m // 60}h {m % 60}m" if m >= 60 else f"−{m}m")

            warnings_out.append({
                "iso":          nws_iso,
                "area":         r["area_desc"] or "",
                "state":        r["state"] or "",
                "lat":          wlat,
                "lon":          wlon,
                "warning_date": warning_date,
                "st":           st,
                "lead":         lead_str,
                "pred":         pred_data,
            })

        # Deduplicate successive updates for same storm — 80 km radius, same day (matches production)
        DEDUP_KM = 80.0
        deduped = []
        for w in warnings_out:
            if w["lat"] and w["lon"]:
                too_close = any(
                    w["warning_date"] == s["warning_date"]
                    and s["lat"] and s["lon"]
                    and _haversine_km(w["lat"], w["lon"], s["lat"], s["lon"]) <= DEDUP_KM
                    for s in deduped
                )
                if too_close:
                    continue
            deduped.append(w)
        nws_reports = deduped

        agg_total_nws  = len([w for w in nws_reports if w["st"] != "maintenance"])
        agg_maint_nws  = sum(1 for w in nws_reports if w["st"] == "maintenance")
        agg_nws_pred   = sum(1 for w in nws_reports if w["st"] == "predicted")
        agg_nws_near   = sum(1 for w in nws_reports if w["st"] == "near")
        agg_nws_missed = sum(1 for w in nws_reports if w["st"] == "missed")

        # Measure archive coverage while the connection is still open.
        spc_coverage = _archive_coverage(conn, "spc_reports", "report_date", since_date)
        nws_coverage = _archive_coverage(conn, "nws_tornado_warnings", "warning_date", since_date)

        conn.close()

        detect_rate   = f"{round(agg_caught/agg_total_spc*100)}%" if agg_total_spc > 0 else "—"
        coverage_rate = f"{round((agg_caught+agg_near)/agg_total_spc*100)}%" if agg_total_spc > 0 else "—"
        pred_rate     = f"{round(agg_nws_pred/agg_total_nws*100, 1)}%" if agg_total_nws > 0 else "—"

        pos_leads = [
            int(w["lead"].replace("+","").replace(" min",""))
            for w in nws_reports if w["lead"] and w["lead"].startswith("+")
        ]
        avg_lead = f"+{round(sum(pos_leads)/len(pos_leads))} min" if pos_leads else "—"

        result = {
            "spc": {
                "stats": [
                    {"k": "SPC tornadoes",       "v": agg_total_spc,  "kind": "num"},
                    {"k": "Caught (≤30 mi)",      "v": agg_caught,     "kind": "num", "hl": "good"},
                    {"k": "Near miss (≤75 mi)",   "v": agg_near,       "kind": "num", "hl": "warn"},
                    {"k": "Missed",               "v": agg_missed_spc, "kind": "num", "hl": "bad"},
                    {"k": "Under maintenance",    "v": agg_maint_spc,  "kind": "num"},
                    {"k": "Detection rate",       "v": detect_rate,    "kind": "pct", "hl": "good"},
                    {"k": "Coverage rate",        "v": coverage_rate,  "kind": "pct", "hl": "good"},
                ],
                "rows":  spc_reports,
                "total": agg_total_spc,
                "coverage": spc_coverage,
            },
            "nws": {
                "stats": [
                    {"k": "NWS tornado warnings", "v": agg_total_nws,  "kind": "num"},
                    {"k": "Predicted (≤30 mi)",   "v": agg_nws_pred,   "kind": "num", "hl": "good"},
                    {"k": "Near miss (≤75 mi)",   "v": agg_nws_near,   "kind": "num", "hl": "warn"},
                    {"k": "Missed",               "v": agg_nws_missed, "kind": "num", "hl": "bad"},
                    {"k": "Under maintenance",    "v": agg_maint_nws,  "kind": "num"},
                    {"k": "Prediction rate",      "v": pred_rate,      "kind": "pct", "hl": "good"},
                    {"k": "Avg lead time vs NWS", "v": avg_lead,       "kind": "pct", "hl": "good"},
                ],
                "rows":  nws_reports,
                "total": agg_total_nws,
                "coverage": nws_coverage,
            },
            "overall": {
                "total_ml":  total,
                "validated": validated,
                "hits":      hits,
                "pod":       pod,
                "far":       far,
                "csi":       csi,
            },
            "synced_at": datetime.now(timezone.utc).isoformat(),
        }
        with _stats_lock:
            _stats_cache[range_key] = {"data": result, "ts": time.time()}
        return jsonify(result)

    except Exception as e:
        logger.error("preview stats error: %s", e, exc_info=True)
        return jsonify({"error": str(e)}), 500


def _archive_coverage(conn, table, date_col, since_date):
    """How much of `since_date`..today this table actually holds.

    The Stats page computes a rate over a named window ("30d", "YTD"). If the
    underlying archive is missing part of that window the rate is still shown
    under the full label, which overstates the sample. This measures the span
    the stored rows actually cover so the UI can say so.

    `span_days` is first-to-last row inside the window, not a count of days that
    have rows: a genuinely quiet day has no warnings and is still covered. A
    large internal gap is the signal that records are missing rather than the
    weather being quiet, so that is reported separately.

    Returns None when the table is unreadable, so callers degrade to silence
    rather than to a false "complete".
    """
    try:
        today = datetime.now(timezone.utc).date()
        start = datetime.strptime(since_date, "%Y-%m-%d").date()
        window_days = max(1, (today - start).days + 1)

        row = conn.execute(
            f"SELECT MIN({date_col}) a, MAX({date_col}) b, COUNT(*) n FROM {table} "
            f"WHERE {date_col} >= ?", (since_date,)).fetchone()
        if not row or not row["n"]:
            return {"window_days": window_days, "span_days": 0, "first": None,
                    "last": None, "largest_gap_days": 0, "complete": False}

        first = datetime.strptime(row["a"][:10], "%Y-%m-%d").date()
        last = datetime.strptime(row["b"][:10], "%Y-%m-%d").date()
        span_days = (last - first).days + 1

        dates = [datetime.strptime(r[0][:10], "%Y-%m-%d").date() for r in conn.execute(
            f"SELECT DISTINCT {date_col} FROM {table} WHERE {date_col} >= ? ORDER BY 1",
            (since_date,)).fetchall()]
        largest_gap = 0
        for i in range(1, len(dates)):
            largest_gap = max(largest_gap, (dates[i] - dates[i - 1]).days - 1)
        # Also count a missing head or tail of the window as a gap.
        largest_gap = max(largest_gap, (first - start).days, (today - last).days)

        return {
            "window_days": window_days,
            "span_days": span_days,
            "first": first.isoformat(),
            "last": last.isoformat(),
            "largest_gap_days": max(0, largest_gap),
            # "Complete enough to quote under this label" is judged on the
            # largest hole alone. A span test punishes quiet weather: a calm
            # week at the start of the window is not missing data. The gap
            # figure already folds in a missing head or tail of the window.
            "complete": largest_gap <= max(3, window_days * 0.15),
        }
    except Exception as e:
        logger.debug("_archive_coverage(%s): %s", table, e)
        return None


@preview_bp.route("/api/preview/data/alert/<path:alert_id>")
def api_alert_detail(alert_id):
    """Return detail for a single NWS alert + nearest CALM prediction ingredients."""
    alert_id = unquote(alert_id)  # ensure %3A → : in case Werkzeug didn't decode
    alert = None

    # 1 — try Redis alerts cache
    rc = _get_redis()
    if rc:
        try:
            raw = rc.get("calm:alerts:v2")
            if raw:
                for a in json.loads(raw).get("alerts", []):
                    if a.get("id") == alert_id:
                        alert = a
                        break
        except Exception:
            pass

    # 2 — always fetch NWS API for geometry; fall back to affectedZones when alert has no polygon
    try:
        resp = requests.get(
            f"https://api.weather.gov/alerts/{alert_id}",
            headers={"User-Agent": "CALM/1.0"},
            timeout=8,
        )
        if resp.ok:
            data  = resp.json()
            props = data.get("properties", {})
            ll, c_lat, c_lon = _extract_polygon(data.get("geometry") or {})

            # Many NWS alerts use county/zone codes and have no polygon geometry.
            # Fall back to the first affectedZone's geometry to get a centroid.
            if c_lat is None:
                for zone_url in (props.get("affectedZones") or [])[:3]:
                    try:
                        zr = requests.get(zone_url, headers={"User-Agent": "CALM/1.0"}, timeout=5)
                        if not zr.ok:
                            continue
                        zgeom = zr.json().get("geometry") or {}
                        # GeometryCollection — pick the first Polygon sub-geometry
                        if zgeom.get("type") == "GeometryCollection":
                            for sg in (zgeom.get("geometries") or []):
                                if sg.get("type") == "Polygon":
                                    zgeom = sg
                                    break
                        zll, zc_lat, zc_lon = _extract_polygon(zgeom)
                        if zc_lat is not None:
                            ll, c_lat, c_lon = zll, zc_lat, zc_lon
                            break
                    except Exception:
                        continue

            if alert:
                alert["centroid_lat"] = c_lat
                alert["centroid_lon"] = c_lon
                alert["polygon"]      = ll
                if not alert.get("description"):
                    alert["description"] = props.get("description", "")
                if not alert.get("severity"):
                    alert["severity"] = props.get("severity", "")
                # The Redis calm:alerts:v2 shape has no raw ISO `sent` (only a
                # formatted display time) — backfill it here or the
                # calm_flagged enrichment below can't compute lead time.
                if not alert.get("sent"):
                    alert["sent"] = props.get("sent", "") or props.get("effective", "")
            else:
                alert = {
                    "id":           alert_id,
                    "event":        props.get("event", ""),
                    "headline":     props.get("headline", ""),
                    "description":  props.get("description", ""),
                    "area":         props.get("areaDesc", ""),
                    "sent":         props.get("sent", ""),
                    "expires":      props.get("expires", ""),
                    "severity":     props.get("severity", ""),
                    "centroid_lat": c_lat,
                    "centroid_lon": c_lon,
                    "polygon":      ll,
                }
    except Exception as e:
        logger.warning("preview alert detail NWS fetch failed: %s", e)

    # 2b — fallback: search NWS active alerts list by ID
    if not alert:
        try:
            resp2 = requests.get(
                "https://api.weather.gov/alerts/active",
                params={"event": "Tornado Warning,Tornado Watch,Severe Thunderstorm Warning,Flash Flood Warning"},
                headers={"User-Agent": "CALM/1.0"},
                timeout=8,
            )
            if resp2.ok:
                for f in resp2.json().get("features", []):
                    props = f.get("properties", {})
                    if props.get("id", "") == alert_id:
                        ll, c_lat, c_lon = _extract_polygon(f.get("geometry") or {})
                        alert = {
                            "id":           alert_id,
                            "event":        props.get("event", ""),
                            "headline":     props.get("headline", ""),
                            "description":  props.get("description", ""),
                            "area":         props.get("areaDesc", ""),
                            "sent":         props.get("sent", ""),
                            "expires":      props.get("expires", ""),
                            "severity":     props.get("severity", ""),
                            "centroid_lat": c_lat,
                            "centroid_lon": c_lon,
                            "polygon":      ll,
                        }
                        break
        except Exception as e:
            logger.warning("preview alert detail fallback search failed: %s", e)

    if not alert:
        return jsonify({"error": "alert not found"}), 404

    # Same "CALM flagged early" enrichment the list payload gets, so the
    # detail screen can tell the story too.
    _attach_calm_flagged([alert])

    # 3 — find nearest CALM prediction using alert centroid when available
    nearest_pred = None
    try:
        conn = _get_db()
        sent_date = (alert.get("sent") or "")[:10] or datetime.now(timezone.utc).strftime("%Y-%m-%d")
        try:
            dt = datetime.fromisoformat(sent_date)
            prev_d = (dt - timedelta(days=1)).strftime("%Y-%m-%d")
            next_d = (dt + timedelta(days=1)).strftime("%Y-%m-%d")
        except Exception:
            prev_d = next_d = sent_date

        c_lat = alert.get("centroid_lat")
        c_lon = alert.get("centroid_lon")

        if c_lat and c_lon:
            cands = conn.execute("""
                SELECT id, lat, lon, location, risk_level, formation_chance,
                       cape, helicity, stp, srh_01km, scp, confidence_rating
                FROM predictions
                WHERE date(prediction_time) BETWEEN ? AND ?
                  AND is_ml_prediction = 1
                  AND risk_level IN ('high','extreme','moderate')
                  AND lat  BETWEEN ? AND ?
                  AND lon  BETWEEN ? AND ?
                ORDER BY formation_chance DESC
                LIMIT 200
            """, (prev_d, next_d, c_lat - 2.5, c_lat + 2.5, c_lon - 2.5, c_lon + 2.5)).fetchall()
            best = None; best_dist = float('inf')
            for cand in cands:
                d = _haversine_km(c_lat, c_lon, cand["lat"], cand["lon"])
                if d < best_dist:
                    best_dist = d; best = cand
        else:
            cands = conn.execute("""
                SELECT id, lat, lon, location, risk_level, formation_chance,
                       cape, helicity, stp, srh_01km, scp, confidence_rating
                FROM predictions
                WHERE date(prediction_time) BETWEEN ? AND ?
                  AND is_ml_prediction = 1
                  AND risk_level IN ('high','extreme','moderate')
                ORDER BY formation_chance DESC
                LIMIT 1
            """, (prev_d, next_d)).fetchall()
            best = dict(cands[0]) if cands else None

        conn.close()

        if best:
            nearest_pred = {
                "lat":               best["lat"],
                "lon":               best["lon"],
                "location":          best["location"],
                "risk_level":        best["risk_level"],
                "formation_chance":  best["formation_chance"],
                "cape":              best["cape"],
                "helicity":          best["helicity"],
                "stp":               best["stp"],
                "srh_01km":          best["srh_01km"],
                "scp":               best["scp"],
                "confidence_rating": best["confidence_rating"],
            }
    except Exception as e:
        logger.warning("preview alert detail pred lookup failed: %s", e)

    sev = _alert_sev(alert.get("event", ""))
    return jsonify({
        "id":                  alert_id,
        "type":                "alert",
        "event":               alert.get("event", ""),
        "headline":            alert.get("headline", ""),
        "description":         alert.get("description", ""),
        "area":                alert.get("area") or alert.get("areaDesc", ""),
        "issued":              _fmt_time(alert.get("sent") or alert.get("effective", "")),
        "expires":             _fmt_time(alert.get("expires", "")),
        "severity":            alert.get("severity", ""),
        "sev":                 sev,
        "calm_flagged":        alert.get("calm_flagged"),
        "centroid_lat":        alert.get("centroid_lat"),
        "centroid_lon":        alert.get("centroid_lon"),
        "polygon":             alert.get("polygon", []),
        "nearest_prediction":  nearest_pred,
    })


@preview_bp.route("/api/preview/data/rotation-overlay")
def api_rotation_overlay_meta():
    """Metadata for the CONUS rotation-track map overlay (bounds + freshness)."""
    try:
        from utils.mrms_fetcher import render_conus_rotation_overlay
        png, bounds, valid_utc = render_conus_rotation_overlay()
        if not png:
            return jsonify({"available": False})
        return jsonify({
            "available": True,
            "url": "/api/preview/img/rotation-overlay.png",
            "bounds": bounds,
            "valid_utc": valid_utc,
        })
    except Exception as e:
        logger.debug("rotation-overlay meta failed: %s", e)
        return jsonify({"available": False})


@preview_bp.route("/api/preview/img/rotation-overlay.png")
def api_rotation_overlay_png():
    from flask import Response
    try:
        from utils.mrms_fetcher import render_conus_rotation_overlay
        png, _bounds, _valid = render_conus_rotation_overlay()
        if not png:
            return jsonify({"error": "overlay unavailable"}), 404
        return Response(png, mimetype="image/png",
                        headers={"Cache-Control": "public, max-age=90"})
    except Exception as e:
        logger.debug("rotation-overlay png failed: %s", e)
        return jsonify({"error": "overlay failed"}), 500


def _measured_structure(lat, lon):
    """Latest MRMS measurements near a prediction (75 min / 40 km): max of each
    field across recent observations. Display-only measurement facts for the
    detail card. Returns None when nothing was sampled nearby. Never raises."""
    try:
        if lat is None or lon is None:
            return None
        import math as _m
        dlat = 40.0 / 111.0
        dlon = 40.0 / (111.0 * max(0.2, _m.cos(_m.radians(lat))))
        conn = _get_db()
        rows = conn.execute(
            """SELECT lat, lon, azshear_02km, azshear_36km, mesh_mm, echotop50_km, observed_utc
               FROM azshear_observations
               WHERE observed_utc >= datetime('now', '-75 minutes')
                 AND lat BETWEEN ? AND ? AND lon BETWEEN ? AND ?""",
            (lat - dlat, lat + dlat, lon - dlon, lon + dlon)).fetchall()
        conn.close()
        best = {}
        latest = None
        for r in rows:
            d = 6371.0 * 2 * _m.asin(_m.sqrt(
                _m.sin(_m.radians(r["lat"] - lat) / 2) ** 2 +
                _m.cos(_m.radians(lat)) * _m.cos(_m.radians(r["lat"])) *
                _m.sin(_m.radians(r["lon"] - lon) / 2) ** 2))
            if d > 40.0:
                continue
            for k, col in (("azshear_02km", "azshear_02km"), ("azshear_36km", "azshear_36km"),
                           ("mesh_mm", "mesh_mm"), ("echotop50_km", "echotop50_km")):
                v = r[col]
                if v is not None and (k not in best or v > best[k]):
                    best[k] = v
            if latest is None or r["observed_utc"] > latest:
                latest = r["observed_utc"]
        if not best:
            return None
        best["as_of_utc"] = latest
        return best
    except Exception as e:
        logger.debug("measured-structure lookup failed: %s", e)
        return None


@preview_bp.route("/api/preview/radar-snapshot/<pred_id>/<kind>")
def api_radar_snapshot(pred_id, kind):
    """Serve the saved NEXRAD PNG for a prediction (ref or srv).

    Path comes from the predictions.radar_ref_path / radar_srv_path
    columns so we never expose arbitrary filesystem paths; we re-derive
    it here and verify it lives under the configured snapshot dir.
    """
    if kind not in ("ref", "srv", "rot"):
        return jsonify({"error": "kind must be 'ref', 'srv', or 'rot'"}), 400
    col = {"ref": "radar_ref_path", "srv": "radar_srv_path",
           "rot": "radar_rot_path"}[kind]
    raw_path = None
    try:
        conn = _get_db()
        row = conn.execute(
            f"SELECT {col} AS path FROM predictions WHERE id = ?",
            (pred_id,),
        ).fetchone()
        conn.close()
    except Exception as e:
        logger.error("radar-snapshot lookup failed: %s", e)
        return jsonify({"error": "lookup failed"}), 500

    if row and row["path"]:
        raw_path = row["path"]

    # Some visible prediction cards are served from Redis or recent snapshot
    # files even when the DB row was deduped/expired. Fall back before 404ing.
    if not raw_path:
        rc = _get_redis()
        if rc:
            try:
                raw = rc.get("calm:predictions")
                if raw:
                    payload = json.loads(raw)
                    for entry in payload.get("predictions", []):
                        if entry.get("id") == pred_id:
                            raw_path = entry.get(col)
                            break
            except Exception as e:
                logger.debug("radar-snapshot Redis fallback failed: %s", e)

    snap_root = os.path.abspath(os.getenv("RADAR_SNAPSHOT_DIR", "radar_snapshots"))
    if not raw_path:
        # Last-resort disk lookup for links from recently retired/clicked cards.
        # Only match our own generated filename pattern under RADAR_SNAPSHOT_DIR.
        suffix = f"{pred_id}_{kind}.png"
        try:
            candidates = sorted(
                Path(snap_root).glob(f"*/{suffix}"),
                key=lambda p: p.stat().st_mtime,
                reverse=True,
            )
            if candidates:
                raw_path = str(candidates[0])
        except Exception as e:
            logger.debug("radar-snapshot disk fallback failed: %s", e)

    if not raw_path:
        return jsonify({"error": "no snapshot for this prediction"}), 404

    # Contain path under RADAR_SNAPSHOT_DIR
    abs_path  = os.path.abspath(raw_path)
    if not abs_path.startswith(snap_root + os.sep):
        logger.warning("radar-snapshot path escape blocked: %s", abs_path)
        return jsonify({"error": "invalid path"}), 403
    if not os.path.exists(abs_path):
        return jsonify({"error": "file missing"}), 404
    return send_file(abs_path, mimetype="image/png", max_age=3600)


# Risk-window length used by the DetailScreen UI ("What happens next" → EXPIRED
# step).  Predictions older than this from the wall clock are considered
# expired/stale and the front-end suppresses the "● LIVE" badge accordingly.
# Keep in sync with `dev-storm.html` (1 h after the scan timestamp).
_DETAIL_RISK_WINDOW_MIN = 60
_HIDE_EXPIRED_PENDING_DETAILS = os.getenv(
    "CALM_HIDE_EXPIRED_PENDING_DETAILS", "true"
).strip().lower() not in {"0", "false", "no", "off"}


def _compute_is_expired(timestamp_iso: str | None, valid_until_iso: str | None) -> bool:
    """Return True when this scan's risk window has closed against wall clock.

    Prefer ``valid_until_utc`` when set at prediction time; otherwise fall
    back on a fixed 60-min age window matching the DetailScreen UI.  Any
    parse failure resolves to ``False`` (treat as live) so a malformed row
    never silently hides itself from the user.
    """
    now = datetime.now(timezone.utc)
    if valid_until_iso:
        try:
            vu = datetime.fromisoformat(str(valid_until_iso).replace("Z", "+00:00"))
            if vu.tzinfo is None:
                vu = vu.replace(tzinfo=timezone.utc)
            return vu <= now
        except Exception:
            pass
    if timestamp_iso:
        try:
            ts = datetime.fromisoformat(str(timestamp_iso).replace("Z", "+00:00"))
            if ts.tzinfo is None:
                ts = ts.replace(tzinfo=timezone.utc)
            return (now - ts).total_seconds() > _DETAIL_RISK_WINDOW_MIN * 60
        except Exception:
            pass
    return False


def _validation_is_pending(pred: dict) -> bool:
    """Return True when a prediction has not been resolved by validation."""
    validated = pred.get("validated")
    if isinstance(validated, str):
        validated_bool = validated.strip().lower() in {"1", "true", "yes"}
    else:
        validated_bool = bool(validated)
    if validated_bool:
        return False

    for key in ("val_outcome", "validation_outcome"):
        outcome = str(pred.get(key) or "").strip().lower()
        if outcome and outcome not in {"pending", "none", "null", "unknown"}:
            return False
    return True


def _prediction_has_nws_match(pred_id: str) -> bool:
    """Keep lead-matched prediction details available even before SPC validation."""
    if not pred_id:
        return False
    try:
        conn = _get_db()
        row = conn.execute(
            "SELECT 1 FROM nws_tornado_warnings WHERE matched_prediction_id = ? LIMIT 1",
            (pred_id,),
        ).fetchone()
        conn.close()
        return bool(row)
    except Exception:
        return False


def _should_hide_expired_pending_detail(pred: dict, is_expired: bool) -> bool:
    """Keep stale prediction details out of the live UI unless archive mode is explicit."""
    if not _HIDE_EXPIRED_PENDING_DETAILS:
        return False
    if request.args.get("archive") == "1":
        return False
    return is_expired


def _expired_pending_response():
    return jsonify({
        "error": "prediction expired",
        "reason": "expired_archived",
        "message": "This prediction is archived and no longer part of the live alert view.",
    }), 410


@preview_bp.route("/api/preview/data/prediction/<pred_id>")
def api_prediction_detail(pred_id):
    """Return full detail for a single prediction (used by DetailScreen).

    Lookup order:
      1. SQLite `predictions` table — the durable source of truth, matched
         by stable ID.
      2. Redis `calm:predictions` cache — used when a prediction is visible
         in the sidebar list (which also reads from Redis) but never made
         it to SQLite.  This happens by design: `log_prediction()` in
         app.py has two dedup gates that return without inserting when a
         near-duplicate or cluster-member already exists in the DB for the
         same storm event.  Without this fallback, clicking such a card
         404s — even though the sidebar just rendered it.

    Both branches annotate the response with `is_expired` and (when
    available) `valid_until_utc` so the front-end can tell at a glance
    whether to render this scan as live or as an archived snapshot —
    without re-computing the risk window from the local clock, which can
    drift between server and client.
    """
    try:
        conn = _get_db()
        p = conn.execute(
            """
            SELECT p.*, v.outcome AS val_outcome, v.distance_error_km, v.time_error_minutes,
                   v.ef_rating, v.notes AS val_notes
            FROM predictions p
            LEFT JOIN validation_results v ON v.prediction_id = p.id
            WHERE p.id = ?
            """,
            (pred_id,),
        ).fetchone()
        conn.close()

        if not p:
            # Redis fallback — same data source the list endpoint uses, so
            # anything the user can see in the sidebar is resolvable here.
            rc = _get_redis()
            cached = None
            if rc:
                try:
                    raw = rc.get("calm:predictions")
                    if raw:
                        payload = json.loads(raw)
                        for entry in (payload.get("predictions") or []):
                            if entry.get("id") == pred_id:
                                cached = entry
                                break
                except Exception as e:
                    logger.warning("preview detail: redis fallback read failed: %s", e)

            if not cached:
                logger.info("preview detail: %s not in DB or Redis (truly missing)", pred_id)
                return jsonify({"error": "not found"}), 404

            # Shape the Redis entry to match the DB-sourced response.  Keys in
            # the Redis payload come from the scan pipeline (app.py), which
            # uses a slightly different vocabulary than the DB columns (e.g.
            # `significant_tornado` vs `stp`), so map them explicitly.
            logger.info("preview detail: %s served from Redis fallback", pred_id)
            cached_freshness = _prediction_freshness(cached)
            cached_operational = _prediction_operational_basis(cached)
            cached_expired = _compute_is_expired(
                cached.get("timestamp"),
                cached.get("valid_until_utc"),
            )
            if _should_hide_expired_pending_detail(cached, cached_expired):
                return _expired_pending_response()
            return jsonify({
                "id":               cached.get("id"),
                "location":         cached.get("location"),
                "lat":              cached.get("lat"),
                "lon":              cached.get("lon"),
                "risk_level":       cached.get("risk_level") or cached.get("risk"),
                "formation_chance": cached.get("formation_chance") or cached.get("chance"),
                "probability":      cached.get("probability") or cached.get("tornado_probability"),
                "calm_probability": cached_operational["calm_probability"],
                "calm_probability_percent": cached_operational["calm_probability_percent"],
                "probability_label": cached_operational["probability_label"],
                "basis":            cached_operational["basis"],
                "basis_signals":    cached_operational["basis_signals"],
                "signal_count":     cached_operational["signal_count"],
                "urgency_level":    cached_operational["urgency_level"],
                "urgency_rank":     cached_operational["urgency_rank"],
                "urgency_label":    cached_operational["urgency_label"],
                "official_overlap": cached_operational["official_overlap"],
                "is_official_warning": False,
                "timestamp":        cached.get("timestamp"),
                "cape":             cached.get("cape"),
                "helicity":         cached.get("helicity"),
                "stp":              cached.get("stp") or cached.get("significant_tornado"),
                "srh_01km":         cached.get("srh_01km"),
                "scp":              cached.get("scp") or cached.get("supercell_composite"),
                "lapse_rate":       cached.get("lapse_rate"),
                "confidence_rating": cached.get("confidence_rating"),
                "nws_alert":        bool(cached.get("nws_alert")),
                "nws_warning_overlap": bool(cached.get("nws_warning_overlap") or cached.get("official_warning_overlap") or cached.get("nws_alert")),
                "spc_outlook_overlap": bool(cached.get("spc_outlook_overlap") or cached.get("spc_overlap") or cached.get("spc_risk")),
                "validated":        False,     # dedup-suppressed preds aren't validated
                "validation_outcome": None,
                "val_outcome":      None,
                "distance_error_km": None,
                "time_error_minutes": None,
                "ef_rating":        None,
                "radar_ref_path":   cached.get("radar_ref_path"),
                "radar_srv_path":   cached.get("radar_srv_path"),
                "has_radar_snapshot": bool(cached.get("radar_ref_path") or cached.get("radar_srv_path")),
                "has_rotation_snapshot": bool(cached.get("radar_rot_path")),
                "persistent_rotation": bool(cached.get("persistent_rotation")),
                "persistent_rotation_run": cached.get("persistent_rotation_run"),
                "measured_structure": _measured_structure(cached.get("lat"), cached.get("lon")),
                "vrot_kt":          cached.get("vrot_kt"),
                "vrot_quality":     cached.get("vrot_quality"),
                "vrot_site":        cached.get("vrot_site"),
                "vrot_range_km":    cached.get("vrot_range_km"),
                "vrot_elevation_deg": cached.get("vrot_elevation_deg"),
                "vrot_beam_height_m": cached.get("vrot_beam_height_m"),
                "vrot_gate_separation_km": cached.get("vrot_gate_separation_km"),
                "vrot_override":    bool(cached.get("vrot_override")),
                "radar_source":     cached.get("radar_source"),
                "radar_site":       cached.get("radar_site"),
                "radar_range_km":   cached.get("radar_range_km"),
                "radar_elevation_deg": cached.get("radar_elevation_deg"),
                "radar_beam_height_m": cached.get("radar_beam_height_m"),
                "radar_quality":    cached.get("radar_quality"),
                "radar_channels":   cached.get("radar_channels"),
                "couplet_in_lat":   cached.get("couplet_in_lat"),
                "couplet_in_lon":   cached.get("couplet_in_lon"),
                "couplet_out_lat":  cached.get("couplet_out_lat"),
                "couplet_out_lon":  cached.get("couplet_out_lon"),
                "valid_until_utc":  cached.get("valid_until_utc"),
                "is_expired":       cached_expired,
                "freshness":        cached_freshness,
                "is_stale":         cached_freshness["is_stale"],
                "stale_reasons":    cached_freshness["stale_reasons"],
                "_source":          "redis_fallback",
            })

        d = dict(p)
        d_freshness = _prediction_freshness(d)
        d_operational = _prediction_operational_basis(d)
        d_expired = _compute_is_expired(
            d.get("timestamp"),
            d.get("valid_until_utc"),
        )
        if _should_hide_expired_pending_detail(d, d_expired):
            return _expired_pending_response()
        # Format for the DetailScreen — includes all atmospheric ingredients
        return jsonify({
            "id":               d.get("id"),
            "location":         d.get("location"),
            "lat":              d.get("lat"),
            "lon":              d.get("lon"),
            "risk_level":       d.get("risk_level"),
            "formation_chance": d.get("formation_chance"),
            "probability":      d.get("probability"),
            "calm_probability": d_operational["calm_probability"],
            "calm_probability_percent": d_operational["calm_probability_percent"],
            "probability_label": d_operational["probability_label"],
            "basis":            d_operational["basis"],
            "basis_signals":    d_operational["basis_signals"],
            "signal_count":     d_operational["signal_count"],
            "urgency_level":    d_operational["urgency_level"],
            "urgency_rank":     d_operational["urgency_rank"],
            "urgency_label":    d_operational["urgency_label"],
            "official_overlap": d_operational["official_overlap"],
            "is_official_warning": False,
            "timestamp":        d.get("timestamp"),
            "cape":             d.get("cape"),
            "helicity":         d.get("helicity"),
            "stp":              d.get("stp"),
            "srh_01km":         d.get("srh_01km"),
            "scp":              d.get("scp"),
            "lapse_rate":       d.get("lapse_rate"),
            "confidence_rating": d.get("confidence_rating"),
            "nws_alert":        d.get("nws_alert"),
            # Overlap signals — required for _prediction_operational_basis() to
            # compute the same urgency rank as the sidebar (which reads from Redis).
            "nws_warning_overlap":  bool(d.get("nws_warning_overlap") or d.get("nws_alert")),
            "spc_outlook_overlap":  bool(d.get("spc_outlook_overlap")),
            "validated":        d.get("validated"),
            "validation_outcome": d.get("validation_outcome"),
            "val_outcome":      d.get("val_outcome"),
            "distance_error_km": d.get("distance_error_km"),
            "time_error_minutes": d.get("time_error_minutes"),
            "ef_rating":        d.get("ef_rating"),
            "radar_ref_path":   d.get("radar_ref_path"),
            "radar_srv_path":   d.get("radar_srv_path"),
            "has_radar_snapshot": bool(d.get("radar_ref_path") or d.get("radar_srv_path")),
            "has_rotation_snapshot": bool(d.get("radar_rot_path")),
            "persistent_rotation": bool(d.get("persistent_rotation")),
            "persistent_rotation_run": d.get("persistent_rotation_run"),
            "measured_structure": _measured_structure(d.get("lat"), d.get("lon")),
            # Vrot / couplet — drive the override banner + Leaflet ring overlay
            "vrot_kt":          d.get("vrot_kt"),
            "vrot_quality":     d.get("vrot_quality"),
            "vrot_site":        d.get("vrot_site"),
            "vrot_range_km":    d.get("vrot_range_km"),
            "vrot_override":    bool(d.get("vrot_override")),
            "radar_source":     d.get("radar_source"),
            "radar_site":       d.get("radar_site"),
            "radar_range_km":   d.get("radar_range_km"),
            "radar_elevation_deg": d.get("radar_elevation_deg"),
            "radar_beam_height_m": d.get("radar_beam_height_m"),
            "radar_quality":    d.get("radar_quality"),
            "radar_channels":   d.get("radar_channels"),
            "couplet_in_lat":   d.get("couplet_in_lat"),
            "couplet_in_lon":   d.get("couplet_in_lon"),
            "couplet_out_lat":  d.get("couplet_out_lat"),
            "couplet_out_lon":  d.get("couplet_out_lon"),
            "valid_until_utc":  d.get("valid_until_utc"),
            "is_expired":       d_expired,
            "freshness":        d_freshness,
            "is_stale":         d_freshness["is_stale"],
            "stale_reasons":    d_freshness["stale_reasons"],
        })
    except Exception as e:
        logger.error("preview detail error: %s", e, exc_info=True)
        return jsonify({"error": str(e)}), 500


# ── Scorecard + frequency framing ────────────────────────────────────────────

_scorecard_cache: dict = {}
_SCORECARD_TTL = 5 * 60   # 5 minutes


def _build_scorecard(days: int) -> dict:
    """Return hit/miss/false-alarm counts + derived rates for the last N days."""
    since = (datetime.now(timezone.utc) - timedelta(days=days)).strftime('%Y-%m-%d')
    try:
        with contextlib.closing(_get_db()) as conn:
            row = conn.execute("""
                SELECT
                    COUNT(*) AS total,
                    SUM(CASE WHEN validation_outcome='hit'         THEN 1 ELSE 0 END) AS hits,
                    SUM(CASE WHEN validation_outcome='false_alarm' THEN 1 ELSE 0 END) AS false_alarms,
                    SUM(CASE WHEN validated=1                      THEN 1 ELSE 0 END) AS validated
                FROM predictions
                WHERE is_ml_prediction=1
                  AND risk_level IN ('moderate','high','extreme')
                  AND date(timestamp) >= ?
            """, (since,)).fetchone()
            if not row:
                return {}
            total     = int(row['total']       or 0)
            hits      = int(row['hits']        or 0)
            fas       = int(row['false_alarms'] or 0)
            validated = int(row['validated']   or 0)
            # 2026-06-27 fix: FN = real missed SPC tornado events (same source as
            # /api/model/accuracy), NOT (validated - hits - fas) — that counted correct
            # no-event predictions (true negatives) as false negatives and crushed POD/CSI.
            # Caveat: `hits` is still prediction-row-level (not event-deduped), so POD
            # remains approximate until the event-level verification harness lands.
            try:
                _fn_row = conn.execute(
                    "SELECT COUNT(*) AS n FROM labeled_events WHERE source='spc_fn' AND event_date >= ? "
                    "AND COALESCE(maintenance_note,'') = ''",
                    (since,)).fetchone()
                fns = int(_fn_row['n'] or 0) if _fn_row else 0
            except Exception:
                fns = max(0, validated - hits - fas)
            pod = round(hits / (hits + fns),        3) if (hits + fns)        > 0 else None
            far = round(fas  / (hits + fas),        3) if (hits + fas)        > 0 else None
            csi = round(hits / (hits + fas + fns),  3) if (hits + fas + fns)  > 0 else None

            # Per-risk-level frequency frames: "X in 10 High risk → confirmed"
            risk_rows = conn.execute("""
                SELECT risk_level,
                       COUNT(*) AS n,
                       SUM(CASE WHEN validation_outcome='hit' THEN 1 ELSE 0 END) AS n_hits
                FROM predictions
                WHERE is_ml_prediction=1
                  AND validated=1
                  AND risk_level IN ('moderate','high','extreme')
                  AND date(timestamp) >= ?
                GROUP BY risk_level
            """, (since,)).fetchall()
            freq_frames = {}
            for rr in risk_rows:
                rl = (rr['risk_level'] or '').lower()
                n, n_h = int(rr['n'] or 0), int(rr['n_hits'] or 0)
                if n >= 5:
                    rate = n_h / n
                    x_in_10 = round(rate * 10)
                    freq_frames[rl] = {
                        'n': n, 'n_hits': n_h,
                        'rate': round(rate, 3),
                        'x_in_10': x_in_10,
                        'text': f"{x_in_10} in 10 {rl.title()} risk predictions → confirmed tornado",
                    }
        return {
            'days': days, 'total': total, 'validated': validated,
            'hits': hits, 'false_alarms': fas, 'misses': fns,
            'pod': pod, 'far': far, 'csi': csi,
            'freq_frames': freq_frames,
        }
    except Exception as e:
        logger.warning("scorecard build failed (days=%d): %s", days, e)
        return {}


def _get_scorecard() -> dict:
    """Cached scorecard for all standard windows."""
    global _scorecard_cache
    now = time.time()
    cached = _scorecard_cache.get('data')
    if cached and (now - _scorecard_cache.get('ts', 0)) < _SCORECARD_TTL:
        return cached
    result = {
        'periods': [_build_scorecard(d) for d in (7, 30, 90)],
        'generated_at': datetime.now(timezone.utc).isoformat(),
    }
    with _stats_lock:
        _scorecard_cache = {'data': result, 'ts': now}
    return result


@preview_bp.route("/api/preview/data/scorecard")
def api_scorecard():
    """
    Return hit/miss/false-alarm scorecard for the model across 7d / 30d / 90d windows.
    Also includes per-risk-level frequency framing text for the UI probability display.
    """
    return jsonify(_get_scorecard())


# LSR type codes we care about — tornado, funnel, wall cloud
_LSR_TORNADO_TYPES = {"T", "F", "W", "0"}  # Tornado, Funnel Cloud, Wall Cloud, Tornado Damage


@preview_bp.route("/api/preview/data/lsr")
def api_lsr():
    """
    Proxy IEM NWS Local Storm Reports (last 6 h, tornado-family events).
    Optional query params: lat, lon, radius_km (default 250) — filter by proximity.
    """
    from flask import request as freq
    try:
        hours = 6
        url = f"https://mesonet.agron.iastate.edu/geojson/lsr.php?hours={hours}"
        resp = requests.get(url, timeout=10)
        resp.raise_for_status()
        data = resp.json()

        try:
            filter_lat = float(freq.args.get("lat"))
            filter_lon = float(freq.args.get("lon"))
            radius_km  = float(freq.args.get("radius_km", 250))
        except (TypeError, ValueError):
            filter_lat = filter_lon = None
            radius_km  = 250

        type_labels = {"T": "Tornado", "F": "Funnel Cloud", "W": "Wall Cloud", "0": "Tornado Damage"}
        reports = []
        for feat in data.get("features", []):
            p = feat.get("properties", {})
            type_code = (p.get("type") or "").upper()
            if type_code not in _LSR_TORNADO_TYPES:
                continue
            coords = feat.get("geometry", {}).get("coordinates", [None, None])
            r_lat, r_lon = coords[1], coords[0]
            if filter_lat is not None and r_lat is not None and r_lon is not None:
                if _haversine_km(filter_lat, filter_lon, r_lat, r_lon) > radius_km:
                    continue
            reports.append({
                "id":      p.get("id") or f"{p.get('valid','')}-{p.get('city','')}",
                "type":    type_labels.get(type_code, type_code),
                "mag":     p.get("magnitude") or "",
                "city":    p.get("city") or "",
                "county":  p.get("county") or "",
                "state":   p.get("state") or "",
                "lat":     r_lat,
                "lon":     r_lon,
                "time":    p.get("valid") or "",
                "remark":  (p.get("remark") or "")[:200],
                "source":  p.get("source") or "NWS",
            })

        return jsonify({"reports": reports, "count": len(reports), "hours": hours})
    except Exception as e:
        logger.error("preview lsr error: %s", e, exc_info=True)
        return jsonify({"error": str(e), "reports": []}), 500


@preview_bp.route("/api/preview/data/shelters")
def api_shelters():
    """
    Proxy FEMA National Shelter System open shelters.
    Public ArcGIS REST endpoint — no key required.
    Accepts ?lat=&lon= to sort by distance; returns top 10.
    """
    from flask import request as freq
    try:
        lat = freq.args.get("lat", type=float)
        lon = freq.args.get("lon", type=float)

        url = (
            "https://gis.fema.gov/arcgis/rest/services/NSS/OpenShelters/FeatureServer/0/query"
            "?where=1%3D1&outFields=SHELTER_NAME,ADDRESS,CITY,STATE,ZIP,LATITUDE,LONGITUDE,"
            "SHELTER_STATUS,CAPACITY,CURRENT_OCCUPANCY,SHELTER_TYPE"
            "&resultRecordCount=200&f=json"
        )
        resp = requests.get(url, timeout=12)
        resp.raise_for_status()
        data = resp.json()

        shelters = []
        for feat in data.get("features", []):
            a = feat.get("attributes", {})
            slat = a.get("LATITUDE")
            slon = a.get("LONGITUDE")
            dist_km = None
            if lat is not None and lon is not None and slat and slon:
                dist_km = round(_haversine_km(lat, lon, float(slat), float(slon)), 1)
            shelters.append({
                "name":        a.get("SHELTER_NAME") or "",
                "address":     a.get("ADDRESS") or "",
                "city":        a.get("CITY") or "",
                "state":       a.get("STATE") or "",
                "zip":         a.get("ZIP") or "",
                "lat":         slat,
                "lon":         slon,
                "status":      a.get("SHELTER_STATUS") or "Open",
                "capacity":    a.get("CAPACITY"),
                "occupancy":   a.get("CURRENT_OCCUPANCY"),
                "type":        a.get("SHELTER_TYPE") or "",
                "dist_km":     dist_km,
            })

        if lat is not None and lon is not None:
            shelters.sort(key=lambda s: s["dist_km"] if s["dist_km"] is not None else 9999)

        return jsonify({"shelters": shelters[:10], "count": len(shelters[:10])})
    except Exception as e:
        logger.error("preview shelters error: %s", e, exc_info=True)
        return jsonify({"error": str(e), "shelters": []}), 500
