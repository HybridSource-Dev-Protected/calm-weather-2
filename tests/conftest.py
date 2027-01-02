import os
import sqlite3
import sys
import tempfile

import pytest

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
if ROOT not in sys.path:
    sys.path.insert(0, ROOT)

# ── Redirect DB_PATH before ANY test module is imported ──────────────────────
# This has to happen at conftest *import* time, not inside a fixture.
#
# app.py and blueprints/preview_bp.py both bind
#     DB_PATH = os.getenv("DB_PATH", "tornado_predictions.db")
# once, at import. pytest imports every test module during collection, which is
# before the first fixture runs, so a module-level `import app` in any test file
# (tests/test_fast_warning_scan.py does exactly that) used to bind DB_PATH to
# the *production* database. Setting the environment variable from a fixture
# afterwards changed nothing, because the module object already held the real
# path — and any test reaching for `app_module.DB_PATH` then read and wrote the
# live database. On 2026-09-12 that emptied spc_reports and
# nws_tornado_warnings on the production host.
#
# conftest.py is imported before test modules are collected, so setting it here
# is early enough for every import path.
_TEST_DB_FD, TEST_DB_PATH = tempfile.mkstemp(suffix=".db", prefix="calm-test-")
os.close(_TEST_DB_FD)
os.environ["DB_PATH"] = TEST_DB_PATH
# Tests must never talk to a real Redis either.
os.environ.pop("REDIS_URL", None)

# The production database, only ever used here as something to compare against.
PROD_DB_PATH = os.path.join(ROOT, "tornado_predictions.db")


def _same_file(a, b):
    try:
        return os.path.exists(a) and os.path.exists(b) and os.path.samefile(a, b)
    except OSError:
        return False


def _assert_not_production(path, what):
    """Abort the run rather than let a test touch the live database."""
    if not path:
        pytest.exit(f"{what} is empty — refusing to run tests", returncode=3)
    if os.path.abspath(path) == os.path.abspath(PROD_DB_PATH) or _same_file(path, PROD_DB_PATH):
        pytest.exit(
            f"REFUSING TO RUN: {what} points at the production database\n"
            f"  {path}\n"
            f"Tests in this suite delete rows. Run them with DB_PATH set to a\n"
            f"temporary file, or fix whatever rebound it.",
            returncode=3,
        )
    if os.path.abspath(path) != os.path.abspath(TEST_DB_PATH):
        pytest.exit(
            f"REFUSING TO RUN: {what} is neither the session temp database nor\n"
            f"a recognised test path:\n  {path}\nexpected: {TEST_DB_PATH}",
            returncode=3,
        )


def pytest_collection_finish(session):
    """Last checkpoint before any test body runs."""
    _assert_not_production(os.environ.get("DB_PATH"), "os.environ['DB_PATH']")


@pytest.fixture(scope="session")
def _test_db():
    """The temporary SQLite database file for the test session."""
    yield TEST_DB_PATH
    for suffix in ("", "-wal", "-shm"):
        try:
            os.unlink(TEST_DB_PATH + suffix)
        except OSError:
            pass


@pytest.fixture(scope="session")
def flask_app(_test_db):
    """Import and configure the Flask app against the test database."""
    os.environ["DB_PATH"] = _test_db

    from app import app, initialize_db
    import app as app_module

    # Belt and braces: if app (or the preview blueprint) was imported during
    # collection, its module-level DB_PATH is already bound. Rebind it.
    app_module.DB_PATH = _test_db
    try:
        from blueprints import preview_bp as _preview_bp
        _preview_bp.DB_PATH = _test_db
    except Exception:
        pass

    _assert_not_production(app_module.DB_PATH, "app.DB_PATH")

    initialize_db()
    app.config["TESTING"] = True
    return app


@pytest.fixture(scope="session")
def client(flask_app):
    """Return a Flask test client."""
    with flask_app.test_client() as c:
        yield c


@pytest.fixture
def assert_test_db():
    """Guard for any test that writes directly to a database.

    Destructive tests should take this fixture and call it with the path they
    are about to open:

        def test_x(assert_test_db):
            import app as app_module
            assert_test_db(app_module.DB_PATH)
    """
    def _check(path):
        _assert_not_production(path, "database path under test")
        return path
    return _check


def seeded_connection(path):
    """Open `path`, creating the tables a destructive test needs if absent."""
    _assert_not_production(path, "database path under test")
    return sqlite3.connect(path)


@pytest.fixture(autouse=True)
def _fresh_l3_interp_cache():
    """Radar tests reuse the same fake bytes for different scans."""
    from utils.nexrad_fetcher import clear_l3_interp_cache
    clear_l3_interp_cache()
    yield
    clear_l3_interp_cache()
