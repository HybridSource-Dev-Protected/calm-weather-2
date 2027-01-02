import os
# Limit TensorFlow to CPU only and cap thread pools before any TF import
os.environ.setdefault('CUDA_VISIBLE_DEVICES', '')       # no GPU init
os.environ.setdefault('TF_CPP_MIN_LOG_LEVEL', '3')      # suppress TF noise
os.environ.setdefault('TF_NUM_INTEROP_THREADS', '2')
os.environ.setdefault('TF_NUM_INTRAOP_THREADS', '2')

from flask import Flask, render_template, jsonify, request, Response, make_response
from models.weather_predictor import WeatherPredictor
from models.tornado_ai import TornadoAI
from utils.radar_processor import RadarProcessor
from utils.geometry import geometry_centroid, point_in_polygon
from utils import tier_history
from utils.far_rules import night_conditional_demotion, DEMOTION_NOTE
from utils import maintenance
import threading
import queue
from dotenv import load_dotenv
from datetime import datetime, timedelta, timezone
import requests
import time
import numpy as np
import json
import math
import random
import re
import uuid
import sqlite3
import shutil
import glob
import logging
import io
import base64
from PIL import Image
from werkzeug.middleware.proxy_fix import ProxyFix
import inspect
import hashlib
from collections import OrderedDict
from concurrent.futures import ThreadPoolExecutor, as_completed

# Pre-import MetPy and Cartopy at module load time so all sub-modules are
# fully cached in sys.modules before any ThreadPoolExecutor starts.  Without
# this, concurrent lazy imports inside builder threads deadlock on Python's
# per-module import lock (_ModuleLock).
try:
    import metpy.io          # noqa: F401 — loads gini, nexrad_level3, etc.
    import metpy.io.gini     # noqa: F401
    import metpy.plots       # noqa: F401
    import metpy.calc        # noqa: F401
    import metpy.units       # noqa: F401
    import cartopy.crs       # noqa: F401
    import matplotlib        # noqa: F401
    matplotlib.use('Agg')    # force non-interactive backend once at startup
    import matplotlib.pyplot as plt  # noqa: F401
except Exception:
    pass

# Load environment variables
load_dotenv()

# Set up logging with size-based rotation so tornado_predictions.log never
# grows unbounded. 10 MB × 5 files = 50 MB ceiling on disk.
# delay=True: defer file creation until the first log record is emitted.
# This avoids a FileNotFoundError in uvicorn's spawn subprocesses, which
# import app.py before the bind-mount filesystem is fully accessible.
from logging.handlers import RotatingFileHandler as _RotatingFileHandler
_rot_handler = _RotatingFileHandler(
    "tornado_predictions.log",
    maxBytes=10 * 1024 * 1024,
    backupCount=5,
    encoding="utf-8",
    delay=True,
)
logging.basicConfig(
    level=logging.INFO,
    format='%(asctime)s - %(name)s - %(levelname)s - %(message)s',
    handlers=[
        _rot_handler,
        logging.StreamHandler()
    ]
)
logger = logging.getLogger(__name__)

# Suppress noisy uvicorn access log entries for high-frequency endpoints
# (radar tile proxies, health checks) so scan/prediction logs stay readable.
class _QuietRoutes(logging.Filter):
    _SKIP = ('/api/rainviewer/', '/api/iem/', '/health', '/static/', '/favicon')
    def filter(self, record):
        msg = record.getMessage()
        return not any(s in msg for s in self._SKIP)

logging.getLogger('uvicorn.access').addFilter(_QuietRoutes())

# Initialize components (after app setup below)

# Database setup for prediction logging (allow override for Docker/data volume)
DB_PATH = os.getenv("DB_PATH", "tornado_predictions.db")

# Maximum age, in minutes, for a CALM ML prediction to count as a valid
# lead-time match against an NWS tornado warning.
NWS_LEAD_TIME_MAX_MINUTES = int(os.getenv("NWS_LEAD_TIME_MAX_MINUTES", "240"))

# Directory for radar snapshots saved at prediction time (Reflectivity + SRV).
# Organized as radar_snapshots/YYYY-MM-DD/<pred_id>_{ref,srv}.png
RADAR_SNAPSHOT_DIR = os.getenv("RADAR_SNAPSHOT_DIR", "radar_snapshots")
os.makedirs(RADAR_SNAPSHOT_DIR, exist_ok=True)

# Cache locks and limits (thread safety + bounded growth)
_open_meteo_lock = threading.Lock()
_open_meteo_pl_lock = threading.Lock()
_nexrad_stations_lock = threading.Lock()
_predictions_lock = threading.Lock()
_scan_in_progress = threading.Event()   # set while a scan is running; cleared when done
_scan_started_at: float = 0.0           # epoch time when current scan began
MAX_SCAN_AGE_S = 300                    # force-clear stuck scan after 5 minutes
_warmer_context = threading.local()     # thread-local: only True inside _run_prediction_scan

# Short-lived shadow cache of recently-retired ML predictions (last 30 min).
# Keyed by prediction id; entries pruned at the start of each scan.
# Allows a fresh prediction for the same storm area to inherit first_seen_utc
# even if the previous prediction was retired in the last carry cycle.
_retired_cache: dict = {}          # id → {'prediction': dict, 'retired_at': float}
_RETIRED_TTL_S = 1800              # 30 minutes
_alerts_lock = threading.Lock()

# --- Server-Sent Events (SSE) support ---
_sse_clients: list = []          # list of queue.Queue, one per connected SSE client
_sse_lock = threading.Lock()

def _broadcast_sse(event_type: str, data: dict):
    """Broadcast a Server-Sent Event to all connected SSE clients."""
    msg = f"event: {event_type}\ndata: {json.dumps(data)}\n\n"
    with _sse_lock:
        dead = []
        for q in _sse_clients:
            try:
                q.put_nowait(msg)
            except queue.Full:
                dead.append(q)
        for q in dead:
            _sse_clients.remove(q)

_image_cache_lock = threading.Lock()
_hrrr_lock = threading.Lock()
_hrrr_profile_cache = {}
_hrrr_profile_lock = threading.Lock()
_HRRR_PROFILE_CACHE_TTL = 55 * 60  # 55 min — matches hourly HRRR cycle

OPEN_METEO_CACHE_MAX_ENTRIES = 512
OPEN_METEO_PL_CACHE_MAX_ENTRIES = 512
IMAGE_CACHE_MAX_ENTRIES = 256

SOUNDING_CACHE_TTL = 30 * 60  # 30 minutes
HODOGRAPH_CACHE_TTL = 30 * 60  # 30 minutes
INDICES_CACHE_TTL = 30 * 60  # 30 minutes
NEXRAD_CACHE_TTL = 5 * 60  # 5 minutes
# Entries here are ~25-30 MB each (raw super-res sweep + two float64 coord
# grids), so this cap is deliberately small — 24 entries is ~700 MB worst case.
REFLECTIVITY_CACHE_MAX_ENTRIES = int(os.getenv('CALM_REFLECTIVITY_CACHE_MAX', '24'))

_image_cache = OrderedDict()  # key -> {'data': bytes, 'timestamp': float}

def _prune_cache(cache_dict, max_entries, ttl_seconds, ts_key='timestamp'):
    """Remove expired and oldest entries from a {key: {<ts_key>}} cache.

    ts_key exists because not every cache in this file names the field the same
    ('ts' vs 'timestamp'); passing the wrong one silently prunes nothing.
    """
    now = time.time()
    expired_keys = [k for k, v in cache_dict.items() if (now - v.get(ts_key, now)) > ttl_seconds]
    for k in expired_keys:
        cache_dict.pop(k, None)
    if len(cache_dict) > max_entries:
        # Remove oldest entries by timestamp
        sorted_items = sorted(cache_dict.items(), key=lambda kv: kv[1].get(ts_key, 0))
        for k, _ in sorted_items[:len(cache_dict) - max_entries]:
            cache_dict.pop(k, None)

# Redis client (optional, for cross-worker caching)
_redis_client = None

def get_redis_client():
    """Return a Redis client if REDIS_URL is configured."""
    global _redis_client
    redis_url = os.getenv("REDIS_URL")
    if not redis_url:
        return None
    if _redis_client is None:
        try:
            import redis
            _redis_client = redis.Redis.from_url(redis_url, decode_responses=True)
        except Exception as e:
            logger.warning(f"Redis disabled: {e}")
            _redis_client = None
    return _redis_client

# Binary Redis client for PNG image caching (separate from string client — decode_responses=False)
_redis_binary_client = None

def get_redis_binary_client():
    """Return a Redis client configured for binary data (PNG bytes)."""
    global _redis_binary_client
    redis_url = os.getenv("REDIS_URL")
    if not redis_url:
        return None
    if _redis_binary_client is None:
        try:
            import redis
            _redis_binary_client = redis.Redis.from_url(redis_url, decode_responses=False)
        except Exception as e:
            logger.warning(f"Redis binary client disabled: {e}")
            _redis_binary_client = None
    return _redis_binary_client

def _redis_image_get(cache_key):
    """Fetch a cached PNG from Redis; returns bytes or None."""
    try:
        rc = get_redis_binary_client()
        if rc:
            return rc.get(f"calm:img:{cache_key}")
    except Exception:
        pass
    return None

def _redis_image_set(cache_key, data, ttl):
    """Store PNG bytes in Redis with TTL seconds. Errors are suppressed."""
    try:
        rc = get_redis_binary_client()
        if rc:
            rc.set(f"calm:img:{cache_key}", data, ex=ttl)
    except Exception:
        pass


def _redis_imgmeta_get(cache_key):
    """Fetch the metadata that accompanies a cached image (dict) or None.

    Kept beside the PNG under its own key so a cache HIT still knows which
    radar product it is serving — otherwise the UI would have to guess, which
    is how base velocity ended up labelled "Storm-Relative Velocity".
    """
    try:
        rc = get_redis_binary_client()
        if rc:
            raw = rc.get(f"calm:imgmeta:{cache_key}")
            if raw:
                return json.loads(raw.decode('utf-8'))
    except Exception:
        pass
    return None


def _redis_imgmeta_set(cache_key, meta, ttl):
    """Store image metadata JSON in Redis with TTL seconds. Errors suppressed."""
    try:
        rc = get_redis_binary_client()
        if rc:
            rc.set(f"calm:imgmeta:{cache_key}", json.dumps(meta).encode('utf-8'), ex=ttl)
    except Exception:
        pass

_db_initialized = False

def initialize_db():
    """Initialize the database for tornado prediction logging and validation.
    Runs schema migrations only once per process — subsequent calls are no-ops."""
    global _db_initialized
    if _db_initialized:
        return
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()

        # Performance pragmas — set once on the DB file itself.
        # WAL + NORMAL sync + mmap_size + cache_size together let readers
        # (API handlers) and the writer (scan loop) proceed concurrently
        # instead of serializing behind a rollback journal, which was
        # causing sporadic "database is locked" errors under load.
        # WAL mode persists across connections once set.
        try:
            cursor.execute("PRAGMA journal_mode=WAL")
            cursor.execute("PRAGMA synchronous=NORMAL")
            cursor.execute("PRAGMA temp_store=MEMORY")
            cursor.execute("PRAGMA mmap_size=134217728")   # 128 MB
            cursor.execute("PRAGMA cache_size=-20000")     # ~20 MB page cache
        except Exception as _pe:
            logger.warning("SQLite pragma setup failed (non-fatal): %s", _pe)

        # --- predictions table ---
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS predictions (
            id TEXT PRIMARY KEY,
            timestamp TEXT,
            prediction_time TEXT,
            lat REAL,
            lon REAL,
            location TEXT,
            risk_level TEXT,
            formation_chance INTEGER,
            probability REAL,
            cape INTEGER,
            helicity INTEGER,
            shear TEXT,
            stp REAL,
            srh_01km REAL,
            scp REAL,
            lapse_rate REAL,
            confidence_rating TEXT,
            tds_detected BOOLEAN DEFAULT FALSE,
            is_ml_prediction BOOLEAN,
            nws_alert BOOLEAN,
            validated BOOLEAN DEFAULT FALSE,
            validation_outcome TEXT DEFAULT 'pending',
            radar_ref_path TEXT,
            radar_srv_path TEXT
        )
        ''')

        # Column migrations (add anything the old schema was missing)
        cursor.execute("PRAGMA table_info(predictions)")
        pred_cols = {row[1] for row in cursor.fetchall()}
        if 'is_ai_prediction' in pred_cols and 'is_ml_prediction' not in pred_cols:
            try:
                cursor.execute("ALTER TABLE predictions RENAME COLUMN is_ai_prediction TO is_ml_prediction")
            except Exception:
                pass
        for col, ddl in [
            ('probability',        'ALTER TABLE predictions ADD COLUMN probability REAL'),
            ('stp',                'ALTER TABLE predictions ADD COLUMN stp REAL'),
            ('srh_01km',           'ALTER TABLE predictions ADD COLUMN srh_01km REAL'),
            ('scp',                'ALTER TABLE predictions ADD COLUMN scp REAL'),
            ('lapse_rate',         'ALTER TABLE predictions ADD COLUMN lapse_rate REAL'),
            ('confidence_rating',  'ALTER TABLE predictions ADD COLUMN confidence_rating TEXT'),
            ('tds_detected',       'ALTER TABLE predictions ADD COLUMN tds_detected BOOLEAN DEFAULT FALSE'),
            ('vrot_kt',            'ALTER TABLE predictions ADD COLUMN vrot_kt REAL'),
            ('vrot_quality',       'ALTER TABLE predictions ADD COLUMN vrot_quality TEXT'),
            ('vrot_site',          'ALTER TABLE predictions ADD COLUMN vrot_site TEXT'),
            ('vrot_override',      'ALTER TABLE predictions ADD COLUMN vrot_override BOOLEAN DEFAULT FALSE'),
            ('vrot_range_km',      'ALTER TABLE predictions ADD COLUMN vrot_range_km REAL'),
            ('couplet_in_lat',     'ALTER TABLE predictions ADD COLUMN couplet_in_lat REAL'),
            ('couplet_in_lon',     'ALTER TABLE predictions ADD COLUMN couplet_in_lon REAL'),
            ('couplet_out_lat',    'ALTER TABLE predictions ADD COLUMN couplet_out_lat REAL'),
            ('couplet_out_lon',    'ALTER TABLE predictions ADD COLUMN couplet_out_lon REAL'),
            ('validation_outcome', 'ALTER TABLE predictions ADD COLUMN validation_outcome TEXT DEFAULT \'pending\''),
            ('radar_ref_path',     'ALTER TABLE predictions ADD COLUMN radar_ref_path TEXT'),
            ('radar_rot_path',     'ALTER TABLE predictions ADD COLUMN radar_rot_path TEXT'),
            ('radar_srv_path',     'ALTER TABLE predictions ADD COLUMN radar_srv_path TEXT'),
            ('cluster_members',    'ALTER TABLE predictions ADD COLUMN cluster_members TEXT'),
            ('radar_source',       'ALTER TABLE predictions ADD COLUMN radar_source TEXT'),
            ('radar_site',         'ALTER TABLE predictions ADD COLUMN radar_site TEXT'),
            ('radar_range_km',     'ALTER TABLE predictions ADD COLUMN radar_range_km REAL'),
            ('radar_elevation_deg','ALTER TABLE predictions ADD COLUMN radar_elevation_deg REAL'),
            ('radar_beam_height_m','ALTER TABLE predictions ADD COLUMN radar_beam_height_m REAL'),
            ('radar_quality',      'ALTER TABLE predictions ADD COLUMN radar_quality TEXT'),
            ('radar_channels',     'ALTER TABLE predictions ADD COLUMN radar_channels TEXT'),
            # S0-4: TorNet-available flag. 1=TorNet radar branch used,
            # 0=HRRR-only fallback. NULL on rows inserted before this migration.
            # Plumbed through log_prediction() via prediction.get('tornet_available').
            ('tornet_available',   'ALTER TABLE predictions ADD COLUMN tornet_available INTEGER'),
            # Overlap signals stored so api_prediction_detail() computes the same
            # urgency as api_predictions() which reads them from the Redis payload.
            ('nws_warning_overlap', 'ALTER TABLE predictions ADD COLUMN nws_warning_overlap BOOLEAN DEFAULT FALSE'),
            ('spc_outlook_overlap', 'ALTER TABLE predictions ADD COLUMN spc_outlook_overlap BOOLEAN DEFAULT FALSE'),
            # Tiered risk window — stored so the DB fallback path uses the same
            # expiry as the Redis path.  Without this column, DB-path predictions
            # always fell back to the 45-min query window regardless of Vrot/TDS.
            ('valid_until_utc',    'ALTER TABLE predictions ADD COLUMN valid_until_utc TEXT'),
            ('tds_zdr_median',     'ALTER TABLE predictions ADD COLUMN tds_zdr_median REAL'),
            ('tds_hail_contamination', 'ALTER TABLE predictions ADD COLUMN tds_hail_contamination BOOLEAN DEFAULT FALSE'),
            # MC-dropout uncertainty band (Part A.2, 2026-06-27): persisted so we can later
            # measure empirical interval coverage — are the bands actually trustworthy?
            ('vrot_corroborated',  'ALTER TABLE predictions ADD COLUMN vrot_corroborated BOOLEAN'),
            ('persistent_rotation', 'ALTER TABLE predictions ADD COLUMN persistent_rotation BOOLEAN DEFAULT FALSE'),
            ('persistent_rotation_run', 'ALTER TABLE predictions ADD COLUMN persistent_rotation_run INTEGER'),
            ('mc_mean', 'ALTER TABLE predictions ADD COLUMN mc_mean REAL'),
            ('mc_std',  'ALTER TABLE predictions ADD COLUMN mc_std REAL'),
            ('mc_p10',  'ALTER TABLE predictions ADD COLUMN mc_p10 REAL'),
            ('mc_p90',  'ALTER TABLE predictions ADD COLUMN mc_p90 REAL'),
            # ProbSevere persistence (2026-08-08): nearest NOAA ProbSevere object at
            # prediction time, 48 km search. ProbTor was the only storm-scale signal
            # that separated hits from false alarms in the FAR deep-dive (hit median
            # 11 vs FA median 1) but only ~35% of rows had coverage via the research
            # observation log — these first-class columns make the ~3-week gate
            # decision measurable. Probabilities in percent, as published.
            ('probtor',        'ALTER TABLE predictions ADD COLUMN probtor REAL'),
            ('probsevere',     'ALTER TABLE predictions ADD COLUMN probsevere REAL'),
            ('ps_distance_km', 'ALTER TABLE predictions ADD COLUMN ps_distance_km REAL'),
            ('ps_object_id',   'ALTER TABLE predictions ADD COLUMN ps_object_id TEXT'),
            # Night conditional demotion audit (Gate 6): original tier when the rule
            # demoted this row, NULL otherwise. verify_skill.py can reconstruct the
            # counterfactual (what FAR/POD would have been without the rule) from it.
            ('pre_demotion_risk', 'ALTER TABLE predictions ADD COLUMN pre_demotion_risk TEXT'),
            # CAPE provenance (2026-08-10): parcel flavor of the stored `cape` value
            # (MUCAPE / MLCAPE / SBCAPE, NULL = unknown model CAPE). The column
            # existed only in logs before; retrain data mixed flavors silently.
            # mucin = most-unstable CIN (J/kg, negative), persisted for research
            # only — evaluated and rejected as a live gate 2026-08-08.
            ('cape_type', 'ALTER TABLE predictions ADD COLUMN cape_type TEXT'),
            ('mucin',     'ALTER TABLE predictions ADD COLUMN mucin REAL'),
        ]:
            if col not in pred_cols:
                try:
                    cursor.execute(ddl)
                except Exception:
                    pass
        conn.commit()

        # --- validation_results table ---
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS validation_results (
            prediction_id TEXT,
            validated_at TEXT,
            was_correct BOOLEAN,
            outcome TEXT DEFAULT 'no_event',
            actual_event_id TEXT,
            distance_error_km REAL,
            time_error_minutes INTEGER,
            ef_rating TEXT,
            notes TEXT,
            FOREIGN KEY (prediction_id) REFERENCES predictions (id)
        )
        ''')
        cursor.execute("PRAGMA table_info(validation_results)")
        vr_cols = {row[1] for row in cursor.fetchall()}
        for col, ddl in [
            ('outcome',    "ALTER TABLE validation_results ADD COLUMN outcome TEXT DEFAULT 'no_event'"),
            ('ef_rating',  'ALTER TABLE validation_results ADD COLUMN ef_rating TEXT'),
        ]:
            if col not in vr_cols:
                try:
                    cursor.execute(ddl)
                except Exception:
                    pass

        # --- couplet_observations: per-storm rotation time series (2026-06-28) ---
        # Every couplet computed during a scan is logged here regardless of whether a
        # prediction fires, so a continuous per-storm rotation history accumulates for
        # temporal-tracking analysis (persistence / intensification). Additive + isolated:
        # nothing in the live prediction path reads this yet — it's data collection only.
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS couplet_observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            observed_utc TEXT,
            lat REAL,
            lon REAL,
            vrot_kt REAL,
            vrot_ms REAL,
            range_km REAL,
            quality TEXT,
            site TEXT,
            product TEXT,
            area_name TEXT
        )
        ''')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_couplet_obs_time ON couplet_observations(observed_utc)')
        # 2026-08-04 cadence fix. The table above was intended as a rotation time
        # series but only ever received rows when compute_vrot FOUND a couplet, so
        # after five weeks it held 217 rows with no repeated looks at the same
        # storm — persistence is unmeasurable from detections alone, because
        # "rotation was absent on this scan" is exactly half the signal. Two
        # additions make a real series possible:
        #   detected  – 0 rows are now written for misses, so a storm's rotation
        #               can be seen appearing, persisting and decaying.
        #   scan_id   – groups every observation from one scan cycle, so
        #               consecutive cycles can be chained offline into tracks.
        # area_name is NOT a usable key: it is "MRMS Cell 9 (52 dBZ)", where both
        # the index and the dBZ change between scans, so the same storm arrives
        # under a different name every cycle.
        cursor.execute("PRAGMA table_info(couplet_observations)")
        _co_cols = {row[1] for row in cursor.fetchall()}
        for _col, _ddl in [
            ('detected',      'ALTER TABLE couplet_observations ADD COLUMN detected INTEGER DEFAULT 1'),
            ('scan_id',       'ALTER TABLE couplet_observations ADD COLUMN scan_id TEXT'),
            ('anchor_source', 'ALTER TABLE couplet_observations ADD COLUMN anchor_source TEXT'),
        ]:
            if _col not in _co_cols:
                try:
                    cursor.execute(_ddl)
                except Exception:
                    pass
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_couplet_obs_scan ON couplet_observations(scan_id)')

        # --- azshear_observations: MRMS merged rotation products per storm (2026-07-16) ---
        # MergedAzShear 0-2km AGL + RotationTrack30/60min sampled at the same anchor point
        # as the couplet, co-logged with the snapshot Vrot so the late-July backtest can
        # compare both rotation measurements against verified outcomes. Additive + isolated:
        # nothing in the live prediction path reads this — data collection only.
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS azshear_observations (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            observed_utc TEXT,
            lat REAL,
            lon REAL,
            azshear_02km REAL,
            rt30_max REAL,
            rt60_max REAL,
            radius_km REAL,
            grid_valid_utc TEXT,
            vrot_kt REAL,
            area_name TEXT
        )
        ''')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_azshear_obs_time ON azshear_observations(observed_utc)')
        # Tier-A columns (2026-07-23): mid-level rotation, storm-mode
        # discriminators, radar-quality weight, and NOAA ProbSevere/ProbTor
        # (benchmark + candidate feature + tracked object id). Additive only.
        _az_cols = {r[1] for r in cursor.execute('PRAGMA table_info(azshear_observations)').fetchall()}
        for _col, _ddl in [
            ('azshear_36km',   'ALTER TABLE azshear_observations ADD COLUMN azshear_36km REAL'),
            ('mesh_mm',        'ALTER TABLE azshear_observations ADD COLUMN mesh_mm REAL'),
            ('echotop50_km',   'ALTER TABLE azshear_observations ADD COLUMN echotop50_km REAL'),
            ('vil_density',    'ALTER TABLE azshear_observations ADD COLUMN vil_density REAL'),
            ('rqi',            'ALTER TABLE azshear_observations ADD COLUMN rqi REAL'),
            ('probtor',        'ALTER TABLE azshear_observations ADD COLUMN probtor REAL'),
            ('probsevere',     'ALTER TABLE azshear_observations ADD COLUMN probsevere REAL'),
            ('probhail',       'ALTER TABLE azshear_observations ADD COLUMN probhail REAL'),
            ('probwind',       'ALTER TABLE azshear_observations ADD COLUMN probwind REAL'),
            ('ps_object_id',   'ALTER TABLE azshear_observations ADD COLUMN ps_object_id TEXT'),
            ('ps_distance_km', 'ALTER TABLE azshear_observations ADD COLUMN ps_distance_km REAL'),
        ]:
            if _col not in _az_cols:
                try:
                    cursor.execute(_ddl)
                except Exception:
                    pass

        # --- spc_reports: ground truth tornado events from SPC ---
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS spc_reports (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            report_date TEXT NOT NULL,
            report_time TEXT,
            lat REAL NOT NULL,
            lon REAL NOT NULL,
            state TEXT,
            county TEXT,
            ef_rating TEXT,
            path_length_mi REAL DEFAULT 0,
            path_width_yd REAL DEFAULT 0,
            fatalities INTEGER DEFAULT 0,
            injuries INTEGER DEFAULT 0,
            comments TEXT,
            matched_prediction_id TEXT,
            fetched_at TEXT DEFAULT CURRENT_TIMESTAMP,
            UNIQUE(report_date, lat, lon, report_time)
        )
        ''')

        # --- labeled_events: verified events + features for retraining ---
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS labeled_events (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            source TEXT,
            event_date TEXT,
            lat REAL,
            lon REAL,
            tornado INTEGER NOT NULL,
            ef_rating TEXT,
            cape REAL DEFAULT 0,
            helicity REAL DEFAULT 0,
            wind_shear REAL DEFAULT 0,
            stp REAL DEFAULT 0,
            scp REAL DEFAULT 0,
            srh_01km REAL DEFAULT 0,
            lapse_rate REAL DEFAULT 6.5,
            precip_water REAL DEFAULT 0,
            pressure REAL DEFAULT 1013,
            temp REAL DEFAULT 20,
            dewpoint REAL DEFAULT 10,
            humidity REAL DEFAULT 60,
            storm_motion REAL DEFAULT 25,
            probability_predicted REAL,
            confidence_rating TEXT,
            prediction_id TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        ''')

        # --- maintenance_windows: stretches when CALM was down (see utils/maintenance.py).
        # Ground truth inside a window is labelled "Under maintenance", not "missed".
        maintenance.ensure_schema(cursor)
        tier_history.ensure_schema(cursor)

        # --- calibration_samples: full-distribution probability log for temperature scaling ---
        # Stores raw model outputs BELOW the 0.45 prediction floor (which are normally dropped).
        # These are never shown on the map or sent as push notifications — they are only used
        # to build an untruncated probability distribution for fitting the temperature scaler.
        # After 30+ days, call POST /api/admin/fit-temperature-scaler to produce a valid T.
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS calibration_samples (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            scanned_at TEXT NOT NULL,
            lat REAL NOT NULL,
            lon REAL NOT NULL,
            raw_probability REAL NOT NULL,
            outcome TEXT,
            outcome_set_at TEXT
        )
        ''')
        # Add index for validation pass and cleanup queries
        try:
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_cal_scanned ON calibration_samples (scanned_at)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_cal_latlon ON calibration_samples (lat, lon)')
            cursor.execute('CREATE INDEX IF NOT EXISTS idx_cal_outcome ON calibration_samples (outcome)')
        except Exception:
            pass
        # Prune samples older than 90 days to keep the table bounded
        try:
            cursor.execute(
                "DELETE FROM calibration_samples WHERE scanned_at < ?",
                ((datetime.now(timezone.utc) - timedelta(days=90)).isoformat(),)
            )
        except Exception:
            pass

        # --- user_validation_feedback ---
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS user_validation_feedback (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            lat REAL,
            lon REAL,
            reported_at TEXT,
            outcome TEXT,
            notes TEXT,
            created_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        ''')

        # --- nws_tornado_warnings: historical NWS tornado warnings for validation ---
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS nws_tornado_warnings (
            id TEXT PRIMARY KEY,
            event TEXT NOT NULL,
            sent TEXT,
            effective TEXT,
            expires TEXT,
            area_desc TEXT,
            state TEXT,
            lat REAL,
            lon REAL,
            polygon TEXT,
            warning_date TEXT,
            fetched_at TEXT DEFAULT CURRENT_TIMESTAMP,
            matched_prediction_id TEXT,
            locked_lead_minutes INTEGER
        )
        ''')
        # Add locked match columns to existing DBs that pre-date this schema change
        for col, ddl in [
            ('matched_prediction_id', 'ALTER TABLE nws_tornado_warnings ADD COLUMN matched_prediction_id TEXT'),
            ('locked_lead_minutes',   'ALTER TABLE nws_tornado_warnings ADD COLUMN locked_lead_minutes INTEGER'),
            ('maintenance_note',      'ALTER TABLE nws_tornado_warnings ADD COLUMN maintenance_note TEXT'),
        ]:
            try:
                cursor.execute(f"SELECT {col} FROM nws_tornado_warnings LIMIT 1")
            except Exception:
                try:
                    cursor.execute(ddl)
                except Exception:
                    pass

        # --- historical_tornadoes: bulk SPC archive data (last 5 years) ---
        cursor.execute('''
        CREATE TABLE IF NOT EXISTS historical_tornadoes (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            spc_key TEXT UNIQUE,
            year INTEGER NOT NULL,
            month INTEGER,
            day INTEGER,
            event_date TEXT,
            event_time TEXT,
            state TEXT,
            ef_rating TEXT,
            fatalities INTEGER DEFAULT 0,
            injuries INTEGER DEFAULT 0,
            path_length_mi REAL DEFAULT 0,
            path_width_yd REAL DEFAULT 0,
            start_lat REAL,
            start_lon REAL,
            end_lat REAL,
            end_lon REAL,
            loss_millions REAL DEFAULT 0,
            fetched_at TEXT DEFAULT CURRENT_TIMESTAMP
        )
        ''')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_hist_year ON historical_tornadoes(year)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_hist_state ON historical_tornadoes(state)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_hist_latlon ON historical_tornadoes(start_lat, start_lon)')

        # --- Hot-path indexes (2026-08-04) ---
        # Every time-window query on predictions was a FULL SCAN of the table:
        # idx_pred_spatial leads with (is_ml_prediction, lat, lon), so it cannot
        # serve a filter on timestamp alone. Measured on the live 42k-row DB, the
        # predictions endpoint took ~450 ms and the projected-path history query
        # ~1180 ms, making /api/preview/data/predictions a ~1.3 s request on every
        # client poll. nws_tornado_warnings had only its PK autoindex, so the
        # Stats joins scanned it too.
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_pred_timestamp ON predictions(timestamp DESC)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_pred_ml_timestamp ON predictions(is_ml_prediction, timestamp DESC)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_nws_sent ON nws_tornado_warnings(sent DESC)')
        cursor.execute('CREATE INDEX IF NOT EXISTS idx_nws_matched ON nws_tornado_warnings(matched_prediction_id)')

        # --- fp_cohort table (S0-4): tagged false-positive cohort for Sprint 4 retraining. ---
        # Populated nightly by POST /api/internal/fp-cohort-refresh via utils.fp_cohort.
        # Full schema in docs/FP-COHORT-SCHEMA.md.
        try:
            from utils.fp_cohort import ensure_fp_cohort_table
            ensure_fp_cohort_table(conn)
        except Exception as _fp_err:
            logger.warning("fp_cohort table init failed (non-fatal): %s", _fp_err)

        conn.commit()
        _db_initialized = True
        logger.info("Database initialized successfully")
        return True
    except Exception as e:
        logger.error(f"Error initializing database: {e}")
        return False
    finally:
        if conn:
            conn.close()

def _save_radar_snapshot(lat, lon, pred_id, couplet=None,
                         srv_bytes_preloaded=None, srv_site_preloaded=None,
                         persistent_run=None):
    """Save Reflectivity, SRV, and MRMS rotation-track PNGs for this prediction.

    Returns (ref_path, srv_path, rot_path) — any may be None if the image
    could not be generated (rot_path is also None when there is simply no
    meaningful rotation near the storm — the UI hides that panel).
    Uses the existing in-memory cache so it won't
    trigger redundant NEXRAD downloads if the scan already fetched them.

    When `couplet` is provided (dict with in_lat/in_lon/out_lat/out_lon/vrot_kt/site),
    overlay a red circle + caption at the gate-to-gate couplet location so the
    saved image visually identifies the detected rotation.

    `srv_bytes_preloaded` / `srv_site_preloaded`: when supplied (from the compute_vrot
    return value), the SRV image is rendered from those bytes rather than making a
    second independent NEXRAD fetch — guaranteeing the annotation and the data match.
    """
    date_str = datetime.now(timezone.utc).strftime("%Y-%m-%d")
    day_dir = os.path.join(RADAR_SNAPSHOT_DIR, date_str)
    os.makedirs(day_dir, exist_ok=True)

    ref_path = srv_path = rot_path = None
    try:
        ref_bytes = _build_nexrad_l3_png(lat, lon, couplet=couplet)
        if ref_bytes:
            ref_path = os.path.join(day_dir, f"{pred_id}_ref.png")
            with open(ref_path, 'wb') as f:
                f.write(ref_bytes)
    except Exception as e:
        logger.debug("Radar snapshot (REF) failed for %s: %s", pred_id, e)

    try:
        _srv_img = _build_nexrad_srv_png(
            lat, lon, couplet=couplet,
            preloaded_bytes=srv_bytes_preloaded,
            preloaded_site=srv_site_preloaded,
        )
        if _srv_img:
            srv_path = os.path.join(day_dir, f"{pred_id}_srv.png")
            with open(srv_path, 'wb') as f:
                f.write(_srv_img)
    except Exception as e:
        logger.debug("Radar snapshot (SRV) failed for %s: %s", pred_id, e)

    # MRMS rotation-track panel (2026-07-20): 60-min swath of merged low-level
    # rotation around the storm, rendered from the grids already cached by the
    # scan's AzShear sampling. Returns None (panel hidden in UI) when there is
    # no meaningful rotation to show. Kill switch: CALM_AZSHEAR_PANEL_DISABLED.
    try:
        from utils.mrms_fetcher import render_rotation_track_png
        _rot_img = render_rotation_track_png(lat, lon, persistent_run=persistent_run)
        if _rot_img:
            rot_path = os.path.join(day_dir, f"{pred_id}_rot.png")
            with open(rot_path, 'wb') as f:
                f.write(_rot_img)
    except Exception as e:
        logger.debug("Radar snapshot (ROT) failed for %s: %s", pred_id, e)

    return ref_path, srv_path, rot_path


def _attach_probsevere(prediction):
    """Ensure the prediction dict carries the nearest ProbSevere object fields.

    Looks up NOAA ProbSevere within CALM_PROBSEVERE_PRED_MATCH_KM (default 48 km,
    the validation match radius) of the prediction's final coordinates and writes
    probtor/probsevere/ps_distance_km/ps_object_id onto the dict — payload and DB
    row stay in sync. No-op when the fields are already present. Never raises.
    """
    if prediction.get('probtor') is not None:
        return
    try:
        from utils.mrms_fetcher import sample_probsevere as _sps_pred
        _ps = _sps_pred(prediction.get('lat'), prediction.get('lon'),
                        max_km=float(os.getenv('CALM_PROBSEVERE_PRED_MATCH_KM', '48')))
        if _ps:
            prediction['probtor']        = _ps.get('probtor')
            prediction['probsevere']     = _ps.get('probsevere')
            prediction['ps_distance_km'] = _ps.get('ps_distance_km')
            prediction['ps_object_id']   = _ps.get('ps_object_id')
    except Exception as _ps_e:
        logger.debug("ProbSevere attach failed for %s: %s", prediction.get('id'), _ps_e)


def _night_demotion_for(prediction):
    """Gate-6 decision for a prediction dict; returns demoted tier or None."""
    if not prediction.get('is_ml_prediction'):
        return None
    nws_linked = bool(prediction.get('nws_alert')
                      or prediction.get('nws_warning_overlap')
                      or prediction.get('official_warning_overlap'))
    return night_conditional_demotion(
        (prediction.get('risk_level') or ''),
        datetime.now(timezone.utc).hour,
        float(prediction.get('helicity') or 0),
        nws_linked=nws_linked,
        vrot_override=bool(prediction.get('vrot_override')),
        persistent_rotation=bool(prediction.get('persistent_rotation')),
        probtor=prediction.get('probtor'),
    )


def _mark_demoted(prediction, original_tier, demoted_tier):
    """Apply a Gate-6 demotion to the served dict (payload, SSE, push all read it)."""
    prediction['pre_demotion_risk'] = original_tier
    prediction['risk_level'] = demoted_tier
    prediction['risk'] = demoted_tier
    prediction['conditional_demotion'] = True
    prediction['demotion_note'] = DEMOTION_NOTE
    prediction['reason'] = (str(prediction.get('reason') or '') + ' | ' + DEMOTION_NOTE).strip(' |')


def _ingredient_tier(prediction):
    """Tier after gates 1-5, which lower tiers the ingredients do not support.

    Returns the tier without changing the prediction. A tier raised by an active
    tornado warning is left alone, as is one backed by measured rotation.
    """
    risk_level = prediction.get('risk_level', 'unknown')
    if prediction.get('tor_warning_floor'):
        return risk_level
    location     = prediction.get('location', prediction.get('name', 'Unknown'))
    stp_gate_val = float(prediction.get('significant_tornado') or 0)
    ml_prob_val  = float(prediction.get('tornado_probability')
                         or (prediction.get('formation_chance') or 0) / 100.0)
    cape_val     = float(prediction.get('cape') or 0)
    helicity_val = float(prediction.get('helicity') or 0)
    # A detected gate-to-gate couplet is direct radar evidence of rotation, so
    # these environment-only gates do not apply to it.
    _vrot_override_pred = bool(prediction.get('vrot_override'))

    # Gate 1 — STP floor: STP < 0.5 with prob < 0.60 → almost always non-tornadic supercell
    if not _vrot_override_pred and stp_gate_val < 0.5 and ml_prob_val < 0.60 and risk_level in ('moderate', 'high'):
        logger.debug(
            "STP gate: %s → low (STP=%.2f, prob=%.2f)",
            location, stp_gate_val, ml_prob_val,
        )
        risk_level = 'low'

    # Gate 2 — CAPE×STP composite: require STP × (CAPE/1000) ≥ 2.0 for moderate+ alerts.
    # Skipped for storm_score predictions: that score already weighs STP, and of 28
    # replayed storms this gate would have lowered, 20 went on to get tornado warnings.
    # Eliminates squall-line scan points where both CAPE and STP are individually marginal
    # (e.g. STP=1.1, CAPE=1500 → product=1.65). Does not apply when prob ≥ 0.70 because
    # the ML model's high confidence should override borderline atmospheric indices.
    # Raised from 1.5 → 2.0 alongside the 500 → 1000 J/kg CAPE floor increase.
    stp_cape_product = stp_gate_val * (cape_val / 1000.0)
    if (prediction.get('score_method') != 'storm_score'
            and not _vrot_override_pred and stp_cape_product < 2.0
            and ml_prob_val < 0.70 and risk_level in ('moderate', 'high')):
        logger.debug(
            "CAPE×STP gate: %s → low (STP=%.2f, CAPE=%.0f, product=%.2f)",
            location, stp_gate_val, cape_val, stp_cape_product,
        )
        risk_level = 'low'

    # Gate 3 — Helicity floor (unconditional): STP < 0.3 AND helicity < 120 m²/s²
    # means both the STP tornado parameter AND the raw rotation are negligible.
    # This catches Gulf/Florida-coast high-CAPE / low-shear environments where the
    # ML model fires "high" on CAPE alone. No ML confidence override — if the
    # atmosphere literally lacks rotation this is not a tornado environment.
    if not _vrot_override_pred and stp_gate_val < 0.3 and helicity_val < 120 and risk_level in ('moderate', 'high'):
        logger.info(
            "Helicity gate: %s → low (STP=%.2f, helicity=%.0f)",
            location, stp_gate_val, helicity_val,
        )
        risk_level = 'low'

    # Gate 4 — Hard cap: STP < 0.5 AND helicity < 150 → never "high", cap at "moderate".
    # High risk requires credible tornado indices, not just model probability.
    if not _vrot_override_pred and stp_gate_val < 0.5 and helicity_val < 150 and risk_level == 'high':
        logger.info(
            "High-cap gate: %s → moderate (STP=%.2f, helicity=%.0f, prob=%.2f)",
            location, stp_gate_val, helicity_val, ml_prob_val,
        )
        risk_level = 'moderate'

    # Gate 5 — Compound quiet-day gate: STP < 0.5 AND CAPE < 1500 AND SCP < 4
    # means the environment lacks *all three* of the key ingredients — tornado
    # parameter, instability, and supercell-composite support.  A simulation
    # over the last 45 days (Mar-Apr 2026) showed this compound gate catches
    # 94 false-alarm predictions at the cost of only 6 valuable leads — a
    # 15.7:1 ratio — while leaving high-CAPE events (CAPE ≥ 1500) and any
    # supercell-composite signal (SCP ≥ 4) untouched.  Unlike the single-
    # feature STP floor, this does not block predictions the ML model fired
    # on legitimate instability or organised storm structure.
    scp_gate_val = float(prediction.get('supercell_composite') or 0)
    if (not _vrot_override_pred
            and stp_gate_val < 0.5
            and cape_val     < 1500
            and scp_gate_val < 4.0
            and risk_level in ('moderate', 'high', 'extreme')):
        logger.info(
            "Quiet-day gate: %s → low (STP=%.2f, CAPE=%.0f, SCP=%.1f)",
            location, stp_gate_val, cape_val, scp_gate_val,
        )
        risk_level = 'low'

    return risk_level


def _sync_ingredient_tier(prediction):
    """Apply gates 1-5 to an ML prediction itself, so the page, alerts and saved
    record all carry the same tier. Safe to call more than once."""
    if not prediction.get('is_ml_prediction'):
        return
    tier = _ingredient_tier(prediction)
    if tier != prediction.get('risk_level'):
        prediction['pre_gate_risk'] = prediction.get('risk_level')
        prediction['risk_level'] = prediction['risk'] = tier


def log_prediction(prediction):
    """Log a tornado prediction to the database for later validation."""
    conn = None
    try:
        _sync_ingredient_tier(prediction)
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()

        # Already logged? A later, stronger scan may raise the saved tier.
        cursor.execute("SELECT id, risk_level, pre_demotion_risk FROM predictions WHERE id = ?",
                       (prediction['id'],))
        _existing = cursor.fetchone()
        if _existing:
            _existing_rl  = (_existing[1] or '').lower()
            _new_rl       = (prediction.get('risk_level') or '').lower()
            _was_demoted  = bool(_existing[2])
            # A stronger later scan raises the saved tier, so the record matches the
            # page. The row keeps its first-detection time; the increase is stored
            # with its own time in prediction_tier_history.
            if (prediction.get('is_ml_prediction') and _new_rl in ('moderate', 'high', 'extreme')
                    and (_was_demoted or tier_history.is_increase(_existing_rl, _new_rl))):
                # The overnight rule (Gate 6) applies to later scans too.
                _g6_again = None
                if not prediction.get('vrot_override'):
                    _attach_probsevere(prediction)
                    _g6_again = _night_demotion_for(prediction)
                if _g6_again:
                    _mark_demoted(prediction, _new_rl, _g6_again)
                    if tier_history.is_increase(_g6_again, _existing_rl):
                        pass  # already saved at a higher tier earlier; keep the peak
                    elif not _was_demoted:
                        cursor.execute("UPDATE predictions SET pre_demotion_risk = ? WHERE id = ?",
                                       (_new_rl, prediction['id']))
                        conn.commit()
                elif tier_history.record_increase(
                        cursor, prediction['id'], _new_rl, prediction.get('formation_chance'),
                        datetime.now(timezone.utc).isoformat()):
                    conn.commit()
                    logger.info("Tier increase: %s %s → %s", prediction['id'], _existing_rl, _new_rl)
            # Persistent-rotation latch (2026-07-20): a storm often EARNS the
            # badge only after its first prediction of the day, and this early
            # return would leave the audit columns stale. Latch the flag on
            # (never off — the backtest needs "ever badged", not last-scan state)
            # and keep the longest observed run.
            if prediction.get('persistent_rotation'):
                cursor.execute(
                    "UPDATE predictions SET persistent_rotation = 1, "
                    "persistent_rotation_run = MAX(COALESCE(persistent_rotation_run, 0), ?) "
                    "WHERE id = ?",
                    (int(prediction.get('persistent_rotation_run') or 0), prediction['id']),
                )
                conn.commit()
            return True

        pred_id          = prediction['id']
        timestamp        = datetime.now(timezone.utc).isoformat()
        prediction_time  = prediction.get('timestamp', timestamp)
        lat              = prediction.get('lat', 0)
        lon              = prediction.get('lon', 0)
        location         = prediction.get('location', prediction.get('name', 'Unknown'))
        risk_level       = prediction.get('risk_level', 'unknown')
        formation_chance = min(100, max(0, int(prediction.get('formation_chance', 0) or 0)))
        probability      = formation_chance / 100.0
        cape             = prediction.get('cape', 0)
        cape_type        = prediction.get('cape_type')
        mucin            = prediction.get('mucin')
        helicity         = prediction.get('helicity', 0)
        shear            = prediction.get('shear', 'unknown')
        stp              = float(prediction.get('significant_tornado') or 0)
        srh_01km         = float(prediction.get('srh_01km', 0) or 0)
        scp              = float(prediction.get('supercell_composite', 0) or 0)
        lapse_rate       = float(prediction.get('lapse_rate', 6.5) or 6.5)
        confidence_rating = prediction.get('confidence_rating', 'low')
        tds_detected          = bool(prediction.get('tds_detected', False))
        tds_zdr_median        = prediction.get('tds_zdr_median')
        tds_hail_contamination = bool(prediction.get('tds_hail_contamination', False))
        is_ml_prediction = prediction.get('is_ml_prediction', False)
        nws_alert        = prediction.get('nws_alert', False)

        # Firing threshold: skip ML predictions below 40% probability.
        # Reconciler sweep (2026-04-25): predictions 30–39% are ~95% false alarms
        # at near-zero hit value. The 0.30 hit that would be lost was a marginal EF1.
        if is_ml_prediction and probability < 0.40:
            logger.debug("Firing threshold: skipping %s (prob=%.2f < 0.40)", location, probability)
            return False
        radar_ref_path   = prediction.get('radar_ref_path')
        radar_srv_path   = prediction.get('radar_srv_path')
        radar_rot_path   = prediction.get('radar_rot_path')
        import json as _json
        cluster_members  = _json.dumps(prediction['cluster_members']) if prediction.get('cluster_members') else None

        ml_prob_val  = float(prediction.get('tornado_probability') or probability or 0)
        helicity_val = float(prediction.get('helicity') or helicity or 0)
        _vrot_override_pred = bool(prediction.get('vrot_override'))

        # Gates 1-5. Already applied to ML predictions at the top of this function;
        # NWS-derived rows are only adjusted here, in the saved record.
        risk_level = _ingredient_tier(prediction)

        # ProbSevere persistence (2026-08-08): attach the nearest NOAA ProbSevere
        # object to every ML row. ProbTor is the only storm-scale signal that
        # separated hits from false alarms in the FAR deep-dive; first-class
        # columns give the ~3-week gate decision real coverage numbers.
        # Must run before Gate 6 — ProbTor support is one of its keep-conditions.
        if is_ml_prediction:
            _attach_probsevere(prediction)
        probtor_val        = prediction.get('probtor')
        probsevere_val     = prediction.get('probsevere')
        ps_distance_val    = prediction.get('ps_distance_km')
        ps_object_val      = prediction.get('ps_object_id')

        # Gate 6 — Night conditional demotion (2026-08-08): overnight elevated
        # convection is the dominant false-alarm cohort (70% of FA rows fire
        # 00-12z; night FAR 0.975) but 29% of hits are also overnight, so this
        # DEMOTES to low (marker stays on the map with a "conditional" note)
        # instead of suppressing, and only when nothing corroborates: helicity
        # below 350 m²/s², no NWS linkage, no Vrot/persistent rotation, no
        # ProbTor support. 90-day backtest of this exact form: 138/145 hit rows
        # keep their tier, FA rows -18%, alert-tier FAR 0.951 → 0.931.
        # Unlike Gates 1-5 the demotion is mirrored onto the served dict —
        # SSE toasts and pushes read risk_level after this call returns.
        # Kill switch: CALM_NIGHT_DEMOTION_DISABLED=true.
        pre_demotion_risk_val = None
        if is_ml_prediction and risk_level in ('moderate', 'high'):
            _g6_tier = night_conditional_demotion(
                risk_level,
                datetime.now(timezone.utc).hour,
                helicity_val,
                nws_linked=bool(nws_alert
                                or prediction.get('nws_warning_overlap')
                                or prediction.get('official_warning_overlap')),
                vrot_override=_vrot_override_pred,
                persistent_rotation=bool(prediction.get('persistent_rotation')),
                probtor=probtor_val,
            )
            if _g6_tier:
                logger.info(
                    "Night-demotion gate: %s %s → %s (hel=%.0f, probtor=%s)",
                    location, risk_level, _g6_tier, helicity_val,
                    'n/a' if probtor_val is None else f"{probtor_val:.0f}%",
                )
                pre_demotion_risk_val = risk_level
                _mark_demoted(prediction, risk_level, _g6_tier)
                risk_level = _g6_tier

        # Skip near-duplicate ML predictions within 6 h / 55 km (same risk level).
        # The old 11 km / 24 h window was too tight — a moving storm produced 5-6
        # separate records per event, all counted as false alarms at validation time.
        # Gate-6 demoted rows are exempt: their first insert is the audit record
        # (pre_demotion_risk) the counterfactual analysis depends on, and a nearby
        # ordinary low row must not swallow it.
        if is_ml_prediction and pre_demotion_risk_val is None:
            six_hours_ago = (datetime.now(timezone.utc) - timedelta(hours=6)).isoformat()
            cursor.execute("""
                SELECT id FROM predictions
                WHERE is_ml_prediction = TRUE AND timestamp > ?
                  AND ABS(lat - ?) < 0.5 AND ABS(lon - ?) < 0.5
                  AND risk_level = ?
                LIMIT 1
            """, (six_hours_ago, lat, lon, risk_level))
            if cursor.fetchone():
                return True

        # Squall-line cluster dedup: within a 30-minute window, suppress any new scan
        # point that falls within 2.0° (~220 km) of a higher-probability existing prediction.
        # A single squall-line pass can fire at 5–10 lat/lon grid points simultaneously;
        # without this gate every one becomes an independent false alarm at validation time.
        # High-confidence predictions (prob ≥ 0.70) are never suppressed so genuine
        # discrete supercells in close proximity are always preserved.
        if is_ml_prediction and ml_prob_val < 0.70:
            thirty_min_ago = (datetime.now(timezone.utc) - timedelta(minutes=30)).isoformat()
            cursor.execute("""
                SELECT id FROM predictions
                WHERE is_ml_prediction = TRUE AND timestamp > ?
                  AND ABS(lat - ?) < 2.0 AND ABS(lon - ?) < 2.0
                  AND probability >= ?
                LIMIT 1
            """, (thirty_min_ago, lat, lon, ml_prob_val))
            if cursor.fetchone():
                logger.debug(
                    "Cluster dedup: %s suppressed by higher-prob scan point in same storm system",
                    location,
                )
                return True

        vrot_kt_val        = prediction.get('vrot_kt')
        vrot_quality_val   = prediction.get('vrot_quality')
        vrot_site_val      = prediction.get('vrot_site')
        vrot_override_val  = bool(prediction.get('vrot_override'))
        vrot_range_km_val  = prediction.get('vrot_range_km')
        couplet_in_lat_v   = prediction.get('couplet_in_lat')
        couplet_in_lon_v   = prediction.get('couplet_in_lon')
        couplet_out_lat_v  = prediction.get('couplet_out_lat')
        couplet_out_lon_v  = prediction.get('couplet_out_lon')
        radar_meta         = prediction.get('radar_metadata') or {}
        radar_source_val   = prediction.get('radar_source') or radar_meta.get('source') or radar_meta.get('radar_source')
        radar_site_val     = prediction.get('radar_site') or radar_meta.get('site')
        radar_range_km_val = prediction.get('radar_range_km') or radar_meta.get('range_km')
        radar_elev_val     = prediction.get('radar_elevation_deg') or radar_meta.get('elevation_deg')
        radar_beam_val     = prediction.get('radar_beam_height_m') or radar_meta.get('beam_height_m')
        radar_quality_val  = prediction.get('radar_quality') or radar_meta.get('quality')
        radar_channels_val = prediction.get('radar_channels') or radar_meta.get('channels')
        if isinstance(radar_channels_val, (list, tuple)):
            radar_channels_val = _json.dumps(list(radar_channels_val))
        # S0-4: tornet_available — 1 if the TorNet radar branch fed this
        # prediction, 0 if it fell back to HRRR-only, None if unknown. Callers
        # of log_prediction() can populate this via the 'tornet_available'
        # key on the prediction dict; rows without the key get NULL.
        _tornet_available_raw = prediction.get('tornet_available')
        if _tornet_available_raw is None:
            tornet_available_val = None
        else:
            tornet_available_val = 1 if bool(_tornet_available_raw) else 0

        # Overlap signals — must be stored so api_prediction_detail() computes
        # the same urgency rank as api_predictions() which reads these from Redis.
        nws_warning_overlap_val = bool(
            prediction.get('nws_warning_overlap')
            or prediction.get('official_warning_overlap')
            or prediction.get('nws_alert')
        )
        spc_outlook_overlap_val = bool(
            prediction.get('spc_outlook_overlap')
            or prediction.get('spc_overlap')
            or prediction.get('spc_risk')
        )

        valid_until_utc_val = prediction.get('valid_until_utc')

        # MC-dropout uncertainty band (Part A.2) — persisted for later coverage analysis.
        # NULL-safe: NWS-derived / non-ML rows have no 'uncertainty' key.
        # Persistent-rotation display flag (2026-07-20) — persisted so the
        # confirmatory backtest can audit exactly which predictions carried the badge.
        persistent_rot_val = 1 if prediction.get('persistent_rotation') else 0
        persistent_rot_run_val = prediction.get('persistent_rotation_run')
        # MRMS corroboration of the N0S couplet (2026-07-31): True/False, or
        # NULL when MRMS had no reading at the anchor. Audit trail for the gate.
        _vc = prediction.get('vrot_corroborated')
        vrot_corroborated_val = None if _vc is None else (1 if _vc else 0)

        _unc = prediction.get('uncertainty') or {}
        mc_mean_val = _unc.get('mean')
        mc_std_val  = _unc.get('std')
        mc_p10_val  = _unc.get('p10')
        mc_p90_val  = _unc.get('p90')

        cursor.execute('''
        INSERT INTO predictions (
            id, timestamp, prediction_time, lat, lon, location, risk_level,
            formation_chance, probability, cape, helicity, shear,
            stp, srh_01km, scp, lapse_rate, confidence_rating, tds_detected,
            is_ml_prediction, nws_alert, validated, validation_outcome,
            radar_ref_path, radar_srv_path, cluster_members,
            vrot_kt, vrot_quality, vrot_site, vrot_override, vrot_range_km,
            couplet_in_lat, couplet_in_lon, couplet_out_lat, couplet_out_lon,
            radar_source, radar_site, radar_range_km, radar_elevation_deg,
            radar_beam_height_m, radar_quality, radar_channels,
            tornet_available, nws_warning_overlap, spc_outlook_overlap,
            valid_until_utc, tds_zdr_median, tds_hail_contamination,
            mc_mean, mc_std, mc_p10, mc_p90,
            persistent_rotation, persistent_rotation_run, radar_rot_path,
            vrot_corroborated,
            probtor, probsevere, ps_distance_km, ps_object_id, pre_demotion_risk,
            cape_type, mucin
        ) VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, FALSE, 'pending',
                  ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?,
                  ?, ?, ?, ?, ?, ?, ?)
        ''', (
            pred_id, timestamp, prediction_time, lat, lon, location, risk_level,
            formation_chance, probability, cape, helicity, shear,
            stp, srh_01km, scp, lapse_rate, confidence_rating, tds_detected,
            is_ml_prediction, nws_alert, radar_ref_path, radar_srv_path, cluster_members,
            vrot_kt_val, vrot_quality_val, vrot_site_val, vrot_override_val, vrot_range_km_val,
            couplet_in_lat_v, couplet_in_lon_v, couplet_out_lat_v, couplet_out_lon_v,
            radar_source_val, radar_site_val, radar_range_km_val, radar_elev_val,
            radar_beam_val, radar_quality_val, radar_channels_val,
            tornet_available_val, nws_warning_overlap_val, spc_outlook_overlap_val,
            valid_until_utc_val, tds_zdr_median, tds_hail_contamination,
            mc_mean_val, mc_std_val, mc_p10_val, mc_p90_val,
            persistent_rot_val, persistent_rot_run_val, radar_rot_path,
            vrot_corroborated_val,
            probtor_val, probsevere_val, ps_distance_val, ps_object_val,
            pre_demotion_risk_val,
            cape_type, mucin,
        ))
        conn.commit()
        logger.info(f"Logged prediction {pred_id} for {location}")

        # NOTE: HIGH/EXTREME SSE broadcast is intentionally NOT done here.
        # log_prediction() is called mid-scan as each area result arrives, before
        # cached_predictions is updated.  Broadcasting here causes a toast to appear
        # while the sidebar still shows old data (race condition).  Instead the
        # broadcast is done at scan_complete time in get_tornado_predictions() after
        # cached_predictions has been set, so clicking the toast always shows the pin.

        return True
    except Exception as e:
        logger.error(f"Error logging prediction: {e}")
        return False
    finally:
        if conn:
            conn.close()

def _log_couplet_observation(lat, lon, result, area_name=None,
                             scan_id=None, anchor_source=None, attempted_site=None):
    """Best-effort: append one rotation observation to the couplet_observations
    time series (2026-06-28 foundation; cadence fixed 2026-08-04).

    Called for EVERY storm area where rotation was evaluated — including scans
    where no couplet was found (`result` is None), which are written with
    detected=0 and a null Vrot. Absence is half the signal: without it you can
    see that a storm rotated, but not whether that rotation persisted, and
    persistence is the discriminator snapshot Vrot cannot provide.

    NEVER raises — must not break a scan."""
    try:
        detected = 1 if result else 0
        r = result or {}
        conn = sqlite3.connect(DB_PATH, timeout=5.0)
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute(
                '''INSERT INTO couplet_observations
                   (observed_utc, lat, lon, vrot_kt, vrot_ms, range_km, quality,
                    site, product, area_name, detected, scan_id, anchor_source)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (datetime.now(timezone.utc).isoformat(),
                 float(lat) if lat is not None else None,
                 float(lon) if lon is not None else None,
                 r.get('vrot_kt'), r.get('vrot_ms'), r.get('range_km'),
                 # On a miss there is no result dict, so fall back to the radar
                 # we actually queried — otherwise a miss row cannot be tied to
                 # a site and is useless for per-radar persistence analysis.
                 r.get('quality'), r.get('site') or attempted_site, r.get('product'),
                 area_name, detected, scan_id, anchor_source))
            conn.commit()
        finally:
            conn.close()
    except Exception as e:
        logger.debug("couplet observation log failed: %s", e)


def _log_azshear_observation(lat, lon, sample, vrot_kt=None, area_name=None):
    """Best-effort: append one MRMS rotation-product sample to azshear_observations
    (2026-07-16 FAR-discrimination data collection). Logged for every scanned storm
    area alongside the couplet time series; co-logs the snapshot Vrot so the two
    rotation measurements can be compared per storm. NEVER raises — must not break a scan."""
    if not sample:
        return
    try:
        conn = sqlite3.connect(DB_PATH, timeout=5.0)
        try:
            conn.execute("PRAGMA busy_timeout=5000")
            conn.execute(
                '''INSERT INTO azshear_observations
                   (observed_utc, lat, lon, azshear_02km, rt30_max, rt60_max,
                    radius_km, grid_valid_utc, vrot_kt, area_name,
                    azshear_36km, mesh_mm, echotop50_km, vil_density, rqi,
                    probtor, probsevere, probhail, probwind,
                    ps_object_id, ps_distance_km)
                   VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)''',
                (datetime.now(timezone.utc).isoformat(),
                 float(lat) if lat is not None else None,
                 float(lon) if lon is not None else None,
                 sample.get('azshear_02km'), sample.get('rt30_max'), sample.get('rt60_max'),
                 sample.get('radius_km'), sample.get('grid_valid_utc'),
                 float(vrot_kt) if vrot_kt is not None else None,
                 area_name,
                 sample.get('azshear_36km'), sample.get('mesh_mm'),
                 sample.get('echotop50_km'), sample.get('vil_density'), sample.get('rqi'),
                 sample.get('probtor'), sample.get('probsevere'),
                 sample.get('probhail'), sample.get('probwind'),
                 sample.get('ps_object_id'), sample.get('ps_distance_km')))
            conn.commit()
        finally:
            conn.close()
    except Exception as e:
        logger.debug("azshear observation log failed: %s", e)


def validate_predictions(days_ago=1):
    """Validate ML predictions against SPC tornado reports. Tracks POD/FAR/CSI and false negatives."""
    # Storm-scale hit matching (2026-06-28). Was 100 km / 4 h, which was too loose: at that
    # range "hits" and "false alarms" were drawn from the same broadly-over-fired population,
    # so no feature could separate them and POD/FAR were not measuring storm-scale skill.
    # Defaults now align with the stats "caught (<=30 mi)" tier for consistency, and are
    # env-tunable so the operating point can be evaluated on the verification harness.
    # ROLLBACK: set VALIDATION_MATCH_RADIUS_KM=100 and VALIDATION_MATCH_WINDOW_H=4, restart.
    # Forward-only: previously-validated rows are unchanged; new validations use these.
    MATCH_RADIUS_KM = float(os.getenv("VALIDATION_MATCH_RADIUS_KM", "48"))  # ~30 mi (was 100)
    MATCH_WINDOW_H  = float(os.getenv("VALIDATION_MATCH_WINDOW_H", "2"))    # hours (was 4)

    # Never validate same-day predictions — SPC storm reports are finalized ~24h after the event.
    # Marking today's predictions false_alarm before SPC publishes inflates FAR artificially.
    if days_ago < 1:
        logger.info("Skipping validation for current day — SPC reports not yet finalized")
        return

    conn = None
    try:
        validation_date = datetime.now(timezone.utc) - timedelta(days=days_ago)
        date_str = validation_date.strftime("%Y-%m-%d")
        logger.info("Starting validation for %s", date_str)

        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()

        cursor.execute('''
        SELECT id, lat, lon, location, risk_level, formation_chance, probability,
               cape, helicity, shear, stp, srh_01km, scp, lapse_rate,
               confidence_rating, tds_detected, prediction_time
        FROM predictions
        WHERE date(prediction_time) = ?
          AND is_ml_prediction = TRUE
          AND validated = FALSE
        ''', (date_str,))
        predictions = cursor.fetchall()
        raised = tier_history.load(conn, [p[0] for p in predictions])
        logger.info("Found %d unvalidated ML predictions for %s", len(predictions), date_str)
        
        if not predictions:
            logger.info("No predictions to validate for %s", date_str)
            return True

        spc_reports = get_nws_tornado_reports(date_str)
        logger.info("SPC reports for %s: %d events", date_str, len(spc_reports))

        # Track which SPC reports were matched (for false-negative detection)
        spc_matched_indices = set()
        validated_count = 0
        hit_count = 0
        now_utc_iso = datetime.now(timezone.utc).isoformat()

        for pred in predictions:
            (pred_id, lat, lon, location, risk_level, chance, prob,
             cape, helicity, shear_s, stp, srh_01km, scp, lapse_rate,
             confidence_rating, tds_detected, pred_time_str) = pred

            prob = prob if prob is not None else (chance or 0) / 100.0

            # Parse prediction timestamp for temporal matching
            try:
                pred_dt = datetime.fromisoformat(pred_time_str.replace('Z', '+00:00'))
            except Exception:
                pred_dt = None
            # A storm raised later in the day is also judged from the time it was raised.
            pred_dts = [pred_dt] if pred_dt else []
            pred_dts += [datetime.fromisoformat(c[0]) for c in raised.get(pred_id, [])]

            # Find best matching SPC report within spatial + temporal window
            best_idx, best_report, best_dist = None, None, float('inf')
            for i, rpt in enumerate(spc_reports):
                dist = calculate_distance(lat, lon, rpt['lat'], rpt['lon'])
                if dist > MATCH_RADIUS_KM:
                    continue
                # Temporal check: SPC times are HHMM local.
                # CDT (UTC-5) runs mid-Mar → early Nov; CST (UTC-6) covers the rest.
                # Peak tornado season falls almost entirely in CDT, so using the
                # wrong offset was misclassifying hits as false alarms.
                if pred_dt and rpt.get('time'):
                    try:
                        hhmm = str(rpt['time']).zfill(4)
                        rh, rm = int(hhmm[:2]), int(hhmm[2:])
                        # Choose CDT (UTC-5) during DST months, CST (UTC-6) otherwise.
                        month = pred_dt.month
                        utc_offset_h = 5 if 3 <= month <= 11 else 6
                        diff_h = min(
                            abs((_t - _t.replace(hour=_h, minute=rm, second=0, microsecond=0)).total_seconds())
                            for _t in pred_dts for _h in (rh, (rh + utc_offset_h) % 24)
                        ) / 3600.0
                        if diff_h > MATCH_WINDOW_H:
                            continue
                    except Exception:
                        pass  # If parsing fails, use spatial-only match
                if dist < best_dist:
                    best_dist, best_report, best_idx = dist, rpt, i

            lead_time_minutes = None
            if best_report:
                spc_matched_indices.add(best_idx)
                was_correct = True
                outcome = 'hit'
                ef = best_report.get('ef_rating', '')
                notes = f"SPC tornado {best_dist:.1f} km away, EF={ef or 'unknown'}"
                hit_count += 1

                # Calculate lead time: minutes between CALM prediction and SPC tornado time.
                # Positive = CALM predicted before the tornado was reported.
                if pred_dt and best_report.get('time'):
                    try:
                        hhmm = str(best_report['time']).zfill(4)
                        rh, rm = int(hhmm[:2]), int(hhmm[2:])
                        # CDT (UTC-5) during DST months, CST (UTC-6) otherwise
                        utc_offset_h = 5 if 3 <= pred_dt.month <= 11 else 6
                        # Build tornado UTC time from local HHMM + offset
                        rpt_local = pred_dt.replace(hour=rh, minute=rm, second=0, microsecond=0)
                        rpt_utc = rpt_local + timedelta(hours=utc_offset_h)
                        lead_time_minutes = round((rpt_utc - pred_dt).total_seconds() / 60)
                        notes += f", lead={lead_time_minutes:+d} min"
                    except Exception as _lt_e:
                        logger.debug("Lead time calc failed: %s", _lt_e)
            else:
                was_correct = False
                outcome = 'false_alarm' if risk_level in ('moderate', 'high', 'extreme') else 'no_event'
                ef = None
                notes = "No matching SPC tornado report within radius/window"

            cursor.execute('''
            INSERT INTO validation_results
                (prediction_id, validated_at, was_correct, outcome,
                 actual_event_id, distance_error_km, ef_rating, notes, time_error_minutes)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                pred_id, now_utc_iso, was_correct, outcome,
                best_report.get('id') if best_report else None,
                best_dist if best_report else None,
                ef, notes, lead_time_minutes,
            ))
            cursor.execute(
                "UPDATE predictions SET validated=TRUE, validation_outcome=? WHERE id=?",
                (outcome, pred_id),
            )

            # Write to labeled_events for retraining feedback
            shear_num = 25.0
            if shear_s and isinstance(shear_s, str):
                m = re.search(r'(\d+\.?\d*)', shear_s)
                if m:
                    shear_num = float(m.group(1))
            cursor.execute('''
            INSERT INTO labeled_events
                (source, event_date, lat, lon, tornado, ef_rating,
                 cape, helicity, wind_shear, stp, scp, srh_01km, lapse_rate,
                 probability_predicted, confidence_rating, prediction_id)
            VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                'validation_hit' if was_correct else 'validation_fp',
                date_str, lat, lon,
                1 if was_correct else 0, ef,
                cape or 0, helicity or 0, shear_num, stp or 0, scp or 0, srh_01km or 0,
                lapse_rate or 6.5,
                prob, confidence_rating, pred_id,
            ))
            validated_count += 1

        # False negatives — SPC reports with no nearby prediction
        _maint_windows = maintenance.load_windows(conn)
        fn_count = 0
        for i, rpt in enumerate(spc_reports):
            if i in spc_matched_indices:
                continue
            # A storm CALM was switched off for is not a miss. The row is still
            # written (it is a real labelled positive for training) but carries
            # the note, so POD/CSI skip it.
            fn_note = maintenance.note_for_all(
                _maint_windows, maintenance.spc_report_instants(date_str, rpt.get('time'))
            )
            if not fn_note:
                fn_count += 1
            try:
                cursor.execute(
                    "UPDATE spc_reports SET matched_prediction_id='NONE' "
                    "WHERE report_date=? AND lat=? AND lon=?",
                    (date_str, rpt['lat'], rpt['lon']),
                )
            except Exception:
                pass

            # Fetch weather features at the false-negative location so this
            # training row has a complete feature vector instead of all zeros.
            fn_cape = fn_helicity = fn_shear = fn_stp = fn_scp = 0.0
            fn_srh01 = fn_lapse = fn_pw = fn_pres = fn_temp = fn_dp = fn_hum = fn_sm = 0.0
            fn_lapse = 6.5
            fn_pres = 1013.0
            fn_temp = 20.0
            fn_dp = 10.0
            fn_hum = 60.0
            fn_sm = 25.0
            try:
                fn_wx = get_weather_data(rpt['lat'], rpt['lon'])
                _, _, fn_metrics = convert_weather_conditions_to_severity(fn_wx)
                fn_cape    = fn_metrics.get('cape', 0) or 0
                fn_helicity= fn_metrics.get('helicity', 0) or 0
                fn_shear   = fn_metrics.get('wind_shear', 0) or 0
                fn_stp     = fn_metrics.get('significant_tornado', 0) or 0
                fn_scp     = fn_metrics.get('supercell_composite', 0) or 0
                fn_srh01   = fn_metrics.get('srh_01km', 0) or fn_metrics.get('srh_01km_m2_s2', 0) or 0
                fn_lapse   = fn_metrics.get('lapse_rate', 6.5) or 6.5
                fn_pw      = fn_metrics.get('precipitable_water', 0) or 0
                fn_pres    = fn_metrics.get('pressure', 1013) or 1013
                fn_temp    = fn_metrics.get('temperature', 20) or 20
                fn_dp      = fn_metrics.get('dewpoint', 10) or 10
                fn_hum     = fn_metrics.get('humidity', 60) or 60
                fn_sm      = fn_metrics.get('storm_motion', 25) or 25
            except Exception as fn_wx_err:
                logger.warning("spc_fn weather fetch failed for %.4f,%.4f: %s",
                               rpt['lat'], rpt['lon'], fn_wx_err)

            cursor.execute('''
            INSERT INTO labeled_events
                (source, event_date, lat, lon, tornado, ef_rating,
                 cape, helicity, wind_shear, stp, scp, srh_01km, lapse_rate,
                 precip_water, pressure, temp, dewpoint, humidity, storm_motion,
                 maintenance_note)
            VALUES (?, ?, ?, ?, 1, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
            ''', (
                'spc_fn', date_str, rpt['lat'], rpt['lon'], rpt.get('ef_rating', ''),
                fn_cape, fn_helicity, fn_shear, fn_stp, fn_scp,
                fn_srh01, fn_lapse, fn_pw, fn_pres, fn_temp, fn_dp, fn_hum, fn_sm,
                fn_note,
            ))

        # Label calibration_samples for this date window using the same 75 km / 4 h match.
        # Each sub-threshold prediction row gets outcome = 'hit' or 'no_event'.
        try:
            cal_since = (datetime.now(timezone.utc) - timedelta(hours=28)).isoformat()
            cursor.execute(
                "SELECT id, lat, lon, scanned_at FROM calibration_samples "
                "WHERE outcome IS NULL AND scanned_at >= ?",
                (cal_since,)
            )
            cal_rows = cursor.fetchall()
            cal_labeled = 0
            for cal_id, cal_lat, cal_lon, cal_ts in cal_rows:
                try:
                    cal_dt = datetime.fromisoformat(cal_ts)
                except Exception:
                    continue
                matched = False
                for rpt in spc_reports:
                    if _haversine_km(cal_lat, cal_lon, rpt['lat'], rpt['lon']) <= MATCH_RADIUS_KM:
                        rpt_dt = None
                        try:
                            hhmm = str(rpt.get('time', '0000')).zfill(4)
                            rh, rm = int(hhmm[:2]), int(hhmm[2:])
                            utc_off = 5 if 3 <= cal_dt.month <= 11 else 6
                            rpt_local = cal_dt.replace(hour=rh, minute=rm, second=0, microsecond=0)
                            rpt_dt = rpt_local + timedelta(hours=utc_off)
                        except Exception:
                            pass
                        if rpt_dt and abs((rpt_dt - cal_dt).total_seconds()) <= 4 * 3600:
                            matched = True
                            break
                cursor.execute(
                    "UPDATE calibration_samples SET outcome=?, outcome_set_at=? WHERE id=?",
                    ('hit' if matched else 'no_event',
                     datetime.now(timezone.utc).isoformat(),
                     cal_id)
                )
                cal_labeled += 1
            if cal_labeled:
                logger.info("calibration_samples: labeled %d rows for %s", cal_labeled, date_str)
        except Exception as _cal_label_e:
            logger.warning("calibration_samples labeling failed: %s", _cal_label_e)

        conn.commit()
        logger.info(
            "Validation %s: %d processed, %d hits, %d false alarms, %d SPC false negatives",
            date_str, validated_count, hit_count, validated_count - hit_count, fn_count,
        )

        if validated_count >= 5:
            should_retrain = check_if_retraining_needed()
            if should_retrain:
                logger.info("Auto-retraining triggered by validation results")
                retrain_model_with_validation_data()

        return True
    except Exception as e:
        logger.error("Error validating predictions: %s", e, exc_info=True)
        return False
    finally:
        if conn:
            conn.close()

# Serializes all retrain entry points (scheduler thread, the validate_predictions
# auto-trigger, and the /api/model/retrain-from-validation endpoint) so concurrent
# runs cannot clobber each other's on-disk model artifacts and snapshots.
_RETRAIN_LOCK = threading.Lock()

def check_if_retraining_needed():
    """Trigger retraining if we have ≥30 new labeled events since the last retrain."""
    # Hard kill-switch: set CALM_RETRAIN_DISABLED=true to freeze auto-retrain.
    # Used when labeled_events is suspected corrupted (class-balance inversion from
    # outbreak-burst ingest) — prevents compounding model collapse on each cycle.
    if os.getenv('CALM_RETRAIN_DISABLED', 'false').lower() in ('1', 'true', 'yes'):
        logger.info(
            "Auto-retrain disabled via CALM_RETRAIN_DISABLED env var — skipping retrain check."
        )
        return False
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()

        # Count labeled events accumulated since last training run
        cursor.execute("SELECT COUNT(*) FROM labeled_events")
        total_labeled = cursor.fetchone()[0] or 0

        if total_labeled < RETRAIN_MIN_SAMPLES:
            logger.info(
                "Not enough labeled events yet (%d / %d required) — "
                "retrain blocked to prevent model collapse on tiny corpus",
                total_labeled, RETRAIN_MIN_SAMPLES,
            )
            return False

        # Require minimum positive-class examples so the model has enough
        # tornado-confirmed samples to learn from (not just noise from FPs).
        cursor.execute("SELECT COUNT(*) FROM labeled_events WHERE tornado = 1")
        total_positives = cursor.fetchone()[0] or 0
        if total_positives < RETRAIN_MIN_POSITIVES:
            logger.info(
                "Not enough positive-class events (%d / %d required) — "
                "retrain blocked; model would fit negatives only",
                total_positives, RETRAIN_MIN_POSITIVES,
            )
            return False

        # Check recent hit rate (last 30 days)
        thirty_days_ago = (datetime.now(timezone.utc) - timedelta(days=30)).isoformat()
        cursor.execute('''
        SELECT COUNT(*), SUM(CASE WHEN was_correct THEN 1 ELSE 0 END)
        FROM validation_results vr
        JOIN predictions p ON vr.prediction_id = p.id
        WHERE vr.validated_at > ? AND p.is_ml_prediction = TRUE
        ''', (thirty_days_ago,))
        result = cursor.fetchone()
        total_v, hits_v = result[0] or 0, result[1] or 0

        # Diagnostic: log average lead time for correct predictions in the last 30 days
        cursor.execute('''
        SELECT AVG(vr.time_error_minutes)
        FROM validation_results vr
        JOIN predictions p ON vr.prediction_id = p.id
        WHERE vr.validated_at > ? AND p.is_ml_prediction = TRUE AND vr.was_correct = TRUE
          AND vr.time_error_minutes IS NOT NULL
        ''', (thirty_days_ago,))
        avg_lead_row = cursor.fetchone()
        avg_lead = avg_lead_row[0] if avg_lead_row and avg_lead_row[0] is not None else 0.0
        logger.info("check_if_retraining_needed: avg lead time (last 30d, hits only) = %.1f min", avg_lead)

        # How much NEW labeled data has arrived since the last successful retrain.
        # This is the real trigger signal — not the cumulative corpus size, which
        # never shrinks and so latches the old condition permanently True.
        last_retrain_ts = _get_last_retrain_ts()
        new_labeled, new_positives = _count_labeled_since(last_retrain_ts)
        enough_new_data = new_labeled >= RETRAIN_DELTA_SAMPLES
        logger.info(
            "check_if_retraining_needed: %d new labeled events since last retrain "
            "(%d positives); threshold=%d",
            new_labeled, new_positives, RETRAIN_DELTA_SAMPLES,
        )

        if total_v >= 30:
            recent_accuracy = (hits_v / total_v) * 100
            previous_accuracy = getattr(tornado_ai, 'previous_accuracy', None)
            if previous_accuracy is None:
                tornado_ai.previous_accuracy = recent_accuracy
            accuracy_dropped = (previous_accuracy is not None
                                and recent_accuracy < previous_accuracy - 5)
            if accuracy_dropped or enough_new_data:
                logger.info(
                    "Retraining needed: accuracy=%.1f%% (prev=%s, dropped=%s), "
                    "new labeled since last retrain=%d (≥%d required), "
                    "total labeled=%d, positives=%d, avg_lead=%.1f min",
                    recent_accuracy,
                    f"{previous_accuracy:.1f}%" if previous_accuracy is not None else "N/A",
                    accuracy_dropped, new_labeled, RETRAIN_DELTA_SAMPLES,
                    total_labeled, total_positives, avg_lead,
                )
                return True
            logger.info(
                "Retraining not needed: accuracy=%.1f%%, new labeled=%d (<%d), "
                "total labeled=%d, positives=%d, avg_lead=%.1f min",
                recent_accuracy, new_labeled, RETRAIN_DELTA_SAMPLES,
                total_labeled, total_positives, avg_lead,
            )
        elif enough_new_data:
            logger.info(
                "%d new labeled events since last retrain (≥%d threshold) with "
                "%d total positives — triggering retrain",
                new_labeled, RETRAIN_DELTA_SAMPLES, total_positives,
            )
            return True

        return False
    except Exception as e:
        logger.error("check_if_retraining_needed: %s", e)
        return False
    finally:
        if conn:
            conn.close()

def retrain_model_with_validation_data():
    """Retrain the weather branch using labeled_events (12 features, EF-calibrated labels)."""
    # Honor the hard kill-switch here too — this function is reachable directly
    # via /api/model/retrain-from-validation, not only via check_if_retraining_needed().
    if os.getenv('CALM_RETRAIN_DISABLED', 'false').lower() in ('1', 'true', 'yes'):
        logger.info(
            "Retraining disabled via CALM_RETRAIN_DISABLED env var — skipping retrain."
        )
        return False
    # Serialize retrains: scheduler, auto-trigger, and the manual endpoint can all
    # reach here. Concurrent runs would interleave snapshot/train/restore on the same
    # artifacts. Non-blocking — a second trigger is dropped (logged), not queued.
    if not _RETRAIN_LOCK.acquire(blocking=False):
        logger.warning("Retrain already in progress — skipping this trigger.")
        return False
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()

        cursor.execute('''
        SELECT le.tornado, le.ef_rating, le.cape, le.helicity, le.wind_shear,
               le.stp, le.scp, le.srh_01km, le.lapse_rate, le.precip_water,
               le.pressure, le.temp, le.dewpoint, le.humidity, le.storm_motion,
               le.probability_predicted,
               vr.time_error_minutes
        FROM labeled_events le
        LEFT JOIN validation_results vr ON vr.prediction_id = le.prediction_id
        WHERE (le.excluded IS NULL OR le.excluded = 0)
        ORDER BY le.created_at DESC
        LIMIT 10000
        ''')
        rows = cursor.fetchall()
        logger.info("Retraining with %d labeled events from labeled_events table", len(rows))

        if len(rows) < RETRAIN_MIN_SAMPLES:
            logger.warning(
                "Not enough labeled events (%d / %d required) for stable retraining — aborting",
                len(rows), RETRAIN_MIN_SAMPLES,
            )
            return False

        weather_metrics = []
        labels = []
        sample_weights = []
        ef_map = {
            'EF0': 0, 'EF1': 1, 'EF2': 2, 'EF3': 2, 'EF4': 3, 'EF5': 3,
            'F0':  0, 'F1':  1, 'F2':  2, 'F3':  2, 'F4':  3, 'F5':  3,
        }

        for row in rows:
            (tornado, ef_rating, cape, helicity, wind_shear, stp, scp, srh_01km,
             lapse_rate, precip_water, pressure, temp, dewpoint, humidity,
             storm_motion, prob_pred, time_error_minutes) = row

            metrics = {
                'cape':                 cape or 0,
                'helicity':             helicity or 0,
                'wind_shear':           wind_shear or 0,
                'storm_motion':         storm_motion or 25,
                'temp':                 temp or 20,
                'dewpoint':             dewpoint or 10,
                'humidity':             humidity or 60,
                'pressure':             pressure or 1013,
                'precip_water':         precip_water or 0,
                'lapse_rate':           lapse_rate or 6.5,
                'significant_tornado':  stp or 0,
                'supercell_composite':  scp or 0,
            }
            weather_metrics.append(metrics)

            # EF rating → severity class; fall back to probability band
            ef_str = (ef_rating or '').upper().strip()
            if ef_str in ef_map:
                severity = ef_map[ef_str]
            elif (prob_pred or 0) >= 0.85:
                severity = 3
            elif (prob_pred or 0) >= 0.70:
                severity = 2
            elif (prob_pred or 0) >= 0.50:
                severity = 1
            else:
                severity = 0

            labels.append({'tornado': int(tornado or 0), 'severity': severity})

            # Lead-time weight: reward early correct predictions more heavily.
            # time_error_minutes > 0 means the prediction preceded the tornado event.
            # False positives (tornado=0) always get baseline weight regardless.
            is_positive = int(tornado or 0) == 1
            lead = time_error_minutes if time_error_minutes is not None else 0
            if is_positive:
                if lead > 60:
                    weight = 2.0   # very early warning — high training value
                elif lead > 30:
                    weight = 1.5
                elif lead > 0:
                    weight = 1.2
                else:
                    weight = 1.0   # late or after-the-fact — baseline
            else:
                weight = 1.0       # false positive — baseline weight always
            sample_weights.append(weight)

        training_data = {
            'weather_metrics': weather_metrics,
            'labels': labels,
            'sample_weights': sample_weights,
            'validation_based': True,
        }

        avg_weight = sum(sample_weights) / len(sample_weights) if sample_weights else 1.0
        weighted_count = sum(1 for w in sample_weights if w > 1.0)
        logger.info(
            "Starting validation-based retraining with %d labeled events "
            "(avg lead-time weight=%.2f, %d samples upweighted)",
            len(rows), avg_weight, weighted_count,
        )
        # Guardrail 3: snapshot the current live model and capture its accuracy
        # BEFORE training overwrites the artifacts, so a regressed retrain can be
        # rejected and the previous model restored below.
        prior_val_acc = _get_live_val_acc()
        snapshot_dir = _snapshot_model_artifacts()

        result = tornado_ai.train(
            training_data, validation_split=0.2, epochs=100, batch_size=32,
            sample_weight=sample_weights,
        )

        if result.get('status') == 'success':
            train_metrics = result.get('metrics', {})
            # Prefer AUC-PR as the primary quality metric; fall back to accuracy
            val_acc = (train_metrics.get('val_auc_pr')
                       or train_metrics.get('val_accuracy')
                       or train_metrics.get('val_tornado_probability_accuracy'))
            if val_acc is not None and val_acc <= 1:
                val_acc = val_acc * 100

            # Guardrail 3: reject a model that regressed materially vs the live one.
            # train() already saved to disk, so restore the snapshot to undo it.
            if (prior_val_acc is not None and val_acc is not None
                    and val_acc < prior_val_acc - RETRAIN_REJECT_DROP_PCT):
                logger.error(
                    "Retrain REJECTED: new val_acc=%.1f%% is more than %.1f pts below "
                    "the live model (%.1f%%). Restoring previous model from snapshot.",
                    val_acc, RETRAIN_REJECT_DROP_PCT, prior_val_acc,
                )
                _append_training_history(
                    validation_accuracy=val_acc,
                    samples_used=len(rows),
                    trigger='validation_based_rejected',
                )
                if snapshot_dir:
                    _restore_model_artifacts(snapshot_dir)
                else:
                    logger.error(
                        "Retrain rejected but no snapshot was captured — the live "
                        "model is the regressed one. Manual rollback required."
                    )
                # Do NOT advance last_retrain_ts: this was not a successful retrain.
                return False

            _append_training_history(
                validation_accuracy=val_acc,
                samples_used=len(rows),
                trigger='validation_based',
            )
            # Update running accuracy baseline
            cursor.execute('''
            SELECT COUNT(*), SUM(CASE WHEN was_correct THEN 1 ELSE 0 END)
            FROM validation_results vr
            JOIN predictions p ON vr.prediction_id = p.id
            WHERE p.is_ml_prediction = TRUE
            ''')
            cnt = cursor.fetchone()
            if cnt and cnt[0]:
                tornado_ai.previous_accuracy = (cnt[1] / cnt[0]) * 100
            logger.info("Validation-based retrain complete, val_acc=%.1f%%", val_acc or 0)

            # ---- Train Platt calibrator on validation outcomes ----
            try:
                last_retrain_ts = _get_last_retrain_ts()
                calibrated_since = datetime.fromtimestamp(
                    last_retrain_ts or 0, timezone.utc
                ).isoformat()
                cursor.execute("""
                    SELECT p.probability, (vr.outcome = 'hit') AS is_tornado
                    FROM validation_results vr
                    JOIN predictions p ON vr.prediction_id = p.id
                    WHERE p.is_ml_prediction = TRUE
                      AND vr.outcome IN ('hit', 'false_alarm')
                      AND p.probability IS NOT NULL
                      AND p.probability BETWEEN 0.0 AND 1.0
                      AND vr.validated_at >= ?
                    ORDER BY vr.validated_at DESC
                    LIMIT ?
                """, (calibrated_since, 2000))
                cal_rows = cursor.fetchall()
                if cal_rows:
                    raw_probs = [float(r[0]) for r in cal_rows]
                    cal_labels = [int(r[1]) for r in cal_rows]
                    # Try temperature scaling first (preferred — more robust on small cohorts).
                    # Fall back to Platt if scipy is unavailable or fitting fails.
                    ts_ok = tornado_ai.train_temperature_scaler(raw_probs, cal_labels)
                    if not ts_ok:
                        tornado_ai.train_platt_calibrator_with_quality_gate(raw_probs, cal_labels)
            except Exception as platt_err:
                logger.warning("Calibrator training skipped: %s", platt_err)

            # Guardrail 2: stamp the retrain timestamp on SUCCESS only, from inside
            # this function, so every entry point (scheduler, manual endpoint, and
            # the auto-trigger in validate_predictions) resets the 7-day cooldown
            # clock. Set AFTER the calibrator block so _get_last_retrain_ts() above
            # still reflects the PREVIOUS retrain when sizing the calibration window.
            _set_last_retrain_ts(time.time())
            return True
        else:
            logger.error("Validation-based retraining failed: %s", result.get('message'))
            return False

    except Exception as e:
        logger.error("retrain_model_with_validation_data: %s", e, exc_info=True)
        return False
    finally:
        if conn:
            conn.close()
        _RETRAIN_LOCK.release()

def fetch_historical_spc_tornadoes(years: list = None) -> dict:
    """Download SPC annual tornado CSV files and store to historical_tornadoes table.

    SPC publishes a bulk CSV covering 1950-present at:
      https://www.spc.noaa.gov/wcm/data/1950-{YYYY}_actual_tornadoes.csv

    The file is filtered to the requested years (defaults to the last 5 complete
    calendar years) before inserting into the DB.  Rows are upserted by their
    unique spc_key = "{year}_{om}" so re-runs are idempotent.

    Returns a dict with 'inserted', 'skipped', 'errors', and 'years_fetched'.
    """
    import csv, io

    if years is None:
        current_year = datetime.now(timezone.utc).year
        # Last 5 complete calendar years + current year (partial)
        years = list(range(current_year - 5, current_year + 1))

    year_set = set(years)

    # SPC publishes a new combined file each year — try a few recent versions.
    current_year = datetime.now(timezone.utc).year
    candidate_urls = [
        f"https://www.spc.noaa.gov/wcm/data/1950-{y}_actual_tornadoes.csv"
        for y in range(current_year, current_year - 3, -1)
    ]

    raw_text = None
    used_url = None
    for url in candidate_urls:
        try:
            logger.info("fetch_historical_spc_tornadoes: trying %s", url)
            resp = requests.get(url, timeout=60, stream=True)
            if resp.status_code == 200:
                raw_text = resp.content.decode('utf-8', errors='replace')
                used_url = url
                logger.info("fetch_historical_spc_tornadoes: downloaded %.1f KB from %s",
                            len(raw_text) / 1024, url)
                break
            else:
                logger.warning("fetch_historical_spc_tornadoes: %s returned %s", url, resp.status_code)
        except Exception as e:
            logger.warning("fetch_historical_spc_tornadoes: failed to fetch %s: %s", url, e)

    if raw_text is None:
        return {'status': 'error', 'message': 'Could not download SPC tornado CSV from any URL.',
                'inserted': 0, 'skipped': 0, 'errors': 0}

    # EF/F magnitude mapping: -9 = unknown, 0-5 = EF0-EF5
    def mag_to_ef(mag):
        try:
            m = int(mag)
            if m < 0:
                return 'UNK'
            return f'EF{m}'
        except Exception:
            return 'UNK'

    inserted = skipped = errors = 0
    rows_to_upsert = []

    reader = csv.DictReader(io.StringIO(raw_text))
    for row in reader:
        try:
            yr = int(row.get('yr', 0))
            if yr not in year_set:
                continue

            om       = row.get('om', '').strip()
            spc_key  = f"{yr}_{om}"
            mo       = int(row.get('mo', 0) or 0)
            dy       = int(row.get('dy', 0) or 0)
            event_date = row.get('date', '').strip()
            event_time = row.get('time', '').strip()
            state    = (row.get('st', '') or '').strip().upper()
            mag      = row.get('mag', '-9')
            ef_rating = mag_to_ef(mag)

            fatalities = int(row.get('fat', 0) or 0)
            injuries   = int(row.get('inj', 0) or 0)
            path_len   = float(row.get('len', 0) or 0)
            path_wid   = float(row.get('wid', 0) or 0)

            slat = float(row.get('slat', 0) or 0)
            slon = float(row.get('slon', 0) or 0)
            elat = float(row.get('elat', 0) or 0)
            elon = float(row.get('elon', 0) or 0)

            # Skip entries with no valid coordinates
            if slat == 0 and slon == 0:
                skipped += 1
                continue

            # Property loss is in thousands of dollars in older records
            try:
                loss = float(row.get('loss', 0) or 0) / 1000.0  # → millions
            except Exception:
                loss = 0.0

            rows_to_upsert.append((
                spc_key, yr, mo, dy, event_date, event_time,
                state, ef_rating, fatalities, injuries,
                path_len, path_wid, slat, slon, elat, elon, loss,
            ))
        except Exception as parse_err:
            logger.debug("fetch_historical_spc_tornadoes: parse error on row: %s", parse_err)
            errors += 1

    # Batch upsert
    if rows_to_upsert:
        conn = None
        try:
            initialize_db()
            conn = sqlite3.connect(DB_PATH)
            cursor = conn.cursor()
            cursor.executemany('''
                INSERT OR IGNORE INTO historical_tornadoes
                  (spc_key, year, month, day, event_date, event_time,
                   state, ef_rating, fatalities, injuries,
                   path_length_mi, path_width_yd,
                   start_lat, start_lon, end_lat, end_lon, loss_millions)
                VALUES (?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)
            ''', rows_to_upsert)
            inserted = cursor.rowcount if cursor.rowcount >= 0 else len(rows_to_upsert)
            skipped  += len(rows_to_upsert) - inserted
            conn.commit()
            logger.info("fetch_historical_spc_tornadoes: inserted=%d skipped=%d errors=%d years=%s",
                        inserted, skipped, errors, sorted(year_set))
        except Exception as db_err:
            logger.error("fetch_historical_spc_tornadoes: DB error: %s", db_err)
            return {'status': 'error', 'message': str(db_err),
                    'inserted': inserted, 'skipped': skipped, 'errors': errors}
        finally:
            if conn:
                conn.close()

    return {
        'status': 'success',
        'source_url': used_url,
        'years_fetched': sorted(year_set),
        'inserted': inserted,
        'skipped': skipped,
        'errors': errors,
    }


def get_nws_tornado_reports(date_str):
    """Fetch tornado reports from SPC for a given date and store to spc_reports table."""
    try:
        try:
            target_date = datetime.strptime(date_str, "%Y-%m-%d").date()
        except ValueError:
            logger.warning("Invalid date format for tornado reports: %s", date_str)
            return []

        days_ago = (datetime.now(timezone.utc).date() - target_date).days
        if days_ago > 30:
            logger.info("Skipping SPC reports for %s (older than 30 days)", date_str)
            return []

        yymmdd = target_date.strftime("%y%m%d")
        urls = [
            f"https://www.spc.noaa.gov/climo/reports/{yymmdd}_rpts_torn.csv",
            f"https://www.spc.noaa.gov/climo/reports/{yymmdd}_rpts_raw_torn.csv",
            f"https://origin-west-www-spc.woc.noaa.gov/climo/reports/{yymmdd}_rpts_torn.csv",
        ]
        headers = {"User-Agent": USER_AGENT}

        for url in urls:
            try:
                resp = requests.get(url, headers=headers, timeout=15)
                resp.raise_for_status()
                text = resp.text
            except Exception as e:
                logger.debug("SPC fetch %s: %s", url, e)
                continue

            import csv, io as _csv_io
            # Raw LSR files have a free-text preamble line before the real CSV header.
            # Skip lines until we find one that looks like a CSV header (contains "Time").
            lines = text.splitlines()
            start = 0
            for i, line in enumerate(lines):
                if "Time" in line and ("," in line):
                    start = i
                    break
            clean_text = "\n".join(lines[start:])
            reader = csv.DictReader(_csv_io.StringIO(clean_text))
            reports = []
            for row in reader:
                lat_s = row.get("Lat") or row.get("LAT") or ""
                lon_s = row.get("Lon") or row.get("LON") or ""
                try:
                    lat = float(lat_s)
                    lon = float(lon_s)
                except (ValueError, TypeError):
                    continue
                ef = (row.get("F_Scale") or row.get("EF_Scale") or row.get("Mag") or row.get("EF") or "").strip()
                try:
                    path_len = float(row.get("Length") or row.get("PATH_LEN") or 0 or 0)
                except (ValueError, TypeError):
                    path_len = 0.0
                try:
                    path_wid = float(row.get("Width") or row.get("PATH_WID") or 0 or 0)
                except (ValueError, TypeError):
                    path_wid = 0.0
                try:
                    fatalities = int(row.get("Fat.") or row.get("FATALITIES") or 0 or 0)
                except (ValueError, TypeError):
                    fatalities = 0
                try:
                    injuries = int(row.get("Inj.") or row.get("INJURIES") or 0 or 0)
                except (ValueError, TypeError):
                    injuries = 0
                comment_text = row.get("Comments") or ""
                enriched = _parse_spc_comment(
                    comment_text,
                    existing_ef=ef, existing_fat=fatalities, existing_inj=injuries,
                    existing_path=path_len, existing_width=path_wid,
                )
                reports.append({
                    "id":           row.get("EventID") or row.get("Time", ""),
                    "lat":          lat,
                    "lon":          lon,
                    "time":         row.get("Time") or row.get("TIME") or "",
                    "state":        row.get("State") or row.get("ST") or "",
                    "county":       row.get("County") or row.get("CNTY") or "",
                    "location":     row.get("Location") or row.get("LOC") or "",
                    "ef_rating":    enriched['ef_rating'],
                    "path_length":  enriched['path_length'],
                    "path_width":   enriched['path_width'],
                    "fatalities":   enriched['fatalities'],
                    "injuries":     enriched['injuries'],
                    "comments":     comment_text,
                })

            if reports:
                logger.info("Fetched %d SPC tornado reports for %s", len(reports), date_str)
                _store_spc_reports(date_str, reports)
                return reports

        return []
    except Exception as e:
        logger.error(f"Error fetching SPC tornado reports: {e}")
        return []


def _parse_spc_comment(comment: str, existing_ef: str = '', existing_fat: int = 0, existing_inj: int = 0,
                       existing_path: float = 0.0, existing_width: float = 0.0) -> dict:
    """Extract EF rating, fatalities, injuries, path length, and width from SPC comment text.

    SPC preliminary LSRs often have UNK for EF and 0 for casualties; the survey
    results appear later in the Comments field.  Example patterns:
      "EF-1 tornado with peak winds of 90 mph"   → EF1
      "*** 2 FATAL ***"                           → 2 fatalities
      "*** 3 INJ ***"                             → 3 injuries
      "200 yards wide and 3.5 miles long"         → width 200 yd, path 3.5 mi
    """
    import re as _re
    c = comment or ''

    # EF rating — only override when existing is UNK / empty
    ef = existing_ef if existing_ef and existing_ef not in ('UNK', 'Unknown', '') else ''
    if not ef:
        m = _re.search(r'EF[-\s]?([0-5])', c, _re.IGNORECASE)
        if m:
            ef = f'EF{m.group(1)}'
        else:
            m = _re.search(r'\bF([0-5])\b', c)
            if m:
                ef = f'EF{m.group(1)}'  # legacy F-scale → map to EF

    # Fatalities — sum of explicit markers
    fat = existing_fat
    if fat == 0:
        m = _re.search(r'\*\*\*\s*(\d+)\s*FATAL', c, _re.IGNORECASE)
        if m:
            fat = int(m.group(1))
        else:
            m = _re.search(r'(\d+)\s+(?:people?\s+)?(?:fatalities?|killed|deaths?)', c, _re.IGNORECASE)
            if m:
                fat = int(m.group(1))

    # Injuries
    inj = existing_inj
    if inj == 0:
        m = _re.search(r'\*\*\*\s*(\d+)\s*INJ', c, _re.IGNORECASE)
        if m:
            inj = int(m.group(1))
        else:
            m = _re.search(r'(\d+)\s+(?:people?\s+)?injur', c, _re.IGNORECASE)
            if m:
                inj = int(m.group(1))

    # Path length in miles
    path = existing_path
    if path == 0:
        m = _re.search(r'(\d+\.?\d*)\s*(?:mile|mi)(?:s)?(?:\s+(?:long|path|track))?', c, _re.IGNORECASE)
        if m:
            try:
                path = float(m.group(1))
            except ValueError:
                pass

    # Width in yards
    width = existing_width
    if width == 0:
        m = _re.search(r'(\d+(?:\.\d+)?)\s*(?:yard|yd)(?:s)?', c, _re.IGNORECASE)
        if m:
            try:
                width = float(m.group(1))
            except ValueError:
                pass

    return {'ef_rating': ef, 'fatalities': fat, 'injuries': inj, 'path_length': path, 'path_width': width}


def _store_spc_reports(date_str, reports):
    """Persist SPC tornado reports to the database (skip duplicates)."""
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        for r in reports:
            try:
                cursor.execute('''
                INSERT OR IGNORE INTO spc_reports
                    (report_date, report_time, lat, lon, state, county, ef_rating,
                     path_length_mi, path_width_yd, fatalities, injuries, comments)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ''', (
                    date_str, r.get('time', ''), r['lat'], r['lon'],
                    r.get('state', ''), r.get('county', ''), r.get('ef_rating', ''),
                    r.get('path_length', 0), r.get('path_width', 0),
                    r.get('fatalities', 0), r.get('injuries', 0),
                    r.get('comments', ''),
                ))
            except Exception:
                pass
        conn.commit()
        # Reports that arrive for a window CALM was down for are ground truth it
        # never had a chance to see — label them now, not at scoring time.
        maintenance.stamp(conn)
    except Exception as e:
        logger.debug("_store_spc_reports: %s", e)
    finally:
        if conn:
            conn.close()

def fetch_nws_historical_warnings(date_str):
    """Fetch NWS tornado warnings for a given date via the NWS Alerts API and store to DB."""
    try:
        try:
            target = datetime.strptime(date_str, '%Y-%m-%d').replace(tzinfo=timezone.utc)
        except ValueError:
            logger.warning("fetch_nws_historical_warnings: invalid date %s", date_str)
            return []

        # NWS API supports historical alerts up to ~7 days
        days_ago = (datetime.now(timezone.utc) - target).days
        if days_ago > 7:
            logger.info("fetch_nws_historical_warnings: %s too old for NWS API (>7 days)", date_str)
            return []

        start_iso = target.strftime('%Y-%m-%dT00:00:00Z')
        end_iso   = (target + timedelta(days=1)).strftime('%Y-%m-%dT00:00:00Z')
        url = (
            f"https://api.weather.gov/alerts"
            f"?event=Tornado+Warning&status=actual"
            f"&start={start_iso}&end={end_iso}&limit=500"
        )
        headers = {'User-Agent': USER_AGENT, 'Accept': 'application/geo+json'}
        try:
            resp = requests.get(url, headers=headers, timeout=15)
            resp.raise_for_status()
            data = resp.json()
        except Exception as e:
            logger.warning("fetch_nws_historical_warnings request failed: %s", e)
            return []

        warnings = []
        for feature in data.get('features', []):
            props = feature.get('properties', {})
            geom  = feature.get('geometry') or {}

            alert_id = props.get('@id') or props.get('id', '')
            if not alert_id:
                continue

            # Compute centroid from polygon geometry
            lat, lon = None, None
            coords_flat = []
            if geom.get('type') == 'Polygon' and geom.get('coordinates'):
                coords_flat = geom['coordinates'][0]
            elif geom.get('type') == 'MultiPolygon' and geom.get('coordinates'):
                for ring in geom['coordinates']:
                    coords_flat.extend(ring[0])
            if coords_flat:
                lat = sum(c[1] for c in coords_flat) / len(coords_flat)
                lon = sum(c[0] for c in coords_flat) / len(coords_flat)

            if lat is None or lon is None:
                continue

            area_desc = props.get('areaDesc', '')
            # Extract state abbreviation from areaDesc (e.g. "Jones County, TX; Smith County, TX")
            state = ''
            parts = area_desc.replace(';', ',').split(',')
            for p in reversed(parts):
                p = p.strip()
                if len(p) == 2 and p.isupper():
                    state = p
                    break

            warnings.append({
                'id':          alert_id,
                'event':       props.get('event', 'Tornado Warning'),
                'sent':        props.get('sent', ''),
                'effective':   props.get('effective', ''),
                'expires':     props.get('expires', ''),
                'area_desc':   area_desc,
                'state':       state,
                'lat':         lat,
                'lon':         lon,
                'polygon':     json.dumps(geom.get('coordinates', [])),
                'warning_date': date_str,
            })

        if warnings:
            logger.info("Fetched %d NWS tornado warnings for %s", len(warnings), date_str)
            _store_nws_warnings(warnings)

        return warnings
    except Exception as e:
        logger.error("fetch_nws_historical_warnings: %s", e, exc_info=True)
        return []


def _store_nws_warnings(warnings):
    """Persist NWS tornado warnings to the database (skip duplicates)."""
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        for w in warnings:
            try:
                cursor.execute('''
                INSERT INTO nws_tornado_warnings
                    (id, event, sent, effective, expires, area_desc, state, lat, lon, polygon, warning_date)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                ON CONFLICT(id) DO UPDATE SET
                    expires    = excluded.expires,
                    area_desc  = excluded.area_desc,
                    fetched_at = CURRENT_TIMESTAMP
                ''', (
                    w['id'], w['event'], w.get('sent', ''), w.get('effective', ''),
                    w.get('expires', ''), w.get('area_desc', ''), w.get('state', ''),
                    w['lat'], w['lon'], w.get('polygon', '[]'), w['warning_date'],
                ))
            except Exception:
                pass
        conn.commit()
        maintenance.stamp(conn)
    except Exception as e:
        logger.debug("_store_nws_warnings: %s", e)
    finally:
        if conn:
            conn.close()


def find_closest_tornado(lat, lon, tornado_reports):
    """Find the closest tornado report to the given coordinates."""
    if not tornado_reports:
        return None, float('inf')
        
    closest_report = None
    min_distance = float('inf')
    
    for report in tornado_reports:
        # Extract tornado coordinates
        tornado_lat = report.get('lat')
        tornado_lon = report.get('lon')
        
        if not tornado_lat or not tornado_lon:
            continue
            
        # Calculate distance using Haversine formula
        distance = calculate_distance(lat, lon, tornado_lat, tornado_lon)
        
        if distance < min_distance:
            min_distance = distance
            closest_report = report
    
    return closest_report, min_distance

def calculate_distance(lat1, lon1, lat2, lon2):
    """Calculate the great circle distance between two points on the earth (specified in decimal degrees)"""
    # Convert decimal degrees to radians
    lat1_rad, lon1_rad = math.radians(lat1), math.radians(lon1)
    lat2_rad, lon2_rad = math.radians(lat2), math.radians(lon2)
    
    # Radius of earth in kilometers
    R = 6371
    
    # Haversine formula
    dlon = lon2_rad - lon1_rad
    dlat = lat2_rad - lat1_rad
    a = math.sin(dlat/2)**2 + math.cos(lat1_rad) * math.cos(lat2_rad) * math.sin(dlon/2)**2
    c = 2 * math.atan2(math.sqrt(a), math.sqrt(1-a))
    distance = R * c
    
    return distance

# Initialize app
app = Flask(__name__)


@app.after_request
def _set_security_headers(resp):
    """Baseline browser hardening for every Flask response."""
    resp.headers.setdefault('X-Content-Type-Options', 'nosniff')
    resp.headers.setdefault('X-Frame-Options', 'SAMEORIGIN')
    resp.headers.setdefault('Referrer-Policy', 'strict-origin-when-cross-origin')
    resp.headers.setdefault('Permissions-Policy', 'geolocation=(self), camera=(), microphone=()')
    return resp


def estimates_enabled():
    """True when CALM may publish its own tornado risk estimates.

    The real scorer works from weather ingredients and measured radar features,
    so it needs no trained network (see TornadoAI.uses_network). Only the
    MockTornadoAI fallback, which returns random risks, is withheld.
    """
    return hasattr(tornado_ai, 'uses_network')

# Design preview blueprint (read-only; does not affect any existing routes)
from blueprints.preview_bp import preview_bp, send_push_for_prediction
app.register_blueprint(preview_bp)

# Lightning feed — background GOES GLM satellite poller, serves
# /api/lightning/recent (map overlay) and /api/lightning/near (proximity card)
from blueprints.lightning_bp import lightning_bp, start_lightning_worker
app.register_blueprint(lightning_bp)
start_lightning_worker()

# Mobile (Expo) push blueprint — parallel to Web Push, used by the React Native app.
# Adds /api/push/expo/{register,locate,unregister,health} and exposes
# send_expo_push_for_prediction / send_expo_push_for_alert dispatchers.
from blueprints.expo_push import (
    expo_push_bp,
    send_expo_push_for_prediction,
    send_expo_push_for_alert,
)
app.register_blueprint(expo_push_bp)

# ── Push alert quality filters ─────────────────────────────────────────────────
# Temporal persistence: track the last time each ~55 km grid cell saw a
# High/Extreme prediction and the last time a push was actually sent there.
# Two dicts keyed by (rounded_lat_0.5, rounded_lon_0.5).
_push_cell_first_hit: dict = {}   # cell → timestamp of first scan-cycle hit
_push_cell_last_sent: dict = {}   # cell → timestamp of last push sent
_push_filter_lock = threading.Lock()

_PUSH_SCAN_WINDOW_SEC  = 12 * 60   # 12 min — two 5-min scan cycles for persistence
_PUSH_THROTTLE_SEC     = 30 * 60   # 30 min between pushes per cell
_PUSH_QUIET_START_CDT  = 23        # 11 PM CDT
_PUSH_QUIET_END_CDT    = 6         # 6 AM CDT


def _alert_cell(prediction: dict):
    """Return the ~55 km quantised grid cell for a prediction, or None."""
    lat = prediction.get('lat')
    lon = prediction.get('lon')
    if lat is None or lon is None:
        return None
    return (round(float(lat) * 2) / 2, round(float(lon) * 2) / 2)


def _record_hit_and_check_persistence(prediction: dict) -> bool:
    """Record this scan's High/Extreme hit for the cell.

    Returns True when this is the SECOND consecutive hit within the scan window
    (persistence confirmed — safe to alert).  Returns False on the first hit;
    the cell timestamp is recorded so the next scan can confirm.

    Vrot-override predictions bypass persistence (confirmed radar rotation).
    """
    cell = _alert_cell(prediction)
    if cell is None:
        return False
    if bool(prediction.get('vrot_override')):
        return True  # confirmed rotation — no deferral needed
    now_ts = time.time()
    with _push_filter_lock:
        last_hit = _push_cell_first_hit.get(cell, 0)
        _push_cell_first_hit[cell] = now_ts
        if now_ts - last_hit > _PUSH_SCAN_WINDOW_SEC:
            logger.info(
                "Alert deferred (first hit, awaiting second scan): %s @ cell %s",
                prediction.get('location'), cell,
            )
            return False
        return True  # confirmed second hit


def _should_send_push(prediction: dict, persistence_confirmed: bool) -> bool:
    """Return True when the prediction should generate a push notification.

    Requires:
    - persistence_confirmed (second scan hit or vrot-override)
    - Not in quiet hours (11 PM – 6 AM CDT) unless Extreme or vrot-override
    - No push sent for this cell within the last 30 min (throttle)

    Call _record_hit_and_check_persistence() first; pass its result here.
    This function records _push_cell_last_sent when it returns True.
    """
    if not persistence_confirmed:
        return False
    risk = (prediction.get('risk_level') or '').lower()
    vrot_override = bool(prediction.get('vrot_override'))

    # Quiet hours (11 PM – 6 AM CDT). Extreme and vrot-override bypass.
    now_utc = datetime.now(timezone.utc)
    cdt_hour = (now_utc.hour - 5) % 24
    in_quiet = cdt_hour >= _PUSH_QUIET_START_CDT or cdt_hour < _PUSH_QUIET_END_CDT
    if in_quiet and risk != 'extreme' and not vrot_override:
        logger.debug("Push suppressed (quiet hours %02d CDT): %s", cdt_hour, prediction.get('location'))
        return False

    cell = _alert_cell(prediction)
    if cell is None:
        return False
    now_ts = time.time()
    with _push_filter_lock:
        last_sent = _push_cell_last_sent.get(cell, 0)
        if now_ts - last_sent < _PUSH_THROTTLE_SEC:
            logger.debug(
                "Push throttled (%d min since last): %s",
                int((now_ts - last_sent) / 60), prediction.get('location'),
            )
            return False
        _push_cell_last_sent[cell] = now_ts
        return True


# ── Mobile (Expo) push for new NWS alerts ─────────────────────────────────────
# Track which alert ids we've already dispatched so we don't re-push every
# time /api/weather/alerts is refreshed. Pruned every call.
_pushed_alert_ids: dict[str, float] = {}
_pushed_alert_lock = threading.Lock()
_PUSHED_ALERT_TTL_SEC = 6 * 60 * 60  # 6 hours
_PUSHED_ALERT_EVENTS = {
    'Tornado Warning',
    'Severe Thunderstorm Warning',
    'Flash Flood Warning',
}


def _push_new_nws_alerts(alerts: list) -> None:
    """Dispatch Expo push for newly seen high-severity NWS alerts within 30 mi.

    Only push on Warning-class events (Watches cover too large an area to
    target a 30-mile radius meaningfully). Dedupe by alert id with TTL so a
    cache refresh doesn't trigger duplicate notifications.
    """
    if not alerts:
        return
    now_ts = time.time()
    with _pushed_alert_lock:
        # Prune expired ids
        for k in [k for k, ts in _pushed_alert_ids.items() if now_ts - ts > _PUSHED_ALERT_TTL_SEC]:
            _pushed_alert_ids.pop(k, None)

        for alert in alerts:
            event = alert.get('event') or ''
            if event not in _PUSHED_ALERT_EVENTS:
                continue
            aid = alert.get('id') or ''
            if not aid or aid in _pushed_alert_ids:
                continue
            _pushed_alert_ids[aid] = now_ts
            try:
                # Convert the polygon shape stored in the alert (already
                # [[lat, lon], ...]) into the dispatcher's expected format.
                payload = {
                    'id': aid,
                    'event': event,
                    'area_desc': alert.get('area') or alert.get('areaDesc'),
                    'polygon': alert.get('polygon'),
                    'centroid_lat': alert.get('centroid_lat'),
                    'centroid_lon': alert.get('centroid_lon'),
                }
                sent_n = send_expo_push_for_alert(payload)
                if sent_n:
                    logger.info(
                        "Expo push sent to %d device(s) for NWS %s (%s)",
                        sent_n, event, aid[:32],
                    )
            except Exception as e:
                logger.debug("Expo alert dispatch failed for %s: %s", aid[:32], e)


# Configure app for running behind proxy
app.config['PREFERRED_URL_SCHEME'] = 'https'
app.wsgi_app = ProxyFix(app.wsgi_app, x_for=1, x_proto=1, x_host=1, x_prefix=1)

weather_predictor = WeatherPredictor()
radar_processor = RadarProcessor()

# Set up a mock TornadoAI class for development without model loading
class MockTornadoAI:
    def __init__(self):
        self.model = "mock"  # Use string to emulate having weights
        # Dictionary of clear radar areas (default)
        self.clear_radar_areas = {
            'TX': True,  # All of Texas has clear radar
            'AR': True,  # Little Rock, AR has clear radar
            'OK': True,  # Oklahoma has clear radar
        }
        # We only want Wichita, KS to potentially have activity
        self.active_radar_areas = {
            'Wichita, KS': True
        }
    
    def predict(self, radar_data=None, weather_data=None):
        # Return values should match what the model would return
        # But randomize them a bit to simulate different predictions
        import random
        probability = round(random.uniform(0.5, 0.95), 2)
        severities = ['LOW', 'MODERATE', 'HIGH', 'EXTREME']
        severity = random.choice(severities)
        
        return {
            'status': 'success',
            'probability': probability,
            'severity': severity,
            'confidence': round(random.uniform(0.6, 0.9), 2)
        }
    
    def download_radar_image(self, lat, lon, zoom=8, reflectivity_only=False):
        """Return realistic radar image data based on location"""
        import numpy as np
        
        # Create a base image (all zeros = clear radar)
        radar_image = np.zeros((224, 224, 3))
        
        # Determine if this area should have radar returns based on state boundaries
        is_clear_area = True  # Default to clear
        
        # Check if it's in Texas
        if (29.0 <= lat <= 37.0 and -107.0 <= lon <= -93.0):  # Texas bounds
            is_clear_area = self.clear_radar_areas.get('TX', True)
        # Check if it's in Arkansas
        elif (33.0 <= lat <= 36.5 and -94.0 <= lon <= -89.5):  # Arkansas bounds
            is_clear_area = self.clear_radar_areas.get('AR', True)
        # Check if it's in Oklahoma
        elif (33.5 <= lat <= 37.0 and -103.0 <= lon <= -94.0):  # Oklahoma bounds
            is_clear_area = self.clear_radar_areas.get('OK', True)
        # Check specific locations we want to be active
        elif (37.5 <= lat <= 38.0 and -97.5 <= lon <= -97.0):  # Wichita, KS area
            is_clear_area = False
        
        # If it's not a clear area, add simulated radar returns
        if not is_clear_area:
            # Create random radar returns (green/yellow/red pixels)
            # Higher intensity = more severe weather
            intensity = np.random.rand()
            coverage = np.random.uniform(0.05, 0.3)  # 5-30% of the image has radar returns
            
            # Create random masks for different intensities
            mask = np.random.rand(224, 224) < coverage
            
            # Add green (light) returns
            radar_image[mask, 1] = np.random.uniform(0.5, 0.9)
            
            # Add some yellow (moderate) returns in smaller areas
            moderate_mask = np.random.rand(224, 224) < (coverage * 0.6)
            radar_image[moderate_mask, 0] = np.random.uniform(0.4, 0.7)
            radar_image[moderate_mask, 1] = np.random.uniform(0.4, 0.7)
            
            # Add some red (severe) returns in even smaller areas if high intensity
            if intensity > 0.7:
                severe_mask = np.random.rand(224, 224) < (coverage * 0.3)
                radar_image[severe_mask, 0] = np.random.uniform(0.7, 1.0)
                radar_image[severe_mask, 2] = np.random.uniform(0.0, 0.2)  # Less blue
        
        return radar_image

def generate_test_predictions():
    """Generate test predictions for development purposes."""
    import uuid
    import random
    from datetime import datetime, timezone
    
    # Generate 5 test predictions
    predictions = []
    locations = [
        {'name': 'Oklahoma City, OK', 'lat': 35.4676, 'lon': -97.5164},
        {'name': 'Dallas, TX', 'lat': 32.7767, 'lon': -96.7970},
        {'name': 'Wichita, KS', 'lat': 37.6872, 'lon': -97.3301},
        {'name': 'Lubbock, TX', 'lat': 33.5779, 'lon': -101.8552},
        {'name': 'Little Rock, AR', 'lat': 34.7465, 'lon': -92.2896}
    ]
    
    for location in locations:
        # Get radar image for this location
        radar_image = tornado_ai.download_radar_image(location['lat'], location['lon'])
        
        # Check if radar is clear (no significant echo/returns)
        is_radar_clear = False
        if radar_image is not None and isinstance(radar_image, np.ndarray):
            # Convert to grayscale if it's a color image
            if len(radar_image.shape) == 3 and radar_image.shape[2] == 3:
                grayscale = np.mean(radar_image, axis=2)
            else:
                grayscale = radar_image
                
            # Check if most pixels are very low intensity (clear radar)
            threshold = 0.1  # Adjust as needed based on radar imagery
            clear_percentage = np.mean(grayscale < threshold)
            is_radar_clear = clear_percentage > 0.9
            
        # Skip predictions for areas with clear radar
        if is_radar_clear:
            app.logger.info(f"Skipping model prediction for {location['name']} - radar is clear")
            continue
        
        # Use realistic meteorological values based on location
        if "Wichita, KS" in location['name']:
            # Based on NWS forecast discussion for Wichita - CAPE around 500-600 J/KG
            cape = random.randint(500, 600)
            helicity = random.randint(90, 150)  # Lower helicity for non-tornadic storms
            wind_shear = random.randint(15, 25)  # Moderate wind shear
            risk_level = 'low'  # Actual risk is low based on NWS forecast
            formation_chance = random.randint(20, 35)  # Lower chance for tornado formation
        else:
            # Randomize CAPE, helicity, and wind shear for other locations
            cape = random.choice([400, 900, 1600, 2800, 3500])
            helicity = random.choice([40, 120, 220, 300, 400])
            wind_shear = random.choice([12, 24, 35, 45]) 
            risk_levels = ['low', 'moderate', 'high', 'extreme']
            risk_level = random.choice(risk_levels)
            formation_chance = random.randint(60, 95)
        
        prediction = {
            'id': f"ml-{str(uuid.uuid4())[:8]}",
            'name': f"Model prediction: {location['name']}",
            'risk_level': risk_level,
            'risk': risk_level,
            'formation_chance': formation_chance,
            'chance': formation_chance,
            'direction': 'NE',
            'speed': random.randint(20, 40),
            'cape': cape,
            'helicity': helicity,
            'shear': f"{wind_shear} knots",
            'wind_shear': wind_shear,
            'radar': 'Model analysis',
            'lat': location['lat'],
            'lon': location['lon'],
            'polygon': None,
            'description': f"Model-based tornado prediction with {formation_chance}% probability",
            'nws_alert': False,
            'is_ml_prediction': True,
            'timestamp': datetime.now(timezone.utc).isoformat(),
            'location': location['name'],
            'confidence': random.uniform(0.6, 0.9)
        }
        
        predictions.append(prediction)
    
    return predictions

# Initialize our ML model with a safe fallback
try:
    tornado_ai = TornadoAI()  # Use the real model instead of mock
except Exception as e:
    logger.error(f"Error initializing TornadoAI: {e}")
    tornado_ai = MockTornadoAI()

# Initialize the database
initialize_db()

# Define user agent for API requests
USER_AGENT = 'ExtremeWeatherPredictions/1.0 (https://github.com/username/ExtremeWeatherPredictions)'
ML_SCAN_INTERVAL_SECONDS = int(os.getenv("ML_SCAN_INTERVAL_SECONDS", os.getenv("AI_SCAN_INTERVAL_SECONDS", "900")))
PREDICTIONS_REFRESH_SECONDS = int(os.getenv("PREDICTIONS_REFRESH_SECONDS", "300"))
PREDICTIONS_WARMUP_ENABLED = os.getenv("PREDICTIONS_WARMUP_ENABLED", "true").lower() == "true"
RETRAIN_SCHEDULE_ENABLED = os.getenv("RETRAIN_SCHEDULE_ENABLED", "false").lower() == "true"
RETRAIN_INTERVAL_SECONDS = int(os.getenv("RETRAIN_INTERVAL_SECONDS", "604800"))  # default 7 days
# Minimum corpus size before auto-retrain is allowed to fire.  At ~0.1% tornado
# base rate, 1,000 samples yields ~1 positive example — the model fits noise and
# collapses (observed: 97% → 9.5% accuracy swings).  5,000 samples gives ~5
# positives minimum; 100 confirmed positives is the actual hard floor.
# Override via env var for manual testing: RETRAIN_MIN_SAMPLES=500
RETRAIN_MIN_SAMPLES   = int(os.getenv("RETRAIN_MIN_SAMPLES",   "5000"))
RETRAIN_MIN_POSITIVES = int(os.getenv("RETRAIN_MIN_POSITIVES", "100"))
# Guardrail 1: how many NEW labeled events (since the last successful retrain)
# must accumulate before a retrain fires.  The old logic compared the *cumulative*
# corpus to RETRAIN_MIN_SAMPLES, which latched permanently True once 5,000 total
# events existed — retraining on every cycle into the same stale window.  This is
# a delta, not a running total.
RETRAIN_DELTA_SAMPLES = int(os.getenv("RETRAIN_DELTA_SAMPLES", "1000"))
# Guardrail 3: reject a freshly trained model if its validation accuracy is more
# than this many percentage points BELOW the current live model.  Prevents the
# compounding-collapse pattern (97% → 16% → 9.5%) where each bad retrain overwrote
# a healthier model.  On rejection the previous model is restored from snapshot.
RETRAIN_REJECT_DROP_PCT = float(os.getenv("RETRAIN_REJECT_DROP_PCT", "10.0"))
# How many rollback_<ts>/ model snapshots to retain (older ones are pruned).
# Each snapshot is ~190 MB (the .h5 artifacts), so keep this modest by default.
RETRAIN_SNAPSHOT_KEEP = int(os.getenv("RETRAIN_SNAPSHOT_KEEP", "3"))
FAST_WARNING_SCAN_ENABLED = os.getenv("FAST_WARNING_SCAN_ENABLED", "true").lower() == "true"
FAST_WARNING_BROAD_SCAN_EVERY = int(os.getenv("FAST_WARNING_BROAD_SCAN_EVERY", "2"))
FAST_WARNING_MAX_HOTSPOTS    = int(os.getenv("FAST_WARNING_MAX_HOTSPOTS", "20"))
FAST_WARNING_BG_SLICE        = int(os.getenv("FAST_WARNING_BG_SLICE", "15"))
_SCAN_LOCK_KEY = "calm:scan_lock"
_SCAN_METRICS_KEY = "calm:scan_metrics"


def _is_fast_warning_mode(tor_warning_count: int, svr_warning_count: int) -> bool:
    """Return whether the active-warning fast scan should run."""
    return bool(FAST_WARNING_SCAN_ENABLED and (tor_warning_count > 0 or svr_warning_count > 0))


def _warning_first_pass_areas(tor_warning_centroids, svr_centroids, max_locations: int):
    """Build the warning-first area list used when broad scan is deferred."""
    areas = []
    for lat, lon, name in list(tor_warning_centroids or []) + list(svr_centroids or []):
        if not any(abs(a['lat'] - lat) < 0.5 and abs(a['lon'] - lon) < 0.5 for a in areas):
            areas.append({'name': name, 'lat': lat, 'lon': lon, 'priority': 8})
        if len(areas) >= max_locations:
            break
    return areas


def _cap_fast_warning_hotspots(points_to_scan, max_hotspots: int = None):
    """Cap warning-mode hot spots, keeping NWS-priority points first."""
    max_hotspots = FAST_WARNING_MAX_HOTSPOTS if max_hotspots is None else max_hotspots
    if len(points_to_scan) <= max_hotspots:
        return list(points_to_scan)
    return sorted(
        points_to_scan,
        key=lambda item: (bool(item[3]) if len(item) > 3 else False),
        reverse=True,
    )[:max_hotspots]


def _write_scan_metrics(**updates):
    """Persist small operator-facing scan metrics to Redis."""
    rc = get_redis_client()
    if not rc:
        return
    try:
        current = {}
        raw = rc.get(_SCAN_METRICS_KEY)
        if raw:
            current = json.loads(raw)
        current.update(updates)
        current['updated_at_utc'] = datetime.now(timezone.utc).isoformat()
        rc.set(_SCAN_METRICS_KEY, json.dumps(current), ex=3600)
    except Exception:
        pass


def get_scan_health_status():
    """Return scan timing and lock status for /healthz."""
    import time as _time
    rc = get_redis_client()
    metrics = {}
    lock_owner = None
    lock_ttl_ms = None
    redis_scan_in_progress = False
    if rc:
        try:
            raw = rc.get(_SCAN_METRICS_KEY)
            if raw:
                metrics = json.loads(raw)
        except Exception:
            metrics = {}
        try:
            lock_owner = rc.get(_SCAN_LOCK_KEY)
            lock_ttl_ms = rc.pttl(_SCAN_LOCK_KEY)
        except Exception:
            lock_owner = None
            lock_ttl_ms = None
        try:
            redis_scan_in_progress = bool(rc.exists("calm:scan_in_progress"))
        except Exception:
            redis_scan_in_progress = False

    in_process = _scan_in_progress.is_set()
    started_epoch = _scan_started_at if in_process and _scan_started_at else None
    age_seconds = round(_time.time() - started_epoch, 1) if started_epoch else None
    return {
        'scan_in_progress': bool(in_process or redis_scan_in_progress),
        'in_process_scan': bool(in_process),
        'redis_scan_in_progress': bool(redis_scan_in_progress),
        'scan_age_seconds': age_seconds,
        'scan_started_at_epoch': started_epoch,
        'lock_owner': lock_owner,
        'lock_ttl_ms': lock_ttl_ms,
        'last_scan_phase': metrics.get('phase'),
        'last_scan_started_at_utc': metrics.get('started_at_utc'),
        'last_early_flush_at_utc': metrics.get('early_flush_at_utc'),
        'last_early_flush_elapsed_seconds': metrics.get('early_flush_elapsed_seconds'),
        'last_complete_at_utc': metrics.get('completed_at_utc'),
        'last_complete_elapsed_seconds': metrics.get('complete_elapsed_seconds'),
        'last_prediction_count': metrics.get('prediction_count'),
        'last_ml_count': metrics.get('ml_count'),
        'last_nws_count': metrics.get('nws_count'),
        'last_error': metrics.get('last_error'),
        'updated_at_utc': metrics.get('updated_at_utc'),
    }

def get_tornet_health_status():
    """Return TorNet model load status plus the latest scan-level contribution stats."""
    model_status = {}
    try:
        if tornado_ai is not None and hasattr(tornado_ai, 'get_tornet_status'):
            model_status = tornado_ai.get_tornet_status()
    except Exception as e:
        model_status = {'loaded': False, 'error': str(e)[:120]}

    scan_tornet = {}
    rc = get_redis_client()
    if rc:
        try:
            raw = rc.get(_SCAN_METRICS_KEY)
            if raw:
                metrics = json.loads(raw)
                scan_tornet = metrics.get('tornet') or {}
        except Exception:
            scan_tornet = {}

    return {
        'loaded': bool(model_status.get('loaded')),
        'mode': model_status.get('mode'),
        'artifact': model_status.get('artifact'),
        'providers': model_status.get('providers') or [],
        'val_auc': model_status.get('val_auc'),
        'epochs': model_status.get('epochs'),
        'last_reason': model_status.get('last_reason'),
        'last_error': model_status.get('last_error'),
        'last_success_utc': model_status.get('last_success_utc'),
        'counters': model_status.get('counters') or {},
        'last_scan': scan_tornet,
    }

def _run_prediction_scan():
    """Trigger a full prediction scan and populate the cache.
    This is the ONLY entry point that may start a scan — user HTTP requests
    always read from cache and never call this function directly."""
    import time as _t
    import os as _os
    global _scan_started_at

    # Within-process lock: prevent re-entry if this worker is already scanning
    if _scan_in_progress.is_set():
        scan_age = _t.time() - _scan_started_at
        if scan_age > MAX_SCAN_AGE_S:
            logger.warning("Warmer: clearing stuck in-process scan lock (age=%.0fs)", scan_age)
            _scan_in_progress.clear()
        else:
            logger.info("Warmer: scan already running in this worker (%.0fs) — skipping", scan_age)
            return

    # Cross-process Redis lock: prevent simultaneous scans across uvicorn workers
    rc = get_redis_client()
    _SCAN_LOCK_TTL_MS = (MAX_SCAN_AGE_S + 120) * 1000  # expire after max scan age + 2 min buffer
    worker_id = str(_os.getpid())
    if rc:
        acquired = rc.set(_SCAN_LOCK_KEY, worker_id, nx=True, px=_SCAN_LOCK_TTL_MS)
        if not acquired:
            ttl = rc.pttl(_SCAN_LOCK_KEY)
            logger.info("Warmer: another worker holds scan lock (ttl=%dms) — skipping this cycle", ttl)
            return

    _warmer_context.active = True
    try:
        with app.test_request_context('/api/tornado/predictions?batch=all'):
            get_tornado_predictions()
    finally:
        _warmer_context.active = False
        # Release Redis lock only if we still own it (guard against TTL expiry + re-acquire by another worker)
        if rc:
            try:
                if rc.get(_SCAN_LOCK_KEY) == worker_id:
                    rc.delete(_SCAN_LOCK_KEY)
            except Exception:
                pass


_SVR_TRIGGER_KEY = "calm:svr_trigger"   # Redis flag: new SVR warning detected → scan immediately

WARNING_SCAN_INTERVAL_SECONDS = 180   # model scans while warnings are active
WARNING_CHECK_SECONDS = 120           # NWS checks while warnings or watches are active
NWS_RETRY_SECONDS = 30                # NWS check after a failed one
NWS_REUSE_SECONDS = 15 * 60           # how long the last good NWS answer may stand in
CARRY_COUNT_SECONDS = 270             # carry limits assume about 5 minutes per count

_WARNING_EVENTS = ("Tornado Warning", "Severe Thunderstorm Warning",
                   "Tornado Watch", "Severe Thunderstorm Watch")
# What the scan loop last heard from NWS.
_nws_state = {'data': None, 'at': 0.0, 'failed': False, 'warnings': 0}


def _fetch_scan_alerts():
    """Active NWS alerts for a scan. Returns (geojson, True if it is fresh).

    When NWS does not answer, the last good answer stands in for a while,
    without the alerts that have expired since. Treating a timeout as "no
    warnings" dropped the warnings and slowed the next scan.
    """
    now = time.time()
    try:
        response = requests.get(
            "https://api.weather.gov/alerts/active",
            headers={'User-Agent': USER_AGENT, 'Accept': 'application/geo+json'},
            timeout=10,
        )
        response.raise_for_status()
        data = response.json()
        _nws_state.update(data=data, at=now, failed=False)
    except Exception as e:
        _nws_state['failed'] = True
        data = {'features': []}
        if _nws_state['data'] and now - _nws_state['at'] < NWS_REUSE_SECONDS:
            data = {'features': [f for f in _nws_state['data'].get('features') or []
                                 if not _alert_expired(f, now)]}
        logger.warning("Error fetching weather alerts: %s, using %d alerts from the last good check",
                       e, len(data['features']))
    _nws_state['warnings'] = sum(
        1 for f in data.get('features') or []
        if (f.get('properties') or {}).get('event') in _WARNING_EVENTS
    )
    return data, not _nws_state['failed']


def _alert_expired(feature, now):
    props = feature.get('properties') or {}
    try:
        return datetime.fromisoformat(props.get('ends') or props.get('expires')).timestamp() <= now
    except (TypeError, ValueError):
        return False


def _model_scan_interval(tornado_alerts, svr_warnings):
    """Shortest time between model scans, in seconds."""
    return WARNING_SCAN_INTERVAL_SECONDS if (tornado_alerts or svr_warnings) else ML_SCAN_INTERVAL_SECONDS


def _warmer_sleep_seconds():
    """How long the scan loop waits before checking NWS again."""
    if _nws_state['failed']:
        return NWS_RETRY_SECONDS
    if _nws_state['warnings'] > 0:
        return WARNING_CHECK_SECONDS
    return PREDICTIONS_REFRESH_SECONDS


def _count_carry(carried, previous, now_ts):
    """Count a carried prediction by time, so faster scans do not retire it sooner."""
    last = previous.get('carry_counted_at')
    if last is None or now_ts - last >= CARRY_COUNT_SECONDS:
        carried['carry_count'] = previous.get('carry_count', 0) + 1
        carried['carry_counted_at'] = now_ts


def _prediction_cache_warmer():
    while True:
        try:
            _run_prediction_scan()
        except Exception as e:
            logger.warning("Prediction cache warm failed: %s", e)

        # Check for SVR trigger — if a new severe thunderstorm warning just came in,
        # skip the normal sleep interval and scan again right away.
        rc = get_redis_client()
        triggered = False
        if rc:
            try:
                triggered = bool(rc.getdel(_SVR_TRIGGER_KEY))
            except Exception:
                pass

        if triggered:
            logger.info("SVR trigger detected — skipping sleep, scanning immediately")
        else:
            interval = _warmer_sleep_seconds()
            logger.info("Next NWS check in %ds | active warnings/watches=%d | last check %s",
                        interval, _nws_state['warnings'],
                        'failed' if _nws_state['failed'] else 'ok')
            time.sleep(interval)

VALIDATION_INTERVAL_SECONDS = int(os.getenv("VALIDATION_INTERVAL_SECONDS", str(4 * 60 * 60)))  # 4 hours

def _get_last_retrain_ts():
    """Read the last successful retrain timestamp from the DB (survives restarts)."""
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("SELECT value FROM app_state WHERE key = 'last_retrain_ts'")
        row = cur.fetchone()
        conn.close()
        return float(row[0]) if row else 0.0
    except Exception:
        return 0.0

def _set_last_retrain_ts(ts):
    """Persist the last successful retrain timestamp to the DB."""
    try:
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute("""
            CREATE TABLE IF NOT EXISTS app_state (
                key   TEXT PRIMARY KEY,
                value TEXT NOT NULL
            )
        """)
        cur.execute(
            "INSERT INTO app_state(key,value) VALUES('last_retrain_ts',?) "
            "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
            (str(ts),)
        )
        conn.commit()
        conn.close()
    except Exception as e:
        logger.warning("_set_last_retrain_ts: %s", e)

def _count_labeled_since(ts):
    """Count labeled_events created since the given epoch timestamp.

    Returns (new_total, new_positives).  labeled_events.created_at is stored as
    'YYYY-MM-DD HH:MM:SS' (UTC, SQLite CURRENT_TIMESTAMP), so we convert the epoch
    to that exact string form for a correct lexical comparison.
    """
    conn = None
    try:
        since_str = datetime.fromtimestamp(ts or 0, timezone.utc).strftime('%Y-%m-%d %H:%M:%S')
        conn = sqlite3.connect(DB_PATH)
        cur = conn.cursor()
        cur.execute(
            "SELECT COUNT(*), SUM(CASE WHEN tornado = 1 THEN 1 ELSE 0 END) "
            "FROM labeled_events "
            "WHERE created_at > ? AND (excluded IS NULL OR excluded = 0)",
            (since_str,),
        )
        row = cur.fetchone()
        return (row[0] or 0), (row[1] or 0)
    except Exception as e:
        logger.warning("_count_labeled_since: %s", e)
        return 0, 0
    finally:
        if conn:
            conn.close()

# Model artifact suffixes written by TornadoAI._save_model()/_write_meta() and the
# calibrators.  Snapshot/restore copies exactly these (relative to model_path).
_MODEL_ARTIFACT_SUFFIXES = (
    '_combined.h5', '_radar.h5', '_weather.h5',
    '_scaler.json', '_meta.json', '_temp_scaling.json', '_platt.json',
)

def _get_live_val_acc():
    """Read the current live model's validation_accuracy (percent) from its meta file."""
    try:
        model_path = getattr(tornado_ai, 'model_path', None)
        if not model_path:
            return None
        meta_path = f"{model_path}_meta.json"
        if not os.path.exists(meta_path):
            return None
        with open(meta_path) as f:
            return json.load(f).get('validation_accuracy')
    except Exception as e:
        logger.warning("_get_live_val_acc: %s", e)
        return None

def _prune_old_snapshots(saved_dir, keep=None):
    """Keep only the most recent N rollback_<ts>/ snapshots (lexical == chronological)."""
    try:
        keep = RETRAIN_SNAPSHOT_KEEP if keep is None else keep
        if keep <= 0:
            return
        snaps = sorted(
            d for d in glob.glob(os.path.join(saved_dir, 'rollback_*'))
            if os.path.isdir(d)
        )
        for old in snaps[:-keep]:
            shutil.rmtree(old, ignore_errors=True)
            logger.info("Pruned old model snapshot: %s", old)
    except Exception as e:
        logger.warning("_prune_old_snapshots: %s", e)

def _snapshot_model_artifacts():
    """Copy the current live model artifacts into models/saved/rollback_<ts>/.

    Returns the snapshot dir path, or None on failure.  Called BEFORE a retrain so
    a regressed model can be restored (Guardrail 3) and as the manual undo source.
    """
    try:
        model_path = getattr(tornado_ai, 'model_path', None)
        if not model_path:
            return None
        saved_dir = os.path.dirname(model_path)
        prefix = os.path.basename(model_path)
        stamp = datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%SZ')
        # uuid suffix avoids a same-second dir collision; the fixed-width stamp prefix
        # still preserves lexical == chronological ordering for pruning.
        snap_dir = os.path.join(saved_dir, f'rollback_{stamp}_{uuid.uuid4().hex[:6]}')
        os.makedirs(snap_dir, exist_ok=True)
        copied = 0
        for suffix in _MODEL_ARTIFACT_SUFFIXES:
            src = f"{model_path}{suffix}"
            if os.path.exists(src):
                shutil.copy2(src, os.path.join(snap_dir, f"{prefix}{suffix}"))
                copied += 1
        if copied == 0:
            # Nothing to snapshot (no model on disk yet) — drop the empty dir.
            shutil.rmtree(snap_dir, ignore_errors=True)
            logger.warning("_snapshot_model_artifacts: no artifacts found to snapshot")
            return None
        logger.info("Model snapshot saved to %s (%d artifacts)", snap_dir, copied)
        _prune_old_snapshots(saved_dir)
        return snap_dir
    except Exception as e:
        logger.warning("_snapshot_model_artifacts: %s", e)
        return None

def _restore_model_artifacts(snap_dir):
    """Restore model artifacts from a snapshot dir and reload the in-memory model.

    Used by the Guardrail-3 rejection path and by scripts/rollback_model.py.
    """
    try:
        if not snap_dir or not os.path.isdir(snap_dir):
            logger.error("_restore_model_artifacts: snapshot dir missing: %s", snap_dir)
            return False
        model_path = getattr(tornado_ai, 'model_path', None)
        if not model_path:
            return False
        saved_dir = os.path.dirname(model_path)
        prefix = os.path.basename(model_path)
        # Only restore known model artifacts — never other files that may live in a
        # snapshot dir (e.g. a legacy training_history.json or data dump), which would
        # otherwise clobber live state.
        allowed = {f"{prefix}{suf}" for suf in _MODEL_ARTIFACT_SUFFIXES}
        restored, skipped = 0, []
        for src in glob.glob(os.path.join(snap_dir, '*')):
            name = os.path.basename(src)
            if not os.path.isfile(src):
                continue
            if name not in allowed:
                skipped.append(name)
                continue
            shutil.copy2(src, os.path.join(saved_dir, name))
            restored += 1
        if skipped:
            logger.info("Restore skipped non-artifact files: %s", ", ".join(sorted(skipped)))
        # Reload from disk so the restore takes effect without an app restart.
        if hasattr(tornado_ai, '_load_model'):
            tornado_ai._load_model()
        logger.info("Restored %d artifacts from %s and reloaded model", restored, snap_dir)
        return True
    except Exception as e:
        logger.error("_restore_model_artifacts: %s", e, exc_info=True)
        return False

def _scheduled_retrain_worker():
    """Background worker: validate predictions every 4 hours, retrain every RETRAIN_INTERVAL_SECONDS."""
    if not RETRAIN_SCHEDULE_ENABLED:
        logger.info("Scheduled retrain/validation disabled")
        return

    # Short initial delay so app is fully up before first validation
    time.sleep(30)

    while True:
        try:
            logger.info("Scheduled validation: checking predictions for the past 3 days")
            for days_ago in (1, 2, 3):
                try:
                    validate_predictions(days_ago=days_ago)
                except Exception as ve:
                    logger.warning("Validation error (days_ago=%d): %s", days_ago, ve)

            now = time.time()
            # Read persisted timestamp so restarts don't reset the interval
            last_retrain_ts = _get_last_retrain_ts()
            if (now - last_retrain_ts) >= RETRAIN_INTERVAL_SECONDS:
                if check_if_retraining_needed():
                    logger.info("Scheduled retrain: starting validation-based retrain")
                    # retrain_model_with_validation_data() stamps last_retrain_ts
                    # itself, but only on an accepted (non-rejected) success — so a
                    # rejected/failed retrain no longer advances the cooldown clock.
                    retrain_model_with_validation_data()
                else:
                    logger.info("Scheduled retrain: not needed this cycle")

        except Exception as e:
            logger.warning("Scheduled retrain worker error: %s", e)

        time.sleep(VALIDATION_INTERVAL_SECONDS)

def start_prediction_cache_warmer():
    if not PREDICTIONS_WARMUP_ENABLED:
        logger.info("Prediction cache warmer disabled")
        return
    thread = threading.Thread(target=_prediction_cache_warmer, daemon=True)
    thread.start()

def start_scheduled_retrain():
    if not RETRAIN_SCHEDULE_ENABLED:
        logger.info("Scheduled retrain disabled")
        return
    thread = threading.Thread(target=_scheduled_retrain_worker, daemon=True)
    thread.start()
    logger.info("Scheduled retrain worker started (interval=%s s)", RETRAIN_INTERVAL_SECONDS)


def _hrrr_overlay_prefetch_worker():
    """Pre-generate all HRRR overlay PNGs once per HRRR cycle (~55 min).

    Keeps all five overlays warm in Redis/memory so the first user request
    is near-instant rather than waiting 30-60 s for grid fetch + render.
    Runs as a daemon thread started at app startup.
    """
    time.sleep(90)          # let the server fully initialise first
    while True:
        for var in ('cape', 'helicity', 'shear', 'dewpoint', 'stp'):
            try:
                _build_hrrr_overlay_png(var)
            except Exception as e:
                logger.warning("HRRR overlay prefetch [%s] error: %s", var, e)
        time.sleep(_HRRR_OVERLAY_TTL)


def start_hrrr_overlay_prefetch():
    t = threading.Thread(target=_hrrr_overlay_prefetch_worker, daemon=True)
    t.start()
    logger.info("HRRR overlay prefetch worker started")


def _nws_backfill_worker():
    """Background thread: backfill NWS tornado warnings for the past 7 days on startup,
    then refresh today's warnings every 10 minutes so the API endpoint is always fast."""
    NWS_BACKFILL_MIN_DATE = '2026-03-08'
    import time as _time
    # Initial backfill — run once at startup
    try:
        today_str = datetime.now(timezone.utc).strftime('%Y-%m-%d')
        for i in range(8):  # today + 7 past days
            d = (datetime.now(timezone.utc) - timedelta(days=i)).strftime('%Y-%m-%d')
            if d < NWS_BACKFILL_MIN_DATE:
                break
            try:
                tmp = sqlite3.connect(DB_PATH)
                cur = tmp.cursor()
                cur.execute("SELECT COUNT(*) FROM nws_tornado_warnings WHERE warning_date = ?", (d,))
                cnt = cur.fetchone()[0]
                tmp.close()
            except Exception:
                cnt = 0
            if cnt == 0 or d == today_str:
                fetch_nws_historical_warnings(d)
                _time.sleep(1)  # be polite to api.weather.gov
    except Exception as e:
        logger.warning("NWS backfill startup error: %s", e)

    # Ongoing: refresh today's warnings every 10 minutes
    while True:
        _time.sleep(600)
        try:
            today_str = datetime.now(timezone.utc).strftime('%Y-%m-%d')
            fetch_nws_historical_warnings(today_str)
        except Exception as e:
            logger.warning("NWS today-refresh error: %s", e)

threading.Thread(target=_nws_backfill_worker, daemon=True).start()


def get_coords_from_zipcode(zipcode):
    """Convert zipcode to latitude/longitude using nominatim API."""
    try:
        # Add delay to respect rate limiting but shorten it
        time.sleep(0.5)
        
        # Skip API call if zipcode is not valid
        if not zipcode or not re.match(r'^\d{5}$', zipcode):
            print(f"Invalid zipcode format: {zipcode}")
            return None
            
        headers = {
            'User-Agent': USER_AGENT,
            'Accept': 'application/json',
            'Referer': 'https://github.com/username/ExtremeWeatherPredictions'
        }
        
        # Use a shorter timeout of 3 seconds instead of 5
        response = requests.get(
            "https://nominatim.openstreetmap.org/search",
            headers=headers,
            params={
                "postalcode": zipcode,
                "country": "US",
                "format": "json",
                "addressdetails": 1,
                "limit": 1
            },
            timeout=3
        )
        
        response.raise_for_status()  # Raise an error for bad status codes
        
        data = response.json()
        
        if not data:
            print(f"No results found for zipcode: {zipcode}")
            return None
            
        return {
            "latitude": float(data[0]["lat"]),
            "longitude": float(data[0]["lon"])
        }
        
    except requests.exceptions.Timeout:
        print("Timeout while contacting Nominatim API")
        return None
    except requests.exceptions.RequestException as e:
        print(f"Network error while contacting Nominatim API: {e}")
        return None
    except (KeyError, IndexError, ValueError) as e:
        print(f"Error parsing Nominatim API response: {e}")
        return None
    except Exception as e:
        print(f"Unexpected error getting coordinates for zipcode: {e}")
        return None

def get_nws_gridpoint(lat, lon):
    """Get NWS gridpoint information for the location."""
    try:
        headers = {
            'User-Agent': USER_AGENT,
            'Accept': 'application/geo+json'
        }
        
        # First get the grid endpoint for the location
        url = f"https://api.weather.gov/points/{lat},{lon}"
        response = requests.get(url, headers=headers, timeout=10)
        response.raise_for_status()
        data = response.json()
        
        # Verify the response has the expected structure
        if not data or 'properties' not in data:
            print(f"NWS API response for {lat},{lon} missing expected data structure")
            return None
            
        props = data['properties']
        required_fields = ['gridId', 'gridX', 'gridY', 'forecast', 'forecastHourly']
        
        if not all(field in props for field in required_fields):
            print(f"NWS API response for {lat},{lon} missing required fields")
            return None
        
        return {
            'grid_id': props['gridId'],
            'grid_x': props['gridX'],
            'grid_y': props['gridY'],
            'forecast_url': props['forecast'],
            'hourly_forecast_url': props['forecastHourly']
        }
    except requests.exceptions.HTTPError as e:
        if e.response.status_code == 404:
            print(f"Location {lat},{lon} not covered by NWS API (outside US)")
            return None
        print(f"HTTP error getting NWS gridpoint: {e}")
        return None
    except Exception as e:
        print(f"Error getting NWS gridpoint: {e}")
        return None

def get_nws_forecast(gridpoint, timestamp=None):
    """Get NWS forecast for the specified gridpoint."""
    try:
        if not gridpoint or 'hourly_forecast_url' not in gridpoint:
            print("Invalid gridpoint data provided to get_nws_forecast")
            return None
            
        headers = {
            'User-Agent': USER_AGENT,
            'Accept': 'application/geo+json'
        }
        
        # Use the hourly forecast URL from the gridpoint
        response = requests.get(gridpoint['hourly_forecast_url'], headers=headers, timeout=10)
        response.raise_for_status()
        data = response.json()
        
        # Check if the response has the expected structure
        if not data or 'properties' not in data or 'periods' not in data['properties'] or not data['properties']['periods']:
            print("NWS API response missing expected data structure")
            return None
            
        # If timestamp is provided, find the closest period
        if timestamp:
            # Ensure we have a timezone-aware datetime for comparison
            try:
                # Parse the input timestamp
                if timestamp.endswith('Z'):
                    # UTC time
                    target_time = datetime.fromisoformat(timestamp.replace('Z', '+00:00'))
                elif '+' in timestamp or '-' in timestamp and 'T' in timestamp:
                    # Already has timezone info
                    target_time = datetime.fromisoformat(timestamp)
                else:
                    # Assume local time, add UTC timezone
                    try:
                        target_time = datetime.fromisoformat(timestamp).replace(tzinfo=timezone.utc)
                    except ValueError:
                        # If that fails, try a different format
                        target_time = datetime.strptime(timestamp, "%Y-%m-%dT%H:%M").replace(tzinfo=timezone.utc)
            except Exception as e:
                print(f"Error parsing input timestamp '{timestamp}': {e}")
                target_time = datetime.now(timezone.utc)
                print(f"Using current time instead: {target_time.isoformat()}")
            
            # Find the period closest to the target time
            closest_period = None
            min_diff = timedelta(days=365)
            
            for period in data['properties']['periods']:
                if 'startTime' not in period:
                    continue
                    
                try:
                    # Parse the period startTime with explicit timezone handling
                    period_time_str = period['startTime']
                    
                    # Ensure period_time is timezone aware
                    if period_time_str.endswith('Z'):
                        period_time = datetime.fromisoformat(period_time_str.replace('Z', '+00:00'))
                    elif '+' in period_time_str or '-' in period_time_str and 'T' in period_time_str:
                        # Contains timezone info
                        period_time = datetime.fromisoformat(period_time_str)
                    else:
                        # No timezone info, assume UTC
                        try:
                            period_time = datetime.fromisoformat(period_time_str).replace(tzinfo=timezone.utc)
                        except ValueError:
                            # If parsing fails, try a different format
                            period_time = datetime.strptime(period_time_str, "%Y-%m-%dT%H:%M:%S").replace(tzinfo=timezone.utc)
                    
                    # Both times should now be timezone aware for comparison
                    # Double-check timezone awareness to prevent errors
                    if period_time.tzinfo is None:
                        period_time = period_time.replace(tzinfo=timezone.utc)
                    if target_time.tzinfo is None:
                        target_time = target_time.replace(tzinfo=timezone.utc)
                        
                    # Now we can safely compare
                    diff = abs(period_time - target_time)
                    
                    if diff < min_diff:
                        min_diff = diff
                        closest_period = period
                except Exception as e:
                    print(f"Error comparing datetime for period {period.get('number', 'unknown')}: {e}")
                    continue
            
            # Return the closest period we found, or fallback to the first period
            if closest_period:
                # Sanitize dates in the returned period
                clean_period = sanitize_forecast_period(closest_period)
                return clean_period
            
            # Fallback if we couldn't find a closest period
            if data['properties']['periods']:
                clean_period = sanitize_forecast_period(data['properties']['periods'][0])
                return clean_period
            return None
        
        # Otherwise, return the current forecast (first period)
        if data['properties']['periods']:
            clean_period = sanitize_forecast_period(data['properties']['periods'][0])
            return clean_period
        return None
            
    except requests.exceptions.Timeout:
        print("Timeout while fetching NWS forecast data")
        return None
    except requests.exceptions.HTTPError as e:
        print(f"HTTP error getting NWS forecast: {e}")
        return None
    except Exception as e:
        print(f"Error getting NWS forecast: {e}")
        return None

def sanitize_forecast_period(period):
    """Clean up a forecast period to ensure all fields are valid."""
    if not period:
        return None
        
    # Create a clean copy
    clean_period = period.copy()
    
    # Sanitize the startTime if it exists
    if 'startTime' in clean_period:
        try:
            # Try to parse it to verify it's valid
            if clean_period['startTime'].endswith('Z'):
                datetime.fromisoformat(clean_period['startTime'].replace('Z', '+00:00'))
            else:
                datetime.fromisoformat(clean_period['startTime'])
        except ValueError:
            # Replace invalid startTime with current time
            clean_period['startTime'] = datetime.now(timezone.utc).isoformat()
    
    # Ensure all text fields are strings
    for field in ['detailedForecast', 'shortForecast', 'name', 'windSpeed', 'windDirection']:
        if field in clean_period and clean_period[field] is None:
            clean_period[field] = ""
            
    # Ensure numeric fields are valid
    for field in ['temperature', 'windSpeed']:
        if field in clean_period:
            # Extract numeric value from windSpeed if it's a string
            if field == 'windSpeed' and isinstance(clean_period[field], str):
                try:
                    # Extract digits from string like "10 mph"
                    clean_period[field] = ''.join(filter(str.isdigit, clean_period[field]))
                except:
                    clean_period[field] = "0"
            
            # Make sure temperature is numeric
            if field == 'temperature' and not isinstance(clean_period[field], (int, float)):
                try:
                    clean_period[field] = float(clean_period[field])
                except:
                    clean_period[field] = 70  # Default temperature
    
    return clean_period

# ─── Tornado climatology cache (Nadocast-inspired feature) ───────────────────
# Stores monthly tornado rate per 1° lat/lon cell derived from historical_tornadoes.
# Key: (lat_bin, lon_bin, month)  Value: avg tornadoes per year in that cell+month.
# Used to apply a soft geographic/seasonal base-rate adjustment to model output.
_CLIMO_CACHE: dict = {}
_CLIMO_CACHE_TS: float = 0.0
_CLIMO_CACHE_TTL: float = 6 * 3600  # refresh every 6 hours
_CLIMO_NATIONAL_AVG: float = 0.004   # ~0.4 tornadoes/yr per 1° cell, CONUS average

def _refresh_climo_cache() -> None:
    """Build monthly tornado climatology lookup from historical_tornadoes."""
    global _CLIMO_CACHE, _CLIMO_CACHE_TS
    conn = None
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("SELECT MIN(year), MAX(year) FROM historical_tornadoes")
        row = cursor.fetchone()
        if not row or not row[0]:
            return
        n_years = max(1, (row[1] or row[0]) - row[0] + 1)
        cursor.execute("""
            SELECT ROUND(start_lat) AS lb,
                   ROUND(start_lon) AS lo,
                   CAST(substr(event_date, 6, 2) AS INTEGER) AS mo,
                   COUNT(*) AS cnt
            FROM historical_tornadoes
            WHERE start_lat IS NOT NULL AND start_lon IS NOT NULL
              AND event_date IS NOT NULL AND event_date != ''
            GROUP BY lb, lo, mo
        """)
        cache = {}
        for lb, lo, mo, cnt in cursor.fetchall():
            if lb and lo and mo:
                cache[(int(lb), int(lo), int(mo))] = cnt / n_years
        _CLIMO_CACHE = cache
        import time as _time
        _CLIMO_CACHE_TS = _time.time()
        logger.info("_refresh_climo_cache: loaded %d cells (%d years)", len(cache), n_years)
    except Exception as e:
        logger.warning("_refresh_climo_cache: %s", e)
    finally:
        if conn:
            conn.close()

def _get_climo_prob(lat: float, lon: float, month: int) -> float:
    """Return estimated annual tornado rate for the 1° cell + month.

    0.0 means no tornado on record there, which lowers the score. -1.0 means the
    history table is empty: unknown, so predict() makes no adjustment. (An empty
    table once cut every score nationwide by 22.5%.)
    """
    import time as _time
    global _CLIMO_CACHE_TS
    if not _CLIMO_CACHE or (_time.time() - _CLIMO_CACHE_TS) > _CLIMO_CACHE_TTL:
        _refresh_climo_cache()
    if not _CLIMO_CACHE:
        return -1.0
    return _CLIMO_CACHE.get((round(lat), round(lon), int(month)), 0.0)

# Simple cache for Open-Meteo API to avoid rate limiting
open_meteo_cache = {}
OPEN_METEO_CACHE_DURATION = 30 * 60  # 30 minutes in seconds

def get_open_meteo_data(lat, lon):
    """Get weather data from Open-Meteo free API (CAPE, wind 10m/80m for shear). No API key."""
    max_retries = 2
    retry_delay = 2  # seconds
    
    # Round coordinates to 4 decimal places for cache key
    # This avoids multiple similar cache entries for nearly identical locations
    lat_rounded = round(float(lat), 4)
    lon_rounded = round(float(lon), 4)
    cache_key = f"{lat_rounded},{lon_rounded}"
    
    # Check if we have a cached response that's still valid
    with _open_meteo_lock:
        if cache_key in open_meteo_cache:
            cache_entry = open_meteo_cache[cache_key]
            cache_age = time.time() - cache_entry['timestamp']
            
            # Return cached data if it's still fresh
            if cache_age < OPEN_METEO_CACHE_DURATION:
                print(f"Using cached Open-Meteo data for {cache_key} (age: {int(cache_age/60)} minutes)")
                return cache_entry['data']
            else:
                print(f"Cached Open-Meteo data expired for {cache_key} (age: {int(cache_age/60)} minutes)")
    
    for attempt in range(max_retries + 1):
        try:
            # Open-Meteo provides a completely free weather API with no key requirement
            # Respect rate limits (5000 requests/day, 10 requests/second)
            url = f"https://api.open-meteo.com/v1/forecast?latitude={lat_rounded}&longitude={lon_rounded}&hourly=temperature_2m,relative_humidity_2m,surface_pressure,precipitation_probability,precipitation,weather_code,cloud_cover,wind_speed_10m,wind_direction_10m,wind_speed_80m,wind_direction_80m,cape&temperature_unit=fahrenheit&wind_speed_unit=mph&timezone=auto"
            
            # Increased timeout to help with slower connections
            response = requests.get(url, timeout=15)
            response.raise_for_status()
            
            # Cache the successful response
            data = response.json()
            with _open_meteo_lock:
                open_meteo_cache[cache_key] = {
                    'data': data,
                    'timestamp': time.time()
                }
                _prune_cache(open_meteo_cache, OPEN_METEO_CACHE_MAX_ENTRIES, OPEN_METEO_CACHE_DURATION * 2)
            
            print(f"Cached new Open-Meteo data for {cache_key}")
            return data
            
        except requests.exceptions.Timeout:
            if attempt < max_retries:
                print(f"Timeout getting Open-Meteo data, retrying in {retry_delay} seconds... (Attempt {attempt + 1}/{max_retries + 1})")
                time.sleep(retry_delay)
                retry_delay *= 2  # Exponential backoff
            else:
                print("Failed to get Open-Meteo data after multiple retries")
                return None
                
        except requests.exceptions.HTTPError as e:
            print(f"HTTP error getting Open-Meteo data: {e}")
            
            # If we get a 429 (Too Many Requests) response, wait longer before retrying
            if e.response.status_code == 429 and attempt < max_retries:
                retry_delay = 5 * (attempt + 1)  # Increasing delay for rate limit errors
                print(f"Rate limited (429), retrying in {retry_delay} seconds... (Attempt {attempt + 1}/{max_retries + 1})")
                time.sleep(retry_delay)
            # If it's another server error (5xx), retry with standard backoff
            elif 500 <= e.response.status_code < 600 and attempt < max_retries:
                print(f"Server error, retrying in {retry_delay} seconds... (Attempt {attempt + 1}/{max_retries + 1})")
                time.sleep(retry_delay)
                retry_delay *= 2  # Exponential backoff
            else:
                # Try to return cached data even if it's expired, better than nothing
                with _open_meteo_lock:
                    if cache_key in open_meteo_cache:
                        print(f"Using expired cache for {cache_key} as API request failed")
                        return open_meteo_cache[cache_key]['data']
                return None
                
        except Exception as e:
            print(f"Error getting Open-Meteo data: {e}")
            # Try to return cached data even if it's expired, better than nothing
            with _open_meteo_lock:
                if cache_key in open_meteo_cache:
                    print(f"Using expired cache for {cache_key} as API request failed")
                    return open_meteo_cache[cache_key]['data']
            return None

# Cache for Open-Meteo pressure-level data (for MetPy storm-relative helicity)
open_meteo_pl_cache = {}
OPEN_METEO_PL_CACHE_DURATION = 30 * 60  # 30 minutes

def get_open_meteo_pressure_levels(lat, lon):
    """Fetch pressure-level wind and geopotential height for SRH (MetPy). Wind in m/s.
    Uses dense T/Td levels for accurate MUCAPE. Bypasses cache if cached data lacks dense levels."""
    lat_rounded = round(float(lat), 4)
    lon_rounded = round(float(lon), 4)
    cache_key = f"pl_{lat_rounded},{lon_rounded}"
    _NEG_CACHE_SECS = 300  # 5-minute negative cache for 429/errors
    with _open_meteo_pl_lock:
        if cache_key in open_meteo_pl_cache:
            entry = open_meteo_pl_cache[cache_key]
            age = time.time() - entry['timestamp']
            # Honour negative-cache entries (failed fetches) for 5 min
            if entry.get('error') and age < _NEG_CACHE_SECS:
                return None
            if not entry.get('error') and age < OPEN_METEO_PL_CACHE_DURATION:
                hourly = (entry.get('data') or {}).get('hourly') or {}
                # Require both dense T/Td levels AND 400hPa wind for 0-6km bulk shear
                has_dense_temp = hourly.get('temperature_975hPa') is not None
                has_upper_wind = hourly.get('wind_speed_400hPa') is not None
                if has_dense_temp and has_upper_wind:
                    return entry['data']
                # Cached response has too few levels; refetch
    # Dense T/Td profile for MetPy most_unstable_cape_cin; wind/geopotential through 300hPa for 0-6km bulk shear
    pl_vars = (
        "wind_speed_1000hPa,wind_direction_1000hPa,wind_speed_925hPa,wind_direction_925hPa,"
        "wind_speed_850hPa,wind_direction_850hPa,wind_speed_700hPa,wind_direction_700hPa,"
        "wind_speed_600hPa,wind_direction_600hPa,wind_speed_500hPa,wind_direction_500hPa,"
        "wind_speed_400hPa,wind_direction_400hPa,wind_speed_300hPa,wind_direction_300hPa,"
        "geopotential_height_1000hPa,geopotential_height_925hPa,geopotential_height_850hPa,"
        "geopotential_height_700hPa,geopotential_height_600hPa,geopotential_height_500hPa,"
        "geopotential_height_400hPa,geopotential_height_300hPa,"
        "temperature_1000hPa,temperature_975hPa,temperature_925hPa,temperature_850hPa,"
        "temperature_700hPa,temperature_500hPa,temperature_400hPa,"
        "dew_point_1000hPa,dew_point_975hPa,dew_point_925hPa,dew_point_850hPa,"
        "dew_point_700hPa,dew_point_500hPa,dew_point_400hPa"
    )
    url = (
        f"https://api.open-meteo.com/v1/forecast?latitude={lat_rounded}&longitude={lon_rounded}"
        f"&hourly={pl_vars}&wind_speed_unit=ms&timezone=auto&forecast_days=2"
    )
    try:
        r = requests.get(url, timeout=15)
        r.raise_for_status()
        data = r.json()
        with _open_meteo_pl_lock:
            open_meteo_pl_cache[cache_key] = {'data': data, 'timestamp': time.time()}
            _prune_cache(open_meteo_pl_cache, OPEN_METEO_PL_CACHE_MAX_ENTRIES, OPEN_METEO_PL_CACHE_DURATION * 2)
        return data
    except Exception as e:
        logger.warning("Open-Meteo pressure-level fetch failed (%s), trying reduced levels: %s", cache_key, e)
        # Fallback: reduced URL; still include 600hPa/400hPa wind for 0-6km bulk shear
        pl_vars_reduced = (
            "wind_speed_1000hPa,wind_direction_1000hPa,wind_speed_925hPa,wind_direction_925hPa,"
            "wind_speed_850hPa,wind_direction_850hPa,wind_speed_700hPa,wind_direction_700hPa,"
            "wind_speed_600hPa,wind_direction_600hPa,wind_speed_500hPa,wind_direction_500hPa,"
            "wind_speed_400hPa,wind_direction_400hPa,"
            "geopotential_height_1000hPa,geopotential_height_925hPa,geopotential_height_850hPa,"
            "geopotential_height_700hPa,geopotential_height_600hPa,geopotential_height_500hPa,"
            "geopotential_height_400hPa,"
            "temperature_1000hPa,temperature_925hPa,temperature_850hPa,temperature_700hPa,temperature_500hPa,"
            "dew_point_1000hPa,dew_point_925hPa,dew_point_850hPa,dew_point_700hPa,dew_point_500hPa"
        )
        url2 = (
            f"https://api.open-meteo.com/v1/forecast?latitude={lat_rounded}&longitude={lon_rounded}"
            f"&hourly={pl_vars_reduced}&wind_speed_unit=ms&timezone=auto&forecast_days=2"
        )
        try:
            r2 = requests.get(url2, timeout=15)
            r2.raise_for_status()
            data = r2.json()
            with _open_meteo_pl_lock:
                open_meteo_pl_cache[cache_key] = {'data': data, 'timestamp': time.time()}
                _prune_cache(open_meteo_pl_cache, OPEN_METEO_PL_CACHE_MAX_ENTRIES, OPEN_METEO_PL_CACHE_DURATION * 2)
            return data
        except Exception as e2:
            logger.warning("Open-Meteo pressure-level fallback fetch failed: %s", e2)
            # Negative-cache the failure for 5 min so repeated panel clicks don't re-hammer the API
            with _open_meteo_pl_lock:
                open_meteo_pl_cache[cache_key] = {'data': None, 'timestamp': time.time(), 'error': True}
            return None

# Cache for NWS radar stations (for nearest NEXRAD site lookup)
_nexrad_stations_cache = {'data': None, 'ts': 0}
NEXRAD_STATIONS_TTL = 3600  # 1 hour

def _get_nexrad_stations():
    """Return list of NEXRAD WSR-88D radar stations {id, lat, lon} from NWS API (cached).
    Excludes TDWR (e.g. TMI) so we only use sites with Level III data in AWS/Siphon."""
    global _nexrad_stations_cache
    now = time.time()
    with _nexrad_stations_lock:
        if _nexrad_stations_cache['data'] is None or (now - _nexrad_stations_cache['ts']) > NEXRAD_STATIONS_TTL:
            try:
                r = requests.get(
                    "https://api.weather.gov/radar/stations",
                    headers={"User-Agent": "CALM-Tornado/1.0"},
                    timeout=10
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
                    # Only WSR-88D (NEXRAD) have L3 products in AWS/Siphon; exclude TDWR (e.g. TMI near Miami)
                    stype = props.get('stationType', '')
                    if stype != 'WSR-88D' and not (sid.startswith('K') and len(sid) == 4):
                        continue
                    stations.append({'id': sid, 'lon': float(coords[0]), 'lat': float(coords[1])})
                _nexrad_stations_cache = {'data': stations, 'ts': now}
            except Exception as e:
                logger.warning(f"Failed to fetch NWS radar stations: {e}")
                return []
        return _nexrad_stations_cache['data'] or []


def _haversine_km(lat1, lon1, lat2, lon2):
    """Approximate distance in km between two (lat, lon) points."""
    import math
    R = 6371
    phi1, phi2 = math.radians(lat1), math.radians(lat2)
    dphi = math.radians(lat2 - lat1)
    dlam = math.radians(lon2 - lon1)
    a = math.sin(dphi / 2) ** 2 + math.cos(phi1) * math.cos(phi2) * math.sin(dlam / 2) ** 2
    return R * 2 * math.atan2(math.sqrt(a), math.sqrt(1 - a))


def _get_nearest_nexrad_site(lat, lon):
    """Return nearest NEXRAD WSR-88D site id (e.g. KTBW) for given lat, lon using great-circle distance."""
    sites = _get_nearest_nexrad_sites(lat, lon, 1)
    return sites[0] if sites else None


def _get_nearest_nexrad_sites(lat, lon, n=3):
    """Return up to n nearest NEXRAD WSR-88D site ids, sorted by distance (km)."""
    stations = _get_nexrad_stations()
    if not stations:
        return []
    lat, lon = float(lat), float(lon)
    sorted_stations = sorted(stations, key=lambda s: _haversine_km(lat, lon, s['lat'], s['lon']))
    return [s['id'] for s in sorted_stations[:n]]

def _build_sounding_png(lat, lon):
    """Build a dark-themed Skew-T/Log-P sounding from HRRR (CONUS) or Open-Meteo data.

    Includes: temperature, dewpoint, parcel trace, CAPE/CIN shading, wind barbs,
    LCL marker, and key parameter annotations (CAPE, CIN, LCL, LI).
    """
    cache_key = f"sounding:{round(lat, 3)},{round(lon, 3)}"
    with _image_cache_lock:
        entry = _image_cache.get(cache_key)
        if entry and (time.time() - entry['timestamp']) < SOUNDING_CACHE_TTL:
            return entry['data']
    cached = _redis_image_get(cache_key)
    if cached:
        with _image_cache_lock:
            _image_cache[cache_key] = {'data': cached, 'timestamp': time.time()}
        return cached
    try:
        from metpy.plots import SkewT
        from metpy.calc import (
            wind_components, parcel_profile, cape_cin,
            lcl, lifted_index, dewpoint_from_relative_humidity,
        )
        from metpy.units import units
    except ImportError:
        return None

    # ── build a unified profile dict {p_hpa: (tmp_c, dpt_c, u_ms, v_ms)} ──
    profile_data = {}
    hrrr_prof = _get_hrrr_profile(lat, lon)
    if hrrr_prof:
        for lev, d in hrrr_prof.items():
            profile_data[lev] = (d['tmp_c'], d['dpt_c'], d['ugrd'], d['vgrd'])
    else:
        pl = get_open_meteo_pressure_levels(lat, lon)
        if pl:
            hourly = pl.get('hourly') or {}
            for lev_str in ['1000hPa', '925hPa', '850hPa', '700hPa', '600hPa',
                            '500hPa', '400hPa', '300hPa', '250hPa', '200hPa']:
                p_hpa = int(lev_str.replace('hPa', ''))
                t   = hourly.get(f'temperature_{lev_str}')
                td  = hourly.get(f'dew_point_{lev_str}')
                spd = hourly.get(f'wind_speed_{lev_str}')
                drc = hourly.get(f'wind_direction_{lev_str}')
                if t is None or spd is None or drc is None:
                    continue
                t   = float(t[0]   if isinstance(t,   list) else t)
                td  = float(td[0]  if isinstance(td,  list) else td) if td is not None else t - 10.0
                spd = float(spd[0] if isinstance(spd, list) else spd)
                drc = float(drc[0] if isinstance(drc, list) else drc)
                try:
                    uu, vv = wind_components(spd * units('m/s'), drc * units.degrees)
                    profile_data[p_hpa] = (t, td, float(uu.magnitude), float(vv.magnitude))
                except Exception:
                    continue

    if not profile_data:
        return None

    p_list, T_list, Td_list, u_list, v_list = [], [], [], [], []
    for p_hpa in sorted(profile_data.keys(), reverse=True):
        t, td, uu, vv = profile_data[p_hpa]
        try:
            p_list.append(float(p_hpa))
            T_list.append(float(t))
            Td_list.append(float(td))
            u_list.append(float(uu))
            v_list.append(float(vv))
        except (TypeError, ValueError):
            continue
    if len(p_list) < 3:
        return None

    p  = np.array(p_list)  * units.hPa
    T  = np.array(T_list)  * units.degC
    Td = np.array(Td_list) * units.degC
    u  = np.array(u_list)  * units('m/s')
    v  = np.array(v_list)  * units('m/s')

    # ── dark theme colours ──
    BG       = '#0d1117'
    PANEL_BG = '#131927'
    GRID_CLR = '#1e2a3a'
    TEXT_CLR = '#e2e8f0'
    TEMP_CLR = '#ef4444'   # red
    DEWP_CLR = '#22c55e'   # green
    PRCEL_CL = '#facc15'   # yellow dashed
    CAPE_CLR = '#f97316'   # orange fill
    CIN_CLR  = '#8b5cf6'   # purple fill
    BARB_CLR = '#94a3b8'

    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    import matplotlib.patches as mpatches

    fig = plt.figure(figsize=(9, 9), facecolor=BG)
    skew = SkewT(fig, rotation=45, rect=(0.08, 0.08, 0.78, 0.84))
    ax = skew.ax
    ax.set_facecolor(PANEL_BG)
    for spine in ax.spines.values():
        spine.set_edgecolor(GRID_CLR)

    # Grid lines
    ax.grid(True, color=GRID_CLR, linewidth=0.5, linestyle='-', alpha=0.8)

    # Dry adiabats, moist adiabats, mixing ratio lines (subtle)
    skew.plot_dry_adiabats(colors=GRID_CLR, linewidth=0.4, alpha=0.6)
    skew.plot_moist_adiabats(colors='#1a3a2a', linewidth=0.4, alpha=0.7)
    skew.plot_mixing_lines(colors='#1a2a3a', linewidth=0.4, alpha=0.6)

    # Temperature and dewpoint traces
    skew.plot(p, T,  color=TEMP_CLR, linewidth=2.2, label='Temperature', zorder=5)
    skew.plot(p, Td, color=DEWP_CLR, linewidth=2.2, label='Dewpoint',    zorder=5)

    # Parcel trace + CAPE/CIN shading
    cape_val = cin_val = lcl_p_val = li_val = None
    try:
        parcel_prof = parcel_profile(p, T[0], Td[0])
        skew.plot(p, parcel_prof, color=PRCEL_CL, linewidth=1.6,
                  linestyle='--', label='Parcel', zorder=6)
        skew.shade_cape(p, T, parcel_prof,
                        color=CAPE_CLR, alpha=0.25, zorder=3)
        skew.shade_cin(p, T, Td, parcel_prof,
                       color=CIN_CLR,  alpha=0.35, zorder=3)

        # Scalar indices
        try:
            cape_q, cin_q = cape_cin(p, T, Td, parcel_prof)
            cape_val = float(cape_q.to('J/kg').magnitude)
            cin_val  = float(cin_q.to('J/kg').magnitude)
        except Exception:
            pass
        try:
            lcl_p_q, lcl_t_q = lcl(p[0], T[0], Td[0])
            lcl_p_val = float(lcl_p_q.to('hPa').magnitude)
            # Mark LCL on the sounding
            skew.ax.axhline(lcl_p_val, color='#38bdf8', linewidth=0.8,
                            linestyle=':', alpha=0.8, zorder=4)
            skew.ax.text(49, lcl_p_val + 3, f'LCL {lcl_p_val:.0f} hPa',
                         color='#38bdf8', fontsize=7, ha='right', va='bottom',
                         fontfamily='monospace')
        except Exception:
            pass
        try:
            li_q = lifted_index(p, T, parcel_prof)
            li_val = _scalar(li_q.to('delta_degC'))
        except Exception:
            pass
    except Exception:
        pass

    # Wind barbs (thin out to every other level to avoid clutter)
    try:
        barb_step = max(1, len(p_list) // 12)
        skew.plot_barbs(p[::barb_step], u[::barb_step], v[::barb_step],
                        barbcolor=BARB_CLR, flagcolor=BARB_CLR,
                        linewidth=0.8, sizes={'spacing': 0.2, 'height': 0.35})
    except Exception:
        pass

    # Axis limits and labels
    ax.set_ylim(1050, 150)
    ax.set_xlim(-40, 50)
    ax.set_ylabel('Pressure (hPa)', color=TEXT_CLR, fontsize=9)
    ax.set_xlabel('Temperature (°C)', color=TEXT_CLR, fontsize=9)
    ax.tick_params(colors=TEXT_CLR, labelsize=8)
    ax.yaxis.label.set_color(TEXT_CLR)
    ax.xaxis.label.set_color(TEXT_CLR)

    # Title
    fig.text(0.08, 0.95, f'Skew-T  ·  {lat:.2f}°N, {abs(lon):.2f}°{"W" if lon < 0 else "E"}',
             color=TEXT_CLR, fontsize=11, fontweight='bold', va='top')
    fig.text(0.08, 0.92, 'Source: HRRR analysis  ·  CALM',
             color='#64748b', fontsize=8, va='top')

    # Legend
    legend_handles = [
        mpatches.Patch(color=TEMP_CLR, label='Temperature'),
        mpatches.Patch(color=DEWP_CLR, label='Dewpoint'),
        mpatches.Patch(color=PRCEL_CL, label='Parcel trace'),
        mpatches.Patch(color=CAPE_CLR, alpha=0.5, label='CAPE'),
        mpatches.Patch(color=CIN_CLR,  alpha=0.6, label='CIN'),
    ]
    ax.legend(handles=legend_handles, loc='upper left',
              fontsize=7, facecolor=BG, edgecolor=GRID_CLR,
              labelcolor=TEXT_CLR, framealpha=0.9)

    # Parameter annotation box (top-right)
    param_lines = []
    if cape_val is not None:
        param_lines.append(f'CAPE  {cape_val:>6.0f} J/kg')
    if cin_val is not None:
        param_lines.append(f'CIN   {cin_val:>6.0f} J/kg')
    if lcl_p_val is not None:
        param_lines.append(f'LCL   {lcl_p_val:>6.0f} hPa')
    if li_val is not None:
        param_lines.append(f'LI    {li_val:>+6.1f} °C')
    if param_lines:
        param_text = '\n'.join(param_lines)
        fig.text(0.88, 0.94, param_text,
                 color=TEXT_CLR, fontsize=8, va='top', ha='right',
                 fontfamily='monospace',
                 bbox=dict(boxstyle='round,pad=0.5', facecolor=PANEL_BG,
                           edgecolor=GRID_CLR, alpha=0.95))

    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=150, bbox_inches='tight',
                facecolor=BG, edgecolor='none')
    plt.close(fig)
    buf.seek(0)
    data = buf.getvalue()
    with _image_cache_lock:
        _image_cache[cache_key] = {'data': data, 'timestamp': time.time()}
        _prune_cache(_image_cache, IMAGE_CACHE_MAX_ENTRIES, SOUNDING_CACHE_TTL * 2)
    _redis_image_set(cache_key, data, SOUNDING_CACHE_TTL)
    return data

def _overlay_couplet(ax, couplet, use_cartopy=False):
    """Draw a red circle + caption at the gate-to-gate couplet location.

    `couplet` keys: in_lat, in_lon, out_lat, out_lon, vrot_kt, site.
    When `use_cartopy` is True, transforms are in PlateCarree (lon, lat);
    otherwise axes are already in (lon, lat) data coords.
    """
    try:
        import matplotlib.patches as mpatches
        if not couplet:
            return
        in_lat  = float(couplet.get('in_lat'))
        in_lon  = float(couplet.get('in_lon'))
        out_lat = float(couplet.get('out_lat'))
        out_lon = float(couplet.get('out_lon'))
        mid_lat = (in_lat + out_lat) / 2.0
        mid_lon = (in_lon + out_lon) / 2.0
        vrot_kt = couplet.get('vrot_kt')
        site    = couplet.get('site') or ''
        # ~4 km in degrees (lat: 1° ≈ 111 km; lon shrinks with cos(lat))
        radius_deg_lat = 4.0 / 111.0
        radius_deg_lon = 4.0 / (111.0 * max(0.1, abs(np.cos(np.radians(mid_lat)))))
        plot_kwargs = {}
        text_kwargs = {}
        if use_cartopy:
            try:
                import cartopy.crs as ccrs
                plot_kwargs['transform'] = ccrs.PlateCarree()
                text_kwargs['transform'] = ccrs.PlateCarree()
            except Exception:
                pass
        # Circle encompassing both gates
        ell = mpatches.Ellipse(
            (mid_lon, mid_lat),
            width=2 * radius_deg_lon,
            height=2 * radius_deg_lat,
            fill=False, edgecolor='red', linewidth=2.2, zorder=10,
            **plot_kwargs,
        )
        ax.add_patch(ell)
        # Small dots on each gate
        ax.plot([in_lon], [in_lat], 'o', markersize=6, markerfacecolor='#00ff88',
                markeredgecolor='black', markeredgewidth=0.8, zorder=11, **plot_kwargs)
        ax.plot([out_lon], [out_lat], 'o', markersize=6, markerfacecolor='#ff3355',
                markeredgecolor='black', markeredgewidth=0.8, zorder=11, **plot_kwargs)
        # Caption badge above the circle. Couplets only reach this renderer when
        # MRMS corroborated them (scan-loop gate, 2026-07-31), so say so — the
        # multi-radar cross-check is the reason the ring can be trusted.
        _az02 = couplet.get('az02')
        _corr = f" · MRMS {float(_az02):.3f} s⁻¹" if _az02 is not None else ""
        caption = (f"Vrot {vrot_kt:.0f} kt · {site} · couplet{_corr}" if vrot_kt is not None
                   else f"{site} · couplet{_corr}")
        ax.text(
            mid_lon, mid_lat + radius_deg_lat * 1.6, caption,
            color='white', fontsize=10, fontweight='bold',
            ha='center', va='bottom', zorder=12,
            bbox=dict(facecolor='red', edgecolor='white', boxstyle='round,pad=0.3', alpha=0.9),
            **text_kwargs,
        )
    except Exception as e:
        logger.debug("Couplet overlay failed: %s", e)


def _build_nexrad_l3_png(lat, lon, force=False, couplet=None, return_meta=False):
    """Fetch nearest NEXRAD L3 product (composite reflectivity), plot with MetPy; return PNG bytes or None.

    With `return_meta=True` returns (png, meta) where meta carries the radar
    site and the scan's valid time, so the UI can show it in the user's own
    timezone instead of only the UTC stamp burned into the image.
    """
    def _ret(png, meta=None):
        return (png, meta) if return_meta else png

    # Resolve the nearest radar up-front (fast — in-memory station cache) so
    # we can key the image cache by SITE, not lat/lon. A single WSR-88D
    # covers a ~230 km radius, so every click under that radar produces the
    # same radar PNG. The old round(lat,3) ≈ 110 m key meant every click
    # re-hit S3 and re-rendered matplotlib (≈10–15 s cold).
    sites_to_try = _get_nearest_nexrad_sites(lat, lon, 3)
    if not sites_to_try:
        logger.warning("NEXRAD: no nearest site found for %.4f, %.4f", lat, lon)
        return _ret(None)
    primary_site = sites_to_try[0]
    # Couplet annotations are point-specific so they stay keyed by lat/lon.
    if couplet:
        cache_key = f"nexrad:{primary_site}:couplet:{round(lat,3)},{round(lon,3)}"
        force = True
    else:
        cache_key = f"nexrad:site:{primary_site}"
    if not force:
        with _image_cache_lock:
            entry = _image_cache.get(cache_key)
            if entry and (time.time() - entry['timestamp']) < NEXRAD_CACHE_TTL:
                return _ret(entry['data'], entry.get('meta'))
        cached = _redis_image_get(cache_key)
        if cached:
            with _image_cache_lock:
                _image_cache[cache_key] = {'data': cached, 'timestamp': time.time(), 'meta': _redis_imgmeta_get(cache_key)}
            return _ret(cached, _redis_imgmeta_get(cache_key))
    try:
        from metpy.io import Level3File
        from metpy.calc import azimuth_range_to_lat_lon
        from metpy.plots import colortables
        from metpy.units import units
    except ImportError:
        return _ret(None)
    try:
        from datetime import datetime, timezone, timedelta
        now = datetime.now(timezone.utc)
    except Exception:
        return _ret(None)
    l3 = None
    for site_id in sites_to_try:
        site_3 = site_id if len(site_id) == 3 else (site_id[1:] if site_id.startswith('K') else site_id[:3])
        site_4 = site_id if len(site_id) == 4 else ('K' + site_3 if len(site_3) == 3 else site_3)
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
            bucket = 'unidata-nexrad-level3'
            # Key format: {STATION}_{PRODUCT}_{YEAR}_{MONTH}_{DAY}_{HOUR}_{MINUTE}_{SECOND}
            # NEXRAD L3 scans ~every 4 min; list by hour to get the latest scan (not first 100 of day).
            site_4 = site_id if len(site_id) == 4 else ('K' + site_3 if len(site_3) == 3 else site_3)
            objs = []
            for product in ('N0B', 'N0Q'):
                for station in (site_3, site_4):
                    if not station:
                        continue
                    # List last 4 hours so we get the most recent scan (S3 ingestion can lag a few min)
                    for delta_h in range(0, 5):
                        t = now - timedelta(hours=delta_h)
                        y, m, d, h = t.year, t.month, t.day, t.hour
                        prefix = f'{station}_{product}_{y}_{m:02d}_{d:02d}_{h:02d}_'
                        try:
                            pag = s3.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=50)
                            objs.extend(pag.get('Contents') or [])
                        except Exception:
                            pass
                if not objs:
                    continue
                try:
                    latest = max(objs, key=lambda x: x['Key'])
                    key = latest['Key']
                    body = s3.get_object(Bucket=bucket, Key=key)['Body'].read()
                    l3 = Level3File(io.BytesIO(body))
                    break
                except Exception as s3e:
                    logger.debug("NEXRAD S3 get %s: %s", product, s3e)
                    objs = []
                    continue
                break
            if l3 is None:
                # Fallback: list by day in case hour prefix returns nothing (e.g. station down)
                today = (now.year, now.month, now.day)
                yesterday = (now - timedelta(days=1)).year, (now - timedelta(days=1)).month, (now - timedelta(days=1)).day
                for product in ('N0B', 'N0Q'):
                    for station in (site_3, site_4):
                        if not station or l3 is not None:
                            continue
                        for (y, m, d) in (today, yesterday):
                            prefix = f'{station}_{product}_{y}_{m:02d}_{d:02d}_'
                            try:
                                pag = s3.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=200)
                                objs = pag.get('Contents') or []
                                while pag.get('NextContinuationToken') and len(objs) < 500:
                                    pag = s3.list_objects_v2(Bucket=bucket, Prefix=prefix, MaxKeys=200, ContinuationToken=pag['NextContinuationToken'])
                                    objs.extend(pag.get('Contents') or [])
                                if objs:
                                    latest = max(objs, key=lambda x: x['Key'])
                                    key = latest['Key']
                                    body = s3.get_object(Bucket=bucket, Key=key)['Body'].read()
                                    l3 = Level3File(io.BytesIO(body))
                                    break
                            except Exception:
                                pass
                    if l3 is not None:
                        break
        except Exception as aws_e:
            logger.debug("NEXRAD AWS fallback: %s", aws_e)
        # Fallback: Siphon THREDDS Radar Server
        if l3 is None:
            try:
                from siphon.radarserver import get_radarserver_datasets, RadarServer
                ds = get_radarserver_datasets('http://thredds.ucar.edu/thredds/')
                if 'NEXRAD Level III Radar from IDD' in ds:
                    url = ds['NEXRAD Level III Radar from IDD'].follow().catalog_url
                    rs = RadarServer(url)
                    start = now - timedelta(minutes=30)
                    for var in ('N0B', 'N0Q'):
                        for query in (
                            rs.query().stations(site_3).time_range(start, now).variables(var),
                            rs.query().stations(site_3).time(now).variables(var),
                        ):
                            if not rs.validate_query(query):
                                continue
                            try:
                                catalog = rs.get_catalog(query)
                            except Exception:
                                continue
                            if not catalog.datasets:
                                continue
                            try:
                                first_ds = catalog.datasets.filter_time_nearest(now)
                            except Exception:
                                first_ds = list(catalog.datasets.values())[0]
                            access_url = (getattr(first_ds, 'access_urls', None) or {}).get('HTTPServer')
                            if access_url:
                                resp = requests.get(access_url, timeout=15)
                                resp.raise_for_status()
                                l3 = Level3File(io.BytesIO(resp.content))
                                break
                        if l3 is not None:
                            break
            except Exception as siphon_e:
                logger.debug("NEXRAD Siphon fallback: %s", siphon_e)
        if l3 is not None:
            break
    if l3 is None:
        logger.warning("NEXRAD: no L3 product for sites %s (tried AWS S3 and Siphon, N0B/N0Q)", [s if len(s)==3 else (s[1:] if s.startswith('K') else s[:3]) for s in sites_to_try])
        return _ret(None)
    if not getattr(l3, 'sym_block', None) or not l3.sym_block:
        return _ret(None)
    # Follow MetPy NEXRAD Level 3 example: https://unidata.github.io/MetPy/latest/examples/formats/NEXRAD_Level_3_File.html
    f = l3
    datadict = f.sym_block[0][0]
    data = f.map_data(datadict['data'])
    az = units.Quantity(np.array(datadict['start_az'] + [datadict['end_az'][-1]]), 'degrees')
    rng = units.Quantity(np.linspace(0, f.max_range, data.shape[-1] + 1), 'kilometers')
    cent_lon = f.lon
    cent_lat = f.lat
    xlocs, ylocs = azimuth_range_to_lat_lon(az, rng, cent_lon, cent_lat)
    xlocs_np = np.asarray(xlocs, dtype=float)
    ylocs_np = np.asarray(ylocs, dtype=float)
    # Cache reflectivity and lat/lon grids for radar-pattern analysis and zoom
    with _image_cache_lock:
        if not hasattr(_build_nexrad_l3_png, '_reflectivity_cache'):
            _build_nexrad_l3_png._reflectivity_cache = {}
        _build_nexrad_l3_png._reflectivity_cache[cache_key] = {
            'data': np.array(data), 'site_id': site_id, 'ts': time.time(),
            'xlocs': xlocs_np, 'ylocs': ylocs_np,
        }
        # ~25-30 MB per entry (super-res N0B data + two float64 coord grids),
        # keyed per detection lat/lon. This had NO eviction path at all: the
        # readers checked TTL but nothing ever deleted, so it grew for the
        # process lifetime and was the largest single memory consumer.
        _prune_cache(_build_nexrad_l3_png._reflectivity_cache,
                     REFLECTIVITY_CACHE_MAX_ENTRIES, NEXRAD_CACHE_TTL, ts_key='ts')
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    data_masked = np.ma.array(data)
    data_masked[np.isnan(data_masked)] = np.ma.masked
    norm, cmap = colortables.get_with_steps('NWSStormClearReflectivity', -20, 0.5)
    # Center the view on the clicked location (lon, lat), not the radar site
    half = 0.5  # degree radius -> 1 deg x 1 deg box around click
    view_lon_min, view_lon_max = lon - half, lon + half
    view_lat_min, view_lat_max = lat - half, lat + half
    # Scan valid-time, hoisted out of the plotting try/except: it is needed for
    # the response metadata even when the cartopy path raises and we fall back.
    _prod_time = (getattr(f, 'metadata', None) or {}).get('prod_time')
    try:
        # MetPy returns prod_time as a NAIVE datetime that is UTC. Emitting it
        # without an offset makes JS `new Date()` read it as LOCAL time, so the
        # displayed age would be wrong by the viewer's UTC offset. Mark it.
        if _prod_time is not None:
            _scan_iso = _prod_time.isoformat()
            if not (_scan_iso.endswith('Z') or '+' in _scan_iso[10:] or _scan_iso[10:].count('-') > 0):
                _scan_iso += 'Z'
        else:
            _scan_iso = None
    except Exception:
        _scan_iso = None

    try:
        import cartopy.crs as ccrs
        from metpy.plots import add_timestamp
        from utils.map_features import us_counties
        fig = plt.figure(figsize=(10, 10), facecolor='none')
        crs = ccrs.LambertConformal(central_longitude=lon, central_latitude=lat)
        ax = fig.add_subplot(1, 1, 1, projection=crs)
        ax.set_facecolor('none')
        ax.add_feature(us_counties(), linewidth=0.5)
        ax.pcolormesh(xlocs, ylocs, data_masked, norm=norm, cmap=cmap, transform=ccrs.PlateCarree())
        ax.set_extent([view_lon_min, view_lon_max, view_lat_min, view_lat_max], crs=ccrs.PlateCarree())
        ax.set_aspect('equal', 'datalim')
        prod_time = (getattr(f, 'metadata', None) or {}).get('prod_time')
        if prod_time is not None:
            add_timestamp(ax, prod_time, y=0.02, high_contrast=True)
        ax.set_title(f'NEXRAD L3 Base Reflectivity - {site_id} (centered on click)')
        if couplet:
            _overlay_couplet(ax, couplet, use_cartopy=True)
    except Exception as _e:
        fig, ax = plt.subplots(figsize=(10, 10), facecolor='none')
        ax.set_facecolor('none')
        ax.pcolormesh(xlocs, ylocs, data_masked, norm=norm, cmap=cmap)
        ax.set_xlim(view_lon_min, view_lon_max)
        ax.set_ylim(view_lat_min, view_lat_max)
        ax.set_aspect('equal')
        ax.set_xlabel('Longitude')
        ax.set_ylabel('Latitude')
        ax.set_title(f'NEXRAD L3 Base Reflectivity - {site_id} (centered on click)')
        if couplet:
            _overlay_couplet(ax, couplet, use_cartopy=False)
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=150, bbox_inches='tight', pad_inches=0.1, transparent=True)
    plt.close(fig)
    buf.seek(0)
    data = buf.getvalue()
    _ref_meta = {
        'site': site_id,
        'scan_time': _scan_iso,
        'product': 'reflectivity',
    }
    if not couplet:
        with _image_cache_lock:
            _image_cache[cache_key] = {'data': data, 'timestamp': time.time(), 'meta': _ref_meta}
            _prune_cache(_image_cache, IMAGE_CACHE_MAX_ENTRIES, NEXRAD_CACHE_TTL * 2)
        _redis_image_set(cache_key, data, NEXRAD_CACHE_TTL)
        _redis_imgmeta_set(cache_key, _ref_meta, NEXRAD_CACHE_TTL)
    return _ret(data, _ref_meta)


def _build_nexrad_srv_png(lat, lon, force=False, couplet=None,
                          preloaded_bytes=None, preloaded_site=None,
                          return_meta=False):
    """Fetch nearest NEXRAD L3 velocity (N0S/N0U/N0V), plot with MetPy NWSVelocity colormap.
    Returns PNG bytes or None. Green = toward radar (inbound); red = away (outbound).

    Only N0S (product code 56) is storm-relative; N0U/N0V are base velocity with
    the storm's motion still in it. With `return_meta=True` this returns
    (png, meta) where meta names the product actually served, so callers can
    label it honestly instead of assuming SRV.

    When `preloaded_bytes` and `preloaded_site` are provided (from compute_vrot's
    already-fetched SRV data), skip the second independent NEXRAD fetch entirely.
    This guarantees the couplet ring is drawn on the same site's data that was
    used for detection — preventing the ring from appearing on the wrong radar image.
    """
    def _ret(png, meta=None):
        return (png, meta) if return_meta else png

    try:
        from metpy.io import Level3File
        from metpy.calc import azimuth_range_to_lat_lon
        from metpy.plots import colortables
        from metpy.units import units
    except ImportError:
        return _ret(None)
    from utils.nexrad_fetcher import fetch_nexrad_l3_bytes, get_nearest_nexrad_sites
    sites_to_try = get_nearest_nexrad_sites(lat, lon, 3)
    if not sites_to_try:
        logger.warning("NEXRAD SRV: no nearest site found for %.4f, %.4f", lat, lon)
        return _ret(None)
    primary_site = preloaded_site or sites_to_try[0]
    # Site-based cache: one WSR-88D covers ~230 km, so all clicks under the
    # same radar share the same reflectivity PNG. Couplet overlays are per-click.
    if couplet:
        cache_key = f"nexrad_srv:{primary_site}:couplet:{round(lat,3)},{round(lon,3)}"
        force = True
    else:
        cache_key = f"nexrad_srv:site:{primary_site}"
    if not force:
        with _image_cache_lock:
            entry = _image_cache.get(cache_key)
            if entry and (time.time() - entry['timestamp']) < NEXRAD_CACHE_TTL:
                return _ret(entry['data'], entry.get('meta'))
        cached = _redis_image_get(cache_key)
        if cached:
            cached_meta = _redis_imgmeta_get(cache_key)
            with _image_cache_lock:
                _image_cache[cache_key] = {'data': cached, 'timestamp': time.time(),
                                           'meta': cached_meta}
            return _ret(cached, cached_meta)
    try:
        from datetime import datetime, timezone
        now = datetime.now(timezone.utc)
    except Exception:
        return _ret(None)

    l3 = None
    site_id = None
    # Use pre-fetched bytes when available (same data used for couplet detection)
    if preloaded_bytes and preloaded_site:
        try:
            l3 = Level3File(io.BytesIO(preloaded_bytes))
            site_id = preloaded_site
        except Exception as e:
            logger.debug("NEXRAD SRV: preloaded parse failed for %s: %s", preloaded_site, e)
    if l3 is None:
        for product in ('N0S', 'N0U', 'N0V'):
            body, found_site = fetch_nexrad_l3_bytes(sites_to_try, product, now)
            if body:
                try:
                    l3 = Level3File(io.BytesIO(body))
                    site_id = found_site
                    break
                except Exception as e:
                    logger.debug("NEXRAD SRV parse %s/%s: %s", found_site, product, e)

    if l3 is None:
        logger.warning("NEXRAD SRV: no data for sites %s (tried N0S/N0U/N0V)", sites_to_try)
        return _ret(None)
    if not getattr(l3, 'sym_block', None) or not l3.sym_block:
        return _ret(None)

    f = l3
    datadict = f.sym_block[0][0]
    data = f.map_data(datadict['data'])
    az = units.Quantity(np.array(datadict['start_az'] + [datadict['end_az'][-1]]), 'degrees')
    rng = units.Quantity(np.linspace(0, f.max_range, data.shape[-1] + 1), 'kilometers')
    cent_lon = f.lon
    cent_lat = f.lat
    xlocs, ylocs = azimuth_range_to_lat_lon(az, rng, cent_lon, cent_lat)

    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    data_masked = np.ma.array(data)
    data_masked[np.isnan(data_masked)] = np.ma.masked
    # The norm must be symmetric about zero and span the product's units:
    # N0S (SRM, product code 56) decodes in knots (±64 kt data levels);
    # N0U/N0V (codes 99/27) decode in m/s. NWSVelocity has 15 colors, so
    # get_with_steps spans start..start+15*step — an off-center span (the old
    # -30.0, 1.0 covered only -30..-15) saturates every gate one color and
    # hides the inbound/outbound couplet dipole.
    _prod_code = getattr(getattr(f, 'prod_desc', None), 'prod_code', None)
    _vmax = 75.0 if _prod_code == 56 else 40.0
    try:
        norm, cmap = colortables.get_with_steps('NWSVelocity', -_vmax, (2.0 * _vmax) / 15.0)
    except Exception:
        # Fallback if NWSVelocity table unavailable
        norm = None
        cmap = 'bwr'

    half = 0.5
    view_lon_min, view_lon_max = lon - half, lon + half
    view_lat_min, view_lat_max = lat - half, lat + half
    # Title reflects an ACTUAL detected couplet — not a hardcoded label. The old
    # title always read "(gate-to-gate couplet = TVS)" on every SRV image, implying
    # a detection that usually had not happened. Only label it when a couplet dict
    # (with a real Vrot) was passed in from compute_vrot.
    # Name the product we ACTUALLY got. The fallback chain is N0S -> N0U -> N0V,
    # but only N0S (code 56) is storm-relative; N0U/N0V are base velocity with the
    # storm's motion still in it. Titling every one of them "Storm-Relative
    # Velocity" told users a couplet was storm-relative when it was not — the same
    # SRV-vs-base confusion that already bit the model side. _prod_code is the
    # same value the colormap scaling above keys on, so the two can't disagree.
    _prod_time = (getattr(f, 'metadata', None) or {}).get('prod_time')
    try:
        # MetPy returns prod_time as a NAIVE datetime that is UTC. Emitting it
        # without an offset makes JS `new Date()` read it as LOCAL time, so the
        # displayed age would be wrong by the viewer's UTC offset. Mark it.
        if _prod_time is not None:
            _scan_iso = _prod_time.isoformat()
            if not (_scan_iso.endswith('Z') or '+' in _scan_iso[10:] or _scan_iso[10:].count('-') > 0):
                _scan_iso += 'Z'
        else:
            _scan_iso = None
    except Exception:
        _scan_iso = None

    _is_srv = _prod_code == 56
    _prod_label = 'Storm-Relative Velocity' if _is_srv else 'Base Velocity (storm motion not removed)'
    _srv_meta = {
        'scan_time':      _scan_iso,
        'product':        {56: 'N0S', 99: 'N0U', 27: 'N0V'}.get(_prod_code, 'unknown'),
        'product_code':   _prod_code,
        'storm_relative': bool(_is_srv),
        'label':          'SRV' if _is_srv else 'Base Velocity',
        'site':           site_id,
    }
    if couplet and couplet.get('vrot_kt'):
        _srv_title = (f'{_prod_label} — {site_id} '
                      f'(gate-to-gate couplet · Vrot {float(couplet["vrot_kt"]):.0f} kt)')
    else:
        _srv_title = f'{_prod_label} — {site_id}'
    try:
        import cartopy.crs as ccrs
        from metpy.plots import add_timestamp
        from utils.map_features import us_counties
        fig = plt.figure(figsize=(10, 10), facecolor='none')
        crs = ccrs.LambertConformal(central_longitude=lon, central_latitude=lat)
        ax = fig.add_subplot(1, 1, 1, projection=crs)
        ax.set_facecolor('none')
        ax.add_feature(us_counties(), linewidth=0.5)
        kwargs = {'norm': norm, 'cmap': cmap, 'transform': ccrs.PlateCarree()}
        if norm is None:
            kwargs['vmin'] = -_vmax
            kwargs['vmax'] = _vmax
        ax.pcolormesh(xlocs, ylocs, data_masked, **kwargs)
        ax.set_extent([view_lon_min, view_lon_max, view_lat_min, view_lat_max], crs=ccrs.PlateCarree())
        ax.set_aspect('equal', 'datalim')
        prod_time = (getattr(f, 'metadata', None) or {}).get('prod_time')
        if prod_time is not None:
            add_timestamp(ax, prod_time, y=0.02, high_contrast=True)
        ax.set_title(_srv_title)
        if couplet:
            _overlay_couplet(ax, couplet, use_cartopy=True)
    except Exception:
        fig, ax = plt.subplots(figsize=(10, 10), facecolor='none')
        ax.set_facecolor('none')
        kwargs = {'norm': norm, 'cmap': cmap}
        if norm is None:
            kwargs['vmin'] = -_vmax
            kwargs['vmax'] = _vmax
        ax.pcolormesh(xlocs, ylocs, data_masked, **kwargs)
        ax.set_xlim(view_lon_min, view_lon_max)
        ax.set_ylim(view_lat_min, view_lat_max)
        ax.set_aspect('equal')
        ax.set_xlabel('Longitude')
        ax.set_ylabel('Latitude')
        ax.set_title(_srv_title)
        if couplet:
            _overlay_couplet(ax, couplet, use_cartopy=False)

    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=150, bbox_inches='tight', pad_inches=0.1, transparent=True)
    plt.close(fig)
    buf.seek(0)
    png_data = buf.getvalue()
    if not couplet:
        with _image_cache_lock:
            _image_cache[cache_key] = {'data': png_data, 'timestamp': time.time(),
                                       'meta': _srv_meta}
            _prune_cache(_image_cache, IMAGE_CACHE_MAX_ENTRIES, NEXRAD_CACHE_TTL * 2)
        _redis_image_set(cache_key, png_data, NEXRAD_CACHE_TTL)
        _redis_imgmeta_set(cache_key, _srv_meta, NEXRAD_CACHE_TTL)
    return _ret(png_data, _srv_meta)


def _get_nexrad_reflectivity_array(lat, lon):
    """Return 2D reflectivity array, site_id, and optionally xlocs, ylocs for radar-pattern analysis.
    Uses cache from last _build_nexrad_l3_png for this location, or builds PNG to populate it."""
    cache_key = f"nexrad:{round(lat, 3)},{round(lon, 3)}"
    with _image_cache_lock:
        cache = getattr(_build_nexrad_l3_png, '_reflectivity_cache', {})
        entry = cache.get(cache_key)
        if entry and (time.time() - entry['ts']) < NEXRAD_CACHE_TTL:
            return entry['data'], entry.get('site_id'), entry.get('xlocs'), entry.get('ylocs')
    _build_nexrad_l3_png(lat, lon)
    with _image_cache_lock:
        cache = getattr(_build_nexrad_l3_png, '_reflectivity_cache', {})
        entry = cache.get(cache_key)
        if entry:
            return entry['data'], entry.get('site_id'), entry.get('xlocs'), entry.get('ylocs')
    return None, None, None, None


def _build_nexrad_zoom_png(lat, lon, center_lat, center_lon, half_deg=0.2):
    """Build a zoomed NEXRAD L3 image centered on (center_lat, center_lon). Uses cached data from last full build."""
    cache_key = f"nexrad:{round(lat, 3)},{round(lon, 3)}"
    with _image_cache_lock:
        cache = getattr(_build_nexrad_l3_png, '_reflectivity_cache', {})
        entry = cache.get(cache_key)
        if not entry or (time.time() - entry['ts']) >= NEXRAD_CACHE_TTL:
            return None
        data = entry['data']
        xlocs = entry.get('xlocs')
        ylocs = entry.get('ylocs')
        site_id = entry.get('site_id', '')
    if xlocs is None or ylocs is None:
        return None
    try:
        from metpy.plots import colortables
    except ImportError:
        return None
    data_masked = np.ma.array(data)
    data_masked[np.isnan(data_masked)] = np.ma.masked
    norm, cmap = colortables.get_with_steps('NWSStormClearReflectivity', -20, 0.5)
    view_lon_min = center_lon - half_deg
    view_lon_max = center_lon + half_deg
    view_lat_min = center_lat - half_deg
    view_lat_max = center_lat + half_deg
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    try:
        import cartopy.crs as ccrs
        from metpy.plots import add_timestamp
        from utils.map_features import us_counties
        fig = plt.figure(figsize=(6, 6), facecolor='none')
        crs = ccrs.LambertConformal(central_longitude=center_lon, central_latitude=center_lat)
        ax = fig.add_subplot(1, 1, 1, projection=crs)
        ax.set_facecolor('none')
        ax.add_feature(us_counties(), linewidth=0.3)
        ax.pcolormesh(xlocs, ylocs, data_masked, norm=norm, cmap=cmap, transform=ccrs.PlateCarree())
        ax.set_extent([view_lon_min, view_lon_max, view_lat_min, view_lat_max], crs=ccrs.PlateCarree())
        ax.set_aspect('equal', 'datalim')
        ax.set_title(f'NEXRAD zoom — hook/TVS area ({site_id})')
    except Exception:
        fig, ax = plt.subplots(figsize=(6, 6), facecolor='none')
        ax.set_facecolor('none')
        ax.pcolormesh(xlocs, ylocs, data_masked, norm=norm, cmap=cmap)
        ax.set_xlim(view_lon_min, view_lon_max)
        ax.set_ylim(view_lat_min, view_lat_max)
        ax.set_aspect('equal')
        ax.set_title(f'NEXRAD zoom — hook/TVS area ({site_id})')
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=120, bbox_inches='tight', pad_inches=0.05)
    plt.close(fig)
    buf.seek(0)
    return buf.getvalue()


def _build_hodograph_png(lat, lon):
    """Build wind hodograph from HRRR (CONUS) or Open-Meteo pressure-level data.
    Uses all available wind levels and interpolates u,v by height for a smooth curve.
    Adds: height-based line coloring (blue low -> red high), Bunkers storm motion marker (red square),
    and 0-6 km AGL SRH polygon (light blue fill)."""
    cache_key = f"hodo:{round(lat, 3)},{round(lon, 3)}"
    with _image_cache_lock:
        entry = _image_cache.get(cache_key)
        if entry and (time.time() - entry['timestamp']) < HODOGRAPH_CACHE_TTL:
            return entry['data']
    cached = _redis_image_get(cache_key)
    if cached:
        with _image_cache_lock:
            _image_cache[cache_key] = {'data': cached, 'timestamp': time.time()}
        return cached
    try:
        from metpy.plots import Hodograph
        from metpy.calc import wind_components
        from metpy.units import units
    except ImportError:
        return None

    p_list, h_list, u_list, v_list = [], [], [], []

    hrrr_prof = _get_hrrr_profile(lat, lon)
    if hrrr_prof:
        for lev in sorted(hrrr_prof.keys(), reverse=True):
            d = hrrr_prof[lev]
            p_list.append(lev)
            h_list.append(float(d['hgt_m']))
            u_list.append(float(d['ugrd']))
            v_list.append(float(d['vgrd']))
    else:
        # Non-CONUS fallback: Open-Meteo
        pl = get_open_meteo_pressure_levels(lat, lon)
        if not pl:
            return None
        hourly = pl.get('hourly') or {}
        hi = _open_meteo_current_hour_index(hourly)
        for lev_str in ['1000hPa', '925hPa', '850hPa', '700hPa', '600hPa', '500hPa', '400hPa', '300hPa']:
            ght = hourly.get(f'geopotential_height_{lev_str}')
            spd = hourly.get(f'wind_speed_{lev_str}')
            drc = hourly.get(f'wind_direction_{lev_str}')
            if ght is None or spd is None or drc is None:
                continue
            ght = (ght[hi] if isinstance(ght, list) and hi < len(ght) else ght)
            spd = (spd[hi] if isinstance(spd, list) and hi < len(spd) else spd)
            drc = (drc[hi] if isinstance(drc, list) and hi < len(drc) else drc)
            try:
                p_list.append(int(lev_str.replace('hPa', '')))
                h_list.append(float(ght))
                speed = float(spd) * units('m/s')
                direction = float(drc) * units.degrees
                u, v = wind_components(speed, direction)
                u_list.append(float(u.magnitude))
                v_list.append(float(v.magnitude))
            except (TypeError, ValueError):
                continue
    if len(u_list) < 2:
        return None
    h_arr = np.array(h_list)
    u_arr = np.array(u_list)
    v_arr = np.array(v_list)
    p_arr = np.array(p_list)
    order = np.argsort(h_arr)
    h_arr = h_arr[order]
    u_arr = u_arr[order]
    v_arr = v_arr[order]
    p_arr = p_arr[order]
    ref_msl = float(h_arr.min())
    h_agl = h_arr - ref_msl
    p_arr_u = p_arr * units.hPa
    h_arr_u = np.array(h_agl) * units.meter
    u_arr_u = u_arr * units('m/s')
    v_arr_u = v_arr * units('m/s')
    storm_u, storm_v = _bunkers_storm_motion(p_arr_u, h_arr_u, u_arr_u, v_arr_u)
    storm_u_val = float(storm_u.magnitude) if hasattr(storm_u, 'magnitude') else float(storm_u)
    storm_v_val = float(storm_v.magnitude) if hasattr(storm_v, 'magnitude') else float(storm_v)
    h_min, h_max = float(h_arr.min()), float(h_arr.max())
    n_pts = max(50, int((h_max - h_min) / 200) + 1)
    h_fine = np.linspace(h_min, h_max, n_pts)
    u_fine = np.interp(h_fine, h_arr, u_arr)
    v_fine = np.interp(h_fine, h_arr, v_arr)
    agl_fine = h_fine - ref_msl
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    from matplotlib.collections import LineCollection
    fig, ax = plt.subplots(figsize=(8, 8), constrained_layout=True)
    hodo = Hodograph(ax, component_range=80)
    hodo.add_grid(increment=20)
    ax = hodo.ax
    # SRH polygon (0-6 km AGL): storm motion -> hodograph points (AGL <= 6 km) -> back to storm motion
    idx_6km = agl_fine <= 6000
    if np.any(idx_6km):
        u_6 = u_fine[idx_6km]
        v_6 = v_fine[idx_6km]
        poly_verts = [(storm_u_val, storm_v_val)] + list(zip(u_6, v_6)) + [(storm_u_val, storm_v_val)]
        ax.fill([p[0] for p in poly_verts], [p[1] for p in poly_verts],
                facecolor='lightskyblue', alpha=0.35, edgecolor='none', zorder=0)
    # Hodograph line colored by height (AGL) — blue (low) to red (high)
    points = np.array([u_fine, v_fine]).T.reshape(-1, 1, 2)
    segments = np.concatenate([points[:-1], points[1:]], axis=1)
    lc = LineCollection(segments, array=agl_fine[:-1], cmap='coolwarm', linewidth=2.5,
                        norm=plt.Normalize(vmin=0, vmax=max(1, min(6000, float(agl_fine.max())))))
    ax.add_collection(lc)
    # Storm motion marker (Bunkers right-mover)
    ax.plot(storm_u_val, storm_v_val, 's', color='red', markersize=10, markeredgecolor='white',
            markeredgewidth=1.5, zorder=5, label='Storm motion')
    # Surface/low-level wind marker
    ax.plot(u_fine[0], v_fine[0], 'o', color='darkred', markersize=6, markeredgecolor='white',
            markeredgewidth=1, zorder=4, label='Surface')
    ax.set_title(f'Hodograph - {lat:.2f}, {lon:.2f}', pad=10)
    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=150, bbox_inches='tight')
    plt.close(fig)
    buf.seek(0)
    data = buf.getvalue()
    with _image_cache_lock:
        _image_cache[cache_key] = {'data': data, 'timestamp': time.time()}
        _prune_cache(_image_cache, IMAGE_CACHE_MAX_ENTRIES, HODOGRAPH_CACHE_TTL * 2)
    _redis_image_set(cache_key, data, HODOGRAPH_CACHE_TTL)
    return data

def _build_indices_png(lat, lon):
    """Build severe weather indices infographic (CAPE, helicity, shear, sig tornado, SCP) for lat, lon."""
    cache_key = f"indices:{round(lat, 3)},{round(lon, 3)}"
    with _image_cache_lock:
        entry = _image_cache.get(cache_key)
        if entry and (time.time() - entry['timestamp']) < INDICES_CACHE_TTL:
            return entry['data']
    try:
        weather_data = get_weather_data(lat, lon)
        _, _, metrics = convert_weather_conditions_to_severity(weather_data)
    except Exception as e:
        logger.warning(f"Indices infographic: failed to get metrics: {e}")
        return None
    import matplotlib
    matplotlib.use('Agg')
    import matplotlib.pyplot as plt
    fig, ax = plt.subplots(figsize=(8, 5))
    ax.axis('off')
    ax.set_xlim(0, 1)
    ax.set_ylim(0, 1)
    cape = metrics.get('cape', 0)
    cape_src = (metrics.get('cape_source') or 'estimate').capitalize()
    helicity = metrics.get('helicity', 0)
    shear = metrics.get('wind_shear', 0)
    sig_tor = metrics.get('significant_tornado')
    scp = metrics.get('supercell_composite')
    quality = (metrics.get('indices_quality') or 'low').capitalize()
    shear_06 = metrics.get('shear_06_km_knots')
    lines = [
        f"CAPE: {cape} J/kg ({cape_src})",
        f"0-3 km SRH: {helicity} m^2/s^2",
        f"0-6 km shear: {shear_06} kt" if shear_06 is not None else f"Wind shear: {shear} knots",
        f"Confidence: {quality}",
    ]
    if metrics.get('srh_01_km_m2_s2') is not None:
        lines.append(f"0-1 km SRH: {metrics['srh_01_km_m2_s2']} m^2/s^2")
    if metrics.get('shear_03_km_knots') is not None or metrics.get('shear_01_km_knots') is not None:
        extra = []
        if metrics.get('shear_03_km_knots') is not None:
            extra.append(f"0-3 km: {metrics['shear_03_km_knots']} kt")
        if metrics.get('shear_01_km_knots') is not None:
            extra.append(f"0-1 km: {metrics['shear_01_km_knots']} kt")
        if extra:
            lines.append("Shear " + ", ".join(extra))
    if sig_tor is not None:
        lines.append(f"Sig. tornado (MetPy): {sig_tor:.2f}")
    if scp is not None:
        lines.append(f"Supercell composite: {scp:.2f}")
    y = 0.92
    for line in lines:
        ax.text(0.5, y, line, fontsize=12, family='monospace', ha='center')
        y -= 0.12
    ax.text(0.5, 0.04, f"{lat:.2f}, {lon:.2f}", fontsize=10, ha='center', color='gray')
    fig.tight_layout()
    buf = io.BytesIO()
    fig.savefig(buf, format='png', dpi=120, bbox_inches='tight')
    plt.close(fig)
    buf.seek(0)
    data = buf.getvalue()
    with _image_cache_lock:
        _image_cache[cache_key] = {'data': data, 'timestamp': time.time()}
        _prune_cache(_image_cache, IMAGE_CACHE_MAX_ENTRIES, INDICES_CACHE_TTL * 2)
    return data

def _open_meteo_current_hour_index(hourly: dict) -> int:
    """Return the index in Open-Meteo hourly['time'] closest to the current UTC time.

    Open-Meteo returns hourly arrays starting from midnight of the local day
    (timezone=auto), so index 0 is always midnight — not the current hour.
    Parsing the 'time' array and finding the nearest entry gives us the
    actual current atmospheric snapshot rather than the midnight or peak value.
    Falls back to 0 if the time array is missing or unparseable.
    """
    times = hourly.get('time') or []
    if not times:
        return 0
    now = datetime.now(timezone.utc)
    best_idx = 0
    best_diff = None
    for i, t in enumerate(times):
        try:
            if isinstance(t, str):
                # Open-Meteo format: "2026-03-04T14:00" (no seconds, no tz)
                dt = datetime.fromisoformat(t)
                if dt.tzinfo is None:
                    dt = dt.replace(tzinfo=timezone.utc)
            else:
                continue
            diff = abs((dt - now).total_seconds())
            if best_diff is None or diff < best_diff:
                best_diff = diff
                best_idx = i
        except (ValueError, TypeError):
            continue
    return best_idx


def _bunkers_storm_motion(p_arr, h_arr, u_arr, v_arr):
    """Estimate right-mover storm motion using the Bunkers (2000) method via MetPy.
    Returns (storm_u, storm_v) as MetPy m/s quantities, or (0, 0) on failure.
    Using the right-mover is standard for SPC SRH and STP calculations."""
    try:
        from metpy.calc import bunkers_storm_motion
        from metpy.units import units
        rm, _lm, _mean = bunkers_storm_motion(p_arr, u_arr, v_arr, h_arr)
        return rm[0], rm[1]
    except Exception:
        try:
            from metpy.units import units
        except ImportError:
            return 0, 0
        return 0 * units('m/s'), 0 * units('m/s')


def _compute_srh_from_open_meteo_pl(pl_data):
    """Compute 0-3 km storm-relative helicity (m^2/s^2) from Open-Meteo pressure-level data using MetPy.
    Uses Bunkers right-mover storm motion (same method as SPC) instead of a stationary storm."""
    try:
        from metpy.calc import wind_components, storm_relative_helicity
        from metpy.units import units
    except ImportError:
        return None
    hourly = (pl_data or {}).get('hourly') or {}
    hi = _open_meteo_current_hour_index(hourly)
    # Include 600hPa for better resolution in the 0-3km layer; 400hPa for Bunkers mean-wind computation
    levels = ['1000hPa', '925hPa', '850hPa', '700hPa', '600hPa', '500hPa', '400hPa']
    height_msl = []
    pressures = []
    u_list = []
    v_list = []
    for lev in levels:
        ght = hourly.get(f'geopotential_height_{lev}')
        spd = hourly.get(f'wind_speed_{lev}')
        drc = hourly.get(f'wind_direction_{lev}')
        if ght is None or spd is None or drc is None:
            continue
        ght = (ght[hi] if isinstance(ght, list) and hi < len(ght) else ght)
        spd = (spd[hi] if isinstance(spd, list) and hi < len(spd) else spd)
        drc = (drc[hi] if isinstance(drc, list) and hi < len(drc) else drc)
        if ght is None or spd is None or drc is None:
            continue
        try:
            ght = float(ght)
            spd = float(spd)
            drc = float(drc)
            p_hpa = int(lev.replace('hPa', ''))
        except (TypeError, ValueError):
            continue
        height_msl.append(ght)
        pressures.append(p_hpa)
        speed = spd * units('m/s')
        direction = drc * units.degrees
        u, v = wind_components(speed, direction)
        u_list.append(float(u.magnitude))
        v_list.append(float(v.magnitude))
    if len(height_msl) < 2:
        return None
    ref = min(height_msl)
    height_agl = [max(0, h - ref) for h in height_msl]
    h = np.array(height_agl) * units.meter
    p_arr = np.array(pressures) * units.hPa
    u = np.array(u_list) * units('m/s')
    v = np.array(v_list) * units('m/s')
    # Bunkers right-mover storm motion (same method SPC uses for SRH)
    storm_u, storm_v = _bunkers_storm_motion(p_arr, h, u, v)
    depth = 3000 * units.meter  # 0-3 km SRH
    try:
        _pos, _neg, total = storm_relative_helicity(h, u, v, depth, bottom=0 * units.meter,
                                                    storm_u=storm_u, storm_v=storm_v)
    except ValueError:
        return None  # bound outside height range when data doesn't cover 0-3 km
    val = float(total.magnitude)
    return max(0, min(500, int(round(val))))  # 500 m²/s² is an extreme upper bound for real 0-3km SRH


def _compute_bulk_shear_from_open_meteo_pl(pl_data):
    """Compute 0-6 km, 0-3 km, and 0-1 km bulk shear (knots) from Open-Meteo pressure-level wind using MetPy bulk_shear.
    Returns dict with shear_06_km_knots, shear_03_km_knots, shear_01_km_knots (or None for missing).
    Use 0-6 km as the primary deep-layer shear for supercell/organized storm potential."""
    try:
        from metpy.calc import wind_components, bulk_shear
        from metpy.units import units
    except ImportError:
        return None
    hourly = (pl_data or {}).get('hourly') or {}
    hi = _open_meteo_current_hour_index(hourly)
    # Include 600hPa (~4.2km) and 400hPa (~7km) so the profile extends above 6km AGL,
    # allowing MetPy bulk_shear(depth=6000m) to interpolate correctly.
    levels = ['1000hPa', '925hPa', '850hPa', '700hPa', '600hPa', '500hPa', '400hPa', '300hPa']
    pressures = []
    height_msl = []
    u_list, v_list = [], []
    for lev in levels:
        ght = hourly.get(f'geopotential_height_{lev}')
        spd = hourly.get(f'wind_speed_{lev}')
        drc = hourly.get(f'wind_direction_{lev}')
        if ght is None or spd is None or drc is None:
            continue
        ght = (ght[hi] if isinstance(ght, list) and hi < len(ght) else ght)
        spd = (spd[hi] if isinstance(spd, list) and hi < len(spd) else spd)
        drc = (drc[hi] if isinstance(drc, list) and hi < len(drc) else drc)
        try:
            p_hpa = int(lev.replace('hPa', ''))
            pressures.append(p_hpa)
            height_msl.append(float(ght))
            speed = float(spd) * units('m/s')
            direction = float(drc) * units.degrees
            u, v = wind_components(speed, direction)
            u_list.append(float(u.magnitude))
            v_list.append(float(v.magnitude))
        except (TypeError, ValueError):
            continue
    if len(pressures) < 2:
        return None
    ref = min(height_msl)
    height_agl = [max(0, h - ref) for h in height_msl]
    p_arr = np.array(pressures) * units.hPa
    h_arr = np.array(height_agl) * units.meter
    u_arr = np.array(u_list) * units('m/s')
    v_arr = np.array(v_list) * units('m/s')
    out = {}
    for depth_m, key in [(6000, 'shear_06_km_knots'), (3000, 'shear_03_km_knots'), (1000, 'shear_01_km_knots')]:
        try:
            u_shr, v_shr = bulk_shear(p_arr, u_arr, v_arr, height=h_arr, bottom=0 * units.meter, depth=depth_m * units.meter)
            mag = np.sqrt(float(u_shr.magnitude)**2 + float(v_shr.magnitude)**2) * units('m/s')
            knots = float(mag.to('knots').magnitude) if hasattr(mag, 'to') else float(mag.magnitude) * 1.94384
            out[key] = round(max(0, min(200, knots)), 1)
        except (ValueError, Exception):
            pass
    return out if out else None


# Pressure levels used for CAPE (dense profile for MetPy most_unstable_cape_cin); high to low
_CAPE_PL_LEVELS = [
    '1000hPa', '975hPa', '950hPa', '925hPa', '900hPa', '850hPa', '800hPa',
    '700hPa', '600hPa', '500hPa', '400hPa', '300hPa'
]


def _compute_mucape_from_open_meteo_pl(pl_data):
    """Compute most-unstable CAPE and CIN (J/kg) from Open-Meteo pressure-level T/Td
    using MetPy most_unstable_cape_cin. Uses a dense vertical profile (12 levels) for
    accurate integration and the hourly index closest to the current UTC time.
    Levels with a missing dew point are SKIPPED — the old Td=T fill treated them as
    saturated, which inflated MUCAPE badly when it hit the parcel source level.
    Returns (mucape, mucin) tuple, or None on failure."""
    try:
        from metpy.calc import most_unstable_cape_cin
        from metpy.units import units
    except ImportError:
        return None
    hourly = (pl_data or {}).get('hourly') or {}
    hi = _open_meteo_current_hour_index(hourly)
    levels = _CAPE_PL_LEVELS
    pressures, T_list, Td_list = [], [], []
    for lev in levels:
        t = hourly.get(f'temperature_{lev}')
        td = hourly.get(f'dew_point_{lev}')
        if t is None:
            continue
        t = (t[hi] if isinstance(t, list) and hi < len(t) else t) if isinstance(t, list) else t
        td = (td[hi] if isinstance(td, list) and hi < len(td) else td) if isinstance(td, list) else td
        if t is None or td is None:
            continue
        try:
            p_hpa = int(lev.replace('hPa', ''))
            pressures.append(p_hpa)
            T_list.append(float(t))
            Td_list.append(float(td))
        except (TypeError, ValueError):
            continue
    if len(pressures) < 3:
        return None
    p_arr = np.array(pressures) * units.hPa
    T_arr = np.array(T_list) * units.degC
    Td_arr = np.array(Td_list) * units.degC
    try:
        mucape, mucin = most_unstable_cape_cin(p_arr, T_arr, Td_arr)
        cape_val = max(0, min(6000, int(round(float(mucape.magnitude)))))
        cin_val = max(-1000.0, min(0.0, round(float(mucin.magnitude), 1)))
        return cape_val, cin_val
    except Exception:
        return None


def _compute_sbcape_from_open_meteo_pl(pl_data):
    """Compute surface-based CAPE (J/kg) from Open-Meteo pressure-level using MetPy.
    Uses dense profile (same levels as MUCAPE). Uses the hourly index closest to
    the current UTC time for nowcasting accuracy. Levels missing a dew point are
    skipped (the old Td=T fill fabricated a saturated parcel when the bottom
    level lacked Td). Returns None on failure."""
    try:
        from metpy.calc import surface_based_cape_cin
        from metpy.units import units
    except ImportError:
        return None
    hourly = (pl_data or {}).get('hourly') or {}
    hi = _open_meteo_current_hour_index(hourly)
    levels = _CAPE_PL_LEVELS
    pressures, T_list, Td_list = [], [], []
    for lev in levels:
        t = hourly.get(f'temperature_{lev}')
        td = hourly.get(f'dew_point_{lev}')
        if t is None:
            continue
        t = (t[hi] if isinstance(t, list) and hi < len(t) else t) if isinstance(t, list) else t
        td = (td[hi] if isinstance(td, list) and hi < len(td) else td) if isinstance(td, list) else td
        if t is None or td is None:
            continue
        try:
            p_hpa = int(lev.replace('hPa', ''))
            pressures.append(p_hpa)
            T_list.append(float(t))
            Td_list.append(float(td))
        except (TypeError, ValueError):
            continue
    if len(pressures) < 3:
        return None
    p_arr = np.array(pressures) * units.hPa
    T_arr = np.array(T_list) * units.degC
    Td_arr = np.array(Td_list) * units.degC
    try:
        sbcape, _ = surface_based_cape_cin(p_arr, T_arr, Td_arr)
        return max(0, min(6000, int(round(float(sbcape.magnitude)))))
    except Exception:
        return None


def _scalar(quantity):
    """Plain float from a MetPy result. Several MetPy indices return a 1-item
    array, and NumPy no longer lets float() unwrap those."""
    return float(np.ravel(quantity.magnitude)[0])


def _compute_sig_tornado_from_pl(pl_data, open_meteo_main, cape_jkg):
    """Compute significant tornado parameter (MetPy) when we have pressure-level and surface data.

    cape_jkg must be SURFACE-BASED CAPE — MetPy significant_tornado() is the
    fixed-layer STP, defined with SBCAPE and the surface-based LCL. Callers
    should only fall back to MUCAPE when SBCAPE is unavailable (it inflates
    STP for elevated/nocturnal storms)."""
    try:
        from metpy.calc import (
            wind_components, storm_relative_helicity, bulk_shear,
            lcl, significant_tornado, dewpoint_from_relative_humidity
        )
        from metpy.units import units
    except ImportError:
        return None
    hourly_pl = (pl_data or {}).get('hourly') or {}
    hourly_sfc = (open_meteo_main or {}).get('hourly') or {}
    hi = _open_meteo_current_hour_index(hourly_pl)
    hi_sfc = _open_meteo_current_hour_index(hourly_sfc)
    # Extended levels: 600hPa for 0-1km SRH resolution, 400hPa for 6km bulk shear + Bunkers mean wind
    levels = ['1000hPa', '925hPa', '850hPa', '700hPa', '600hPa', '500hPa', '400hPa']
    pressures = []
    height_msl = []
    u_list, v_list = [], []
    for lev in levels:
        ght = hourly_pl.get(f'geopotential_height_{lev}')
        spd = hourly_pl.get(f'wind_speed_{lev}')
        drc = hourly_pl.get(f'wind_direction_{lev}')
        if ght is None or spd is None or drc is None:
            continue
        ght = (ght[hi] if isinstance(ght, list) and hi < len(ght) else ght)
        spd = (spd[hi] if isinstance(spd, list) and hi < len(spd) else spd)
        drc = (drc[hi] if isinstance(drc, list) and hi < len(drc) else drc)
        try:
            p_hpa = int(lev.replace('hPa', ''))
            height_msl.append(float(ght))
            pressures.append(p_hpa)
            speed = float(spd) * units('m/s')
            direction = float(drc) * units.degrees
            u, v = wind_components(speed, direction)
            u_list.append(float(u.magnitude))
            v_list.append(float(v.magnitude))
        except (TypeError, ValueError):
            continue
    if len(pressures) < 2:
        return None
    # Surface for LCL: use current hour from 2m data (Open-Meteo main API uses temperature_unit=fahrenheit)
    t2 = hourly_sfc.get('temperature_2m') or []
    rh2 = hourly_sfc.get('relative_humidity_2m') or []
    psfc = hourly_sfc.get('surface_pressure') or []
    if not t2 or not rh2:
        return None
    t2 = t2[hi_sfc] if isinstance(t2, list) and hi_sfc < len(t2) else t2
    rh2 = rh2[hi_sfc] if isinstance(rh2, list) and hi_sfc < len(rh2) else rh2
    if t2 is None or rh2 is None:
        return None
    psfc = (psfc[hi_sfc] if (isinstance(psfc, list) and hi_sfc < len(psfc) and psfc[hi_sfc] is not None) else psfc) or 1013.25
    try:
        t_c = (float(t2) - 32) * 5 / 9
        rh = max(1, min(100, float(rh2)))
    except (TypeError, ValueError):
        return None
    T_sfc = t_c * units.degC
    Td_sfc = dewpoint_from_relative_humidity(T_sfc, rh * units.percent)
    p_sfc = float(psfc) * units.hPa
    try:
        lcl_p, lcl_T = lcl(p_sfc, T_sfc, Td_sfc)
    except Exception:
        return None
    from metpy.calc import pressure_to_height_std
    try:
        lcl_height = pressure_to_height_std(lcl_p)
    except Exception:
        lcl_height = 1000 * units.meter
    lcl_height_agl = float(lcl_height.magnitude) if hasattr(lcl_height, 'magnitude') else 1000
    lcl_height_agl = max(0, min(3000, lcl_height_agl))
    ref = min(height_msl)
    height_agl = [max(0, h - ref) for h in height_msl]
    p_arr = np.array(pressures) * units.hPa
    h_arr = np.array(height_agl) * units.meter
    u_arr = np.array(u_list) * units('m/s')
    v_arr = np.array(v_list) * units('m/s')
    storm_u, storm_v = _bunkers_storm_motion(p_arr, h_arr, u_arr, v_arr)
    try:
        _, _, srh_1km_total = storm_relative_helicity(
            h_arr, u_arr, v_arr, 1000 * units.meter,
            bottom=0 * units.meter, storm_u=storm_u, storm_v=storm_v
        )
        srh_1km = srh_1km_total
        u_shr, v_shr = bulk_shear(p_arr, u_arr, v_arr, height=h_arr, bottom=0 * units.meter, depth=6000 * units.meter)
    except ValueError:
        return None  # bound outside height/pressure range
    shear_6km = np.sqrt(float(u_shr.magnitude)**2 + float(v_shr.magnitude)**2) * units('m/s')
    sbcape = max(1, cape_jkg) * units('J/kg')
    lcl_h = lcl_height_agl * units.meter
    srh1 = float(srh_1km.magnitude) * units('m^2/s^2')
    try:
        sigtor = significant_tornado(sbcape, lcl_h, srh1, shear_6km)
        stp_val = max(0.0, _scalar(sigtor))
        # Convert shear to knots (m/s -> knots ≈ * 1.94384)
        shear_knots = float(shear_6km.to('knots').magnitude) if hasattr(shear_6km, 'to') else float(shear_6km.magnitude) * 1.94384
        return {
            'stp': stp_val,
            'srh_01_km_m2_s2': float(srh_1km.magnitude),
            'shear_06_km_knots': round(shear_knots, 1),
        }
    except Exception:
        return None

def _compute_supercell_composite_from_pl(pl_data, cape_jkg):
    """Compute supercell composite parameter (MetPy) from pressure-level profile. Uses MUCAPE when
    available; approximates effective SRH with 0-3 km SRH and effective shear with 0-6 km bulk shear."""
    try:
        from metpy.calc import (
            wind_components, storm_relative_helicity, bulk_shear,
            most_unstable_cape_cin, supercell_composite
        )
        from metpy.units import units
    except ImportError:
        return None
    hourly_pl = (pl_data or {}).get('hourly') or {}
    hi = _open_meteo_current_hour_index(hourly_pl)
    # Extended levels: 600hPa improves 0-3km SRH resolution, 400hPa covers 6km for bulk shear + Bunkers
    levels = ['1000hPa', '925hPa', '850hPa', '700hPa', '600hPa', '500hPa', '400hPa']
    pressures = []
    height_msl = []
    T_list, Td_list = [], []
    u_list, v_list = [], []
    for lev in levels:
        ght = hourly_pl.get(f'geopotential_height_{lev}')
        t = hourly_pl.get(f'temperature_{lev}')
        td = hourly_pl.get(f'dew_point_{lev}')
        spd = hourly_pl.get(f'wind_speed_{lev}')
        drc = hourly_pl.get(f'wind_direction_{lev}')
        if ght is None or t is None or spd is None or drc is None:
            continue
        ght = (ght[hi] if isinstance(ght, list) and hi < len(ght) else ght)
        t = (t[hi] if isinstance(t, list) and hi < len(t) else t)
        td = (td[hi] if isinstance(td, list) and hi < len(td) else td) if td is not None else t
        spd = (spd[hi] if isinstance(spd, list) and hi < len(spd) else spd)
        drc = (drc[hi] if isinstance(drc, list) and hi < len(drc) else drc)
        try:
            p_hpa = int(lev.replace('hPa', ''))
            pressures.append(p_hpa)
            height_msl.append(float(ght))
            T_list.append(float(t))
            Td_list.append(float(td) if td is not None else float(t))
            speed = float(spd) * units('m/s')
            direction = float(drc) * units.degrees
            u, v = wind_components(speed, direction)
            u_list.append(float(u.magnitude))
            v_list.append(float(v.magnitude))
        except (TypeError, ValueError):
            continue
    if len(pressures) < 2:
        return None
    p_arr = np.array(pressures) * units.hPa
    T_arr = np.array(T_list) * units.degC
    Td_arr = np.array(Td_list) * units.degC
    ref = min(height_msl)
    height_agl = [max(0, h - ref) for h in height_msl]
    h_arr = np.array(height_agl) * units.meter
    u_arr = np.array(u_list) * units('m/s')
    v_arr = np.array(v_list) * units('m/s')
    try:
        mucape, _ = most_unstable_cape_cin(p_arr, T_arr, Td_arr)
        mucape_val = float(mucape.magnitude)
    except Exception:
        mucape_val = max(100, cape_jkg)
    mucape_q = max(1, mucape_val) * units('J/kg')
    storm_u, storm_v = _bunkers_storm_motion(p_arr, h_arr, u_arr, v_arr)
    try:
        _, _, srh_3km = storm_relative_helicity(
            h_arr, u_arr, v_arr, 3000 * units.meter,
            bottom=0 * units.meter, storm_u=storm_u, storm_v=storm_v
        )
        effective_srh = float(srh_3km.magnitude) * units('m^2/s^2')
        u_shr, v_shr = bulk_shear(p_arr, u_arr, v_arr, height=h_arr, bottom=0 * units.meter, depth=6000 * units.meter)
    except ValueError:
        return None  # bound outside height/pressure range
    effective_shear = np.sqrt(float(u_shr.magnitude)**2 + float(v_shr.magnitude)**2) * units('m/s')
    try:
        scp = supercell_composite(mucape_q, effective_srh, effective_shear)
        scp_val = max(0.0, _scalar(scp))
        srh_3km_val = float(srh_3km.magnitude)
        shear_knots = float(effective_shear.to('knots').magnitude) if hasattr(effective_shear, 'to') else float(effective_shear.magnitude) * 1.94384
        return {
            'scp': scp_val,
            'srh_03_km_m2_s2': srh_3km_val,
            'shear_06_km_knots': round(shear_knots, 1),
        }
    except Exception:
        return None

def estimate_cape_from_temp_dewpoint(temp_f, dewpoint_f):
    """Estimate CAPE from surface temp/dewpoint when real CAPE is unavailable.
    Used only as fallback when Open-Meteo hourly CAPE and pressure-level MUCAPE/SBCAPE
    are missing or zero (e.g. stable profile at 00Z, API failure, or ocean/high-lat)."""
    # Check for thunderstorm keywords in forecast text (if available in the calling context)
    # This is pulled from the nearest enclosing frame if available
    frame = inspect.currentframe().f_back
    is_severe_storm = False
    
    # Try to determine if this is being called in a context with thunderstorm data
    try:
        if frame is not None:
            # Look for thunderstorm indicators in the calling function
            if 'nws_forecast_text' in frame.f_locals and isinstance(frame.f_locals['nws_forecast_text'], str):
                forecast_text = frame.f_locals['nws_forecast_text'].lower()
                if any(keyword in forecast_text for keyword in ['thunderstorm', 'thunder', 'severe', 'tornado']):
                    is_severe_storm = True
            
            # Check NWS details too
            if 'nws_details' in frame.f_locals and isinstance(frame.f_locals['nws_details'], str):
                details_text = frame.f_locals['nws_details'].lower()
                if any(keyword in details_text for keyword in ['thunderstorm', 'thunder', 'severe', 'tornado']):
                    is_severe_storm = True
    except:
        # If anything goes wrong just continue with normal estimation
        pass
    
    # ENHANCED ESTIMATION: Use a more realistic approach for thunderstorm environments
    if is_severe_storm:
        # For known thunderstorm environments, use higher baseline values
        # Severe thunderstorms typically have CAPE > 1000 J/kg
        # If tornado-related terms are present, use even higher values
        dewpoint_depression = temp_f - dewpoint_f
        if dewpoint_depression < 5:  # Very moist, unstable
            return max(2500, 3000 - dewpoint_depression * 100)
        elif dewpoint_depression < 10:  # Moderately moist
            return max(1500, 2500 - dewpoint_depression * 100)
        else:  # Drier air
            return max(800, 1500 - dewpoint_depression * 50)
    
    # STANDARD ESTIMATION APPROACH - Enhanced to provide more realistic values
    # Convert to Celsius
    temp_c = (temp_f - 32) * 5/9
    dewpoint_c = (dewpoint_f - 32) * 5/9
    
    # Dewpoint depression (smaller = more unstable atmosphere)
    dewpoint_depression_c = temp_c - dewpoint_c
    
    # Calculate surface mixing ratio (simplified)
    e = 6.11 * 10.0**(7.5 * dewpoint_c / (237.3 + dewpoint_c))
    w = 0.622 * e / (1013.25 - e)
    
    # Calculate moisture content
    moisture_content = w * 1000  # g/kg
    
    # Base CAPE calculation on temperature, moisture, and dewpoint depression
    # Higher temperature + higher moisture + lower dewpoint depression = higher CAPE
    base_cape = (temp_c * 10) + (moisture_content * 15) - (dewpoint_depression_c * 40)
    
    # SEASON ADJUSTMENT: Spring/Summer have higher CAPE than Fall/Winter
    # Get current month
    current_month = datetime.now().month
    
    # Spring/Summer adjustment (especially for tornado season)
    if 3 <= current_month <= 8:  # March through August
        seasonal_multiplier = 1.5
    else:
        seasonal_multiplier = 1.0
    
    # Regional adjustment: try to detect tornado-prone regions from temp/dewpoint pattern
    # Hot and humid conditions in central US are more conducive to high CAPE
    if temp_f > 70 and dewpoint_f > 60:
        regional_multiplier = 1.5
    else:
        regional_multiplier = 1.0
    
    # Calculate final CAPE estimate
    cape_estimate = base_cape * seasonal_multiplier * regional_multiplier
    
    # Ensure CAPE is within realistic bounds and higher for potential tornadic environments
    # Even for non-severe conditions, minimum CAPE is now 500 J/kg if dewpoint is high enough
    if dewpoint_f > 60:
        return max(500, min(5000, int(cape_estimate)))
    else:
        return max(300, min(5000, int(cape_estimate)))

def convert_open_meteo_weather_code(code):
    """Convert Open-Meteo weather code to descriptive text."""
    codes = {
        0: "Clear sky",
        1: "Mainly clear",
        2: "Partly cloudy",
        3: "Overcast",
        45: "Fog",
        48: "Depositing rime fog",
        51: "Light drizzle",
        53: "Moderate drizzle",
        55: "Dense drizzle",
        56: "Light freezing drizzle",
        57: "Dense freezing drizzle",
        61: "Slight rain",
        63: "Moderate rain",
        65: "Heavy rain",
        66: "Light freezing rain",
        67: "Heavy freezing rain",
        71: "Slight snow fall",
        73: "Moderate snow fall",
        75: "Heavy snow fall",
        77: "Snow grains",
        80: "Slight rain showers",
        81: "Moderate rain showers",
        82: "Violent rain showers",
        85: "Slight snow showers",
        86: "Heavy snow showers",
        95: "Thunderstorm",
        96: "Thunderstorm with slight hail",
        99: "Thunderstorm with heavy hail"
    }
    return codes.get(code, "Unknown")


# RAP (Rapid Refresh) point indices cache - US CONUS only
_rap_indices_cache = {}
_RAP_CACHE_TTL = 30 * 60  # 30 minutes


def _get_rap_point_indices(lat, lon):
    """Fetch RAP analysis CAPE (and optionally STP/SCP) for a US CONUS point from NOMADS.
    Returns dict with cape, cape_source='RAP', and optional significant_tornado, supercell_composite,
    or None on failure. Prefer this over Open-Meteo when available for alignment with SPC/RAP climatology."""
    if not (24 <= lat <= 50 and -125 <= lon <= -66):
        return None
    lat, lon = float(lat), float(lon)
    cache_key = f"rap_{round(lat, 3)}_{round(lon, 3)}"
    now = time.time()
    with _open_meteo_pl_lock:
        if cache_key in _rap_indices_cache:
            entry = _rap_indices_cache[cache_key]
            if now - entry['ts'] < _RAP_CACHE_TTL:
                return entry['data']
    try:
        import xarray as xr
        import cfgrib
    except ImportError:
        return None
    utc = datetime.now(timezone.utc)
    rap_date = utc.strftime("%Y%m%d")
    rap_cycle = utc.strftime("%H") + "z"
    # RAP analysis file: f00; use previous hour if current not yet available
    base = f"https://nomads.ncep.noaa.gov/cgi-bin/filter_rap.pl"
    # Small box around point (0.5 deg)
    top = min(50, lat + 0.25)
    bottom = max(24, lat - 0.25)
    left = max(-125, lon - 0.25)
    right = min(-66, lon + 0.25)
    params = {
        "dir": f"/rap.{rap_date}",
        "file": f"rap.t{utc.strftime('%H')}z.awp130pgrbf00.grib2",
        "var_CAPE": "on",
        "var_CIN": "on",
        "subregion": "on",
        "leftlon": str(int(left)),
        "rightlon": str(int(right) + 1),
        "toplat": str(int(top) + 1),
        "bottomlat": str(int(bottom)),
    }
    try:
        r = requests.get(base, params=params, timeout=15, headers={"User-Agent": "CALM-Tornado/1.0"})
        if r.status_code != 200 or len(r.content) < 100:
            # Try previous cycle
            prev = utc - timedelta(hours=1)
            params["dir"] = f"/rap.{prev.strftime('%Y%m%d')}"
            params["file"] = f"rap.t{prev.strftime('%H')}z.awp130pgrbf00.grib2"
            r = requests.get(base, params=params, timeout=15, headers={"User-Agent": "CALM-Tornado/1.0"})
        if r.status_code != 200 or len(r.content) < 100:
            return None
        with io.BytesIO(r.content) as bio:
            try:
                ds = xr.open_dataset(bio, engine="cfgrib")
            except Exception:
                try:
                    bio.seek(0)
                    ds = xr.open_dataset(bio, engine="cfgrib", backend_kwargs={"filter_by_keys": {"typeOfLevel": "surface"}})
                except Exception:
                    return None
            if ds is None:
                return None
            try:
                # Find CAPE variable (may be capesfc or CAPE)
                cape_var = None
                for v in ("cape", "CAPE", "capesfc", "capeml"):
                    if v in ds:
                        cape_var = v
                        break
                if cape_var is None:
                    for v in ds.data_vars:
                        if "cape" in v.lower():
                            cape_var = v
                            break
                if cape_var is None:
                    return None
                # Nearest point
                if "latitude" in ds and "longitude" in ds:
                    da = ds[cape_var]
                    if "latitude" in da.dims and "longitude" in da.dims:
                        pt = da.sel(latitude=lat, longitude=lon, method="nearest")
                    else:
                        pt = da.isel(latitude=0, longitude=0)
                    cape_val = int(max(0, min(6000, float(pt.values))))
                else:
                    cape_val = int(max(0, min(6000, float(ds[cape_var].values.ravel()[0]))))
                ds.close()
                out = {"cape": cape_val, "cape_source": "RAP"}
                with _open_meteo_pl_lock:
                    _rap_indices_cache[cache_key] = {"data": out, "ts": now}
                    if len(_rap_indices_cache) > 512:
                        _rap_indices_cache.clear()
                return out
            except Exception as e:
                logger.warning("RAP point parse failed: %s", e)
                return None
    except Exception as e:
        logger.debug("RAP fetch failed for %.2f, %.2f: %s", lat, lon, e)
        return None


# ---------------------------------------------------------------------------
# HRRR (High-Resolution Rapid Refresh) — real SPC storm indices via AWS Open Data
# ---------------------------------------------------------------------------
_hrrr_cache = {}
_HRRR_CACHE_TTL = 55 * 60  # 55 min (HRRR updates every hour)


def _parse_hrrr_idx(idx_text, wanted_vars):
    """Parse a HRRR .idx file and return {key: (byte_start, byte_end)} for the
    requested variables.  wanted_vars: {key: (grib_shortName, level_substring)}."""
    lines = idx_text.strip().split('\n')
    ranges = {}
    for i, line in enumerate(lines):
        parts = line.split(':')
        if len(parts) < 5:
            continue
        try:
            byte_start = int(parts[1])
        except ValueError:
            continue
        var_name = parts[3]
        level = parts[4]
        for key, (wanted_var, wanted_level) in wanted_vars.items():
            if key in ranges:
                continue
            if var_name == wanted_var and wanted_level.lower() in level.lower():
                if i + 1 < len(lines):
                    next_parts = lines[i + 1].split(':')
                    try:
                        byte_end = int(next_parts[1]) - 1
                    except (ValueError, IndexError):
                        byte_end = byte_start + 5_000_000
                else:
                    byte_end = byte_start + 5_000_000
                ranges[key] = (byte_start, byte_end)
    return ranges


def _hrrr_nearest_value(grib_bytes, lat, lon):
    """Extract the nearest-grid-point scalar value from a raw HRRR GRIB2 message.
    Returns (value, varname) or (None, None) on failure."""
    try:
        import xarray as xr
        import tempfile
    except ImportError:
        return None, None
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix='.grib2', delete=False) as tmp:
            tmp.write(grib_bytes)
            tmp_path = tmp.name
        try:
            ds = xr.open_dataset(tmp_path, engine='cfgrib')
        except Exception:
            try:
                ds = xr.open_dataset(tmp_path, engine='cfgrib',
                                     backend_kwargs={'filter_by_keys': {}})
            except Exception:
                return None, None
        var_names = list(ds.data_vars)
        if not var_names:
            ds.close()
            return None, None
        varname = var_names[0]
        da = ds[varname]
        lats = ds['latitude'].values if 'latitude' in ds.coords else None
        lons = ds['longitude'].values if 'longitude' in ds.coords else None
        if lats is None or lons is None:
            val = float(da.values.ravel()[0])
            ds.close()
            return val, varname
        # HRRR longitude is 0-360; convert query lon accordingly
        lon_360 = float(lon) % 360.0
        dist_sq = (lats - float(lat)) ** 2 + (lons - lon_360) ** 2
        flat_idx = int(np.argmin(dist_sq))
        iy, ix = np.unravel_index(flat_idx, lats.shape)
        val = float(da.values[iy, ix])
        ds.close()
        return val, varname
    except Exception as e:
        logger.debug("HRRR grib parse error: %s", e)
        return None, None
    finally:
        if tmp_path:
            try:
                import os as _os
                _os.unlink(tmp_path)
            except OSError:
                pass


def _get_hrrr_indices(lat, lon):
    """Fetch HRRR analysis SPC storm indices for a US CONUS point.

    Uses .idx byte-range HTTP requests against AWS Open Data to pull only the
    GRIB2 messages needed (~1-3 MB each) from the 300 MB wrfsfcf00 file.

    Variables fetched:
      MLCAPE  — mixed-layer CAPE (J/kg), 90-0 mb above ground (SPC standard)
      SRH03   — 0-3 km storm-relative helicity (m²/s²)
      SRH01   — 0-1 km storm-relative helicity (m²/s²)
      USHEAR  — U-component 0-6 km bulk shear (m/s)
      VSHEAR  — V-component 0-6 km bulk shear (m/s)
      T2M     — 2 m temperature (K → °C stored)
      D2M     — 2 m dewpoint (K → °C stored)
      PSFC    — surface pressure (Pa → hPa stored)

    Returns dict or None on failure.  Cached for 55 min.
    """
    lat, lon = float(lat), float(lon)
    if not (24.0 <= lat <= 50.0 and -125.0 <= lon <= -66.0):
        return None
    cache_key = f"hrrr_{round(lat, 2)}_{round(lon, 2)}"
    now = time.time()
    with _hrrr_lock:
        if cache_key in _hrrr_cache:
            entry = _hrrr_cache[cache_key]
            if now - entry['ts'] < _HRRR_CACHE_TTL:
                return entry['data']

    wanted_vars = {
        'MUCAPE': ('CAPE',  '255-0 mb above ground'),   # SPC mesoanalysis standard (most-unstable)
        'MLCAPE': ('CAPE',  '90-0 mb above ground'),    # fallback: 90-mb mixed-layer
        'SBCAPE': ('CAPE',  'surface'),                 # surface-based — required for STP
        'MUCIN':  ('CIN',   '255-0 mb above ground'),   # most-unstable CIN (persisted, not gated on)
        'SRH03':  ('HLCY',  '3000-0 m above ground'),
        'SRH01':  ('HLCY',  '1000-0 m above ground'),
        'USHEAR': ('VUCSH', '0-6000 m above ground'),
        'VSHEAR': ('VVCSH', '0-6000 m above ground'),
        'T2M':    ('TMP',   '2 m above ground'),
        'D2M':    ('DPT',   '2 m above ground'),
        'PSFC':   ('PRES',  'surface'),
        'RH2M':   ('RH',    '2 m above ground'),
        'T500':   ('TMP',   '500 mb'),
        'T850':   ('TMP',   '850 mb'),
        'PWAT':   ('PWAT',  'entire atmosphere'),
    }

    utc = datetime.now(timezone.utc)
    req_headers = {"User-Agent": "CALM-Tornado/1.0 (noaa-hrrr-open-data)"}

    for delta_h in range(3):
        t = utc - timedelta(hours=delta_h)
        date_str = t.strftime('%Y%m%d')
        hh = t.strftime('%H')
        base_url = (
            f"https://noaa-hrrr-bdp-pds.s3.amazonaws.com/"
            f"hrrr.{date_str}/conus/hrrr.t{hh}z.wrfsfcf00.grib2"
        )
        idx_url = base_url + ".idx"
        try:
            idx_r = requests.get(idx_url, timeout=10, headers=req_headers)
            if idx_r.status_code != 200 or not idx_r.text.strip():
                logger.debug("HRRR idx not available for cycle %sz (status %s)", hh, idx_r.status_code)
                continue
        except Exception as e:
            logger.debug("HRRR idx fetch failed (cycle %sz): %s", hh, e)
            continue

        byte_ranges = _parse_hrrr_idx(idx_r.text, wanted_vars)
        if not byte_ranges:
            logger.debug("HRRR idx: no matching variables for cycle %sz", hh)
            continue

        # Fetch all HRRR variables in parallel — 14 sequential HTTP range
        # requests become one concurrent burst (~21 s → ~3 s).
        def _fetch_one_hrrr(kv):
            key, (bstart, bend) = kv
            try:
                r = requests.get(
                    base_url,
                    headers={**req_headers, "Range": f"bytes={bstart}-{bend}"},
                    timeout=25,
                )
                if r.status_code not in (200, 206) or len(r.content) < 100:
                    return key, None
                val, _ = _hrrr_nearest_value(r.content, lat, lon)
                return key, val
            except Exception as _e:
                logger.debug("HRRR byte-range fetch for %s failed: %s", key, _e)
                return key, None

        raw_values = {}
        with ThreadPoolExecutor(max_workers=min(len(byte_ranges), 6)) as _hrrr_pool:
            for key, val in _hrrr_pool.map(_fetch_one_hrrr, byte_ranges.items()):
                if val is not None:
                    raw_values[key] = val

        if not raw_values:
            continue

        out = {}
        # Every fetched CAPE flavor is kept individually so each consumer can use
        # the parcel its formula is defined for (STP → SBCAPE, SCP → MUCAPE).
        if 'MUCAPE' in raw_values:
            out['mucape'] = max(0, min(6000, int(round(raw_values['MUCAPE']))))
        if 'MLCAPE' in raw_values:
            out['mlcape'] = max(0, min(6000, int(round(raw_values['MLCAPE']))))
        if 'SBCAPE' in raw_values:
            out['sbcape'] = max(0, min(6000, int(round(raw_values['SBCAPE']))))
        if 'MUCIN' in raw_values:
            # CIN is ≤ 0 by convention; clamp to a sane range
            out['mucin'] = max(-1000.0, min(0.0, round(float(raw_values['MUCIN']), 1)))
        # Headline CAPE priority: MUCAPE (255-0 mb, SPC mesoanalysis standard) → MLCAPE → SBCAPE
        for flavor in ('mucape', 'mlcape', 'sbcape'):
            if flavor in out:
                out['cape'] = out[flavor]
                out['cape_source'] = 'HRRR'
                out['cape_type'] = flavor.upper()
                break

        if 'SRH03' in raw_values:
            # Cap at 500 m²/s² — real-world 0-3km SRH never exceeds this in observed events.
            # Values above 500 indicate a data/unit error in the HRRR GRIB output.
            out['srh_03km'] = max(0, min(500, int(round(raw_values['SRH03']))))
        if 'SRH01' in raw_values:
            out['srh_01km'] = max(0, min(300, int(round(raw_values['SRH01']))))

        if 'USHEAR' in raw_values and 'VSHEAR' in raw_values:
            shear_ms = math.sqrt(raw_values['USHEAR'] ** 2 + raw_values['VSHEAR'] ** 2)
            out['shear_06km_knots'] = round(shear_ms * 1.94384, 1)

        # Surface T/Td/P — convert from K/Pa to °C/hPa for MetPy LCL/STP
        if 'T2M' in raw_values:
            out['t2m_c'] = raw_values['T2M'] - 273.15
        if 'D2M' in raw_values:
            out['d2m_c'] = raw_values['D2M'] - 273.15
        if 'PSFC' in raw_values:
            out['psfc_hpa'] = raw_values['PSFC'] / 100.0
        if 'RH2M' in raw_values:
            out['rh2m_pct'] = max(0.0, min(100.0, float(raw_values['RH2M'])))
        if 'PWAT' in raw_values:
            out['pwat_mm'] = max(0.0, float(raw_values['PWAT']))
        # Lapse rate from 850 mb and 500 mb temps (K); ~4.1 km height difference
        if 'T850' in raw_values and 'T500' in raw_values:
            out['lapse_rate_c_km'] = round((raw_values['T850'] - raw_values['T500']) / 4.1, 2)

        out['hrrr_cycle'] = f"{date_str}T{hh}Z"

        if out.get('cape_source') == 'HRRR':
            with _hrrr_lock:
                _hrrr_cache[cache_key] = {'data': out, 'ts': now}
                if len(_hrrr_cache) > 256:
                    _hrrr_cache.clear()
            logger.info(
                "HRRR indices %.3f,%.3f: %s=%s SRH03=%s SRH01=%s shear06=%.1f kt (cycle %s)",
                lat, lon, out.get('cape_type', 'CAPE'), out.get('cape'),
                out.get('srh_03km'), out.get('srh_01km'),
                out.get('shear_06km_knots', 0), out.get('hrrr_cycle'),
            )
            return out

    return None


# ---------------------------------------------------------------------------
# HRRR vertical profile (wrfprsf00) — replaces Open-Meteo for sounding/hodo
# ---------------------------------------------------------------------------
_PROFILE_LEVELS = [1000, 925, 850, 700, 600, 500, 400, 300]

def _get_hrrr_profile(lat, lon):
    """Fetch a vertical wind/temp profile from the HRRR wrfprsf00 pressure-level file.

    Returns dict  {level_hPa: {'tmp_c', 'dpt_c', 'ugrd', 'vgrd', 'hgt_m'}}
    with scalars at the nearest grid point, or None on failure.
    Cached 55 minutes (one HRRR cycle).
    CONUS-only (returns None outside 24-50°N, 66-125°W).
    """
    lat, lon = float(lat), float(lon)
    if not (24.0 <= lat <= 50.0 and -125.0 <= lon <= -66.0):
        return None

    cache_key = f"hrrr_prof_{round(lat, 2)}_{round(lon, 2)}"
    now = time.time()
    with _hrrr_profile_lock:
        if cache_key in _hrrr_profile_cache:
            entry = _hrrr_profile_cache[cache_key]
            if now - entry['ts'] < _HRRR_PROFILE_CACHE_TTL:
                return entry['data']

    # Build wanted_vars: TMP, DPT, UGRD, VGRD, HGT at each pressure level
    wanted_vars = {}
    for lev in _PROFILE_LEVELS:
        lvl_str = f'{lev} mb'
        wanted_vars[f'TMP_{lev}']  = ('TMP',  lvl_str)
        wanted_vars[f'DPT_{lev}']  = ('DPT',  lvl_str)
        wanted_vars[f'UGRD_{lev}'] = ('UGRD', lvl_str)
        wanted_vars[f'VGRD_{lev}'] = ('VGRD', lvl_str)
        wanted_vars[f'HGT_{lev}']  = ('HGT',  lvl_str)

    utc = datetime.now(timezone.utc)
    req_headers = {"User-Agent": "CALM-Tornado/1.0 (noaa-hrrr-open-data)"}

    for delta_h in range(3):
        t = utc - timedelta(hours=delta_h)
        date_str = t.strftime('%Y%m%d')
        hh = t.strftime('%H')
        base_url = (
            f"https://noaa-hrrr-bdp-pds.s3.amazonaws.com/"
            f"hrrr.{date_str}/conus/hrrr.t{hh}z.wrfprsf00.grib2"
        )
        idx_url = base_url + ".idx"
        try:
            idx_r = requests.get(idx_url, timeout=10, headers=req_headers)
            if idx_r.status_code != 200 or not idx_r.text.strip():
                logger.debug("HRRR prs idx not available cycle %sz (status %s)", hh, idx_r.status_code)
                continue
        except Exception as e:
            logger.debug("HRRR prs idx fetch failed (cycle %sz): %s", hh, e)
            continue

        byte_ranges = _parse_hrrr_idx(idx_r.text, wanted_vars)
        if not byte_ranges:
            logger.debug("HRRR prs idx: no matching variables for cycle %sz", hh)
            continue

        def _fetch_one_prs(kv):
            key, (bstart, bend) = kv
            try:
                r = requests.get(
                    base_url,
                    headers={**req_headers, "Range": f"bytes={bstart}-{bend}"},
                    timeout=25,
                )
                if r.status_code not in (200, 206) or len(r.content) < 100:
                    return key, None
                val, _ = _hrrr_nearest_value(r.content, lat, lon)
                return key, val
            except Exception as _e:
                logger.debug("HRRR prs fetch %s failed: %s", key, _e)
                return key, None

        raw_values = {}
        with ThreadPoolExecutor(max_workers=min(len(byte_ranges), 8)) as _prs_pool:
            for key, val in _prs_pool.map(_fetch_one_prs, byte_ranges.items()):
                if val is not None:
                    raw_values[key] = val

        if not raw_values:
            continue

        # Assemble normalised profile dict
        profile = {}
        for lev in _PROFILE_LEVELS:
            tmp_k = raw_values.get(f'TMP_{lev}')
            if tmp_k is None:
                continue
            dpt_k = raw_values.get(f'DPT_{lev}')
            profile[lev] = {
                'tmp_c': tmp_k - 273.15,
                'dpt_c': (dpt_k - 273.15) if dpt_k is not None else (tmp_k - 283.15),  # -10°C fallback spread
                'ugrd':  raw_values.get(f'UGRD_{lev}') or 0.0,
                'vgrd':  raw_values.get(f'VGRD_{lev}') or 0.0,
                'hgt_m': raw_values.get(f'HGT_{lev}')  or 0.0,
            }

        if len(profile) >= 3:
            with _hrrr_profile_lock:
                _hrrr_profile_cache[cache_key] = {'data': profile, 'ts': now}
                if len(_hrrr_profile_cache) > 128:
                    _hrrr_profile_cache.clear()
            logger.info("HRRR profile %.3f,%.3f: %d levels (cycle %sz)", lat, lon, len(profile), hh)
            return profile

    return None


def _compute_stp_from_hrrr(hrrr):
    """Compute STP (significant tornado parameter) from HRRR-native indices.

    Uses MetPy significant_tornado() — the fixed-layer STP, which is defined
    with SURFACE-BASED CAPE (Thompson et al.), 0-1 km SRH, 0-6 km bulk shear,
    and MetPy LCL height derived from HRRR 2 m T/Td/P.  Returns float or None.

    CAPE priority: SBCAPE → MLCAPE → headline `cape` (MUCAPE). The MUCAPE
    fallback is a last resort only: MUCAPE ≥ SBCAPE always, and the gap peaks
    for nocturnal/elevated storms — feeding it here inflated STP exactly where
    false alarms concentrate (fixed 2026-08-10).
    """
    try:
        from metpy.calc import significant_tornado, lcl, pressure_to_height_std
        from metpy.units import units
    except ImportError:
        return None
    cape = hrrr.get('sbcape')
    if cape is None:
        cape = hrrr.get('mlcape')
    if cape is None:
        cape = hrrr.get('cape')
    srh_01 = hrrr.get('srh_01km')
    shear_kts = hrrr.get('shear_06km_knots')
    t2m_c = hrrr.get('t2m_c')
    d2m_c = hrrr.get('d2m_c')
    psfc = hrrr.get('psfc_hpa', 1013.25)
    if None in (cape, srh_01, shear_kts, t2m_c, d2m_c):
        return None
    try:
        T_sfc = float(t2m_c) * units.degC
        Td_sfc = float(d2m_c) * units.degC
        p_sfc = float(psfc) * units.hPa
        sbcape = max(1, float(cape)) * units('J/kg')
        srh1 = float(srh_01) * units('m^2/s^2')
        shear_ms = (float(shear_kts) / 1.94384) * units('m/s')
        lcl_p, _ = lcl(p_sfc, T_sfc, Td_sfc)
        lcl_h = pressure_to_height_std(lcl_p)
        stp = significant_tornado(sbcape, lcl_h, srh1, shear_ms)
        return max(0.0, _scalar(stp))
    except Exception as e:
        logger.debug("STP from HRRR failed: %s", e)
        return None


def _compute_scp_from_hrrr(hrrr):
    """Compute SCP (supercell composite parameter) from HRRR-native indices.

    Uses MetPy supercell_composite() with MUCAPE (the parcel SCP is defined
    with — hrrr['cape'] is MUCAPE-priority), 0-3 km SRH, 0-6 km bulk shear.
    Returns float or None.
    """
    try:
        from metpy.calc import supercell_composite
        from metpy.units import units
    except ImportError:
        return None
    cape = hrrr.get('cape')
    srh_03 = hrrr.get('srh_03km')
    shear_kts = hrrr.get('shear_06km_knots')
    if None in (cape, srh_03, shear_kts):
        return None
    try:
        mucape = max(1, float(cape)) * units('J/kg')
        srh3 = float(srh_03) * units('m^2/s^2')
        shear_ms = (float(shear_kts) / 1.94384) * units('m/s')
        scp = supercell_composite(mucape, srh3, shear_ms)
        return max(0.0, _scalar(scp))
    except Exception as e:
        logger.debug("SCP from HRRR failed: %s", e)
        return None


# ---------------------------------------------------------------------------
# HRRR 2-D grid overlay — renders full CONUS variable as a transparent PNG
# for Leaflet L.imageOverlay
# ---------------------------------------------------------------------------
_hrrr_grid_overlay_cache: dict = {}
_hrrr_grid_overlay_lock  = threading.Lock()
_HRRR_OVERLAY_TTL        = 55 * 60   # 55 min — one HRRR analysis cycle


def _hrrr_grid_extract(grib_bytes):
    """Extract full 2-D lat/lon/values arrays from a HRRR GRIB2 message.

    Returns (lats_2d, lons_neg_2d, values_2d) with lons in -180/+180,
    or (None, None, None) on any failure.
    """
    try:
        import xarray as xr, tempfile
    except ImportError:
        return None, None, None
    tmp_path = None
    try:
        with tempfile.NamedTemporaryFile(suffix='.grib2', delete=False) as tmp:
            tmp.write(grib_bytes)
            tmp_path = tmp.name
        try:
            ds = xr.open_dataset(tmp_path, engine='cfgrib')
        except Exception:
            try:
                ds = xr.open_dataset(tmp_path, engine='cfgrib',
                                     backend_kwargs={'filter_by_keys': {}})
            except Exception as e:
                logger.debug("HRRR grid cfgrib open failed: %s", e)
                return None, None, None
        var_names = list(ds.data_vars)
        if not var_names:
            ds.close()
            return None, None, None
        da   = ds[var_names[0]]
        lats = ds.coords.get('latitude')
        lons = ds.coords.get('longitude')
        if lats is None or lons is None:
            ds.close()
            return None, None, None
        lats_arr = np.array(lats.values)
        lons_arr = np.array(lons.values)
        lons_neg = np.where(lons_arr > 180, lons_arr - 360, lons_arr)
        values   = da.values.astype(np.float32)
        ds.close()
        return lats_arr, lons_neg, values
    except Exception as e:
        logger.debug("HRRR grid extract error: %s", e)
        return None, None, None
    finally:
        if tmp_path:
            try:
                import os as _os; _os.unlink(tmp_path)
            except OSError:
                pass


def _build_hrrr_overlay_png(variable='cape'):
    """Render a semi-transparent CONUS HRRR variable as PNG for Leaflet imageOverlay.

    Bins the native HRRR lambert-conformal grid to a 0.15° regular lat/lon
    grid, gaussian-smooths, and renders with a matplotlib colormap.
    Bounds are always the fixed CONUS box [24, -125, 50, -66].

    Returns (png_bytes, [south, west, north, east]) or (None, None).
    Cached 55 min in Redis + in-memory.
    """
    _VALID = {'cape', 'helicity', 'shear', 'dewpoint', 'stp'}
    if variable not in _VALID:
        return None, None

    SOUTH, NORTH, WEST, EAST = 24.0, 50.0, -125.0, -66.0
    BOUNDS    = [SOUTH, WEST, NORTH, EAST]
    cache_key = f"overlay_{variable}"

    # Redis cache
    rc = get_redis_binary_client()
    if rc:
        try:
            cached = rc.get(f"calm:overlay:{cache_key}")
            if cached:
                return bytes(cached), BOUNDS
        except Exception:
            pass

    # In-memory cache
    with _hrrr_grid_overlay_lock:
        if cache_key in _hrrr_grid_overlay_cache:
            e = _hrrr_grid_overlay_cache[cache_key]
            if time.time() - e['ts'] < _HRRR_OVERLAY_TTL:
                return e['png'], BOUNDS

    # GRIB variables needed per overlay type
    if variable == 'cape':
        wanted = {
            'MUCAPE': ('CAPE', '255-0 mb above ground'),
            'MLCAPE': ('CAPE', '90-0 mb above ground'),
        }
    elif variable == 'helicity':
        wanted = {'SRH03': ('HLCY', '3000-0 m above ground')}
    elif variable == 'shear':
        wanted = {
            'USHEAR': ('VUCSH', '0-6000 m above ground'),
            'VSHEAR': ('VVCSH', '0-6000 m above ground'),
        }
    elif variable == 'dewpoint':
        wanted = {'D2M': ('DPT', '2 m above ground')}
    elif variable == 'stp':
        wanted = {
            'MUCAPE': ('CAPE', '255-0 mb above ground'),
            'MLCAPE': ('CAPE', '90-0 mb above ground'),
            'SRH03':  ('HLCY', '3000-0 m above ground'),
            'USHEAR': ('VUCSH', '0-6000 m above ground'),
            'VSHEAR': ('VVCSH', '0-6000 m above ground'),
        }

    utc         = datetime.now(timezone.utc)
    req_headers = {"User-Agent": "CALM-Tornado/1.0 (noaa-hrrr-open-data)"}

    for delta_h in range(3):
        t        = utc - timedelta(hours=delta_h)
        date_str = t.strftime('%Y%m%d')
        hh       = t.strftime('%H')
        base_url = (
            f"https://noaa-hrrr-bdp-pds.s3.amazonaws.com/"
            f"hrrr.{date_str}/conus/hrrr.t{hh}z.wrfsfcf00.grib2"
        )
        try:
            idx_r = requests.get(base_url + ".idx", timeout=10, headers=req_headers)
            if idx_r.status_code != 200:
                continue
        except Exception:
            continue

        byte_ranges = _parse_hrrr_idx(idx_r.text, wanted)
        if not byte_ranges:
            continue

        grids: dict = {}

        def _fetch_grid(kv):
            key, (bstart, bend) = kv
            try:
                r = requests.get(
                    base_url,
                    headers={**req_headers, "Range": f"bytes={bstart}-{bend}"},
                    timeout=60,
                )
                if r.status_code not in (200, 206) or len(r.content) < 100:
                    return key, None, None, None
                lats, lons, vals = _hrrr_grid_extract(r.content)
                return key, lats, lons, vals
            except Exception as ex:
                logger.debug("HRRR overlay grid fetch %s: %s", key, ex)
                return key, None, None, None

        with ThreadPoolExecutor(max_workers=min(len(byte_ranges), 4)) as pool:
            for key, lats, lons, vals in pool.map(_fetch_grid, byte_ranges.items()):
                if lats is not None:
                    grids[key] = (lats, lons, vals)

        if not grids:
            continue

        # Reference lat/lon arrays
        ref_key        = next(iter(grids))
        lats_2d, lons_2d, _ = grids[ref_key]

        # Build scalar field for the requested variable
        if variable == 'cape':
            g = grids.get('MUCAPE') or grids.get('MLCAPE')
            vals_2d = g[2] if g else None
        elif variable == 'helicity':
            g = grids.get('SRH03')
            vals_2d = g[2] if g else None
        elif variable == 'dewpoint':
            g = grids.get('D2M')
            vals_2d = (g[2] - 273.15) if g else None         # K → °C
        elif variable == 'shear':
            gu = grids.get('USHEAR')
            gv = grids.get('VSHEAR')
            if gu and gv:
                vals_2d = np.sqrt(gu[2] ** 2 + gv[2] ** 2) * 1.94384  # m/s → kt
            else:
                vals_2d = None
        elif variable == 'stp':
            gc = grids.get('MUCAPE') or grids.get('MLCAPE')
            gr = grids.get('SRH03')
            gu = grids.get('USHEAR')
            gv = grids.get('VSHEAR')
            if gc and gr and gu and gv:
                shear_ms = np.sqrt(gu[2] ** 2 + gv[2] ** 2)
                vals_2d  = np.clip(
                    (np.clip(gc[2],     0, 6000) / 1500.0) *
                    (np.clip(gr[2],     0,  600) /  150.0) *
                    (np.clip(shear_ms,  0,   50) /   20.0),
                    0, 10,
                )
            else:
                vals_2d = None
        else:
            vals_2d = None

        if vals_2d is None:
            continue

        # -------------------------------------------------------------------
        # Bin HRRR native grid → regular 0.15° lat/lon grid (vectorised)
        # -------------------------------------------------------------------
        GRID_RES = 0.15
        n_lat    = int((NORTH - SOUTH) / GRID_RES) + 1
        n_lon    = int((EAST  - WEST)  / GRID_RES) + 1

        lats_f = lats_2d.ravel()
        lons_f = lons_2d.ravel()
        vals_f = vals_2d.ravel().astype(np.float64)

        conus  = (lats_f >= SOUTH) & (lats_f <= NORTH) & (lons_f >= WEST) & (lons_f <= EAST)
        lats_f = lats_f[conus]
        lons_f = lons_f[conus]
        vals_f = vals_f[conus]
        if len(vals_f) == 0:
            continue

        row_idx = np.clip(((lats_f - SOUTH) / GRID_RES).astype(int), 0, n_lat - 1)
        col_idx = np.clip(((lons_f - WEST)  / GRID_RES).astype(int), 0, n_lon - 1)

        grid_sum = np.zeros((n_lat, n_lon), dtype=np.float64)
        grid_cnt = np.zeros((n_lat, n_lon), dtype=np.int32)
        np.add.at(grid_cnt, (row_idx, col_idx), 1)
        np.add.at(grid_sum, (row_idx, col_idx), vals_f)

        has_data = grid_cnt > 0
        grid_vals = np.zeros((n_lat, n_lon), dtype=np.float32)
        grid_vals[has_data] = (grid_sum[has_data] / grid_cnt[has_data]).astype(np.float32)

        try:
            from scipy.ndimage import gaussian_filter
            grid_vals = gaussian_filter(grid_vals.astype(np.float64), sigma=1.5).astype(np.float32)
        except ImportError:
            pass

        # -------------------------------------------------------------------
        # Render with matplotlib (transparent PNG)
        # -------------------------------------------------------------------
        try:
            import matplotlib; matplotlib.use('Agg')
            import matplotlib.pyplot as plt
            import matplotlib.colors as mcolors

            VAR_SETTINGS = {
                'cape':     (   0, 4000, 'plasma',  0.72),
                'helicity': (   0,  500, 'YlOrRd',  0.68),
                'shear':    (   0,   55, 'RdYlGn',  0.62),
                'dewpoint': (   0,   25, 'BuGn',    0.60),
                'stp':      (   0,    8, 'hot_r',   0.75),
            }
            vmin, vmax, cmap_name, max_alpha = VAR_SETTINGS[variable]

            n_rows, n_cols = grid_vals.shape
            fig, ax = plt.subplots(figsize=(n_cols / 80.0, n_rows / 80.0), dpi=80)
            fig.patch.set_alpha(0)
            ax.set_position([0, 0, 1, 1])
            ax.axis('off')

            norm  = mcolors.Normalize(vmin=vmin, vmax=vmax)
            cmap  = plt.get_cmap(cmap_name)
            rgba  = cmap(norm(grid_vals))

            # Alpha proportional to value magnitude — areas near zero → transparent
            alpha_arr = np.clip(
                (grid_vals.astype(np.float64) - vmin) / max(vmax - vmin, 1.0) * max_alpha,
                0.0, max_alpha,
            ).astype(np.float32)
            alpha_arr[~has_data] = 0.0
            rgba[..., 3] = alpha_arr

            # origin='lower': row 0 = south (lat=24), matches Leaflet south-at-bottom
            ax.imshow(rgba, aspect='auto', interpolation='bilinear', origin='lower')

            buf = io.BytesIO()
            fig.savefig(buf, format='png', bbox_inches='tight', pad_inches=0,
                        transparent=True, dpi=80)
            plt.close(fig)
            buf.seek(0)
            png_bytes = buf.read()

        except Exception as e:
            logger.warning("HRRR overlay render error [%s]: %s", variable, e)
            continue

        # Store in caches
        with _hrrr_grid_overlay_lock:
            _hrrr_grid_overlay_cache[cache_key] = {'png': png_bytes, 'ts': time.time()}
        if rc:
            try:
                rc.set(f"calm:overlay:{cache_key}", png_bytes, ex=_HRRR_OVERLAY_TTL)
            except Exception:
                pass

        logger.info("HRRR overlay [%s] rendered %d bytes (cycle %sT%sZ)",
                    variable, len(png_bytes), date_str, hh)
        return png_bytes, BOUNDS

    return None, None




# Cache for Open-Meteo Ensemble (GEFS) CAPE - US fallback when RAP unavailable
_gefs_cape_cache = {}
_GEFS_CAPE_CACHE_TTL = 30 * 60  # 30 minutes

def _get_open_meteo_gefs_cape(lat, lon):
    """Fetch CAPE from Open-Meteo Ensemble API (NCEP GEFS seamless) for US CONUS.
    Use as fallback when RAP is unavailable. Returns dict with cape (J/kg), cape_source='GEFS', or None."""
    if not (24 <= lat <= 50 and -125 <= lon <= -66):
        return None
    lat_r, lon_r = round(float(lat), 4), round(float(lon), 4)
    cache_key = f"gefs_{lat_r}_{lon_r}"
    now = time.time()
    with _open_meteo_pl_lock:
        if cache_key in _gefs_cape_cache:
            entry = _gefs_cape_cache[cache_key]
            if now - entry.get('ts', 0) < _GEFS_CAPE_CACHE_TTL:
                return entry.get('data')
    try:
        url = (
            f"https://ensemble-api.open-meteo.com/v1/ensemble"
            f"?latitude={lat_r}&longitude={lon_r}"
            f"&hourly=cape&daily=cape_max"
            f"&models=ncep_gefs_seamless"
            f"&timezone=auto&forecast_days=1"
        )
        r = requests.get(url, timeout=12, headers={"User-Agent": USER_AGENT})
        r.raise_for_status()
        j = r.json()
        hourly = (j.get('hourly') or {})
        # Seamless mean CAPE: key is cape_ncep_gefs_seamless
        cape_list = hourly.get('cape_ncep_gefs_seamless')
        if not cape_list or not isinstance(cape_list, list):
            daily = j.get('daily') or {}
            cape_max_list = daily.get('cape_max_ncep_gefs_seamless')
            if cape_max_list and len(cape_max_list) > 0 and isinstance(cape_max_list[0], (int, float)):
                cape_val = max(0, min(3500, int(round(float(cape_max_list[0])))))
                out = {'cape': cape_val, 'cape_source': 'GEFS'}
                with _open_meteo_pl_lock:
                    _gefs_cape_cache[cache_key] = {'data': out, 'ts': now}
                    if len(_gefs_cape_cache) > 512:
                        _gefs_cape_cache.clear()
                return out
            return None
        # First 12 hours max (same window as profile)
        vals = [float(x) for x in cape_list[:12] if x is not None and isinstance(x, (int, float))]
        if not vals:
            return None
        cape_val = max(0, min(3500, int(round(max(vals)))))
        out = {'cape': cape_val, 'cape_source': 'GEFS'}
        with _open_meteo_pl_lock:
            _gefs_cape_cache[cache_key] = {'data': out, 'ts': now}
            if len(_gefs_cape_cache) > 512:
                _gefs_cape_cache.clear()
        logger.debug("GEFS CAPE for %.4f, %.4f: %s J/kg", lat, lon, cape_val)
        return out
    except Exception as e:
        logger.debug("GEFS CAPE fetch failed: %s", e)
        return None


def get_weather_data(lat, lon, timestamp=None):
    """Get weather data from available free APIs with fallbacks."""
    data = {}
    
    # Try NWS first (US only)
    try:
        gridpoint = get_nws_gridpoint(lat, lon)
        if gridpoint:
            data['nws_forecast'] = get_nws_forecast(gridpoint, timestamp)
    except Exception as e:
        print(f"Error getting NWS data: {e}")
    
    # HRRR (US CONUS) - highest quality; native 3-km SPC storm indices from AWS Open Data
    try:
        hrrr = _get_hrrr_indices(lat, lon)
        if hrrr:
            data['hrrr_indices'] = hrrr
    except Exception as e:
        logger.debug("HRRR indices failed: %s", e)

    # RAP point indices (US CONUS) - fallback when HRRR unavailable.
    # Only runs if HRRR didn't succeed — RAP fetches a GRIB2 subregion from
    # NOMADS (3–8 s) and is pure wasted latency when HRRR already produced
    # higher-quality 3 km data.
    have_hrrr_data = bool(data.get('hrrr_indices'))
    if not have_hrrr_data:
        try:
            rap = _get_rap_point_indices(lat, lon)
            if rap:
                data['rap_indices'] = rap
                logger.info("RAP indices used for %.4f, %.4f CAPE=%s", lat, lon, rap.get('cape'))
        except Exception as e:
            logger.debug("RAP indices failed: %s", e)

    # GEFS CAPE (US CONUS) - NCEP ensemble via Open-Meteo; skip when HRRR already available
    if not have_hrrr_data and 24 <= float(lat) <= 50 and -125 <= float(lon) <= -66:
        try:
            gefs = _get_open_meteo_gefs_cape(lat, lon)
            if gefs:
                data['gefs_cape'] = gefs
        except Exception as e:
            logger.debug("GEFS CAPE failed: %s", e)

    # Open-Meteo (worldwide, free) — only for non-CONUS locations.
    # For CONUS, RAP and GEFS are sufficient fallbacks when HRRR fails; hitting
    # Open-Meteo during dense grid scans causes 429 rate-limit errors.
    _is_conus = 24.0 <= float(lat) <= 50.0 and -125.0 <= float(lon) <= -66.0
    if not have_hrrr_data and not _is_conus:
        try:
            data['open_meteo'] = get_open_meteo_data(lat, lon)
        except Exception as e:
            logger.debug("Open-Meteo surface failed: %s", e)
        try:
            data['open_meteo_pressure_levels'] = get_open_meteo_pressure_levels(lat, lon)
        except Exception as e:
            logger.debug("Open-Meteo pressure levels failed: %s", e)

    return data

def convert_weather_conditions_to_severity(weather_data):
    """Convert real weather data to severity levels for our app."""
    severity = "low"
    probability = 0.1
    
    # Default values if we can't get accurate ones
    weather_type = "Unknown"
    precip_type = "None"
    precip_intensity = "None"
    
    # Set default weather metrics
    weather_metrics = {
        'weather_type': weather_type,
        'precipitation_type': precip_type,
        'precipitation_intensity': precip_intensity,
        'wind_shear': 25,  # Default wind shear
        'storm_motion': 20,  # Default storm motion
        'cape': 500,  # Default CAPE
        'helicity': 100,  # Default helicity
        'tornadic_probability': 0.01  # Default very low tornadic probability
    }
    
    try:
        cape_from_open_meteo = False
        shear_from_open_meteo = False
        # 0) HRRR (US CONUS) — highest quality; native 3-km SPC storm indices
        have_hrrr = bool(
            weather_data.get('hrrr_indices')
            and weather_data['hrrr_indices'].get('cape_source') == 'HRRR'
        )
        if have_hrrr:
            hrrr = weather_data['hrrr_indices']
            if hrrr.get('cape') is not None:
                weather_metrics['cape'] = max(0, min(6000, int(hrrr['cape'])))
                weather_metrics['cape_source'] = 'HRRR'
                if hrrr.get('cape_type'):
                    weather_metrics['cape_type'] = hrrr['cape_type']
            if hrrr.get('mucin') is not None:
                weather_metrics['mucin'] = hrrr['mucin']
            if hrrr.get('srh_03km') is not None:
                weather_metrics['helicity'] = hrrr['srh_03km']
                weather_metrics['srh_03km_m2_s2'] = hrrr['srh_03km']
            if hrrr.get('srh_01km') is not None:
                weather_metrics['srh_01km'] = hrrr['srh_01km']           # canonical key for DB save
                weather_metrics['srh_01km_m2_s2'] = hrrr['srh_01km']
            if hrrr.get('shear_06km_knots') is not None:
                weather_metrics['wind_shear'] = int(round(hrrr['shear_06km_knots']))
                weather_metrics['shear_06km_knots'] = hrrr['shear_06km_knots']
                shear_from_open_meteo = True  # prevent lower-priority sources from overwriting
            stp_hrrr = _compute_stp_from_hrrr(hrrr)
            if stp_hrrr is not None:
                weather_metrics['significant_tornado'] = round(stp_hrrr, 2)
            scp_hrrr = _compute_scp_from_hrrr(hrrr)
            if scp_hrrr is not None:
                weather_metrics['supercell_composite'] = round(scp_hrrr, 2)
            # Surface fields → all remaining ML weather features (replace Open-Meteo for US CONUS)
            if hrrr.get('t2m_c') is not None:
                weather_metrics['temperature'] = round(hrrr['t2m_c'] * 9.0 / 5.0 + 32.0, 1)
            if hrrr.get('d2m_c') is not None:
                weather_metrics['dewpoint'] = round(hrrr['d2m_c'] * 9.0 / 5.0 + 32.0, 1)
            if hrrr.get('rh2m_pct') is not None:
                weather_metrics['humidity'] = round(hrrr['rh2m_pct'], 1)
            if hrrr.get('psfc_hpa') is not None:
                weather_metrics['pressure'] = round(hrrr['psfc_hpa'], 1)
            if hrrr.get('pwat_mm') is not None:
                weather_metrics['precipitable_water'] = round(hrrr['pwat_mm'], 1)
            if hrrr.get('lapse_rate_c_km') is not None:
                weather_metrics['lapse_rate'] = hrrr['lapse_rate_c_km']
        # 1) RAP (US CONUS) - fallback when HRRR unavailable
        if not have_hrrr and weather_data.get('rap_indices'):
            rap = weather_data['rap_indices']
            if rap.get('cape') is not None:
                weather_metrics['cape'] = max(0, min(3500, int(rap['cape'])))
                weather_metrics['cape_source'] = 'RAP'
                logger.debug("CAPE from RAP: %s J/kg", weather_metrics['cape'])
            if rap.get('significant_tornado') is not None:
                weather_metrics['significant_tornado'] = round(rap['significant_tornado'], 2)
            if rap.get('supercell_composite') is not None:
                weather_metrics['supercell_composite'] = round(rap['supercell_composite'], 2)
        # 2) Open-Meteo (model/profile) - use when neither HRRR nor RAP available
        have_rap_cape = weather_metrics.get('cape_source') in ('HRRR', 'RAP')
        if not have_hrrr and not have_rap_cape and 'open_meteo' in weather_data and weather_data['open_meteo']:
            meteo = weather_data['open_meteo']
            hourly = meteo.get('hourly') or {}
            capes = hourly.get('cape') or []
            max_cape = None
            for v in capes[:48]:  # next 48 hours
                if v is not None and isinstance(v, (int, float)):
                    val = max(0, min(5000, int(float(v))))
                    max_cape = val if max_cape is None else max(max_cape, val)
            if max_cape is not None:
                weather_metrics['cape'] = max_cape
                cape_from_open_meteo = True
                weather_metrics['cape_source'] = 'model'
                logger.debug("CAPE from Open-Meteo hourly: %s J/kg", max_cape)
            # Prefer CAPE from pressure-level profile when available (MetPy = best quality).
            # Both parcels are computed: MUCAPE stays the headline `cape` (SPC mesoanalysis
            # convention, feeds SCP + rule gates), SBCAPE feeds STP below — the fixed-layer
            # STP formula is defined with surface-based CAPE, and feeding it MUCAPE
            # inflated STP for nocturnal/elevated storms (fixed 2026-08-10).
            sbcape_pl = None
            if weather_data.get('open_meteo_pressure_levels'):
                mu_result = _compute_mucape_from_open_meteo_pl(weather_data['open_meteo_pressure_levels'])
                sbcape_pl = _compute_sbcape_from_open_meteo_pl(weather_data['open_meteo_pressure_levels'])
                logger.debug("Profile CAPE: MU=%s SB=%s", mu_result, sbcape_pl)
                if mu_result is not None:
                    mucape, mucin = mu_result
                    weather_metrics['cape'] = mucape
                    weather_metrics['cape_source'] = 'profile'
                    weather_metrics['cape_type'] = 'MUCAPE'
                    weather_metrics['mucin'] = mucin
                    logger.debug("CAPE from profile (MUCAPE): %s J/kg (CIN %s)", mucape, mucin)
                elif sbcape_pl is not None:
                    weather_metrics['cape'] = sbcape_pl
                    weather_metrics['cape_source'] = 'profile'
                    weather_metrics['cape_type'] = 'SBCAPE'
                    logger.debug("CAPE from profile (SBCAPE): %s J/kg", sbcape_pl)
                elif cape_from_open_meteo:
                    weather_metrics['cape_source'] = 'model'
            elif cape_from_open_meteo:
                weather_metrics['cape_source'] = 'model'
            # Prefer GEFS (NCEP ensemble) over default Open-Meteo "model" for US when RAP wasn't used
            if weather_metrics.get('cape_source') == 'model' and weather_data.get('gefs_cape') and weather_data['gefs_cape'].get('cape') is not None:
                weather_metrics['cape'] = max(0, min(3500, int(weather_data['gefs_cape']['cape'])))
                weather_metrics['cape_source'] = 'GEFS'
                logger.debug("CAPE from GEFS (ensemble): %s J/kg", weather_metrics['cape'])
            # Wind shear: prefer 0-6 km bulk shear (MetPy) from pressure-level data; fallback to 10m vs 80m difference.
            bulk_shear_result = None
            if weather_data.get('open_meteo_pressure_levels'):
                bulk_shear_result = _compute_bulk_shear_from_open_meteo_pl(weather_data['open_meteo_pressure_levels'])
            if bulk_shear_result and bulk_shear_result.get('shear_06_km_knots') is not None:
                weather_metrics['wind_shear'] = int(round(bulk_shear_result['shear_06_km_knots']))
                weather_metrics['shear_06_km_knots'] = bulk_shear_result['shear_06_km_knots']
                if bulk_shear_result.get('shear_03_km_knots') is not None:
                    weather_metrics['shear_03_km_knots'] = bulk_shear_result['shear_03_km_knots']
                if bulk_shear_result.get('shear_01_km_knots') is not None:
                    weather_metrics['shear_01_km_knots'] = bulk_shear_result['shear_01_km_knots']
                shear_from_open_meteo = True
            else:
                # Fallback: 10m vs 80m wind difference -> knots (1 mph = 0.868976 kn).
                ws10 = hourly.get('wind_speed_10m') or []
                ws80 = hourly.get('wind_speed_80m') or []
                for i, (v10, v80) in enumerate(zip(ws10, ws80)):
                    if v10 is not None and v80 is not None and isinstance(v10, (int, float)) and isinstance(v80, (int, float)):
                        diff_mph = abs(float(v80) - float(v10))
                        wind_shear_knots = int(round(diff_mph * 0.868976))
                        weather_metrics['wind_shear'] = max(0, min(150, wind_shear_knots))
                        shear_from_open_meteo = True
                        break
            # Helicity: compute from pressure-level profile via MetPy when available (skip if HRRR set it)
            if (cape_from_open_meteo or shear_from_open_meteo) and not have_hrrr:
                srh = None
                if weather_data.get('open_meteo_pressure_levels'):
                    srh = _compute_srh_from_open_meteo_pl(weather_data['open_meteo_pressure_levels'])
                weather_metrics['helicity'] = srh if srh is not None else 0
            # Significant tornado parameter (MetPy) — skip if HRRR already computed STP.
            # STP gets SBCAPE (the parcel its formula is defined with); the headline
            # MUCAPE is only a last-resort fallback when the SB computation failed.
            if not have_hrrr and weather_data.get('open_meteo_pressure_levels') and weather_data.get('open_meteo') and weather_metrics.get('cape'):
                sig_tor_result = _compute_sig_tornado_from_pl(
                    weather_data['open_meteo_pressure_levels'],
                    weather_data['open_meteo'],
                    sbcape_pl if sbcape_pl is not None else weather_metrics['cape']
                )
                if sig_tor_result is not None:
                    if isinstance(sig_tor_result, dict):
                        weather_metrics['significant_tornado'] = round(sig_tor_result.get('stp', 0), 2)
                        if sig_tor_result.get('srh_01_km_m2_s2') is not None:
                            _srh01 = round(sig_tor_result['srh_01_km_m2_s2'], 1)
                            weather_metrics['srh_01_km_m2_s2'] = _srh01
                            weather_metrics.setdefault('srh_01km', _srh01)  # canonical key (HRRR wins if already set)
                        if sig_tor_result.get('shear_06_km_knots') is not None:
                            weather_metrics['shear_06_km_knots'] = sig_tor_result['shear_06_km_knots']
                    else:
                        weather_metrics['significant_tornado'] = round(sig_tor_result, 2)
            # Supercell composite parameter (MetPy) — skip if HRRR already computed SCP
            if not have_hrrr and weather_data.get('open_meteo_pressure_levels') and weather_metrics.get('cape'):
                scp_result = _compute_supercell_composite_from_pl(
                    weather_data['open_meteo_pressure_levels'],
                    weather_metrics['cape']
                )
                if scp_result is not None:
                    if isinstance(scp_result, dict):
                        weather_metrics['supercell_composite'] = round(scp_result.get('scp', 0), 2)
                        if weather_metrics.get('shear_06_km_knots') is None and scp_result.get('shear_06_km_knots') is not None:
                            weather_metrics['shear_06_km_knots'] = scp_result['shear_06_km_knots']
                        if scp_result.get('srh_03_km_m2_s2') is not None:
                            weather_metrics['srh_03_km_m2_s2'] = round(scp_result['srh_03_km_m2_s2'], 1)
                    else:
                        weather_metrics['supercell_composite'] = round(scp_result, 2)

        # If we have NWS data (US only), use it to enhance the assessment
        if 'nws_forecast' in weather_data and weather_data['nws_forecast']:
            nws = weather_data['nws_forecast']
            
            nws_forecast_text = nws.get('shortForecast', '').lower()
            nws_details = nws.get('detailedForecast', '').lower()
            
            # Update weather_type from NWS if we have it
            weather_type = nws.get('shortForecast', weather_type)
            weather_metrics['weather_type'] = weather_type
            
            # Update precipitation info based on NWS text
            if 'thunderstorm' in nws_forecast_text or 'thunder' in nws_forecast_text:
                precip_type = "Thunderstorm"
                weather_metrics['precipitation_type'] = precip_type
                if 'severe' in nws_forecast_text or 'heavy' in nws_forecast_text:
                    precip_intensity = "Heavy"
                    weather_metrics['precipitation_intensity'] = precip_intensity
                    severity = "high"
                    probability = 0.7
                else:
                    precip_intensity = "Moderate"
                    weather_metrics['precipitation_intensity'] = precip_intensity
                    severity = "moderate"
                    probability = 0.5
            elif 'rain' in nws_forecast_text:
                precip_type = "Rain"
                weather_metrics['precipitation_type'] = precip_type
                if 'heavy' in nws_forecast_text:
                    precip_intensity = "Heavy"
                    weather_metrics['precipitation_intensity'] = precip_intensity
                    severity = "moderate"
                    probability = 0.4
                else:
                    precip_intensity = "Light"
                    weather_metrics['precipitation_intensity'] = precip_intensity
                    severity = "low"
                    probability = 0.2
            elif 'snow' in nws_forecast_text:
                precip_type = "Snow"
                weather_metrics['precipitation_type'] = precip_type
                if 'heavy' in nws_forecast_text:
                    precip_intensity = "Heavy"
                    weather_metrics['precipitation_intensity'] = precip_intensity
                    severity = "moderate"
                    probability = 0.3
                else:
                    precip_intensity = "Light"
                    weather_metrics['precipitation_intensity'] = precip_intensity
                    severity = "low"
                    probability = 0.1
            
            temp_f = nws.get('temperature', 70)
            wind_speed = int(''.join(filter(str.isdigit, nws.get('windSpeed', '0')))) if 'windSpeed' in nws else 0
            weather_metrics['storm_motion'] = wind_speed
            
            # Determine tornadic probability based on NWS description.
            #
            # IMPORTANT — NWS forecast text is a *prior*, not evidence. Previously
            # this block would overwrite `probability` with 0.8 / 0.95 whenever
            # "severe thunderstorm" / "tornado warning" / etc. appeared in the
            # text, producing a wave of 80% / EXTREME false-positive predictions
            # on every SVR warning regardless of atmospheric support. The rule
            # now only nudges `tornadic_probability` (an input signal used
            # elsewhere) and never directly clamps the model's `probability`
            # output — the ML/physics blend decides the real number.
            tornadic_probability = 0.01  # Default very low

            if 'tornado warning' in nws_forecast_text or 'tornado warning' in nws_details:
                # Active NWS tornado warning — strong prior.
                tornadic_probability = 0.75
            elif 'tornado' in nws_forecast_text or 'tornado' in nws_details:
                # Word appears in text (watch / discussion / SPC narrative).
                tornadic_probability = 0.55
            elif any(term in nws_forecast_text or term in nws_details for term in
                    ['rotation', 'wall cloud', 'supercell', 'mesocyclone',
                     'funnel cloud']):
                tornadic_probability = 0.45
            elif any(term in nws_forecast_text or term in nws_details for term in
                    ['severe thunderstorm', 'damaging winds', 'large hail']):
                tornadic_probability = 0.25
            elif 'thunderstorm' in nws_forecast_text:
                tornadic_probability = 0.10
            
            weather_metrics['tornadic_probability'] = tornadic_probability
            
            # CAPE: estimate from NWS temp/dewpoint only when no higher-quality source already set it.
            # 'profile' added 2026-08-10: a MetPy pressure-level MUCAPE/SBCAPE could previously be
            # overwritten by this crude estimate when Open-Meteo hourly CAPE happened to be missing.
            if not cape_from_open_meteo and weather_metrics.get('cape_source') not in ('HRRR', 'RAP', 'profile'):
                dewpoint_f = temp_f - 10
                if precip_type == "Thunderstorm":
                    if precip_intensity == "Heavy" or 'severe' in nws_forecast_text:
                        dewpoint_f = temp_f - 5
                    else:
                        dewpoint_f = temp_f - 8
                elif 'humid' in nws_details or 'muggy' in nws_details:
                    dewpoint_f = temp_f - 7
                dewpoint_f = min(temp_f - 1, max(35, dewpoint_f))
                cape = estimate_cape_from_temp_dewpoint(temp_f, dewpoint_f)
                weather_metrics['cape'] = cape
                weather_metrics['cape_source'] = 'estimate'
                weather_metrics.pop('cape_type', None)   # estimate has no parcel flavor
                weather_metrics.pop('mucin', None)
                logger.debug("CAPE from NWS estimate: %s J/kg", cape)

            # Wind shear and helicity: only estimate from NWS when not already set from Open-Meteo.
            if not shear_from_open_meteo:
                wind_shear = int(max(5, min(150, wind_speed * 1.5)))
                weather_metrics['wind_shear'] = wind_shear
            if not (cape_from_open_meteo or shear_from_open_meteo):
                helicity = int(tornadic_probability * 300)
                weather_metrics['helicity'] = helicity

        # Confidence rating for indices (for UI): high = HRRR/RAP/profile; medium = model/profile; low = estimated
        if weather_metrics.get('cape_source') == 'HRRR':
            weather_metrics['indices_quality'] = 'high'
            weather_metrics['indices_source'] = 'HRRR 3-km (SPC standard)'
        elif weather_metrics.get('cape_source') == 'RAP':
            weather_metrics['indices_quality'] = 'high'
            weather_metrics['indices_source'] = 'RAP 13-km'
        elif weather_metrics.get('cape_source') == 'profile' and (weather_metrics.get('helicity') or 0) != 0:
            weather_metrics['indices_quality'] = 'high'
        elif weather_metrics.get('cape_source') in ('profile', 'model'):
            weather_metrics['indices_quality'] = 'medium'
        else:
            weather_metrics['indices_quality'] = 'low'
        if 'cape_source' not in weather_metrics:
            weather_metrics['cape_source'] = 'estimate'

        # Return the computed values
        return severity, probability, weather_metrics
        
    except Exception as e:
        logger.debug("Error converting weather conditions: %s", e)
        return "low", 0.1, weather_metrics

def get_tornado_risk_level(tornadic_probability):
    """Convert tornadic probability to a risk level.

    Thresholds are calibrated against our empirical false alarm ratio.
    Raising the Moderate floor from 30 % → 40 % cuts borderline predictions
    that were consistently false alarms while keeping true moderate signals.
    """
    if tornadic_probability < 0.005:
        return "None"
    elif tornadic_probability < 0.1:  # Very Low: <10 %
        return "Very Low"
    elif tornadic_probability < 0.4:  # Low: 10–39 % (was <30 %)
        return "Low"
    elif tornadic_probability < 0.6:  # Moderate: 40–59 % (was 30–49 %)
        return "Moderate"
    elif tornadic_probability < 0.75: # High: 60–74 % (was 50–69 %)
        return "High"
    else:                             # Extreme: 75 %+  (was 70 %+)
        return "Extreme"

def generate_risk_summary(weather_metrics, weather_data):
    """Generate a comprehensive risk summary based on real weather data."""
    tornadic_probability = weather_metrics.get('tornadic_probability', 0)
    wind_shear = weather_metrics.get('wind_shear', 0)
    helicity = weather_metrics.get('helicity', 0)
    cape = weather_metrics.get('cape', 0)
    precip_type = weather_metrics.get('precipitation_type', 'Unknown')
    
    # Get weather forecast description from NWS or Open-Meteo
    forecast_desc = "Clear conditions"
    if 'nws_forecast' in weather_data and weather_data['nws_forecast']:
        forecast_desc = weather_data['nws_forecast'].get('shortForecast', 'Clear conditions')
    elif 'open_meteo' in weather_data and weather_data['open_meteo'] and 'current' in weather_data['open_meteo']:
        code = weather_data['open_meteo']['current'].get('weather_code')
        if code is not None:
            forecast_desc = convert_open_meteo_weather_code(code)
    
    # For clear weather or minimal risk
    if tornadic_probability < 0.05:
        summary = ["Overall Risk: Minimal to None", 
                  f"Forecast: {forecast_desc}"]
                  
        # Add scientific explanations for low risk
        summary.append("Scientific Explanation: The atmosphere is currently stable for the following reasons:")
        
        if cape < 500:
            summary.append("- Low CAPE value (Convective Available Potential Energy): " +
                          f"{cape} J/kg is insufficient to support strong updrafts needed for severe thunderstorms.")
                          
        if wind_shear < 20:
            summary.append("- Minimal vertical wind shear: " +
                          f"Current wind shear of {wind_shear} knots is below the threshold needed for organizing storm rotation.")
                          
        if helicity < 100:
            summary.append("- Low helicity: " +
                          f"Current helicity of {helicity} m^2/s^2 indicates minimal potential for rotation in the atmosphere.")
                          
        if precip_type == "None" or precip_type == "Unknown":
            summary.append("- No precipitation detected: Clear conditions provide no triggering mechanism for storm development.")
        elif precip_type == "Rain" and weather_metrics.get('precipitation_intensity', '') == "Light":
            summary.append("- Light rain only: Current precipitation is not associated with storm development.")
        
        summary.append("RECOMMENDATION: Normal activities, no weather concerns")
        return summary
    
    risk_level = get_tornado_risk_level(tornadic_probability)
    
    summary = [f"Overall Risk: {risk_level}"]
    
    # Add the forecast
    summary.append(f"Forecast: {forecast_desc}")
    
    # Add scientific explanation for low risk (but not minimal)
    if risk_level == "Low":
        summary.append("Scientific Explanation: While some instability exists, conditions are not favorable for severe weather:")
        
        if cape < 1000:
            summary.append(f"- Moderate CAPE ({cape} J/kg): Some atmospheric instability, but below severe thresholds.")
            
        if wind_shear < 25:
            summary.append(f"- Limited wind shear ({wind_shear} knots): Insufficient to organize strong rotating storms.")
            
        if helicity < 150:
            summary.append(f"- Low helicity value ({helicity} m^2/s^2): Minimal rotational energy in the atmosphere.")
    
    # Add key risk factors for higher risks
    if tornadic_probability > 0.2:
        summary.append("Risk Factors:")
        if wind_shear > 30:
            summary.append(f"- Strong vertical wind shear ({wind_shear} knots) favorable for storm rotation")
        if helicity > 150:
            summary.append(f"- Enhanced helicity ({helicity} m^2/s^2) indicating rotational storm potential")
        if cape > 2000:
            summary.append(f"- High instability (CAPE: {cape} J/kg) supporting strong updrafts")
    
    # Add recommendation based on risk level
    if risk_level in ["Extreme", "High"]:
        summary.append("RECOMMENDATION: Take shelter immediately, monitor official warnings")
    elif risk_level == "Moderate":
        summary.append("RECOMMENDATION: Stay alert and prepared to take shelter, monitor for warnings")
    else:
        summary.append("RECOMMENDATION: Monitor conditions for changes")
        
    return summary

def get_platt_health_status():
    """Return a compact operator-facing status for Platt calibration."""
    try:
        model_path = getattr(tornado_ai, 'model_path', 'models/saved/tornado_ai')
        active_path = f"{model_path}_platt.json"
        rejection_log = os.path.join(os.path.dirname(model_path), "_platt_rejections.jsonl")
        attempt_log = os.path.join(os.path.dirname(model_path), "_platt_attempt_log.jsonl")
        active_exists = os.path.exists(active_path)
        rejected_artifacts = [
            name for name in os.listdir(os.path.dirname(model_path) or ".")
            if name.startswith(os.path.basename(model_path) + "_platt.rejected-")
        ]
        rejected = (os.path.exists(rejection_log) or bool(rejected_artifacts)) and not active_exists
        meta = {}
        meta_path = f"{model_path}_meta.json"
        if os.path.exists(meta_path):
            try:
                with open(meta_path, "r") as f:
                    meta = json.load(f)
            except Exception:
                meta = {}
        raw_probability_reliable = bool(active_exists) and not bool(meta.get('retrain_recommended'))
        return {
            'state': 'active' if active_exists else ('rejected' if rejected else 'bypassed'),
            'badge': 'Platt rejected' if rejected else None,
            'active_artifact': active_exists,
            'rejection_log': os.path.exists(rejection_log),
            'rejected_artifacts': rejected_artifacts,
            'attempt_log': os.path.exists(attempt_log),
            'bypass': os.getenv("CALM_PLATT_BYPASS", "true").strip().lower() != "false",
            'raw_probability_reliable': raw_probability_reliable,
            'validation_accuracy': meta.get('validation_accuracy'),
            'samples_used': meta.get('samples_used'),
            'retrain_recommended': meta.get('retrain_recommended'),
            'last_trained_utc': meta.get('last_trained_utc'),
        }
    except Exception as e:
        return {'state': 'unknown', 'error': str(e)[:120]}

@app.route('/health')
def health():
    """Health check endpoint — verifies Redis, DB, and model readiness."""
    checks = {}
    overall_ok = True

    # Redis: only required if REDIS_URL is configured
    redis_url = os.getenv('REDIS_URL')
    if redis_url:
        try:
            rc = get_redis_client()
            if rc:
                rc.ping()
                checks['redis'] = 'ok'
            else:
                checks['redis'] = 'error: client unavailable'
                overall_ok = False
        except Exception as e:
            checks['redis'] = f'error: {str(e)[:80]}'
            overall_ok = False
    else:
        checks['redis'] = 'not_configured'

    # SQLite DB
    try:
        conn = sqlite3.connect(DB_PATH, timeout=2)
        conn.execute('SELECT 1')
        conn.close()
        checks['db'] = 'ok'
    except Exception as e:
        checks['db'] = f'error: {str(e)[:80]}'
        overall_ok = False

    # Model
    model_loaded = (
        tornado_ai is not None
        and hasattr(tornado_ai, 'model')
        and tornado_ai.model is not None
    )
    checks['model'] = 'ok' if model_loaded else 'not_loaded'
    checks['platt'] = get_platt_health_status()

    status_code = 200 if overall_ok else 503
    return jsonify({'status': 'ok' if overall_ok else 'degraded', 'checks': checks}), status_code


@app.route('/')
def index():
    """Render the main application page."""
    return render_template('index.html')

@app.route('/tornado')
def tornado():
    """Render the dedicated tornado risk map page."""
    response = app.make_response(render_template('tornado.html'))
    # Prevent caching so users always get latest template (e.g. filter checkboxes)
    response.headers['Cache-Control'] = 'no-store, no-cache, must-revalidate, max-age=0'
    response.headers['Pragma'] = 'no-cache'
    response.headers['Expires'] = '0'
    return response

@app.route('/model-stats')
def model_stats():
    """Render the model statistics page."""
    return render_template('model_stats.html')


@app.route('/api/model/info', methods=['GET'])
def get_model_info():
    """Return current model and integration info for the model-stats page."""
    try:
        model_loaded = hasattr(tornado_ai, 'model') and tornado_ai.model is not None
        has_saved = os.path.exists(getattr(tornado_ai, 'model_path', '') + '_combined.h5') if getattr(tornado_ai, 'model_path', None) else False
        data_sources = [
            {'name': 'National Weather Service (NWS)', 'description': 'Active alerts (tornado/severe thunderstorm/flash flood warnings and watches)'},
            {'name': 'Open-Meteo', 'description': 'Weather and pressure-level data (CAPE, wind, temperature, dewpoint)'},
            {'name': 'NEXRAD Level III', 'description': 'Radar reflectivity via AWS S3 (unidata-nexrad-level3) and Siphon THREDDS fallback'},
            {'name': 'RainViewer', 'description': 'Radar imagery for model input'},
            {'name': 'MetPy', 'description': 'Skew-T soundings, hodographs, severe weather indices (SRH, shear)'},
            {'name': 'Nominatim (OpenStreetMap)', 'description': 'Zipcode to lat/lon geocoding'},
        ]
        if get_redis_client():
            data_sources.append({'name': 'Redis', 'description': 'Optional cache for predictions and alerts'})
        return jsonify({
            'status': 'success',
            'model_loaded': model_loaded,
            'model_saved_to_disk': has_saved,
            'architecture': 'ResNet50V2 (radar) + Dense (weather) → combined tornado probability & severity',
            'data_sources': data_sources,
        })
    except Exception as e:
        logger.warning(f"Model info error: {e}")
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/about')
def about():
    """Render the about page with FAQs."""
    return render_template('about.html')

@app.route('/privacy')
def privacy():
    """Privacy Policy page — required URL for App Store listing."""
    return render_template('privacy.html')

@app.route('/api/predict', methods=['GET', 'POST'])
def predict():
    """Handle weather prediction requests using real data from free weather APIs."""
    try:
        # Set a timeout for the entire function
        start_time = time.time()
        max_execution_time = 10  # maximum seconds to run
        
        # Initialize warning_message to None to fix reference error
        warning_message = None

        def normalize_location(raw_location):
            if not raw_location:
                return None
            lat = raw_location.get("latitude") or raw_location.get("lat")
            lon = raw_location.get("longitude") or raw_location.get("lon")
            return {
                "lat": lat,
                "lon": lon,
                "latitude": lat,
                "longitude": lon
            }

        def build_prediction_entry(location_label, lat, lon, risk_level_value,
                                   formation_chance_value, cape_value, helicity_value,
                                   wind_shear_value, timestamp_value, prediction_type="tornado",
                                   description=None):
            return {
                "id": f"zip-{location_label}-{int(time.time())}",
                "lat": lat,
                "lon": lon,
                "location": location_label,
                "risk_level": (risk_level_value or "low").lower(),
                "formation_chance": formation_chance_value,
                "cape": cape_value,
                "helicity": helicity_value,
                "wind_shear": wind_shear_value,
                "shear": f"{wind_shear_value} knots" if isinstance(wind_shear_value, (int, float)) else wind_shear_value,
                "is_ml_prediction": True,
                "timestamp": timestamp_value or datetime.now(timezone.utc).isoformat(),
                "prediction_type": prediction_type,
                "description": description
            }
        
        if request.method == 'POST':
            print("POST request to /api/predict received")
            data = request.json
            if not data:
                print("No JSON data received in POST request")
                return jsonify({"error": "No JSON data received"}), 400
                
            zipcode = data.get('zipcode')
            if not zipcode:
                print("No zipcode provided in POST request")
                return jsonify({"error": "No zipcode provided"}), 400
                
            timestamp = data.get('timestamp')
            if not timestamp:
                timestamp = datetime.now().isoformat()
                
            print(f"Processing request for zipcode: {zipcode}, timestamp: {timestamp}")
        else:
            # Default values for GET request (primarily for the tornado page)
            zipcode = '66049'  # Lawrence, KS - tornado alley
            timestamp = datetime.now().isoformat()
            print(f"GET request to /api/predict, using default zipcode: {zipcode}")

        # Convert zipcode to coordinates
        print(f"Looking up coordinates for zipcode: {zipcode}")
        location = get_coords_from_zipcode(zipcode)
        
        # Check execution time after zipcode lookup
        if time.time() - start_time > max_execution_time:
            print(f"Request for zipcode {zipcode} is taking too long, using fallback")
            # Fallback coordinates based on US ZIP code regions
            fallback_locations = {
                '0': {"latitude": 40.7128, "longitude": -74.0060},  # Northeast (NYC)
                '1': {"latitude": 42.3601, "longitude": -71.0589},  # Northeast (Boston)
                '2': {"latitude": 38.9072, "longitude": -77.0369},  # East Coast (DC)
                '3': {"latitude": 33.7490, "longitude": -84.3880},  # Southeast (Atlanta)
                '4': {"latitude": 39.1031, "longitude": -84.5120},  # Midwest (Cincinnati)
                '5': {"latitude": 30.2672, "longitude": -97.7431},  # South (Austin)
                '6': {"latitude": 39.0997, "longitude": -94.5786},  # Midwest (Kansas City)
                '604': {"latitude": 41.8781, "longitude": -87.6298},  # Chicago area
                '7': {"latitude": 41.8781, "longitude": -87.6298},  # Midwest (Chicago)
                '8': {"latitude": 44.9778, "longitude": -93.2650},  # Upper Midwest (Minneapolis)
                '9': {"latitude": 37.7749, "longitude": -122.4194}  # West Coast (SF)
            }
            
            # Try to find the most specific location match
            location = None
            for prefix_length in range(min(3, len(zipcode)), 0, -1):
                prefix = zipcode[:prefix_length]
                if prefix in fallback_locations:
                    location = fallback_locations[prefix]
                    print(f"Using fallback location for zipcode prefix {prefix}: {location}")
                    break
            
            # If no specific match found, use first digit
            if not location:
                first_digit = zipcode[0] if zipcode and len(zipcode) > 0 else '6'
                location = fallback_locations.get(first_digit, {"latitude": 39.8283, "longitude": -98.5795})  # Default to geographic center of US
                print(f"Using fallback location for zipcode first digit {first_digit}: {location}")
            
            # Add warning flag that we're using estimated location
            using_fallback_location = True
            warning_message = "Request is taking too long. Using approximate location and estimated data."
            
            # Create minimal response with fallback data
            tornadic_probability = 0.05 + (random.random() * 0.1)  # Random value between 0.05 and 0.15
            risk_level = get_tornado_risk_level(tornadic_probability)
            
            response = {
                "location": location,
                "severity": "Minor",
                "probability": tornadic_probability,
                "weather_type": "Thunderstorm",
                "description": warning_message,
                "risk_summary": [warning_message, "Using estimated weather conditions"],
                "tornadic_probability": tornadic_probability,
                "tornadic_metrics": {
                    "risk_level": risk_level,
                    "cape": 800,
                    "helicity": 100,
                    "vorticity": float(tornadic_probability * 10),
                    "mesocyclone_strength": float(tornadic_probability * 5),
                    "rotation_duration": 5,
                    "mesocyclone_diameter": 2,
                    "wall_cloud_presence": False,
                    "hook_echo_intensity": 1.0,
                    "rotation_height": 5000,
                    "vertical_extent": 8000,
                    "storm_motion": 25
                }
            }
            
            return jsonify(response)
        
        # If we couldn't find coordinates, use fallback values based on region
        if not location:
            print(f"Failed to find coordinates for zipcode: {zipcode}, using fallback")
            # Use fallback locations for common ZIP code prefixes
            first_digit = zipcode[0] if zipcode and len(zipcode) > 0 else '6'
            
            # Fallback coordinates based on US ZIP code regions
            fallback_locations = {
                '0': {"latitude": 40.7128, "longitude": -74.0060},  # Northeast (NYC)
                '1': {"latitude": 42.3601, "longitude": -71.0589},  # Northeast (Boston)
                '2': {"latitude": 38.9072, "longitude": -77.0369},  # East Coast (DC)
                '3': {"latitude": 33.7490, "longitude": -84.3880},  # Southeast (Atlanta)
                '4': {"latitude": 39.1031, "longitude": -84.5120},  # Midwest (Cincinnati)
                '5': {"latitude": 30.2672, "longitude": -97.7431},  # South (Austin)
                '6': {"latitude": 39.0997, "longitude": -94.5786},  # Midwest (Kansas City)
                '604': {"latitude": 41.8781, "longitude": -87.6298},  # Chicago area
                '7': {"latitude": 41.8781, "longitude": -87.6298},  # Midwest (Chicago)
                '8': {"latitude": 44.9778, "longitude": -93.2650},  # Upper Midwest (Minneapolis)
                '9': {"latitude": 37.7749, "longitude": -122.4194}  # West Coast (SF)
            }
            
            # Try to find the most specific location match
            location = None
            for prefix_length in range(min(3, len(zipcode)), 0, -1):
                prefix = zipcode[:prefix_length]
                if prefix in fallback_locations:
                    location = fallback_locations[prefix]
                    print(f"Using fallback location for zipcode prefix {prefix}: {location}")
                    break
            
            # If no specific match found, use first digit
            if not location:
                first_digit = zipcode[0] if zipcode and len(zipcode) > 0 else '6'
                location = fallback_locations.get(first_digit, {"latitude": 39.8283, "longitude": -98.5795})  # Default to geographic center of US
                print(f"Using fallback location for zipcode first digit {first_digit}: {location}")
            
            # Add warning flag that we're using estimated location
            using_fallback_location = True
        else:
            using_fallback_location = False
            print(f"Found coordinates for {zipcode}: {location}")
        
        # Check execution time after location processing
        if time.time() - start_time > max_execution_time:
            print(f"Request for zipcode {zipcode} is taking too long (after location processing), using fallback data")
            # Create minimal response with fallback data
            tornadic_probability = 0.05 + (random.random() * 0.1)  # Random value between 0.05 and 0.15
            risk_level = get_tornado_risk_level(tornadic_probability)
            
            normalized_location = normalize_location(location)
            location_label = f"ZIP {zipcode}" if zipcode else "Unknown"
            prediction_entry = build_prediction_entry(
                location_label=location_label,
                lat=normalized_location["lat"] if normalized_location else None,
                lon=normalized_location["lon"] if normalized_location else None,
                risk_level_value=risk_level,
                formation_chance_value=int(tornadic_probability * 100),
                cape_value=800,
                helicity_value=100,
                wind_shear_value=25,
                timestamp_value=timestamp,
                prediction_type="tornado",
                description="Estimated tornado risk based on fallback data."
            )
            
            response = {
                "location": normalized_location,
                "severity": "Minor",
                "risk_level": risk_level.lower(),
                "probability": tornadic_probability,
                "weather_type": "Thunderstorm",
                "description": "Request is taking too long. Using estimated weather data.",
                "risk_summary": ["Request timed out", "Using estimated weather conditions"],
                "tornadic_probability": tornadic_probability,
                "tornadic_metrics": {
                    "risk_level": risk_level,
                    "cape": 800,
                    "helicity": 100,
                    "vorticity": float(tornadic_probability * 10),
                    "mesocyclone_strength": float(tornadic_probability * 5),
                    "rotation_duration": 5,
                    "mesocyclone_diameter": 2,
                    "wall_cloud_presence": False,
                    "hook_echo_intensity": 1.0,
                    "rotation_height": 5000,
                    "vertical_extent": 8000,
                    "storm_motion": 25
                },
                "predictions": [prediction_entry]
            }
            
            return jsonify(response)
        
        # Get weather data from all available free APIs
        weather_data = get_weather_data(location['latitude'], location['longitude'], timestamp)
        
        # Final execution time check
        if time.time() - start_time > max_execution_time:
            print(f"Request for zipcode {zipcode} is taking too long (final stage), using fallback data")
            # Create minimal response with fallback data
            tornadic_probability = 0.05 + (random.random() * 0.1)  # Random value between 0.05 and 0.15
            risk_level = get_tornado_risk_level(tornadic_probability)
            
            normalized_location = normalize_location(location)
            location_label = f"ZIP {zipcode}" if zipcode else "Unknown"
            prediction_entry = build_prediction_entry(
                location_label=location_label,
                lat=normalized_location["lat"] if normalized_location else None,
                lon=normalized_location["lon"] if normalized_location else None,
                risk_level_value=risk_level,
                formation_chance_value=int(tornadic_probability * 100),
                cape_value=800,
                helicity_value=100,
                wind_shear_value=25,
                timestamp_value=timestamp,
                prediction_type="tornado",
                description="Estimated tornado risk based on fallback data."
            )
            
            response = {
                "location": normalized_location,
                "severity": "Minor",
                "risk_level": risk_level.lower(),
                "probability": tornadic_probability,
                "weather_type": "Thunderstorm",
                "description": "Request is taking too long. Using estimated weather data.",
                "risk_summary": ["Request timed out", "Using estimated weather conditions"],
                "tornadic_probability": tornadic_probability,
                "tornadic_metrics": {
                    "risk_level": risk_level,
                    "cape": 800,
                    "helicity": 100,
                    "vorticity": float(tornadic_probability * 10),
                    "mesocyclone_strength": float(tornadic_probability * 5),
                    "rotation_duration": 5,
                    "mesocyclone_diameter": 2,
                    "wall_cloud_presence": False,
                    "hook_echo_intensity": 1.0,
                    "rotation_height": 5000,
                    "vertical_extent": 8000,
                    "storm_motion": 25
                },
                "predictions": [prediction_entry]
            }
            
            return jsonify(response)
        
        # Convert real weather data to our format
        severity, probability, weather_metrics = convert_weather_conditions_to_severity(weather_data)
        
        # Generate risk summary
        risk_summary = generate_risk_summary(weather_metrics, weather_data)
        
        # Add warning to risk summary if we're using fallback data
        if warning_message:
            risk_summary.insert(0, f"⚠️ {warning_message}")
        
        # Create tornadic metrics based on real data
        tornadic_probability = weather_metrics.get('tornadic_probability', 0.01)
        risk_level = get_tornado_risk_level(tornadic_probability)
        
        # Generate tornadic metrics - mostly low values unless actual tornado risk
        vorticity = float(tornadic_probability * 10)
        mesocyclone_strength = float(tornadic_probability * 5)
        wall_cloud_presence = tornadic_probability > 0.3
        hook_echo_intensity = float(tornadic_probability * 10) if tornadic_probability > 0.2 else 0
        rotation_duration = int(tornadic_probability * 30) if tornadic_probability > 0.05 else 0
        mesocyclone_diameter = int(tornadic_probability * 5) if tornadic_probability > 0.05 else 0
        rotation_height = int(tornadic_probability * 15000) if tornadic_probability > 0.05 else 0
        vertical_extent = int(tornadic_probability * 15000) if tornadic_probability > 0.05 else 0
        
        # Create safe data sources object even if data is missing
        data_sources = {
            "nws_forecast": {
                "time": "N/A",
                "short_forecast": "N/A", 
                "temperature": "N/A",
                "wind_speed": "N/A"
            },
            "open_meteo": {
                "available": 'open_meteo' in weather_data and weather_data['open_meteo'] is not None
            }
        }
        
        # Update with actual data if available
        if 'nws_forecast' in weather_data and weather_data['nws_forecast']:
            nws_forecast = weather_data['nws_forecast']
            
            # Handle each field separately to avoid null values
            timeValue = nws_forecast.get('startTime', 'N/A')
            shortForecast = nws_forecast.get('shortForecast', 'N/A') 
            temperature = nws_forecast.get('temperature', 'N/A')
            windSpeed = nws_forecast.get('windSpeed', 'N/A')
            
            # Only use values that are not None or empty strings
            data_sources["nws_forecast"] = {
                "time": timeValue if timeValue and timeValue != "" else "N/A",
                "short_forecast": shortForecast if shortForecast and shortForecast != "" else "N/A",
                "temperature": temperature if temperature and str(temperature) != "" else "N/A",
                "wind_speed": windSpeed if windSpeed and str(windSpeed) != "" else "N/A"
            }
        
        normalized_location = normalize_location(location)
        location_label = f"ZIP {zipcode}" if zipcode else "Unknown"
        prediction_entry = build_prediction_entry(
            location_label=location_label,
            lat=normalized_location["lat"] if normalized_location else None,
            lon=normalized_location["lon"] if normalized_location else None,
            risk_level_value=risk_level,
            formation_chance_value=int(tornadic_probability * 100),
            cape_value=weather_metrics.get('cape', 0),
            helicity_value=weather_metrics.get('helicity', 0),
            wind_shear_value=weather_metrics.get('wind_shear', 0),
            timestamp_value=timestamp,
            prediction_type="tornado",
            description="Model tornado risk based on current forecast data."
        )

        predictions_list = [prediction_entry]

        # Create the response with real weather data
        response = {
            "location": normalized_location,
            "severity": severity,
            "risk_level": risk_level.lower(),
            "probability": probability,
            "weather_type": weather_metrics.get('weather_type', 'Unknown'),
            "description": "Weather data available from API sources",
            "risk_summary": risk_summary,
            
            # Basic metrics from real data
            "tornadic_probability": tornadic_probability,
            "precipitation_type": weather_metrics.get('precipitation_type', 'Unknown'),
            "precipitation_intensity": weather_metrics.get('precipitation_intensity', 'Unknown'),
            "wind_shear": weather_metrics.get('wind_shear', 0),
            "storm_motion": weather_metrics.get('storm_motion', 0),
            "cape": weather_metrics.get('cape', 0),
            "helicity": weather_metrics.get('helicity', 0),
            
            # Additional tornadic metrics
            "tornadic_metrics": {
                "risk_level": risk_level,
                "vorticity": vorticity,
                "mesocyclone_strength": mesocyclone_strength,
                "rotation_duration": rotation_duration,
                "mesocyclone_diameter": mesocyclone_diameter,
                "wall_cloud_presence": wall_cloud_presence,
                "hook_echo_intensity": hook_echo_intensity,
                "rotation_height": rotation_height,
                "vertical_extent": vertical_extent
            },
            
            # Additional data sources
            "data_sources": data_sources,
            "predictions": predictions_list,

            # Data quality metadata so the UI can inform users how reliable this is
            "data_quality": weather_metrics.get('indices_quality', 'low'),
            "cape_source": weather_metrics.get('cape_source', 'estimate'),
        }
        
        # Add detailed forecast if available
        if 'nws_forecast' in weather_data and weather_data['nws_forecast']:
            response["description"] = weather_data['nws_forecast'].get('detailedForecast', 'Weather data available from API sources')
        elif warning_message:
            response["description"] = warning_message

        return jsonify(response)

    except Exception as e:
        print(f"Error processing prediction: {e}")
        return jsonify({"error": str(e)}), 500

@app.route('/api/radar', methods=['POST'])
def process_radar():
    """Handle radar data processing requests."""
    try:
        data = request.get_json()
        radar_data = data.get('radar_data')
        
        if not radar_data:
            return jsonify({'error': 'Missing radar data'}), 400
            
        # Process radar data to detect patterns
        processed_data = radar_processor.process_radar_data(radar_data)
        
        # Enhance results with interpretation
        enhanced_results = {
            "patterns_detected": [],
            "risk_level": "none",
            "details": processed_data
        }
        
        # Add detected patterns to the list
        if processed_data['mesocyclone']['detected']:
            enhanced_results["patterns_detected"].append("mesocyclone")
            
        if processed_data['hook_echo']['detected']:
            enhanced_results["patterns_detected"].append("hook_echo")
            
        # Determine overall risk level - LOWERED THRESHOLDS
        if processed_data['mesocyclone']['detected'] and processed_data['hook_echo']['detected']:
            # Both detected - highest risk
            if processed_data['mesocyclone']['strength'] > 0.6 and processed_data['hook_echo']['confidence'] > 0.6:  # Reduced from 0.7
                enhanced_results["risk_level"] = "extreme"
            else:
                enhanced_results["risk_level"] = "high"
        elif processed_data['mesocyclone']['detected']:
            # Only mesocyclone detected - increased sensitivity
            if processed_data['mesocyclone']['strength'] > 0.6:  # Reduced from 0.7
                enhanced_results["risk_level"] = "high"
            else:
                enhanced_results["risk_level"] = "moderate"
        elif processed_data['hook_echo']['detected']:
            # Only hook echo detected - increased sensitivity
            if processed_data['hook_echo']['confidence'] > 0.6:  # Reduced from 0.7
                enhanced_results["risk_level"] = "moderate"
            else:
                enhanced_results["risk_level"] = "low"
        else:
            # Add weak rotation detection - NEW
            if processed_data['rotation_metrics']['max_rotation'] > 0.1:
                enhanced_results["patterns_detected"].append("weak_rotation")
                enhanced_results["risk_level"] = "low"
                
        # Add a human-readable summary
        pattern_text = " and ".join(enhanced_results["patterns_detected"])
        if pattern_text:
            enhanced_results["summary"] = f"Detected {pattern_text} - {enhanced_results['risk_level']} risk level"
        else:
            enhanced_results["summary"] = "No tornadic signatures detected"
            
        return jsonify(enhanced_results)
    except Exception as e:
        logger.error(f"Error processing radar data: {str(e)}")
        return jsonify({'error': str(e)}), 500

@app.route('/api/radar/live', methods=['GET'])
def get_live_radar():
    """Get live radar data and potential tornado formation spots."""
    try:
        # Get current weather conditions from NOAA
        weather_url = "https://api.weather.gov/alerts/active"
        headers = {
            'User-Agent': USER_AGENT,
            'Accept': 'application/geo+json'
        }
        
        response = requests.get(weather_url, headers=headers, timeout=10)
        response.raise_for_status()
        weather_data = response.json()
        
        # Extract severe weather alerts
        severe_weather_areas = []
        for feature in weather_data.get('features', []):
            properties = feature.get('properties', {})
            if properties.get('event') in ['Tornado Warning', 'Tornado Watch', 'Severe Thunderstorm Warning']:
                geometry = feature.get('geometry')
                if geometry:
                    severe_weather_areas.append({
                        'type': properties.get('event'),
                        'geometry': geometry,
                        'description': properties.get('description', ''),
                        'severity': properties.get('severity', '')
                    })
        
        # Get radar stations data
        radar_url = "https://api.weather.gov/radar/stations"
        response = requests.get(radar_url, headers=headers, timeout=10)
        response.raise_for_status()
        radar_data = response.json()
        
        # Process radar stations
        stations = []
        for feature in radar_data.get('features', []):
            station = feature['properties']
            coordinates = feature['geometry']['coordinates']
            
            # Check if station is in a severe weather area
            tornado_potential = 'none'
            for area in severe_weather_areas:
                if is_point_in_severe_weather_area(coordinates, area['geometry']):
                    if area['type'] == 'Tornado Warning':
                        tornado_potential = 'likely'
                    elif area['type'] == 'Tornado Watch':
                        tornado_potential = 'possible'
            
            stations.append({
                'id': station.get('id'),
                'name': station.get('name'),
                'coordinates': coordinates,
                'elevation': station.get('elevation', {}).get('value'),
                'status': station.get('status', 'unknown'),
                'tornado_potential': tornado_potential
            })
        
        # Get NEXRAD radar mosaic URL
        radar_mosaic_url = "https://opengeo.ncep.noaa.gov/geoserver/conus/conus_bref_qcd/ows?service=WMS&version=1.3.0&request=GetCapabilities"
        
        return jsonify({
            'status': 'success',
            'radar_stations': stations,
            'severe_weather_areas': severe_weather_areas,
            'radar_mosaic_url': radar_mosaic_url
        })
        
    except Exception as e:
        print(f"Error getting live radar data: {e}")
        return jsonify({
            'status': 'error',
            'message': str(e)
        }), 500

@app.route('/api/tornado/sounding', methods=['GET'])
def get_tornado_sounding():
    """Return Skew-T sounding image for lat, lon (from Open-Meteo pressure-level data)."""
    lat = request.args.get('lat', type=float)
    lon = request.args.get('lon', type=float)
    if lat is None or lon is None:
        return jsonify({'error': 'lat and lon required'}), 400
    png = _build_sounding_png(lat, lon)
    return _image_response(png, 'Sounding unavailable for this location')

# ---------------------------------------------------------------------------
# Iowa State Mesonet (IEM) NEXRAD composite radar frames
# ---------------------------------------------------------------------------
_iem_frames_cache: dict = {'data': None, 'ts': 0.0}
_IEM_FRAMES_TTL = 120  # 2 minutes

@app.route('/api/iem/frames', methods=['GET'])
def get_iem_frames():
    """Return the last ~12 IEM NEXRAD N0Q composite scan times (1 hour).

    Tries IEM's JSON radar availability API first; falls back to generating
    5-minute-interval times if that fails.  Response: {frames: [{time, utc}]}.
    """
    global _iem_frames_cache
    now = time.time()
    if _iem_frames_cache['data'] is not None and (now - _iem_frames_cache['ts']) < _IEM_FRAMES_TTL:
        return jsonify(_iem_frames_cache['data'])

    frames = []
    try:
        end_dt   = datetime.now(timezone.utc)
        start_dt = end_dt - timedelta(hours=1, minutes=5)
        url = (
            'https://mesonet.agron.iastate.edu/json/radar'
            f'?operation=available&product=N0Q&network=COMPOSITE'
            f'&start={start_dt.strftime("%Y-%m-%dT%H:%M:%SZ")}'
            f'&end={end_dt.strftime("%Y-%m-%dT%H:%M:%SZ")}'
        )
        r = requests.get(url, timeout=8, headers={'User-Agent': 'CALM-WeatherApp/1.0'})
        if r.ok:
            for item in r.json().get('data', []):
                raw = item.get('utcvalid', '')
                try:
                    dt = datetime.fromisoformat(raw.replace('+00', '+00:00'))
                    frames.append({
                        'time': int(dt.timestamp()),
                        'utc':  dt.strftime('%Y-%m-%dT%H:%M:%SZ'),
                    })
                except Exception:
                    pass
    except Exception as e:
        logger.warning('IEM frames API failed: %s', e)

    # Fallback: generate 5-minute-interval timestamps for the last hour
    if not frames:
        now_dt  = datetime.now(timezone.utc)
        minutes = (now_dt.minute // 5) * 5
        latest  = now_dt.replace(minute=minutes, second=0, microsecond=0)
        frames  = [
            {
                'time': int((latest - timedelta(minutes=i * 5)).timestamp()),
                'utc':  (latest - timedelta(minutes=i * 5)).strftime('%Y-%m-%dT%H:%M:%SZ'),
            }
            for i in range(12, -1, -1)
        ]

    data = {'frames': frames}
    _iem_frames_cache = {'data': data, 'ts': time.time()}
    return jsonify(data)


# RainViewer API proxy cache (https://www.rainviewer.com/api/weather-maps-api.html)
_rainviewer_cache = {'data': None, 'ts': 0}
RAINVIEWER_CACHE_TTL = 120  # 2 minutes

def _fetch_rainviewer_metadata():
    """Fetch RainViewer metadata while avoiding stale CDN edge responses."""
    now = time.time()
    r = requests.get(
        'https://api.rainviewer.com/public/weather-maps.json',
        params={'calm_cb': int(now // 60)},
        timeout=10,
        headers={
            'Cache-Control': 'no-cache',
            'Pragma': 'no-cache',
            'User-Agent': 'CALM-WeatherApp/1.0',
        },
    )
    r.raise_for_status()
    return r.json()

# ---------------------------------------------------------------------------
# IEM NEXRAD tile proxy — caches tiles so animation is smooth on repeat loops
# ---------------------------------------------------------------------------
_iem_tile_cache: dict = {}       # key: (utc, z, x, y) → (png_bytes, ts)
_IEM_TILE_TTL   = 10 * 60       # 10 minutes
_IEM_TILE_MAX   = 4000          # max entries before oldest is evicted

# Persistent session + semaphore — reuse TCP connections and cap concurrent
# outbound IEM requests so the WSGI thread pool never starves
import threading as _threading
from requests.adapters import HTTPAdapter as _HTTPAdapter

_iem_session = requests.Session()
_iem_adapter = _HTTPAdapter(pool_connections=8, pool_maxsize=16, max_retries=1)
_iem_session.mount('https://', _iem_adapter)
_iem_semaphore = _threading.Semaphore(16)  # max 16 concurrent outbound calls

def _tile_bbox_3857(z: int, x: int, y: int):
    """Convert Leaflet z/x/y tile indices to EPSG:3857 bounding box."""
    import math
    R = 6378137.0
    n = 2 ** z
    lon_w = x / n * 360.0 - 180.0
    lon_e = (x + 1) / n * 360.0 - 180.0
    lat_s = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * (y + 1) / n))))
    lat_n = math.degrees(math.atan(math.sinh(math.pi * (1 - 2 * y / n))))
    xw = math.radians(lon_w) * R
    xe = math.radians(lon_e) * R
    ys = math.log(math.tan(math.pi / 4 + math.radians(lat_s) / 2)) * R
    yn = math.log(math.tan(math.pi / 4 + math.radians(lat_n) / 2)) * R
    return xw, ys, xe, yn

@app.route('/api/radar/tile/<int:z>/<int:x>/<int:y>')
def proxy_iem_tile(z: int, x: int, y: int):
    """Proxy + cache IEM NEXRAD WMS tiles so animation loops smoothly.

    Query param: utc=YYYY-MM-DDTHH:MM:SSZ  (IEM TIME parameter)
    """
    utc = request.args.get('utc', '')
    cache_key = (utc, z, x, y)
    now = time.time()

    # Serve from cache if fresh
    entry = _iem_tile_cache.get(cache_key)
    if entry and (now - entry[1]) < _IEM_TILE_TTL:
        resp = make_response(entry[0])
        resp.headers['Content-Type'] = 'image/png'
        resp.headers['Cache-Control'] = f'public, max-age={_IEM_TILE_TTL}'
        return resp

    try:
        # Evict oldest entries if cache is full (snapshot keys to avoid race)
        if len(_iem_tile_cache) >= _IEM_TILE_MAX:
            try:
                snapshot = list(_iem_tile_cache.items())
                oldest = min(snapshot, key=lambda kv: kv[1][1])[0]
                _iem_tile_cache.pop(oldest, None)
            except (ValueError, KeyError):
                pass  # cache empty or concurrent modification — skip eviction

        xw, ys, xe, yn = _tile_bbox_3857(z, x, y)
        params = {
            'SERVICE':     'WMS',
            'VERSION':     '1.1.1',
            'REQUEST':     'GetMap',
            'LAYERS':      'nexrad-n0q-900913',
            'STYLES':      '',
            'FORMAT':      'image/png',
            'TRANSPARENT': 'TRUE',
            'SRS':         'EPSG:3857',
            'WIDTH':       '256',
            'HEIGHT':      '256',
            'BBOX':        f'{xw},{ys},{xe},{yn}',
        }
        if utc:
            params['TIME'] = utc
        with _iem_semaphore:
            r = _iem_session.get(
                'https://mesonet.agron.iastate.edu/cgi-bin/wms/nexrad/n0q.cgi',
                params=params,
                timeout=12,
                headers={'User-Agent': 'CALM-WeatherApp/1.0'},
            )
        r.raise_for_status()
        png = r.content
        _iem_tile_cache[cache_key] = (png, now)
    except Exception as e:
        logger.debug('IEM tile proxy error z=%s x=%s y=%s: %s', z, x, y, e)
        # Return 1×1 transparent PNG on error
        png = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82'

    resp = make_response(png)
    resp.headers['Content-Type'] = 'image/png'
    resp.headers['Cache-Control'] = f'public, max-age={_IEM_TILE_TTL}'
    return resp


@app.route('/api/rainviewer/frames', methods=['GET'])
def get_rainviewer_frames():
    """Proxy RainViewer weather-maps API (past 2 hours radar frames, 10-min steps). Used for single-site radar view in modal."""
    global _rainviewer_cache
    now = time.time()
    if _rainviewer_cache['data'] is not None and (now - _rainviewer_cache['ts']) < RAINVIEWER_CACHE_TTL:
        return jsonify(_rainviewer_cache['data'])
    try:
        data = _fetch_rainviewer_metadata()
        _rainviewer_cache = {'data': data, 'ts': now}
        return jsonify(data)
    except Exception as e:
        logger.warning("RainViewer API proxy failed: %s", e)
        return jsonify({'error': 'RainViewer unavailable', 'radar': {'past': []}}), 502


@app.route('/api/rainviewer/snapshot', methods=['GET'])
def get_rainviewer_snapshot():
    """Return a single RainViewer radar image centered on lat, lon for use as map overlay (e.g. when clicking a radar site)."""
    lat = request.args.get('lat', type=float)
    lon = request.args.get('lon', type=float)
    zoom = request.args.get('zoom', default=8, type=int)
    zoom = max(1, min(10, zoom))
    if lat is None or lon is None:
        return jsonify({'error': 'lat and lon required'}), 400
    global _rainviewer_cache
    now = time.time()
    if _rainviewer_cache['data'] is None or (now - _rainviewer_cache['ts']) > RAINVIEWER_CACHE_TTL:
        try:
            _rainviewer_cache = {'data': _fetch_rainviewer_metadata(), 'ts': time.time()}
        except Exception as e:
            logger.warning("RainViewer snapshot frames failed: %s", e)
            return jsonify({'error': 'RainViewer unavailable'}), 502
    data = _rainviewer_cache['data']
    past = (data.get('radar') or {}).get('past') or []
    if not past:
        return jsonify({'error': 'No RainViewer frames'}), 404
    frame = past[-1]
    host = (data.get('host') or 'https://tilecache.rainviewer.com').rstrip('/')
    path = (frame.get('path') or '').lstrip('/')
    # Coordinate-based tile: /512/{z}/{lat}/{lon}/{color}/1_1.png (color 2 = default, 1 = blue)
    url = f"{host}/{path}/512/{zoom}/{lat}/{lon}/2/1_1.png"
    try:
        img = requests.get(url, timeout=15)
        img.raise_for_status()
        r = Response(img.content, mimetype='image/png')
        r.headers['Cache-Control'] = 'no-store, max-age=60'
        return r
    except Exception as e:
        logger.warning("RainViewer snapshot fetch failed: %s", e)
        return jsonify({'error': 'Radar image unavailable'}), 502


RAINVIEWER_TILE_TTL = 7200  # 2 hours — tiles are immutable once published

@app.route('/api/rainviewer/tile/<path:tile_path>')
def proxy_rainviewer_tile(tile_path):
    """Proxy + Redis-cache RainViewer radar tiles so all workers share one copy.
    Leaflet template: /api/rainviewer/tile/v2/radar/<hash>/{z}/{x}/{y}
    We append /256/.../4/1_1.png internally.
    """
    # tile_path is e.g. "v2/radar/<hash>/z/x/y" — split z/x/y off the end
    parts = tile_path.rstrip('/').rsplit('/', 3)
    if len(parts) != 4:
        return '', 400
    frame_path, z, x, y = parts
    url = f'https://tilecache.rainviewer.com/{frame_path}/512/{z}/{x}/{y}/6/1_1.png'

    cache_key = f'calm:rvtile:{frame_path}/{z}/{x}/{y}'
    cached = _redis_image_get(cache_key)
    if cached:
        resp = make_response(cached)
        resp.headers['Content-Type'] = 'image/png'
        resp.headers['Cache-Control'] = 'public, max-age=7200'
        return resp
    BLANK_PNG = b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82'
    try:
        r = requests.get(url, timeout=30, headers={'User-Agent': 'CALM/1.0'})
        if r.status_code != 200:
            resp = make_response(BLANK_PNG)
            resp.headers['Content-Type'] = 'image/png'
            return resp
        _redis_image_set(cache_key, r.content, RAINVIEWER_TILE_TTL)
        resp = make_response(r.content)
        resp.headers['Content-Type'] = 'image/png'
        resp.headers['Cache-Control'] = 'public, max-age=7200'
        return resp
    except Exception as e:
        logger.warning("RainViewer tile proxy failed %s: %s", tile_path, e)
        resp = make_response(BLANK_PNG)
        resp.headers['Content-Type'] = 'image/png'
        return resp


_MRMS_BLANK_TILE = (
    b'\x89PNG\r\n\x1a\n\x00\x00\x00\rIHDR\x00\x00\x00\x01\x00\x00\x00\x01\x08\x06'
    b'\x00\x00\x00\x1f\x15\xc4\x89\x00\x00\x00\nIDATx\x9cc\x00\x01\x00\x00\x05\x00'
    b'\x01\r\n-\xb4\x00\x00\x00\x00IEND\xaeB`\x82'
)


@app.route('/api/mrms/tiles/status', methods=['GET'])
def mrms_tiles_status():
    """Availability probe — the map uses this to fall back to RainViewer
    automatically when MRMS tiles are disabled or the grid can't be loaded."""
    try:
        from utils.mrms_fetcher import reflectivity_status
        return jsonify(reflectivity_status())
    except Exception as e:
        logger.debug("mrms tile status failed: %s", e)
        return jsonify({'available': False, 'reason': 'error'})


@app.route('/api/mrms/frames', methods=['GET'])
def mrms_frames():
    """Animation frames the MRMS loop can play (oldest->newest).

    Frames are decoded in the background (~10 s each, kept zlib-compressed at
    ~1.2 MB), so this list grows after the map is first opened and shrinks back
    to nothing once nobody is watching.
    """
    try:
        from utils.mrms_fetcher import get_frame_list, reflectivity_status
        st = reflectivity_status()
        if not st.get('available'):
            return jsonify({'available': False, 'frames': []})
        return jsonify({'available': True, 'frames': get_frame_list()})
    except Exception as e:
        logger.debug("mrms frames failed: %s", e)
        return jsonify({'available': False, 'frames': []})


@app.route('/api/mrms/tile/<int:z>/<int:x>/<int:y>.png')
def mrms_reflectivity_tile(z, x, y):
    """MRMS composite-reflectivity XYZ tile, resampled from the 0.01 deg grid.

    Replaces the RainViewer proxy above at high zoom: RainViewer serves a
    "Zoom Level Not Supported" placeholder beyond z7, so anything deeper was a
    stretched bitmap. Redis-cached per (grid valid time, z, x, y) so all workers
    share one render and a new MRMS frame invalidates naturally.
    """
    if z < 1 or z > 12 or x < 0 or y < 0 or x >= 2 ** z or y >= 2 ** z:
        return '', 400
    try:
        from utils.mrms_fetcher import render_reflectivity_tile, newest_frame_stamp
        frame = request.args.get('t') or None      # animation frame stamp
        # Cache key must not trigger a decode — read the store, never parse.
        key_stamp = frame or newest_frame_stamp() or 'warming'
        cache_key = f'calm:mrmstile:{key_stamp}:{z}/{x}/{y}'
        cached = _redis_image_get(cache_key)
        if cached is not None:
            resp = make_response(cached)
            resp.headers['Content-Type'] = 'image/png'
            resp.headers['Cache-Control'] = 'public, max-age=150'
            return resp

        png, _valid = render_reflectivity_tile(z, x, y, stamp=frame)
        if png is None:
            png = _MRMS_BLANK_TILE        # off-grid or no echo — transparent
        # A past frame never changes, so its tiles can outlive the live one's.
        _redis_image_set(cache_key, png, 900 if frame else 180)
        resp = make_response(png)
        resp.headers['Content-Type'] = 'image/png'
        resp.headers['Cache-Control'] = 'public, max-age=150'
        return resp
    except Exception as e:
        logger.warning("MRMS tile %s/%s/%s failed: %s", z, x, y, e)
        resp = make_response(_MRMS_BLANK_TILE)
        resp.headers['Content-Type'] = 'image/png'
        return resp


@app.route('/api/radar/stations', methods=['GET'])
def get_radar_stations():
    """Return list of all NEXRAD (WSR-88D) radar sites for the map: id, lat, lon."""
    stations = _get_nexrad_stations()
    return jsonify(stations)


@app.route('/api/tornado/nexrad', methods=['GET'])
def get_tornado_nexrad():
    """Return NEXRAD Level 3 reflectivity image for nearest radar to lat, lon."""
    lat = request.args.get('lat', type=float)
    lon = request.args.get('lon', type=float)
    force = request.args.get('force', default=0, type=int) == 1
    if lat is None or lon is None:
        return jsonify({'error': 'lat and lon required'}), 400
    png, meta = _build_nexrad_l3_png(lat, lon, force=force, return_meta=True)
    resp = _image_response(png, 'NEXRAD data unavailable for this location', max_age=300)
    # Scan valid-time so the UI can render it in the viewer's own timezone.
    # The image itself only carries a UTC stamp, which most users can't read
    # and which hides how stale the scan is.
    if png is not None and meta:
        if meta.get('scan_time'):
            resp.headers['X-CALM-Radar-Scan-Time'] = str(meta['scan_time'])
        if meta.get('site'):
            resp.headers['X-CALM-Radar-Site'] = str(meta['site'])
        resp.headers['Access-Control-Expose-Headers'] = 'X-CALM-Radar-Scan-Time, X-CALM-Radar-Site'
    return resp


@app.route('/api/tornado/nexrad-srv', methods=['GET'])
def get_tornado_nexrad_srv():
    """Return NEXRAD Level 3 Storm-Relative Velocity image for nearest radar to lat, lon."""
    lat = request.args.get('lat', type=float)
    lon = request.args.get('lon', type=float)
    force = request.args.get('force', default=0, type=int) == 1
    if lat is None or lon is None:
        return jsonify({'error': 'lat and lon required'}), 400
    png, meta = _build_nexrad_srv_png(lat, lon, force=force, return_meta=True)
    resp = _image_response(png, 'Velocity data unavailable for this location', max_age=300)
    # Tell the client which product it actually got. The fallback chain is
    # N0S -> N0U -> N0V and only N0S is storm-relative, so the UI must not
    # assume "SRV" — it reads these headers to label the panel correctly.
    if png is not None and meta:
        resp.headers['X-CALM-Radar-Product'] = str(meta.get('product') or 'unknown')
        resp.headers['X-CALM-Radar-Product-Code'] = str(meta.get('product_code') if meta.get('product_code') is not None else '')
        resp.headers['X-CALM-Radar-Storm-Relative'] = 'true' if meta.get('storm_relative') else 'false'
        resp.headers['X-CALM-Radar-Label'] = str(meta.get('label') or 'Velocity')
        if meta.get('site'):
            resp.headers['X-CALM-Radar-Site'] = str(meta['site'])
        if meta.get('scan_time'):
            resp.headers['X-CALM-Radar-Scan-Time'] = str(meta['scan_time'])
        resp.headers['Access-Control-Expose-Headers'] = (
            'X-CALM-Radar-Product, X-CALM-Radar-Product-Code, '
            'X-CALM-Radar-Storm-Relative, X-CALM-Radar-Label, X-CALM-Radar-Site, '
            'X-CALM-Radar-Scan-Time')
    return resp


def _image_response(png, default_error='Unavailable', max_age=900):
    """Return PNG response with browser-cache headers, or 404 if png is None."""
    if png is None:
        return jsonify({'error': default_error}), 404
    r = Response(png, mimetype='image/png')
    r.headers['Cache-Control'] = f'public, max-age={max_age}'
    return r

@app.route('/api/tornado/hodograph', methods=['GET'])
def get_tornado_hodograph():
    """Return hodograph image for lat, lon (from Open-Meteo pressure-level wind)."""
    lat = request.args.get('lat', type=float)
    lon = request.args.get('lon', type=float)
    if lat is None or lon is None:
        return jsonify({'error': 'lat and lon required'}), 400
    png = _build_hodograph_png(lat, lon)
    return _image_response(png, 'Hodograph unavailable for this location')

@app.route('/api/tornado/indices', methods=['GET'])
def get_tornado_indices():
    """Return severe weather indices infographic for lat, lon."""
    lat = request.args.get('lat', type=float)
    lon = request.args.get('lon', type=float)
    if lat is None or lon is None:
        return jsonify({'error': 'lat and lon required'}), 400
    png = _build_indices_png(lat, lon)
    return _image_response(png, 'Indices unavailable for this location')


def _get_indices_json(lat, lon):
    """Return severe weather indices as dict with units and data_time for researchers/chasers."""
    try:
        weather_data = get_weather_data(lat, lon)
        _, _, metrics = convert_weather_conditions_to_severity(weather_data)
        data_time = None
        if weather_data.get('open_meteo') and weather_data['open_meteo'].get('hourly', {}).get('time'):
            times = weather_data['open_meteo']['hourly']['time']
            if times and isinstance(times, list) and len(times) > 0:
                data_time = times[0] if isinstance(times[0], str) else str(times[0])
        quality = metrics.get('indices_quality', 'low')
        cape_src = metrics.get('cape_source', 'estimate')
        out = {
            'lat': lat,
            'lon': lon,
            'data_time': data_time,
            'cape_j_kg': metrics.get('cape', 0),
            'helicity_m2_s2': metrics.get('helicity', 0),
            'wind_shear_knots': metrics.get('wind_shear', 0),
            'significant_tornado': metrics.get('significant_tornado') if metrics.get('significant_tornado') is not None else 0,
            'supercell_composite': metrics.get('supercell_composite') if metrics.get('supercell_composite') is not None else 0,
            'confidence_rating': quality,
            'cape_source': cape_src,
            'units': {
                'cape': 'J/kg',
                'helicity': 'm²/s² (0-3 km SRH)',
                'wind_shear': 'knots',
                'significant_tornado': 'dimensionless (MetPy STP)',
                'supercell_composite': 'dimensionless (MetPy SCP)',
            },
        }
        # Three naming conventions across the codebase (sig_tor, HRRR alias, canonical).
        # Check all three so a cache miss → live fetch always surfaces the value.
        # Use next(...) with explicit is-not-None so a legitimate 0 m²/s² isn't skipped.
        # Always emit srh_01km (canonical key) — frontend renders it as "--" when null
        # so the ingredient row is always present and the list is stable across all views.
        _srh01_val = next(
            (metrics[k] for k in ('srh_01_km_m2_s2', 'srh_01km', 'srh_01km_m2_s2')
             if metrics.get(k) is not None),
            None
        )
        out['srh_01km'] = _srh01_val          # canonical — always present (None → "--" in UI)
        out['srh_01_km_m2_s2'] = _srh01_val   # legacy alias for backwards compatibility
        out['units']['srh_01_km'] = 'm²/s²'
        if metrics.get('shear_06_km_knots') is not None:
            out['shear_06_km_knots'] = metrics['shear_06_km_knots']
            out['units']['shear_06_km'] = 'knots'
        if metrics.get('shear_03_km_knots') is not None:
            out['shear_03_km_knots'] = metrics['shear_03_km_knots']
            out['units']['shear_03_km'] = 'knots'
        if metrics.get('shear_01_km_knots') is not None:
            out['shear_01_km_knots'] = metrics['shear_01_km_knots']
            out['units']['shear_01_km'] = 'knots'
        if metrics.get('srh_03_km_m2_s2') is not None:
            out['srh_03_km_m2_s2'] = metrics['srh_03_km_m2_s2']
            out['units']['srh_03_km'] = 'm²/s²'
        logger.info(
            "Indices lat=%.4f lon=%.4f CAPE=%s source=%s (SRH=%s shear=%s)",
            lat, lon,
            out.get('cape_j_kg'),
            out.get('cape_source'),
            out.get('helicity_m2_s2'),
            out.get('wind_shear_knots'),
        )
        return out
    except Exception as e:
        logger.warning("Indices JSON failed: %s", e)
        return None


_INDICES_CACHE_TTL = 20 * 60  # 20 minutes — HRRR updates hourly, 20 min is a safe balance


def _indices_cache_key(lat, lon):
    """Redis key for indices, rounded to a ~5 km grid (0.05°).
    HRRR itself is 3 km so 5 km is within one grid cell; coarsening means
    when a user clicks two spots a mile apart (common when exploring a
    storm) the second click hits the warm cache instead of re-fetching."""
    return f"calm:indices:{round(float(lat) / 0.05) * 0.05:.2f}:{round(float(lon) / 0.05) * 0.05:.2f}"


def _cache_indices(lat, lon, data):
    """Write indices data to Redis. Called at scan time so clicks are instant."""
    try:
        rc = get_redis_client()
        if rc and data:
            rc.set(_indices_cache_key(lat, lon), json.dumps(data), ex=_INDICES_CACHE_TTL)
    except Exception:
        pass


@app.route('/api/overlay/hrrr', methods=['GET'])
def get_hrrr_overlay():
    """HRRR variable overlay PNG for Leaflet L.imageOverlay.

    GET /api/overlay/hrrr?var=cape&format=png  → transparent PNG (Leaflet overlay)
    GET /api/overlay/hrrr?var=cape             → JSON {url, bounds, variable}

    var: cape | helicity | shear | dewpoint | stp   (default: cape)
    Bounds are always the fixed CONUS box [south=24, west=-125, north=50, east=-66].
    """
    variable = request.args.get('var', 'cape').lower()
    if variable not in ('cape', 'helicity', 'shear', 'dewpoint', 'stp'):
        return jsonify({'error': 'var must be one of: cape, helicity, shear, dewpoint, stp'}), 400

    fmt = request.args.get('format', 'json')
    if fmt == 'png':
        png, _ = _build_hrrr_overlay_png(variable)
        return _image_response(png, f'HRRR {variable} overlay unavailable',
                               max_age=_HRRR_OVERLAY_TTL)

    png, bounds = _build_hrrr_overlay_png(variable)
    if png is None:
        return jsonify({'error': f'HRRR {variable} data unavailable'}), 503
    return jsonify({
        'variable':  variable,
        'url':       f'/api/overlay/hrrr?var={variable}&format=png',
        'bounds':    bounds,   # [south, west, north, east]
        'cache_ttl': _HRRR_OVERLAY_TTL,
    })




@app.route('/api/tornado/indices/json', methods=['GET'])
def get_tornado_indices_json():
    """Return full severe weather indices as JSON for chasers/researchers."""
    lat = request.args.get('lat', type=float)
    lon = request.args.get('lon', type=float)
    if lat is None or lon is None:
        return jsonify({'error': 'lat and lon required'}), 400

    # Serve from Redis cache if available — avoids slow HRRR/NWS fetches on every click
    try:
        rc = get_redis_client()
        if rc:
            cached = rc.get(_indices_cache_key(lat, lon))
            if cached:
                return jsonify(json.loads(cached))
    except Exception:
        pass

    data = _get_indices_json(lat, lon)
    if data is None:
        return jsonify({'error': 'Indices unavailable for this location'}), 404

    # Populate cache for next request
    _cache_indices(lat, lon, data)
    return jsonify(data)


def _build_insight_text(indices):
    """Generate a plain-language storm synopsis for the /api/tornado/explain endpoint.
    Written for a general audience: technical terms are either omitted or explained
    immediately in parentheses. Mirrors the philosophy of narrativeLib.js."""
    if not indices or indices.get('lat') is None:
        return "Atmospheric data is unavailable for this location."

    cape  = float(indices.get('cape_j_kg') or 0)
    srh   = float(indices.get('helicity_m2_s2') or 0)
    shear = float(indices.get('wind_shear_knots') or 0)
    stp   = indices.get('significant_tornado')
    scp   = indices.get('supercell_composite')
    quality  = (indices.get('confidence_rating') or 'low').lower()
    cape_src = (indices.get('cape_source') or 'estimate').lower()
    estimated = (quality == 'low' or cape_src == 'estimate')

    stp_f = float(stp) if stp is not None else 0.0
    scp_f = float(scp) if scp is not None else 0.0

    # ── Lead sentence — overall threat level ──────────────────────────────
    if stp_f >= 2.0 or srh >= 300 or (stp_f >= 1.0 and srh >= 200):
        lead = ("The atmosphere at this location is showing strong signals associated with "
                "tornado-producing storms — multiple key ingredients are present at the same time.")
    elif stp_f >= 1.0 or srh >= 200 or (shear >= 35 and srh >= 150):
        lead = ("The atmosphere at this location has crossed into a range CALM watches for "
                "tornado development — conditions are supportive of organized rotating storms.")
    elif srh >= 150 or shear >= 25 or stp_f >= 0.5:
        lead = ("Conditions at this location are marginally supportive of organized thunderstorms. "
                "Some tornado ingredients are present, though not at full strength.")
    elif cape >= 1500 or shear >= 20:
        lead = ("The atmosphere has enough energy and wind structure to support strong storms, "
                "though tornado-specific conditions are not fully in place.")
    else:
        lead = ("Atmospheric readings at this location are below the thresholds CALM watches "
                "for tornado risk. Ordinary thunderstorms remain possible.")

    # ── Energy sentence (CAPE) ─────────────────────────────────────────────
    if estimated and cape < 1000:
        energy_note = (f"Storm energy (roughly {int(cape)} units on the meteorological scale) "
                       f"appears low in the model data, but this can be an underestimate — "
                       f"radar may still show active or severe storms even when model data suggests low energy.")
    elif cape < 500:
        energy_note = ("Storm energy available to updrafts is limited at the moment.")
    elif cape < 1500:
        energy_note = (f"There is a moderate amount of energy available to storm updrafts "
                       f"({int(cape)} J/kg) — enough to support organized thunderstorms.")
    elif cape < 3000:
        energy_note = (f"Storm energy is strong ({int(cape)} J/kg) — favorable for powerful "
                       f"updrafts and significant severe weather.")
    else:
        energy_note = (f"Storm energy is very high ({int(cape)} J/kg) — the kind of fuel that "
                       f"historically powers violent, long-track tornadoes.")

    # ── Rotation sentence (SRH + STP) ─────────────────────────────────────
    if srh >= 300 or stp_f >= 2.0:
        rotation_note = (f"Wind rotation near the ground is intense "
                         f"({int(srh)} m²/s² helicity) — a strong signal that storms in this area "
                         f"could quickly develop violent rotation.")
    elif srh >= 200 or stp_f >= 1.0:
        rotation_note = (f"Low-level wind rotation is strong ({int(srh)} m²/s²) — the kind of "
                         f"wind shear pattern that feeds tornado formation.")
    elif srh >= 100:
        rotation_note = (f"Some low-level wind rotation is present ({int(srh)} m²/s²), "
                         f"though it has not reached the level typically associated with "
                         f"tornado-producing storms.")
    else:
        rotation_note = ("Low-level wind rotation is minimal at this time.")

    # ── Organization note (SCP) ───────────────────────────────────────────
    org_note = None
    if scp_f >= 3.0:
        org_note = ("Storm organization potential is very high — conditions strongly favor "
                    "a long-lived rotating thunderstorm (supercell).")
    elif scp_f >= 1.0:
        org_note = ("Storm organization is favorable — a rotating thunderstorm (supercell) "
                    "is possible in this environment.")

    # ── Data quality caveat ───────────────────────────────────────────────
    caveat = None
    if estimated:
        caveat = ("Note: some of these readings are model estimates rather than direct "
                  "measurements. Always check current radar and official NWS alerts alongside "
                  "these values.")

    parts = [lead, energy_note, rotation_note]
    if org_note:
        parts.append(org_note)
    if caveat:
        parts.append(caveat)
    return ' '.join(parts)


@app.route('/api/tornado/explain', methods=['GET'])
def get_tornado_explain():
    """Return plain-language insight about the sounding, hodograph, and indices for this location."""
    lat = request.args.get('lat', type=float)
    lon = request.args.get('lon', type=float)
    if lat is None or lon is None:
        return jsonify({'error': 'lat and lon required'}), 400
    indices = _get_indices_json(lat, lon)
    if indices is None:
        return jsonify({'error': 'Indices unavailable', 'insight': 'Data unavailable for this location.'}), 404
    insight = _build_insight_text(indices)
    return jsonify({'insight': insight, 'indices': indices})


@app.route('/api/tornado/explain/chat', methods=['POST'])
def post_tornado_explain_chat():
    """Answer a user question about the current location's sounding/indices. Uses OpenAI if OPENAI_API_KEY is set."""
    data = request.get_json() or {}
    lat = data.get('lat') if isinstance(data.get('lat'), (int, float)) else request.args.get('lat', type=float)
    lon = data.get('lon') if isinstance(data.get('lon'), (int, float)) else request.args.get('lon', type=float)
    message = (data.get('message') or data.get('question') or '').strip()
    if lat is None or lon is None:
        return jsonify({'error': 'lat and lon required'}), 400
    indices = _get_indices_json(lat, lon)
    if indices is None:
        return jsonify({'error': 'Indices unavailable', 'reply': 'No data for this location.'}), 404

    # If no question, return rule-based insight
    if not message:
        reply = _build_insight_text(indices)
        return jsonify({'reply': reply})

    api_key = os.environ.get('OPENAI_API_KEY')
    if not api_key:
        reply = (
            "AI chat is not configured (no OPENAI_API_KEY). "
            "Here's a quick summary: " + _build_insight_text(indices)
        )
        return jsonify({'reply': reply})

    try:
        try:
            from openai import OpenAI
        except ImportError:
            reply = (
                "Install the openai package (pip install openai) and set OPENAI_API_KEY for AI answers. "
                "Summary: " + _build_insight_text(indices)
            )
            return jsonify({'reply': reply})
        client = OpenAI(api_key=api_key)
        prompt = (
            "You are a concise weather analyst explaining sounding and hodograph data to the user. "
            "Current location indices (approximate): "
            f"CAPE={indices.get('cape_j_kg', 0)} J/kg, "
            f"0-3 km SRH={indices.get('helicity_m2_s2', 0)} m²/s², "
            f"wind shear={indices.get('wind_shear_knots', 0)} kt. "
            f"STP={indices.get('significant_tornado')}, SCP={indices.get('supercell_composite')}. "
            "The user has the Skew-T (sounding), hodograph, and indices charts in front of them. "
            "Answer in 2–4 short sentences; be accurate and avoid hype.\n\nUser question: " + message
        )
        model = os.environ.get('OPENAI_MODEL', 'gpt-4o-mini')
        resp = client.chat.completions.create(
            model=model,
            messages=[{"role": "user", "content": prompt}],
            max_tokens=300,
        )
        reply = (resp.choices[0].message.content or '').strip() if resp.choices else ''
        if not reply:
            reply = _build_insight_text(indices)
        return jsonify({'reply': reply})
    except Exception as e:
        logger.warning("Explain chat failed: %s", e)
        return jsonify({
            'reply': "Sorry, I couldn't get an AI response. " + _build_insight_text(indices),
            'error': str(e),
        })


@app.route('/api/tornado/radar-pattern-analysis', methods=['GET'])
def get_radar_pattern_analysis():
    """Return radar pattern analysis for a point: NEXRAD-based hook echo detection and
    TorNet-style ML assessment (radar + env), for display in the NEXRAD/sounding panel."""
    lat = request.args.get('lat', type=float)
    lon = request.args.get('lon', type=float)
    if lat is None or lon is None:
        return jsonify({'error': 'lat and lon required'}), 400
    out = {'hook_echo': None, 'ml_radar': None, 'summary': []}
    # 1) NEXRAD reflectivity -> hook echo detection (compare to tornadic signatures)
    try:
        refl, site_id, xlocs, ylocs = _get_nexrad_reflectivity_array(lat, lon)
        if refl is not None and refl.size > 0:
            hook_result = radar_processor.detect_hook_echoes(np.ma.filled(np.ma.array(refl), fill_value=0))
            out['hook_echo'] = {
                'detected': bool(hook_result.get('detected')),
                'confidence': round(float(hook_result.get('confidence', 0)), 2),
                'source': 'NEXRAD L3 reflectivity',
                'site_id': site_id,
            }
            if hook_result.get('detected') and xlocs is not None and ylocs is not None:
                loc = hook_result.get('location', (0, 0))
                try:
                    col = int(round(float(loc[0])))
                    row = int(round(float(loc[1])))
                    row = max(0, min(row, ylocs.shape[0] - 1))
                    col = max(0, min(col, xlocs.shape[1] - 1))
                    out['zoom_center_lat'] = float(ylocs[row, col])
                    out['zoom_center_lon'] = float(xlocs[row, col])
                except (IndexError, TypeError, ValueError):
                    pass
            if hook_result.get('detected'):
                out['summary'].append(
                    f"Hook echo signature detected (confidence {out['hook_echo']['confidence']:.0%}) — "
                    "resembles curved appendage often associated with supercells/TVS."
                )
            else:
                out['summary'].append("No hook echo detected in current NEXRAD reflectivity.")
        else:
            out['summary'].append("NEXRAD reflectivity not available for pattern check.")
    except Exception as e:
        logger.warning("Radar pattern hook echo: %s", e)
        out['hook_echo'] = {'detected': False, 'confidence': 0, 'error': str(e)}
        out['summary'].append("Hook echo analysis unavailable.")
    # 2) TorNet-style ML: RainViewer radar + env at this point
    try:
        weather_data = get_weather_data(lat, lon)
        _, _, weather_metrics = convert_weather_conditions_to_severity(weather_data)
        radar_image = tornado_ai.download_radar_image(lat, lon)
        weather_metrics['_climo_prob'] = _get_climo_prob(lat, lon, datetime.now(timezone.utc).month)
        pred = tornado_ai.predict(radar_image, weather_metrics) if estimates_enabled() else None
        if pred and pred.get('status') != 'error':
            fc = pred.get('probability') or 0
            if isinstance(fc, (list, tuple)):
                fc = fc[0] if fc else 0
            fc = round(float(fc) * 100, 1) if fc <= 1 else round(float(fc), 1)
            risk = (pred.get('severity') or 'unknown').lower()
            out['ml_radar'] = {
                'formation_chance': fc,
                'risk_level': risk,
                'note': 'Radar and weather-ingredient score',
            }
            if fc >= 50 or risk in ('high', 'extreme'):
                out['summary'].append(
                    f"Radar and weather ingredients together support tornado development "
                    f"(CALM score {fc}%, risk {risk})."
                )
            elif fc >= 20:
                out['summary'].append(
                    f"Radar and weather ingredients give limited support for tornadoes (CALM score {fc}%)."
                )
            else:
                out['summary'].append(
                    f"Radar and weather ingredients do not currently support tornadoes (CALM score {fc}%)."
                )
        else:
            out['summary'].append("CALM score not available.")
            out['ml_radar'] = {'formation_chance': None, 'risk_level': None, 'note': 'Score unavailable'}
    except Exception as e:
        logger.warning("Radar pattern ML: %s", e)
        out['ml_radar'] = {'formation_chance': None, 'risk_level': None, 'error': str(e)}
        out['summary'].append("CALM score unavailable.")
    return jsonify(out)


@app.route('/api/tornado/nexrad-zoom', methods=['GET'])
def get_nexrad_zoom():
    """Return a zoomed NEXRAD image centered on (center_lat, center_lon) for the TorNet comparison panel."""
    lat = request.args.get('lat', type=float)
    lon = request.args.get('lon', type=float)
    center_lat = request.args.get('center_lat', type=float)
    center_lon = request.args.get('center_lon', type=float)
    if None in (lat, lon, center_lat, center_lon):
        return jsonify({'error': 'lat, lon, center_lat, center_lon required'}), 400
    half = request.args.get('half_deg', type=float)
    if half is None or half <= 0:
        half = 0.2
    png = _build_nexrad_zoom_png(lat, lon, center_lat, center_lon, half_deg=half)
    if png is None:
        return jsonify({'error': 'Zoom image unavailable'}), 404
    return Response(png, mimetype='image/png')


@app.route('/api/tornado/panel', methods=['GET'])
def get_tornado_panel():
    """Return NEXRAD, sounding, hodograph, and indices images in one response.
    Does not call _get_indices_json so indices are computed only once (by /api/tornado/explain).
    data_time is taken from Open-Meteo hourly to avoid duplicate indices computation and race."""
    lat = request.args.get('lat', type=float)
    lon = request.args.get('lon', type=float)
    force = request.args.get('force', default=0, type=int) == 1
    if lat is None or lon is None:
        return jsonify({'error': 'lat and lon required'}), 400
    # Run all 5 builders concurrently. Each uses fig.savefig() (thread-safe OO API).
    # HRRR profile cache means sounding+hodo share one fetch; NEXRAD S3 has fast timeouts.
    # Individual try/except per future prevents one failure from killing the whole panel.
    nexrad = srv = sounding = hodograph = indices = None
    try:
        with ThreadPoolExecutor(max_workers=5) as _panel_pool:
            _nf = _panel_pool.submit(_build_nexrad_l3_png,  lat, lon, force)
            _sf = _panel_pool.submit(_build_nexrad_srv_png, lat, lon, force)
            _so = _panel_pool.submit(_build_sounding_png,   lat, lon)
            _hf = _panel_pool.submit(_build_hodograph_png,  lat, lon)
            _ix = _panel_pool.submit(_build_indices_png,    lat, lon)
            for fut, name in ((_nf, 'nexrad'), (_sf, 'srv'), (_so, 'sounding'),
                              (_hf, 'hodograph'), (_ix, 'indices')):
                try:
                    val = fut.result(timeout=90)
                except Exception as e:
                    app.logger.error("Panel %s error: %s", name, e, exc_info=True)
                    val = None
                if name == 'nexrad':     nexrad    = val
                elif name == 'srv':      srv       = val
                elif name == 'sounding': sounding  = val
                elif name == 'hodograph': hodograph = val
                elif name == 'indices':  indices   = val
    except Exception as e:
        app.logger.error("Panel executor error: %s", e, exc_info=True)

    def b64(png):
        return base64.b64encode(png).decode('ascii') if png else None

    data_time = None
    try:
        w = get_weather_data(lat, lon)
        hourly = (w.get('open_meteo') or {}).get('hourly') or {}
        t = hourly.get('time') if isinstance(hourly, dict) else None
        if t and isinstance(t, list) and len(t) > 0:
            data_time = t[0] if isinstance(t[0], str) else str(t[0])
    except Exception:
        pass

    return jsonify({
        'nexrad': b64(nexrad),
        'srv': b64(srv),
        'sounding': b64(sounding),
        'hodograph': b64(hodograph),
        'indices': b64(indices),
        'data_time': data_time,
    })


def _append_training_history(validation_accuracy=None, samples_used=None, trigger='manual'):
    """Append a training run record to training_history.json next to the model."""
    try:
        meta_dir = os.path.dirname(tornado_ai.model_path)
        path = os.path.join(meta_dir, 'training_history.json') if meta_dir else None
        if not path:
            return
        history = []
        if os.path.exists(path):
            try:
                with open(path, 'r') as f:
                    history = json.load(f)
            except Exception:
                history = []
        if not isinstance(history, list):
            history = []
        record = {
            'date': datetime.now(timezone.utc).isoformat(),
            'validation_accuracy': round(float(validation_accuracy), 2) if validation_accuracy is not None else None,
            'samples_used': samples_used,
            'trigger': trigger,
        }
        history.append(record)
        with open(path, 'w') as f:
            json.dump(history, f, indent=2)
    except Exception as e:
        logger.warning(f"Could not append training history: {e}")


def _prediction_reason(weather_metrics, radar_source=None):
    """Build a plain-language one-line reason for a prediction — for use in the
    'reason' field served to the iOS app and displayed in the prediction card.
    Mirrors the signal-priority logic in narrativeLib.js buildShortSummary."""
    stp  = float(weather_metrics.get('significant_tornado') or 0)
    scp  = float(weather_metrics.get('supercell_composite') or 0)
    cape = float(weather_metrics.get('cape') or 0)
    srh  = float(weather_metrics.get('helicity') or 0)

    if stp >= 3.0:
        return 'All main tornado ingredients are present at the same time — an extremely dangerous environment'
    if stp >= 1.5:
        return 'Multiple tornado-support ingredients are present simultaneously'
    if stp >= 1.0:
        return 'Conditions have crossed the threshold historically linked to tornado-producing storms'
    if srh >= 250 and cape >= 1000:
        return 'Strong low-level wind rotation and substantial storm energy both present'
    if srh >= 250:
        return 'Strong low-level wind rotation detected — a key tornado ingredient'
    if cape >= 1500 and srh >= 150:
        return 'Elevated storm energy combined with low-level rotation — organized storm development possible'
    if scp >= 2.0:
        return 'Conditions are highly favorable for an organized rotating thunderstorm'
    if cape >= 1000:
        return 'Enough storm energy present to support organized thunderstorms'
    return 'Atmospheric conditions are being monitored for storm development potential'


def _build_plain_summary(location, risk_level, urgency_level, weather_metrics,
                          vrot_override=False, vrot_kt=0, basis_signals=None,
                          nws_overlap=False, tds_detected=False):
    """Generate the plain-language one-sentence summary (frequency_frame / short_description)
    served to the iOS app. Mirrors the JS buildShortSummary() in narrativeLib.js.

    This is intentionally brief — one sentence, readable at a glance on a phone
    notification or in the CALM iOS prediction card.
    """
    loc = location or 'your area'
    basis_signals = basis_signals or []
    has_nws = nws_overlap or any(s.get('key') == 'nws_warning_overlap' for s in basis_signals)

    if tds_detected:
        return (f"Tornado debris detected near {loc} — a tornado may be on the ground. "
                "Follow NWS guidance immediately.")

    vrot_kt_f = float(vrot_kt or 0)
    if vrot_override and has_nws:
        return (f"Radar confirms rotation and an NWS warning is active near {loc}. "
                "Take shelter now.")

    if vrot_override and vrot_kt_f > 0:
        if vrot_kt_f >= 60:
            strength = 'strong'
        elif vrot_kt_f >= 45:
            strength = 'moderate'
        else:
            strength = 'developing'
        return (f"Radar shows {strength} rotation near {loc}. "
                "Move to shelter and monitor NWS alerts.")

    if has_nws:
        return f"An official NWS Tornado Warning is active near {loc}. Take shelter immediately."

    # Environment-based summaries keyed by tier
    rl = (risk_level or '').lower()
    ul = (urgency_level or '').lower()
    # Normalise urgency → tier
    urgency_to_tier = {
        'immediate': 'extreme', 'significant': 'high',
        'elevated': 'moderate', 'monitor': 'low', 'informational': 'very-low',
    }
    tier = rl if rl in ('extreme', 'high', 'moderate', 'low', 'very-low') \
           else urgency_to_tier.get(ul, 'low')

    summaries = {
        'extreme':  f"Extremely dangerous tornado conditions detected near {loc}. Take shelter now.",
        'high':     f"High tornado risk detected near {loc}. Know where your shelter is and be ready to move.",
        'moderate': f"CALM is watching a developing tornado-support environment near {loc}. Stay alert and monitor NWS.",
        'low':      f"Marginal tornado risk near {loc}. Monitor conditions and keep NWS alerts active.",
        'very-low': f"Early-stage atmospheric activity detected near {loc}. No immediate action required.",
    }
    return summaries.get(tier, summaries['low'])


def _sample_model_prediction():
    """Return a single sample model prediction for UI/formatting work (central Oklahoma)."""
    from datetime import datetime, timezone
    now = datetime.now(timezone.utc)
    return {
        'id': 'sample-formatting',
        'name': 'Sample prediction (formatting)',
        'location': 'Sample prediction (formatting)',
        'risk_level': 'high',
        'risk': 'high',
        'formation_chance': 65,
        'probability': 0.65,
        'chance': 65,
        'lat': 35.4676,
        'lon': -97.5164,
        'cape': 2400,
        'helicity': 280,
        'shear': '45 knots',
        'wind_shear': 45,
        'polygon': None,
        'description': 'Model-based tornado prediction with 65% probability (sample for formatting)',
        'nws_alert': False,
        'is_ml_prediction': True,
        'timestamp': now.isoformat(),
        'confidence_rating': 'medium',
        'cape_source': 'profile',
        'significant_tornado': 2.4,
        'supercell_composite': 8.1,
        'reason': 'High CAPE and helicity; favorable for supercells.',
        'valid_until_utc': (now + timedelta(hours=1)).isoformat(),
    }


@app.route('/api/tornado/storm-tracks', methods=['GET'])
def get_storm_tracks():
    """Detect persistent storm cells by spatially matching ML predictions across recent scan cycles."""
    import math

    def _bearing(lat1, lon1, lat2, lon2):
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
        lo2 = lo1 + math.atan2(
            math.sin(brng) * math.sin(d) * math.cos(la1),
            math.cos(d) - math.sin(la1) * math.sin(la2),
        )
        return round(math.degrees(la2), 4), round(math.degrees(lo2), 4)

    try:
        import sqlite3 as _sqlite3
        from datetime import datetime, timedelta
        # Use a generous 3-hour window so multi-scan tracks are visible
        # even when scans are spread across a longer active period
        WINDOW_MINUTES = 40   # each scan bucket width (minutes)
        N_WINDOWS      = 4    # how many buckets to look back
        lookback_mins  = WINDOW_MINUTES * N_WINDOWS  # 160 min
        now = datetime.utcnow()
        cutoff = (now - timedelta(minutes=lookback_mins)).isoformat()

        conn = _sqlite3.connect(DB_PATH)
        conn.row_factory = _sqlite3.Row
        rows = conn.execute(
            """SELECT lat, lon, risk_level, probability, prediction_time
               FROM predictions
               WHERE prediction_time > ? AND is_ml_prediction = 1
               ORDER BY prediction_time DESC""",
            (cutoff,),
        ).fetchall()
        conn.close()

        if not rows:
            return jsonify({"tracks": [], "generated_at": now.isoformat()})

        # Bucket predictions into scan windows (keep the parsed timestamp —
        # motion speed must come from real timestamps, not bucket counts)
        windows: list[list] = [[] for _ in range(N_WINDOWS)]
        ts_by_id: dict[int, datetime] = {}
        for row in rows:
            try:
                ts_str = row['prediction_time'].replace('Z', '').replace('+00:00', '')
                ts = datetime.fromisoformat(ts_str)
                age_m = (now - ts).total_seconds() / 60
            except Exception:
                continue
            bucket = int(age_m // WINDOW_MINUTES)
            if bucket < N_WINDOWS:
                ts_by_id[id(row)] = ts
                windows[bucket].append(row)

        MATCH_RADIUS_KM = 175  # generous — storms can move ~60 km in 5 min at 50 mph

        tracks = []
        for current in windows[0]:
            positions = [{"lat": current["lat"], "lon": current["lon"], "window": 0,
                          "ts": ts_by_id.get(id(current))}]
            for w_idx, window in enumerate(windows[1:], start=1):
                if not window:
                    break
                ref_lat, ref_lon = positions[-1]["lat"], positions[-1]["lon"]
                best, best_dist = None, MATCH_RADIUS_KM
                for prev in window:
                    d = _haversine_km(ref_lat, ref_lon, prev["lat"], prev["lon"])
                    if d < best_dist:
                        best_dist = d
                        best = prev
                if best:
                    positions.append({"lat": best["lat"], "lon": best["lon"], "window": w_idx,
                                      "ts": ts_by_id.get(id(best))})
                else:
                    break  # chain broken

            if len(positions) < 2:
                continue  # need at least 2 points for a vector

            # Motion vector: from oldest to newest (reversed because positions[0] is newest).
            # dt must come from the actual prediction timestamps — the old
            # `n_windows * 5 min` assumption dated from 5-min buckets and
            # inflated speeds ~8x once WINDOW_MINUTES became 40.
            oldest = positions[-1]
            newest = positions[0]
            if not oldest["ts"] or not newest["ts"]:
                continue
            dt_hours = (newest["ts"] - oldest["ts"]).total_seconds() / 3600
            if dt_hours < 4 / 60:
                continue  # <4 min of separation → speed estimate is noise
            dist_km = _haversine_km(oldest["lat"], oldest["lon"], newest["lat"], newest["lon"])
            speed_kmh = dist_km / dt_hours
            brng = _bearing(oldest["lat"], oldest["lon"], newest["lat"], newest["lon"])

            # Project forward 15 and 30 minutes
            proj_15 = _move_point(newest["lat"], newest["lon"], brng, speed_kmh * 15 / 60)
            proj_30 = _move_point(newest["lat"], newest["lon"], brng, speed_kmh * 30 / 60)

            tracks.append({
                "risk_level": current["risk_level"],
                "probability": current["probability"],
                "positions": [{"lat": p["lat"], "lon": p["lon"]} for p in reversed(positions)],
                "motion": {
                    "bearing_deg": round(brng, 1),
                    "speed_kmh": round(speed_kmh, 1),
                    "speed_mph": round(speed_kmh * 0.621371, 1),
                    "projected_15m": {"lat": proj_15[0], "lon": proj_15[1]},
                    "projected_30m": {"lat": proj_30[0], "lon": proj_30[1]},
                },
            })

        return jsonify({"tracks": tracks, "generated_at": now.isoformat()})
    except Exception as e:
        logger.error(f"Storm tracks error: {e}", exc_info=True)
        return jsonify({"tracks": [], "error": str(e)}), 500


@app.route('/api/tornado/storm-cells', methods=['GET'])
def get_storm_cells_nexrad():
    """Return radar-tracked storm cells from NEXRAD L3 NST (Storm Tracking Info).

    Fetches the NST product from the nearest 3 WSR-88D sites and returns every
    active storm cell detected by the SCIT algorithm — works during quiet
    weather with no ML predictions in the DB.

    Query params:
        lat, lon  – optional; center of interest (defaults to CONUS center)

    Returns:
        { cells: [{id, lat, lon, direction_deg, speed_mph, speed_kmh,
                   max_dbz, top_kft, forecast_15m, forecast_30m, site}],
          source: 'nexrad_nst',
          generated_at }
    """
    from datetime import datetime, timezone
    from utils.nexrad_fetcher import fetch_storm_tracking_info, get_nearest_nexrad_sites

    lat = request.args.get('lat', type=float) or 37.0
    lon = request.args.get('lon', type=float) or -97.0

    rc = get_redis_client()
    cache_key = f"calm:storm_cells:{round(lat, 1):.1f}:{round(lon, 1):.1f}"
    if rc:
        try:
            cached = rc.get(cache_key)
            if cached:
                return jsonify(json.loads(cached))
        except Exception:
            pass

    now = datetime.now(timezone.utc)
    # 5 nearest sites — storms at extreme radar range may be tracked by a radar
    # that isn't the absolute closest to the map center point.
    sites = get_nearest_nexrad_sites(lat, lon, 5)
    cells = fetch_storm_tracking_info(sites, now) if sites else []

    result = {
        'cells':        cells,
        'source':       'nexrad_nst',
        'site':         sites[0] if sites else None,
        'generated_at': now.isoformat(),
    }
    if rc:
        try: rc.setex(cache_key, 300, json.dumps(result))
        except Exception: pass
    return jsonify(result)


@app.route('/api/tornado/storm-eta', methods=['GET'])
def get_storm_eta():
    """Given a user lat/lon, return approaching storm cells with ETA.

    Data source priority:
      1. NEXRAD NST — WSR-88D SCIT radar-tracked cells; always current,
         works even during quiet weather with no ML predictions
      2. Prediction-based — ML prediction centroids bucketed + tracked
         across scan windows (fallback when NST returns nothing)

    Query params:
        lat, lon    – required
        radius_km   – alert radius in km (default 80 ≈ 50 miles)
    """
    import math
    from datetime import datetime, timedelta, timezone

    lat = request.args.get('lat', type=float)
    lon = request.args.get('lon', type=float)
    if lat is None or lon is None:
        return jsonify({'error': 'lat and lon required'}), 400
    alert_radius_km = request.args.get('radius_km', default=80.0, type=float)

    rc = get_redis_client()
    cache_key = f"calm:storm_eta:{round(lat, 2):.2f}:{round(lon, 2):.2f}"
    if rc:
        try:
            cached = rc.get(cache_key)
            if cached:
                return jsonify(json.loads(cached))
        except Exception:
            pass

    def _brng(lat1, lon1, lat2, lon2):
        la1, lo1, la2, lo2 = map(math.radians, [lat1, lon1, lat2, lon2])
        x = math.sin(lo2 - lo1) * math.cos(la2)
        y = math.cos(la1) * math.sin(la2) - math.sin(la1) * math.cos(la2) * math.cos(lo2 - lo1)
        return (math.degrees(math.atan2(x, y)) + 360) % 360

    def _mv(plat, plon, bearing_deg, dist_km):
        R = 6371.0
        d = dist_km / R
        la1, lo1, b = math.radians(plat), math.radians(plon), math.radians(bearing_deg)
        la2 = math.asin(math.sin(la1) * math.cos(d) + math.cos(la1) * math.sin(d) * math.cos(b))
        lo2 = lo1 + math.atan2(
            math.sin(b) * math.sin(d) * math.cos(la1),
            math.cos(d) - math.sin(la1) * math.sin(la2),
        )
        return math.degrees(la2), math.degrees(lo2)

    def _cardinal(b):
        dirs = ['N','NNE','NE','ENE','E','ESE','SE','SSE',
                'S','SSW','SW','WSW','W','WNW','NW','NNW']
        return dirs[round(b / 22.5) % 16]

    def _eta_for_cell(clat, clon, speed_kmh, bearing_deg):
        """Return (eta_minutes, min_dist_km, closing) for a cell moving toward user."""
        dist_now = _haversine_km(lat, lon, clat, clon)
        min_dist, eta_min = dist_now, 0
        for t_min in range(0, 62, 2):
            plat, plon = _mv(clat, clon, bearing_deg, speed_kmh * t_min / 60)
            d = _haversine_km(lat, lon, plat, plon)
            if d < min_dist:
                min_dist = d
                eta_min  = t_min
        d10 = _haversine_km(lat, lon, *_mv(clat, clon, bearing_deg, speed_kmh * 10 / 60))
        return eta_min, min_dist, d10 < dist_now

    try:
        now_utc = datetime.now(timezone.utc)
        now     = datetime.utcnow()
        approaching   = []
        source        = 'none'
        nst_all_count = 0

        # ── 1. Try NEXRAD NST (radar-echo tracking) ──────────────────────
        # Use 6 nearest sites — storms at extreme range (200+ nm) may be tracked
        # by a radar that isn't the absolute closest to the click point.
        try:
            from utils.nexrad_fetcher import fetch_storm_tracking_info, get_nearest_nexrad_sites
            sites = get_nearest_nexrad_sites(lat, lon, 6)
            nst_cells = fetch_storm_tracking_info(sites, now_utc) if sites else []
        except Exception as e:
            logger.debug("storm-eta: NST fetch failed: %s", e)
            nst_cells = []

        nst_all_count = len(nst_cells)   # total cells from NST (including NEW/stationary)
        if nst_cells:
            source = 'nexrad_nst'
            for cell in nst_cells:
                clat = cell['lat']
                clon = cell['lon']
                spd  = cell.get('speed_kmh') or 0
                brng = cell.get('direction_deg') or 0
                if spd < 1:
                    continue  # NEW or stationary cell — no ETA, but still shown on map

                eta_min, min_dist, closing = _eta_for_cell(clat, clon, spd, brng)
                if min_dist > alert_radius_km:
                    continue

                dist_now  = _haversine_km(lat, lon, clat, clon)
                bearing_to = _brng(lat, lon, clat, clon)
                p15 = cell.get('forecast_15m') or dict(zip(('lat','lon'), _mv(clat, clon, brng, spd*15/60)))
                p30 = cell.get('forecast_30m') or dict(zip(('lat','lon'), _mv(clat, clon, brng, spd*30/60)))

                approaching.append({
                    "source":           "nexrad_nst",
                    "cell_id":          cell.get('id', '??'),
                    "site":             cell.get('site', ''),
                    "risk_level":       None,         # NST doesn't carry ML risk
                    "probability":      None,
                    "max_dbz":          cell.get('max_dbz'),
                    "top_kft":          cell.get('top_kft'),
                    "curr_lat":         round(clat, 4),
                    "curr_lon":         round(clon, 4),
                    "dist_miles":       round(dist_now * 0.621371, 1),
                    "min_dist_miles":   round(min_dist * 0.621371, 1),
                    "eta_minutes":      eta_min,
                    "approaching":      closing,
                    "direction":        _cardinal(bearing_to),
                    "bearing_to_storm": round(bearing_to, 1),
                    "speed_mph":        round(cell.get('speed_mph') or 0, 1),
                    "positions":        [],
                    "projected_15m":    p15,
                    "projected_30m":    p30,
                })

        # ML prediction fallback removed — storm tracker is NST (NEXRAD SCIT) only.

        approaching.sort(key=lambda x: x["eta_minutes"])
        result = {
            "approaching":        approaching,
            "total_cells":        nst_all_count,
            "approaching_count":  len(approaching),
            "source":             source,
            "user_lat":           lat,
            "user_lon":           lon,
            "alert_radius_miles": round(alert_radius_km * 0.621371, 1),
            "generated_at":       now.isoformat(),
        }
        if rc:
            try: rc.setex(cache_key, 300, json.dumps(result))
            except Exception: pass
        return jsonify(result)

    except Exception as e:
        logger.error("storm-eta error: %s", e, exc_info=True)
        return jsonify({"approaching": [], "error": str(e)}), 500


@app.route('/api/tornado/predictions/refresh', methods=['POST'])
def refresh_tornado_predictions():
    """Force-clear the predictions cache so the next fetch regenerates from NWS + ML.

    Use this after a new tornado warning is issued to immediately pick it up
    without waiting for the normal cache TTL to expire.
    """
    with _predictions_lock:
        get_tornado_predictions.cached_predictions = None
        get_tornado_predictions.cache_timestamp = None
        get_tornado_predictions.cache_ttl = 120

    rc = get_redis_client()
    if rc:
        try:
            rc.delete("calm:predictions")
        except Exception as e:
            logger.warning(f"Redis predictions cache clear failed: {e}")

    logger.info("Predictions cache cleared by /api/tornado/predictions/refresh")
    return jsonify({'status': 'ok', 'message': 'Predictions cache cleared — next fetch will regenerate'})


@app.route('/api/tornado/predictions/sample', methods=['GET'])
def get_tornado_predictions_sample():
    """Return a single sample model prediction for map/UI formatting work."""
    return jsonify({
        'status': 'success',
        'predictions': [_sample_model_prediction()],
    })


@app.route('/api/tornado/predictions', methods=['GET'])
def get_tornado_predictions():
    """Generate tornado predictions based on current weather and radar data, including model predictions."""
    global _scan_started_at
    try:
        # Initialize the database if it doesn't exist
        initialize_db()

        redis_client = get_redis_client()

        def _maintenance_msg():
            """Return the current maintenance banner text, or None if not set.
            Set with: redis-cli SET calm:maintenance_msg "Your message here"
            Clear with: redis-cli DEL calm:maintenance_msg"""
            env_msg = os.getenv('CALM_MAINTENANCE_MSG') or None
            if not redis_client:
                return env_msg
            try:
                msg = redis_client.get('calm:maintenance_msg')
                # Redis client uses decode_responses=True so msg is already str
                return msg if msg else env_msg
            except Exception:
                return env_msg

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

        def _freshness_for_payload(payload: dict) -> dict:
            """Build one operational freshness object for predictions responses."""
            now = datetime.now(timezone.utc)
            preds = payload.get('predictions') or []
            cache_dt = _parse_utc(payload.get('cache_time'))
            pred_times = [_parse_utc(p.get('timestamp') or p.get('prediction_time')) for p in preds]
            pred_times = [dt for dt in pred_times if dt]
            valid_untils = [_parse_utc(p.get('valid_until_utc')) for p in preds]
            valid_untils = [dt for dt in valid_untils if dt]
            radar_times = []
            env_times = []
            for p in preds:
                radar_meta = p.get('radar_metadata') or {}
                radar_times.append(_parse_utc(
                    p.get('radar_valid_time_utc')
                    or radar_meta.get('valid_time_utc')
                    or p.get('timestamp')
                ))
                env_times.append(_parse_utc(
                    p.get('environment_valid_time_utc')
                    or p.get('indices_valid_time_utc')
                    or p.get('timestamp')
                ))
            radar_times = [dt for dt in radar_times if dt]
            env_times = [dt for dt in env_times if dt]

            stale_reasons = []
            if payload.get('stale'):
                stale_reasons.append('serving_stale_prediction_cache')
            if not payload.get('scan_complete', True):
                stale_reasons.append('scan_in_progress')
            if cache_dt and (now - cache_dt).total_seconds() > max(PREDICTIONS_REFRESH_SECONDS * 2, 600):
                stale_reasons.append('prediction_cache_older_than_target_interval')
            if preds and valid_untils and all(vu <= now for vu in valid_untils):
                stale_reasons.append('all_prediction_windows_expired')
            if preds and not pred_times:
                stale_reasons.append('prediction_issue_time_missing')

            issued = max(pred_times) if pred_times else cache_dt
            return {
                'generated_at_utc': now.isoformat(),
                'prediction_cache_time_utc': _iso_or_none(cache_dt),
                'prediction_issued_utc': _iso_or_none(issued),
                'prediction_valid_until_utc': _iso_or_none(min(valid_untils) if valid_untils else None),
                'radar_valid_time_utc': _iso_or_none(max(radar_times) if radar_times else None),
                'environment_valid_time_utc': _iso_or_none(max(env_times) if env_times else None),
                'spc_outlook_valid_time_utc': None,
                'nws_alerts_fetched_utc': None,
                'scan_complete': bool(payload.get('scan_complete', True)),
                'is_stale': bool(stale_reasons),
                'stale_reasons': stale_reasons,
            }

        def _pred_response(payload: dict):
            """Attach maintenance_banner, scan_complete, and freshness metadata."""
            msg = _maintenance_msg()
            if msg:
                payload['maintenance_banner'] = msg
            # Always include scan_complete so the frontend can show a loading
            # indicator instead of the empty-state screen while a scan runs.
            if 'scan_complete' not in payload:
                scanning = _scan_in_progress.is_set()
                if not scanning and redis_client:
                    try:
                        scanning = bool(redis_client.exists("calm:scan_in_progress"))
                    except Exception:
                        pass
                payload['scan_complete'] = not scanning
            payload['estimates_offline'] = not estimates_enabled()
            payload['freshness'] = _freshness_for_payload(payload)
            return jsonify(payload)

        # Get the batch size parameter (default to all at once)
        batch_param = request.args.get('batch', 'all')
        batch_size = int(batch_param) if batch_param.isdigit() else None
        
        # Get progress parameter for incremental loading
        progress = request.args.get('progress')
        
        # Try to retrieve predictions from Redis cache first (cross-worker).
        # Skip for warmer — it must always run a fresh scan, not return stale cache.
        if redis_client and not progress and not getattr(_warmer_context, 'active', False):
            try:
                cached = redis_client.get("calm:predictions")
                if cached:
                    cached_payload = json.loads(cached)
                    cached_predictions = cached_payload.get('predictions', [])
                    cache_time = cached_payload.get('cache_time')
                    if batch_size and batch_size > 0:
                        batch_index = int(progress or 0)
                        start_idx = batch_index * batch_size
                        end_idx = start_idx + batch_size
                        total_batches = (len(cached_predictions) + batch_size - 1) // batch_size
                        return _pred_response({
                            'status': 'success',
                            'predictions': cached_predictions[start_idx:end_idx],
                            'cached': True,
                            'cache_time': cache_time,
                            'partial': bool(cached_payload.get('partial')),
                            'scan_phase': cached_payload.get('scan_phase'),
                            'scan_complete': bool(cached_payload.get('scan_complete', not cached_payload.get('partial'))),
                            'batch_index': batch_index,
                            'total_batches': total_batches,
                            'has_more': end_idx < len(cached_predictions)
                        })
                    return _pred_response({
                        'status': 'success',
                        'predictions': cached_predictions,
                        'cached': True,
                        'cache_time': cache_time,
                        'partial': bool(cached_payload.get('partial')),
                        'scan_phase': cached_payload.get('scan_phase'),
                        'scan_complete': bool(cached_payload.get('scan_complete', not cached_payload.get('partial'))),
                    })
            except Exception as e:
                logger.warning(f"Redis predictions cache read failed: {e}")

        # Try to retrieve predictions from in-memory cache first
        with _predictions_lock:
            cached_predictions = getattr(get_tornado_predictions, 'cached_predictions', None)
            cache_timestamp = getattr(get_tornado_predictions, 'cache_timestamp', None)
            cache_ttl = getattr(get_tornado_predictions, 'cache_ttl', 120)

        current_time = datetime.now(timezone.utc)

        # Use dynamic TTL: 60 s when tornado warnings are active, 120 s otherwise.
        # Warmer always bypasses this — it must run a fresh scan, not return cached data.
        if not getattr(_warmer_context, 'active', False) and cached_predictions and cache_timestamp and (current_time - cache_timestamp).total_seconds() < cache_ttl:
            print(f"Using cached predictions from {cache_timestamp.isoformat()}")
            
            # If batch_size is specified, return only that batch
            if batch_size and batch_size > 0:
                batch_index = int(progress or 0) 
                start_idx = batch_index * batch_size
                end_idx = start_idx + batch_size
                total_batches = (len(cached_predictions) + batch_size - 1) // batch_size
                
                # Get the specified batch
                batch_predictions = cached_predictions[start_idx:end_idx]
                
                # Return batch information
                return _pred_response({
                    'status': 'success',
                    'predictions': batch_predictions,
                    'cached': True,
                    'cache_time': cache_timestamp.isoformat(),
                    'batch_index': batch_index,
                    'total_batches': total_batches,
                    'has_more': end_idx < len(cached_predictions)
                })

            # Otherwise return all predictions at once
            return _pred_response({
                'status': 'success',
                'predictions': cached_predictions,
                'cached': True,
                'cache_time': cache_timestamp.isoformat()
            })
            
        # If progress is set and not zero, this is a subsequent request in a batch sequence
        if progress and progress != '0' and hasattr(get_tornado_predictions, 'in_progress_predictions'):
            with _predictions_lock:
                in_progress = getattr(get_tornado_predictions, 'in_progress_predictions', [])
                processing_complete = getattr(get_tornado_predictions, 'processing_complete', True)
            progress_index = int(progress)
            
            # If we're still processing predictions, return what we have so far
            if not processing_complete:
                return _pred_response({
                    'status': 'processing',
                    'predictions': in_progress,
                    'progress_index': progress_index,
                    'complete': False
                })

            # If progress_index is beyond our processed predictions, return what we have
            if batch_size and progress_index * batch_size >= len(in_progress):
                return _pred_response({
                    'status': 'success',
                    'predictions': [],
                    'progress_index': progress_index,
                    'complete': True,
                    'total_predictions': len(in_progress)
                })

            # Return the requested batch
            if batch_size:
                start_idx = progress_index * batch_size
                end_idx = start_idx + batch_size
                return _pred_response({
                    'status': 'success',
                    'predictions': in_progress[start_idx:end_idx],
                    'progress_index': progress_index,
                    'complete': end_idx >= len(in_progress),
                    'total_predictions': len(in_progress)
                })

            # Return all predictions
            return _pred_response({
                'status': 'success',
                'predictions': in_progress,
                'complete': True
            })
            
        # Cache is stale or empty.
        # Scans are ONLY allowed from the server-side warmer (_run_prediction_scan).
        # User HTTP requests always get the best available cached data — never trigger a scan.
        if not getattr(_warmer_context, 'active', False):
            # Not the warmer — return whatever we have without scanning.
            if _scan_in_progress.is_set():
                with _predictions_lock:
                    in_progress = getattr(get_tornado_predictions, 'in_progress_predictions', None)
                if in_progress:
                    return _pred_response({'status': 'success', 'predictions': in_progress, 'cached': False, 'partial': True})
            with _predictions_lock:
                stale = getattr(get_tornado_predictions, 'cached_predictions', None)
                stale_ts = getattr(get_tornado_predictions, 'cache_timestamp', None)
            if stale:
                return _pred_response({
                    'status': 'success',
                    'predictions': stale,
                    'cached': True,
                    'stale': True,
                    'cache_time': stale_ts.isoformat() if stale_ts else None,
                })
            # Last resort for multi-worker deployments: this worker has no in-memory cache
            # (scan is running in a sibling worker). calm:predictions in Redis always holds
            # the last *complete, clustered* result and is never overwritten until a new
            # full scan finishes — so serving it here is safe and clean.
            if redis_client:
                try:
                    _rs_stale = redis_client.get("calm:predictions")
                    if _rs_stale:
                        _rs_data = json.loads(_rs_stale)
                        return _pred_response({
                            'status': 'success',
                            'predictions': _rs_data.get('predictions', []),
                            'cached': True,
                            'stale': True,
                            'cache_time': _rs_data.get('cache_time'),
                        })
                    # No cached result at all (first boot / Redis wipe).
                    # Tell the client a scan is running so it can show a spinner
                    # rather than rendering an empty map.
                    scanning = redis_client.exists("calm:scan_in_progress")
                    return _pred_response({
                        'status': 'success',
                        'predictions': [],
                        'cached': False,
                        'scanning': bool(scanning),
                    })
                except Exception:
                    pass
            return _pred_response({'status': 'success', 'predictions': [], 'cached': False, 'scanning': True})

        # ---- Warmer-only scan entry point ----
        import time as _time
        _scan_started_at = _time.time()
        _scan_in_progress.set()
        _scan_started_utc = datetime.now(timezone.utc)
        # Groups every rotation observation written during this scan cycle, so
        # consecutive cycles can be chained into per-storm tracks offline.
        _scan_id = _scan_started_utc.strftime('%Y%m%dT%H%M%SZ')
        _broadcast_sse('scan_start', {'timestamp': _scan_started_utc.isoformat()})
        _write_scan_metrics(
            phase='scan_start',
            started_at_utc=_scan_started_utc.isoformat(),
            scan_in_progress=True,
            worker_pid=os.getpid(),
            last_error=None,
        )

        # Signal to all workers that a scan is running.
        # They will continue serving the previous complete clustered result
        # from calm:predictions until this flag is cleared at scan end.
        if redis_client:
            try:
                redis_client.set("calm:scan_in_progress", "1", ex=900)
            except Exception:
                pass

        # Initialize in-progress tracking for same-worker stale fallback.
        with _predictions_lock:
            _seed = list(getattr(get_tornado_predictions, 'cached_predictions', None) or [])
            get_tornado_predictions.in_progress_predictions = _seed
            get_tornado_predictions.processing_complete = False
        
        # Get current weather alerts from NOAA
        weather_data, _nws_fresh = _fetch_scan_alerts()

        # Extract the actual polygon data from NWS alerts
        predictions = []
        nws_tor_warning_centroids = [] # tornado warnings only - fast warning scan anchors
        nws_tor_watch_centroids = []   # tornado watches only - broad scan anchors
        # Centroids of NWS Tornado Warning/Watch for radar grid scan (analyze these points as "dense" areas)
        nws_alert_centroids = []       # tornado warnings/watches → cell-driven scan
        nws_svr_centroids = []         # SVR warnings → centroid + sub-points + polygon coverage
        nws_warning_polygons = []      # GeoJSON geometries of active tornado warnings for point-in-polygon check

        # Detect new SVR warnings vs previous scan — triggers an immediate follow-up scan
        _prev_svr_ids: set = getattr(get_tornado_predictions, '_last_svr_ids', set())
        _cur_svr_ids: set = set()

        # Process official NWS alerts - ONLY USE REAL DATA
        if 'features' in weather_data and isinstance(weather_data['features'], list):
            for feature in weather_data['features']:
                # Only include tornado and severe thunderstorm alerts
                properties = feature.get('properties', {})
                event_type = properties.get('event', '').lower()
                
                if 'tornado' in event_type or 'thunderstorm' in event_type:
                    # Determine risk level based on event type and severity
                    risk_level = 'moderate'
                    if 'tornado warning' in event_type:
                        risk_level = 'high'
                    elif 'tornado watch' in event_type:
                        risk_level = 'moderate'
                    elif 'severe thunderstorm warning' in event_type:
                        risk_level = 'moderate'
                    
                    # Use the actual geometry from NWS
                    geometry = feature.get('geometry', None)
                    
                    # Calculate approximate center point for display purposes
                    center_lat, center_lon = 0, 0
                    valid_location = False
                    
                    # Define US bounding box for sanity check
                    US_MIN_LAT, US_MAX_LAT = 24.0, 50.0
                    US_MIN_LON, US_MAX_LON = -125.0, -65.0
                    
                    if geometry:
                        center_lat, center_lon = geometry_centroid(geometry)
                        if center_lat is not None and center_lon is not None:
                            # Validate coordinates are within US bounds
                            if US_MIN_LAT <= center_lat <= US_MAX_LAT and US_MIN_LON <= center_lon <= US_MAX_LON:
                                valid_location = True
                            # Extra check to prevent zero or near-zero coordinates
                            if abs(center_lat) < 1.0 or abs(center_lon) < 1.0:
                                valid_location = False
                    
                    # NWS often returns null geometry for county-based alerts; use state fallback so we don't miss warnings
                    if not valid_location:
                        _STATE_CENTROIDS = {
                            'AL': (32.4, -86.9), 'AR': (34.9, -92.4), 'AZ': (34.0, -111.1), 'CA': (37.2, -119.4),
                            'CO': (39.1, -105.3), 'FL': (27.7, -81.5), 'GA': (32.6, -83.4), 'IA': (41.9, -93.1),
                            'IL': (40.0, -89.2), 'IN': (40.3, -86.1), 'KS': (38.5, -98.4), 'KY': (37.5, -85.3),
                            'LA': (31.2, -92.0), 'MN': (46.3, -94.1), 'MO': (37.9, -91.8), 'MS': (32.7, -89.7),
                            'NC': (35.6, -79.4), 'NE': (41.1, -98.0), 'NJ': (40.2, -74.5), 'NM': (34.5, -106.0),
                            'NY': (43.0, -75.5), 'OH': (40.4, -82.8), 'OK': (35.5, -97.5), 'PA': (41.0, -77.2),
                            'SC': (33.9, -81.0), 'SD': (44.4, -100.2), 'TN': (35.9, -86.6), 'TX': (31.0, -99.5),
                            'VA': (37.5, -78.5), 'WI': (44.6, -89.6), 'WV': (38.6, -80.6),
                        }
                        sender = (properties.get('senderName') or '')
                        area_desc = (properties.get('areaDesc') or '')
                        uid = (properties.get('id') or '')
                        state = None
                        for abbr in _STATE_CENTROIDS:
                            if abbr in sender or f', {abbr}' in area_desc or f'; {abbr}' in area_desc or f' {abbr} ' in uid:
                                state = abbr
                                break
                        if state and state in _STATE_CENTROIDS:
                            center_lat, center_lon = _STATE_CENTROIDS[state]
                            valid_location = True
                            logger.info("NWS alert null geometry -> state %s centroid %.2f, %.2f", state, center_lat, center_lon)
                        else:
                            center_lat, center_lon = 38.0, -97.0
                            valid_location = True
                            logger.info("NWS alert null geometry -> CONUS fallback %.2f, %.2f", center_lat, center_lon)
                    
                    if not valid_location:
                        logger.debug("Skipping NWS alert no valid location: %s", properties.get('event'))
                        continue
                    
                    # Extract these attributes directly from the real alert when possible
                    # or provide reasonable estimates based on the alert type
                    headline = properties.get('headline', '')
                    severity = properties.get('severity', 'moderate').lower()
                    
                    # Reasonable estimates based on alert type and severity
                    if 'tornado warning' in event_type:
                        formation_chance = 90
                        cape_value = 3000
                        helicity_value = 300
                    elif 'tornado watch' in event_type:
                        formation_chance = 50
                        cape_value = 2000
                        helicity_value = 200
                    elif 'severe thunderstorm warning' in event_type:
                        formation_chance = 30
                        cape_value = 1500
                        helicity_value = 100
                    else:
                        formation_chance = 20
                        cape_value = 1000 
                        helicity_value = 50
                    
                    # Use consistent direction data
                    direction = 'NE' # Default direction
                    if 'movement' in properties and properties['movement']:
                        movement = properties['movement'].upper()
                        for dir in ['N', 'NE', 'E', 'SE', 'S', 'SW', 'W', 'NW']:
                            if dir in movement:
                                direction = dir
                                break
                    
                    # Extract speed if possible from the alert text
                    speed = 25  # Default speed
                    description = properties.get('description', '')
                    
                    # Use regex to try to find speed information
                    import re
                    speed_match = re.search(r'moving (?:at|around) (\d+) mph', description, re.IGNORECASE)
                    if speed_match:
                        try:
                            speed = int(speed_match.group(1))
                        except:
                            pass  # Keep default if conversion fails
                    
                    # Use wind data for shear if available
                    wind_data = re.search(r'winds up to (\d+) mph', description, re.IGNORECASE)
                    if wind_data:
                        try:
                            wind_speed = int(wind_data.group(1))
                            wind_shear = f"{wind_speed} knots"
                        except:
                            wind_shear = "30 knots"  # Default
                    else:
                        wind_shear = "30 knots"  # Default
                    
                    # Determine radar status based on alert type
                    if 'tornado' in event_type:
                        if 'warning' in event_type:
                            radar_status = "Rotation detected"
                        else:
                            radar_status = "Favorable conditions"
                    else:
                        radar_status = "Strong reflectivity" 
                    
                    # Use the original name for official alerts
                    display_name = properties.get('areaDesc', 'Unknown Area')
                    location_desc = properties.get('areaDesc', 'Unknown Area')
                    
                    # Format prediction for official NWS alert
                    prediction = {
                        'id': properties.get('id', f"pred-{str(uuid.uuid4())[:8]}"),
                        'name': display_name,
                        'risk_level': risk_level,
                        'risk': risk_level,
                        'formation_chance': formation_chance,
                        'chance': formation_chance,
                        'direction': direction,
                        'speed': speed,
                        'cape': cape_value,
                        'shear': wind_shear,
                        'helicity': helicity_value,
                        'radar': radar_status,
                        'lat': center_lat,
                        'lon': center_lon,
                        'polygon': geometry,
                        'description': headline or properties.get('headline', ''),
                        'nws_alert': True,
                        'is_ml_prediction': False,  # This is a real NWS alert
                        'timestamp': current_time.isoformat(),
                        'location': location_desc
                    }
                    
                    predictions.append(prediction)
                    with _predictions_lock:
                        get_tornado_predictions.in_progress_predictions.append(prediction)

                    # Collect centroid + polygon for cell-driven ML scan
                    if 'tornado warning' in event_type:
                        if len(nws_tor_warning_centroids) < 20:
                            nws_tor_warning_centroids.append((center_lat, center_lon, display_name))
                        if len(nws_alert_centroids) < 20:
                            nws_alert_centroids.append((center_lat, center_lon, display_name))
                        if geometry and len(nws_warning_polygons) < 30:
                            nws_warning_polygons.append(geometry)
                    elif 'tornado watch' in event_type:
                        if len(nws_tor_watch_centroids) < 20:
                            nws_tor_watch_centroids.append((center_lat, center_lon, display_name))
                        if len(nws_alert_centroids) < 20:
                            nws_alert_centroids.append((center_lat, center_lon, display_name))
                        if geometry and len(nws_warning_polygons) < 30:
                            nws_warning_polygons.append(geometry)
                    elif 'severe thunderstorm warning' in event_type:
                        # SVR warnings — scan with the same thoroughness as tornado warnings:
                        # centroid + sub-points + polygon for point-in-polygon priority flagging.
                        if len(nws_svr_centroids) < 30:
                            nws_svr_centroids.append((center_lat, center_lon, display_name))
                        if geometry and len(nws_warning_polygons) < 30:
                            nws_warning_polygons.append(geometry)
                        _alert_id = properties.get('id') or properties.get('@id', '')
                        if _alert_id:
                            _cur_svr_ids.add(_alert_id)

        # Persist current SVR IDs for comparison next scan
        # After a failed check, keep the old IDs so known warnings do not look new.
        get_tornado_predictions._last_svr_ids = _cur_svr_ids if _nws_fresh else _prev_svr_ids
        # If any SVR IDs are new since the last scan, set the Redis trigger so the
        # warmer skips its normal sleep and runs another scan immediately.
        _new_svr_ids = _cur_svr_ids - _prev_svr_ids
        if _new_svr_ids:
            logger.info("New SVR warning(s) detected (%d) — setting immediate-rescan trigger", len(_new_svr_ids))
            _svr_rc = get_redis_client()
            if _svr_rc:
                try:
                    _svr_rc.set(_SVR_TRIGGER_KEY, "1", ex=600)  # auto-expire after 10 min
                except Exception:
                    pass

        # Get ML-based predictions if model is trained (throttled)
        _scan_t0 = time.monotonic()
        _step_s = {}   # seconds per scan step, logged at the end
        high_priority_areas = []
        ml_preds = []
        nws_preds = []
        merged = []
        _tornet_model_status = {}
        try:
            if hasattr(tornado_ai, 'get_tornet_status'):
                _tornet_model_status = tornado_ai.get_tornet_status()
        except Exception:
            _tornet_model_status = {}
        _tornet_scan_diag = {
            'loaded': bool(_tornet_model_status.get('loaded')),
            'mode': _tornet_model_status.get('mode'),
            'artifact': _tornet_model_status.get('artifact'),
            'candidates': 0,
            'radar_contract_present': 0,
            'radar_contract_missing': 0,
            'inference_ok': 0,
            'inference_none': 0,
            'inference_error': 0,
            'blended_count': 0,
            'persisted_available_count': 0,
            'last_reason': None,
        }
        _tornet_diag_lock = threading.Lock()

        def _mark_tornet_scan(reason=None, **increments):
            with _tornet_diag_lock:
                for key, inc in increments.items():
                    _tornet_scan_diag[key] = int(_tornet_scan_diag.get(key, 0) or 0) + int(inc)
                if reason:
                    _tornet_scan_diag['last_reason'] = reason

        with _predictions_lock:
            last_ml_scan = getattr(get_tornado_predictions, 'last_ml_scan', None)
        should_run_ml_scan = True
        # Scan every 3 min while NWS tornado alerts or severe thunderstorm warnings
        # are active, so a new warning is not held up by the 15-min quiet interval.
        effective_scan_interval = _model_scan_interval(nws_alert_centroids, nws_svr_centroids)
        if last_ml_scan and (current_time - last_ml_scan).total_seconds() < effective_scan_interval:
            should_run_ml_scan = False
            remaining = max(0, int(effective_scan_interval - (current_time - last_ml_scan).total_seconds()))
            logger.info("Skipping model scan due to scan interval throttle (%ds remaining)", remaining)
            _write_scan_metrics(
                phase='ml_throttled',
                scan_in_progress=True,
                throttle_remaining_seconds=remaining,
                tornet=_tornet_scan_diag,
            )

        if should_run_ml_scan and hasattr(tornado_ai, 'model') and tornado_ai.model:
            # ── Phase 0: MRMS CONUS pre-scan ────────────────────────────────
            # Fetch the latest MRMS composite reflectivity from NOAA S3 and
            # extract storm cluster centroids across all of CONUS.  These
            # replace the static city list as the primary scan targets, so a
            # rural tornado between two named cities is no longer a blind spot.
            # Falls back to the city list below if the fetch or parse fails.
            _mrms_centroids = None
            try:
                from utils.mrms_fetcher import get_conus_storm_centroids
                _mrms_centroids = get_conus_storm_centroids(max_clusters=50)
            except Exception as _mrms_err:
                logger.warning("MRMS pre-scan unavailable: %s", _mrms_err)

            # Define tornado-prone areas to check across the United States
            tornado_prone_areas = [
                # Tornado Alley (Central Plains)
                {'name': 'Oklahoma City, OK', 'lat': 35.4676, 'lon': -97.5164},
                {'name': 'Norman, OK', 'lat': 35.2226, 'lon': -97.4395},
                # S0-3 (2026-04-24): south-central OK anchors added to close
                # the coverage gap between Norman (35.22N) and Dallas (32.78N)
                # exposed by the Garvin/Murray Co. tornado warning on this
                # date — supercell core was ~40 mi south of Norman's sampling
                # circle, so the priority-area scan reported "no storm echo"
                # all the way through the warning window.
                {'name': 'Pauls Valley, OK', 'lat': 34.7395, 'lon': -97.2222},
                {'name': 'Ardmore, OK',      'lat': 34.1743, 'lon': -97.1436},
                {'name': 'Tulsa, OK', 'lat': 36.1540, 'lon': -95.9928},
                {'name': 'Enid, OK', 'lat': 36.3956, 'lon': -97.8784},
                {'name': 'Woodward, OK', 'lat': 36.4334, 'lon': -99.3940},
                {'name': 'Ponca City, OK', 'lat': 36.7070, 'lon': -97.0856},
                {'name': 'Alva, OK', 'lat': 36.8042, 'lon': -98.6645},
                {'name': 'Wichita, KS', 'lat': 37.6872, 'lon': -97.3301},
                {'name': 'Arkansas City, KS', 'lat': 37.0617, 'lon': -97.0378},
                {'name': 'Wellington, KS', 'lat': 37.2653, 'lon': -97.3975},
                {'name': 'Topeka, KS', 'lat': 39.0558, 'lon': -95.6894},
                {'name': 'Dodge City, KS', 'lat': 37.7528, 'lon': -100.0171},
                {'name': 'Dallas, TX', 'lat': 32.7767, 'lon': -96.7970},
                {'name': 'Fort Worth, TX', 'lat': 32.7555, 'lon': -97.3308},
                {'name': 'Amarillo, TX', 'lat': 35.2220, 'lon': -101.8313},
                {'name': 'Childress, TX', 'lat': 34.4262, 'lon': -100.2043},
                {'name': 'Lubbock, TX', 'lat': 33.5779, 'lon': -101.8552},
                {'name': 'Lincoln, NE', 'lat': 40.8136, 'lon': -96.7026},
                {'name': 'Omaha, NE', 'lat': 41.2565, 'lon': -95.9345},
                {'name': 'Grand Island, NE', 'lat': 40.9264, 'lon': -98.3420},
                
                # Dixie Alley (Southeast)
                {'name': 'Little Rock, AR', 'lat': 34.7465, 'lon': -92.2896},
                {'name': 'Jonesboro, AR', 'lat': 35.8423, 'lon': -90.7043},
                {'name': 'Pine Bluff, AR', 'lat': 34.2284, 'lon': -92.0032},
                {'name': 'Birmingham, AL', 'lat': 33.5186, 'lon': -86.8104},
                {'name': 'Huntsville, AL', 'lat': 34.7304, 'lon': -86.5861},
                {'name': 'Tuscaloosa, AL', 'lat': 33.2098, 'lon': -87.5692},
                {'name': 'Mobile, AL', 'lat': 30.6954, 'lon': -88.0399},
                {'name': 'Dothan, AL', 'lat': 31.2232, 'lon': -85.3905},
                {'name': 'Jackson, MS', 'lat': 32.2988, 'lon': -90.1848},
                {'name': 'Tupelo, MS', 'lat': 34.2576, 'lon': -88.7032},
                {'name': 'Hattiesburg, MS', 'lat': 31.3271, 'lon': -89.2903},
                {'name': 'McComb, MS', 'lat': 31.2435, 'lon': -90.4532},
                {'name': 'Meridian, MS', 'lat': 32.3643, 'lon': -88.7037},
                {'name': 'Vicksburg, MS', 'lat': 32.3526, 'lon': -90.8779},
                {'name': 'Natchez, MS', 'lat': 31.5604, 'lon': -91.4032},
                {'name': 'Baton Rouge, LA', 'lat': 30.4515, 'lon': -91.1871},
                {'name': 'Shreveport, LA', 'lat': 32.5252, 'lon': -93.7502},
                {'name': 'Monroe, LA', 'lat': 32.5093, 'lon': -92.1193},
                {'name': 'Alexandria, LA', 'lat': 31.3113, 'lon': -92.4451},
                {'name': 'Lake Charles, LA', 'lat': 30.2266, 'lon': -93.2174},
                {'name': 'Memphis, TN', 'lat': 35.1495, 'lon': -90.0490},
                {'name': 'Nashville, TN', 'lat': 36.1627, 'lon': -86.7816},
                {'name': 'Chattanooga, TN', 'lat': 35.0456, 'lon': -85.3097},
                {'name': 'Clarksville, TN', 'lat': 36.5298, 'lon': -87.3595},
                
                # Additional states: Georgia
                {'name': 'Atlanta, GA', 'lat': 33.7490, 'lon': -84.3880},
                {'name': 'Macon, GA', 'lat': 32.8407, 'lon': -83.6324},
                {'name': 'Albany, GA', 'lat': 31.5785, 'lon': -84.1557},
                {'name': 'Columbus, GA', 'lat': 32.4610, 'lon': -84.9877},
                
                # Illinois
                {'name': 'Chicago, IL', 'lat': 41.8781, 'lon': -87.6298},
                {'name': 'Springfield, IL', 'lat': 39.7817, 'lon': -89.6501},
                {'name': 'Peoria, IL', 'lat': 40.6936, 'lon': -89.5890},
                {'name': 'Carbondale, IL', 'lat': 37.7273, 'lon': -89.2168},
                
                # Indiana
                {'name': 'Indianapolis, IN', 'lat': 39.7684, 'lon': -86.1581},
                {'name': 'Fort Wayne, IN', 'lat': 41.0793, 'lon': -85.1394},
                {'name': 'Evansville, IN', 'lat': 37.9716, 'lon': -87.5711},
                {'name': 'South Bend, IN', 'lat': 41.6834, 'lon': -86.2500},
                
                # Wisconsin
                {'name': 'Milwaukee, WI', 'lat': 43.0389, 'lon': -87.9065},
                {'name': 'Madison, WI', 'lat': 43.0731, 'lon': -89.4012},
                {'name': 'Green Bay, WI', 'lat': 44.5133, 'lon': -88.0133},
                {'name': 'La Crosse, WI', 'lat': 43.8014, 'lon': -91.2396},
                {'name': 'Wausau, WI', 'lat': 44.9591, 'lon': -89.6301},
                {'name': 'Eau Claire, WI', 'lat': 44.8113, 'lon': -91.4985},
                {'name': 'Appleton, WI', 'lat': 44.2619, 'lon': -88.4154},
                {'name': 'Fond du Lac, WI', 'lat': 43.7730, 'lon': -88.4471},
                {'name': 'Oshkosh, WI', 'lat': 44.0247, 'lon': -88.5426},
                {'name': 'Janesville, WI', 'lat': 42.6828, 'lon': -89.0187},
                {'name': 'Waukesha, WI', 'lat': 43.0117, 'lon': -88.2315},
                {'name': 'Stevens Point, WI', 'lat': 44.5236, 'lon': -89.5746},
                
                # Ohio
                {'name': 'Columbus, OH', 'lat': 39.9612, 'lon': -82.9988},
                {'name': 'Cleveland, OH', 'lat': 41.4993, 'lon': -81.6944},
                {'name': 'Cincinnati, OH', 'lat': 39.1031, 'lon': -84.5120},
                {'name': 'Toledo, OH', 'lat': 41.6528, 'lon': -83.5379},
                {'name': 'Dayton, OH', 'lat': 39.7589, 'lon': -84.1916},
                
                # Michigan
                {'name': 'Detroit, MI', 'lat': 42.3314, 'lon': -83.0458},
                {'name': 'Grand Rapids, MI', 'lat': 42.9634, 'lon': -85.6681},
                {'name': 'Lansing, MI', 'lat': 42.7325, 'lon': -84.5555},
                
                # Missouri
                {'name': 'St. Louis, MO', 'lat': 38.6270, 'lon': -90.1994},
                {'name': 'Kansas City, MO', 'lat': 39.0997, 'lon': -94.5786},
                {'name': 'Springfield, MO', 'lat': 37.2090, 'lon': -93.2923},
                {'name': 'Joplin, MO', 'lat': 37.0842, 'lon': -94.5133},
                
                # Iowa
                {'name': 'Des Moines, IA', 'lat': 41.5868, 'lon': -93.6250},
                {'name': 'Cedar Rapids, IA', 'lat': 41.9779, 'lon': -91.6656},
                {'name': 'Davenport, IA', 'lat': 41.5236, 'lon': -90.5776},
                
                # Kentucky
                {'name': 'Louisville, KY', 'lat': 38.2527, 'lon': -85.7585},
                {'name': 'Lexington, KY', 'lat': 38.0406, 'lon': -84.5037},
                {'name': 'Bowling Green, KY', 'lat': 36.9685, 'lon': -86.4808},
                
                # Minnesota
                {'name': 'Minneapolis, MN', 'lat': 44.9778, 'lon': -93.2650},
                {'name': 'Rochester, MN', 'lat': 44.0121, 'lon': -92.4802},
                {'name': 'Duluth, MN', 'lat': 46.7867, 'lon': -92.1005}
            ]
            
            # Dynamic area count: scale with active warning count
            _active_warn_count = len(nws_alert_centroids) + len(nws_svr_centroids)
            _fast_warning_mode = _is_fast_warning_mode(
                len(nws_tor_warning_centroids),
                len(nws_svr_centroids),
            )
            _broad_scan_due = True
            if _fast_warning_mode:
                try:
                    _cycle = int(redis_client.incr("calm:broad_scan_cycle") if redis_client else 1)
                except Exception:
                    _cycle = 1
                _every = max(1, FAST_WARNING_BROAD_SCAN_EVERY)
                _broad_scan_due = (_cycle % _every) == 0
                logger.info(
                    "[SCAN] Fast warning mode active | tornado_warnings=%d svr=%d watches=%d broad_due=%s cycle=%d/%d",
                    len(nws_tor_warning_centroids),
                    len(nws_svr_centroids),
                    len(nws_tor_watch_centroids),
                    _broad_scan_due,
                    _cycle % _every,
                    _every,
                )
            if _active_warn_count >= 5:
                max_locations = 40
            elif _active_warn_count >= 1:
                max_locations = 30
            else:
                max_locations = 20

            if _mrms_centroids is not None and len(_mrms_centroids) > 0:
                # ── MRMS path ────────────────────────────────────────────────
                # Use CONUS cluster centroids as scan targets.  All entries
                # carry mrms_confirmed=True so the echo gate in
                # _eval_priority_area skips the per-city L3 fetch.
                high_priority_areas = _mrms_centroids[:max_locations]
                logger.debug(
                    "MRMS: using %d of %d CONUS clusters",
                    len(high_priority_areas), len(_mrms_centroids),
                )
            else:
                # ── Fallback path: season-prioritised city list ───────────────
                # Used when MRMS is unavailable or CONUS is storm-free.
                prioritized_areas = prioritize_tornado_locations(tornado_prone_areas)
                high_priority_areas = []

                regions = {
                    'tornado_alley': ['OK', 'KS', 'TX', 'NE'],
                    'dixie_alley':   ['AR', 'AL', 'MS', 'TN', 'LA'],
                    'midwest':       ['IL', 'IN', 'MO', 'IA'],
                    'great_lakes':   ['WI', 'MI', 'MN', 'OH'],
                    'southeast':     ['GA', 'KY', 'SC', 'NC'],
                }
                region_counts = {r: 0 for r in regions}
                min_per_region = 2

                # First pass: guarantee ≥ 2 locations per region
                for area in prioritized_areas:
                    name_parts = area['name'].split(', ')
                    if len(name_parts) < 2:
                        continue
                    state_code = name_parts[1]
                    area_region = None
                    for region, states in regions.items():
                        if state_code in states:
                            area_region = region
                            break
                    if area_region and region_counts[area_region] < min_per_region:
                        high_priority_areas.append(area)
                        region_counts[area_region] += 1
                    if len(high_priority_areas) >= max_locations:
                        break

                # Second pass: fill remaining slots with highest-priority areas
                if len(high_priority_areas) < max_locations:
                    for area in prioritized_areas:
                        if area not in high_priority_areas:
                            high_priority_areas.append(area)
                        if len(high_priority_areas) >= max_locations:
                            break

            if _fast_warning_mode and not _broad_scan_due:
                # Sprint 1 fast path: during active warnings, do not spend the
                # first-pass budget on broad CONUS/MRMS targets. Official warning
                # and SVR anchors are still scanned immediately; the broad scan
                # runs every FAST_WARNING_BROAD_SCAN_EVERY cycles or when this
                # feature flag is disabled.
                high_priority_areas = _warning_first_pass_areas(
                    nws_tor_warning_centroids,
                    nws_svr_centroids,
                    max_locations,
                )
                logger.info(
                    "[SCAN] Fast warning first-pass anchors=%d (broad scan deferred)",
                    len(high_priority_areas),
                )
            
            # Inject *tornado-warning* centroids only (not SVR warnings) so we
            # always evaluate points where NWS has declared an imminent
            # tornado threat — but they flow through the NORMAL ingredient /
            # Vrot gates, not the bypass that used to be wired on `priority=10`.
            # SVR warnings used to be injected here too; that produced dozens
            # of 80%/EXTREME false positives on every severe-thunderstorm
            # warning (hail / damaging wind storms that aren't tornadic).
            for _wlat, _wlon, _wname in nws_alert_centroids:
                if not any(abs(a['lat'] - _wlat) < 0.5 and abs(a['lon'] - _wlon) < 0.5
                           for a in high_priority_areas):
                    # priority=5, not 10 — treat like any other scan candidate.
                    # Prediction still requires passing the ingredient or Vrot
                    # gate below, which is the whole point.
                    high_priority_areas.append({'name': _wname, 'lat': _wlat, 'lon': _wlon, 'priority': 5})
                    logger.info("Injected TOR warning centroid into scan: %s (%.4f,%.4f)", _wname, _wlat, _wlon)

            _mrms_n = len(_mrms_centroids) if _mrms_centroids else 0
            _src_tag = f"MRMS {len(high_priority_areas)}/{_mrms_n} clusters" if _mrms_n else f"city-fallback {len(high_priority_areas)} areas"
            logger.info(
                "[SCAN] Start | %s | warnings=%d",
                _src_tag, len(nws_alert_centroids),
            )
            # Warm all Tier-A MRMS grid caches + ProbSevere in parallel so the
            # first scanned area doesn't pay the sequential download cost.
            # Non-blocking daemon threads; per-product locks dedupe with the
            # per-area sampling path. Best-effort.
            try:
                from utils.mrms_fetcher import prefetch_mrms_products as _pmp
                _pmp()
            except Exception as _pfe:
                logger.debug("MRMS prefetch failed: %s", _pfe)

            def _eval_priority_area(area):
                """Evaluate one scan area: echo gate first, then fetch weather+radar in parallel."""
                try:
                    from utils.nexrad_fetcher import get_storm_echo_dbz, get_nearest_nexrad_sites
                    from utils.geometry import is_over_land
                    _now_utc = datetime.now(timezone.utc)
                    _echo_tag = 'unchecked'
                    _tornet_tag = 'n/a'

                    # ── Step 0: land check — skip ocean/water locations ────────────────
                    if not is_over_land(area['lat'], area['lon']):
                        logger.debug("Skipping %s — over water (%.4f, %.4f)",
                                     area['name'], area['lat'], area['lon'])
                        return None

                    # ── Step 1: cheap NWS-override check (instant, no I/O) ──────────────
                    _pa_nws_override = any(
                        point_in_polygon((area['lon'], area['lat']), _poly)
                        for _poly in nws_warning_polygons
                    )

                    # ── Step 2: echo gate BEFORE fetching weather/radar ────────────────
                    # For most areas (no active storms) this returns False in ~3-5 s and
                    # we skip the expensive HRRR + Open-Meteo + radar fetches entirely.
                    l3_echo_result = None
                    has_storm_echo = False
                    l3_unavailable = False

                    if _pa_nws_override:
                        has_storm_echo = True
                        _echo_tag = 'NWS'
                    elif area.get('mrms_confirmed'):
                        has_storm_echo = True
                        _echo_tag = 'MRMS'
                    else:
                        try:
                            _echo_sites  = get_nearest_nexrad_sites(area['lat'], area['lon'], n=3)
                            l3_echo_result = get_storm_echo_dbz(
                                _echo_sites, area['lat'], area['lon'], _now_utc, radius_km=150.0,
                            )
                            if l3_echo_result is not None:
                                _max_dbz = l3_echo_result['max_dbz']
                                _pct35   = l3_echo_result['pct_above_35']
                                has_storm_echo = _max_dbz >= 40.0 and _pct35 >= 2.0
                                if has_storm_echo:
                                    _echo_tag = f"L3:{_max_dbz:.0f}dBZ"
                                else:
                                    logger.info("[AREA] %-40s | echo=no (%ddBZ pct35=%.1f%%) | SKIP",
                                                area['name'], _max_dbz, _pct35)
                                    return None   # ← early exit saves ~15 s of weather+radar fetches
                            else:
                                # L3 unavailable (station offline / NOAA outage) — proceed and
                                # fall back to PNG pixel check after radar image is fetched.
                                l3_unavailable = True
                                logger.debug("L3 unavailable for %s — proceeding to PNG fallback", area['name'])
                        except Exception as _se:
                            logger.debug("Storm echo check failed for %s: %s", area['name'], _se)
                            l3_unavailable = True

                    # ── Step 3: fetch weather + radar image in parallel ────────────────
                    # Only reached if echo confirmed OR L3 unavailable (conservative).
                    # Use shutdown(wait=False) so a hung S3/HRRR thread can't deadlock
                    # the outer 12-worker city scan executor indefinitely.
                    _ap = ThreadPoolExecutor(max_workers=2)
                    _wf = _ap.submit(get_weather_data, area['lat'], area['lon'])
                    try:
                        from utils.nexrad_fetcher import build_nexrad_radar_tensor
                        _rf = _ap.submit(build_nexrad_radar_tensor, area['lat'], area['lon'], _now_utc, 224)
                    except Exception:
                        _rf = _ap.submit(tornado_ai.download_radar_image, area['lat'], area['lon'])
                    try:
                        weather_data = _wf.result(timeout=90)
                    except Exception:
                        weather_data = {}
                    try:
                        radar_contract = _rf.result(timeout=90)
                    except Exception:
                        radar_contract = None
                    _ap.shutdown(wait=False)  # don't block if a fetch thread is still hanging

                    if isinstance(radar_contract, dict):
                        radar_image = radar_contract.get('tensor_3ch')
                        radar_metadata = dict(radar_contract.get('metadata') or {})
                        radar_metadata['source'] = radar_contract.get('source', 'nexrad_level3')
                    else:
                        radar_image = radar_contract
                        radar_metadata = {}
                    if radar_image is None:
                        try:
                            radar_image = tornado_ai.download_radar_image(area['lat'], area['lon'])
                        except Exception:
                            radar_image = None
                    _dbz_arr = None
                    if isinstance(radar_contract, dict):
                        try:
                            _dbz_arr = (radar_contract.get('raw_fields') or {}).get('reflectivity')
                        except Exception:
                            _dbz_arr = None

                    _, _, weather_metrics = convert_weather_conditions_to_severity(weather_data)

                    # PNG fallback when L3 was unavailable
                    if l3_unavailable:
                        if radar_image is not None and isinstance(radar_image, np.ndarray):
                            refl = radar_image[:, :, 0] if (radar_image.ndim == 3 and radar_image.shape[2] >= 1) else radar_image
                            has_storm_echo = np.mean(refl > 0.35) > 0.03
                            if has_storm_echo:
                                _echo_tag = 'PNG'
                        if not has_storm_echo:
                            logger.debug("[AREA] %s | echo=no (L3 unavail, PNG fallback) | SKIP", area['name'])
                            return None

                    # Reject if weather data is entirely absent
                    _cape  = float(weather_metrics.get('cape', 0) or 0)
                    _srh   = float(weather_metrics.get('helicity', 0) or 0)
                    _shear = float(weather_metrics.get('wind_shear', 0) or 0)
                    if _cape == 0 and _srh == 0 and _shear == 0:
                        logger.debug("[AREA] %s | echo=%s | weather=absent | SKIP", area['name'], _echo_tag)
                        return None

                    if not estimates_enabled():
                        return None

                    weather_metrics['_climo_prob'] = _get_climo_prob(
                        area['lat'], area['lon'], datetime.now(timezone.utc).month)

                    # TorNet separates storms that get NWS tornado warnings from
                    # other severe storms, though not storms with tornado reports.
                    # CALM_ESTIMATE_MODE=ingredients leaves it out.
                    # If TorNet radar branch is loaded, use the canonical
                    # NEXRAD tensor contract instead of rendered/RainViewer RGB.
                    _tornet_prob = None
                    _tornet_reason = 'not_loaded'
                    if tornado_ai.uses_radar_ai():
                        _mark_tornet_scan('candidate', candidates=1)
                        try:
                            if isinstance(radar_contract, dict):
                                _mark_tornet_scan('contract_present', radar_contract_present=1)
                                _tornet_prob = tornado_ai.predict_tornet(
                                    radar_contract, weather_data=weather_metrics)
                                if _tornet_prob is not None:
                                    _tornet_tag = f"{_tornet_prob:.3f}"
                                    _tornet_reason = 'ok'
                                    _mark_tornet_scan('ok', inference_ok=1)
                                    logger.debug("TorNet prob at %s: %.3f", area['name'], _tornet_prob)
                                else:
                                    _tornet_reason = 'returned_none'
                                    _mark_tornet_scan('returned_none', inference_none=1)
                            else:
                                _tornet_reason = 'missing_radar_contract'
                                _mark_tornet_scan('missing_radar_contract', radar_contract_missing=1)
                        except Exception as _te:
                            _tornet_reason = 'inference_error'
                            _mark_tornet_scan('inference_error', inference_error=1)
                            logger.debug("TorNet inference failed for %s: %s", area['name'], _te)

                    ml_prediction = tornado_ai.predict(
                        radar_image, weather_metrics,
                        tornet_prob=_tornet_prob,  # TorNet replaces morphological hook-echo detector
                    )
                    # Blend TorNet only when a physical NEXRAD tensor contract
                    # is available; reduce the influence when the radar beam is
                    # far from the target area and meteorological structure is
                    # less certain.
                    _TORNET_W = float(os.getenv("TORNET_BLEND_WEIGHT", "0.35"))
                    _TORNET_W = max(0.0, min(1.0, _TORNET_W))
                    if (radar_metadata or {}).get('quality') == 'far':
                        _TORNET_W = min(_TORNET_W, 0.15)
                    _STD_W = 1.0 - _TORNET_W

                    _std_prob = ml_prediction.get('probability', 0)
                    _tornet_ok = _tornet_prob is not None and math.isfinite(float(_tornet_prob))
                    _std_ok = _std_prob is not None and math.isfinite(float(_std_prob))
                    # STP + TorNet score (2026-12-22). The blend below is the fallback
                    # when either input or the storm echo is missing.
                    _storm_score = tornado_ai.rescore(
                        ml_prediction, weather_metrics.get('significant_tornado'), _tornet_prob)
                    if _storm_score is not None:
                        _mark_tornet_scan('blended', blended_count=1)
                        probability = _storm_score
                    elif _tornet_ok and _std_ok and _TORNET_W > 0:
                        _mark_tornet_scan('blended', blended_count=1)
                        probability = float(np.clip(
                            _TORNET_W * float(_tornet_prob) + _STD_W * float(_std_prob), 0.0, 1.0
                        ))
                        logger.debug("Blended prob at %s: TorNet=%.3f std=%.3f -> %.3f",
                                     area['name'], _tornet_prob, _std_prob, probability)
                    elif _std_ok:
                        probability = float(_std_prob)
                        if _tornet_prob is not None:
                            logger.warning(
                                "TorNet prob non-finite at %s (%s) — falling back to std=%.3f",
                                area['name'], _tornet_prob, probability)
                    elif _tornet_ok:
                        probability = float(_tornet_prob)
                        logger.warning(
                            "Std prob non-finite at %s (%s) — falling back to TorNet=%.3f",
                            area['name'], _std_prob, probability)
                    else:
                        logger.warning(
                            "Both TorNet (%s) and std (%s) probs non-finite at %s — skipping",
                            _tornet_prob, _std_prob, area['name'])
                        return None

                    # ── Radar-velocity override (Phase 2) ────────────────────────
                    # TorNet + environmental indices can miss tornadoes when the
                    # synoptic setup is marginal (low STP/SRH/CAPE) but a
                    # gate-to-gate couplet is already spinning on SRV. Compute
                    # Vrot here and use it to boost probability / bypass the
                    # ingredient quality gate when strong rotation is observed.
                    _vrot_result = None
                    _vrot_sites_pre = []
                    _vrot_attempted = False
                    _nws_anchor_used = False
                    try:
                        from utils.nexrad_fetcher import compute_vrot as _cv, \
                            get_nearest_nexrad_sites as _gs, \
                            check_tds_signature as _ctds
                        # Fix 2: when the area overlaps an active NWS warning polygon,
                        # anchor compute_vrot on the polygon centroid rather than the
                        # CALM area centroid.  The NWS centroid is the geographic centre
                        # of the warned region, which places the Vrot gate squarely
                        # inside the warned storm rather than potentially outside a large
                        # CALM scan area.  We pick the closest matching centroid whose
                        # distance to the area is ≤ 75 km (same radius as _nws_overlap).
                        _vrot_lat = area['lat']
                        _vrot_lon = area['lon']
                        _nws_anchor_used = False
                        if nws_alert_centroids:
                            _best_nws_dist = None
                            for _nc_lat, _nc_lon, _nc_name in nws_alert_centroids:
                                _d = _haversine_km(area['lat'], area['lon'], _nc_lat, _nc_lon)
                                if _d <= 75 and (_best_nws_dist is None or _d < _best_nws_dist):
                                    _best_nws_dist = _d
                                    _vrot_lat = _nc_lat
                                    _vrot_lon = _nc_lon
                                    _nws_anchor_used = True
                            if _nws_anchor_used:
                                logger.debug(
                                    "Vrot anchor overridden to NWS centroid (%.4f, %.4f) "
                                    "for area %s (dist=%.1f km)",
                                    _vrot_lat, _vrot_lon, area['name'], _best_nws_dist,
                                )
                        _vrot_sites_pre = _gs(_vrot_lat, _vrot_lon, 3)
                        _vrot_result = _cv(_vrot_sites_pre, _vrot_lat, _vrot_lon,
                                           datetime.now(timezone.utc))
                        _vrot_attempted = True
                    except Exception as _ve:
                        logger.debug("Vrot pre-gate fetch failed for %s: %s", area['name'], _ve)

                    # Couplet-history foundation (2026-06-28), cadence fixed 2026-08-04.
                    # Log EVERY evaluated area, hit or miss. Logging only successful
                    # couplets produced 217 rows in five weeks with no repeated look
                    # at any storm, so rotation persistence — the one discriminator
                    # snapshot Vrot can't supply — was unmeasurable. A miss (detected=0)
                    # is a real observation: it is how a decaying couplet is seen.
                    # Best-effort; never affects the prediction path.
                    if _vrot_attempted:
                        _log_couplet_observation(
                            _vrot_lat, _vrot_lon, _vrot_result,
                            area_name=area.get('name'),
                            scan_id=_scan_id,
                            anchor_source=('nws_centroid' if _nws_anchor_used else 'area_centroid'),
                            attempted_site=(_vrot_sites_pre[0] if _vrot_sites_pre else None))

                    # MRMS rotation-product sampling (2026-07-16): merged 0-2 km AzShear +
                    # RotationTrack30/60min at the same anchor point, co-logged with the
                    # snapshot Vrot. Kill switch: CALM_AZSHEAR_DISABLED=true.
                    # NOTE (2026-07-31): no longer purely data collection — az02 now
                    # CORROBORATES the N0S couplet before it may override/annotate
                    # (user-approved after the KPUX 52.5-kt speckle case).
                    _az_sample = None
                    try:
                        from utils.mrms_fetcher import (sample_rotation_products as _srp,
                                                        sample_probsevere as _sps)
                        _az_sample = _srp(_vrot_lat, _vrot_lon)
                        # Tier-A (2026-07-23): co-log the nearest NOAA ProbSevere
                        # object (ProbTor benchmark + tracked id). Merged into the
                        # same observation row; either source alone still logs.
                        _ps_sample = _sps(_vrot_lat, _vrot_lon)
                        if _ps_sample:
                            _az_sample = {**(_az_sample or {}), **_ps_sample}
                        if _az_sample:
                            _log_azshear_observation(
                                _vrot_lat, _vrot_lon, _az_sample,
                                vrot_kt=(_vrot_result or {}).get('vrot_kt'),
                                area_name=area.get('name'))
                    except Exception as _ae:
                        logger.debug("AzShear sampling failed for %s: %s", area['name'], _ae)

                    # Persistent-rotation check (2026-07-20, DISPLAY-ONLY): has this
                    # storm shown >=3 consecutive scan-cycle samples at >=0.008 s^-1
                    # (the pre-registered rule from the 07-20 preliminary backtest)?
                    # Annotates the alert + is persisted for the confirmatory backtest.
                    # Deliberately NOT used in probability/tier/urgency/gating.
                    # Kill switch: CALM_PERSISTENT_ROT_SIGNAL_DISABLED=true.
                    _persist_rot = None
                    try:
                        from utils.rotation_persistence import check_persistent_rotation as _cpr
                        _persist_rot = _cpr(DB_PATH, _vrot_lat, _vrot_lon)
                        if _persist_rot and _persist_rot.get('persistent'):
                            logger.info(
                                "Persistent rotation at %s: run=%d max_az=%.3f s^-1 (display-only)",
                                area['name'], _persist_rot.get('run', 0),
                                _persist_rot.get('max_az', 0.0),
                            )
                    except Exception as _pe:
                        logger.debug("Persistent-rotation check failed for %s: %s", area['name'], _pe)

                    # TDS detection — reuses same sites as Vrot (no extra S3 round-trip
                    # for the sites list).  The CC product fetch is independent; if it
                    # fails gracefully the prediction still proceeds without TDS info.
                    try:
                        if _vrot_sites_pre:
                            _tds_result = _ctds(_vrot_sites_pre, area['lat'], area['lon'],
                                                datetime.now(timezone.utc))
                            if _tds_result:
                                weather_metrics['tds_detected']           = bool(_tds_result.get('has_tds', False))
                                weather_metrics['tds_cc_min']             = _tds_result.get('cc_min')
                                weather_metrics['tds_strength']           = _tds_result.get('tds_strength', 0.0)
                                weather_metrics['tds_zdr_median']         = _tds_result.get('zdr_median')
                                weather_metrics['tds_hail_contamination'] = bool(_tds_result.get('hail_contamination', False))
                                if _tds_result.get('has_tds'):
                                    logger.info(
                                        "TDS at %s: cc_min=%.3f zdr_median=%s strength=%.2f",
                                        area['name'],
                                        _tds_result.get('cc_min', 0),
                                        f"{_tds_result['zdr_median']:.2f}" if _tds_result.get('zdr_median') is not None else "N/A",
                                        _tds_result.get('tds_strength', 0),
                                    )
                                elif _tds_result.get('hail_contamination'):
                                    logger.info(
                                        "TDS suppressed (hail) at %s: cc_min=%.3f zdr_median=%.2f",
                                        area['name'],
                                        _tds_result.get('cc_min', 0),
                                        _tds_result.get('zdr_median', 0),
                                    )
                    except Exception as _te:
                        logger.debug("TDS check failed for %s: %s", area['name'], _te)

                    _vrot_kt = None
                    _vrot_quality = None
                    _vrot_boost = 0.0
                    _vrot_override = False
                    _vrot_corroborated = None
                    _vrot_override_allowed = False
                    if _vrot_result:
                        _vrot_kt = float(_vrot_result.get('vrot_kt') or 0)
                        _vrot_quality = _vrot_result.get('quality')
                        # Guardrails against false positives on squall-line
                        # outflow / straight-line wind shear / aliased gates:
                        #   • CAPE ≥ 500 J/kg   — must be a convective environment,
                        #     not a dry-line wind shift.
                        #   • Reflectivity ≥ 50 dBZ near the storm point —
                        #     ensures a real precipitation echo exists (not
                        #     side-lobe noise or clear-air rotation).
                        _cape_floor_ok = (float(weather_metrics.get('cape', 0) or 0) >= 500.0)
                        _refl_ok = False
                        try:
                            _local_dbz = locals().get('_dbz_arr', None)
                            if _local_dbz is not None:
                                _refl_ok = bool(np.nanmax(_local_dbz) >= 50.0)
                            elif radar_image is not None and isinstance(radar_image, np.ndarray):
                                # Fall back to the RGB radar image brightness
                                # (already fetched for std ML). High-reflectivity
                                # pixels map to ≥0.7 brightness in CALM's palette.
                                _refl_ok = bool(float(np.mean(radar_image > 0.7)) > 0.01)
                            else:
                                _refl_ok = True   # unknown — don't block
                        except Exception:
                            _refl_ok = True
                        if not (_cape_floor_ok and _refl_ok):
                            if _vrot_kt >= 30:
                                logger.info(
                                    "Vrot override suppressed at %s: Vrot=%.1f kt but "
                                    "CAPE=%.0f J/kg (floor 500) refl_ok=%s — likely FP",
                                    area['name'], _vrot_kt,
                                    float(weather_metrics.get('cape', 0) or 0), _refl_ok,
                                )
                            _vrot_quality = None  # skip the boost block below

                        # ── MRMS corroboration gate (2026-07-31, user-approved) ──
                        # The N0S couplet detector is quantized (202 logged
                        # detections collapse to ~8 distinct Vrot values) and
                        # max-picks in speckle — the KPUX "52.5 kt" ring was two
                        # isolated noise pixels. The merged multi-radar AzShear we
                        # already sample at this exact anchor is the arbiter now:
                        # no override, no ring, no couplet caption unless MRMS
                        # measures real low-level rotation here too. FAIL-CLOSED:
                        # MRMS unavailable → treat as uncorroborated (the couplet
                        # alone has proven too noisy to act on).
                        # Kill switch: CALM_VROT_MRMS_GATE_DISABLED=true.
                        _vrot_corroborated = None   # None = MRMS had no reading
                        _vrot_gate_off = os.getenv('CALM_VROT_MRMS_GATE_DISABLED',
                                                   'false').strip().lower() in ('1', 'true', 'yes')
                        _az02_now = (_az_sample or {}).get('azshear_02km')
                        if _az02_now is not None:
                            _vrot_corroborated = (float(_az02_now) >=
                                                  float(os.getenv('CALM_VROT_CORROBORATION_MIN', '0.010')))
                        _vrot_override_allowed = _vrot_gate_off or (_vrot_corroborated is True)
                        if not _vrot_override_allowed and _vrot_kt >= 30:
                            logger.info(
                                "Vrot couplet NOT corroborated by MRMS at %s: "
                                "Vrot=%.1f kt but az02=%s — override/annotation suppressed",
                                area['name'], _vrot_kt,
                                ('%.4f' % _az02_now) if _az02_now is not None else 'unavailable',
                            )
                        # Tightened thresholds (reduce false positives):
                        #   • Minimum trigger is now 50 kt (was 30 kt). 30–40 kt
                        #     couplets are typically mid-level mesocyclones in
                        #     severe thunderstorms, not low-level tornado vortices.
                        #   • Degraded-quality readings need a higher bar (65 kt)
                        #     before we'll act on them — they're noisier and
                        #     further from the radar site.
                        #   • Also require STP >= 0.3 OR SRH >= 100 — a pure
                        #     wind-shear environment with 0.0 STP and negligible
                        #     helicity shouldn't trigger even at 70 kt Vrot;
                        #     that's usually bow-echo / straight-line wind.
                        _stp_local = float(weather_metrics.get('significant_tornado', 0) or 0)
                        _srh_local = float(weather_metrics.get('helicity', 0) or 0)
                        _env_supports = (_stp_local >= 0.3 or _srh_local >= 100)
                        # QLCS-proxy: high-shear/low-CAPE convective mode typical of FL/Gulf QLCS
                        # and mini-supercells — lower the Vrot threshold to 35 kt (good) / 55 kt (degraded)
                        _qlcs_proxy = (
                            float(weather_metrics.get('cape', 0) or 0) < 1000.0
                            and float(weather_metrics.get('wind_shear', 0) or 0) >= 40.0
                            and 0.5 <= float(weather_metrics.get('significant_tornado', 0) or 0) <= 2.0
                        )
                        _vrot_good_floor  = 35.0 if _qlcs_proxy else 50.0
                        _vrot_deg_floor   = 55.0 if _qlcs_proxy else 65.0
                        # Far range (>160 km): the 0.5° beam samples mid-levels
                        # (~2.5 km AGL), so a couplet here is a mid-level mesocyclone,
                        # not confirmed low-level tornadic rotation. Require a stronger
                        # couplet and treat it as a moderate (not extreme) signal — but
                        # do NOT silently drop it. The old code had no 'far' branch, so a
                        # warned storm >160 km from the nearest radar produced no override
                        # at all (the Fulton, AR miss on KLZK at ~200 km).
                        _vrot_far_floor   = 50.0 if _qlcs_proxy else 60.0
                        if _qlcs_proxy:
                            logger.info(
                                "QLCS-proxy mode: vrot floor lowered to %.0f kt "
                                "(cape=%.0f, shear=%.1f, stp=%.2f)",
                                _vrot_good_floor,
                                float(weather_metrics.get('cape', 0) or 0),
                                float(weather_metrics.get('wind_shear', 0) or 0),
                                _stp_local,
                            )
                        if _vrot_quality == 'good' and _env_supports and _vrot_override_allowed:
                            if _vrot_kt >= 70:
                                # Violent rotation in a supportive environment —
                                # EXTREME-tier tornado signature.
                                _vrot_boost = max(0.0, 0.85 - probability)
                                _vrot_override = True
                            elif _vrot_kt >= 55:
                                _vrot_boost = max(0.0, 0.75 - probability)
                                _vrot_override = True
                            elif _vrot_kt >= _vrot_good_floor:
                                _vrot_boost = max(0.0, 0.60 - probability)
                                _vrot_override = True
                        elif _vrot_quality == 'degraded' and _env_supports and _vrot_override_allowed:
                            if _vrot_kt >= _vrot_deg_floor:
                                _vrot_boost = max(0.0, 0.70 - probability)
                                _vrot_override = True
                        elif _vrot_quality == 'far' and _env_supports and _vrot_override_allowed:
                            # Mid-level mesocyclone at long range — surface, but cap at
                            # moderate. Without this branch a distant warned storm with a
                            # clear couplet was dropped entirely.
                            if _vrot_kt >= _vrot_far_floor:
                                _vrot_boost = max(0.0, 0.55 - probability)
                                _vrot_override = True
                                logger.info(
                                    "Vrot FAR-range override at %s: Vrot=%.1f kt range=%.0f km — "
                                    "mid-level meso (beam high), surfacing at moderate tier",
                                    area['name'], _vrot_kt,
                                    float((_vrot_result or {}).get('range_km') or 0),
                                )
                        elif _vrot_kt and _vrot_kt >= 50 and not _env_supports:
                            logger.info(
                                "Vrot override blocked at %s: Vrot=%.1f kt (%s) "
                                "but env unsupportive (STP=%.2f SRH=%.0f) — "
                                "probably non-tornadic rotation",
                                area['name'], _vrot_kt, _vrot_quality,
                                _stp_local, _srh_local,
                            )
                        if _vrot_boost > 0:
                            logger.info("Vrot override at %s: Vrot=%.1f kt (%s) "
                                        "boosting prob %.3f → %.3f",
                                        area['name'], _vrot_kt, _vrot_quality,
                                        probability, probability + _vrot_boost)
                            probability = probability + _vrot_boost

                    # S0-3 (2026-04-24): final NaN guard — covers any path that
                    # could have introduced non-finite values after blending
                    # (Vrot override arithmetic, post-blend adjustments, etc).
                    if not math.isfinite(probability):
                        logger.warning(
                            "Non-finite probability at %s (%s) — skipping area",
                            area['name'], probability)
                        return None
                    if probability < 0.45:
                        logger.debug("[AREA] %s | echo=%s | TorNet=%s | prob=%.0f%% | SKIP: below threshold",
                                     area['name'], _echo_tag, _tornet_tag, probability * 100)
                        # Write to calibration_samples so the temperature scaler can be
                        # fitted on the full probability distribution (not just ≥0.45).
                        # This row is never shown on the map or sent as a push notification.
                        try:
                            _cal_conn = sqlite3.connect(DB_PATH)
                            _cal_conn.execute(
                                "INSERT INTO calibration_samples (scanned_at, lat, lon, raw_probability) "
                                "VALUES (?, ?, ?, ?)",
                                (datetime.now(timezone.utc).isoformat(),
                                 float(area['lat']), float(area['lon']),
                                 round(float(probability), 6))
                            )
                            _cal_conn.commit()
                            _cal_conn.close()
                        except Exception as _cal_e:
                            logger.debug("calibration_samples write failed: %s", _cal_e)
                        return None
                    # Quality gate: below HIGH (prob < 0.65) require STP >= 1.0 OR
                    # at least two of: shear >= 40 kt, SRH >= 250 m²/s².
                    # This prevents the model from firing on high-CAPE environments
                    # that lack sufficient rotation/shear for tornado production.
                    #
                    # ONLY Vrot override bypasses this gate — sitting inside an
                    # NWS warning polygon is *not* evidence of tornado potential
                    # (NWS issues SVR warnings for ~10× as many storms as
                    # produce tornadoes). Previously `_area_is_nws` short-circuited
                    # the gate and surfaced a prediction for every warning area
                    # regardless of ingredients, producing the 80%/EXTREME
                    # nationwide false-positive wave.
                    # Intermediate SCP/SRH tier flag — set before the gate so
                    # the gate can use it as a bypass condition.
                    _scp_active_tier = False
                    if probability < 0.65 and not _vrot_override:
                        _stp   = float(weather_metrics.get('significant_tornado', 0) or 0)
                        _shear = float(weather_metrics.get('wind_shear', 0) or 0)
                        _srh   = float(weather_metrics.get('helicity', 0) or 0)
                        _scp_val = float(weather_metrics.get('supercell_composite', 0) or 0)
                        _strong = (_shear >= 40) + (_srh >= 250)
                        if _stp < 0.5 and _strong < 2:
                            # Intermediate tier: organised rotating storm where SCP is
                            # elevated but STP is low — supercell composite active, tornado
                            # support currently limited.  Muskogee archetype: SCP 2.4 / STP 0.1.
                            # Allow the prediction through at its existing (low/very-low)
                            # probability; DO NOT boost risk.  The basis label and urgency
                            # note are applied below in the basis-assignment block.
                            if _scp_val >= 2.0 and _srh >= 75:
                                _scp_active_tier = True
                                logger.info(
                                    "[AREA] %-40s | echo=%-8s | TorNet=%-5s | prob=%2.0f%% | "
                                    "SCP-active tier: SCP=%.1f SRH=%.0f STP=%.2f — "
                                    "organised rotating storm, tornado support limited",
                                    area['name'], _echo_tag, _tornet_tag, probability * 100,
                                    _scp_val, _srh, _stp,
                                )
                            else:
                                logger.info(
                                    "[AREA] %-40s | echo=%-8s | TorNet=%-5s | prob=%2.0f%% | SKIP: ingredients STP=%.2f shear=%.0f SRH=%.0f",
                                    area['name'], _echo_tag, _tornet_tag, probability * 100,
                                    _stp, _shear, _srh,
                                )
                                return None

                    probability = min(1.0, probability)
                    formation_chance = int(probability * 100)
                    severity = ml_prediction.get('severity', 'LOW')
                    # If the Vrot override raised probability, upgrade severity
                    # to match — otherwise the pred lands in Redis/DB as 'low'
                    # and the UI filters it out even though the chance is HIGH.
                    if _vrot_override:
                        # Vrot ≥ 80 kt = violent rotation → EXTREME, but NOT at 'far'
                        # range: there the beam samples mid-levels (~2.5 km AGL), so
                        # even a high Vrot is a mid-level mesocyclone, not confirmed
                        # low-level violent rotation. Keep 'far' couplets at the
                        # probability-derived (moderate) tier, consistent with the
                        # 0.55 cap applied in the 'far' override branch above.
                        if _vrot_kt and _vrot_kt >= 80 and _vrot_quality != 'far':
                            severity = 'EXTREME'
                        elif probability >= 0.70:
                            severity = 'HIGH'
                        elif probability >= 0.50:
                            severity = 'MODERATE'
                    # TOR-warning tier floor (2026-07-27, user-approved after the
                    # Crawford IL case: warned storm + 57% probability presented as
                    # LOW). An ACTIVE NWS *tornado warning* overlapping this area
                    # floors the tier at MODERATE. This is deference to the official
                    # warning, not a model-skill claim: tornado warnings only (not
                    # watches/SVR), only lifts LOW, never lowers anything, and the
                    # probability itself is untouched.
                    # ROLLBACK: CALM_TORWARN_TIER_FLOOR_DISABLED=true + restart.
                    _tor_floor = False
                    if (severity.lower() == 'low'
                            and os.getenv('CALM_TORWARN_TIER_FLOOR_DISABLED',
                                          'false').strip().lower() not in ('1', 'true', 'yes')
                            and any(_haversine_km(area['lat'], area['lon'], _tla, _tlo) <= 75
                                    for _tla, _tlo, _tname in nws_tor_warning_centroids)):
                        severity = 'MODERATE'
                        _tor_floor = True
                        logger.info(
                            "TOR-warning tier floor at %s: low → moderate "
                            "(active tornado warning overlap, prob=%.0f%%)",
                            area['name'], probability * 100)
                    _nws_overlap = any(
                        _haversine_km(area['lat'], area['lon'], _clat, _clon) <= 75
                        for _clat, _clon, _cname in nws_alert_centroids
                    )
                    _spc_overlap = False
                    _env_signal = bool(
                        severity.lower() in ('moderate', 'high', 'extreme')
                        or float(weather_metrics.get('significant_tornado', 0) or 0) >= 0.5
                        or (
                            float(weather_metrics.get('cape', 0) or 0) >= 1000
                            and float(weather_metrics.get('helicity', 0) or 0) >= 100
                        )
                    )
                    _basis_signals = []
                    if _env_signal:
                        _basis_signals.append({'key': 'environment', 'label': 'Environment support'})
                    if _vrot_override:
                        _basis_signals.append({'key': 'radar_rotation', 'label': 'Radar rotation detected'})
                    if _nws_overlap:
                        _basis_signals.append({'key': 'nws_warning_overlap', 'label': 'Official NWS warning/watch overlap'})
                    if _spc_overlap:
                        _basis_signals.append({'key': 'spc_outlook_overlap', 'label': 'SPC outlook overlap'})
                    # Fix 3: surface sub-threshold rotation (25–49 kt, pre-override) as
                    # a distinct signal when an NWS warning is already overlapping.
                    # This prevents the cell from landing in "NWS warning overlap" alone
                    # when real (non-override-level) gate-to-gate shear is detected.
                    _pre_meso_rotation = (
                        _nws_overlap
                        and not _vrot_override
                        and _vrot_kt is not None
                        and _vrot_kt >= 25
                        # 2026-07-31: a coarse N0S number may only be SHOWN as
                        # "developing rotation" when MRMS sees rotation here too.
                        and _vrot_corroborated is True
                    )
                    if _pre_meso_rotation:
                        _basis_signals.append({
                            'key': 'developing_rotation',
                            'label': f'Developing rotation detected ({round(_vrot_kt)} kt)',
                        })
                    # SCP-active tier: organised rotating storm where SCP is elevated but
                    # STP is low.  Surfaces a distinct signal so the user knows a
                    # supercell composite is active without inflating risk.  Only fires
                    # when vrot_override is NOT active (that path already has its own
                    # basis label) and does NOT require the QLCS-proxy flag (this is a
                    # discrete supercell case).
                    if _scp_active_tier and not _vrot_override:
                        _basis_signals.append({
                            'key': 'scp_active',
                            'label': 'Supercell composite active — organized rotating thunderstorm present',
                        })
                    _signal_count = len(_basis_signals)
                    if _signal_count >= 3 or (_vrot_override and _nws_overlap):
                        _urgency_level, _urgency_rank, _basis = 'immediate', 4, 'Multi-signal agreement'
                    elif _signal_count >= 2:
                        _urgency_level, _urgency_rank, _basis = 'significant', 3, 'Multi-signal agreement'
                    elif _vrot_override:
                        _urgency_level, _urgency_rank, _basis = 'elevated', 2, 'Radar rotation detected'
                    elif _pre_meso_rotation:
                        # NWS warning + sub-threshold (25–49 kt) rotation: more specific
                        # than a plain "NWS warning overlap" and distinct from a full
                        # vrot_override.  Elevated urgency signals a watched cell.
                        _urgency_level, _urgency_rank, _basis = 'elevated', 2, 'NWS warning — developing rotation detected'
                    elif _nws_overlap:
                        _urgency_level, _urgency_rank, _basis = 'elevated', 2, 'NWS warning overlap'
                    elif _spc_overlap:
                        _urgency_level, _urgency_rank, _basis = 'monitor', 1, 'SPC outlook overlap'
                    elif _scp_active_tier and not _vrot_override:
                        # Intermediate tier: SCP elevated, STP low, no NWS warning present.
                        # Surface the supercell signal but keep urgency at monitor —
                        # there IS a rotating storm, but the tornado-support environment
                        # is currently limited.
                        _urgency_level, _urgency_rank, _basis = (
                            'monitor', 1,
                            'Organized rotating storm — tornado support currently limited',
                        )
                    elif _env_signal:
                        _urgency_level, _urgency_rank, _basis = 'monitor', 1, 'Environment-only'
                    else:
                        _urgency_level, _urgency_rank, _basis = 'informational', 0, 'Model-only'
                    _urgency_label = {
                        'immediate': 'Immediate',
                        'significant': 'Significant',
                        'elevated': 'Elevated',
                        'monitor': 'Monitor',
                        'informational': 'Informational',
                    }.get(_urgency_level, 'Informational')
                    # Persistent-rotation badge — appended AFTER _signal_count and the
                    # urgency ladder are computed, ON PURPOSE: the multi-signal rule
                    # (>=3 signals -> immediate) must not be influenced by this
                    # display-only annotation until the frozen-threshold backtest
                    # validates it. It is a statement of measurement ("rotation seen
                    # across multiple scans"), not a validated predictor.
                    _persist_rot_active = bool(_persist_rot and _persist_rot.get('persistent'))
                    if _persist_rot_active:
                        _basis_signals.append({
                            'key': 'persistent_rotation',
                            'label': 'Persistent rotation — detected across multiple radar scans (~30+ min)',
                        })
                    # SCP-active tier: attach a specific urgency note so the prediction
                    # card surfaces actionable context without raising the risk level.
                    _scp_tier_note = None
                    if _scp_active_tier and not _vrot_override:
                        _scp_tier_note = (
                            'Monitor for changing conditions — '
                            'environment could become more favorable'
                        )

                    now_utc = datetime.now(timezone.utc)
                    # Stable ID based on location so the same area has the same ID
                    # across scans — enables carry-forward to recognise continuations.
                    # Date-scoped: a location-only key collides with predictions from
                    # weeks earlier — log_prediction then matched the old DB row and the
                    # record kept radar snapshot paths from the original date (observed:
                    # 2026-06-08 prediction pointing at radar_snapshots/2026-04-26/).
                    # Continuations only need id stability across scan cycles (minutes);
                    # across UTC midnight the spatial inherit/supersede fallback applies.
                    _loc_key = f"{now_utc.strftime('%Y%m%d')}:{round(area['lat'], 1)},{round(area['lon'], 1)}"
                    import hashlib as _hl
                    _stable_id = f"ml-{_hl.md5(_loc_key.encode()).hexdigest()[:8]}"
                    # Dedup-churn telemetry: log the raw coords, the rounded key,
                    # and the resulting stable ID. If production logs show the
                    # same storm producing different IDs on successive scans,
                    # the 0.1° rounding is too fine and needs to coarsen to 0.2°.
                    # DEBUG-level: fires per candidate area (tens–hundreds/scan).
                    # Enable with FLASK_DEBUG or by lowering logger level when
                    # diagnosing dedup-churn issues.
                    logger.debug(
                        "stable-id: lat=%.4f lon=%.4f → key=%s → id=%s (prob=%.2f)",
                        area['lat'], area['lon'], _loc_key, _stable_id, probability,
                    )
                    # For MRMS-sourced cells, reverse-geocode the centroid so the
                    # prediction card shows a real place name instead of "MRMS Cell N".
                    if area.get('mrms_confirmed'):
                        _geo_name = get_location_name(area['lat'], area['lon'])
                        _display_name = _geo_name if _geo_name else area['name']
                    else:
                        _display_name = area['name']

                    pred = {
                        'id': _stable_id,
                        'tornado_probability': round(probability, 4),
                        'calm_probability': round(probability, 4),
                        'calm_probability_percent': formation_chance,
                        'probability_label': 'Experimental CALM probability',
                        'basis': _basis,
                        'basis_signals': _basis_signals,
                        'signal_count': _signal_count,
                        'persistent_rotation': _persist_rot_active,
                        'persistent_rotation_run': (_persist_rot or {}).get('run'),
                        'urgency_level': _urgency_level,
                        'urgency_rank': _urgency_rank,
                        'urgency_label': _urgency_label,
                        'official_overlap': {'nws': _nws_overlap, 'spc': _spc_overlap},
                        'is_official_warning': False,
                        'name': f"Model prediction: {_display_name}",
                        'score_method': (ml_prediction.get('raw_output') or {}).get('method'),
                        'tor_warning_floor': _tor_floor,
                        'risk_level': severity.lower(),
                        'risk': severity.lower(),
                        'formation_chance': formation_chance,
                        'chance': formation_chance,
                        'direction': 'NE',
                        'speed': 25,
                        'cape': weather_metrics.get('cape', 0),
                        'cape_type': weather_metrics.get('cape_type'),
                        'mucin': weather_metrics.get('mucin'),
                        'helicity': weather_metrics.get('helicity', 0),
                        'srh_01km': weather_metrics.get('srh_01km', 0),
                        'wind_shear': weather_metrics.get('wind_shear'),
                        'storm_motion': weather_metrics.get('storm_motion'),
                        'temp': round((weather_metrics['temperature'] - 32) * 5 / 9, 1) if weather_metrics.get('temperature') is not None else None,
                        'dewpoint': round((weather_metrics['dewpoint'] - 32) * 5 / 9, 1) if weather_metrics.get('dewpoint') is not None else None,
                        'humidity': weather_metrics.get('humidity'),
                        'pressure': weather_metrics.get('pressure'),
                        'stp': weather_metrics.get('significant_tornado'),
                        'scp': weather_metrics.get('supercell_composite'),
                        'lapse_rate': weather_metrics.get('lapse_rate'),
                        'severity_index': round(probability * 10, 1),
                        'significant_tornado': weather_metrics.get('significant_tornado'),
                        'supercell_composite': weather_metrics.get('supercell_composite'),
                        'shear': f"{weather_metrics.get('wind_shear', 25)} knots",
                        'radar': 'Live radar analysis',
                        'lat': area['lat'],
                        'lon': area['lon'],
                        'polygon': None,
                        'description': _build_plain_summary(
                            _display_name, severity.lower(), _urgency_level,
                            weather_metrics,
                            vrot_override=_vrot_override,
                            vrot_kt=_vrot_kt or 0,
                            basis_signals=_basis_signals,
                            nws_overlap=_nws_overlap,
                            tds_detected=bool(weather_metrics.get('tds_detected', False)),
                        ),
                        'frequency_frame': _build_plain_summary(
                            _display_name, severity.lower(), _urgency_level,
                            weather_metrics,
                            vrot_override=_vrot_override,
                            vrot_kt=_vrot_kt or 0,
                            basis_signals=_basis_signals,
                            nws_overlap=_nws_overlap,
                            tds_detected=bool(weather_metrics.get('tds_detected', False)),
                        ),
                        'short_description': _build_plain_summary(
                            _display_name, severity.lower(), _urgency_level,
                            weather_metrics,
                            vrot_override=_vrot_override,
                            vrot_kt=_vrot_kt or 0,
                            basis_signals=_basis_signals,
                            nws_overlap=_nws_overlap,
                            tds_detected=bool(weather_metrics.get('tds_detected', False)),
                        ),
                        'nws_alert': False,
                        'is_ml_prediction': True,
                        'prediction_type': 'tornado',
                        'timestamp': now_utc.isoformat(),
                        'location': _display_name,
                        'confidence': ml_prediction.get('confidence', 0),
                        'priority': area.get('priority', 5),
                        'valid_from_utc': now_utc.isoformat(),
                        # Tiered risk window:
                        #   TDS + Vrot override  → 90 min (tornado on ground, confirmed)
                        #   Vrot override only   → 60 min (confirmed rotation, imminent)
                        #   Default              → 45 min (environment/NWS signal)
                        'valid_until_utc': (now_utc + timedelta(minutes=(
                            90 if (_vrot_override and bool(weather_metrics.get('tds_detected')))
                            else 60 if _vrot_override
                            else 45
                        ))).isoformat(),
                        'confidence_rating': weather_metrics.get('indices_quality', 'low'),
                        'cape_source': weather_metrics.get('cape_source', 'estimate'),
                        'data_quality': weather_metrics.get('indices_quality', 'low'),
                        'reason': _prediction_reason(weather_metrics, 'Live radar analysis'),
                        'uncertainty': ml_prediction.get('uncertainty'),
                        'feature_attribution': ml_prediction.get('feature_attribution'),
                        'tds_detected': bool(weather_metrics.get('tds_detected', False)),
                        'tds_cc_min': weather_metrics.get('tds_cc_min'),
                        'tds_strength': weather_metrics.get('tds_strength'),
                        'tds_zdr_median': weather_metrics.get('tds_zdr_median'),
                        'tds_hail_contamination': bool(weather_metrics.get('tds_hail_contamination', False)),
                        # SRV couplet strength from TorNet inference — visible even when
                        # the Vrot override threshold (50 kt) wasn't met.
                        'srv_couplet_kt': ml_prediction.get('raw_output', {}).get('srv_couplet_kt'),
                        # SCP-active intermediate tier: present when SCP >= 2.0 AND
                        # SRH >= 75 AND STP < 0.5 AND no vrot_override.  Contains an
                        # actionable monitoring note for the prediction card.
                        'scp_tier_note': _scp_tier_note,
                    }
                    pred['risk'] = pred['risk_level']
                    # If a gate-to-gate couplet was detected, annotate the
                    # saved radar PNGs with a red circle + caption so the
                    # image directly shows where the rotation was found.
                    _couplet = None
                    # The confident red ring + "couplet detected" caption may only
                    # be drawn when MRMS corroborates (the KPUX case was a ring
                    # around two pixels of speckle). Uncorroborated couplets are
                    # still logged to couplet_observations for research — they
                    # just don't get presented as findings.
                    if (_vrot_result and _vrot_result.get('couplet_in_lat') is not None
                            and (_vrot_override_allowed)):
                        _couplet = {
                            'in_lat':  _vrot_result.get('couplet_in_lat'),
                            'in_lon':  _vrot_result.get('couplet_in_lon'),
                            'out_lat': _vrot_result.get('couplet_out_lat'),
                            'out_lon': _vrot_result.get('couplet_out_lon'),
                            'vrot_kt': _vrot_result.get('vrot_kt'),
                            'site':    _vrot_result.get('site'),
                            'az02':    (_az_sample or {}).get('azshear_02km'),
                        }
                    ref_path, srv_path, rot_path = _save_radar_snapshot(
                        area['lat'], area['lon'], _stable_id, couplet=_couplet,
                        srv_bytes_preloaded=(_vrot_result.get('_srv_bytes') if _vrot_result else None),
                        srv_site_preloaded=(_vrot_result.get('_srv_site')  if _vrot_result else None),
                        persistent_run=(_persist_rot or {}).get('run'),
                    )
                    pred['radar_ref_path'] = ref_path
                    pred['radar_srv_path'] = srv_path
                    pred['radar_rot_path'] = rot_path

                    # Phase 2: attach Vrot diagnostics (already computed pre-gate
                    # above for the radar-velocity override path).
                    if _vrot_result:
                        pred['vrot_kt']      = _vrot_result.get('vrot_kt')
                        pred['vrot_quality']  = _vrot_result.get('quality')
                        pred['vrot_site']     = _vrot_result.get('site')
                        pred['vrot_range_km'] = _vrot_result.get('range_km')
                        pred['vrot_elevation_deg'] = _vrot_result.get('elevation_deg')
                        pred['vrot_beam_height_m'] = _vrot_result.get('beam_height_m')
                        pred['vrot_gate_separation_km'] = _vrot_result.get('gate_separation_km')
                        pred['vrot_corroborated'] = _vrot_corroborated
                        pred['vrot_inbound_kt']  = _vrot_result.get('inbound_kt')
                        pred['vrot_outbound_kt'] = _vrot_result.get('outbound_kt')
                        # Couplet gate coordinates — drive the Leaflet circle
                        # overlay + the "View SRV scan" link in the UI.
                        pred['couplet_in_lat']  = _vrot_result.get('couplet_in_lat')
                        pred['couplet_in_lon']  = _vrot_result.get('couplet_in_lon')
                        pred['couplet_out_lat'] = _vrot_result.get('couplet_out_lat')
                        pred['couplet_out_lon'] = _vrot_result.get('couplet_out_lon')
                    if radar_metadata:
                        pred['radar_metadata'] = radar_metadata
                        pred['radar_source'] = radar_metadata.get('source', 'nexrad_level3')
                        pred['radar_site'] = radar_metadata.get('site')
                        pred['radar_range_km'] = radar_metadata.get('range_km')
                        pred['radar_elevation_deg'] = radar_metadata.get('elevation_deg')
                        pred['radar_beam_height_m'] = radar_metadata.get('beam_height_m')
                        pred['radar_quality'] = radar_metadata.get('quality')
                        pred['radar_channels'] = radar_metadata.get('channels')
                    pred['tornet_available'] = bool(_tornet_prob is not None)
                    pred['tornet_reason'] = _tornet_reason
                    pred['radar_contract_available'] = isinstance(radar_contract, dict)
                    if pred['tornet_available']:
                        _mark_tornet_scan('persisted_available', persisted_available_count=1)
                    if _vrot_override:
                        pred['vrot_override'] = True
                        pred['reason'] = (pred.get('reason', '') +
                            f" | Radar-velocity override: Vrot={_vrot_kt:.0f} kt "
                            f"({_vrot_quality}) — gate-to-gate couplet, "
                            f"MRMS-corroborated").strip(' |')

                        # Relocate the map marker to the couplet midpoint.
                        # Before this fix, pred['lat']/lon was the priority-area
                        # center picked earlier in the pipeline — which can be
                        # tens of km from where the rotation actually is (the
                        # meso typically sits on the rear-right flank of the
                        # supercell, not at the reflectivity centroid).  When
                        # Vrot override fires we have the explicit gate coords,
                        # so trust them.  The original anchor is preserved in
                        # area_center_lat/lon for debugging and analytics.
                        _cp_in_lat  = _vrot_result.get('couplet_in_lat')  if _vrot_result else None
                        _cp_out_lat = _vrot_result.get('couplet_out_lat') if _vrot_result else None
                        _cp_in_lon  = _vrot_result.get('couplet_in_lon')  if _vrot_result else None
                        _cp_out_lon = _vrot_result.get('couplet_out_lon') if _vrot_result else None
                        if (_cp_in_lat is not None and _cp_out_lat is not None
                                and _cp_in_lon is not None and _cp_out_lon is not None):
                            try:
                                _mid_lat = (float(_cp_in_lat)  + float(_cp_out_lat))  / 2.0
                                _mid_lon = (float(_cp_in_lon) + float(_cp_out_lon)) / 2.0
                                pred['area_center_lat'] = pred['lat']
                                pred['area_center_lon'] = pred['lon']
                                _old_lat, _old_lon = pred['lat'], pred['lon']
                                pred['lat'] = round(_mid_lat, 4)
                                pred['lon'] = round(_mid_lon, 4)
                                logger.info(
                                    "Vrot marker relocation: %s (%s) → (%.4f,%.4f) "
                                    "[was (%.4f,%.4f), shift ~%.1f km]",
                                    _stable_id, pred.get('location', '?'),
                                    pred['lat'], pred['lon'],
                                    _old_lat, _old_lon,
                                    _haversine_km(_old_lat, _old_lon, pred['lat'], pred['lon']),
                                )
                            except Exception as _e:
                                logger.warning("Vrot marker relocation failed for %s: %s",
                                               _stable_id, _e)

                    logger.info(
                        "[AREA] %-40s | echo=%-8s | TorNet=%-5s | prob=%2.0f%% | PRED: %s",
                        pred.get('location', area['name']), _echo_tag, _tornet_tag,
                        probability * 100, pred.get('risk_level', '?').upper(),
                    )
                    return pred
                except Exception as e:
                    logger.error("[AREA] %s | ERROR: %s", area['name'], e, exc_info=True)
                    return None

            # Process all priority areas concurrently. Pool size is env-tunable
            # (2026-08-16): the scan is I/O-wait dominated (S3 radar tensors,
            # HRRR S3 byte-ranges, NWS/Open-Meteo) — 12 workers used ~1.3 of
            # the 3 CPUs and active-day full scans ran ~30 min.
            # Rollback: CALM_SCAN_WORKERS=12 (also the code default).
            _step_s['setup'] = time.monotonic() - _scan_t0
            _step_t = time.monotonic()
            _scan_workers = int(os.getenv('CALM_SCAN_WORKERS', '12'))
            logger.info("City scan: %d priority areas, %d workers", len(high_priority_areas), _scan_workers)
            with ThreadPoolExecutor(max_workers=_scan_workers) as area_pool:
                area_futures = {area_pool.submit(_eval_priority_area, area): area
                                for area in high_priority_areas}
                for future in as_completed(area_futures):
                    pred = future.result()
                    if pred is not None:
                        predictions.append(pred)
                        with _predictions_lock:
                            get_tornado_predictions.in_progress_predictions.append(pred)
                        try:
                            log_prediction(pred)
                        except Exception as _le:
                            logger.debug("log_prediction error: %s", _le)

            _step_s['first_pass'] = time.monotonic() - _step_t

            # ── Option 1: Early Redis flush ───────────────────────────────────────
            # Write city-scan results to Redis immediately so users see predictions
            # within ~60-90 s instead of waiting for the full storm-cell scan.
            # The storm-cell scan will overwrite this with the final merged result.
            if redis_client and predictions:
                try:
                    _early_payload = {
                        'predictions': predictions,
                        'cache_time': current_time.isoformat(),
                        'partial': True,   # flag so clients know more may arrive
                        'scan_complete': False,
                        'scan_phase': 'warning_first_pass' if _fast_warning_mode else 'priority_first_pass',
                    }
                    redis_client.set("calm:predictions:partial", json.dumps(_early_payload), ex=900)
                    _early_elapsed = round(time.monotonic() - _scan_t0, 1)
                    _write_scan_metrics(
                        phase=_early_payload['scan_phase'],
                        early_flush_at_utc=datetime.now(timezone.utc).isoformat(),
                        early_flush_elapsed_seconds=_early_elapsed,
                        early_flush_prediction_count=len(predictions),
                        scan_in_progress=True,
                    )
                    logger.info(
                        "Early flush: %d partial predictions written to Redis (phase=%s elapsed=%.0fs)",
                        len(predictions),
                        _early_payload['scan_phase'],
                        _early_elapsed,
                    )
                except Exception as _ef:
                    logger.debug("Early flush failed: %s", _ef)

            # STORM CELL DRIVEN SCAN: segment actual storm cells from radar, run ML at hot spots.
            # Replaces the old NWS dense halo grid (which produced one prediction per grid point
            # regardless of whether a storm cell was actually there).  Now we:
            #   1) Download NEXRAD at anchor points (NWS centroids + sub-points + coarse background)
            #   2) Segment storm cells using connected components on reflectivity > 40 dBZ
            #   3) For compact cells: one hot-spot at the reflectivity peak
            #      For linear cells (squall lines): up to 3 hot-spots at local maxima along the line
            #   4) Deduplicate hot-spots across overlapping anchor images (0.25° resolution)
            #   5) Flag each hot-spot as NWS-priority if it falls inside an active warning polygon
            # Result: ~1 prediction per discrete storm cell, not 49+ per NWS warning.
            try:
                logger.info("Running storm-cell driven scan for additional tornado signatures")

                import random as _rnd
                from utils.radar_processor import RadarProcessor as _CellRP
                _cell_rp = _CellRP()

                # --- Build anchor points ---
                _fast_cell_scan = bool(_fast_warning_mode and not _broad_scan_due)
                _anchor_set = {}  # key=(0.5° rounded lat, lon) → (lat, lon, name, is_nws)

                # NWS tornado warning/watch centroids — always analyzed
                _tor_cell_centroids = nws_tor_warning_centroids if _fast_cell_scan else nws_alert_centroids
                for _clat, _clon, _cname in _tor_cell_centroids:
                    _k = (round(_clat * 2) / 2, round(_clon * 2) / 2)
                    _anchor_set[_k] = (_clat, _clon, _cname, True)
                    # Sub-points at ±1° to cover large warning polygons without a full halo
                    for _dlat, _dlon in [(-1.0, 0.0), (1.0, 0.0), (0.0, -1.0), (0.0, 1.0)]:
                        _sk = (round((_clat + _dlat) * 2) / 2, round((_clon + _dlon) * 2) / 2)
                        if _sk not in _anchor_set:
                            _anchor_set[_sk] = (_clat + _dlat, _clon + _dlon, _cname, True)

                # SVR warning centroids — also guaranteed anchors with sub-points
                # (SVR warnings can precede tornadoes; scan them as thoroughly as tornado warnings)
                # SVR halos are NOT skipped during fast-cell scan — SVR warnings are the
                # pre-tornado signal and their ±1° halos must always be evaluated.
                for _clat, _clon, _cname in nws_svr_centroids:
                    _k = (round(_clat * 2) / 2, round(_clon * 2) / 2)
                    _anchor_set[_k] = (_clat, _clon, _cname, True)
                    for _dlat, _dlon in [(-1.0, 0.0), (1.0, 0.0), (0.0, -1.0), (0.0, 1.0)]:
                        _sk = (round((_clat + _dlat) * 2) / 2, round((_clon + _dlon) * 2) / 2)
                        if _sk not in _anchor_set:
                            _anchor_set[_sk] = (_clat + _dlat, _clon + _dlon, _cname, True)

                # Background grid: 2° spacing across central-to-eastern US.
                # Option 4: On quiet days (no active warnings) use only 20 points —
                #   the echo gate makes non-storm points nearly free, but the download
                #   itself still costs ~2-3 s each; 154 downloads × 3 s = 8 min.
                # Option 2: On active days rotate through the full 154-point grid in
                #   slices of 50 so every point is covered every ~3 scans (~9 min)
                #   while each individual scan stays fast.  NWS warning injections
                #   already guarantee hot-spots are always covered regardless.
                _bg_lats = np.arange(28.0, 50.0, 2.0)
                _bg_lons = np.arange(-105.0, -78.0, 2.0)
                _bg_all  = [(float(_bl), float(_bo)) for _bl in _bg_lats for _bo in _bg_lons]

                if _fast_cell_scan:
                    # Keep a rotating background slice even during fast-warning mode so
                    # pre-warning storm cells outside NWS polygons are never completely blind.
                    # 15 points × 3-min fast cycle = full 154-point CONUS covered every ~30 min.
                    try:
                        _bg_offset = int(redis_client.incr("calm:bg_grid_offset") if redis_client else 0)
                    except Exception:
                        _bg_offset = 0
                    _start = (_bg_offset * FAST_WARNING_BG_SLICE) % len(_bg_all)
                    _end   = _start + FAST_WARNING_BG_SLICE
                    _bg_sample = (_bg_all[_start:_end] if _end <= len(_bg_all)
                                  else _bg_all[_start:] + _bg_all[:_end - len(_bg_all)])
                    logger.info(
                        "Cell scan fast path: %d TOR + %d SVR anchors + %d bg-grid points "
                        "(rotating slice %d-%d of %d)",
                        len(nws_tor_warning_centroids), len(nws_svr_centroids),
                        len(_bg_sample), _start, min(_end, len(_bg_all)), len(_bg_all),
                    )
                elif _active_warn_count == 0:
                    # Quiet day — small fixed sample, NWS anchors cover the threat areas
                    _bg_sample = _bg_all[:20]
                else:
                    # Active day — rotate through grid in slices of 50
                    _BG_SLICE = 50
                    try:
                        _bg_offset = int(redis_client.incr("calm:bg_grid_offset") if redis_client else 0)
                    except Exception:
                        _bg_offset = 0
                    _start = (_bg_offset * _BG_SLICE) % len(_bg_all)
                    _end   = _start + _BG_SLICE
                    if _end <= len(_bg_all):
                        _bg_sample = _bg_all[_start:_end]
                    else:  # wrap around
                        _bg_sample = _bg_all[_start:] + _bg_all[:_end - len(_bg_all)]

                for _blat, _blon in _bg_sample:
                    _k = (round(_blat * 2) / 2, round(_blon * 2) / 2)
                    if _k not in _anchor_set:
                        _anchor_set[_k] = (_blat, _blon, None, False)

                _anchor_list = list(_anchor_set.values())
                # Points that share a radar run next to each other, so the
                # parsed radar file is still cached when the next one needs it.
                from utils.nexrad_fetcher import get_nearest_nexrad_sites as _near_sites
                _anchor_list.sort(key=lambda _a: _near_sites(_a[0], _a[1], 1))
                _step_t = time.monotonic()

                # --- Download radar at each anchor in parallel (uses TornadoAI cache) ---
                def _dl_anchor(anchor):
                    _alat, _alon, _aname, _is_nws = anchor
                    try:
                        # Only reflectivity is read here; velocity is fetched
                        # later, for the hot spots that get scored.
                        _img = tornado_ai.download_radar_image(
                            _alat, _alon, reflectivity_only=True)
                        if _img is None:
                            return None
                        # Skip clear-sky anchors unless NWS-priority
                        _refl_pct = float(np.mean(_img[:, :, 0] > 0.35))
                        if _refl_pct < 0.02 and not _is_nws:
                            return None
                        return (_alat, _alon, _aname, _is_nws, _img)
                    except Exception:
                        return None

                _anchor_results = []
                with ThreadPoolExecutor(max_workers=6) as _apool:
                    _afuts = {_apool.submit(_dl_anchor, _a): _a for _a in _anchor_list}
                    for _af in as_completed(_afuts):
                        _ar = _af.result()
                        if _ar is not None:
                            _anchor_results.append(_ar)

                logger.info("Cell scan: %d/%d anchors have storm activity",
                            len(_anchor_results), len(_anchor_list))

                _step_s['cell_radar'] = time.monotonic() - _step_t
                _step_t = time.monotonic()

                # --- Segment cells, collect deduplicated hot-spots ---
                points_to_scan = []
                _seen_hs = {}   # key=(0.25° rounded lat, lon) to deduplicate

                for _alat, _alon, _aname, _is_nws_anchor, _img in _anchor_results:
                    _cells = _cell_rp.segment_storm_cells(_img, _alat, _alon)

                    if not _cells:
                        # No cells segmented — for NWS-priority anchors still scan the centroid
                        if _is_nws_anchor:
                            _hk = (round(_alat * 4) / 4, round(_alon * 4) / 4)
                            if _hk not in _seen_hs:
                                _seen_hs[_hk] = True
                                points_to_scan.append((_alat, _alon, _aname, True))
                        continue

                    for _cell in _cells:
                        for (_hlat, _hlon) in _cell['hot_spots']:
                            # Deduplicate at 0.25° (~28 km) resolution
                            _hk = (round(_hlat * 4) / 4, round(_hlon * 4) / 4)
                            if _hk in _seen_hs:
                                continue
                            _seen_hs[_hk] = True

                            # NWS priority: inside active tornado warning polygon?
                            _nws_pri = _is_nws_anchor or any(
                                point_in_polygon((_hlon, _hlat), _poly)
                                for _poly in nws_warning_polygons
                            )
                            points_to_scan.append((_hlat, _hlon, _aname, _nws_pri))
                            logger.info(
                                "Hot spot %.4f,%.4f type=%s nws=%s",
                                _hlat, _hlon, _cell['cell_type'], _nws_pri,
                            )

                if _fast_cell_scan and len(points_to_scan) > FAST_WARNING_MAX_HOTSPOTS:
                    _before_hotspots = len(points_to_scan)
                    points_to_scan = _cap_fast_warning_hotspots(points_to_scan)
                    logger.info(
                        "Cell scan fast path: capped hot spots %d -> %d",
                        _before_hotspots,
                        len(points_to_scan),
                    )

                logger.info("Storm cell scan: %d hot spots queued for ML", len(points_to_scan))

                _step_s['cell_segment'] = time.monotonic() - _step_t

                # Process all hot-spots concurrently (same _eval_grid_point as before)
                def _eval_grid_point(item):
                    lat, lon = item[0], item[1]
                    location_label = item[2] if len(item) > 2 else None
                    is_nws_priority = item[3] if len(item) > 3 else False
                    try:
                        from utils.geometry import is_over_land
                        if not is_over_land(lat, lon):
                            logger.debug("Grid point %.4f,%.4f skipped — over water", lat, lon)
                            return None
                        radar_image = tornado_ai.download_radar_image(lat, lon)
                        run_ml_here = False
                        radar_source = "Live grid scan"

                        if is_nws_priority:
                            run_ml_here = True
                            radar_source = "NWS alert area (radar analysis)"
                        else:
                            # Hot spots come from storm cell segmentation which already
                            # requires >35 dBZ echo in the PNG, so a second L3 fetch
                            # here is redundant and adds latency.  Use the PNG brightness
                            # that was already computed at anchor download time.
                            if radar_image is not None and isinstance(radar_image, np.ndarray):
                                refl = radar_image[:, :, 0] if (radar_image.ndim == 3 and radar_image.shape[2] >= 1) else radar_image
                                if float(np.mean(refl > 0.35)) > 0.03:
                                    run_ml_here = True
                                    radar_source = "Live grid scan"

                        if not run_ml_here:
                            return None

                        weather_data = get_weather_data(lat, lon)
                        _, _, weather_metrics = convert_weather_conditions_to_severity(weather_data)

                        # Pre-populate indices Redis cache from already-fetched weather_metrics
                        # so clicking this prediction card is instant (no extra API calls).
                        try:
                            _idx = {
                                'lat': lat, 'lon': lon,
                                'cape_j_kg':         weather_metrics.get('cape', 0),
                                'helicity_m2_s2':    weather_metrics.get('helicity', 0),
                                'wind_shear_knots':  weather_metrics.get('wind_shear', 0),
                                'significant_tornado': weather_metrics.get('significant_tornado', 0),
                                'supercell_composite': weather_metrics.get('supercell_composite', 0),
                                'srh_01_km_m2_s2':   weather_metrics.get('srh_01km') or weather_metrics.get('srh_01km_m2_s2'),
                                'shear_06_km_knots': weather_metrics.get('shear_06km_knots') or weather_metrics.get('shear_06km'),
                                'confidence_rating': weather_metrics.get('indices_quality', 'high'),
                                'cape_source':       weather_metrics.get('cape_source', 'hrrr'),
                            }
                            _cache_indices(lat, lon, _idx)
                        except Exception:
                            pass

                        # Reject if weather data is essentially empty (all key fields at zero/default)
                        # — means every API failed for this point; model can't make a reliable call.
                        cape_val  = float(weather_metrics.get('cape', 0) or 0)
                        srh_val   = float(weather_metrics.get('helicity', 0) or 0)
                        shear_val = float(weather_metrics.get('wind_shear', 0) or 0)
                        if cape_val == 0 and srh_val == 0 and shear_val == 0:
                            logger.debug(f"Skipping grid point {lat:.3f},{lon:.3f} — weather data absent")
                            return None

                        if not estimates_enabled():
                            return None

                        weather_metrics['_climo_prob'] = _get_climo_prob(
                            lat, lon, datetime.now(timezone.utc).month)
                        # Score grid points like the main scan. Without this, points around
                        # severe thunderstorm warnings skipped the ingredient gate and never
                        # saw the radar AI. The radar tensor is only fetched when this STP
                        # could reach the cutoff; otherwise the point is dropped here.
                        _grid_stp = weather_metrics.get('significant_tornado')
                        _grid_tensor = _grid_tn = None
                        if tornado_ai.uses_radar_ai() and tornado_ai.storm_score(_grid_stp, 0.0) is not None:
                            if not tornado_ai.storm_score_reachable(_grid_stp):
                                return None
                            try:
                                from utils.nexrad_fetcher import build_nexrad_radar_tensor
                                _grid_contract = build_nexrad_radar_tensor(
                                    lat, lon, datetime.now(timezone.utc), 224)
                                if isinstance(_grid_contract, dict):
                                    _grid_tensor = _grid_contract.get('tensor_3ch')
                                    _grid_tn = tornado_ai.predict_tornet(
                                        _grid_contract, weather_data=weather_metrics)
                            except Exception as _gte:
                                logger.debug("Grid TorNet failed at %.3f,%.3f: %s", lat, lon, _gte)
                        ml_prediction = tornado_ai.predict(
                            radar_image if _grid_tn is None or _grid_tensor is None else _grid_tensor,
                            weather_metrics, tornet_prob=_grid_tn)
                        tornado_ai.rescore(ml_prediction, _grid_stp, _grid_tn)
                        probability = ml_prediction.get('probability', 0)
                        prob_threshold = 0.45 if is_nws_priority else 0.50
                        if probability <= prob_threshold:
                            return None
                        # Quality gate: below HIGH (prob < 0.65) require STP >= 1.0 OR
                        # at least two of: shear >= 40 kt, SRH >= 250 m²/s².
                        # NWS-priority points (inside active tornado warning) are exempt —
                        # NWS has already confirmed the threat; don't second-guess it.
                        if probability < 0.65 and not is_nws_priority:
                            _stp   = float(weather_metrics.get('significant_tornado', 0) or 0)
                            _shear = float(weather_metrics.get('wind_shear', 0) or 0)
                            _srh   = float(weather_metrics.get('helicity', 0) or 0)
                            _strong = (_shear >= 40) + (_srh >= 250)
                            if _stp < 0.5 and _strong < 2:
                                logger.info("Skipping grid %.4f,%.4f — prob=%.2f insufficient ingredients (STP=%.2f shear=%.0f SRH=%.0f)",
                                            lat, lon, probability, _stp, _shear, _srh)
                                return None

                        location_name = location_label or get_location_name(lat, lon) or f"Area near {lat:.4f},{lon:.4f}"
                        display_chance = min(100, max(1, int(probability * 100)))
                        severity = ml_prediction.get('severity', 'LOW')
                        now_utc = datetime.now(timezone.utc)
                        # Stable ID: same grid cell always gets the same ID so
                        # carry-forward can recognise it as a storm continuation.
                        # Date-scoped (like _stable_id above) so the id cannot collide
                        # with a weeks-old DB row carrying stale radar snapshot paths.
                        import hashlib as _hl2
                        _grid_key = f"{now_utc.strftime('%Y%m%d')}:{round(lat, 1)},{round(lon, 1)}"
                        _stable_grid_id = f"grid-{_hl2.md5(_grid_key.encode()).hexdigest()[:8]}"
                        pred = {
                            'id': _stable_grid_id,
                            'tornado_probability': round(probability, 4),
                            'name': f"Radar Analysis: {location_name}" if is_nws_priority else f"Radar Activity: {location_name}",
                            'score_method': (ml_prediction.get('raw_output') or {}).get('method'),
                            'risk_level': severity.lower(),
                            'risk': severity.lower(),
                            'formation_chance': display_chance,
                            'chance': display_chance,
                            'direction': 'NE',
                            'speed': 25,
                            'cape': weather_metrics.get('cape', 0),
                            'cape_type': weather_metrics.get('cape_type'),
                            'mucin': weather_metrics.get('mucin'),
                            'helicity': weather_metrics.get('helicity', 0),
                            'srh_01km': weather_metrics.get('srh_01km', 0),
                            'wind_shear': weather_metrics.get('wind_shear'),
                            'storm_motion': weather_metrics.get('storm_motion'),
                            'temp': round((weather_metrics['temperature'] - 32) * 5 / 9, 1) if weather_metrics.get('temperature') is not None else None,
                            'dewpoint': round((weather_metrics['dewpoint'] - 32) * 5 / 9, 1) if weather_metrics.get('dewpoint') is not None else None,
                            'humidity': weather_metrics.get('humidity'),
                            'pressure': weather_metrics.get('pressure'),
                            'stp': weather_metrics.get('significant_tornado'),
                            'scp': weather_metrics.get('supercell_composite'),
                            'lapse_rate': weather_metrics.get('lapse_rate'),
                            'severity_index': round(probability * 10, 1),
                            'significant_tornado': weather_metrics.get('significant_tornado'),
                            'supercell_composite': weather_metrics.get('supercell_composite'),
                            'shear': f"{weather_metrics.get('wind_shear', 25)} knots",
                            'radar': radar_source,
                            'lat': lat,
                            'lon': lon,
                            'polygon': None,
                            'description': f"Radar-detected storm activity with {display_chance}% tornado probability",
                            # This remains an experimental ML prediction, but keep
                            # the official-overlap signal when the hot spot came
                            # from, or landed inside, an active warning polygon.
                            # The preview uses this to show "NWS + CALM ML"
                            # instead of making the two signals compete.
                            'nws_alert': bool(is_nws_priority),
                            'official_warning_overlap': bool(is_nws_priority),
                            'is_ml_prediction': True,
                            'prediction_type': 'tornado',
                            'timestamp': now_utc.isoformat(),
                            'location': location_name,
                            'confidence': ml_prediction.get('confidence', 0),
                            'valid_from_utc': now_utc.isoformat(),
                            'valid_until_utc': (now_utc + timedelta(hours=2)).isoformat(),
                            'confidence_rating': 'high' if display_chance >= 70 else 'medium' if display_chance >= 40 else 'low',
                            'cape_source': 'weather_api',
                            'reason': _prediction_reason(weather_metrics, radar_source),
                            'uncertainty': ml_prediction.get('uncertainty'),
                            'feature_attribution': ml_prediction.get('feature_attribution'),
                        }
                        ref_path, srv_path, rot_path = _save_radar_snapshot(lat, lon, _stable_grid_id)
                        pred['radar_ref_path'] = ref_path
                        pred['radar_srv_path'] = srv_path
                        pred['radar_rot_path'] = rot_path
                        logger.info(f"Added grid-based prediction for {location_name}")
                        return pred
                    except Exception as e:
                        logger.error(f"Error processing grid point {lat:.4f},{lon:.4f}: {e}")
                        return None

                # Same knob as the city scan (was a fixed 10; grid points are
                # the long phase on active days).
                _step_t = time.monotonic()
                _grid_workers = int(os.getenv('CALM_SCAN_WORKERS', '12'))
                logger.info("Grid scan: %d points, %d workers", len(points_to_scan), _grid_workers)
                with ThreadPoolExecutor(max_workers=_grid_workers) as grid_pool:
                    grid_futures = {grid_pool.submit(_eval_grid_point, item): item
                                    for item in points_to_scan}
                    for future in as_completed(grid_futures):
                        pred = future.result()
                        if pred is not None:
                            predictions.append(pred)
                            with _predictions_lock:
                                get_tornado_predictions.in_progress_predictions.append(pred)
                            try:
                                log_prediction(pred)
                            except Exception as _le:
                                logger.debug("log_prediction error: %s", _le)
                _step_s['scoring'] = time.monotonic() - _step_t

            except Exception as e:
                logger.error(f"Error scanning radar grid: {e}")
            finally:
                from utils.nexrad_fetcher import clear_l3_interp_cache
                clear_l3_interp_cache()

            with _predictions_lock:
                get_tornado_predictions.last_ml_scan = current_time
                
        # Carry forward still-valid ML predictions from the previous scan cycle.
        # If this scan produced fewer ML results (e.g. conditions weakened but
        # haven't fully cleared), don't discard predictions that are still within
        # their valid_until_utc window.
        try:
            import math as _cfmath
            def _hav_cf(la1, lo1, la2, lo2):
                R = 6371.0
                p1, p2 = _cfmath.radians(la1), _cfmath.radians(la2)
                dp = _cfmath.radians(la2 - la1); dl = _cfmath.radians(lo2 - lo1)
                a = _cfmath.sin(dp/2)**2 + _cfmath.cos(p1)*_cfmath.cos(p2)*_cfmath.sin(dl/2)**2
                return R * 2 * _cfmath.atan2(_cfmath.sqrt(a), _cfmath.sqrt(1-a))

            SUPERSEDE_RADIUS_KM = 80.0   # new pred within this range replaces old
            INHERIT_RADIUS_KM   = 150.0  # wider match for fast-moving storms (carry + inheritance)

            # Prune retired-prediction shadow cache entries older than 30 min.
            _now_ts = current_time.timestamp()
            for _rid in list(_retired_cache.keys()):
                if _now_ts - _retired_cache[_rid]['retired_at'] > _RETIRED_TTL_S:
                    del _retired_cache[_rid]

            prev_cache = getattr(get_tornado_predictions, 'cached_predictions', None) or []
            prev_ml = [
                p for p in prev_cache
                if p.get('is_ml_prediction') and p.get('valid_until_utc')
                and p['valid_until_utc'] > current_time.isoformat()
            ]
            prev_by_id = {p.get('id'): p for p in prev_ml}
            new_ml = [p for p in predictions if p.get('is_ml_prediction')]
            new_ml_ids = {p.get('id') for p in new_ml}

            import datetime as _dt
            MAX_ALERT_AGE_S = 3 * 3600  # 3 hours — applies to both confirmed and carried predictions

            # Inherit first_seen_utc / update_count / probability_history from previous predictions.
            # Match by stable ID first, then by spatial proximity.
            # Falls back to _retired_cache so a storm that briefly dipped below thresholds
            # and re-emerges in the next scan still shows "Active Xh" rather than "just found".
            for pred in new_ml:
                old = prev_by_id.get(pred.get('id'))
                if not old:
                    for prev in prev_ml:
                        if _hav_cf(pred['lat'], pred['lon'], prev['lat'], prev['lon']) <= INHERIT_RADIUS_KM:
                            old = prev
                            break
                if not old:
                    # Check recently-retired predictions as a fallback
                    for _entry in _retired_cache.values():
                        _rp = _entry['prediction']
                        if _hav_cf(pred['lat'], pred['lon'], _rp['lat'], _rp['lon']) <= INHERIT_RADIUS_KM:
                            old = _rp
                            logger.info("Inheritance from retired cache: %s → %s", _rp.get('location'), pred.get('location'))
                            break
                if old:
                    old_first_seen = old.get('first_seen_utc') or old.get('timestamp', pred['timestamp'])
                    # If the prediction has been active for > 3 hours, expire it and start fresh.
                    # The next scan will generate a new alert if conditions still warrant it.
                    try:
                        _age_s = (current_time - _dt.datetime.fromisoformat(old_first_seen.replace('Z', '+00:00')).replace(tzinfo=None)).total_seconds()
                    except Exception:
                        _age_s = 0
                    if _age_s >= MAX_ALERT_AGE_S:
                        logger.info("Expiring ML prediction %s after %.1fh — will reissue as fresh alert", pred.get('location'), _age_s / 3600)
                        pred['first_seen_utc']  = pred['timestamp']
                        pred['update_count']    = 0
                        pred['is_continuation'] = False
                        pred['probability_history'] = [{
                            'timestamp':  pred['timestamp'],
                            'probability': pred.get('tornado_probability') or pred.get('probability'),
                            'risk_level':  pred.get('risk_level'),
                        }]
                    else:
                        pred['first_seen_utc'] = old_first_seen
                        pred['update_count']   = (old.get('update_count') or 0) + 1
                        pred['is_continuation'] = True
                        # Append this scan's reading to the history inherited from old prediction
                        history = list(old.get('probability_history') or [])
                        history.append({
                            'timestamp':  pred['timestamp'],
                            'probability': pred.get('tornado_probability') or pred.get('probability'),
                            'risk_level':  pred.get('risk_level'),
                        })
                        pred['probability_history'] = history[-20:]  # cap at 20 entries (~100 min)
                else:
                    pred['first_seen_utc']  = pred['timestamp']
                    pred['update_count']    = 0
                    pred['is_continuation'] = False
                    pred['probability_history'] = [{
                        'timestamp':  pred['timestamp'],
                        'probability': pred.get('tornado_probability') or pred.get('probability'),
                        'risk_level':  pred.get('risk_level'),
                    }]

            # Maximum carry-forward cycles without a fresh scan confirmation.
            # Each scan cycle is ~5 min.  The limit shrinks progressively if the
            # prediction has NOT been confirmed by a new hot-spot in the last N cycles
            # — this prevents stale predictions lingering for 2 hours after a storm
            # dissipates.  If a NWS warning is still active (nws_alert=True) the full
            # limit is always used because the threat is institutionally confirmed.
            #
            # With fresh confirmation (superseded → new prediction, so carry never runs):
            #   HIGH: effectively unlimited — expires via MAX_ALERT_AGE_S
            #   MODERATE: up to 24 cycles ≈ 2 h
            #   LOW: up to 12 cycles ≈ 1 h
            #
            # Without confirmation (no new hot-spot → prediction just carries):
            #   > 8 cycles (~40 min): reduce cap to 12 for HIGH, 10 for MODERATE, 6 for LOW
            #   > 16 cycles (~80 min): reduce cap to 18 for HIGH, 16 for MODERATE, 8 for LOW
            def _max_carry(pred):
                rl    = pred.get('risk_level', 'low')
                carry = pred.get('carry_count', 0)
                nws   = bool(pred.get('nws_alert'))
                # Full carry limits — used when NWS alert is still active
                full = 36 if rl == 'high' else (24 if rl == 'moderate' else 12)
                if nws:
                    return full
                # Without an active NWS alert: once a prediction has been carried
                # ~40 min (8 cycles) without a fresh scan confirmation, apply a
                # tighter cap so stale predictions from dissipated storms retire
                # in ~60 min (MODERATE) or ~100 min (HIGH) rather than the full 2-3 h.
                if carry > 8:
                    unconfirmed = 20 if rl == 'high' else (12 if rl == 'moderate' else 6)
                    return min(full, unconfirmed)
                return full

            def _under_active_warning(lat, lon):
                """True if (lat, lon) sits inside any currently-active NWS Tornado
                Warning or Severe Thunderstorm Warning polygon."""
                return any(
                    point_in_polygon((lon, lat), poly)
                    for poly in nws_warning_polygons
                )

            # Carry forward old predictions only if NOT spatially superseded by a new one,
            # not stale beyond the carry-cycle limit, and still within valid_until window.
            for p in prev_ml:
                if p.get('id') in new_ml_ids:
                    continue  # already regenerated with same stable ID

                # ── Warning-anchored override ────────────────────────────────────
                # If this prediction sits inside an active NWS Tornado Warning OR
                # Severe Thunderstorm Warning, never retire it on carry-count alone.
                # The storm is confirmed still present by an official warning; retiring
                # CALM's prediction while the warning is live is a guaranteed miss.
                _pred_under_warning = _under_active_warning(p['lat'], p['lon'])

                # Drop if carried too many times without scan confirmation
                carry_count = p.get('carry_count', 0)
                if carry_count >= _max_carry(p):
                    if _pred_under_warning:
                        # Storm is still warned — keep it alive but downgrade one step
                        # so the UI reflects reduced confidence while the warning holds.
                        _rl_map = {'extreme': 'high', 'high': 'moderate', 'moderate': 'low', 'low': 'low', 'very-low': 'very-low'}
                        _downgraded_rl = _rl_map.get(p.get('risk_level', 'low'), 'low')
                        logger.info(
                            "SVR anchor: keeping retired prediction %s (carry=%d) — "
                            "inside active NWS warning, downgraded to %s",
                            p.get('location'), carry_count, _downgraded_rl,
                        )
                        p = dict(p)
                        p['risk_level'] = _downgraded_rl
                        p['carry_count'] = carry_count  # don't increment; max_carry won't re-block
                        # fall through to the carry logic below
                    else:
                        logger.info("Retiring ML prediction %s (carry_count=%d, conditions changed)", p.get('location'), carry_count)
                        _retired_cache[p.get('id', '')] = {'prediction': p, 'retired_at': current_time.timestamp()}
                        continue

                superseders = [
                    n for n in new_ml
                    if _hav_cf(p['lat'], p['lon'], n['lat'], n['lon']) <= INHERIT_RADIUS_KM
                ]
                superseded = bool(superseders)
                if superseded and _pred_under_warning:
                    def _risk_rank(_p):
                        return {'very-low': 0, 'low': 1, 'moderate': 2, 'high': 3, 'extreme': 4}.get(
                            (_p.get('risk_level') or 'low').lower(), 1)
                    def _prob_val(_p):
                        try:
                            return float(_p.get('tornado_probability') or _p.get('probability') or 0)
                        except Exception:
                            return 0.0
                    strongest_new = max(
                        superseders,
                        key=lambda _n: (_risk_rank(_n), _prob_val(_n)),
                    )
                    old_rank = _risk_rank(p)
                    new_rank = _risk_rank(strongest_new)
                    old_prob = _prob_val(p)
                    new_prob = _prob_val(strongest_new)
                    # A fast warning scan may cap out the original hot spot and
                    # replace it with weaker nearby evidence. Do not let that
                    # look like CALM changed its mind while the NWS warning is
                    # still active; keep the stronger prior signal visible as a
                    # warning-anchored continuation until it is truly replaced.
                    if old_rank > new_rank or (old_rank == new_rank and old_prob >= new_prob + 0.10):
                        carried = dict(p)
                        carried['timestamp'] = current_time.isoformat()
                        carried['is_continuation'] = True
                        _count_carry(carried, p, _now_ts)
                        carried['nws_alert'] = True
                        carried['official_warning_overlap'] = True
                        carried['continuity_status'] = 'warning_anchored'
                        carried['continuity_reason'] = 'Active NWS warning; newer scan found weaker nearby ML evidence'
                        if not carried.get('first_seen_utc'):
                            carried['first_seen_utc'] = p.get('timestamp', current_time.isoformat())
                        predictions.append(carried)
                        logger.info(
                            "Warning anchor: carrying stronger ML prediction %s despite weaker superseder "
                            "(old=%s %.2f new=%s %.2f)",
                            p.get('location'), p.get('risk_level'), old_prob,
                            strongest_new.get('risk_level'), new_prob,
                        )
                    continue
                if not superseded:
                    # Age check — drop carried predictions older than 3 hours.
                    # This mirrors the expiry logic in the new_ml inheritance block.
                    _cf_first_seen = p.get('first_seen_utc') or p.get('timestamp', '')
                    try:
                        _cf_age_s = (current_time - _dt.datetime.fromisoformat(
                            _cf_first_seen.replace('Z', '+00:00')).replace(tzinfo=None)).total_seconds()
                    except Exception:
                        _cf_age_s = 0
                    if _cf_age_s >= MAX_ALERT_AGE_S:
                        if _pred_under_warning:
                            # Active warning overrides the 3-hour age cap too — extend by 1 hour
                            if _cf_age_s < MAX_ALERT_AGE_S + 3600:
                                logger.info("SVR anchor: extending %s past age cap (%.1fh) — inside active NWS warning",
                                            p.get('location'), _cf_age_s / 3600)
                                # fall through to carry
                            else:
                                logger.info("Carry-forward: retiring %s after %.1fh even with warning (absolute cap)", p.get('location'), _cf_age_s / 3600)
                                _retired_cache[p.get('id', '')] = {'prediction': p, 'retired_at': current_time.timestamp()}
                                continue
                        else:
                            logger.info("Carry-forward: retiring %s after %.1fh (age cap)", p.get('location'), _cf_age_s / 3600)
                            _retired_cache[p.get('id', '')] = {'prediction': p, 'retired_at': current_time.timestamp()}
                            continue

                    # Stamp with the current scan time so "updated X ago" reflects the
                    # last time this prediction was verified, not when it was first created.
                    carried = dict(p)
                    carried['timestamp'] = current_time.isoformat()
                    carried['is_continuation'] = True
                    _count_carry(carried, p, _now_ts)
                    if not carried.get('first_seen_utc'):
                        carried['first_seen_utc'] = p.get('timestamp', current_time.isoformat())
                    # Mark as NWS-anchored if an active warning covers this location.
                    # This gives _max_carry the full carry limit on the next cycle.
                    if _pred_under_warning and not carried.get('nws_alert'):
                        carried['nws_alert'] = True
                        logger.info("SVR anchor: flagging carried %s as nws_alert=True", carried.get('location'))
                    # Re-apply gates on carry to catch predictions that slipped through
                    # when conditions were briefly stronger, or when gate thresholds changed.
                    _carried_stp = float(carried.get('stp') or 0)
                    _carried_hlc = float(carried.get('helicity') or 0)
                    _carried_rl  = carried.get('risk_level', 'low')
                    if _carried_stp < 0.3 and _carried_hlc < 120 and _carried_rl in ('moderate', 'high'):
                        carried['risk_level'] = 'low'
                        logger.info("Carry gate: %s downgraded → low (STP=%.2f, hlc=%.0f)", carried.get('location'), _carried_stp, _carried_hlc)
                    elif _carried_stp < 0.5 and _carried_hlc < 150 and _carried_rl == 'high':
                        carried['risk_level'] = 'moderate'
                        logger.info("Carry gate: %s downgraded → moderate (STP=%.2f, hlc=%.0f)", carried.get('location'), _carried_stp, _carried_hlc)
                    predictions.append(carried)
                    logger.info("Carrying forward ML prediction %s (carry_count=%d, not superseded)", p.get('location'), carried.get('carry_count', 0))
        except Exception as _ce:
            logger.debug("Carry-forward failed: %s", _ce)

        # Cluster nearby ML predictions using AgglomerativeClustering with complete
        # linkage (max-distance linkage). Complete linkage guarantees that the maximum
        # distance between any two points in a cluster never exceeds the threshold.
        # This prevents DBSCAN-style "chaining" where A→B→C all merge even if A and C
        # are 200+ km apart (common along squall lines and bow echoes).
        # NWS alert cards are kept as-is; only ML predictions are clustered.
        try:
            import math as _math
            import numpy as _np
            from sklearn.cluster import AgglomerativeClustering as _AgglomCluster

            # Maximum allowed diameter of any cluster in km.
            # With complete linkage this is a hard guarantee: no two members will
            # be further apart than this.
            #
            # 25 km (~15 mi) is chosen so that:
            #   • Duplicate detections of the *same* storm (mesocyclone ~5–10 km
            #     wide, typically re-detected within 10–15 km between grid cells)
            #     collapse into one card.
            #   • Adjacent QLCS mesovortices (typically 20–40 km apart on a rotating
            #     squall line) stay as separate cards — we must NOT glue two real
            #     tornadoes into one bubble.
            #   • Two unrelated supercells on opposite sides of a metro (often
            #     30+ km apart) never merge.
            # The old 100 km ceiling could swallow a whole outbreak into one card.
            MAX_CLUSTER_DIAMETER_KM = 25.0

            def _convex_hull(pts):
                pts = sorted(set(pts))
                if len(pts) <= 1:
                    return pts
                def cross(O, A, B):
                    return (A[0]-O[0])*(B[1]-O[1]) - (A[1]-O[1])*(B[0]-O[0])
                lower, upper = [], []
                for p in pts:
                    while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0: lower.pop()
                    lower.append(p)
                for p in reversed(pts):
                    while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0: upper.pop()
                    upper.append(p)
                return lower[:-1] + upper[:-1]

            def _cluster_polygon(cluster, pad_deg=0.4):
                """Padded convex hull of all member points."""
                pts = [(p['lat'], p['lon']) for p in cluster]
                if len(pts) == 1:
                    lat, lon = pts[0]
                    return [[lat+pad_deg, lon], [lat, lon+pad_deg],
                            [lat-pad_deg, lon], [lat, lon-pad_deg]]
                hull = _convex_hull(pts)
                if len(hull) < 3:
                    lats = [p[0] for p in pts]; lons = [p[1] for p in pts]
                    return [[max(lats)+pad_deg, min(lons)-pad_deg],
                            [max(lats)+pad_deg, max(lons)+pad_deg],
                            [min(lats)-pad_deg, max(lons)+pad_deg],
                            [min(lats)-pad_deg, min(lons)-pad_deg]]
                clat = sum(p[0] for p in hull) / len(hull)
                clon = sum(p[1] for p in hull) / len(hull)
                padded = []
                for lat, lon in hull:
                    dlat = lat - clat; dlon = lon - clon
                    mag = _math.sqrt(dlat**2 + dlon**2) or 1
                    padded.append([lat + pad_deg * dlat/mag, lon + pad_deg * dlon/mag])
                return padded

            ml_preds = [p for p in predictions if p.get('is_ml_prediction')]
            nws_preds = [p for p in predictions if not p.get('is_ml_prediction')]

            merged = []
            if ml_preds:
                n_ml = len(ml_preds)
                if n_ml == 1:
                    labels = [0]
                else:
                    # Build pairwise haversine distance matrix (km) and cluster
                    # with complete linkage so no two points in a cluster are
                    # more than MAX_CLUSTER_DIAMETER_KM apart.
                    dist_km = _np.zeros((n_ml, n_ml))
                    for _i in range(n_ml):
                        for _j in range(_i + 1, n_ml):
                            d = _hav_cf(ml_preds[_i]['lat'], ml_preds[_i]['lon'],
                                        ml_preds[_j]['lat'], ml_preds[_j]['lon'])
                            dist_km[_i, _j] = dist_km[_j, _i] = d
                    labels = _AgglomCluster(
                        n_clusters=None,
                        distance_threshold=MAX_CLUSTER_DIAMETER_KM,
                        metric='precomputed',
                        linkage='complete',
                    ).fit_predict(dist_km)

                cluster_map: dict = {}
                for idx, label in enumerate(labels):
                    cluster_map.setdefault(label, []).append(ml_preds[idx])

                for label, cluster in cluster_map.items():
                    # Representative = highest tier, then highest probability, so a
                    # lowered storm cannot hide a stronger neighbour.
                    rep = max(cluster, key=lambda p: (
                        {'moderate': 2, 'high': 3, 'extreme': 4}.get((p.get('risk_level') or '').lower(), 1),
                        p.get('tornado_probability') or p.get('formation_chance', 0) / 100))

                    if len(cluster) == 1:
                        rep = dict(rep)
                        rep['cluster_size'] = 1
                        rep['polygon'] = _cluster_polygon(cluster)
                        merged.append(rep)
                        continue

                    # Probability-weighted centroid — shifts position toward the
                    # highest-confidence point rather than the geographic midpoint.
                    probs = [p.get('tornado_probability') or p.get('formation_chance', 0) / 100 for p in cluster]
                    total_w = sum(probs) or len(cluster)
                    clat = sum(p['lat'] * w for p, w in zip(cluster, probs)) / total_w
                    clon = sum(p['lon'] * w for p, w in zip(cluster, probs)) / total_w

                    # Aggregate atmospheric indices: take the max across members so
                    # the merged card reflects the most severe conditions in the cluster.
                    def _maxval(key):
                        vals = [p.get(key) for p in cluster if p.get(key) is not None]
                        return max(vals) if vals else None

                    seen: dict = {}
                    for p in cluster:
                        loc = p.get('location') or p.get('name') or ''
                        if loc and loc not in seen:
                            seen[loc] = True
                    locations = ', '.join(list(seen.keys())[:3])

                    merged_pred = dict(rep)
                    merged_pred['lat'] = clat
                    merged_pred['lon'] = clon
                    merged_pred['location'] = locations
                    merged_pred['cluster_size'] = len(cluster)
                    merged_pred['polygon'] = _cluster_polygon(cluster)
                    merged_pred['id'] = f"cluster-{rep.get('id','')[:12]}"
                    # Store member lat/lons for min-distance computation vs NWS warnings
                    merged_pred['cluster_members'] = [[p['lat'], p['lon']] for p in cluster]
                    # Override indices with cluster-max values
                    for key in ('cape', 'helicity', 'stp', 'scp', 'srh_01km', 'wind_shear'):
                        v = _maxval(key)
                        if v is not None:
                            merged_pred[key] = v
                    if merged_pred.get('wind_shear') is not None:
                        merged_pred['shear'] = f"{merged_pred['wind_shear']} knots"  # text copy saved to the DB
                    merged.append(merged_pred)
                    # Per-merge telemetry: how many members, their IDs, and the
                    # actual max pairwise distance inside the cluster. If we see
                    # this line firing, clustering is doing real work.
                    try:
                        _member_ids = [str(p.get('id', ''))[:12] for p in cluster]
                        _max_pair_km = 0.0
                        for _a in range(len(cluster)):
                            for _b in range(_a + 1, len(cluster)):
                                _d = _hav_cf(cluster[_a]['lat'], cluster[_a]['lon'],
                                             cluster[_b]['lat'], cluster[_b]['lon'])
                                if _d > _max_pair_km:
                                    _max_pair_km = _d
                        logger.info(
                            "cluster-merge: %d members (ids=%s) → %s | max_pair=%.1fkm | prob=%.2f",
                            len(cluster), _member_ids, locations[:60], _max_pair_km,
                            rep.get('tornado_probability') or rep.get('formation_chance', 0) / 100,
                        )
                    except Exception:
                        pass

            predictions = nws_preds + merged
            # Top-line: did clustering actually reduce anything?
            # If n_in == n_out we're a no-op (not necessarily wrong, but worth
            # watching during stacked-prediction events).
            logger.info(
                "[SCAN] Done  | %d areas | %d ML -> %d clusters + %d NWS = %d total | %.0fs",
                len(high_priority_areas),
                len(ml_preds), len(merged),
                len(nws_preds),
                len(nws_preds) + len(merged),
                time.monotonic() - _scan_t0,
            )
        except Exception as _e:
            logger.warning("Clustering failed: %s", _e)

        _step_s = {k: round(v, 1) for k, v in _step_s.items()}
        if _step_s:
            logger.info("[SCAN] Steps | %s", ' | '.join(f'{k}={v:.1f}s' for k, v in _step_s.items()))

        logger.info(
            "[TORNET] loaded=%s mode=%s candidates=%d contract=%d missing=%d ok=%d none=%d errors=%d blended=%d persisted=%d last_reason=%s",
            int(bool(_tornet_scan_diag.get('loaded'))),
            _tornet_scan_diag.get('mode') or 'none',
            int(_tornet_scan_diag.get('candidates') or 0),
            int(_tornet_scan_diag.get('radar_contract_present') or 0),
            int(_tornet_scan_diag.get('radar_contract_missing') or 0),
            int(_tornet_scan_diag.get('inference_ok') or 0),
            int(_tornet_scan_diag.get('inference_none') or 0),
            int(_tornet_scan_diag.get('inference_error') or 0),
            int(_tornet_scan_diag.get('blended_count') or 0),
            int(_tornet_scan_diag.get('persisted_available_count') or 0),
            _tornet_scan_diag.get('last_reason') or 'none',
        )

        # In-memory cache: short TTL so each worker re-reads from Redis on the
        # next request rather than serving stale per-process data.
        # calm:predictions in Redis has NO TTL — it holds the last complete clustered
        # result permanently and is only overwritten when a new scan finishes.
        # A time-based TTL caused empty-map windows when the key expired mid-scan.
        in_memory_ttl = 120
        scan_completed_at = datetime.now(timezone.utc)

        # Strip hardcoded NWS-alert-injected entries (is_ml_prediction=False) from the
        # predictions payload. These use fixed values (50% watches, 90% warnings) and
        # add no ML signal — NWS alerts are already shown via the separate alerts layer.
        ml_predictions = [p for p in predictions if p.get('is_ml_prediction')]
        # Merged and carried storms must be settled before the page payload is
        # written; log_prediction() runs after it.
        for _p in ml_predictions:
            _sync_ingredient_tier(_p)
        with _predictions_lock:
            get_tornado_predictions.cached_predictions = ml_predictions
            get_tornado_predictions.cache_timestamp = scan_completed_at
            get_tornado_predictions.cache_ttl = in_memory_ttl
            get_tornado_predictions.processing_complete = True
        _scan_in_progress.clear()  # allow the next request to start a new scan
        _ml_count = sum(1 for p in predictions if p.get('is_ml_prediction'))
        _broadcast_sse('scan_complete', {
            'timestamp': scan_completed_at.isoformat(),
            'prediction_count': _ml_count,
        })
        if redis_client:
            try:
                cache_payload = {
                    'predictions': predictions,
                    'cache_time': scan_completed_at.isoformat(),
                    'scan_complete': True,
                    'scan_phase': 'complete',
                    'scan_started_at': current_time.isoformat(),
                }
                # Safety TTL: 2× the normal 900 s scan interval. If the scan
                # worker dies or wedges, the key expires after 30 min and the
                # API surfaces an empty result (a visible failure) rather than
                # silently serving stale data forever. A healthy scan loop
                # refreshes this every ≤900 s so the TTL never fires in
                # normal operation.
                redis_client.set("calm:predictions", json.dumps(cache_payload), ex=1800)
                redis_client.delete("calm:predictions:partial")
                # Clear the scan-in-progress flag now that the full clustered
                # result is in Redis. Workers will pick up the new data on
                # their next request.
                redis_client.delete("calm:scan_in_progress")
                _write_scan_metrics(
                    phase='complete',
                    completed_at_utc=scan_completed_at.isoformat(),
                    complete_elapsed_seconds=round(time.monotonic() - _scan_t0, 1) if '_scan_t0' in locals() else None,
                    prediction_count=len(predictions),
                    ml_count=_ml_count,
                    nws_count=sum(1 for p in predictions if p.get('nws_alert')),
                    tornet=_tornet_scan_diag,
                    step_seconds=_step_s,
                    scan_in_progress=False,
                    last_error=None,
                )
            except Exception as e:
                logger.warning(f"Redis predictions cache write failed: {e}")
        
        # Log each prediction to the database for future validation.
        # HIGH/EXTREME SSE alerts fire here — AFTER cached_predictions is set and
        # scan_complete is broadcast — so the prediction is visible in the sidebar
        # by the time the user taps the toast notification.
        for prediction in predictions:
            log_prediction(prediction)
            risk  = (prediction.get('risk_level') or '').lower()
            is_ml = prediction.get('is_ml_prediction')

            if is_ml and risk in ('high', 'extreme'):
                # One persistence check per prediction, shared by SSE + push.
                # Extreme always persists immediately; High requires two
                # consecutive scan hits unless Vrot override is present.
                _persistence_ok = (
                    risk == 'extreme'
                    or _record_hit_and_check_persistence(prediction)
                )

                # SSE in-app toast: fires when persistence is confirmed.
                if _persistence_ok:
                    try:
                        _broadcast_sse('prediction', {
                            'id':               prediction.get('id'),
                            'timestamp':        prediction.get('timestamp'),
                            'lat':              prediction.get('lat'),
                            'lon':              prediction.get('lon'),
                            'location':         prediction.get('location'),
                            'risk_level':       prediction.get('risk_level'),
                            'formation_chance': prediction.get('formation_chance'),
                            'probability':      prediction.get('tornado_probability') or prediction.get('probability'),
                            'confidence_rating': prediction.get('confidence_rating'),
                        })
                    except Exception as _sse_err:
                        logger.debug("SSE broadcast failed: %s", _sse_err)

                # Push: persistence + quiet hours + 30-min throttle.
                if _should_send_push(prediction, _persistence_ok):
                    try:
                        send_push_for_prediction(prediction)
                    except Exception as _push_err:
                        logger.debug("Push notification failed: %s", _push_err)
                    # Mobile (Expo) push runs alongside Web Push so phones get
                    # notified even when the browser tab isn't open. The
                    # dispatcher applies its own 30-mi proximity filter.
                    try:
                        sent_n = send_expo_push_for_prediction(prediction)
                        if sent_n:
                            logger.info(
                                "Expo push sent to %d device(s) for prediction %s (%s)",
                                sent_n, prediction.get('id'), prediction.get('location'),
                            )
                    except Exception as _push_err:
                        logger.debug("Expo push notification failed: %s", _push_err)

        # If it's a new day, try to validate yesterday's predictions
        today = datetime.now(timezone.utc).strftime("%Y-%m-%d")
        with _predictions_lock:
            last_validation_date = getattr(get_tornado_predictions, 'last_validation_date', None)
        
        if last_validation_date != today:
            # Run validation for predictions from yesterday
            validate_predictions(days_ago=1)
            with _predictions_lock:
                get_tornado_predictions.last_validation_date = today
        
        # If batch size was specified, return just that batch
        if batch_size and batch_size > 0:
            start_idx = 0
            end_idx = min(batch_size, len(predictions))
            total_batches = (len(predictions) + batch_size - 1) // batch_size
            
            return _pred_response({
                'status': 'success',
                'predictions': predictions[start_idx:end_idx],
                'batch_index': 0,
                'total_batches': total_batches,
                'has_more': end_idx < len(predictions),
                'total_predictions': len(predictions)
            })

        # Return all predictions at once (default)
        return _pred_response({
            'status': 'success',
            'predictions': predictions
        })
    
    except Exception as e:
        _scan_in_progress.clear()  # ensure lock is released on error
        _write_scan_metrics(
            phase='error',
            scan_in_progress=False,
            last_error=str(e),
        )
        app.logger.error("Error generating predictions: %s", e, exc_info=True)
        return jsonify({
            'status': 'error',
            'message': str(e)
        }), 500


@app.route('/api/tornado/predictions/export', methods=['GET'])
def export_predictions():
    """Export current tornado predictions as CSV or GeoJSON for researchers/chasers."""
    fmt = request.args.get('format', 'json').lower()
    if fmt not in ('csv', 'geojson'):
        return jsonify({'error': 'format must be csv or geojson'}), 400
    try:
        with app.test_request_context('/api/tornado/predictions'):
            resp = get_tornado_predictions()
        if isinstance(resp, tuple):
            resp, status = resp
        else:
            status = 200
        if status != 200:
            return jsonify({'error': 'Failed to get predictions'}), 502
        data = resp.get_json()
        predictions = data.get('predictions') or []
        if fmt == 'csv':
            import csv
            buf = io.StringIO()
            writer = csv.writer(buf)
            writer.writerow([
                'id', 'lat', 'lon', 'location', 'risk_level', 'formation_chance', 'cape', 'helicity', 'shear',
                'nws_alert', 'is_ml_prediction', 'confidence_rating', 'cape_source', 'significant_tornado',
                'supercell_composite', 'srh_01_km_m2_s2', 'shear_06_km_knots', 'reason', 'valid_until_utc'
            ])
            for p in predictions:
                writer.writerow([
                    p.get('id', ''),
                    p.get('lat', ''),
                    p.get('lon', ''),
                    p.get('name') or p.get('location', ''),
                    p.get('risk_level', ''),
                    p.get('formation_chance') or p.get('chance', ''),
                    p.get('cape', ''),
                    p.get('helicity', ''),
                    p.get('shear', ''),
                    p.get('nws_alert', False),
                    p.get('is_ml_prediction', False),
                    p.get('confidence_rating', ''),
                    p.get('cape_source', ''),
                    p.get('significant_tornado', ''),
                    p.get('supercell_composite', ''),
                    p.get('srh_01_km_m2_s2', ''),
                    p.get('shear_06_km_knots', ''),
                    p.get('reason', ''),
                    p.get('valid_until_utc', ''),
                ])
            out = buf.getvalue()
            return Response(out, mimetype='text/csv', headers={'Content-Disposition': 'attachment; filename=calm_predictions.csv'})
        # GeoJSON
        features = []
        for p in predictions:
            lat, lon = p.get('lat'), p.get('lon')
            if lat is None or lon is None:
                continue
            features.append({
                'type': 'Feature',
                'geometry': {'type': 'Point', 'coordinates': [float(lon), float(lat)]},
                'properties': {
                    'id': p.get('id'),
                    'location': p.get('name') or p.get('location'),
                    'risk_level': p.get('risk_level'),
                    'formation_chance': p.get('formation_chance') or p.get('chance'),
                    'cape': p.get('cape'),
                    'helicity': p.get('helicity'),
                    'nws_alert': p.get('nws_alert'),
                    'is_ml_prediction': p.get('is_ml_prediction'),
                    'confidence_rating': p.get('confidence_rating'),
                    'cape_source': p.get('cape_source'),
                    'significant_tornado': p.get('significant_tornado'),
                    'supercell_composite': p.get('supercell_composite'),
                    'srh_01_km_m2_s2': p.get('srh_01_km_m2_s2'),
                    'shear_06_km_knots': p.get('shear_06_km_knots'),
                    'reason': p.get('reason'),
                    'valid_until_utc': p.get('valid_until_utc'),
                },
            })
        geojson = {'type': 'FeatureCollection', 'features': features}
        return Response(
            json.dumps(geojson, indent=2),
            mimetype='application/geo+json',
            headers={'Content-Disposition': 'attachment; filename=calm_predictions.geojson'},
        )
    except Exception as e:
        logger.warning(f"Export predictions failed: {e}")
        return jsonify({'error': str(e)}), 500


@app.route('/api/weather/reports', methods=['GET'])
def get_weather_reports():
    """Return NWS/SPC storm reports info and link for chasers."""
    try:
        # SPC storm reports page (today's tornado/hail/wind reports)
        spc_today_url = 'https://www.spc.noaa.gov/climo/reports/today.html'
        spc_rss_url = 'https://www.spc.noaa.gov/products/spcrss.xml'
        nws_alerts_url = 'https://api.weather.gov/alerts/active'
        return jsonify({
            'status': 'success',
            'links': {
                'spc_today_reports': spc_today_url,
                'spc_rss': spc_rss_url,
                'nws_alerts_api': nws_alerts_url,
            },
            'message': 'Use links to view SPC storm reports and NWS active alerts.',
        })
    except Exception as e:
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/tornado/stream')
def prediction_stream():
    """Server-Sent Events endpoint — pushes new HIGH/EXTREME predictions to subscribed clients."""
    def event_generator():
        q = queue.Queue(maxsize=50)
        with _sse_lock:
            _sse_clients.append(q)
        try:
            # Send a heartbeat immediately so the client knows it is connected
            yield "event: connected\ndata: {}\n\n"
            while True:
                try:
                    msg = q.get(timeout=30)
                    yield msg
                except queue.Empty:
                    yield ": heartbeat\n\n"  # Keep-alive comment
        finally:
            with _sse_lock:
                if q in _sse_clients:
                    _sse_clients.remove(q)

    return Response(
        event_generator(),
        mimetype='text/event-stream',
        headers={
            'Cache-Control': 'no-cache',
            'X-Accel-Buffering': 'no',  # Disable nginx buffering
        },
    )


@app.route('/api/tornado/validation-feedback', methods=['POST'])
def post_validation_feedback():
    """Accept user/chaser report: tornado or no tornado at a location and time."""
    try:
        data = request.get_json() or {}
        lat = data.get('lat')
        lon = data.get('lon')
        outcome = (data.get('outcome') or '').strip().lower()
        notes = (data.get('notes') or '').strip()[:500]
        reported_at = data.get('reported_at') or datetime.now(timezone.utc).isoformat()
        if lat is None or lon is None:
            return jsonify({'error': 'lat and lon required'}), 400
        if outcome not in ('tornado', 'no_tornado', 'unknown'):
            return jsonify({'error': 'outcome must be tornado, no_tornado, or unknown'}), 400
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute('''
            INSERT INTO user_validation_feedback (lat, lon, reported_at, outcome, notes)
            VALUES (?, ?, ?, ?, ?)
        ''', (float(lat), float(lon), reported_at, outcome, notes))
        conn.commit()
        fid = cursor.lastrowid
        conn.close()
        return jsonify({'status': 'success', 'id': fid, 'message': 'Thank you for your report.'})
    except Exception as e:
        logger.warning(f"Validation feedback failed: {e}")
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/tornado/validations/export', methods=['GET'])
def export_validations():
    """Export validation results as CSV for researchers."""
    try:
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute('''
            SELECT p.id, p.lat, p.lon, p.location, p.risk_level, p.formation_chance, p.prediction_time,
                   vr.validated_at, vr.was_correct, vr.distance_error_km, vr.notes
            FROM validation_results vr
            JOIN predictions p ON vr.prediction_id = p.id
            ORDER BY vr.validated_at DESC
            LIMIT 10000
        ''')
        rows = cursor.fetchall()
        conn.close()
        import csv
        buf = io.StringIO()
        w = csv.writer(buf)
        w.writerow(['prediction_id', 'lat', 'lon', 'location', 'risk_level', 'formation_chance', 'prediction_time', 'validated_at', 'was_correct', 'distance_error_km', 'notes'])
        for r in rows:
            w.writerow(list(r))
        return Response(buf.getvalue(), mimetype='text/csv', headers={'Content-Disposition': 'attachment; filename=calm_validations.csv'})
    except Exception as e:
        logger.warning(f"Export validations failed: {e}")
        return jsonify({'error': str(e)}), 500


def is_point_in_severe_weather_area(point, geometry):
    """Check if a point is within a severe weather area polygon."""
    return point_in_polygon(point, geometry)

def get_location_name(lat, lon):
    """Get the name of a location from coordinates using reverse geocoding.
    
    Args:
        lat: Latitude
        lon: Longitude
        
    Returns:
        String with location name or None if geocoding fails
    """
    try:
        # Add delay to respect rate limiting
        time.sleep(0.5)
        
        headers = {
            'User-Agent': USER_AGENT,
            'Accept': 'application/json',
            'Referer': 'https://github.com/username/TornadoPredictions'
        }
        
        # Use OpenStreetMap Nominatim API for reverse geocoding
        url = f"https://nominatim.openstreetmap.org/reverse?lat={lat}&lon={lon}&format=json&zoom=10"
        response = requests.get(url, headers=headers, timeout=3)
        response.raise_for_status()
        
        data = response.json()
        
        # Extract the most useful location information
        address = data.get('address', {})
        
        # Try to build a meaningful location name
        location_components = []
        
        # Add city/town/village if available
        for key in ['city', 'town', 'village', 'hamlet']:
            if key in address and address[key]:
                location_components.append(address[key])
                break
                
        # Add county if available
        if 'county' in address and address['county']:
            location_components.append(address['county'])
            
        # Add state if available
        if 'state' in address and address['state']:
            location_components.append(address['state'])
            
        # If we have components, join them
        if location_components:
            # If we have city and county, format as "City, County, State"
            if len(location_components) >= 2:
                return ", ".join(location_components)
            # If we only have one component, add the state code
            elif 'state_code' in address and address['state_code']:
                return f"{location_components[0]}, {address['state_code']}"
            else:
                return location_components[0]
                
        # Fallback to display name
        if 'display_name' in data and data['display_name']:
            # Try to extract just the important parts of the display name
            parts = data['display_name'].split(',')
            if len(parts) >= 3:
                return ", ".join(parts[:3]).strip()
            elif len(parts) >= 2:
                return ", ".join(parts[:2]).strip()
            else:
                return data['display_name']
                
        return None
    except requests.exceptions.Timeout:
        logger.warning(f"Timeout reverse geocoding {lat}, {lon}")
        return None
    except requests.exceptions.RequestException as e:
        logger.warning(f"Error reverse geocoding {lat}, {lon}: {e}")
        return None
    except Exception as e:
        logger.warning(f"Error getting location name for {lat}, {lon}: {e}")
        return None

@app.route('/api/predictions/summary', methods=['GET'])
def get_predictions_summary():
    """Return total and spatially-deduplicated ML prediction counts."""
    try:
        initialize_db()
        conn = sqlite3.connect(DB_PATH)
        rows = conn.execute(
            'SELECT lat, lon FROM predictions WHERE is_ml_prediction = 1'
        ).fetchall()
        conn.close()

        total = len(rows)
        # Deduplicate by 0.25-degree grid (~17 mi) — count unique storm locations
        seen = set()
        for lat, lon in rows:
            if lat is None or lon is None:
                continue
            seen.add((round(lat / 0.25) * 0.25, round(lon / 0.25) * 0.25))
        dedup_count = len(seen)

        return jsonify({'total': total, 'dedup_count': dedup_count})
    except Exception as e:
        logger.error('predictions/summary error: %s', e)
        return jsonify({'total': None, 'dedup_count': None}), 500


@app.route('/api/predictions/timeline', methods=['GET'])
def get_prediction_timeline():
    """Return probability time-series for ML predictions near a lat/lon.

    Query params:
      lat, lon  — centre of the search window (required)
      hours     — look-back window in hours, 1-72 (default 24)
    """
    try:
        lat  = request.args.get('lat',  type=float)
        lon  = request.args.get('lon',  type=float)
        hours = min(72, max(1, int(request.args.get('hours', 24))))
        if lat is None or lon is None:
            return jsonify({'status': 'error', 'message': 'lat and lon are required'}), 400

        since_iso = (datetime.now(timezone.utc) - timedelta(hours=hours)).isoformat()
        GRID = 0.4   # ~28 mi — same grid used throughout the app

        initialize_db()
        conn   = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute(
            '''SELECT timestamp, probability, risk_level
               FROM predictions
               WHERE is_ml_prediction = 1
                 AND timestamp > ?
                 AND ABS(lat  - ?) <= ?
                 AND ABS(lon  - ?) <= ?
               ORDER BY timestamp ASC''',
            (since_iso, lat, GRID, lon, GRID),
        )
        rows = cursor.fetchall()
        conn.close()

        points = [
            {'timestamp': r[0], 'probability': r[1], 'risk_level': r[2]}
            for r in rows
            if r[1] is not None
        ]
        return jsonify({'status': 'success', 'points': points})
    except Exception as e:
        logger.error('get_prediction_timeline: %s', e, exc_info=True)
        return jsonify({'status': 'error', 'message': 'Internal server error'}), 500


@app.route('/api/tornado/stats', methods=['GET'])
def get_prediction_stats():
    """Get statistics on model prediction accuracy."""
    try:
        # Create the database and tables if they don't exist
        initialize_db()
        
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        
        # Get unique ML predictions count only
        cursor.execute("SELECT COUNT(DISTINCT id) FROM predictions WHERE is_ml_prediction = TRUE")
        ml_predictions = cursor.fetchone()[0]
        
        # Get validated predictions count (ML predictions only)
        cursor.execute("SELECT COUNT(DISTINCT id) FROM predictions WHERE validated = TRUE AND is_ml_prediction = TRUE")
        validated_count = cursor.fetchone()[0]
        
        # Get correct predictions count (ML predictions only)
        cursor.execute("""
        SELECT COUNT(DISTINCT p.id) FROM validation_results vr
        JOIN predictions p ON vr.prediction_id = p.id
        WHERE vr.was_correct = TRUE AND p.is_ml_prediction = TRUE
        """)
        correct_count = cursor.fetchone()[0]
        
        # Get last 7 days stats (ML predictions only)
        seven_days_ago = (datetime.now(timezone.utc) - timedelta(days=7)).strftime("%Y-%m-%d")
        
        cursor.execute("""
        SELECT COUNT(DISTINCT p.id) FROM predictions p
        INNER JOIN validation_results vr ON vr.prediction_id = p.id
        WHERE date(p.prediction_time) >= ? AND p.is_ml_prediction = TRUE
        """, (seven_days_ago,))
        recent_validated = cursor.fetchone()[0]
        
        cursor.execute("""
        SELECT COUNT(DISTINCT p.id) FROM validation_results vr
        JOIN predictions p ON vr.prediction_id = p.id
        WHERE date(p.prediction_time) >= ?
        AND vr.was_correct = TRUE AND p.is_ml_prediction = TRUE
        """, (seven_days_ago,))
        recent_correct = cursor.fetchone()[0]
        
        cursor.execute("""
        SELECT COUNT(DISTINCT id) FROM predictions
        WHERE date(prediction_time) >= ? AND is_ml_prediction = TRUE
        """, (seven_days_ago,))
        recent_predictions = cursor.fetchone()[0]
        
        # Accuracy: use validated count as denominator (not all predictions)
        all_time_accuracy = (correct_count / validated_count * 100) if validated_count > 0 else 0
        recent_accuracy = (recent_correct / recent_validated * 100) if recent_validated > 0 else 0
        
        # Get accuracy by risk level (ML predictions only)
        risk_levels = ['low', 'moderate', 'high', 'extreme']
        risk_accuracy = {}
        
        for risk in risk_levels:
            cursor.execute("""
            SELECT COUNT(DISTINCT id) FROM predictions
            WHERE risk_level = ? AND validated = TRUE AND is_ml_prediction = TRUE
            """, (risk,))
            risk_total = cursor.fetchone()[0]
            
            cursor.execute("""
            SELECT COUNT(*) FROM validation_results vr
            JOIN predictions p ON vr.prediction_id = p.id
            WHERE p.risk_level = ? AND vr.was_correct = TRUE
            """, (risk,))
            risk_correct = cursor.fetchone()[0]
            
            risk_accuracy[risk] = {
                'total': risk_total,
                'correct': risk_correct,
                'accuracy': (risk_correct / risk_total * 100) if risk_total > 0 else 0
            }
        
        # Get last 10 validations
        cursor.execute("""
        SELECT 
            p.id, p.location, p.risk_level, p.formation_chance, 
            vr.was_correct, vr.distance_error_km, vr.notes, p.prediction_time
        FROM validation_results vr
        JOIN predictions p ON vr.prediction_id = p.id
        ORDER BY vr.validated_at DESC
        LIMIT 10
        """)
        
        recent_validations = []
        for row in cursor.fetchall():
            recent_validations.append({
                'id': row[0],
                'location': row[1],
                'risk_level': row[2],
                'formation_chance': row[3],
                'was_correct': bool(row[4]),
                'distance_error_km': row[5],
                'notes': row[6],
                'prediction_time': row[7]
            })
        
        return jsonify({
            'status': 'success',
            'statistics': {
                'ml_predictions': ml_predictions,
                'validated_count': validated_count,
                'correct_count': correct_count,
                'all_time_accuracy': all_time_accuracy,
                'recent_predictions': recent_predictions,
                'recent_validated': recent_validated,
                'recent_correct': recent_correct,
                'recent_accuracy': recent_accuracy,
                'risk_accuracy': risk_accuracy,
                'recent_validations': recent_validations
            }
        })
    except sqlite3.OperationalError as e:
        logger.error(f"Database error in prediction stats: {e}")
        # Return empty stats
        return jsonify({
            'status': 'success',
            'statistics': {
                'ml_predictions': 0,
                'validated_count': 0,
                'correct_count': 0,
                'all_time_accuracy': 0,
                'recent_predictions': 0,
                'recent_validated': 0,
                'recent_correct': 0,
                'recent_accuracy': 0,
                'risk_accuracy': {
                    'low': {'total': 0, 'correct': 0, 'accuracy': 0},
                    'moderate': {'total': 0, 'correct': 0, 'accuracy': 0},
                    'high': {'total': 0, 'correct': 0, 'accuracy': 0},
                    'extreme': {'total': 0, 'correct': 0, 'accuracy': 0}
                },
                'recent_validations': []
            }
        })
    except Exception as e:
        logger.error(f"Error getting prediction stats: {e}")
        return jsonify({
            'status': 'error',
            'message': str(e)
        }), 500
    finally:
        if 'conn' in locals() and conn:
            conn.close()
            
@app.route('/api/model/accuracy', methods=['GET'])
def get_model_accuracy():
    """Return POD, FAR, CSI by risk tier plus calibration data and false-negative counts."""
    conn = None
    try:
        initialize_db()
        days = int(request.args.get('days', 30))
        since_dt = datetime.now(timezone.utc) - timedelta(days=days)
        since_iso = since_dt.isoformat()
        since_date = since_dt.strftime("%Y-%m-%d")

        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()

        # Deduplicate validation results into storm events before computing metrics.
        # The same storm location is scanned every 5 min, producing many rows for
        # one real event. Group by ~0.4° grid cell (~28 mi) + date and keep the
        # best outcome (hit > false_alarm > no_event) to get one row per event.
        cursor.execute('''
        SELECT p.risk_level, vr.outcome, p.lat, p.lon, date(p.prediction_time)
        FROM validation_results vr
        JOIN predictions p ON vr.prediction_id = p.id
        WHERE p.is_ml_prediction = TRUE AND vr.validated_at > ?
        ''', (since_iso,))
        raw_rows = cursor.fetchall()

        OUTCOME_PRIORITY = {'hit': 0, 'false_alarm': 1, 'no_event': 2}
        event_best = {}  # (grid_lat, grid_lon, day) -> (risk_level, outcome)
        for risk_level, outcome, lat, lon, day in raw_rows:
            if lat is None or lon is None:
                continue
            key = (round(lat / 0.4) * 0.4, round(lon / 0.4) * 0.4, day)
            cur_priority = OUTCOME_PRIORITY.get(event_best.get(key, (None, 'no_event'))[1], 9)
            new_priority = OUTCOME_PRIORITY.get(outcome, 9)
            if key not in event_best or new_priority < cur_priority:
                event_best[key] = (risk_level, outcome)

        # Event-area false alarms: cluster 0.4° false-alarm cells into ~2° event areas
        # (~140 mi, roughly a tornado watch box) so one broad-area bust counts as
        # one event rather than dozens of grid cells.
        event_area_fa = set()
        for (glat, glon, day), (risk_level, outcome) in event_best.items():
            if outcome == 'false_alarm':
                event_area_fa.add((round(glat / 2) * 2, round(glon / 2) * 2, day))
        total_event_false_alarms = len(event_area_fa)

        by_risk_raw = {}
        for (_, _, _), (risk_level, outcome) in event_best.items():
            if risk_level not in by_risk_raw:
                by_risk_raw[risk_level] = {}
            by_risk_raw[risk_level][outcome or 'no_event'] = by_risk_raw[risk_level].get(outcome or 'no_event', 0) + 1

        # False negatives (SPC events with no matching prediction). Events that
        # happened while CALM was down are excluded — it never saw them.
        cursor.execute(
            "SELECT COUNT(*) FROM labeled_events WHERE source='spc_fn' AND event_date >= ? "
            "AND COALESCE(maintenance_note,'') = ''",
            (since_date,),
        )
        fn_total = cursor.fetchone()[0] or 0

        # Build per-tier metrics (moderate / high / extreme)
        risk_metrics = {}
        total_hits, total_fp = 0, 0
        for risk in ('moderate', 'high', 'extreme'):
            d = by_risk_raw.get(risk, {})
            tp = d.get('hit', 0)
            fp = d.get('false_alarm', 0)
            fn_tier = fn_total // 3  # approximation — FNs can't be attributed to a tier
            total_hits += tp
            total_fp += fp
            pod  = round(tp / (tp + fn_tier), 3) if (tp + fn_tier) > 0 else None
            far  = round(fp / (tp + fp),       3) if (tp + fp)       > 0 else None
            csi  = round(tp / (tp + fp + fn_tier), 3) if (tp + fp + fn_tier) > 0 else None
            bias = round((tp + fp) / (tp + fn_tier), 3) if (tp + fn_tier) > 0 else None
            risk_metrics[risk] = {
                'hits': tp, 'false_alarms': fp, 'predicted': tp + fp,
                'pod': pod, 'far': far, 'csi': csi, 'bias': bias,
            }

        overall_pod = round(total_hits / (total_hits + fn_total), 3) if (total_hits + fn_total) > 0 else None
        overall_far = round(total_fp / (total_hits + total_fp),   3) if (total_hits + total_fp) > 0 else None
        overall_csi = round(total_hits / (total_hits + total_fp + fn_total), 3) if (total_hits + total_fp + fn_total) > 0 else None

        # Calibration: predicted probability bin vs actual hit rate
        cursor.execute('''
        SELECT p.probability, vr.outcome
        FROM validation_results vr
        JOIN predictions p ON vr.prediction_id = p.id
        WHERE p.is_ml_prediction = TRUE AND vr.validated_at > ? AND p.probability IS NOT NULL
        ''', (since_iso,))
        cal_rows = cursor.fetchall()
        calibration = []
        for lo, hi in [(0.5, 0.6), (0.6, 0.7), (0.7, 0.8), (0.8, 0.9), (0.9, 1.01)]:
            in_bin = [r for r in cal_rows if lo <= (r[0] or 0) < hi]
            hits_b = sum(1 for r in in_bin if r[1] == 'hit')
            calibration.append({
                'prob_range':      f"{int(lo*100)}-{int(min(hi,1)*100)}%",
                'predicted_count': len(in_bin),
                'actual_rate':     round(hits_b / len(in_bin), 3) if in_bin else None,
            })

        # AU-PRC (Area Under Precision-Recall Curve) — Nadocast-style metric
        # More meaningful than AU-ROC for rare events like tornadoes.
        auprc = None
        if cal_rows:
            sorted_pl = sorted(cal_rows, key=lambda x: x[0] or 0, reverse=True)
            total_pos = sum(1 for _, y in sorted_pl if y == 'hit')
            if total_pos > 0:
                precisions_pr = [1.0]
                recalls_pr = [0.0]
                tp_pr = fp_pr = 0
                for prob_v, label_v in sorted_pl:
                    if label_v == 'hit':
                        tp_pr += 1
                    else:
                        fp_pr += 1
                    precisions_pr.append(tp_pr / (tp_pr + fp_pr))
                    recalls_pr.append(tp_pr / total_pos)
                auprc_val = 0.0
                for i in range(1, len(recalls_pr)):
                    auprc_val += (recalls_pr[i] - recalls_pr[i-1]) * (precisions_pr[i] + precisions_pr[i-1]) / 2
                auprc = round(auprc_val, 4)

        # Lead-time breakdown: for confirmed hits, bucket by advance warning time
        cursor.execute('''
            SELECT vr.time_error_minutes
            FROM validation_results vr
            JOIN predictions p ON vr.prediction_id = p.id
            WHERE p.is_ml_prediction = TRUE AND vr.outcome = 'hit'
              AND vr.validated_at > ? AND vr.time_error_minutes IS NOT NULL
        ''', (since_iso,))
        lt_rows = [r[0] for r in cursor.fetchall()]
        lt_buckets = {'negative': 0, '0_30': 0, '30_60': 0, '60_120': 0, '120_plus': 0}
        for m in lt_rows:
            if m < 0:
                lt_buckets['negative'] += 1
            elif m < 30:
                lt_buckets['0_30'] += 1
            elif m < 60:
                lt_buckets['30_60'] += 1
            elif m < 120:
                lt_buckets['60_120'] += 1
            else:
                lt_buckets['120_plus'] += 1
        lt_total = len(lt_rows)
        # Operationally meaningful advance warning = 0–60 min only.
        # 60–240 min matches reflect environmental risk identification, not
        # storm-specific advance detection, and are excluded from this headline figure.
        advance_warning_pct = round(
            (lt_buckets['0_30'] + lt_buckets['30_60']) / lt_total * 100, 1
        ) if lt_total else None
        # Capped avg/median (≤60 min only) for display; raw values retained in buckets.
        lt_capped = [m for m in lt_rows if 0 <= m <= 60]
        avg_lead_capped = round(sum(lt_capped) / len(lt_capped), 1) if lt_capped else None
        median_lead_capped = round(sorted(lt_capped)[len(lt_capped) // 2], 1) if lt_capped else None

        # Recent 20 validated events (one row per prediction)
        cursor.execute('''
        SELECT p.location, p.risk_level, p.formation_chance, p.prediction_time,
               vr.outcome, vr.distance_error_km, vr.ef_rating, vr.notes
        FROM (
            SELECT prediction_id, MAX(validated_at) AS validated_at,
                   outcome, distance_error_km, ef_rating, notes
            FROM validation_results
            GROUP BY prediction_id
        ) vr
        JOIN predictions p ON vr.prediction_id = p.id
        WHERE p.is_ml_prediction = TRUE
        ORDER BY vr.validated_at DESC LIMIT 20
        ''')
        recent = [
            {
                'location': r[0], 'risk_level': r[1], 'formation_chance': r[2],
                'prediction_time': r[3], 'outcome': r[4],
                'distance_km': r[5], 'ef_rating': r[6], 'notes': r[7],
            }
            for r in cursor.fetchall()
        ]

        cursor.execute("SELECT COUNT(*) FROM spc_reports WHERE report_date >= ?", (since_date,))
        spc_total = cursor.fetchone()[0]

        return jsonify({
            'status': 'success',
            'period_days': days,
            'overall': {
                'pod': overall_pod, 'far': overall_far, 'csi': overall_csi,
                'auprc': auprc,
                'total_hits': total_hits, 'total_false_alarms': total_fp,
                'event_false_alarms': total_event_false_alarms,
                'false_negatives': fn_total,
            },
            'by_risk': risk_metrics,
            'spc_events': {'total': spc_total, 'detected': total_hits, 'missed': fn_total},
            'calibration': calibration,
            'lead_time': {
                'buckets': lt_buckets,
                'total_hits': lt_total,
                'advance_warning_pct': advance_warning_pct,
                'avg_minutes': avg_lead_capped,
                'median_minutes': median_lead_capped,
            },
            'recent_validations': recent,
        })
    except Exception as e:
        logger.error("get_model_accuracy: %s", e, exc_info=True)
        return jsonify({'status': 'error', 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/spc/reports', methods=['GET'])
def api_spc_reports():
    """Return SPC tornado reports with CALM prediction coverage info."""
    conn = None
    try:
        initialize_db()
        days  = int(request.args.get('days', 30))
        since_dt   = datetime.now(timezone.utc) - timedelta(days=days)
        since_date = since_dt.strftime('%Y-%m-%d')

        conn   = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()

        cursor.execute('''
            SELECT id, report_date, report_time, lat, lon, state, county,
                   ef_rating, path_length_mi, path_width_yd, fatalities, injuries, comments,
                   maintenance_note
            FROM spc_reports
            WHERE report_date >= ?
            ORDER BY report_date DESC, report_time DESC
        ''', (since_date,))
        spc_rows = cursor.fetchall()

        reports = []
        for row in spc_rows:
            (rpt_id, report_date, report_time, lat, lon, state, county,
             ef_rating, path_length_mi, path_width_yd, fatalities, injuries, comments,
             maintenance_note) = row

            # Find nearest ML prediction within 250 km on the report date ±1 day
            try:
                dt_obj    = datetime.strptime(report_date, '%Y-%m-%d')
                prev_date = (dt_obj - timedelta(days=1)).strftime('%Y-%m-%d')
                next_date = (dt_obj + timedelta(days=1)).strftime('%Y-%m-%d')
            except Exception:
                prev_date = next_date = report_date

            # Bounding box ±2.5° (~250 km) to limit Python-side candidates
            cursor.execute('''
                SELECT id, location, risk_level, probability, lat, lon, cluster_members
                FROM predictions
                WHERE date(prediction_time) BETWEEN ? AND ?
                  AND is_ml_prediction = TRUE
                  AND lat  BETWEEN ? AND ?
                  AND lon  BETWEEN ? AND ?
            ''', (prev_date, next_date,
                  lat - 2.5, lat + 2.5,
                  lon - 2.5, lon + 2.5))
            candidates = cursor.fetchall()

            import json as _json

            def _min_dist_spc(rep_lat, rep_lon, cand_row):
                members_json = cand_row[6] if len(cand_row) > 6 else None
                if members_json:
                    try:
                        members = _json.loads(members_json)
                        return min(_haversine_km(rep_lat, rep_lon, m[0], m[1]) for m in members)
                    except Exception:
                        pass
                return _haversine_km(rep_lat, rep_lon, cand_row[4], cand_row[5])

            best      = None
            best_dist = float('inf')
            for cand in candidates:
                d = _min_dist_spc(lat, lon, cand)
                if d < best_dist:
                    best_dist = d
                    best      = cand

            # CALM was down when this storm happened — it is not a miss.
            if maintenance_note:
                status = 'maintenance'
            elif best_dist <= 48.0:
                status = 'caught'
            elif best_dist <= 121.0:
                status = 'near_miss'
            else:
                status = 'missed'

            nearest_pred = None
            if best and best_dist <= 121.0 and status != 'maintenance':
                nearest_pred = {
                    'location':   best[1],
                    'risk_level': best[2],
                    'probability': best[3],
                    'distance_km': round(best_dist, 1),
                }

            # Enrich from comments for stored records that still have UNK/0 values
            enriched = _parse_spc_comment(
                comments or '',
                existing_ef=ef_rating or '',
                existing_fat=int(fatalities or 0),
                existing_inj=int(injuries or 0),
                existing_path=float(path_length_mi or 0),
                existing_width=float(path_width_yd or 0),
            )
            ef_display = enriched['ef_rating'] if enriched['ef_rating'] else 'UNK'

            # Format HHMM time string as HH:MM
            try:
                hhmm = str(report_time).zfill(4)
                time_fmt = f"{hhmm[:2]}:{hhmm[2:]}"
            except Exception:
                time_fmt = str(report_time) if report_time else ''

            reports.append({
                'id':              rpt_id,
                'date':            report_date,
                'time':            time_fmt,
                'lat':             lat,
                'lon':             lon,
                'state':           state or '',
                'county':          county or '',
                'ef_rating':       ef_display,
                'path_length_mi':  round(enriched['path_length'], 2),
                'path_width_yd':   int(enriched['path_width']),
                'fatalities':      enriched['fatalities'],
                'injuries':        enriched['injuries'],
                'comments':        comments or '',
                'status':          status,
                'nearest_prediction': nearest_pred,
            })

        # Group individual SPC storm reports into tornado events.
        # A long-track tornado often generates 5-15 separate rows (each witness
        # call / law-enforcement relay is logged individually by SPC). We merge
        # reports into a single event card when they share the same date AND are
        # within 60 minutes and 80 km of another member in the group.
        EVENT_TIME_WINDOW_MIN = 60
        EVENT_SPATIAL_KM      = 80.0

        def _report_dt(r):
            try:
                hhmm = str(r['time']).replace(':', '').zfill(4)
                return datetime.strptime(f"{r['date']} {hhmm}", '%Y-%m-%d %H%M')
            except Exception:
                return None

        # Sort chronologically so we can use a simple forward-scan grouper
        reports.sort(key=lambda r: (r['date'], r['time']))

        groups: list[list[dict]] = []
        for rpt in reports:
            rpt_dt = _report_dt(rpt)
            merged_into = None
            for grp in groups:
                # Only look at groups from the same date
                if grp[0]['date'] != rpt['date']:
                    continue
                # Check time proximity against the last member in the group
                last_dt = _report_dt(grp[-1])
                if rpt_dt and last_dt:
                    if abs((rpt_dt - last_dt).total_seconds()) > EVENT_TIME_WINDOW_MIN * 60:
                        continue
                # Check spatial proximity against any member in the group
                close_enough = any(
                    _haversine_km(rpt['lat'], rpt['lon'], m['lat'], m['lon']) <= EVENT_SPATIAL_KM
                    for m in grp
                )
                if close_enough:
                    grp.append(rpt)
                    merged_into = grp
                    break
            if merged_into is None:
                groups.append([rpt])

        # Collapse each group into a single representative report.
        # 'maintenance' ranks below 'missed' so a group straddling the edge of a
        # window keeps the verdict of the members CALM was actually awake for;
        # a group entirely inside one collapses to 'maintenance'.
        STATUS_RANK = {'caught': 2, 'near_miss': 1, 'missed': 0, 'maintenance': -1}
        collapsed = []
        for grp in groups:
            rep = dict(grp[0])  # earliest member is the representative
            if len(grp) > 1:
                # Best CALM status across all members
                best_status = max(grp, key=lambda r: STATUS_RANK.get(r['status'], 0))['status']
                rep['status'] = best_status
                # Best (closest) nearest_prediction across members
                best_pred = min(
                    (m['nearest_prediction'] for m in grp if m.get('nearest_prediction')),
                    key=lambda p: p.get('distance_km', 9999),
                    default=None,
                )
                rep['nearest_prediction'] = best_pred
                # Aggregate fatalities/injuries; max path length; max EF
                rep['fatalities']     = sum(m.get('fatalities') or 0 for m in grp)
                rep['injuries']       = sum(m.get('injuries') or 0 for m in grp)
                rep['path_length_mi'] = max((m.get('path_length_mi') or 0) for m in grp)
                # Highest EF rating in group
                ef_vals = [m.get('ef_rating', '') for m in grp if m.get('ef_rating', '') not in ('', 'UNK')]
                if ef_vals:
                    rep['ef_rating'] = max(ef_vals)  # e.g. 'EF2' > 'EF1' lexicographically
                rep['report_count']  = len(grp)
                rep['time_end']      = grp[-1]['time']
            else:
                rep['report_count'] = 1
            collapsed.append(rep)

        # Re-sort collapsed list by date desc, time desc
        collapsed.sort(key=lambda r: (r['date'], r['time']), reverse=True)

        caught   = sum(1 for r in collapsed if r['status'] == 'caught')
        near_miss = sum(1 for r in collapsed if r['status'] == 'near_miss')
        missed   = sum(1 for r in collapsed if r['status'] == 'missed')
        maintenance_n = sum(1 for r in collapsed if r['status'] == 'maintenance')

        return jsonify({
            'status':      'success',
            'period_days': days,
            # `total` is the scoreable denominator — events CALM was running for.
            # Maintenance-window events are still returned in `reports`, labelled.
            'total':       len(collapsed) - maintenance_n,
            'caught':      caught,
            'near_miss':   near_miss,
            'missed':      missed,
            'maintenance': maintenance_n,
            'reports':     collapsed,
        })
    except Exception as e:
        logger.error("api_spc_reports: %s", e, exc_info=True)
        return jsonify({'status': 'error', 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


def _check_admin_auth():
    """Return a 401/403 Response if the request lacks a valid admin token, else None.

    Set ADMIN_TOKEN in the environment to enable protection. If the env var is
    not configured the endpoints are blocked entirely so they cannot be reached
    by accident on an unprotected deployment.
    """
    required_token = os.getenv('ADMIN_TOKEN')
    if not required_token:
        logger.warning("ADMIN_TOKEN is not set — admin endpoints are disabled")
        return jsonify({'status': 'error', 'message': 'Admin access is not configured'}), 503
    provided_token = (
        request.headers.get('X-Admin-Token')
        or (request.get_json(silent=True) or {}).get('admin_token')
    )
    if not provided_token or provided_token != required_token:
        return jsonify({'status': 'error', 'message': 'Unauthorized'}), 403
    return None


@app.route('/api/admin/backfill-spc', methods=['POST'])
def admin_backfill_spc():
    """Re-parse EF/fatalities/injuries/path/width from stored spc_reports.comments
    and update any row that still has UNK/0 values."""
    auth_error = _check_admin_auth()
    if auth_error:
        return auth_error
    conn = None
    try:
        conn = get_db()
        cursor = conn.cursor()
        cursor.execute(
            "SELECT id, comments, ef_rating, fatalities, injuries, path_length_mi, path_width_yd FROM spc_reports"
        )
        rows = cursor.fetchall()
        updated = 0
        for row in rows:
            rpt_id, comments, ef_rating, fatalities, injuries, path_mi, width_yd = row
            enriched = _parse_spc_comment(
                comments or '',
                existing_ef=ef_rating or '',
                existing_fat=int(fatalities or 0),
                existing_inj=int(injuries or 0),
                existing_path=float(path_mi or 0),
                existing_width=float(width_yd or 0),
            )
            # Only write back if something changed
            if (enriched['ef_rating'] != (ef_rating or '') or
                enriched['fatalities'] != int(fatalities or 0) or
                enriched['injuries']   != int(injuries or 0) or
                enriched['path_length'] > float(path_mi or 0) or
                enriched['path_width']  > float(width_yd or 0)):
                cursor.execute(
                    """UPDATE spc_reports SET ef_rating=?, fatalities=?, injuries=?,
                       path_length_mi=?, path_width_yd=? WHERE id=?""",
                    (enriched['ef_rating'], enriched['fatalities'], enriched['injuries'],
                     enriched['path_length'], enriched['path_width'], rpt_id),
                )
                updated += 1
        conn.commit()
        return jsonify({'status': 'success', 'rows_updated': updated, 'total': len(rows)})
    except Exception as e:
        logger.error("admin_backfill_spc: %s", e, exc_info=True)
        return jsonify({'status': 'error', 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/admin/fetch-historical', methods=['POST'])
def admin_fetch_historical():
    """Download and store the last 5 years of SPC tornado data into historical_tornadoes."""
    auth_error = _check_admin_auth()
    if auth_error:
        return auth_error
    try:
        body  = request.get_json(silent=True) or {}
        years = body.get('years')  # optional list of ints; defaults to last 5 years
        if years:
            years = [int(y) for y in years]
        result = fetch_historical_spc_tornadoes(years)
        status_code = 200 if result.get('status') == 'success' else 500
        return jsonify(result), status_code
    except Exception as e:
        logger.error("admin_fetch_historical: %s", e, exc_info=True)
        return jsonify({'status': 'error', 'message': str(e)}), 500


@app.route('/api/admin/historical-status', methods=['GET'])
def admin_historical_status():
    """Return row counts per year in historical_tornadoes so the UI can show load status."""
    auth_error = _check_admin_auth()
    if auth_error:
        return auth_error
    conn = None
    try:
        initialize_db()
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        cursor.execute("""
            SELECT year, COUNT(*) AS cnt,
                   SUM(fatalities) AS fat, SUM(injuries) AS inj
            FROM historical_tornadoes
            GROUP BY year
            ORDER BY year DESC
        """)
        rows = cursor.fetchall()
        by_year = [{'year': r[0], 'count': r[1], 'fatalities': r[2] or 0, 'injuries': r[3] or 0}
                   for r in rows]
        total = sum(r['count'] for r in by_year)
        return jsonify({'total': total, 'by_year': by_year})
    except Exception as e:
        logger.error("admin_historical_status: %s", e, exc_info=True)
        return jsonify({'status': 'error', 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/admin/backfill-lead-times', methods=['POST'])
def admin_backfill_lead_times():
    """Retroactively match every unlocked NWS tornado warning to the nearest CALM
    ML prediction that fired within 48 km *before* the warning was issued.

    This populates matched_prediction_id and locked_lead_minutes for historical
    warnings so the stats table reflects the true lead time CALM achieved —
    even if predictions were later deleted or regenerated.

    Query params:
        radius_km    – spatial match radius (default 48)
        max_lead_min – reject matches older than this many minutes (default 240 = 4 h)
        overwrite    – if 'true', re-lock even already-locked rows
    """
    auth_error = _check_admin_auth()
    if auth_error:
        return auth_error
    conn = None
    try:
        initialize_db()
        radius_km    = float(request.args.get('radius_km', 48.0))
        max_lead_min = float(request.args.get('max_lead_min', NWS_LEAD_TIME_MAX_MINUTES))
        overwrite    = request.args.get('overwrite', 'false').lower() == 'true'

        conn   = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()

        # Fetch all warnings (or only unlocked ones)
        if overwrite:
            cursor.execute(
                'SELECT id, sent, lat, lon FROM nws_tornado_warnings WHERE sent IS NOT NULL AND lat IS NOT NULL'
            )
        else:
            cursor.execute(
                '''SELECT id, sent, lat, lon FROM nws_tornado_warnings
                   WHERE sent IS NOT NULL AND lat IS NOT NULL
                     AND locked_lead_minutes IS NULL'''
            )
        warnings = cursor.fetchall()

        locked_count  = 0
        skipped_count = 0
        negative_count = 0

        for warn_id, sent, w_lat, w_lon in warnings:
            try:
                sent_dt = datetime.fromisoformat(sent.replace('Z', '+00:00'))
            except Exception:
                skipped_count += 1
                continue

            # Find all ML predictions within a bounding box, then filter by
            # haversine distance and require they fired BEFORE the warning.
            # Use a generous bounding box so clustered predictions whose centroid
            # is outside the radius but whose closest member is inside still qualify.
            deg_pad = (radius_km / 111.0) + 1.0
            cursor.execute(
                '''SELECT id, timestamp, lat, lon, cluster_members
                   FROM predictions
                   WHERE is_ml_prediction = 1
                     AND lat BETWEEN ? AND ?
                     AND lon BETWEEN ? AND ?
                     AND timestamp IS NOT NULL''',
                (w_lat - deg_pad, w_lat + deg_pad,
                 w_lon - deg_pad, w_lon + deg_pad)
            )
            candidates = cursor.fetchall()

            import json as _json_lock

            def _min_dist_lock(warn_lat, warn_lon, pred_lat, pred_lon, members_json):
                """Return minimum distance from warning to prediction, checking cluster members."""
                if members_json:
                    try:
                        members = _json_lock.loads(members_json)
                        return min(_haversine_km(warn_lat, warn_lon, m[0], m[1]) for m in members)
                    except Exception:
                        pass
                return _haversine_km(warn_lat, warn_lon, pred_lat, pred_lon)

            best_pred_id   = None
            best_pred_time = None
            best_dist_km   = float('inf')

            for pred_id, pred_ts, pred_lat, pred_lon, members_json in candidates:
                try:
                    pred_dt = datetime.fromisoformat(pred_ts.replace('Z', '+00:00'))
                except Exception:
                    continue

                # Distance check — use closest cluster member if clustered
                dist = _min_dist_lock(w_lat, w_lon, pred_lat, pred_lon, members_json)
                if dist > radius_km:
                    continue

                # Only credit predictions that existed BEFORE the warning
                # and within the allowed temporal window.
                if pred_dt >= sent_dt:
                    continue
                if (sent_dt - pred_dt).total_seconds() / 60 > max_lead_min:
                    continue

                if dist < best_dist_km:
                    best_dist_km = dist
                    best_pred_time = pred_dt
                    best_pred_id   = pred_id

            if best_pred_id is None:
                skipped_count += 1
                continue

            lead_minutes = round((sent_dt - best_pred_time).total_seconds() / 60)
            if lead_minutes < 0:
                negative_count += 1
                skipped_count += 1
                continue

            cursor.execute(
                '''UPDATE nws_tornado_warnings
                   SET matched_prediction_id = ?, locked_lead_minutes = ?
                   WHERE id = ?''',
                (best_pred_id, lead_minutes, warn_id)
            )
            locked_count += 1

        conn.commit()
        logger.info(
            "backfill-lead-times: locked=%d skipped=%d negative=%d",
            locked_count, skipped_count, negative_count
        )
        return jsonify({
            'status':    'success',
            'locked':    locked_count,
            'skipped':   skipped_count,
            'negative':  negative_count,
            'total':     len(warnings),
        })
    except Exception as e:
        logger.error("admin_backfill_lead_times: %s", e, exc_info=True)
        return jsonify({'status': 'error', 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/nws/warnings', methods=['GET'])
def api_nws_warnings():
    """Return historical NWS tornado warnings with CALM prediction coverage info."""
    conn = None
    try:
        initialize_db()
        days = min(90, int(request.args.get('days', 30)))
        since_dt   = datetime.now(timezone.utc) - timedelta(days=days)
        since_date = since_dt.strftime('%Y-%m-%d')

        # Backfill is handled by the background warmer (_nws_backfill_worker).
        # The request path only reads from the local DB — no blocking NWS API calls.

        conn   = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()

        cursor.execute('''
            SELECT id, event, sent, effective, expires, area_desc, state, lat, lon, warning_date,
                   matched_prediction_id, locked_lead_minutes, maintenance_note
            FROM nws_tornado_warnings
            WHERE warning_date >= ?
            ORDER BY warning_date DESC, sent DESC
        ''', (since_date,))
        rows = cursor.fetchall()

        # Load ALL ML predictions covering the full date range in ONE query instead of
        # running a separate SELECT per warning (N+1 → 2 queries).  ±1 day buffer matches
        # the per-warning ±1 day window used for candidate matching.
        pred_since = (since_dt - timedelta(days=1)).strftime('%Y-%m-%d')
        cursor.execute('''
            SELECT id, location, risk_level, probability, lat, lon, prediction_time, cluster_members
            FROM predictions
            WHERE date(prediction_time) >= ?
              AND is_ml_prediction = TRUE
        ''', (pred_since,))
        # Group predictions by date string for fast lookup (string prefix of prediction_time)
        import collections as _collections
        _all_preds = cursor.fetchall()
        _preds_by_date: dict = _collections.defaultdict(list)
        for _p in _all_preds:
            _date_key = _p[6][:10] if _p[6] else ''
            _preds_by_date[_date_key].append(_p)

        warnings_out = []
        for row in rows:
            (warn_id, event, sent, effective, expires, area_desc, state,
             lat, lon, warning_date, locked_pred_id, locked_lead_min, maintenance_note) = row

            # If this warning was issued during a maintenance window, skip prediction matching.
            if maintenance_note:
                try:
                    maint_sent = (datetime.fromisoformat(sent.replace('Z', '+00:00'))
                                          .astimezone(timezone.utc)
                                          .strftime('%Y-%m-%d %H:%MZ'))
                except Exception:
                    maint_sent = sent[:16] if sent else ''
                warnings_out.append({
                    'id':               warn_id,
                    'event':            event,
                    'sent':             maint_sent,
                    'effective':        effective,
                    'expires':          expires,
                    'area_desc':        area_desc or '',
                    'state':            state or '',
                    'lat':              lat,
                    'lon':              lon,
                    'warning_date':     warning_date,
                    'status':           'maintenance',
                    'maintenance_note': maintenance_note,
                    'lead_minutes':     None,
                    'nearest_prediction': None,
                })
                continue

            # Find nearest ML prediction ±1 day within bounding box — in Python using
            # the pre-loaded predictions dict (avoids N+1 DB queries).
            try:
                dt_obj    = datetime.strptime(warning_date, '%Y-%m-%d')
                prev_date = (dt_obj - timedelta(days=1)).strftime('%Y-%m-%d')
                next_date = (dt_obj + timedelta(days=1)).strftime('%Y-%m-%d')
            except Exception:
                prev_date = next_date = warning_date

            # Collect candidates from pre-loaded dict: prev_date, warning_date, next_date
            candidates = []
            for _d in (prev_date, warning_date, next_date):
                for _p in _preds_by_date.get(_d, []):
                    _plat, _plon = _p[4], _p[5]
                    if (lat - 2.5 <= _plat <= lat + 2.5 and
                            lon - 2.5 <= _plon <= lon + 2.5):
                        candidates.append(_p)

            # Parse warning time once for use in candidate filtering
            try:
                sent_dt_for_match = datetime.fromisoformat(sent.replace('Z', '+00:00'))
            except Exception:
                sent_dt_for_match = None

            import json as _json

            def _min_dist_to_pred(warn_lat, warn_lon, cand_row):
                """Return minimum haversine distance from warning to prediction.
                For clusters, checks all member points and returns the closest."""
                members_json = cand_row[7] if len(cand_row) > 7 else None
                if members_json:
                    try:
                        members = _json.loads(members_json)
                        return min(_haversine_km(warn_lat, warn_lon, m[0], m[1]) for m in members)
                    except Exception:
                        pass
                return _haversine_km(warn_lat, warn_lon, cand_row[4], cand_row[5])

            # Pick the nearest prediction that fired BEFORE the warning.
            # Cap stale matches so old same-day risk signals do not count as true positives.
            # Fall back to nearest overall for status/distance display only.
            _MAX_LEAD_MIN = NWS_LEAD_TIME_MAX_MINUTES
            best_pred, best_dist = None, float('inf')
            best_pred_before, best_dist_before = None, float('inf')
            for cand in candidates:
                d = _min_dist_to_pred(lat, lon, cand)
                if d < best_dist:
                    best_dist = d
                    best_pred = cand
                if sent_dt_for_match and cand[6]:
                    try:
                        cand_dt = datetime.fromisoformat(cand[6].replace('Z', '+00:00'))
                        lead_min = (sent_dt_for_match - cand_dt).total_seconds() / 60
                        if 0 <= lead_min <= _MAX_LEAD_MIN and d < best_dist_before:
                            best_dist_before = d
                            best_pred_before = cand
                    except Exception:
                        pass

            # Use the before-warning match for status/distance if available
            if best_pred_before is not None:
                best_pred = best_pred_before
                best_dist = best_dist_before

            has_valid_predicted_match = best_pred_before is not None and best_dist_before <= 48.0
            if has_valid_predicted_match:
                status = 'predicted'
            elif best_dist <= 121.0:
                status = 'near_miss'
            else:
                status = 'missed'

            # Compute how many minutes before (positive) or after (negative) the NWS
            # warning CALM detected this storm.
            # If we have a locked lead time from a previous match, use that — it reflects
            # the prediction that existed at warning time and must not change even if
            # predictions are later deleted or regenerated.
            lead_minutes = (
                locked_lead_min
                if locked_lead_min is not None and 0 <= locked_lead_min <= _MAX_LEAD_MIN
                else None
            )
            if locked_lead_min is None and status == 'predicted' and best_pred and best_pred[6] and sent:
                try:
                    sent_dt  = datetime.fromisoformat(sent.replace('Z', '+00:00'))
                    pred_dt  = datetime.fromisoformat(best_pred[6].replace('Z', '+00:00'))
                    computed = round((sent_dt - pred_dt).total_seconds() / 60)
                    # Only lock valid lead times: must be positive (prediction before warning)
                    # and within the validity cap. Negative or out-of-range = no credit.
                    if 0 <= computed <= _MAX_LEAD_MIN:
                        lead_minutes = computed
                        cursor.execute(
                            '''UPDATE nws_tornado_warnings
                               SET matched_prediction_id = ?, locked_lead_minutes = ?
                               WHERE id = ?''',
                            (best_pred[0], lead_minutes, warn_id)
                        )
                        conn.commit()
                    else:
                        lead_minutes = None
                except Exception:
                    pass

            nearest_pred = None
            if best_pred and best_dist <= 121.0:
                nearest_pred = {
                    'location':    best_pred[1],
                    'risk_level':  best_pred[2],
                    'probability': best_pred[3],
                    'distance_km': round(best_dist, 1),
                    'lead_minutes': lead_minutes,
                }

            # Format sent timestamp for display — convert to UTC so the Z suffix is accurate.
            sent_fmt = ''
            if sent:
                try:
                    from datetime import timezone as _tz
                    sent_dt  = datetime.fromisoformat(sent.replace('Z', '+00:00')).astimezone(_tz.utc)
                    sent_fmt = sent_dt.strftime('%Y-%m-%d %H:%MZ')
                except Exception:
                    sent_fmt = sent[:16]

            warnings_out.append({
                'id':               warn_id,
                'event':            event,
                'sent':             sent_fmt,
                'effective':        effective,
                'expires':          expires,
                'area_desc':        area_desc or '',
                'state':            state or '',
                'lat':              lat,
                'lon':              lon,
                'warning_date':     warning_date,
                'status':           status,
                'lead_minutes':     lead_minutes,
                'nearest_prediction': nearest_pred,
            })

        # Deduplicate successive NWS warning updates for the same storm.
        # Rows are newest-first (ORDER BY sent DESC), so the first occurrence
        # we see for a given storm location is kept; older issuances are dropped.
        DEDUP_RADIUS_KM = 80.0  # ~50 mi — covers a slow-moving supercell's track
        deduped = []
        for w in warnings_out:
            too_close = any(
                w['warning_date'] == seen['warning_date']
                and _haversine_km(w['lat'], w['lon'], seen['lat'], seen['lon']) <= DEDUP_RADIUS_KM
                for seen in deduped
            )
            if not too_close:
                deduped.append(w)
        warnings_out = deduped

        predicted  = sum(1 for w in warnings_out if w['status'] == 'predicted')
        near_miss  = sum(1 for w in warnings_out if w['status'] == 'near_miss')
        missed      = sum(1 for w in warnings_out if w['status'] == 'missed')
        # `maintenance` would shadow the utils.maintenance module inside this function.
        maintenance_n = sum(1 for w in warnings_out if w['status'] == 'maintenance')
        # Maintenance windows don't count toward the prediction rate — exclude them.
        countable   = len(warnings_out) - maintenance_n
        total       = len(warnings_out) - maintenance_n
        pred_rate   = round(predicted / countable * 100, 1) if countable else None

        # Lead-time aggregate stats: only positive lead times (CALM predicted BEFORE warning)
        # within the validity cap. Negatives and None are excluded — they don't represent
        # advance warning and would unfairly drag the average down.
        lead_times = sorted(
            w['lead_minutes'] for w in warnings_out
            if w['status'] == 'predicted'
            and w['lead_minutes'] is not None
            and 0 <= w['lead_minutes'] <= NWS_LEAD_TIME_MAX_MINUTES
        )
        avg_lead_minutes    = round(sum(lead_times) / len(lead_times)) if lead_times else None
        max_lead_minutes    = lead_times[-1] if lead_times else None
        n = len(lead_times)
        if n:
            median_lead_minutes = lead_times[n // 2] if n % 2 else (lead_times[n // 2 - 1] + lead_times[n // 2]) // 2
        else:
            median_lead_minutes = None

        return jsonify({
            'status':               'success',
            'period_days':          days,
            'total':                total,
            'predicted':            predicted,
            'near_miss':            near_miss,
            'missed':               missed,
            'maintenance':          maintenance_n,
            'pred_rate':            pred_rate,
            'avg_lead_minutes':     avg_lead_minutes,
            'median_lead_minutes':  median_lead_minutes,
            'max_lead_minutes':     max_lead_minutes,
            'warnings':             warnings_out,
        })
    except Exception as e:
        logger.error("api_nws_warnings: %s", e, exc_info=True)
        return jsonify({'status': 'error', 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/admin/fit-temperature-scaler', methods=['POST'])
def admin_fit_temperature_scaler():
    """Fit (or refit) the temperature scaler on post-retrain validation outcomes.

    Queries validation_results joined to predictions for hits/false-alarms since
    the last retrain timestamp, then calls train_temperature_scaler(). Writes the
    fitted T to models/saved/tornado_ai_temp_scaling.json and activates it in-process
    immediately. Returns the fitted T, sample counts, and previous T.

    Requires ADMIN_TOKEN header (X-Admin-Token) or body field (admin_token).
    Safe to call while the container is serving predictions — the new T is applied
    atomically to self._temp_T and does not require a restart.

    Rollback: POST /api/admin/fit-temperature-scaler with {"force_T": <old_value>}
    to pin a specific T, or set CALM_PLATT_BYPASS=true and restart to disable entirely.
    """
    auth_error = _check_admin_auth()
    if auth_error:
        return auth_error

    conn = None
    try:
        initialize_db()
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()

        # Allow force-pinning a specific T (e.g. rollback to a known-good value)
        body = request.get_json(silent=True) or {}
        force_T = body.get('force_T')
        if force_T is not None:
            force_T = float(force_T)
            if not (0.1 <= force_T <= 5.0):
                return jsonify({'status': 'error', 'message': f'force_T={force_T} out of range [0.1, 5.0]'}), 400
            tornado_ai._temp_T = force_T
            import json as _json
            temp_path = f"{tornado_ai.model_path}_temp_scaling.json"
            with open(temp_path, 'w') as f:
                _json.dump({'T': force_T, 'n_samples': 0, 'n_positives': 0, 'source': 'forced'}, f)
            logger.info("Temperature scaler force-pinned: T=%.4f", force_T)
            return jsonify({'status': 'ok', 'T': force_T, 'source': 'forced'})

        # Prefer calibration_samples (full distribution) over validation_results (truncated).
        # calibration_samples stores sub-threshold predictions (prob < 0.45) that are
        # normally dropped before storage — these are essential for an unbiased T fit.
        last_retrain_ts = _get_last_retrain_ts()
        calibrated_since = datetime.fromtimestamp(
            last_retrain_ts or 0, timezone.utc
        ).isoformat()

        cursor.execute(
            "SELECT COUNT(*) FROM calibration_samples WHERE outcome IS NOT NULL AND scanned_at >= ?",
            (calibrated_since,)
        )
        cal_sample_count = (cursor.fetchone() or [0])[0]
        data_source = 'calibration_samples'

        if cal_sample_count >= 200:
            # Full-distribution data available — use it for an unbiased fit
            cursor.execute("""
                SELECT raw_probability, (outcome = 'hit') AS is_tornado
                FROM calibration_samples
                WHERE outcome IS NOT NULL AND scanned_at >= ?
                ORDER BY scanned_at DESC
                LIMIT 5000
            """, (calibrated_since,))
        else:
            # Fall back to validation_results (truncated above 0.45 floor)
            # This will likely produce T≈10; note the truncation bias in the response.
            data_source = 'validation_results'
            cursor.execute("""
                SELECT p.probability, (vr.outcome = 'hit') AS is_tornado
                FROM validation_results vr
                JOIN predictions p ON vr.prediction_id = p.id
                WHERE p.is_ml_prediction = TRUE
                  AND vr.outcome IN ('hit', 'false_alarm')
                  AND p.probability IS NOT NULL
                  AND p.probability BETWEEN 0.0 AND 1.0
                  AND vr.validated_at >= ?
                ORDER BY vr.validated_at DESC
                LIMIT 2000
            """, (calibrated_since,))

        rows = cursor.fetchall()
        if not rows:
            return jsonify({
                'status': 'error',
                'message': 'No calibration data found since last retrain',
                'calibrated_since': calibrated_since,
                'calibration_samples_labeled': cal_sample_count,
            }), 422

        raw_probs  = [float(r[0]) for r in rows]
        cal_labels = [int(r[1])   for r in rows]
        prev_T = tornado_ai._temp_T

        ok = tornado_ai.train_temperature_scaler(raw_probs, cal_labels)
        if not ok:
            return jsonify({
                'status': 'error',
                'message': 'train_temperature_scaler returned False — check logs for reason',
                'n_samples': len(raw_probs),
                'n_positives': sum(cal_labels),
                'data_source': data_source,
            }), 500

        return jsonify({
            'status': 'ok',
            'T': tornado_ai._temp_T,
            'prev_T': prev_T,
            'n_samples': len(raw_probs),
            'n_positives': sum(cal_labels),
            'positive_rate': round(sum(cal_labels) / len(cal_labels), 4),
            'calibrated_since': calibrated_since,
            'data_source': data_source,
            'truncation_warning': data_source == 'validation_results',
            'bypass_active': os.getenv('CALM_PLATT_BYPASS', 'true').strip().lower() != 'false',
        })

    except Exception as e:
        logger.error("admin_fit_temperature_scaler: %s", e, exc_info=True)
        return jsonify({'status': 'error', 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/admin/nws-maintenance', methods=['POST'])
def admin_nws_maintenance():
    """Declare (or drop) a window in which CALM was down.

    Ground truth inside the window — NWS warnings, SPC reports and the false
    negatives they generate — is labelled "Under maintenance" and leaves the
    metric denominators. See utils/maintenance.py.

    Body (JSON):
      start   – ISO-8601 UTC timestamp (inclusive), e.g. "2026-09-09T04:28:48Z"
      end     – ISO-8601 UTC timestamp (inclusive)
      note    – human-readable reason, e.g. "System down for critical maintenance"
      clear   – (optional) window id to delete, undoing its labels

    Returns the row counts affected.
    """
    auth_error = _check_admin_auth()
    if auth_error:
        return auth_error
    conn = None
    try:
        initialize_db()
        body  = request.get_json(force=True) or {}
        start = body.get('start')
        end   = body.get('end')
        note  = body.get('note', maintenance.DEFAULT_NOTE)
        clear = body.get('clear')

        conn = sqlite3.connect(DB_PATH)

        if clear:
            counts = maintenance.clear_window(conn, int(clear))
            if counts is None:
                return jsonify({'status': 'error', 'message': f'no window with id {clear}'}), 404
            logger.info("admin_nws_maintenance: cleared window %s %s", clear, counts)
            return jsonify({'status': 'success', 'cleared': int(clear), 'affected': counts})

        if not start or not end:
            return jsonify({'status': 'error', 'message': 'start and end are required'}), 400

        try:
            window_id = maintenance.add_window(conn, start, end, note)
        except ValueError as bad:
            return jsonify({'status': 'error', 'message': str(bad)}), 400
        conn.commit()
        counts = maintenance.stamp(conn)
        logger.info("admin_nws_maintenance: window %d [%s, %s] (note=%r) %s",
                    window_id, start, end, note, counts)
        return jsonify({'status': 'success', 'window_id': window_id, 'affected': counts})
    except Exception as e:
        logger.error("admin_nws_maintenance: %s", e, exc_info=True)
        return jsonify({'status': 'error', 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/predictions/history', methods=['GET'])
def get_predictions_history():
    """Storm-event history: one row per unique storm location+day, with scan count."""
    conn = None
    try:
        initialize_db()
        page        = max(1, int(request.args.get('page', 1)))
        per_page    = min(200, max(1, int(request.args.get('per_page', 50))))
        days        = int(request.args.get('days', 7))
        risk_filter = request.args.get('risk')
        val_filter  = request.args.get('outcome')  # hit / false_alarm / no_event / pending

        since_iso = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()

        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()

        # Fetch all matching raw predictions within the time window.
        # We deduplicate in Python so pagination is applied after grouping.
        where = ["p.is_ml_prediction = TRUE", "p.timestamp > ?"]
        params = [since_iso]
        where_clause = " AND ".join(where)

        cursor.execute(f'''
        SELECT p.id, p.location, p.lat, p.lon, p.risk_level, p.formation_chance,
               p.probability, p.cape, p.helicity, p.stp, p.confidence_rating,
               p.tds_detected, p.validated, p.validation_outcome, p.timestamp,
               vr.distance_error_km, vr.ef_rating, vr.outcome
        FROM predictions p
        LEFT JOIN (
            SELECT prediction_id,
                   MIN(distance_error_km) AS distance_error_km,
                   MAX(ef_rating)         AS ef_rating,
                   MAX(outcome)           AS outcome
            FROM validation_results
            GROUP BY prediction_id
        ) vr ON vr.prediction_id = p.id
        WHERE {where_clause}
        ORDER BY p.timestamp DESC
        ''', params)

        raw_rows = cursor.fetchall()

        # Group into storm events: ~0.4° grid (~28 mi) + calendar date.
        OUTCOME_PRIORITY = {'hit': 0, 'false_alarm': 1, 'no_event': 2, None: 3}
        GRID = 0.4

        # event_key → best representative row + scan count
        event_map: dict = {}   # key → {'row': tuple, 'scan_count': int, 'first_seen': str, 'last_seen': str}
        for row in raw_rows:
            r_id, location, lat, lon, risk_level, formation_chance, probability, \
                cape, helicity, stp, confidence_rating, tds_detected, validated, \
                validation_outcome, timestamp, distance_km, ef_rating, outcome = row

            if lat is None or lon is None:
                continue

            day = (timestamp or '')[:10]  # YYYY-MM-DD
            key = (round(lat / GRID) * GRID, round(lon / GRID) * GRID, day)

            outcome_used = outcome or validation_outcome

            if key not in event_map:
                event_map[key] = {
                    'row': row,
                    'scan_count': 1,
                    'first_seen': timestamp,
                    'last_seen': timestamp,
                    'best_outcome': outcome_used,
                }
            else:
                ev = event_map[key]
                ev['scan_count'] += 1
                if timestamp and timestamp < (ev['first_seen'] or ''):
                    ev['first_seen'] = timestamp
                if timestamp and timestamp > (ev['last_seen'] or ''):
                    ev['last_seen'] = timestamp
                # Keep the row with the best outcome; break ties by highest probability
                cur_priority = OUTCOME_PRIORITY.get(ev['best_outcome'], 3)
                new_priority = OUTCOME_PRIORITY.get(outcome_used, 3)
                cur_prob = ev['row'][6] or 0
                new_prob = probability or 0
                if new_priority < cur_priority or (new_priority == cur_priority and new_prob > cur_prob):
                    ev['row'] = row
                    ev['best_outcome'] = outcome_used

        # Sort events newest-last_seen first
        events = sorted(event_map.values(), key=lambda e: e['last_seen'] or '', reverse=True)

        # Apply risk / outcome filters after deduplication
        def _matches(ev):
            r = ev['row']
            rl = r[4]   # risk_level
            vo = ev['best_outcome']
            if risk_filter and rl != risk_filter.lower():
                return False
            if val_filter and vo != val_filter:
                return False
            return True

        events = [e for e in events if _matches(e)]
        total = len(events)

        # Paginate
        offset = (page - 1) * per_page
        page_events = events[offset: offset + per_page]

        items = []
        for ev in page_events:
            r = ev['row']
            items.append({
                'id': r[0], 'location': r[1], 'lat': r[2], 'lon': r[3],
                'risk_level': r[4], 'formation_chance': r[5], 'probability': r[6],
                'cape': r[7], 'helicity': r[8], 'stp': r[9],
                'confidence_rating': r[10], 'tds_detected': bool(r[11]),
                'validated': bool(r[12]), 'validation_outcome': ev['best_outcome'],
                'prediction_time': ev['last_seen'],
                'first_seen': ev['first_seen'],
                'distance_km': r[15],
                'ef_rating': r[16],
                'outcome': r[17],
                'scan_count': ev['scan_count'],
            })

        return jsonify({
            'status': 'success',
            'total': total, 'page': page, 'per_page': per_page,
            'pages': math.ceil(total / per_page) if total else 0,
            'predictions': items,
        })
    except Exception as e:
        logger.error("get_predictions_history: %s", e, exc_info=True)
        return jsonify({'status': 'error', 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/stats')
def stats_page():
    """Render the prediction statistics page."""
    return render_template('stats.html')

@app.route('/api/predict/ai', methods=['POST'])
def predict_with_ai():
    """Score tornado risk at one location.

    Public and unauthenticated, so results are returned but never written to
    the predictions table: that table is what the skill statistics are built on.
    """
    if not estimates_enabled():
        return jsonify({"error": "Risk estimates are unavailable"}), 503
    try:
        data = request.json
        if not data:
            return jsonify({"error": "No JSON data received"}), 400
        
        # Get location data
        zipcode = data.get('zipcode')
        lat = data.get('latitude')
        lon = data.get('longitude')
        
        # Get timestamp
        timestamp = data.get('timestamp', datetime.now().isoformat())
        
        # If we only have zipcode, convert to coordinates
        if zipcode and not (lat and lon):
            location = get_coords_from_zipcode(zipcode)
            if location:
                lat = location['latitude']
                lon = location['longitude']
            else:
                return jsonify({"error": "Could not determine location from zipcode"}), 400
        elif not (lat and lon):
            return jsonify({"error": "No location provided (need zipcode or lat/lon)"}), 400

        try:
            lat, lon = float(lat), float(lon)
        except (TypeError, ValueError):
            return jsonify({"error": "latitude and longitude must be numbers"}), 400
        if not (-90.0 <= lat <= 90.0 and -180.0 <= lon <= 180.0):
            return jsonify({"error": "latitude or longitude out of range"}), 400
        
        # Get real weather data
        weather_data = get_weather_data(lat, lon, timestamp)
        
        # Convert to weather metrics for our model
        _, _, weather_metrics = convert_weather_conditions_to_severity(weather_data)
        
        # Get radar data for the location
        logger.info(f"Downloading radar image for {lat}, {lon}")
        try:
            radar_image = tornado_ai.download_radar_image(lat, lon)
        except Exception as e:
            logger.error(f"Error downloading radar image: {e}")
            radar_image = None
        
        # Make prediction with our model
        weather_metrics['_climo_prob'] = _get_climo_prob(lat, lon, datetime.now(timezone.utc).month)
        prediction = tornado_ai.predict(radar_image, weather_metrics)
        
        # Generate a unique ID for this prediction
        pred_id = str(uuid.uuid4())
        
        # Convert severity to risk level
        severity = prediction.get('severity', 'LOW')
        
        # Get location name
        location_name = "Unknown"
        if 'nws_forecast' in weather_data and weather_data['nws_forecast']:
            forecast = weather_data['nws_forecast']
            if 'name' in forecast:
                location_name = forecast['name']
        
        
        # Add additional details to the response
        response = {
            'id': pred_id,
            'location': {
                'latitude': lat,
                'longitude': lon,
                'name': location_name
            },
            'risk_level': severity,
            'formation_chance': int(prediction.get('probability', 0) * 100),
            'confidence': prediction.get('confidence', 0),
            'prediction_time': timestamp,
            'cape': weather_metrics.get('cape', 0),
            'helicity': weather_metrics.get('helicity', 0),
            'significant_tornado': weather_metrics.get('significant_tornado'),
            'supercell_composite': weather_metrics.get('supercell_composite'),
            'wind_shear': weather_metrics.get('wind_shear', 0),
            'model_version': 'tornado_ai_v1' if tornado_ai.uses_network() else f'{tornado_ai._estimate_mode()}_v1',
            'is_ml_prediction': True
        }
        
        return jsonify(response)
        
    except Exception as e:
        logger.error(f"Error in model prediction: {e}")
        return jsonify({"error": str(e)}), 500

@app.route('/api/model/train', methods=['POST'])
def train_model():
    """Train the tornado prediction model with historical data."""
    try:
        data = request.get_json(silent=True) or {}

        # Training guard: MODEL_TRAIN_TOKEN must be configured. If the env var
        # is not set the endpoint is disabled entirely so it cannot be reached
        # by accident on an unprotected deployment (mirrors _check_admin_auth).
        required_token = os.getenv("MODEL_TRAIN_TOKEN")
        if not required_token:
            logger.warning("MODEL_TRAIN_TOKEN is not set — /api/model/train is disabled")
            return jsonify({"error": "Model training is not configured"}), 503
        provided_token = request.headers.get("X-Model-Train-Token") or data.get("train_token")
        if not provided_token or provided_token != required_token:
            return jsonify({"error": "Unauthorized"}), 403

        # Data path: required unless TORNET_ROOT is set. Caller-supplied paths
        # must resolve inside an allowlisted data directory so the endpoint
        # cannot be used to probe the filesystem.
        data_path = data.get('data_path')
        if data_path:
            base_dir = os.path.dirname(os.path.abspath(__file__))
            allowed_bases = [
                os.path.realpath(os.path.join(base_dir, d)) for d in ('data', 'models')
            ]
            tornet_root = os.getenv('TORNET_ROOT')
            if tornet_root:
                allowed_bases.append(os.path.realpath(tornet_root))
            resolved = os.path.realpath(data_path)
            if not any(resolved == b or resolved.startswith(b + os.sep) for b in allowed_bases):
                return jsonify({"error": "data_path must be inside the data/ or models/ directory"}), 400
            data_path = resolved
        else:
            data_path = os.getenv('TORNET_ROOT')
        if not data_path:
            return jsonify({"error": "No data path provided. Set data_path in the request body or TORNET_ROOT in the environment."}), 400
        
        # Optional parameters
        epochs = data.get('epochs', 50)
        batch_size = data.get('batch_size', 32)
        validation_split = data.get('validation_split', 0.2)
        tornet_max_samples = data.get('tornet_max_samples', 5000)
        tornet_years = data.get('tornet_years')  # e.g. [2018, 2019, 2020]
        
        # Generate training data (TorNet directory or NWS CSV)
        training_data = tornado_ai.generate_training_data(
            data_path,
            tornet_max_samples=tornet_max_samples,
            tornet_years=tornet_years,
        )
        
        if training_data.get('status') == 'error':
            return jsonify({"error": training_data.get('message')}), 400
        
        if training_data.get('status') == 'not_implemented':
            # Never train on synthetic data here: the result would be saved over
            # the production weights and reported as a trained model.
            return jsonify({"error": "No usable training data at data_path"}), 400

        # Train the model
        result = tornado_ai.train(training_data, validation_split, epochs, batch_size)
        
        if result.get('status') == 'success':
            metrics = result.get('metrics', {})
            val_acc = metrics.get('val_accuracy') or metrics.get('val_tornado_probability_accuracy')
            if val_acc is not None and val_acc <= 1:
                val_acc = val_acc * 100
            samples = len(training_data.get('weather_metrics') or training_data.get('labels') or [])
            _append_training_history(validation_accuracy=val_acc, samples_used=samples, trigger='manual')
        
        return jsonify(result)
        
    except Exception as e:
        logger.error(f"Error training model: {e}")
        return jsonify({"error": str(e)}), 500

@app.route('/api/model/status', methods=['GET'])
def model_status():
    """Get status of the model including meta (last_trained, version, baseline accuracy)."""
    try:
        # Check if the model files exist
        model_path = tornado_ai.model_path
        combined_exists = os.path.exists(f"{model_path}_combined.h5")
        radar_exists = os.path.exists(f"{model_path}_radar.h5")
        weather_exists = os.path.exists(f"{model_path}_weather.h5")
        scaler_exists = os.path.exists(f"{model_path}_scaler.json")
        
        # Get model file sizes if they exist
        combined_size = os.path.getsize(f"{model_path}_combined.h5") if combined_exists else 0
        radar_size = os.path.getsize(f"{model_path}_radar.h5") if radar_exists else 0
        weather_size = os.path.getsize(f"{model_path}_weather.h5") if weather_exists else 0
        
        # Calculate total model size in MB
        total_size_mb = (combined_size + radar_size + weather_size) / (1024 * 1024)
        
        # Check if the model is trained
        model_trained = combined_exists and hasattr(tornado_ai.weather_scaler, 'mean_')
        
        # Load meta from tornado_ai_meta.json if present
        meta_dir = os.path.dirname(model_path)
        meta_path = os.path.join(meta_dir, 'tornado_ai_meta.json') if meta_dir else None
        last_trained_utc = None
        meta_version = None
        baseline_accuracy = None
        if meta_path and os.path.exists(meta_path):
            try:
                with open(meta_path, 'r') as f:
                    meta = json.load(f)
                last_trained_utc = meta.get('last_trained_utc')
                meta_version = meta.get('version')
                baseline_accuracy = meta.get('validation_accuracy')
            except Exception:
                pass
        
        # Derive a human-readable status string
        if not combined_exists:
            model_status_str = 'untrained'
        elif model_trained:
            model_status_str = 'online'
        else:
            model_status_str = 'loading'

        # Return status information
        status = {
            'model_exists': combined_exists,
            'model_trained': model_trained,
            'status': model_status_str,
            'model_files': {
                'combined': combined_exists,
                'radar': radar_exists,
                'weather': weather_exists,
                'scaler': scaler_exists
            },
            'model_size_mb': round(total_size_mb, 2),
            'model_path': model_path,
            'last_modified': datetime.fromtimestamp(os.path.getmtime(f"{model_path}_combined.h5")).isoformat() if combined_exists else None,
            'last_trained_utc': last_trained_utc,
            'version': meta_version,
            'baseline_accuracy': baseline_accuracy,
        }
        
        return jsonify(status)
        
    except Exception as e:
        logger.error(f"Error getting model status: {e}")
        return jsonify({"error": str(e)}), 500


@app.route('/api/model/check-retrain', methods=['GET'])
def api_check_retrain():
    """Check if model retraining is needed based on validation results."""
    try:
        retrain_needed = check_if_retraining_needed()
        message = 'Retraining is recommended based on recent validation data.' if retrain_needed else 'Retraining is not needed at this time.'
        return jsonify({'retrain_needed': retrain_needed, 'message': message})
    except Exception as e:
        logger.error(f"Error checking retrain: {e}")
        return jsonify({"error": str(e)}), 500


@app.route('/api/model/retrain-from-validation', methods=['POST'])
def api_retrain_from_validation():
    """Trigger model retraining using validation data. Requires admin auth."""
    auth_error = _check_admin_auth()
    if auth_error:
        return auth_error
    try:
        success = retrain_model_with_validation_data()
        if success:
            return jsonify({'status': 'success', 'message': 'Model retrained successfully from validation data.'})
        return jsonify({'status': 'error', 'message': 'Retraining failed or insufficient validation data.'}), 400
    except Exception as e:
        logger.error(f"Error retraining from validation: {e}")
        return jsonify({"error": str(e)}), 500


@app.route('/api/model/training-history', methods=['GET'])
def api_training_history():
    """Return list of training runs (date, validation_accuracy, samples_used, trigger)."""
    try:
        meta_dir = os.path.dirname(tornado_ai.model_path)
        path = os.path.join(meta_dir, 'training_history.json') if meta_dir else None
        if not path or not os.path.exists(path):
            return jsonify({'history': []})
        with open(path, 'r') as f:
            history = json.load(f)
        if not isinstance(history, list):
            history = []
        return jsonify({'history': history})
    except Exception as e:
        logger.error(f"Error reading training history: {e}")
        return jsonify({"error": str(e)}), 500

@app.route('/api/tornadoes', methods=['GET'])
def api_tornadoes():
    """Return confirmed tornado events with optional filtering.

    Primary source: historical_tornadoes (bulk SPC CSV, last 5 years).
    Supplemental:   spc_reports (recent real-time events not yet in the CSV).
    Results are merged and de-duplicated by lat/lon/date proximity.
    """
    conn = None
    try:
        initialize_db()
        conn   = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()

        year  = request.args.get('year')
        state = request.args.get('state')
        ef    = request.args.get('ef')
        limit = min(int(request.args.get('limit', 5000)), 10000)

        # Input validation — reject values that don't match expected shapes
        _VALID_EF = {'EF0', 'EF1', 'EF2', 'EF3', 'EF4', 'EF5', 'UNK'}
        if year is not None:
            if not str(year).strip().lstrip('-').isdigit():
                return jsonify({'status': 'error', 'message': 'Invalid year parameter'}), 400
            year = int(year)
            if year < 1950 or year > 2100:
                return jsonify({'status': 'error', 'message': 'Year out of range'}), 400
        if state is not None:
            if not str(state).strip().replace(' ', '').isalpha() or len(state) > 50:
                return jsonify({'status': 'error', 'message': 'Invalid state parameter'}), 400
        ef_tokens = [t.strip().upper() for t in (ef or '').split(',') if t.strip()]
        if ef_tokens and not all(t in _VALID_EF for t in ef_tokens):
            return jsonify({'status': 'error', 'message': 'Invalid ef parameter'}), 400

        # ── Build filter clauses ──────────────────────────────────────────────
        def _build_where(year_col, state_col, ef_col):
            conds, params = [], []
            if year:
                conds.append(f"{year_col} = ?");  params.append(int(year))
            if state:
                conds.append(f"UPPER({state_col}) = UPPER(?)"); params.append(state)
            if ef_tokens:
                ph = ','.join('?' * len(ef_tokens))
                conds.append(f"UPPER(COALESCE({ef_col},'UNK')) IN ({ph})")
                params.extend(ef_tokens)
            return ('WHERE ' + ' AND '.join(conds)) if conds else '', params

        # ── Query historical_tornadoes ────────────────────────────────────────
        h_where, h_params = _build_where('h.year', 'h.state', 'h.ef_rating')
        cursor.execute(f"""
            SELECT 'hist_' || h.id, h.event_date, h.event_time,
                   h.start_lat, h.start_lon,
                   h.state, NULL AS county, h.ef_rating,
                   h.path_length_mi, h.path_width_yd,
                   h.fatalities, h.injuries, NULL AS comments,
                   NULL AS matched_pred_id,
                   NULL AS calm_prob, NULL AS calm_risk, NULL AS pred_location,
                   NULL, NULL, NULL, NULL, NULL
            FROM historical_tornadoes h
            {h_where}
            ORDER BY h.event_date DESC, h.event_time DESC
            LIMIT ?
        """, h_params + [limit])
        hist_rows = cursor.fetchall()

        # ── Query spc_reports for events not covered by historical CSV ─────────
        # Include spc_reports regardless — they carry CALM prediction links.
        s_where, s_params = _build_where(
            "CAST(strftime('%Y', s.report_date) AS INTEGER)",
            's.state', 's.ef_rating'
        )
        cursor.execute(f"""
            SELECT 'spc_' || s.id, s.report_date, s.report_time,
                   s.lat, s.lon,
                   s.state, s.county, s.ef_rating,
                   s.path_length_mi, s.path_width_yd,
                   s.fatalities, s.injuries, s.comments,
                   s.matched_prediction_id,
                   p.probability, p.risk_level, p.location,
                   le.cape, le.helicity, le.wind_shear, le.stp, le.scp
            FROM spc_reports s
            LEFT JOIN predictions p ON s.matched_prediction_id = p.id
            LEFT JOIN labeled_events le ON le.prediction_id = s.matched_prediction_id
            {s_where}
            ORDER BY s.report_date DESC, s.report_time DESC
            LIMIT ?
        """, s_params + [limit])
        spc_rows = cursor.fetchall()

        # ── Available years/states for dropdown population ────────────────────
        cursor.execute("""
            SELECT year FROM historical_tornadoes
            UNION SELECT CAST(strftime('%Y', report_date) AS INTEGER) FROM spc_reports
            ORDER BY 1 DESC
        """)
        available_years = [str(r[0]) for r in cursor.fetchall() if r[0]]

        cursor.execute("""
            SELECT DISTINCT UPPER(state) FROM historical_tornadoes WHERE state IS NOT NULL
            UNION SELECT DISTINCT UPPER(state) FROM spc_reports WHERE state IS NOT NULL
            ORDER BY 1
        """)
        available_states = [r[0] for r in cursor.fetchall() if r[0]]

        # ── Merge: prefer spc_rows (have CALM links); de-dup hist rows that
        #    match a spc_report by same date + close coordinates (< 0.1°) ──────
        spc_keys = set()  # (date, round_lat, round_lon)
        events = []

        def _row_to_event(row):
            (sid, date, time_val, lat, lon, state_val, county, ef_rating,
             path_len, path_wid, fat, inj, comments,
             matched_pred_id, calm_prob, calm_risk, pred_loc,
             cape, helicity, wind_shear, stp, scp) = row

            enriched = _parse_spc_comment(
                comments or '',
                existing_ef=ef_rating or '',
                existing_fat=int(fat or 0),
                existing_inj=int(inj or 0),
                existing_path=float(path_len or 0),
                existing_width=float(path_wid or 0),
            ) if comments else {
                'ef_rating': ef_rating or 'UNK',
                'fatalities': int(fat or 0),
                'injuries': int(inj or 0),
                'path_length_mi': float(path_len or 0),
                'path_width_yd': float(path_wid or 0),
            }

            return {
                'id':               sid,
                'date':             date,
                'time':             time_val,
                'lat':              lat,
                'lon':              lon,
                'state':            (state_val or '').upper(),
                'county':           county,
                'ef_rating':        enriched.get('ef_rating') or 'UNK',
                'path_length_mi':   enriched.get('path_length_mi', float(path_len or 0)),
                'path_width_yd':    enriched.get('path_width_yd', float(path_wid or 0)),
                'fatalities':       enriched.get('fatalities', int(fat or 0)),
                'injuries':         enriched.get('injuries', int(inj or 0)),
                'comments':         comments,
                'calm_caught':      matched_pred_id is not None,
                'calm_probability': round(float(calm_prob), 3) if calm_prob else None,
                'calm_risk':        calm_risk,
                'calm_location':    pred_loc,
                'cape':             round(float(cape), 0) if cape else None,
                'helicity':         round(float(helicity), 0) if helicity else None,
                'wind_shear':       round(float(wind_shear), 1) if wind_shear else None,
                'stp':              round(float(stp), 2) if stp else None,
                'scp':              round(float(scp), 2) if scp else None,
            }

        for row in spc_rows:
            ev = _row_to_event(row)
            if ev['lat'] and ev['lon']:
                spc_keys.add((ev['date'], round(ev['lat'], 1), round(ev['lon'], 1)))
            events.append(ev)

        for row in hist_rows:
            ev = _row_to_event(row)
            key = (ev['date'], round(ev['lat'] or 0, 1), round(ev['lon'] or 0, 1))
            if key in spc_keys:
                continue  # already covered by spc_reports entry
            events.append(ev)

        # Sort merged results by date desc
        events.sort(key=lambda e: (e['date'] or '', e['time'] or ''), reverse=True)
        events = events[:limit]

        return jsonify({
            'status':           'success',
            'count':            len(events),
            'historical_count': len(hist_rows),
            'spc_count':        len(spc_rows),
            'events':           events,
            'available_years':  available_years,
            'available_states': available_states,
        })
    except Exception as e:
        logger.error("api_tornadoes: %s", e, exc_info=True)
        return jsonify({'status': 'error', 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


@app.route('/api/model/lead-times', methods=['GET'])
def api_model_lead_times():
    """Return a bucketed histogram of prediction lead times vs NWS tornado warnings.
    Uses locked_lead_minutes from nws_tornado_warnings (CALM prediction time vs NWS
    warning issuance time), which is the meaningful real-world lead time metric."""
    conn = None
    try:
        initialize_db()
        days = int(request.args.get('days', 90))
        conn = sqlite3.connect(DB_PATH)
        cursor = conn.cursor()
        since = (datetime.now(timezone.utc) - timedelta(days=days)).isoformat()
        cursor.execute("""
            SELECT locked_lead_minutes
            FROM nws_tornado_warnings
            WHERE locked_lead_minutes IS NOT NULL
              AND matched_prediction_id IS NOT NULL
              AND locked_lead_minutes BETWEEN 0 AND ?
              AND sent > ?
            ORDER BY locked_lead_minutes
        """, (NWS_LEAD_TIME_MAX_MINUTES, since))
        rows = cursor.fetchall()
        if not rows:
            return jsonify({'buckets': [], 'count': 0, 'avg_minutes': None, 'median_minutes': None})

        minutes_list = [row[0] for row in rows]
        # Buckets: <0 (late), 0-15, 15-30, 30-60, 60-120, 120+
        bucket_defs = [
            {'label': 'Late',     'min': None, 'max': 0},
            {'label': '0-15 min', 'min': 0,    'max': 15},
            {'label': '15-30',    'min': 15,   'max': 30},
            {'label': '30-60',    'min': 30,   'max': 60},
            {'label': '1-2 hr',   'min': 60,   'max': 120},
            {'label': '2+ hr',    'min': 120,  'max': None},
        ]
        buckets = []
        for b in bucket_defs:
            lo, hi = b['min'], b['max']
            count = sum(
                1 for m in minutes_list
                if (lo is None or m >= lo) and (hi is None or m < hi)
            )
            buckets.append({'label': b['label'], 'count': count})

        n = len(minutes_list)
        # Avg/median capped to ≤60 min: values above 60 min reflect broad environmental
        # risk identification rather than storm-specific advance detection and would
        # inflate the headline metric beyond what's operationally meaningful.
        capped = [m for m in minutes_list if m <= 60]
        avg = round(sum(capped) / len(capped), 1) if capped else None
        median = (capped[len(capped) // 2] if len(capped) % 2
                  else (capped[len(capped) // 2 - 1] + capped[len(capped) // 2]) / 2) if capped else None

        return jsonify({
            'buckets': buckets,
            'count': n,
            'avg_minutes': avg,
            'median_minutes': median,
        })
    except Exception as e:
        logger.error("api_model_lead_times: %s", e, exc_info=True)
        return jsonify({'status': 'error', 'message': str(e)}), 500
    finally:
        if conn:
            conn.close()


# Add a new route for the ML model page
@app.route('/model')
def model_page():
    """Render the model page."""
    return render_template('model.html')

def prioritize_tornado_locations(areas, current_month=None):
    """Prioritize tornado locations based on season and historical tornado risk.
    
    Args:
        areas: List of location dictionaries with name, lat, lon
        current_month: Current month (1-12), or None to use current month
        
    Returns:
        Prioritized list of locations with added priority field
    """
    if current_month is None:
        current_month = datetime.now().month
    
    # Define seasonal risk factors (1-10 scale)
    # Based on historical tornado data by region and month
    seasonal_risk = {
        # Tornado Alley peaks in April-June
        'tornado_alley': {
            1: 2, 2: 3, 3: 5, 4: 8, 5: 10, 6: 9,
            7: 6, 8: 5, 9: 4, 10: 3, 11: 2, 12: 2
        },
        # Dixie Alley has peaks in spring and fall
        'dixie_alley': {
            1: 4, 2: 5, 3: 7, 4: 9, 5: 8, 6: 5,
            7: 3, 8: 3, 9: 4, 10: 5, 11: 7, 12: 5
        },
        # Midwest peaks in spring and early summer
        'midwest': {
            1: 1, 2: 2, 3: 4, 4: 7, 5: 9, 6: 10,
            7: 7, 8: 6, 9: 5, 10: 3, 11: 2, 12: 1
        },
        # Florida has weird pattern with summer peak
        'florida': {
            1: 4, 2: 5, 3: 6, 4: 6, 5: 5, 6: 8,
            7: 9, 8: 10, 9: 7, 10: 4, 11: 3, 12: 3
        },
        # Great Lakes region primarily summer
        'great_lakes': {
            1: 1, 2: 1, 3: 2, 4: 4, 5: 7, 6: 9,
            7: 8, 8: 7, 9: 5, 10: 3, 11: 2, 12: 1
        }
    }
    
    # Map states/regions to risk categories
    region_mapping = {
        # Tornado Alley
        'OK': 'tornado_alley',
        'KS': 'tornado_alley',
        'TX': 'tornado_alley',
        'NE': 'tornado_alley',
        
        # Dixie Alley
        'AR': 'dixie_alley',
        'LA': 'dixie_alley',
        'MS': 'dixie_alley',
        'AL': 'dixie_alley',
        'TN': 'dixie_alley',
        
        # Southern states
        'GA': 'dixie_alley',
        'SC': 'dixie_alley',
        'NC': 'dixie_alley',
        
        # Florida (unique pattern)
        'FL': 'florida',
        
        # Midwest
        'IA': 'midwest',
        'MO': 'midwest',
        'IL': 'midwest',
        'IN': 'midwest',
        'OH': 'midwest',
        
        # Upper Midwest/Great Lakes
        'MN': 'great_lakes',
        'WI': 'great_lakes',
        'MI': 'great_lakes'
    }
    
    # Process each area and assign priority
    prioritized_areas = []
    for area in areas:
        # Extract state code from name
        name_parts = area['name'].split(', ')
        if len(name_parts) > 1:
            state_code = name_parts[1]
            region = region_mapping.get(state_code, 'midwest')  # Default to midwest
            
            # Get seasonal risk factor (1-10)
            seasonal_factor = seasonal_risk.get(region, {}).get(current_month, 5)
            
            # Assign higher priority to known high-risk locations
            high_risk_locations = [
                'Oklahoma City', 'Norman', 'Moore', 'Tuscaloosa', 'Joplin', 
                'Birmingham', 'Huntsville', 'Dallas', 'Wichita', 'Kansas City'
            ]
            location_bonus = 2 if any(loc in area['name'] for loc in high_risk_locations) else 0
            
            # Calculate final priority (higher number = higher priority)
            priority = seasonal_factor + location_bonus
            
            # Add priority field to area
            area_with_priority = area.copy()
            area_with_priority['priority'] = priority
            prioritized_areas.append(area_with_priority)
        else:
            # If state can't be determined, use default priority
            area_with_priority = area.copy()
            area_with_priority['priority'] = 5
            prioritized_areas.append(area_with_priority)
    
    # Sort by priority (highest first)
    prioritized_areas.sort(key=lambda x: x['priority'], reverse=True)
    
    return prioritized_areas

# ── NWS zone-boundary helpers (for Watch alerts that lack inline geometry) ───

_zone_boundary_cache: dict = {}  # zone_url → [[lat, lon], ...]  (long-lived cache)

def _fetch_zone_boundary(zone_url: str, headers: dict) -> list:
    """Return boundary points [[lat, lon]] for one NWS zone URL, or []."""
    if zone_url in _zone_boundary_cache:
        return _zone_boundary_cache[zone_url]
    try:
        r = requests.get(zone_url, headers=headers, timeout=5)
        if r.status_code != 200:
            return []
        data = r.json()
        geometry = data.get('geometry')
        if not geometry:
            return []
        geo_type = geometry.get('type', '')
        coords = geometry.get('coordinates', [])
        points = []
        if geo_type == 'Polygon' and coords:
            points = [[c[1], c[0]] for c in coords[0] if len(c) >= 2]
        elif geo_type == 'MultiPolygon' and coords:
            for poly in coords:
                points.extend([[c[1], c[0]] for c in poly[0] if len(c) >= 2])
        _zone_boundary_cache[zone_url] = points
        return points
    except Exception:
        return []

def _convex_hull_2d(points: list) -> list:
    """Andrew's monotone chain convex hull. Input/output: [[lat, lon], ...]."""
    pts = sorted(set(map(tuple, points)))
    if len(pts) < 3:
        return [list(p) for p in pts]

    def cross(O, A, B):
        return (A[0] - O[0]) * (B[1] - O[1]) - (A[1] - O[1]) * (B[0] - O[0])

    lower: list = []
    for p in pts:
        while len(lower) >= 2 and cross(lower[-2], lower[-1], p) <= 0:
            lower.pop()
        lower.append(p)
    upper: list = []
    for p in reversed(pts):
        while len(upper) >= 2 and cross(upper[-2], upper[-1], p) <= 0:
            upper.pop()
        upper.append(p)
    hull = lower[:-1] + upper[:-1]
    if hull:
        hull.append(hull[0])
    return [list(p) for p in hull]

def _zones_to_polygon(zone_urls: list, headers: dict) -> list:
    """Fetch zone boundaries concurrently and return a convex-hull polygon."""
    import concurrent.futures
    urls = zone_urls[:40]  # cap at 40 zones
    all_points: list = []
    with concurrent.futures.ThreadPoolExecutor(max_workers=12) as ex:
        futures = {ex.submit(_fetch_zone_boundary, u, headers): u for u in urls}
        for fut in concurrent.futures.as_completed(futures, timeout=9):
            try:
                all_points.extend(fut.result())
            except Exception:
                pass
    if len(all_points) < 3:
        return []
    return _convex_hull_2d(all_points)

@app.route('/api/weather/alerts', methods=['GET'])
def get_weather_alerts():
    """Fetch active weather alerts from the NWS API."""
    try:
        redis_client = get_redis_client()
        if redis_client:
            try:
                cached = redis_client.get("calm:alerts:v2")
                if cached:
                    return jsonify(json.loads(cached))
            except Exception as e:
                logger.warning(f"Redis alerts cache read failed: {e}")
        # Try to use cached alerts if available and less than 5 minutes old
        with _alerts_lock:
            cached_alerts = getattr(get_weather_alerts, 'cached_alerts', None)
            cache_timestamp = getattr(get_weather_alerts, 'cache_timestamp', None)
        
        current_time = datetime.now(timezone.utc)
        with _alerts_lock:
            cache_seconds = getattr(get_weather_alerts, 'cache_seconds', 120)
        
        # Use cache if still fresh (1 min when Tornado Warning in cache, else 2 min so refresh picks up new warnings)
        if cached_alerts and cache_timestamp and (current_time - cache_timestamp).total_seconds() < cache_seconds:
            app.logger.info(f"Using cached weather alerts from {cache_timestamp.isoformat()}")
            return jsonify(cached_alerts)
            
        # Get current weather alerts from NOAA
        weather_url = "https://api.weather.gov/alerts/active"
        headers = {
            'User-Agent': USER_AGENT,
            'Accept': 'application/geo+json'
        }
        
        # Allow up to 8 seconds — NWS API slows significantly during active severe weather
        response = requests.get(weather_url, headers=headers, timeout=8)
        response.raise_for_status()
        weather_data = response.json()
        
        # Extract relevant alert information
        alerts = []
        if 'features' in weather_data and isinstance(weather_data['features'], list):
            for feature in weather_data['features']:
                properties = feature.get('properties', {})
                
                # Only include relevant alerts
                event_type = properties.get('event', '')
                if event_type in [
                    'Tornado Warning', 'Tornado Watch',
                    'Severe Thunderstorm Warning', 'Severe Thunderstorm Watch',
                    'Flash Flood Warning', 'Flash Flood Watch'
                ]:
                    # Extract alert information
                    alert = {
                        'id': properties.get('id', ''),
                        'event': event_type,
                        'headline': properties.get('headline', ''),
                        'description': properties.get('description', ''),
                        'instruction': properties.get('instruction', ''),
                        'severity': properties.get('severity', ''),
                        'urgency': properties.get('urgency', ''),
                        'area': properties.get('areaDesc', ''),
                        'sent': properties.get('sent', ''),
                        'effective': properties.get('effective', ''),
                        'expires': properties.get('expires', ''),
                        'status': properties.get('status', ''),
                        'nws_url': 'https://alerts.weather.gov/',
                    }
                    
                    # Extract polygon as [[lat, lon], ...] for Leaflet (GeoJSON is [lon, lat])
                    geometry = feature.get('geometry')
                    if geometry:
                        geo_type = geometry.get('type', '')
                        coords = geometry.get('coordinates', [])
                        ring = None
                        if geo_type == 'Polygon' and coords:
                            ring = coords[0]  # outer ring
                        elif geo_type == 'MultiPolygon' and coords:
                            # pick the largest ring
                            ring = max(coords, key=lambda p: len(p[0]))[0]
                        if ring:
                            alert['polygon'] = [[c[1], c[0]] for c in ring if len(c) >= 2]

                    # For Watch alerts (or any alert) without inline geometry, fall back to
                    # fetching county/zone boundaries and computing a convex hull.
                    if not alert.get('polygon'):
                        zone_urls = properties.get('affectedZones', [])
                        if zone_urls:
                            try:
                                hull = _zones_to_polygon(zone_urls, headers)
                                if hull:
                                    alert['polygon'] = hull
                            except Exception as _ze:
                                logger.debug(f"Zone polygon fetch failed for {event_type}: {_ze}")

                    alerts.append(alert)
        
        # Create response with successful status
        response_data = {
            'status': 'success',
            'count': len(alerts),
            'alerts': alerts,
            'timestamp': current_time.isoformat()
        }

        # Mobile push for new high-severity NWS alerts within 30 mi.
        # Only fire on Warning-class events (Watches cover huge areas and would
        # over-notify). Dedupe by alert id, with a 6-hour TTL on the seen-set
        # so the dictionary doesn't grow unbounded across uvicorn workers.
        try:
            _push_new_nws_alerts(alerts)
        except Exception as _alert_push_err:
            logger.debug("Expo NWS alert push failed: %s", _alert_push_err)

        # Cache: 1 minute when Tornado Warnings are active (so we don't miss new warnings), else 5 minutes
        has_tornado_warning = any(a.get('event') == 'Tornado Warning' for a in alerts)
        cache_seconds = 60 if has_tornado_warning else 120
        with _alerts_lock:
            get_weather_alerts.cached_alerts = response_data
            get_weather_alerts.cache_timestamp = current_time
            get_weather_alerts.cache_seconds = cache_seconds
        if redis_client:
            try:
                redis_client.set("calm:alerts:v2", json.dumps(response_data), ex=cache_seconds)
            except Exception as e:
                logger.warning(f"Redis alerts cache write failed: {e}")
        
        return jsonify(response_data)
        
    except requests.exceptions.Timeout:
        app.logger.warning("Timeout when fetching weather alerts from NWS API")

        # Only serve the stale cache if it actually had alerts — an empty stale
        # cache is useless as a fallback and may hide real active warnings.
        if cached_alerts and cache_timestamp and cached_alerts.get('count', 0) > 0:
            app.logger.info(f"Using stale cached weather alerts from {cache_timestamp.isoformat()} due to timeout")
            stale = dict(cached_alerts)
            stale['status'] = 'partial'
            stale['message'] = 'Using cached data due to connection timeout'
            return jsonify(stale)

        return jsonify({
            'status': 'timeout',
            'message': 'NWS API timed out — data may be delayed during active severe weather',
            'alerts': [],
            'count': 0,
            'timestamp': datetime.now(timezone.utc).isoformat()
        })

    except requests.exceptions.RequestException as e:
        app.logger.error(f"Network error fetching weather alerts: {e}")

        if cached_alerts and cache_timestamp and cached_alerts.get('count', 0) > 0:
            app.logger.info(f"Using stale cached weather alerts from {cache_timestamp.isoformat()} due to network error")
            stale = dict(cached_alerts)
            stale['status'] = 'partial'
            stale['message'] = 'Using cached data due to network error'
            return jsonify(stale)

        return jsonify({
            'status': 'error',
            'message': 'Network error connecting to NWS — no cached alerts available',
            'alerts': [],
            'count': 0,
            'timestamp': datetime.now(timezone.utc).isoformat()
        })

    except Exception as e:
        app.logger.error(f"Error fetching weather alerts: {e}")

        if cached_alerts and cache_timestamp and cached_alerts.get('count', 0) > 0:
            app.logger.info(f"Using stale cached weather alerts from {cache_timestamp.isoformat()} due to error: {e}")
            stale = dict(cached_alerts)
            stale['status'] = 'partial'
            stale['message'] = f'Using cached data due to error: {str(e)}'
            return jsonify(stale)

        return jsonify({
            'status': 'error',
            'message': 'Unexpected error in alerts service',
            'alerts': [],
            'count': 0,
            'timestamp': datetime.now(timezone.utc).isoformat()
        })

@app.route('/api/weather/alerts/refresh', methods=['POST'])
def refresh_weather_alerts():
    """Force-clear the alerts cache so the next GET fetches fresh data from NWS.

    Useful during active severe weather when the cache may be stale.
    Returns the freshly-fetched alert data immediately.
    """
    # Clear in-memory cache
    with _alerts_lock:
        get_weather_alerts.cached_alerts = None
        get_weather_alerts.cache_timestamp = None

    # Clear Redis cache if available
    rc = get_redis_client()
    if rc:
        try:
            rc.delete("calm:alerts:v2")
        except Exception as e:
            logger.warning(f"Redis alerts cache clear failed: {e}")

    logger.info("Alerts cache cleared by /api/weather/alerts/refresh")

    # Delegate to the normal fetch path (cache is now cold)
    return get_weather_alerts()


@app.route('/api/radar/analyze', methods=['POST'])
def analyze_radar_patterns():
    """Analyze radar data for mesocyclones and hook echoes.
    
    Expected JSON payload:
    {
        "reflectivity": [[...]], # 2D or 3D array of reflectivity data
        "velocity": [[...]], # 2D or 3D array of velocity data
        "spectrum_width": [[...]], # Optional 2D or 3D array of spectrum width data
        "timestamps": ["2023-06-01T12:00:00Z", ...] # Optional timestamps for each frame
    }
    
    Returns:
        JSON with detected patterns and their properties
    """
    try:
        data = request.get_json()
        
        if not data:
            return jsonify({"error": "No data provided"}), 400
            
        # Validate inputs
        if 'reflectivity' not in data or 'velocity' not in data:
            return jsonify({"error": "Missing required radar data fields"}), 400
            
        # Process radar data to detect patterns
        results = radar_processor.process_radar_data(data)
        
        # Enhance results with interpretation
        enhanced_results = {
            "patterns_detected": [],
            "risk_level": "none",
            "details": results
        }
        
        # Add detected patterns to the list
        if results['mesocyclone']['detected']:
            enhanced_results["patterns_detected"].append("mesocyclone")
            
        if results['hook_echo']['detected']:
            enhanced_results["patterns_detected"].append("hook_echo")
            
        # Determine overall risk level - LOWERED THRESHOLDS
        if results['mesocyclone']['detected'] and results['hook_echo']['detected']:
            # Both detected - highest risk
            if results['mesocyclone']['strength'] > 0.6 and results['hook_echo']['confidence'] > 0.6:  # Reduced from 0.7
                enhanced_results["risk_level"] = "extreme"
            else:
                enhanced_results["risk_level"] = "high"
        elif results['mesocyclone']['detected']:
            # Only mesocyclone detected - increased sensitivity
            if results['mesocyclone']['strength'] > 0.6:  # Reduced from 0.7
                enhanced_results["risk_level"] = "high"
            else:
                enhanced_results["risk_level"] = "moderate"
        elif results['hook_echo']['detected']:
            # Only hook echo detected - increased sensitivity
            if results['hook_echo']['confidence'] > 0.6:  # Reduced from 0.7
                enhanced_results["risk_level"] = "moderate"
            else:
                enhanced_results["risk_level"] = "low"
        else:
            # Add weak rotation detection - NEW
            if results['rotation_metrics']['max_rotation'] > 0.1:
                enhanced_results["patterns_detected"].append("weak_rotation")
                enhanced_results["risk_level"] = "low"
                
        # Add a human-readable summary
        pattern_text = " and ".join(enhanced_results["patterns_detected"])
        if pattern_text:
            enhanced_results["summary"] = f"Detected {pattern_text} - {enhanced_results['risk_level']} risk level"
        else:
            enhanced_results["summary"] = "No tornadic signatures detected"
            
        return jsonify(enhanced_results)
        
    except Exception as e:
        logger.error(f"Error analyzing radar patterns: {str(e)}")
        return jsonify({"error": str(e)}), 500

# --- SPC Convective Outlook proxy ---
_spc_outlook_cache = {}
_spc_outlook_lock = threading.Lock()
_SPC_OUTLOOK_TTL = 30 * 60  # 30 minutes

_SPC_OUTLOOK_URLS = {
    '1': 'https://www.spc.noaa.gov/products/outlook/day1otlk_cat.nolyr.geojson',
    '2': 'https://www.spc.noaa.gov/products/outlook/day2otlk_cat.nolyr.geojson',
    '3': 'https://www.spc.noaa.gov/products/outlook/day3otlk_cat.nolyr.geojson',
}

@app.route('/api/spc/outlook')
def spc_outlook():
    """Proxy SPC Day 1/2/3 categorical outlook GeoJSON with 30-min cache."""
    day = request.args.get('day', '1')
    if day not in _SPC_OUTLOOK_URLS:
        day = '1'
    now = time.time()
    with _spc_outlook_lock:
        cached = _spc_outlook_cache.get(day)
        if cached and (now - cached['ts']) < _SPC_OUTLOOK_TTL:
            return jsonify(cached['data'])
    try:
        resp = requests.get(
            _SPC_OUTLOOK_URLS[day],
            timeout=10,
            headers={'User-Agent': 'CALM-WeatherApp/1.0'}
        )
        resp.raise_for_status()
        data = resp.json()
        with _spc_outlook_lock:
            _spc_outlook_cache[day] = {'data': data, 'ts': now}
        return jsonify(data)
    except Exception as e:
        logger.error("SPC outlook fetch error (day %s): %s", day, e)
        with _spc_outlook_lock:
            stale = _spc_outlook_cache.get(day)
            if stale:
                return jsonify(stale['data'])
        return jsonify({'error': str(e)}), 502


@app.route('/api/internal/validate', methods=['POST'])
def internal_run_validation():
    """Internal endpoint: run prediction validation. Called by the worker container."""
    initialize_db()
    results = {}
    failed = 0
    for days_ago in (1, 2, 3):
        try:
            validate_predictions(days_ago=days_ago)
            results[f'day_{days_ago}'] = 'ok'
        except Exception as e:
            logger.exception("validation failed for days_ago=%s", days_ago)
            results[f'day_{days_ago}'] = f'error: {e}'
            failed += 1
    return jsonify({'status': 'error' if failed else 'ok', 'failed': failed, 'results': results})


@app.route('/api/internal/spc-fetch', methods=['POST'])
def internal_spc_fetch():
    """Internal endpoint: fetch SPC reports. Called by the worker container."""
    from datetime import datetime, timezone, timedelta
    initialize_db()
    now_utc = datetime.now(timezone.utc)
    results = {}
    failed = 0
    for delta in (1, 2, 3):
        date_str = (now_utc - timedelta(days=delta)).strftime('%Y-%m-%d')
        try:
            reports = get_nws_tornado_reports(date_str)
            results[date_str] = len(reports)
        except Exception as e:
            logger.exception("SPC fetch failed for %s", date_str)
            results[date_str] = f'error: {e}'
            failed += 1
    return jsonify({'status': 'error' if failed else 'ok', 'failed': failed, 'results': results})


@app.route('/api/internal/fp-cohort-refresh', methods=['POST'])
def internal_fp_cohort_refresh():
    """S0-4: refresh the tagged FP cohort table used by Sprint 4 retraining.

    Called daily by the worker. Incremental by default (only tags FPs not
    already in the cohort). Pass ?rebuild=1 to drop and repopulate from
    scratch -- useful after a validation-threshold change or a
    region-lookup update.

    Full schema in docs/FP-COHORT-SCHEMA.md.
    """
    from utils.fp_cohort import refresh_fp_cohort

    initialize_db()
    rebuild = request.args.get('rebuild', '').lower() in ('1', 'true', 'yes')

    conn = None
    try:
        conn = sqlite3.connect(DB_PATH)
        stats = refresh_fp_cohort(conn, incremental=not rebuild, rebuild=rebuild)
        return jsonify({'status': 'ok', 'rebuild': rebuild, 'stats': stats})
    except Exception as e:
        logger.exception("fp_cohort refresh failed")
        return jsonify({'status': 'error', 'error': str(e)}), 500
    finally:
        if conn:
            conn.close()


if __name__ == '__main__':
    if os.getenv('FLASK_USE_DEV_SERVER', '').lower() != 'true':
        raise SystemExit(
            "Refusing to start Flask dev server. Run via gunicorn/uvicorn, "
            "or set FLASK_USE_DEV_SERVER=true for local development only."
        )
    port = int(os.getenv('PORT', 5000))
    debug = os.getenv('FLASK_DEBUG', 'False').lower() == 'true'
    start_prediction_cache_warmer()
    start_scheduled_retrain()
    start_hrrr_overlay_prefetch()
    app.run(host='0.0.0.0', port=port, debug=debug)
