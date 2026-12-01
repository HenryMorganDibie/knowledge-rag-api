"""
Central configuration for Probative: all settings are loaded from environment
variables. Swap DATABASE_URL from local PostgreSQL to Aurora by changing the env var.
"""

import json
from typing import List

from pydantic_settings import BaseSettings


class Settings(BaseSettings):
    # App
    APP_ENV: str = "development"
    SECRET_KEY: str = "change-me-in-production"
    # Comma-separated or JSON list of browser origins allowed by CORS.
    # Never "*" in production: the demo frontend origin(s) only.
    ALLOWED_ORIGINS: str = "http://localhost:5173,http://127.0.0.1:5173"

    # Database (local pgvector or Aurora PostgreSQL). Empty = not configured:
    # live endpoints return 503 and the demo mode remains available.
    DATABASE_URL: str = ""
    # Optional search_path for every connection, e.g. "warrant,extensions" to keep
    # Probative's tables in a private schema (on Supabase: out of the public REST API).
    DATABASE_SEARCH_PATH: str = ""
    DATABASE_POOL_SIZE: int = 10
    DATABASE_MAX_OVERFLOW: int = 20
    # Fail startup if the database cannot be initialised (use for live deployments).
    REQUIRE_DATABASE_ON_STARTUP: bool = False

    # S3 / MinIO storage
    S3_ENDPOINT_URL: str = ""           # empty = real AWS S3; set for MinIO
    S3_BUCKET_RAW: str = "rag-raw-docs"
    S3_BUCKET_ARTIFACTS: str = "rag-chunk-artifacts"
    AWS_ACCESS_KEY_ID: str = ""
    AWS_SECRET_ACCESS_KEY: str = ""
    AWS_REGION: str = "us-east-1"

    # Embeddings
    EMBEDDING_MODEL: str = "text-embedding-3-small"
    EMBEDDING_DIM: int = 1536
    OPENAI_API_KEY: str = ""

    # Reranker (cross-encoder needs torch; disable on lightweight hosts)
    RERANKER_ENABLED: bool = True
    RERANKER_MODEL: str = "cross-encoder/ms-marco-MiniLM-L-6-v2"
    RERANKER_TOP_K: int = 5

    # Retrieval defaults
    RETRIEVAL_VECTOR_TOP_K: int = 20
    RETRIEVAL_BM25_TOP_K: int = 20
    RETRIEVAL_FINAL_TOP_K: int = 5

    # Document360
    DOCUMENT360_API_KEY: str = ""
    DOCUMENT360_BASE_URL: str = "https://apihub.document360.io/v2"
    DOCUMENT360_PROJECT_ID: str = ""

    # SharePoint / Microsoft Graph
    AZURE_TENANT_ID: str = ""
    AZURE_CLIENT_ID: str = ""
    AZURE_CLIENT_SECRET: str = ""
    SHAREPOINT_SITE_ID: str = ""

    # Providers. EMBEDDING_PROVIDER: openai | gemini | local (deterministic hashing, no network).
    # LLM_PROVIDER: openai | anthropic | gemini | extractive (no generation: answers are
    # assembled from retrieved sentences, so every claim is quoted evidence).
    EMBEDDING_PROVIDER: str = "openai"
    LLM_PROVIDER: str = "openai"
    ANTHROPIC_API_KEY: str = ""
    ANTHROPIC_MODEL: str = "claude-sonnet-5-5"
    ANTHROPIC_BASE_URL: str = "https://api.anthropic.com"
    # Google Gemini (Gemini API keys from Google AI Studio). GEMINI_FALLBACK_MODELS
    # are tried in order when the primary model is overloaded or retired.
    GEMINI_API_KEY: str = ""
    # "auto" picks the newest stable Flash model from the live model list (cached), then Flash-Lite as the
    # fast fallback. Flash is the right tier for grounded answers and claim checks: Pro costs roughly 10x
    # more per answer and is slower. Name a model explicitly to pin it.
    GEMINI_MODEL: str = "auto"
    GEMINI_FALLBACK_MODELS: str = "gemini-flash-latest,gemini-3.8-flash,gemini-3.5-flash,gemini-flash-lite-latest"
    GEMINI_EMBEDDING_MODEL: str = "gemini-embedding-001"
    GEMINI_BASE_URL: str = "https://generativelanguage.googleapis.com/v1beta"
    # If the configured model is unavailable, answer extractively (still verified
    # and receipted) instead of failing the request.
    LLM_FALLBACK_EXTRACTIVE: bool = True
    # Groq (OpenAI-compatible). Usable as the primary (LLM_PROVIDER=groq) or as a fallback provider.
    GROQ_API_KEY: str = ""
    GROQ_MODEL: str = "openai/gpt-oss-120b"
    GROQ_FALLBACK_MODELS: str = "qwen/qwen3.8-27b,openai/gpt-oss-20b"
    GROQ_BASE_URL: str = "https://api.groq.com/openai/v1"
    GROQ_REASONING_EFFORT: str = "low"      # gpt-oss: low keeps latency down; grounding does the heavy lifting
    # Providers tried in order when the primary fails, e.g. "groq". Extractive answers remain the last resort.
    LLM_FALLBACK_PROVIDERS: str = ""
    PROVIDER_TIMEOUT_SECONDS: float = 25.0

    # LLM (orchestrator, OpenAI provider)
    LLM_MODEL: str = "gpt-4o"
    LLM_MAX_TOKENS: int = 1024
    LLM_TEMPERATURE: float = 0.0

    # Chunking
    CHUNK_SIZE: int = 512
    CHUNK_OVERLAP: int = 64

    # Claim verification. VERIFIER: auto (llm for generative providers, lexical
    # for extractive) | lexical | llm. VERIFICATION_MODE: strict (drop
    # unsupported claims, abstain if none survive) | annotate (label only).
    VERIFIER: str = "auto"
    VERIFICATION_MODE: str = "strict"
    VERIFIER_LEXICAL_THRESHOLD: float = 0.6

    # Answer receipts. RECEIPT_SIGNING_KEY: base64 32-byte Ed25519 seed; empty =
    # derived from SECRET_KEY. RECEIPT_PREVIOUS_PUBLIC_KEYS: comma-separated
    # base64 public keys still accepted for verification after a rotation.
    RECEIPT_SIGNING_KEY: str = ""
    RECEIPT_PREVIOUS_PUBLIC_KEYS: str = ""

    # Drift webhooks. Tenant-supplied URLs must be public HTTPS hosts; private,
    # loopback and link-local addresses are always refused (SSRF protection).
    WEBHOOK_ALLOW_HTTP: bool = False
    WEBHOOK_TIMEOUT_SECONDS: float = 10.0
    WEBHOOK_MAX_ATTEMPTS: int = 8

    # Encryption of stored secrets (webhook signing secrets, connector
    # credentials). Fernet key (urlsafe base64, 32 bytes); empty = derived from SECRET_KEY.
    SECRETS_ENCRYPTION_KEY: str = ""

    # Scheduler: connector syncs, webhook retries, receipt anchoring. Run it from
    # an external cron (POST /v1/admin/scheduler/tick) or in-process.
    SCHEDULER_ENABLED: bool = False
    # Vercel Cron sends "Authorization: Bearer $CRON_SECRET" with a GET request.
    CRON_SECRET: str = ""
    SCHEDULER_INTERVAL_SECONDS: int = 300
    SCHEDULER_MAX_SYNCS_PER_TICK: int = 5

    # Receipt anchoring: receipts are batched into a Merkle tree and the root is
    # written to Solana in a memo transaction, giving every receipt an
    # independent, tamper-evident timestamp. Without a keypair, roots are still
    # computed and published at /v1/anchors but not written on-chain.
    ANCHORING_ENABLED: bool = False
    SOLANA_RPC_URL: str = "https://api.devnet.solana.com"
    SOLANA_NETWORK: str = "solana-devnet"         # solana | solana-devnet | solana-testnet
    SOLANA_ANCHOR_KEYPAIR: str = ""               # solana-keygen JSON array or base58 secret
    ANCHOR_BATCH_MAX: int = 10_000
    ANCHOR_MIN_AGE_SECONDS: int = 0

    # x402 paid knowledge endpoints (agents pay per answer in USDC). Payment
    # verification and settlement are delegated to an x402 facilitator.
    X402_FACILITATOR_URL: str = ""
    X402_NETWORK: str = "solana-devnet"
    X402_FEE_PAYER: str = ""                      # facilitator's fee payer address (SVM exact scheme)
    X402_MAX_TIMEOUT_SECONDS: int = 60

    # Object storage for raw documents and chunk artifacts.
    # auto = S3/MinIO when S3_ENDPOINT_URL or AWS credentials are set, otherwise off.
    STORAGE_BACKEND: str = "auto"

    # Uploads (POST /v1/documents/upload). Larger body and time budget than queries.
    MAX_UPLOAD_BYTES: int = 25 * 1024 * 1024
    UPLOAD_TIMEOUT_SECONDS: float = 120.0
    MAX_DOCUMENT_CHARS: int = 2_000_000
    LIVE_REFRESH_BUDGET_SECONDS: float = 8.0   # time a question may spend refreshing live web sources

    # Presigned URL TTL (seconds)
    PRESIGNED_URL_TTL: int = 3600

    # --- Tenancy and identity ---
    # Postgres row-level security on every tenant-owned table (defence in depth
    # behind the explicit tenant filter in every query). Requires the app to
    # connect as a non-superuser role for the policies to bind.
    ENABLE_ROW_LEVEL_SECURITY: bool = True
    # End-user tokens minted by a tenant's backend (POST /v1/auth/user-tokens).
    USER_TOKEN_TTL_SECONDS: int = 3600
    USER_TOKEN_MAX_TTL_SECONDS: int = 86_400

    # --- Public deployment controls ---
    # Server-side key for protected operations (ingestion, feedback, debug,
    # live queries). Sent by trusted callers as the X-API-Key header.
    SERVICE_API_KEY: str = ""
    # When false (default), live /retrieve and /ask require SERVICE_API_KEY so
    # anonymous visitors cannot trigger paid embedding/LLM calls.
    ALLOW_ANONYMOUS_LIVE_QUERIES: bool = False
    # Bundled public sample knowledge base served under /demo.
    DEMO_MODE_ENABLED: bool = True

    # Abuse limits (per client IP, per process)
    RATE_LIMIT_QUERY_PER_MINUTE: int = 30
    RATE_LIMIT_INGEST_PER_MINUTE: int = 10
    RATE_LIMIT_AUTH_PER_MINUTE: int = 10

    # --- Accounts: self-serve sign-up and email sign-in ---
    SIGNUP_ENABLED: bool = True
    APP_URL: str = "https://probative.vercel.app"     # where emailed links point
    EMAIL_PROVIDER: str = "auto"                       # auto | sendbyte | resend
    SENDBYTE_API_KEY: str = ""                         # SendByte (sk_live_... sends; sk_test_... is sandboxed)
    SENDBYTE_BASE_URL: str = "https://api.sendbyte.africa"
    RESEND_API_KEY: str = ""                           # without any provider key, links are only logged
    EMAIL_FROM: str = "Probative <onboarding@resend.dev>"
    LOGIN_TOKEN_TTL_MINUTES: int = 20
    SESSION_TTL_SECONDS: int = 12 * 3600

    # --- Billing (Stripe) ---
    BILLING_ENFORCE_LIMITS: bool = True
    STRIPE_SECRET_KEY: str = ""
    STRIPE_WEBHOOK_SECRET: str = ""
    STRIPE_PRICE_STARTER: str = ""             # recurring $29/month base price
    STRIPE_PRICE_STARTER_OVERAGE: str = ""     # metered price on the meter below (first 5,000 free, then $0.008)
    STRIPE_PRICE_PRO: str = ""                 # recurring $99/month base price
    STRIPE_PRICE_PRO_OVERAGE: str = ""         # metered price (first 25,000 free, then $0.005)
    STRIPE_METER_EVENT_NAME: str = "probative_verified_answers"
    RATE_LIMIT_STATUS_PER_MINUTE: int = 30
    MAX_REQUEST_BYTES: int = 32_768
    REQUEST_TIMEOUT_SECONDS: float = 30.0
    # Only enable behind a proxy that overwrites X-Forwarded-For.
    TRUST_FORWARDED_FOR: bool = False

    # Integration health checks
    INTEGRATION_CHECK_TIMEOUT_SECONDS: float = 5.0
    INTEGRATION_STATUS_CACHE_SECONDS: int = 60

    class Config:
        env_file = ".env"
        case_sensitive = True
        extra = "ignore"

    @property
    def storage_enabled(self) -> bool:
        backend = self.STORAGE_BACKEND.strip().lower()
        if backend == "s3":
            return True
        if backend == "none":
            return False
        return bool(self.S3_ENDPOINT_URL or (self.AWS_ACCESS_KEY_ID and self.AWS_SECRET_ACCESS_KEY))

    @property
    def using_default_secret(self) -> bool:
        return self.SECRET_KEY in ("", "change-me-in-production")

    @property
    def allowed_origins(self) -> List[str]:
        raw = self.ALLOWED_ORIGINS.strip()
        if raw.startswith("["):
            return [str(o).strip() for o in json.loads(raw) if str(o).strip()]
        return [o.strip() for o in raw.split(",") if o.strip()]


settings = Settings()
