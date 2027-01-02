"""Lightweight prediction worker.

Calls the Flask app via HTTP so this process never imports TensorFlow,
keeping worker RAM usage from ~4 GB down to ~50 MB.
"""
import json
import logging
import os
import time

import requests

logging.basicConfig(level=logging.INFO, format='%(asctime)s %(levelname)s %(name)s: %(message)s')
logger = logging.getLogger("prediction_worker")

APP_BASE = os.getenv("APP_BASE_URL", "http://app:5000")


def _get(path, timeout=600, params=None):
    url = f"{APP_BASE}{path}"
    try:
        r = requests.get(url, timeout=timeout, params=params)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        logger.error("GET %s failed: %s", path, e)
        return None


def _post(path, timeout=30):
    url = f"{APP_BASE}{path}"
    try:
        r = requests.post(url, timeout=timeout)
        r.raise_for_status()
        return r.json()
    except Exception as e:
        logger.error("POST %s failed: %s", path, e)
        return None


def _log_job(tag, result, summary):
    """Log a job as Done only when the app says it worked."""
    if not result:
        return  # _post already logged the HTTP failure
    if result.get("status") == "ok":
        logger.info("[%s] Done: %s", tag, summary)
    else:
        logger.error("[%s] FAILED: %s", tag, result)


def _refresh_predictions(redis_ttl: int):
    logger.info("[PREDICTIONS] Requesting scan...")
    data = _get("/api/tornado/predictions", timeout=600, params={"batch": "all"})
    if not data or data.get("status") not in ("success", "processing"):
        logger.warning("[PREDICTIONS] Unexpected response: %s", data.get("status") if data else "no data")
        return 0
    count = len(data.get("predictions", []))
    logger.info("[PREDICTIONS] Done: %d active", count)
    return count


def _refresh_alerts():
    logger.info("[ALERTS] Refreshing...")
    data = _get("/api/weather/alerts", timeout=30)
    count = len(data.get("alerts", [])) if data else 0
    if data:
        logger.info("[ALERTS] Done: %d active", count)
    return count


def _run_validation():
    logger.info("[VALIDATION] Running...")
    result = _post("/api/internal/validate", timeout=120)
    _log_job("VALIDATION", result, (result or {}).get("results"))


def _run_spc_fetch():
    logger.info("[SPC-FETCH] Running...")
    result = _post("/api/internal/spc-fetch", timeout=60)
    _log_job("SPC-FETCH", result, f"reports by day {(result or {}).get('results')}")


def _run_fp_cohort_refresh():
    """S0-4: refresh the tagged FP cohort table used by Sprint 4 retraining."""
    logger.info("[FP-COHORT] Refreshing...")
    result = _post("/api/internal/fp-cohort-refresh", timeout=120)
    s = (result or {}).get("stats", {})
    _log_job("FP-COHORT", result, f"inserted={s.get('inserted')} total={s.get('total_in_cohort')}")


def _wait_for_app(max_wait: int = 120):
    """Block until Flask is ready (health check passes)."""
    start = time.time()
    while time.time() - start < max_wait:
        try:
            r = requests.get(f"{APP_BASE}/health", timeout=5)
            if r.status_code == 200:
                logger.info("[STARTUP] Flask app ready")
                return True
        except Exception:
            pass
        logger.info("[STARTUP] Waiting for Flask app...")
        time.sleep(5)
    logger.error("[STARTUP] Flask app did not become ready within %ds", max_wait)
    return False


def main():
    interval         = int(os.getenv("WORKER_REFRESH_SECONDS",       "300"))
    redis_ttl        = int(os.getenv("PREDICTIONS_CACHE_TTL_SECONDS", "300"))
    validation_every = int(os.getenv("VALIDATION_INTERVAL_SECONDS",   "3600"))
    spc_fetch_every  = int(os.getenv("SPC_FETCH_INTERVAL_SECONDS",    "21600"))
    # S0-4: FP cohort refresh runs once per day by default. Feeds Sprint 4
    # retraining with hard negatives. Incremental — cheap to run more often.
    fp_cohort_every  = int(os.getenv("FP_COHORT_INTERVAL_SECONDS",    "86400"))

    if not _wait_for_app():
        return

    last_validation = 0.0
    last_spc_fetch  = 0.0
    last_fp_cohort  = 0.0
    _cycle = 0

    while True:
        now = time.time()
        _cycle += 1
        _t0 = time.monotonic()
        logger.info("[CYCLE %d] ── Start ──────────────────────────", _cycle)

        try:
            _refresh_predictions(redis_ttl)
            _refresh_alerts()
        except Exception as e:
            logger.error("[CYCLE %d] Refresh failed: %s", _cycle, e)

        if now - last_spc_fetch >= spc_fetch_every:
            _run_spc_fetch()
            last_spc_fetch = now

        if now - last_validation >= validation_every:
            _run_validation()
            last_validation = now

        # FP cohort refresh runs AFTER validation so newly-tagged FPs land
        # in the cohort on the same worker cycle instead of a day later.
        if now - last_fp_cohort >= fp_cohort_every:
            _run_fp_cohort_refresh()
            last_fp_cohort = now

        logger.info("[CYCLE %d] ── Done  | %.0fs | next in %ds ──", _cycle, time.monotonic() - _t0, interval)
        open("/tmp/worker_heartbeat", "w").close()
        time.sleep(interval)


if __name__ == "__main__":
    main()
