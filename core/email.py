"""
Transactional email: SendByte (SENDBYTE_API_KEY) or Resend (RESEND_API_KEY),
chosen by EMAIL_PROVIDER (auto picks whichever key is set, SendByte first).
Without a provider messages are only logged, which is enough for local
development but not for production (sign-up refuses to start there).
"""

import uuid
from dataclasses import dataclass
from typing import Optional

import httpx

from core.config import settings
from core.logger import get_logger

logger = get_logger(__name__)
RESEND_URL = "https://api.resend.com/emails"
SENDBYTE_PATH = "/v1/emails"

# Tests inject an httpx.MockTransport.
_transport: Optional[httpx.AsyncBaseTransport] = None


class EmailNotConfigured(RuntimeError):
    pass


@dataclass
class SentEmail:
    provider: str
    id: Optional[str] = None


def provider() -> str:
    """sendbyte | resend | log"""
    choice = settings.EMAIL_PROVIDER.strip().lower()
    if choice == "sendbyte" or (choice == "auto" and settings.SENDBYTE_API_KEY):
        return "sendbyte" if settings.SENDBYTE_API_KEY else "log"
    if choice == "resend" or (choice == "auto" and settings.RESEND_API_KEY):
        return "resend" if settings.RESEND_API_KEY else "log"
    return "log"


def email_configured() -> bool:
    return provider() != "log"


async def _send_sendbyte(to: str, subject: str, html: str, text: str) -> SentEmail:
    body = {"from": settings.EMAIL_FROM, "to": to, "subject": subject, "html": html, "text": text,
            "idempotency_key": str(uuid.uuid4()), "tags": ["auth"]}
    headers = {"authorization": f"Bearer {settings.SENDBYTE_API_KEY}", "content-type": "application/json",
               "user-agent": "probative-api"}
    url = settings.SENDBYTE_BASE_URL.rstrip("/") + SENDBYTE_PATH
    resp = None
    async with httpx.AsyncClient(timeout=15.0, transport=_transport) as client:
        for attempt in range(2):   # the idempotency key makes a retry safe
            try:
                resp = await client.post(url, headers=headers, json=body)
            except httpx.HTTPError as e:
                if attempt == 0:
                    continue
                raise RuntimeError(f"email provider unreachable ({type(e).__name__})") from e
            if resp.status_code in (429, 500, 502, 503) and attempt == 0:
                continue
            break
    if resp is None or resp.status_code >= 300:
        detail = ""
        try:
            err = (resp.json() or {}).get("error") or {}
            detail = f"{err.get('code')}: {err.get('message')}"
        except Exception:
            pass
        logger.error(f"SendByte rejected an email (HTTP {getattr(resp, 'status_code', '?')}) {detail}")
        raise RuntimeError(f"email provider returned HTTP {getattr(resp, 'status_code', '?')}")
    try:
        sent_id = (resp.json() or {}).get("id")
    except ValueError:
        sent_id = None
    return SentEmail(provider="sendbyte", id=sent_id)


async def send_email(to: str, subject: str, html: str, text: str) -> SentEmail:
    which = provider()
    if which == "log":
        if settings.APP_ENV == "production":
            raise EmailNotConfigured("no email provider is configured (SENDBYTE_API_KEY or RESEND_API_KEY)")
        logger.info(f"[email not sent: no provider] to={to} subject={subject!r}")
        return SentEmail(provider="log")
    if which == "sendbyte":
        return await _send_sendbyte(to, subject, html, text)
    async with httpx.AsyncClient(timeout=15.0, transport=_transport) as client:
        resp = await client.post(RESEND_URL, headers={"Authorization": f"Bearer {settings.RESEND_API_KEY}"},
                                 json={"from": settings.EMAIL_FROM, "to": [to], "subject": subject,
                                       "html": html, "text": text})
    if resp.status_code >= 300:
        logger.error(f"Resend rejected an email (HTTP {resp.status_code}): {resp.text[:300]}")
        raise RuntimeError(f"email provider returned HTTP {resp.status_code}")
    return SentEmail(provider="resend", id=(resp.json() or {}).get("id"))


def link_email(purpose: str, link: str, workspace: Optional[str] = None) -> tuple[str, str, str]:
    """Returns (subject, html, text) for a sign-up, sign-in or invitation link."""
    minutes = settings.LOGIN_TOKEN_TTL_MINUTES
    if purpose == "signup":
        subject, lead, cta = "Confirm your Probative workspace", \
            f"Confirm your email to create {workspace or 'your workspace'} on Probative.", "Create workspace"
    elif purpose == "invite":
        subject, lead, cta = f"You have been invited to {workspace} on Probative", \
            f"You have been invited to join {workspace} on Probative.", "Accept invitation"
    else:
        subject, lead, cta = "Your Probative sign-in link", "Use this link to sign in to Probative.", "Sign in"
    text = f"{lead}\n\n{link}\n\nThe link works once and expires in {minutes} minutes. " \
           "If you did not request it, ignore this email."
    html = f"""<div style="font-family:Inter,system-ui,sans-serif;max-width:480px;margin:0 auto;padding:24px;color:#0b0d12">
<p style="font-size:15px;line-height:1.5">{lead}</p>
<p><a href="{link}" style="display:inline-block;background:#0b0d12;color:#fff;padding:10px 18px;border-radius:8px;
text-decoration:none;font-weight:600">{cta}</a></p>
<p style="font-size:13px;color:#5b6170">The link works once and expires in {minutes} minutes.
If you did not request it, ignore this email.</p></div>"""
    return subject, html, text
