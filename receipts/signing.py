"""
Receipt signing: Ed25519 over the canonical JSON of the receipt payload.

Canonical JSON = keys sorted, no insignificant whitespace, UTF-8, no ASCII
escaping. Anyone holding the public key (GET /v1/receipts/public-keys) can
verify a receipt offline, without trusting or even contacting Probative.
"""

import base64
import hashlib
import json
from dataclasses import dataclass
from functools import lru_cache
from typing import Dict, List, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives import hashes, serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey, Ed25519PublicKey
from cryptography.hazmat.primitives.kdf.hkdf import HKDF

from core.config import settings
from core.logger import get_logger

logger = get_logger(__name__)
PAYLOAD_VERSION = "probative.receipt.v2"
# v2 adds per-citation provenance (source, authority, locator, retrieval time) and the reconciliation digest.
SUPPORTED_PAYLOAD_VERSIONS = ("probative.receipt.v1", "probative.receipt.v2")


def canonical_json(payload: dict) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def leaf_hash(payload: dict) -> str:
    return hashlib.sha256(canonical_json(payload)).hexdigest()


def _b64url(raw: bytes) -> str:
    return base64.urlsafe_b64encode(raw).decode().rstrip("=")


def _raw_public(public: Ed25519PublicKey) -> bytes:
    return public.public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def key_id_for(public: Ed25519PublicKey) -> str:
    return hashlib.sha256(_raw_public(public)).hexdigest()[:16]


@dataclass(frozen=True)
class SigningKey:
    private: Ed25519PrivateKey
    key_id: str
    derived: bool


@lru_cache(maxsize=4)
def _load(seed_b64: str, secret: str, unsafe_default: bool = False) -> SigningKey:
    if not seed_b64 and unsafe_default:
        # A key derived from the public default secret could be recomputed by anyone, so receipts could be
        # forged. Use a random per-process key instead: receipts stay unforgeable, but they will not verify
        # after a restart until SECRET_KEY or RECEIPT_SIGNING_KEY is set.
        import os
        logger.error("SECRET_KEY is the default and RECEIPT_SIGNING_KEY is unset: signing receipts with an "
                     "ephemeral key. Set RECEIPT_SIGNING_KEY for receipts that verify across restarts.")
        private = Ed25519PrivateKey.from_private_bytes(os.urandom(32))
        return SigningKey(private=private, key_id=key_id_for(private.public_key()), derived=False)
    if seed_b64:
        seed = base64.b64decode(seed_b64)
        if len(seed) != 32:
            raise ValueError("RECEIPT_SIGNING_KEY must be base64 of exactly 32 bytes")
        private, derived = Ed25519PrivateKey.from_private_bytes(seed), False
    else:
        seed = HKDF(algorithm=hashes.SHA256(), length=32, salt=b"warrant-v1", info=b"receipt-signing").derive(
            secret.encode("utf-8"))
        private, derived = Ed25519PrivateKey.from_private_bytes(seed), True
        logger.info("Receipt signing key derived from SECRET_KEY (set RECEIPT_SIGNING_KEY to manage it separately).")
    return SigningKey(private=private, key_id=key_id_for(private.public_key()), derived=derived)


def signing_key() -> SigningKey:
    unsafe = settings.APP_ENV == "production" and settings.using_default_secret
    return _load(settings.RECEIPT_SIGNING_KEY.strip(), settings.SECRET_KEY, unsafe)


def sign(payload: dict) -> tuple[str, str]:
    """Returns (base64 signature, key id)."""
    key = signing_key()
    return base64.b64encode(key.private.sign(canonical_json(payload))).decode(), key.key_id


def _previous_keys() -> List[Ed25519PublicKey]:
    keys = []
    for item in settings.RECEIPT_PREVIOUS_PUBLIC_KEYS.split(","):
        item = item.strip()
        if item:
            keys.append(Ed25519PublicKey.from_public_bytes(base64.b64decode(item)))
    return keys


def verification_keys() -> Dict[str, Ed25519PublicKey]:
    current = signing_key().private.public_key()
    keys = {key_id_for(current): current}
    for public in _previous_keys():
        keys[key_id_for(public)] = public
    return keys


def verify_signature(payload: dict, signature_b64: str, key_id: Optional[str] = None) -> tuple[bool, Optional[str]]:
    """Returns (valid, key id that verified it)."""
    try:
        signature = base64.b64decode(signature_b64, validate=True)
    except (ValueError, TypeError):
        return False, None
    message = canonical_json(payload)
    candidates = verification_keys()
    if key_id:
        candidates = {key_id: candidates[key_id]} if key_id in candidates else {}
    for kid, public in candidates.items():
        try:
            public.verify(signature, message)
            return True, kid
        except InvalidSignature:
            continue
    return False, None


def public_key_set() -> dict:
    """JWKS-style document of every key that verifies receipts."""
    current_id = signing_key().key_id
    keys = []
    for kid, public in verification_keys().items():
        raw = _raw_public(public)
        keys.append({"kid": kid, "kty": "OKP", "crv": "Ed25519", "alg": "EdDSA", "use": "sig",
                     "x": _b64url(raw), "public_key_base64": base64.b64encode(raw).decode(),
                     "status": "current" if kid == current_id else "retired"})
    return {"payload_version": PAYLOAD_VERSION, "supported_payload_versions": list(SUPPORTED_PAYLOAD_VERSIONS),
            "canonicalization": "JSON, sorted keys, separators (',', ':'), UTF-8",
            "keys": keys}
