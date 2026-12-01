"""
Probative: the knowledge intelligence API for regulated organisations.

Every answer is grounded in the tenant's own documents, cited sentence by
sentence, and tied to the exact document revisions it relied on.
"""

from contextlib import asynccontextmanager

from fastapi import FastAPI, Request
from fastapi.middleware.cors import CORSMiddleware
from fastapi.openapi.docs import get_redoc_html
from fastapi.responses import HTMLResponse, JSONResponse

from api.middleware import HardeningMiddleware
from api.routes import retrieval, orchestrator, feedback, debug, ingest, health, demo, mcp
from api.routes.v1 import admin as v1_admin, documents as v1_documents, keys as v1_keys, query as v1_query
from api.routes.v1 import drift as v1_drift, receipts as v1_receipts, webhooks as v1_webhooks
from api.routes.v1 import connectors as v1_connectors, paid as v1_paid, sources as v1_sources
from api.routes.v1 import accounts as v1_accounts, billing as v1_billing
import drift.service  # noqa: F401  (registers the drift publish hook)
from core.config import settings
from core.database import database_configured, init_db
from core.errors import UpstreamUnavailable
from core.logger import get_logger
from core.security import API_KEY_HEADER

logger = get_logger(__name__)


@asynccontextmanager
async def lifespan(app: FastAPI):
    logger.info("Starting Probative API...")
    if settings.APP_ENV == "production" and settings.using_default_secret:
        logger.error("SECRET_KEY is the default value: user tokens are refused until it is set.")
    if database_configured():
        try:
            await init_db()
        except Exception as e:
            if settings.REQUIRE_DATABASE_ON_STARTUP:
                raise
            # Keep serving demo mode and health diagnostics; live routes report 503/disconnected.
            # Server logs only (never returned to clients); the DSN and password are not part of the message.
            detail = str(e).splitlines()[0][:300] if str(e) else ""
            logger.error(f"Database initialisation failed ({type(e).__name__}: {detail}); live endpoints unavailable.")
    else:
        logger.info("DATABASE_URL not set: live endpoints disabled, demo mode only.")
    if settings.DEMO_MODE_ENABLED:
        from demo.engine import get_demo_store
        get_demo_store()  # build the sample index once, before traffic
    scheduler_task = None
    if settings.SCHEDULER_ENABLED and database_configured():
        import asyncio
        import scheduler
        scheduler_task = asyncio.create_task(scheduler.run_forever())
    yield
    if scheduler_task:
        scheduler_task.cancel()
    logger.info("Shutting down Probative API...")


DESCRIPTION = f"""
**Probative** answers questions from an organisation's own policies, procedures and regulatory
material, and makes every answer auditable.

**Authentication.** Send a tenant API key (`prb_...`) as `{API_KEY_HEADER}` or `Authorization: Bearer`.
End-user tokens minted with `POST /v1/auth/user-tokens` carry the user's groups and are query-only.
The platform key (`SERVICE_API_KEY`) administers tenants and acts on the default tenant.

**Isolation.** Every query is scoped to the caller's tenant in SQL and by Postgres row-level security,
then filtered by document ACL groups, failing closed.

**Sandbox.** `/sandbox/*` is public and serves bundled fictional libraries (`"mode": "sandbox"`) so anyone can
try Probative without a workspace.
"""

app = FastAPI(
    title="Probative API",
    description=DESCRIPTION,
    version="2.0.0",
    lifespan=lifespan,
    redoc_url=None,  # served below with a pinned bundle
)


@app.get("/redoc", include_in_schema=False)
async def redoc() -> HTMLResponse:
    # FastAPI's default "redoc@next" now resolves to an ES-module build that
    # fails to load as a classic script; pin the stable standalone bundle.
    return get_redoc_html(
        openapi_url=app.openapi_url,
        title=f"{app.title} - ReDoc",
        redoc_js_url="https://cdn.jsdelivr.net/npm/redoc@2.1.5/bundles/redoc.standalone.js",
    )

# Middleware added last runs outermost: HardeningMiddleware wraps CORS and every route.
app.add_middleware(
    CORSMiddleware,
    allow_origins=settings.allowed_origins,
    allow_credentials=False,  # API keys travel in headers, never cookies
    allow_methods=["GET", "POST", "DELETE", "OPTIONS"],
    allow_headers=["Content-Type", "Authorization", API_KEY_HEADER, "Mcp-Protocol-Version", "X-PAYMENT"],
    expose_headers=["X-Request-ID", "Retry-After", "X-PAYMENT-RESPONSE"],
    max_age=600,
)
app.add_middleware(HardeningMiddleware)



@app.exception_handler(UpstreamUnavailable)
async def upstream_unavailable(request: Request, exc: UpstreamUnavailable):
    logger.warning(f"Upstream unavailable on {request.url.path}: {exc.service}: {exc.reason}")
    return JSONResponse(status_code=503, content={
        "detail": f"{exc.service} unavailable: {exc.reason}. Check /health/integrations.",
    })


app.include_router(health.router, prefix="/health", tags=["Health"])
app.include_router(v1_query.router, prefix="/v1", tags=["Answers"])
app.include_router(v1_receipts.public_router, prefix="/v1", tags=["Receipts"])
app.include_router(v1_receipts.router, prefix="/v1", tags=["Receipts"])
app.include_router(v1_documents.router, prefix="/v1", tags=["Documents"])
app.include_router(v1_sources.router, prefix="/v1", tags=["Sources and provenance"])
app.include_router(v1_drift.router, prefix="/v1", tags=["Drift and analysis"])
app.include_router(v1_webhooks.router, prefix="/v1", tags=["Webhooks"])
app.include_router(v1_connectors.router, prefix="/v1", tags=["Connectors"])
app.include_router(v1_paid.router, prefix="/v1", tags=["Anchoring and paid knowledge"])
app.include_router(v1_paid.public_router, prefix="/v1", tags=["Anchoring and paid knowledge"])
app.include_router(v1_keys.router, prefix="/v1", tags=["Keys and identity"])
app.include_router(v1_accounts.router, prefix="/v1", tags=["Accounts and team"])
app.include_router(v1_billing.router, prefix="/v1", tags=["Billing"])
app.include_router(v1_billing.public_router, prefix="/v1", tags=["Billing"])
app.include_router(v1_admin.router, prefix="/v1/admin", tags=["Platform admin"])
app.include_router(v1_admin.cron_router, prefix="/v1/admin")
app.include_router(mcp.router, prefix="/mcp", tags=["MCP (agents)"])
app.include_router(demo.router, prefix="/sandbox", tags=["Sandbox (public sample libraries)"])
app.include_router(demo.router, prefix="/demo", include_in_schema=False)   # pre-2.0 path
app.include_router(ingest.router, prefix="/ingest", tags=["Ingestion jobs"])
app.include_router(feedback.router, prefix="/feedback", tags=["Feedback"])
app.include_router(debug.router, prefix="/debug", tags=["Debug"])
# Pre-v1 paths, kept for existing integrations (same handlers, default tenant for the platform key).
app.include_router(retrieval.router, prefix="/retrieve", tags=["Legacy"], include_in_schema=False)
app.include_router(orchestrator.router, prefix="/ask", tags=["Legacy"], include_in_schema=False)
