"""
Live PostgreSQL + pgvector fixture for full-stack tests.

Skipped unless TEST_DATABASE_URL points at a superuser connection to a
throwaway database, e.g.
  TEST_DATABASE_URL=postgresql+asyncpg://rag:rag@localhost:5432/warrant_test pytest tests/integration

The schema is rebuilt for every test. The application then connects as an
ordinary role that owns the tables (not a superuser), which is the production
setup in which row-level security actually binds.
"""

import asyncio
import os

import pytest
from sqlalchemy import text
from sqlalchemy.engine import make_url
from sqlalchemy.ext.asyncio import create_async_engine

ADMIN_URL = os.getenv("TEST_DATABASE_URL")
APP_ROLE = "warrant_app"
requires_db = pytest.mark.skipif(not ADMIN_URL, reason="TEST_DATABASE_URL not set")


def app_url() -> str:
    return make_url(ADMIN_URL).set(username=APP_ROLE, password=APP_ROLE).render_as_string(hide_password=False)


async def _reset_schema() -> None:
    engine = create_async_engine(ADMIN_URL, isolation_level="AUTOCOMMIT")
    async with engine.connect() as conn:
        exists = (await conn.execute(text("SELECT 1 FROM pg_roles WHERE rolname = :r"), {"r": APP_ROLE})).scalar()
        if not exists:
            await conn.execute(text(f"CREATE ROLE {APP_ROLE} LOGIN NOSUPERUSER PASSWORD '{APP_ROLE}'"))
        await conn.execute(text("DROP SCHEMA IF EXISTS public CASCADE"))
        await conn.execute(text("DROP SCHEMA IF EXISTS warrant CASCADE"))   # private-schema test leftovers
        await conn.execute(text(f"CREATE SCHEMA public AUTHORIZATION {APP_ROLE}"))
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))
    await engine.dispose()


def run(coro):
    """Run a coroutine from a sync test (the app's TestClient owns its own event loop)."""
    return asyncio.run(coro)


async def fetch(sql: str, params: dict = None, *, as_app: bool = True, tenant_id=None):
    engine = create_async_engine(app_url() if as_app else ADMIN_URL)
    try:
        async with engine.begin() as conn:
            if tenant_id:
                await conn.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)})
            return (await conn.execute(text(sql), params or {})).all()
    finally:
        await engine.dispose()


async def execute(sql: str, *, as_app: bool = False) -> None:
    """Run a statement that returns no rows (DDL)."""
    engine = create_async_engine(app_url() if as_app else ADMIN_URL)
    try:
        async with engine.begin() as conn:
            await conn.execute(text(sql))
    finally:
        await engine.dispose()


@pytest.fixture
def live_settings(monkeypatch):
    if not ADMIN_URL:
        pytest.skip("TEST_DATABASE_URL not set")
    from core import database
    from core.config import settings

    run(_reset_schema())
    monkeypatch.setattr(settings, "DATABASE_URL", app_url())
    monkeypatch.setattr(settings, "EMBEDDING_PROVIDER", "local")
    monkeypatch.setattr(settings, "LLM_PROVIDER", "extractive")
    monkeypatch.setattr(settings, "RERANKER_ENABLED", False)
    monkeypatch.setattr(settings, "STORAGE_BACKEND", "none")
    monkeypatch.setattr(settings, "REQUIRE_DATABASE_ON_STARTUP", True)
    monkeypatch.setattr(settings, "RATE_LIMIT_QUERY_PER_MINUTE", 10_000)
    monkeypatch.setattr(settings, "RATE_LIMIT_INGEST_PER_MINUTE", 10_000)
    monkeypatch.setattr(settings, "RATE_LIMIT_AUTH_PER_MINUTE", 10_000)
    # Plan limits are exercised in test_billing_live; other suites test features, not plans.
    monkeypatch.setattr(settings, "BILLING_ENFORCE_LIMITS", False)
    database._engine = None
    database._sessionmaker = None
    yield settings
    database._engine = None
    database._sessionmaker = None


@pytest.fixture
def live(live_settings, client):
    """TestClient against the live database; the app runs init_db on startup."""
    return client
