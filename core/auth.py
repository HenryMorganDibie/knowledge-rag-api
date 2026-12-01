"""
Authentication and authorisation for Probative.

Three kinds of credential resolve to a Principal (tenant + scopes + identity):

1. Tenant API key  `prb_<prefix>_<secret>`  (X-API-Key or Authorization: Bearer)
   Server-to-server. May assert end-user ACL groups in a request body, because
   the tenant's backend has authenticated its own user.
2. End-user token  (JWT, HS256, minted by POST /v1/auth/user-tokens)
   For browsers and agents acting for one person. Groups come from the signed
   token; anything in the request body is ignored. Scope is query-only.
3. Platform admin key  SERVICE_API_KEY
   Operates the platform (tenants, keys, scheduler) and acts on the default
   tenant, so single-tenant deployments keep working unchanged.
"""

import base64
import hashlib
import hmac
import secrets
import time
import uuid
from dataclasses import dataclass, field
from typing import AsyncIterator, FrozenSet, List, Optional, Tuple

import jwt
from cryptography.hazmat.primitives import hashes
from cryptography.hazmat.primitives.kdf.hkdf import HKDF
from fastapi import Depends, HTTPException, Request
from sqlalchemy import select
from sqlalchemy.ext.asyncio import AsyncSession

from core.config import settings
from core.database import AsyncSessionLocal, database_configured, tenant_session
from core.models import DEFAULT_TENANT_ID, ApiKey, Tenant, utcnow

API_KEY_PREFIX = "prb_"
# Keys issued before the rename to Probative keep working.
LEGACY_API_KEY_PREFIXES = ("wrt_",)
ACCEPTED_KEY_PREFIXES = (API_KEY_PREFIX,) + LEGACY_API_KEY_PREFIXES
TOKEN_ISSUER = "probative"
TOKEN_AUDIENCE = "probative-api"

ALL_SCOPES: FrozenSet[str] = frozenset({
    "query",        # retrieve, ask, verify receipts
    "ingest",       # documents, sync jobs
    "feedback",
    "debug",        # retrieval traces
    "receipts",     # list and read receipts
    "drift",        # drift events, reports, analysis
    "webhooks",
    "connectors",
    "keys",         # manage this tenant's API keys and mint user tokens
    "billing",      # paid knowledge listings and payment ledger
})
USER_TOKEN_SCOPES: FrozenSet[str] = frozenset({"query"})


@dataclass(frozen=True)
class Principal:
    tenant_id: uuid.UUID
    kind: str                                   # platform_admin | api_key | user_token | paid | anonymous
    scopes: FrozenSet[str]
    subject: Optional[str] = None               # end-user id for user tokens
    token_groups: Tuple[str, ...] = field(default_factory=tuple)
    key_id: Optional[uuid.UUID] = None

    @property
    def is_platform_admin(self) -> bool:
        return self.kind == "platform_admin"

    def has(self, scope: str) -> bool:
        return scope in self.scopes

    def resolve_groups(self, requested: Optional[List[str]]) -> List[str]:
        """
        Which ACL groups this request may use. Fails closed:
        - user tokens: exactly the groups in the signed token;
        - server keys: what the trusted backend asserts;
        - anonymous: none (public content only).
        """
        if self.kind in ("user_token", "paid"):
            return list(self.token_groups)
        if self.kind in ("api_key", "platform_admin"):
            return list(requested or [])
        return []

    @property
    def subject_ref(self) -> Optional[str]:
        """A pseudonymous reference to the end user, safe to put on receipts."""
        if not self.subject:
            return None
        return hashlib.sha256(f"{self.tenant_id}:{self.subject}".encode()).hexdigest()[:24]


def _derive_key(info: bytes, length: int = 32) -> bytes:
    return HKDF(algorithm=hashes.SHA256(), length=length, salt=b"warrant-v1", info=info).derive(
        settings.SECRET_KEY.encode("utf-8")
    )


# --------------------------------------------------------------------------- API keys

def hash_secret(secret: str) -> str:
    # Keys carry 256 bits of entropy, so a fast hash is appropriate (no stretching needed).
    return hashlib.sha256(secret.encode("utf-8")).hexdigest()


def generate_api_key() -> Tuple[str, str, str]:
    """Returns (plaintext key, lookup prefix, stored hash)."""
    prefix = base64.b32encode(secrets.token_bytes(5)).decode().lower().rstrip("=")
    secret = secrets.token_urlsafe(32)
    plaintext = f"{API_KEY_PREFIX}{prefix}_{secret}"
    return plaintext, prefix, hash_secret(plaintext)


def _parse_api_key(credential: str) -> Optional[str]:
    used = next((p for p in ACCEPTED_KEY_PREFIXES if credential.startswith(p)), None)
    if used is None:
        return None
    rest = credential[len(used):]
    prefix, sep, secret = rest.partition("_")
    if not sep or not prefix or not secret or len(prefix) > 16:
        return None
    return prefix


async def _api_key_principal(credential: str) -> Principal:
    prefix = _parse_api_key(credential)
    if prefix is None:
        raise HTTPException(status_code=401, detail="Malformed API key.")
    if not database_configured():
        raise HTTPException(status_code=503, detail="Tenant API keys need a database; DATABASE_URL is not configured.")
    async with AsyncSessionLocal() as db:
        row = (await db.execute(
            select(ApiKey, Tenant).join(Tenant, Tenant.id == ApiKey.tenant_id).where(ApiKey.prefix == prefix)
        )).first()
        if row is None:
            raise HTTPException(status_code=401, detail="Invalid API key.")
        key, tenant = row
        if not hmac.compare_digest(key.key_hash, hash_secret(credential)):
            raise HTTPException(status_code=401, detail="Invalid API key.")
        if key.revoked_at is not None or not tenant.is_active:
            raise HTTPException(status_code=401, detail="API key revoked or tenant inactive.")
        now = utcnow()
        if key.last_used_at is None or (now - key.last_used_at).total_seconds() > 300:
            key.last_used_at = now
            await db.commit()
        return Principal(tenant_id=key.tenant_id, kind="api_key",
                         scopes=frozenset(key.scopes or []) & ALL_SCOPES, key_id=key.id)


# --------------------------------------------------------------------------- user tokens

def mint_user_token(tenant_id: uuid.UUID, subject: str, groups: List[str], ttl_seconds: int) -> Tuple[str, int]:
    if settings.APP_ENV == "production" and settings.using_default_secret:
        raise HTTPException(status_code=503, detail="SECRET_KEY must be set before user tokens can be issued.")
    now = int(time.time())
    exp = now + ttl_seconds
    claims = {
        "iss": TOKEN_ISSUER, "aud": TOKEN_AUDIENCE, "sub": subject, "tid": str(tenant_id),
        "grp": list(groups), "scp": sorted(USER_TOKEN_SCOPES), "iat": now, "exp": exp,
        "jti": uuid.uuid4().hex,
    }
    return jwt.encode(claims, _derive_key(b"user-token"), algorithm="HS256"), exp


def _user_token_principal(token: str) -> Principal:
    try:
        claims = jwt.decode(token, _derive_key(b"user-token"), algorithms=["HS256"],
                            audience=TOKEN_AUDIENCE, issuer=TOKEN_ISSUER,
                            options={"require": ["exp", "sub", "tid", "aud", "iss"]})
    except jwt.ExpiredSignatureError:
        raise HTTPException(status_code=401, detail="User token expired.")
    except jwt.PyJWTError:
        raise HTTPException(status_code=401, detail="Invalid user token.")
    groups = claims.get("grp") or []
    if not isinstance(groups, list) or not all(isinstance(g, str) for g in groups):
        raise HTTPException(status_code=401, detail="Invalid user token.")
    return Principal(tenant_id=uuid.UUID(claims["tid"]), kind="user_token",
                     scopes=frozenset(claims.get("scp") or []) & USER_TOKEN_SCOPES,
                     subject=str(claims["sub"]), token_groups=tuple(groups))


# --------------------------------------------------------------------------- resolution

def presented_credential(request: Request) -> str:
    key = request.headers.get("x-api-key", "").strip()
    if key:
        return key
    auth = request.headers.get("authorization", "")
    if auth[:7].lower() == "bearer ":
        return auth[7:].strip()
    return ""


def _is_platform_key(credential: str) -> bool:
    expected = settings.SERVICE_API_KEY
    return bool(expected) and hmac.compare_digest(credential.encode(), expected.encode())


async def authenticate(request: Request) -> Optional[Principal]:
    credential = presented_credential(request)
    if not credential:
        return None
    if _is_platform_key(credential):
        return Principal(tenant_id=DEFAULT_TENANT_ID, kind="platform_admin", scopes=ALL_SCOPES)
    if credential.startswith(ACCEPTED_KEY_PREFIXES):
        return await _api_key_principal(credential)
    if credential.count(".") == 2:
        return _user_token_principal(credential)
    raise HTTPException(status_code=401, detail="Invalid credential.")


def _no_credential_error(scope: str) -> HTTPException:
    if not settings.SERVICE_API_KEY and not database_configured():
        return HTTPException(status_code=403, detail="This operation is disabled on this deployment "
                                                     "(no SERVICE_API_KEY or tenant keys configured).")
    hint = " Use the /demo endpoints to query the public sample knowledge base." if scope == "query" else ""
    return HTTPException(status_code=401, detail="Live queries require an X-API-Key header or a bearer token "
                         f"on this deployment.{hint}" if scope == "query"
                         else "Missing credential: send X-API-Key or Authorization: Bearer.")


def require(scope: str):
    """Dependency factory: authenticate the caller and require one scope."""

    async def _dependency(request: Request) -> Principal:
        principal = await authenticate(request)
        if principal is None:
            if scope == "query" and settings.ALLOW_ANONYMOUS_LIVE_QUERIES:
                return Principal(tenant_id=DEFAULT_TENANT_ID, kind="anonymous", scopes=frozenset({"query"}))
            raise _no_credential_error(scope)
        if not principal.has(scope):
            raise HTTPException(status_code=403, detail=f"Credential lacks the '{scope}' scope.")
        request.state.principal = principal
        return principal

    return _dependency


async def require_platform_admin(request: Request) -> Principal:
    if not settings.SERVICE_API_KEY:
        raise HTTPException(status_code=403, detail="Platform administration is disabled (no SERVICE_API_KEY configured).")
    principal = await authenticate(request)
    if principal is None or not principal.is_platform_admin:
        raise HTTPException(status_code=401, detail="Platform admin key required.")
    return principal


@dataclass
class Context:
    principal: Principal
    db: AsyncSession

    @property
    def tenant_id(self) -> uuid.UUID:
        return self.principal.tenant_id


def context(scope: str):
    """Dependency factory: an authenticated principal plus a session bound to its tenant."""

    async def _dependency(principal: Principal = Depends(require(scope))) -> AsyncIterator[Context]:
        async with tenant_session(principal.tenant_id) as db:
            yield Context(principal=principal, db=db)

    return _dependency
