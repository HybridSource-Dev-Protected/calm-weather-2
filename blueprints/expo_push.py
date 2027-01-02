"""
blueprints/expo_push.py

Expo Push Notifications support for the CALM mobile app (React Native / Expo).

This is a parallel path to the existing Web Push (VAPID) infrastructure in
preview_bp.py. The mobile app cannot use Web Push directly — Expo phones
register an `ExponentPushToken[...]` with Expo's push service, and we
deliver via a JSON POST to https://exp.host/--/api/v2/push/send.

Routes:
  GET  /api/push/expo/health         → diagnostic ping
  POST /api/push/expo/register       → store token + last lat/lon + device_id
  POST /api/push/expo/locate         → update last known lat/lon for a token
  POST /api/push/expo/unregister     → remove a token (e.g. on sign-out)

Public functions (called from app.py when new predictions/alerts persist):
  send_expo_push_for_prediction(prediction: dict) -> int
  send_expo_push_for_alert(alert: dict) -> int

Both apply the 30-mile proximity filter against the token's last known
location. Tokens with no location yet are skipped (opt-in-safe — we don't
spam every user every time a single warning fires anywhere in CONUS).
The CALM_PUSH_ENABLED env var gates dispatch (same kill-switch as Web Push).
"""

from __future__ import annotations

import os
import re
import math
import json
import time
import sqlite3
import logging
import threading
import contextlib
from typing import Iterable

import requests
from flask import Blueprint, jsonify, request

logger = logging.getLogger(__name__)

expo_push_bp = Blueprint("expo_push", __name__)

DB_PATH = os.getenv("DB_PATH", "tornado_predictions.db")
EXPO_PUSH_URL = os.getenv("EXPO_PUSH_URL", "https://exp.host/--/api/v2/push/send")
EXPO_ACCESS_TOKEN = os.getenv("EXPO_ACCESS_TOKEN", "").strip()  # optional, only if enhanced security is on
PROXIMITY_RADIUS_MI = 30.0
EXPO_PUSH_ENABLED = os.getenv("CALM_PUSH_ENABLED", "0").strip().lower() in {"1", "true", "yes"}

_EXPO_TOKEN_RE = re.compile(r"^Expo(?:nent)?PushToken\[[A-Za-z0-9_\-]+\]$")
_db_init_lock = threading.Lock()
_db_initialized = False


# ── DB ────────────────────────────────────────────────────────────────────────


def _conn() -> sqlite3.Connection:
    conn = sqlite3.connect(DB_PATH)
    conn.row_factory = sqlite3.Row
    return conn


def _ensure_tables() -> None:
    """Create the expo_push_tokens table if it doesn't exist. Idempotent."""
    global _db_initialized
    if _db_initialized:
        return
    with _db_init_lock:
        if _db_initialized:
            return
        try:
            with contextlib.closing(_conn()) as c:
                c.execute(
                    """
                    CREATE TABLE IF NOT EXISTS expo_push_tokens (
                        token        TEXT PRIMARY KEY,
                        device_id    TEXT,
                        platform     TEXT,
                        lat          REAL,
                        lon          REAL,
                        created_at   TEXT DEFAULT CURRENT_TIMESTAMP,
                        updated_at   TEXT DEFAULT CURRENT_TIMESTAMP,
                        last_seen_at TEXT DEFAULT CURRENT_TIMESTAMP
                    )
                    """
                )
                c.execute(
                    "CREATE INDEX IF NOT EXISTS idx_expo_push_device "
                    "ON expo_push_tokens(device_id)"
                )
                c.commit()
            _db_initialized = True
        except Exception as e:
            logger.warning("expo_push table init failed: %s", e)


# ── Validation ────────────────────────────────────────────────────────────────


def _is_valid_token(token: str) -> bool:
    return isinstance(token, str) and bool(_EXPO_TOKEN_RE.match(token)) and len(token) <= 256


def _coerce_latlon(lat, lon):
    try:
        lat_f = float(lat)
        lon_f = float(lon)
    except (TypeError, ValueError):
        return None
    if not (-90.0 <= lat_f <= 90.0):
        return None
    if not (-180.0 <= lon_f <= 180.0):
        return None
    return (lat_f, lon_f)


# ── Endpoints ─────────────────────────────────────────────────────────────────


@expo_push_bp.route("/api/push/expo/health", methods=["GET"])
def expo_health():
    _ensure_tables()
    try:
        with contextlib.closing(_conn()) as c:
            row = c.execute("SELECT COUNT(*) AS n FROM expo_push_tokens").fetchone()
            count = int(row["n"] or 0)
    except Exception:
        count = -1
    return jsonify(
        {
            "ok": True,
            "enabled": EXPO_PUSH_ENABLED,
            "registered_tokens": count,
            "radius_mi": PROXIMITY_RADIUS_MI,
        }
    )


@expo_push_bp.route("/api/push/expo/register", methods=["POST"])
def expo_register():
    _ensure_tables()
    body = request.get_json(silent=True) or {}
    token = body.get("token") or ""
    device_id = (body.get("device_id") or "")[:128] or None
    platform = (body.get("platform") or "")[:16] or None
    lat = body.get("lat")
    lon = body.get("lon")

    if not _is_valid_token(token):
        return jsonify({"ok": False, "error": "invalid token"}), 400

    coord = _coerce_latlon(lat, lon) if lat is not None and lon is not None else None
    lat_f, lon_f = coord if coord else (None, None)

    try:
        with contextlib.closing(_conn()) as c:
            c.execute(
                """
                INSERT INTO expo_push_tokens (token, device_id, platform, lat, lon)
                VALUES (?, ?, ?, ?, ?)
                ON CONFLICT(token) DO UPDATE SET
                    device_id    = COALESCE(excluded.device_id, expo_push_tokens.device_id),
                    platform     = COALESCE(excluded.platform,  expo_push_tokens.platform),
                    lat          = COALESCE(excluded.lat,       expo_push_tokens.lat),
                    lon          = COALESCE(excluded.lon,       expo_push_tokens.lon),
                    updated_at   = CURRENT_TIMESTAMP,
                    last_seen_at = CURRENT_TIMESTAMP
                """,
                (token, device_id, platform, lat_f, lon_f),
            )
            c.commit()
    except Exception as e:
        logger.error("expo_register error: %s", e)
        return jsonify({"ok": False, "error": "internal error"}), 500

    return jsonify({"ok": True, "radius_mi": PROXIMITY_RADIUS_MI})


@expo_push_bp.route("/api/push/expo/locate", methods=["POST"])
def expo_locate():
    _ensure_tables()
    body = request.get_json(silent=True) or {}
    token = body.get("token") or ""
    coord = _coerce_latlon(body.get("lat"), body.get("lon"))

    if not _is_valid_token(token):
        return jsonify({"ok": False, "error": "invalid token"}), 400
    if not coord:
        return jsonify({"ok": False, "error": "lat/lon out of range"}), 400

    lat_f, lon_f = coord
    try:
        with contextlib.closing(_conn()) as c:
            row = c.execute(
                "UPDATE expo_push_tokens "
                "SET lat = ?, lon = ?, updated_at = CURRENT_TIMESTAMP, last_seen_at = CURRENT_TIMESTAMP "
                "WHERE token = ?",
                (lat_f, lon_f, token),
            )
            c.commit()
            if row.rowcount == 0:
                # Token isn't registered yet — register it implicitly so the
                # client doesn't have to do a separate register-then-locate
                # round-trip.
                c.execute(
                    "INSERT OR IGNORE INTO expo_push_tokens (token, lat, lon) VALUES (?, ?, ?)",
                    (token, lat_f, lon_f),
                )
                c.commit()
    except Exception as e:
        logger.warning("expo_locate update failed: %s", e)
        return jsonify({"ok": False}), 500

    return jsonify({"ok": True})


@expo_push_bp.route("/api/push/expo/unregister", methods=["POST"])
def expo_unregister():
    _ensure_tables()
    body = request.get_json(silent=True) or {}
    token = body.get("token") or ""
    if not _is_valid_token(token):
        return jsonify({"ok": True})
    try:
        with contextlib.closing(_conn()) as c:
            c.execute("DELETE FROM expo_push_tokens WHERE token = ?", (token,))
            c.commit()
    except Exception:
        pass
    return jsonify({"ok": True})


# ── Distance ──────────────────────────────────────────────────────────────────


def _miles_between(lat1: float, lon1: float, lat2: float, lon2: float) -> float:
    """Great-circle distance in miles."""
    earth_km = 6371.0088
    miles_per_km = 0.621371
    a_lat = math.radians(lat1)
    b_lat = math.radians(lat2)
    d_lat = math.radians(lat2 - lat1)
    d_lon = math.radians(lon2 - lon1)
    h = math.sin(d_lat / 2) ** 2 + math.cos(a_lat) * math.cos(b_lat) * math.sin(d_lon / 2) ** 2
    return earth_km * 2 * math.atan2(math.sqrt(h), math.sqrt(1 - h)) * miles_per_km


def _nearby_tokens(target_lat: float, target_lon: float) -> list[dict]:
    """Return rows {token, lat, lon, distance_mi} within PROXIMITY_RADIUS_MI."""
    if target_lat is None or target_lon is None:
        return []
    try:
        with contextlib.closing(_conn()) as c:
            rows = c.execute(
                "SELECT token, lat, lon FROM expo_push_tokens "
                "WHERE lat IS NOT NULL AND lon IS NOT NULL"
            ).fetchall()
    except Exception as e:
        logger.warning("expo nearby tokens query failed: %s", e)
        return []

    nearby = []
    for r in rows:
        try:
            d = _miles_between(target_lat, target_lon, r["lat"], r["lon"])
        except Exception:
            continue
        if d <= PROXIMITY_RADIUS_MI:
            nearby.append({"token": r["token"], "lat": r["lat"], "lon": r["lon"], "distance_mi": d})
    return nearby


# ── Dispatch ──────────────────────────────────────────────────────────────────


def _post_to_expo(messages: list[dict]) -> list[dict]:
    """POST a batch of up to 100 messages to the Expo push API. Returns tickets."""
    if not messages:
        return []
    headers = {
        "Accept": "application/json",
        "Accept-Encoding": "gzip, deflate",
        "Content-Type": "application/json",
    }
    if EXPO_ACCESS_TOKEN:
        headers["Authorization"] = f"Bearer {EXPO_ACCESS_TOKEN}"

    try:
        resp = requests.post(EXPO_PUSH_URL, headers=headers, json=messages, timeout=10)
        resp.raise_for_status()
        return (resp.json() or {}).get("data") or []
    except Exception as e:
        logger.warning("Expo push POST failed: %s", e)
        return []


def _prune_dead_tokens(tickets: list[dict], tokens_in_order: list[str]) -> None:
    """Delete tokens whose ticket reports DeviceNotRegistered."""
    dead: list[str] = []
    for ticket, tok in zip(tickets, tokens_in_order):
        if not isinstance(ticket, dict):
            continue
        if ticket.get("status") == "error":
            err = ((ticket.get("details") or {}).get("error") or "").lower()
            if err in {"devicenotregistered", "invalidcredentials"}:
                dead.append(tok)

    if not dead:
        return
    try:
        with contextlib.closing(_conn()) as c:
            c.executemany("DELETE FROM expo_push_tokens WHERE token = ?", [(t,) for t in dead])
            c.commit()
        logger.info("expo_push: pruned %d dead tokens", len(dead))
    except Exception:
        pass


def _dispatch(messages: list[dict], tokens_in_order: list[str]) -> int:
    """Send in batches of 100 (Expo's documented limit). Returns count sent."""
    sent = 0
    for i in range(0, len(messages), 100):
        chunk = messages[i : i + 100]
        chunk_tokens = tokens_in_order[i : i + 100]
        tickets = _post_to_expo(chunk)
        sent += len(chunk)
        _prune_dead_tokens(tickets, chunk_tokens)
    return sent


# ── Public dispatchers ────────────────────────────────────────────────────────


def send_expo_push_for_prediction(prediction: dict) -> int:
    """Push notify Expo subscribers within 30 mi of a CALM prediction.

    Returns the number of messages dispatched. Safe to call from any thread —
    all I/O is short, blocking, and per-batch error-handled.
    """
    if not EXPO_PUSH_ENABLED:
        return 0
    _ensure_tables()
    lat = prediction.get("lat")
    lon = prediction.get("lon")
    if lat is None or lon is None:
        return 0

    nearby = _nearby_tokens(float(lat), float(lon))
    if not nearby:
        return 0

    pct = (
        prediction.get("calm_probability_percent")
        or prediction.get("formation_chance")
        or int(round((prediction.get("tornado_probability") or 0) * 100))
    )
    if not pct or pct < 60:
        logger.debug("Push suppressed: pct=%s < 60 threshold", pct)
        return 0
    location = (
        prediction.get("location")
        or prediction.get("where")
        or prediction.get("nearest_city")
        or "near your location"
    )
    risk = (prediction.get("risk_level") or "").lower()
    title = "CALM · Extreme risk estimate nearby" if risk == "extreme" else "CALM · Elevated tornado risk nearby"

    messages: list[dict] = []
    tokens_in_order: list[str] = []
    for n in nearby:
        body = (
            f"CALM risk estimate: {int(round(pct))}% · {location} "
            f"(~{int(round(n['distance_mi']))} mi)"
        )
        messages.append(
            {
                "to": n["token"],
                "title": title,
                "body": body,
                "sound": "default",
                "priority": "high",
                "channelId": "calm-proximity-alerts",
                "data": {
                    "type": "prediction",
                    "id": prediction.get("id"),
                    "lat": lat,
                    "lon": lon,
                    "distance_mi": round(n["distance_mi"], 1),
                },
            }
        )
        tokens_in_order.append(n["token"])

    return _dispatch(messages, tokens_in_order)


def send_expo_push_for_alert(alert: dict) -> int:
    """Push notify Expo subscribers within 30 mi of an NWS alert.

    Accepts the same alert dict shape returned by /api/weather/alerts —
    in particular `centroid_lat`/`centroid_lon` if present, otherwise
    a `polygon` (list of [lat, lon] pairs) we can centroid ourselves.
    """
    if not EXPO_PUSH_ENABLED:
        return 0
    _ensure_tables()

    lat = alert.get("centroid_lat")
    lon = alert.get("centroid_lon")
    if lat is None or lon is None:
        # Try to derive a rough centroid from the polygon
        polygon = alert.get("polygon") or []
        pts = [
            (float(p[0]), float(p[1]))
            for p in polygon
            if isinstance(p, (list, tuple)) and len(p) >= 2
        ]
        if pts:
            lat = sum(p[0] for p in pts) / len(pts)
            lon = sum(p[1] for p in pts) / len(pts)
    if lat is None or lon is None:
        return 0

    nearby = _nearby_tokens(float(lat), float(lon))
    if not nearby:
        return 0

    event = alert.get("event") or alert.get("label") or "NWS Alert"
    area = alert.get("area_desc") or alert.get("area") or alert.get("where") or "your area"
    title = f"{event} nearby"

    messages: list[dict] = []
    tokens_in_order: list[str] = []
    for n in nearby:
        body = f"NWS {event} within ~{int(round(n['distance_mi']))} mi · {area}"
        messages.append(
            {
                "to": n["token"],
                "title": title,
                "body": body,
                "sound": "default",
                "priority": "high",
                "channelId": "calm-proximity-alerts",
                "data": {
                    "type": "alert",
                    "id": alert.get("id"),
                    "event": event,
                    "lat": lat,
                    "lon": lon,
                    "distance_mi": round(n["distance_mi"], 1),
                },
            }
        )
        tokens_in_order.append(n["token"])

    return _dispatch(messages, tokens_in_order)
