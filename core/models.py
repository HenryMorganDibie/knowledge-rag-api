"""
ORM models.

Every table that holds customer data carries `tenant_id`. Queries filter on it
explicitly, and Postgres row-level security (core/database.py) enforces the
same boundary underneath, so a forgotten WHERE clause cannot leak across tenants.

Tables without tenant_id hold platform data: tenants, api_keys (looked up
before the tenant is known), receipt_anchors (public Merkle roots) and
paid_listings (a public catalogue).
"""

import uuid
from datetime import datetime, timezone

from sqlalchemy import (
    Column, String, Text, Integer, Boolean, BigInteger,
    DateTime, JSON, ForeignKey, Index, UniqueConstraint, Enum as SAEnum
)
from sqlalchemy.dialects.postgresql import UUID
from sqlalchemy.orm import relationship
from pgvector.sqlalchemy import Vector

from core.database import Base
from core.config import settings

# Fixed ID so legacy single-tenant deployments (SERVICE_API_KEY) map to one stable tenant.
DEFAULT_TENANT_ID = uuid.UUID("00000000-0000-4000-8000-000000000001")


def utcnow() -> datetime:
    """Naive UTC timestamp (columns are timezone-naive and always UTC)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


def _tenant_fk():
    return Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False, index=True)


# --------------------------------------------------------------------------- platform

class Tenant(Base):
    """A customer organisation. All knowledge, receipts and keys belong to exactly one tenant."""
    __tablename__ = "tenants"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    slug = Column(String(64), nullable=False, unique=True)
    name = Column(Text, nullable=False)
    plan = Column(String(32), nullable=False, default="developer")
    # Store query and answer text on receipts. Off by default: receipts then
    # hold hashes, citations and verification results only.
    retain_content = Column(Boolean, nullable=False, default=False)
    settings_ = Column("settings", JSON, default=dict)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=utcnow)


class ApiKey(Base):
    """
    Tenant API key. Only a SHA-256 hash of the secret is stored; the plaintext
    is shown once at creation. Keys look like `wrt_<prefix>_<secret>` and are
    found by prefix, then compared in constant time.
    """
    __tablename__ = "api_keys"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False, index=True)
    name = Column(String(128), nullable=False)
    prefix = Column(String(16), nullable=False, unique=True)
    key_hash = Column(String(64), nullable=False)
    scopes = Column(JSON, nullable=False, default=list)
    created_at = Column(DateTime, default=utcnow)
    last_used_at = Column(DateTime)
    revoked_at = Column(DateTime)


# --------------------------------------------------------------------------- knowledge

class DocumentSource(Base):
    """Canonical document registry: one row per unique source document per tenant."""
    __tablename__ = "document_sources"
    __table_args__ = (UniqueConstraint("tenant_id", "external_id", name="uq_sources_tenant_external"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = _tenant_fk()
    source_type = Column(String(64), nullable=False)   # upload, api, document360, sharepoint, confluence, ...
    external_id = Column(String(512), nullable=False)  # e.g. D360 article ID, Drive file ID
    title = Column(Text, nullable=False)
    url = Column(Text)
    acl_groups = Column(JSON, default=list)          # ["group_a", "group_b"]
    content_fingerprint = Column(String(64))         # SHA-256 of raw content
    last_ingested_at = Column(DateTime, default=utcnow)
    is_active = Column(Boolean, default=True)
    connector_id = Column(UUID(as_uuid=True), nullable=True)
    metadata_ = Column("metadata", JSON, default=dict)

    revisions = relationship("DocumentRevision", back_populates="source", cascade="all, delete-orphan")
    chunks = relationship("DocumentChunk", back_populates="source", cascade="all, delete-orphan")


class DocumentRevision(Base):
    """Immutable revision history: every re-ingestion appends a row."""
    __tablename__ = "document_revisions"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = _tenant_fk()
    source_id = Column(UUID(as_uuid=True), ForeignKey("document_sources.id"), nullable=False, index=True)
    revision_number = Column(Integer, nullable=False)
    content_fingerprint = Column(String(64), nullable=False)
    ingested_at = Column(DateTime, default=utcnow)
    change_summary = Column(Text)
    s3_raw_key = Column(Text)       # S3 key for raw source file snapshot
    chunk_count = Column(Integer, default=0)

    source = relationship("DocumentSource", back_populates="revisions")


class DocumentChunk(Base):
    """
    Atomic chunk unit: one row per chunk of the currently published revision.
    Old chunks are deleted atomically on republish; receipts keep their own
    snapshot of anything they cited.
    """
    __tablename__ = "document_chunks"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = _tenant_fk()
    source_id = Column(UUID(as_uuid=True), ForeignKey("document_sources.id"), nullable=False, index=True)
    revision_id = Column(UUID(as_uuid=True), ForeignKey("document_revisions.id"), nullable=False)
    chunk_index = Column(Integer, nullable=False)
    content = Column(Text, nullable=False)
    content_hash = Column(String(64), index=True)   # SHA-256 of normalised content
    section_path = Column(Text)          # e.g. "Setup > Installation > Windows"
    heading = Column(Text)
    chunk_type = Column(
        SAEnum("text", "table", "image_description", name="chunk_type_enum"),
        default="text"
    )
    token_count = Column(Integer)
    embedding = Column(Vector(settings.EMBEDDING_DIM))
    s3_artifact_key = Column(Text)       # S3 key for chunk JSON artifact
    acl_groups = Column(JSON, default=list)
    metadata_ = Column("metadata", JSON, default=dict)   # page, img_src, ...
    created_at = Column(DateTime, default=utcnow)

    source = relationship("DocumentSource", back_populates="chunks")


class FeedbackLog(Base):
    """Thumbs up/down + failure category capture per query."""
    __tablename__ = "feedback_logs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = _tenant_fk()
    query = Column(Text, nullable=False)
    answer = Column(Text)
    rating = Column(SAEnum("positive", "negative", name="rating_enum"), nullable=False)
    failure_category = Column(
        SAEnum(
            "wrong_answer", "missing_citation", "stale_content",
            "irrelevant_chunks", "other",
            name="failure_category_enum"
        ),
        nullable=True
    )
    comment = Column(Text)
    chunk_ids = Column(JSON, default=list)   # chunk IDs surfaced in this answer
    receipt_id = Column(String(40))
    user_id = Column(String(256))
    created_at = Column(DateTime, default=utcnow)


class IngestionJob(Base):
    """Audit trail for every ingestion run."""
    __tablename__ = "ingestion_jobs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = _tenant_fk()
    source_type = Column(String(64))
    connector_id = Column(UUID(as_uuid=True), nullable=True)
    status = Column(
        SAEnum("pending", "running", "completed", "failed", name="job_status_enum"),
        default="pending"
    )
    documents_scanned = Column(Integer, default=0)
    documents_changed = Column(Integer, default=0)
    documents_skipped = Column(Integer, default=0)
    chunks_created = Column(Integer, default=0)
    error_detail = Column(Text)
    started_at = Column(DateTime, default=utcnow)
    completed_at = Column(DateTime)


# Tables protected by row-level security (see core/database.py).
TENANT_TABLES = [
    "document_sources", "document_revisions", "document_chunks", "feedback_logs", "ingestion_jobs",
]
