"""
Async SQLAlchemy engine + session factory.
On startup, ensures pgvector extension and all tables exist.
HNSW indexes are created here for ANN search performance.

The engine is created lazily so the API (and its demo mode) can start
without a database; live endpoints then return 503 instead of crashing.
"""

import uuid
from contextlib import asynccontextmanager
from typing import AsyncIterator, Optional

from fastapi import HTTPException
from sqlalchemy import event, text
from sqlalchemy.ext.asyncio import AsyncEngine, AsyncSession, create_async_engine, async_sessionmaker
from sqlalchemy.orm import DeclarativeBase, Session

from core.config import settings
from core.logger import get_logger

logger = get_logger(__name__)

_engine: AsyncEngine | None = None
_sessionmaker: async_sessionmaker | None = None


class Base(DeclarativeBase):
    pass


def database_configured() -> bool:
    return bool(settings.DATABASE_URL.strip())


def get_engine() -> AsyncEngine:
    global _engine, _sessionmaker
    if _engine is None:
        if not database_configured():
            raise RuntimeError("DATABASE_URL is not configured")
        connect_args = {}
        if settings.DATABASE_SEARCH_PATH.strip():
            connect_args["server_settings"] = {"search_path": settings.DATABASE_SEARCH_PATH.strip()}
        _engine = create_async_engine(
            settings.DATABASE_URL,
            connect_args=connect_args,
            pool_size=settings.DATABASE_POOL_SIZE,
            max_overflow=settings.DATABASE_MAX_OVERFLOW,
            pool_pre_ping=True,
            echo=False,
        )
        _sessionmaker = async_sessionmaker(bind=_engine, class_=AsyncSession, expire_on_commit=False)
    return _engine


def AsyncSessionLocal() -> AsyncSession:
    """Open a new session (used by background jobs that outlive a request)."""
    get_engine()
    return _sessionmaker()


@event.listens_for(Session, "after_begin")
def _bind_tenant(session, transaction, connection) -> None:
    """
    Pin each transaction to the session's tenant for row-level security.
    set_config(..., true) is transaction-local, so the setting can never leak
    to the next user of a pooled connection.
    """
    tenant_id = session.info.get("tenant_id")
    if tenant_id:
        connection.execute(text("SELECT set_config('app.tenant_id', :t, true)"), {"t": str(tenant_id)})
    if session.info.get("bypass_rls"):
        connection.execute(text("SELECT set_config('app.bypass_rls', 'on', true)"))


def _require_database() -> None:
    if not database_configured():
        raise HTTPException(
            status_code=503,
            detail="Live knowledge base unavailable: DATABASE_URL is not configured. "
                   "Use the /demo endpoints for the bundled sample knowledge base.",
        )


async def get_db() -> AsyncSession:
    """Platform-level session (no tenant bound). Only for tenant-independent tables."""
    _require_database()
    async with AsyncSessionLocal() as session:
        yield session


@asynccontextmanager
async def tenant_session(tenant_id: Optional[uuid.UUID], *, bypass_rls: bool = False) -> AsyncIterator[AsyncSession]:
    """
    Session bound to one tenant. Use for every read or write of customer data.
    bypass_rls is for platform jobs that must span tenants (anchoring, scheduling).
    """
    _require_database()
    async with AsyncSessionLocal() as session:
        if tenant_id is not None:
            session.info["tenant_id"] = str(tenant_id)
        if bypass_rls:
            session.info["bypass_rls"] = True
        yield session


async def init_db():
    """
    Bootstrap: enable pgvector, create tables, build HNSW indexes.
    Safe to run on every startup (all DDL is idempotent).
    """
    async with get_engine().begin() as conn:
        # Serverless platforms start several instances at once; serialise the bootstrap so concurrent
        # CREATE TABLE / CREATE TYPE statements cannot collide. Released when the transaction ends.
        await conn.execute(text("SELECT pg_advisory_xact_lock(7262104411)"))
        # Enable pgvector
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS vector"))
        await conn.execute(text("CREATE EXTENSION IF NOT EXISTS pg_trgm"))

        # Import all models so Base knows about them
        from core import models  # noqa: F401

        await conn.run_sync(Base.metadata.create_all)
        await _upgrade_schema(conn)

        # HNSW index for cosine similarity (ANN search)
        await conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_chunks_embedding_hnsw
            ON document_chunks
            USING hnsw (embedding vector_cosine_ops)
            WITH (m = 16, ef_construction = 64)
        """))

        # GIN index for full-text search
        await conn.execute(text("""
            CREATE INDEX IF NOT EXISTS idx_chunks_fts
            ON document_chunks
            USING gin(to_tsvector('english', content))
        """))

        await apply_row_level_security(conn)

    logger.info("Database initialised: pgvector, tables, indexes and tenant isolation ready.")


async def _upgrade_schema(conn) -> None:
    """
    Idempotent in-place upgrade for databases created by the single-tenant
    version: add tenant columns, backfill them to the default tenant, and
    widen the source_type enum to free text so new connectors need no DDL.
    """
    from core.models import DEFAULT_TENANT_ID, TENANT_TABLES

    await conn.execute(text(
        "INSERT INTO tenants (id, slug, name, plan, retain_content, settings, is_active, created_at) "
        "VALUES (:id, 'default', 'Default tenant', 'enterprise', false, '{}', true, now()) "
        "ON CONFLICT (id) DO NOTHING"
    ), {"id": DEFAULT_TENANT_ID})

    for table in TENANT_TABLES:
        await conn.execute(text(f"ALTER TABLE {table} ADD COLUMN IF NOT EXISTS tenant_id uuid"))
        await conn.execute(text(f"UPDATE {table} SET tenant_id = :id WHERE tenant_id IS NULL"), {"id": DEFAULT_TENANT_ID})
        await conn.execute(text(f"ALTER TABLE {table} ALTER COLUMN tenant_id SET NOT NULL"))
        await conn.execute(text(f"CREATE INDEX IF NOT EXISTS ix_{table}_tenant_id ON {table} (tenant_id)"))

    for ddl in (
        "ALTER TABLE document_chunks ADD COLUMN IF NOT EXISTS content_hash varchar(64)",
        "ALTER TABLE document_sources ADD COLUMN IF NOT EXISTS connector_id uuid",
        "ALTER TABLE ingestion_jobs ADD COLUMN IF NOT EXISTS connector_id uuid",
        "ALTER TABLE feedback_logs ADD COLUMN IF NOT EXISTS receipt_id varchar(40)",
        "ALTER TABLE answer_receipts ADD COLUMN IF NOT EXISTS anchor_index integer",
        "ALTER TABLE document_sources ALTER COLUMN source_type TYPE varchar(64) USING source_type::text",
        "ALTER TABLE ingestion_jobs ALTER COLUMN source_type TYPE varchar(64) USING source_type::text",
        "ALTER TABLE document_sources DROP CONSTRAINT IF EXISTS document_sources_external_id_key",
        "CREATE UNIQUE INDEX IF NOT EXISTS uq_sources_tenant_external ON document_sources (tenant_id, external_id)",
        "CREATE INDEX IF NOT EXISTS ix_document_chunks_content_hash ON document_chunks (content_hash)",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS stripe_customer_id varchar(64)",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS stripe_subscription_id varchar(64)",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS subscription_status varchar(32)",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS current_period_start timestamp",
        "ALTER TABLE tenants ADD COLUMN IF NOT EXISTS current_period_end timestamp",
        "CREATE INDEX IF NOT EXISTS ix_tenants_stripe_customer_id ON tenants (stripe_customer_id)",
        "ALTER TABLE document_sources ADD COLUMN IF NOT EXISTS registry_source_id uuid",
        "ALTER TABLE document_sources ADD COLUMN IF NOT EXISTS effective_from timestamp",
        "ALTER TABLE document_sources ADD COLUMN IF NOT EXISTS effective_to timestamp",
        "ALTER TABLE document_sources ADD COLUMN IF NOT EXISTS supersedes json",
        "CREATE INDEX IF NOT EXISTS ix_document_sources_registry_source_id ON document_sources (registry_source_id)",
        "ALTER TABLE document_revisions ADD COLUMN IF NOT EXISTS provenance json",
        "ALTER TABLE receipt_citations ADD COLUMN IF NOT EXISTS source_key varchar(64)",
        "ALTER TABLE receipt_citations ADD COLUMN IF NOT EXISTS locator json",
        "ALTER TABLE receipt_citations ADD COLUMN IF NOT EXISTS provenance json",
        "UPDATE document_chunks SET content_hash = encode(sha256(convert_to(regexp_replace(btrim(content), '\\s+', ' ', 'g'), 'UTF8')), 'hex') "
        "WHERE content_hash IS NULL",
    ):
        await conn.execute(text(ddl))


async def apply_row_level_security(conn) -> None:
    """
    Enable (or remove) the tenant isolation policy on every tenant-owned table.
    FORCE makes the policy bind the table owner too; superusers always bypass
    RLS, so production should connect as an ordinary role.
    """
    from core.models import TENANT_TABLES

    predicate = ("current_setting('app.bypass_rls', true) = 'on' "
                 "OR tenant_id::text = current_setting('app.tenant_id', true)")
    for table in TENANT_TABLES:
        await conn.execute(text(f"DROP POLICY IF EXISTS tenant_isolation ON {table}"))
        if settings.ENABLE_ROW_LEVEL_SECURITY:
            await conn.execute(text(f"ALTER TABLE {table} ENABLE ROW LEVEL SECURITY"))
            await conn.execute(text(f"ALTER TABLE {table} FORCE ROW LEVEL SECURITY"))
            await conn.execute(text(
                f"CREATE POLICY tenant_isolation ON {table} USING ({predicate}) WITH CHECK ({predicate})"
            ))
        else:
            await conn.execute(text(f"ALTER TABLE {table} NO FORCE ROW LEVEL SECURITY"))
            await conn.execute(text(f"ALTER TABLE {table} DISABLE ROW LEVEL SECURITY"))
