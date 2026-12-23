"""
E2E test infrastructure.

Uses httpx.AsyncClient + ASGITransport — no running server needed.
The FastAPI app is loaded in-process with DATABASE_URL pointed at
`ai_trust_test` so dev data is never touched.

Requires:
  - Docker Compose Postgres running on localhost:5432
  - POSTGRES_USER / POSTGRES_PASSWORD env vars (defaults: postgres/postgres)

The suite auto-skips if Postgres is not reachable.
"""

from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

import psycopg2
import pytest
import pytest_asyncio
import httpx

# Must be set before any app import — openfga_client reads OPENFGA_URL lazily
# but the module-level store-ID resolution would still fail without it.
os.environ.setdefault("OPENFGA_URL", "http://localhost:8080")
os.environ.setdefault("OPENFGA_STORE_ID", "test-store-id")
os.environ.setdefault("ENABLE_BATCH_IMPORT", "true")

os.environ.setdefault("USERS_BACKEND_URL", "http://users-backend:8008")

_PG_USER = os.environ.get("POSTGRES_USER", "postgres")
_PG_PASSWORD = os.environ.get("POSTGRES_PASSWORD", "postgres")
_PG_HOST = "localhost"
_PG_PORT = 5432
_TEST_DB = "ai_trust_test"
_TEST_DATABASE_URL = (
    f"postgresql+asyncpg://{_PG_USER}:{_PG_PASSWORD}@{_PG_HOST}:{_PG_PORT}/{_TEST_DB}"
)
# Set DATABASE_URL at module level so ai_trust_persistence can be imported
# during test collection (it reads this env var on import, before e2e_setup runs).
os.environ.setdefault("DATABASE_URL", _TEST_DATABASE_URL)
_ALEMBIC_INI = Path(__file__).parents[4] / "libs" / "persistence" / "alembic.ini"


def _pg_reachable() -> bool:
    try:
        conn = psycopg2.connect(
            host=_PG_HOST,
            port=_PG_PORT,
            user=_PG_USER,
            password=_PG_PASSWORD,
            dbname="postgres",
            connect_timeout=3,
        )
        conn.close()
        return True
    except Exception:
        return False


def _ensure_test_db() -> None:
    conn = psycopg2.connect(
        host=_PG_HOST,
        port=_PG_PORT,
        user=_PG_USER,
        password=_PG_PASSWORD,
        dbname="postgres",
    )
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("SELECT 1 FROM pg_database WHERE datname = %s", (_TEST_DB,))
    if not cur.fetchone():
        cur.execute(f'CREATE DATABASE "{_TEST_DB}"')
    cur.close()
    conn.close()


def _run_migrations() -> None:
    # Invoke alembic as `python -m alembic` via the running interpreter rather
    # than the console-script entry point: the venv's alembic.exe launcher is not
    # present on every OS/venv layout (and is blocked by some Windows exec
    # policies), whereas `-m` works anywhere the package is installed.
    subprocess.run(
        [sys.executable, "-m", "alembic", "-c", str(_ALEMBIC_INI), "upgrade", "head"],
        env={**os.environ, "DATABASE_URL": _TEST_DATABASE_URL},
        check=True,
    )


def _truncate() -> None:
    conn = psycopg2.connect(
        host=_PG_HOST,
        port=_PG_PORT,
        user=_PG_USER,
        password=_PG_PASSWORD,
        dbname=_TEST_DB,
    )
    conn.autocommit = True
    cur = conn.cursor()
    cur.execute("TRUNCATE ai_systems, model_cards RESTART IDENTITY CASCADE")
    cur.close()
    conn.close()


@pytest.fixture(scope="session", autouse=True)
def e2e_setup():
    """Auto-skip if Postgres unreachable; otherwise create DB and run migrations."""
    if not _pg_reachable():
        pytest.skip(
            "Postgres not reachable at localhost:5432 — start Docker Compose first"
        )
    _ensure_test_db()
    _run_migrations()
    os.environ["DATABASE_URL"] = _TEST_DATABASE_URL
    os.environ.setdefault("ALLOWED_ORIGINS", "http://localhost:3001")

    # Bypass OpenFGA for e2e tests — no OpenFGA instance is available.
    import ai_trust_authorization.openfga_client as _fga
    from app.main import app
    from ai_trust_authorization.permissions import get_current_user

    async def _always_allowed(*_a, **_kw) -> bool:
        return True

    _fga.check = _always_allowed
    app.dependency_overrides[get_current_user] = lambda: "test-user"

    # Stub out email notifications — no SMTP server or users-backend in e2e.
    from app import email_sender

    async def _noop_notify(*_a, **_kw) -> None:
        return None

    email_sender.notify = _noop_notify

    # The prefill pipeline is now driven by the external assessment-prefill-worker, which
    # is not running in the e2e test environment.  Restore in-process prefill by wrapping
    # the open_assessment and start_new_assessment route handlers: after each call, if the
    # assessment is now pending, run _run_prefill_background synchronously.  FastAPI stores
    # the callable in route.dependant.call; patching that is what actually changes dispatch.
    import app.routers.assessment as _ar
    from ai_trust_persistence.models.assessment import Assessment as _Assessment
    from ai_trust_persistence.database import SessionLocal as _SL
    from sqlalchemy import select as _select

    async def _run_inline_prefill(system_id: str) -> None:
        async with _SL() as _s:
            _row = (
                (
                    await _s.execute(
                        _select(_Assessment).where(
                            _Assessment.ai_system_id == system_id,
                            _Assessment.status != "inactive",
                            _Assessment.llm_status == "pending",
                        )
                    )
                )
                .scalars()
                .first()
            )
        if _row:
            await _ar._run_prefill_background(system_id, _row.id, "test-user")

    _orig_open = _ar.open_assessment

    async def _open_with_prefill(system_id: str, request, _: str = None):
        result = await _orig_open(system_id, request, _)
        await _run_inline_prefill(system_id)
        return result

    _orig_start_new = _ar.start_new_assessment

    async def _start_new_with_prefill(system_id: str, request, _: str = None):
        result = await _orig_start_new(system_id, request, _)
        await _run_inline_prefill(system_id)
        return result

    # Patch dependant.call on the compiled app route tree — _ar.router.routes are
    # copied into the app when include_router() runs, so they are separate objects.
    # Walk the full app route tree to find the right nodes.
    def _patch_app_routes(node) -> None:
        for _route in getattr(node, "routes", []):
            dep = getattr(_route, "dependant", None)
            if dep is not None:
                if dep.call is _orig_open:
                    dep.call = _open_with_prefill
                elif dep.call is _orig_start_new:
                    dep.call = _start_new_with_prefill
            _patch_app_routes(_route)

    _patch_app_routes(app)


@pytest.fixture(autouse=True)
def truncate_tables():
    yield
    _truncate()
    # Dispose the connection pool so the next test gets a fresh connection
    # without stale identity-map cache from the previous test
    from ai_trust_persistence.database import engine
    import asyncio

    asyncio.get_event_loop().run_until_complete(engine.dispose())


@pytest_asyncio.fixture
async def client():
    from app.main import app

    async with httpx.AsyncClient(
        transport=httpx.ASGITransport(app=app),
        base_url="http://test",
        timeout=10,
    ) as ac:
        yield ac
