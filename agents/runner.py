"""
Runner for parallel I/O and background tasks.
Uses ThreadPoolExecutor for parallel modal data (NEXRAD, sounding, hodograph, indices)
and a daemon thread for the prediction cache warmer so the web server stays responsive.
"""
import logging
from concurrent.futures import ThreadPoolExecutor, as_completed

logger = logging.getLogger(__name__)

# Shared executor for parallel panel builds (max 4 concurrent)
_executor = ThreadPoolExecutor(max_workers=4, thread_name_prefix="calm_agent")


def run_parallel(tasks, timeout=None):
    """
    Run callables in parallel and return results in the same order as tasks.
    Each task is a callable that takes no arguments (e.g. lambda: build_nexrad(lat, lon)).
    Returns a list of results; exceptions are caught and returned as None for that slot.
    """
    if not tasks:
        return []
    results = [None] * len(tasks)
    future_to_idx = {_executor.submit(_safe_call, t): i for i, t in enumerate(tasks)}
    try:
        for future in as_completed(future_to_idx, timeout=timeout):
            idx = future_to_idx[future]
            try:
                results[idx] = future.result()
            except Exception as e:
                logger.warning("Agent task %s failed: %s", idx, e)
                results[idx] = None
    except Exception as e:
        logger.warning("run_parallel failed: %s", e)
    return results


def _safe_call(fn):
    """Run fn(); if it raises, we let it propagate so the future holds the exception."""
    return fn()


def run_background(target, *args, **kwargs):
    """
    Run target(*args, **kwargs) in a daemon thread so the main process stays responsive.
    Use for the prediction cache warmer or other long-running, non-blocking work.
    """
    import threading
    thread = threading.Thread(target=target, args=args, kwargs=kwargs, daemon=True)
    thread.start()
    logger.info("Started background task %s", getattr(target, "__name__", target))
