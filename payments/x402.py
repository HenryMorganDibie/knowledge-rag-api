"""
x402: HTTP 402 payments for paid knowledge endpoints.

Flow (x402 version 1, "exact" scheme):
  1. Agent calls a paid endpoint without payment -> 402 with paymentRequirements.
  2. Agent pays: it sends the request again with an X-PAYMENT header
     (base64 JSON payment payload, e.g. a signed USDC transfer on Solana).
  3. Probative asks the facilitator to /verify the payment, does the work,
     asks the facilitator to /settle, and returns the answer with an
     X-PAYMENT-RESPONSE header. If settlement fails, no answer is returned.

Probative never holds keys or funds: payment goes straight to the publisher's
address; verification and settlement are the facilitator's job.
"""

import base64
import json
from decimal import Decimal, InvalidOperation
from typing import Optional

import httpx

from core.config import settings

X402_VERSION = 1
USDC = {"solana": "EPjFWdd5AufqSSqeM2qN1xzybapC8G4wEGGkZwyTDt1v",
        "solana-devnet": "4zMMC9srt5Ri5X14GAgXhaHii3GnPAEERYPJgZJDncDU"}
USDC_DECIMALS = 6

_transport: Optional[httpx.AsyncBaseTransport] = None   # tests inject a mock facilitator


class PaymentError(Exception):
    def __init__(self, message: str, status: int = 402):
        super().__init__(message)
        self.status = status


def usdc_to_atomic(amount: str) -> int:
    try:
        value = Decimal(amount)
    except InvalidOperation:
        raise ValueError("price must be a decimal string, e.g. \"0.05\"")
    if value <= 0 or value > Decimal("1000") or value.as_tuple().exponent < -USDC_DECIMALS:
        raise ValueError("price must be between 0.000001 and 1000 USDC with at most 6 decimals")
    return int(value * (10 ** USDC_DECIMALS))


def atomic_to_usdc(atomic: int) -> str:
    return format(Decimal(atomic) / (10 ** USDC_DECIMALS), "f")


def requirements(listing, resource_url: str) -> dict:
    extra = {"name": "USDC", "decimals": USDC_DECIMALS}
    if settings.X402_FEE_PAYER:
        extra["feePayer"] = settings.X402_FEE_PAYER
    return {
        "scheme": "exact", "network": listing.network, "maxAmountRequired": str(listing.price_atomic),
        "resource": resource_url, "description": f"{listing.title}: one verified, receipted answer",
        "mimeType": "application/json", "payTo": listing.pay_to,
        "maxTimeoutSeconds": settings.X402_MAX_TIMEOUT_SECONDS, "asset": listing.asset, "extra": extra,
    }


def payment_required_body(reqs: dict, error: str) -> dict:
    return {"x402Version": X402_VERSION, "error": error, "accepts": [reqs]}


def decode_payment_header(header: str) -> dict:
    try:
        payload = json.loads(base64.b64decode(header, validate=True))
    except (ValueError, TypeError):
        raise PaymentError("X-PAYMENT header is not valid base64 JSON")
    if not isinstance(payload, dict) or payload.get("x402Version") != X402_VERSION:
        raise PaymentError("Unsupported x402 version")
    return payload


async def _facilitator(path: str, payment: dict, reqs: dict) -> dict:
    if not settings.X402_FACILITATOR_URL:
        raise PaymentError("Paid endpoints are not configured on this deployment", status=503)
    url = settings.X402_FACILITATOR_URL.rstrip("/") + path
    body = {"x402Version": X402_VERSION, "paymentPayload": payment, "paymentRequirements": reqs}
    try:
        async with httpx.AsyncClient(timeout=30, transport=_transport) as client:
            resp = await client.post(url, json=body)
    except httpx.HTTPError as e:
        raise PaymentError(f"Payment facilitator unreachable ({type(e).__name__})", status=502)
    if resp.status_code >= 500:
        raise PaymentError("Payment facilitator error", status=502)
    return resp.json()


async def verify(payment: dict, reqs: dict) -> str:
    """Returns the payer address, or raises PaymentError."""
    if payment.get("scheme") != reqs["scheme"] or payment.get("network") != reqs["network"]:
        raise PaymentError("Payment scheme or network does not match the requirements")
    result = await _facilitator("/verify", payment, reqs)
    if not result.get("isValid"):
        raise PaymentError(f"Payment invalid: {result.get('invalidReason') or 'rejected by facilitator'}")
    return str(result.get("payer") or "")


async def settle(payment: dict, reqs: dict) -> dict:
    result = await _facilitator("/settle", payment, reqs)
    if not result.get("success"):
        raise PaymentError(f"Payment settlement failed: {result.get('errorReason') or 'unknown'}")
    return result


def payment_response_header(settlement: dict) -> str:
    return base64.b64encode(json.dumps(settlement, separators=(",", ":")).encode()).decode()
