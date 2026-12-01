"""
Transactional email. Resend when RESEND_API_KEY is set; otherwise messages
are logged, which is enough for local development but not for production
(sign-up refuses to start there without a provider).
"""

from dataclasses import dataclass
from typing import Optional

import httpx

from core.config import settings
from core.logger import get_logger

logger = get_logger(__name__)
RESEND_URL = "https://api.resend.com/emails"

# Tests inject an httpx.MockTransport.
_transport: Optional[httpx.AsyncBaseTransport] = None


class EmailNotConfigured(RuntimeError):
    pass


@dataclass
class SentEmail:
    provider: str
    id: Optional[str] = None


def email_configured() -> bool:
    return bool(settings.RESEND_API_KEY)


async def send_email(to: str, subject: str, html: str, text: str) -> SentEmail:
    if not settings.RESEND_API_KEY:
        if settings.APP_ENV == "production":
            raise EmailNotConfigured("RESEND_API_KEY is not set")
        logger.info(f"[email not sent: no provider] to={to} subject={subject!r}")
        return SentEmail(provider="log")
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
