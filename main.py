"""
CALM Tornado Predictions - FastAPI entrypoint.
Serves the existing Flask app via a2wsgi so all routes and logic remain unchanged.
Run with: uvicorn main:app --host 0.0.0.0 --port 5000
"""
import asyncio
import os
import queue
import time
from contextlib import asynccontextmanager

from a2wsgi import WSGIMiddleware
from fastapi import FastAPI
from fastapi.responses import JSONResponse, StreamingResponse

# Import the Flask app and startup hook from the existing app module
from app import (
    _sse_clients,
    _sse_lock,
    app as flask_app,
    get_platt_health_status,
    get_scan_health_status,
    get_tornet_health_status,
    start_prediction_cache_warmer,
)
from agents import run_background
from utils.version import VERSION

@asynccontextmanager
async def _lifespan(_app):
    startup()
    yield


app = FastAPI(
    lifespan=_lifespan,
    title="CALM Tornado Predictions",
    description="Tornado and severe weather prediction API",
    version=VERSION,
)


@app.get("/health")
async def health():
    """Lightweight async health check — never blocked by WSGI thread pool or scan GIL contention."""
    return JSONResponse({"status": "ok", "version": VERSION})


@app.get("/healthz")
async def healthz():
    """Operator health payload with calibration and scan badges."""
    platt = get_platt_health_status()
    scan = get_scan_health_status()
    tornet = get_tornet_health_status()
    badges = []
    if platt.get("badge"):
        badges.append(platt["badge"])
    if scan.get("scan_in_progress"):
        badges.append("Scan running")
    if not tornet.get("loaded"):
        badges.append("TorNet unavailable")
    return JSONResponse({
        "status": "ok",
        "version": VERSION,
        "badges": badges,
        "checks": {"platt": platt, "scan": scan, "tornet": tornet},
    })


MAX_STREAM_CLIENTS = int(os.getenv("MAX_STREAM_CLIENTS", "500"))
STREAM_HEARTBEAT_SECONDS = 30


async def _stream_events(q):
    try:
        yield "event: connected\ndata: {}\n\n"
        last = time.monotonic()
        while True:
            try:
                yield q.get_nowait()
                last = time.monotonic()
            except queue.Empty:
                if time.monotonic() - last >= STREAM_HEARTBEAT_SECONDS:
                    yield ": heartbeat\n\n"
                    last = time.monotonic()
                await asyncio.sleep(1)
    finally:
        with _sse_lock:
            if q in _sse_clients:
                _sse_clients.remove(q)


@app.get("/api/tornado/stream")
async def prediction_stream():
    """Live HIGH/EXTREME predictions (Server-Sent Events).

    Replaces the Flask route of the same path. Under WSGI a closed connection was
    never noticed, so each one held a server thread forever, and a few dozen
    page visits were enough to hang the whole site.
    """
    q = queue.Queue(maxsize=50)
    with _sse_lock:
        if len(_sse_clients) >= MAX_STREAM_CLIENTS:
            return JSONResponse({"error": "Too many live connections"}, status_code=503)
        _sse_clients.append(q)
    return StreamingResponse(
        _stream_events(q),
        media_type="text/event-stream",
        headers={"Cache-Control": "no-cache", "X-Accel-Buffering": "no"},
    )


# Deployment epoch: used to detect locks written by a previous container instance.
# All workers in THIS deployment share the same epoch (set at import time on worker 0,
# then read by workers 1-3).  Any lock whose stored value is NOT from this epoch is stale.
import time as _startup_time
_DEPLOY_EPOCH = str(int(_startup_time.time()))


def startup():
    """Clear scan locks left over from a PREVIOUS container deployment, then start warmers.

    The lock value stored by _run_prediction_scan() is the worker PID.  We can't tell
    from the PID alone whether it belongs to this deployment.  Instead we write a
    per-deployment epoch key (calm:deploy_epoch) once and only delete the scan lock if
    the epoch doesn't match — meaning the lock was acquired by an earlier container.

    This avoids the previous race where every worker's startup hook deleted the lock that
    the previous worker's warmer had just acquired, causing all 4 workers to scan in parallel.
    """
    import logging as _log
    _logger = _log.getLogger(__name__)
    try:
        from app import get_redis_client
        rc = get_redis_client()
        if rc:
            # Write our deployment epoch only if it's not already set (first worker wins).
            rc.set("calm:deploy_epoch", _DEPLOY_EPOCH, nx=True, ex=3600)
            stored_epoch = rc.get("calm:deploy_epoch")
            # If the stored epoch differs from ours, the lock is from a previous container.
            if stored_epoch and stored_epoch != _DEPLOY_EPOCH:
                deleted = rc.delete("calm:scan_lock", "calm:scan_in_progress")
                if deleted:
                    _logger.info(
                        "Startup: cleared %d stale scan lock(s) from previous deployment "
                        "(prev_epoch=%s current=%s)", deleted, stored_epoch, _DEPLOY_EPOCH
                    )
                # Overwrite epoch now that the stale lock is gone
                rc.set("calm:deploy_epoch", _DEPLOY_EPOCH, ex=3600)
    except Exception:
        pass
    if os.getenv("START_APP_WARMER", "false").strip().lower() == "true":
        run_background(start_prediction_cache_warmer)


# Mount the Flask application at the root so all existing routes work unchanged.
# NOTE: This must come AFTER any FastAPI routes so FastAPI routes take precedence.
# Radar and sounding requests can block for many seconds on upstream APIs, so the
# pool is larger than a2wsgi's default of 10.
app.mount("/", WSGIMiddleware(flask_app, workers=int(os.getenv("WSGI_THREADS", "64"))))


if __name__ == "__main__":
    import uvicorn
    port = int(os.getenv("PORT", 5000))
    uvicorn.run(
        "main:app",
        host="0.0.0.0",
        port=port,
        reload=os.getenv("FLASK_DEBUG", "false").lower() == "true",
    )
