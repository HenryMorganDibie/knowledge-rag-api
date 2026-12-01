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
    # Billing (Stripe). Without a subscription the usage period is the calendar month (UTC).
    stripe_customer_id = Column(String(64), index=True)
    stripe_subscription_id = Column(String(64))
    subscription_status = Column(String(32))       # active | trialing | past_due | canceled | ...
    current_period_start = Column(DateTime)
    current_period_end = Column(DateTime)


class ApiKey(Base):
    """
    Tenant API key. Only a SHA-256 hash of the secret is stored; the plaintext
    is shown once at creation. Keys look like `prb_<prefix>_<secret>` and are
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


class User(Base):
    """A person who signs in to the console. Platform table: a user may belong to several workspaces."""
    __tablename__ = "users"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    email = Column(String(320), nullable=False, unique=True)    # stored lower-cased
    name = Column(String(200))
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=utcnow)
    last_login_at = Column(DateTime)


class Membership(Base):
    """A user's role in one workspace (tenant): owner, admin or member."""
    __tablename__ = "memberships"
    __table_args__ = (UniqueConstraint("user_id", "tenant_id", name="uq_memberships_user_tenant"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    user_id = Column(UUID(as_uuid=True), ForeignKey("users.id", ondelete="CASCADE"), nullable=False, index=True)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False, index=True)
    role = Column(String(16), nullable=False, default="member")
    invited_by = Column(UUID(as_uuid=True))
    created_at = Column(DateTime, default=utcnow)


class LoginToken(Base):
    """
    Single-use emailed link (sign-up, sign-in or invitation). Only a SHA-256
    of the token is stored; it expires after LOGIN_TOKEN_TTL_MINUTES.
    """
    __tablename__ = "login_tokens"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    token_hash = Column(String(64), nullable=False, unique=True)
    email = Column(String(320), nullable=False, index=True)
    purpose = Column(String(16), nullable=False)        # signup | login | invite
    tenant_id = Column(UUID(as_uuid=True), nullable=True)
    role = Column(String(16))
    payload = Column(JSON, default=dict)
    created_at = Column(DateTime, default=utcnow)
    expires_at = Column(DateTime, nullable=False)
    used_at = Column(DateTime)


# --------------------------------------------------------------------------- knowledge

class Source(Base):
    """
    A registered origin of knowledge: an upload library, a structured record
    system, a web page or feed fetched live, or a connector. Every document can
    be attributed to one, and the source's authority, jurisdiction and licence
    travel with each citation onto the receipt. Authority (0 to 100) decides
    which source wins when two sources disagree.
    """
    __tablename__ = "sources"
    __table_args__ = (UniqueConstraint("tenant_id", "key", name="uq_registry_sources_tenant_key"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = _tenant_fk()
    key = Column(String(64), nullable=False)              # stable slug used in the API, e.g. "fca-handbook"
    name = Column(String(200), nullable=False)
    kind = Column(String(16), nullable=False)             # documents | records | web | feed | connector
    authority = Column(Integer, nullable=False, default=50)
    authority_label = Column(String(64))                  # regulator | statute | internal-policy | vendor | ...
    publisher = Column(String(200))
    jurisdiction = Column(String(64))
    licence = Column(String(200))
    url = Column(Text)
    config = Column(JSON, nullable=False, default=dict)   # web: urls, ttl_seconds, live; records: field roles
    acl_groups = Column(JSON, nullable=False, default=list)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=utcnow)
    last_refreshed_at = Column(DateTime)
    last_refresh_error = Column(Text)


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
    registry_source_id = Column(UUID(as_uuid=True), nullable=True, index=True)   # -> sources.id
    effective_from = Column(DateTime)       # when the content takes effect (None = always)
    effective_to = Column(DateTime)         # when it lapses (None = open-ended)
    supersedes = Column(JSON, default=list)  # external_ids this document replaces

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
    # How this content reached Probative: method, retrieved_at, upstream URL and version, transforms applied.
    provenance = Column(JSON, default=dict)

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


# --------------------------------------------------------------------------- receipts

class AnswerReceipt(Base):
    """
    Signed, immutable record of one answer: what was asked (hash), what was
    answered (hash), which passages of which document revisions it relied on,
    who asked (pseudonymous) and with which access groups. Abstentions get
    receipts too: proof that the system declined.
    """
    __tablename__ = "answer_receipts"

    id = Column(String(40), primary_key=True)                # rcpt_...
    tenant_id = _tenant_fk()
    issued_at = Column(DateTime, nullable=False, default=utcnow, index=True)
    verification_status = Column(String(16), nullable=False)  # verified | partial | abstained
    validity = Column(String(16), nullable=False, default="current", index=True)   # current | stale
    query_sha256 = Column(String(64), nullable=False, index=True)
    answer_sha256 = Column(String(64), nullable=False)
    query_text = Column(Text)        # only when the tenant retains content
    answer_text = Column(Text)
    model = Column(String(128))
    verifier = Column(String(64))
    principal_kind = Column(String(32))
    subject_ref = Column(String(64), index=True)
    acl_groups = Column(JSON, default=list)
    claims = Column(JSON, default=list)       # per-claim verdicts (no text unless retained)
    payload = Column(JSON, nullable=False)    # exactly the signed document
    signature = Column(Text, nullable=False)  # base64 Ed25519 over canonical JSON of payload
    key_id = Column(String(32), nullable=False)
    leaf_hash = Column(String(64), nullable=False)   # sha256(canonical payload), Merkle leaf for anchoring
    anchor_id = Column(UUID(as_uuid=True), nullable=True, index=True)
    anchor_index = Column(Integer)
    stale_at = Column(DateTime)
    stale_reason = Column(Text)


class ReceiptCitation(Base):
    """
    One passage a receipt relied on, with a snapshot of its text at answer time.
    Indexed by source so a new revision finds every receipt it may invalidate.
    """
    __tablename__ = "receipt_citations"
    __table_args__ = (Index("ix_receipt_citations_tenant_source", "tenant_id", "source_id"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = _tenant_fk()
    receipt_id = Column(String(40), ForeignKey("answer_receipts.id", ondelete="CASCADE"), nullable=False, index=True)
    citation_index = Column(Integer, nullable=False)
    source_id = Column(UUID(as_uuid=True), nullable=False)
    external_id = Column(String(512))
    revision_id = Column(UUID(as_uuid=True), nullable=False)
    revision_number = Column(Integer)
    chunk_id = Column(String(64))
    content_hash = Column(String(64), nullable=False)
    document_title = Column(Text)
    section_path = Column(Text)
    page = Column(Integer)
    content = Column(Text, nullable=False)       # snapshot: what the passage said when cited
    source_key = Column(String(64))
    locator = Column(JSON)                       # page, record field, URL anchor
    provenance = Column(JSON)                    # registry source and revision provenance at answer time
    stale_at = Column(DateTime)
    drift_event_id = Column(UUID(as_uuid=True), nullable=True)


# --------------------------------------------------------------------------- drift

class DriftEvent(Base):
    """A published change to a document, with the receipts it invalidated."""
    __tablename__ = "drift_events"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = _tenant_fk()
    kind = Column(String(16), nullable=False)               # revised | withdrawn
    source_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    external_id = Column(String(512))
    document_title = Column(Text)
    previous_revision_id = Column(UUID(as_uuid=True))
    previous_revision_number = Column(Integer)
    new_revision_id = Column(UUID(as_uuid=True))
    new_revision_number = Column(Integer)
    detected_at = Column(DateTime, nullable=False, default=utcnow, index=True)
    passages_removed = Column(Integer, default=0)
    passages_added = Column(Integer, default=0)
    receipts_affected = Column(Integer, default=0)
    removed_passages = Column(JSON, default=list)    # [{content_hash, section_path, excerpt}]
    added_passages = Column(JSON, default=list)
    status = Column(String(16), nullable=False, default="open")   # open | acknowledged
    acknowledged_at = Column(DateTime)
    note = Column(Text)


class WebhookEndpoint(Base):
    __tablename__ = "webhook_endpoints"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = _tenant_fk()
    url = Column(Text, nullable=False)
    description = Column(Text)
    events = Column(JSON, nullable=False, default=list)
    secret_encrypted = Column(Text, nullable=False)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=utcnow)
    last_success_at = Column(DateTime)
    last_failure_at = Column(DateTime)
    consecutive_failures = Column(Integer, default=0)


class WebhookDelivery(Base):
    """Transactional outbox: written in the same transaction as the event, sent afterwards."""
    __tablename__ = "webhook_deliveries"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = _tenant_fk()
    endpoint_id = Column(UUID(as_uuid=True), ForeignKey("webhook_endpoints.id", ondelete="CASCADE"), nullable=False, index=True)
    event_type = Column(String(64), nullable=False)
    event_id = Column(String(64), nullable=False)
    payload = Column(JSON, nullable=False)
    status = Column(String(16), nullable=False, default="pending", index=True)   # pending | delivered | failed
    attempts = Column(Integer, nullable=False, default=0)
    response_status = Column(Integer)
    last_error = Column(Text)
    created_at = Column(DateTime, default=utcnow)
    next_attempt_at = Column(DateTime, default=utcnow, index=True)
    delivered_at = Column(DateTime)


# --------------------------------------------------------------------------- connectors

class ConnectorConfig(Base):
    """A tenant's connection to an external system. Secrets are encrypted at rest and never returned."""
    __tablename__ = "connector_configs"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = _tenant_fk()
    type = Column(String(64), nullable=False)
    name = Column(String(200), nullable=False)
    config = Column(JSON, nullable=False, default=dict)
    secrets_encrypted = Column(Text, nullable=False)
    secret_fields = Column(JSON, nullable=False, default=list)
    acl_groups = Column(JSON, nullable=False, default=list)   # applied when the source supplies no ACL
    sync_interval_minutes = Column(Integer)                    # None = manual sync only
    withdraw_missing = Column(Boolean, nullable=False, default=True)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=utcnow)
    last_sync_at = Column(DateTime)
    last_job_id = Column(UUID(as_uuid=True))
    last_status = Column(String(16))
    last_error = Column(Text)


# --------------------------------------------------------------------------- anchoring and payments

class ReceiptAnchor(Base):
    """A Merkle root over a batch of receipt leaf hashes. Public: it reveals only hashes."""
    __tablename__ = "receipt_anchors"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    created_at = Column(DateTime, nullable=False, default=utcnow, index=True)
    merkle_root = Column(String(64), nullable=False, unique=True)
    leaf_count = Column(Integer, nullable=False)
    first_issued_at = Column(DateTime)
    last_issued_at = Column(DateTime)
    network = Column(String(32), nullable=False)                 # solana | solana-devnet | none
    status = Column(String(16), nullable=False, default="recorded")   # recorded | submitted | confirmed | failed
    memo = Column(Text)
    tx_signature = Column(String(100))
    error = Column(Text)


class PaidListing(Base):
    """A tenant's knowledge offered to outside agents, paid per answer over x402. Public catalogue."""
    __tablename__ = "paid_listings"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = Column(UUID(as_uuid=True), ForeignKey("tenants.id"), nullable=False, index=True)
    slug = Column(String(64), nullable=False, unique=True)
    title = Column(String(200), nullable=False)
    description = Column(Text, nullable=False, default="")
    price_atomic = Column(BigInteger, nullable=False)       # USDC has 6 decimals: 10000 = $0.01
    asset = Column(String(64), nullable=False)
    network = Column(String(32), nullable=False)
    pay_to = Column(String(64), nullable=False)
    acl_groups = Column(JSON, nullable=False, default=list)  # what a paying agent may see (default: public only)
    is_active = Column(Boolean, nullable=False, default=True)
    created_at = Column(DateTime, default=utcnow)


class PaymentRecord(Base):
    __tablename__ = "payment_records"

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = _tenant_fk()
    listing_id = Column(UUID(as_uuid=True), nullable=False, index=True)
    payer = Column(String(64))
    amount_atomic = Column(BigInteger, nullable=False)
    network = Column(String(32), nullable=False)
    tx_signature = Column(String(100))
    receipt_id = Column(String(40))
    created_at = Column(DateTime, default=utcnow, index=True)


# --------------------------------------------------------------------------- usage

class UsageEvent(Base):
    """
    One billable unit: a verified (non-abstained) answer. Abstentions are never
    billed. The receipt ID doubles as the idempotency key when usage is reported
    to Stripe, so a retried report cannot bill twice.
    """
    __tablename__ = "usage_events"
    __table_args__ = (Index("ix_usage_events_tenant_created", "tenant_id", "created_at"),)

    id = Column(UUID(as_uuid=True), primary_key=True, default=uuid.uuid4)
    tenant_id = _tenant_fk()
    kind = Column(String(32), nullable=False, default="verified_answer")
    receipt_id = Column(String(40), nullable=False, unique=True)
    quantity = Column(Integer, nullable=False, default=1)
    created_at = Column(DateTime, nullable=False, default=utcnow)
    reported_at = Column(DateTime)           # sent to Stripe as a meter event
    report_error = Column(Text)


# Tables protected by row-level security (see core/database.py).
TENANT_TABLES = [
    "document_sources", "document_revisions", "document_chunks", "feedback_logs", "ingestion_jobs",
    "answer_receipts", "receipt_citations", "drift_events", "webhook_endpoints", "webhook_deliveries",
    "connector_configs", "payment_records", "sources", "usage_events",
]
