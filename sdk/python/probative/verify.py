"""
Offline verification. These functions never contact a server: give them the
receipt and the public keys (fetched once from /v1/receipts/public-keys and
pinned), and they prove the receipt was issued by that Probative deployment and
has not been altered.
"""

import base64
import hashlib
import hmac
import json
import time
from typing import Iterable, List, Mapping, Optional

from cryptography.exceptions import InvalidSignature
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PublicKey


def canonical_json(payload: Mapping) -> bytes:
    return json.dumps(payload, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode("utf-8")


def _keys(public_keys) -> dict:
    if isinstance(public_keys, Mapping) and "keys" in public_keys:
        public_keys = public_keys["keys"]
    out = {}
    for k in public_keys:
        raw = base64.b64decode(k["public_key_base64"]) if "public_key_base64" in k else \
            base64.urlsafe_b64decode(k["x"] + "=" * (-len(k["x"]) % 4))
        out[k["kid"]] = Ed25519PublicKey.from_public_bytes(raw)
    return out


def verify_receipt_offline(receipt: Mapping, public_keys) -> bool:
    """receipt: {"payload", "signature", "key_id"} as returned by /v1/ask. public_keys: the key set document."""
    keys = _keys(public_keys)
    candidates = [keys[receipt["key_id"]]] if receipt.get("key_id") in keys else list(keys.values())
    try:
        signature = base64.b64decode(receipt["signature"], validate=True)
    except (ValueError, TypeError, KeyError):
        return False
    message = canonical_json(receipt["payload"])
    for key in candidates:
        try:
            key.verify(signature, message)
            return True
        except InvalidSignature:
            continue
    return False


def receipt_leaf_hash(payload: Mapping) -> str:
    return hashlib.sha256(canonical_json(payload)).hexdigest()


def verify_merkle_proof(leaf_hash: str, proof: Iterable[Mapping], root: str) -> bool:
    """
    proof: [{"position": "left"|"right", "hash": hex}, ...] from the leaf up.
    Interior nodes are sha256(0x01 || left || right); leaves are sha256(0x00 || leaf_hash bytes).
    """
    node = hashlib.sha256(b"\x00" + bytes.fromhex(leaf_hash)).digest()
    for step in proof:
        sibling = bytes.fromhex(step["hash"])
        pair = sibling + node if step["position"] == "left" else node + sibling
        node = hashlib.sha256(b"\x01" + pair).digest()
    return hmac.compare_digest(node.hex(), root)


def verify_webhook(secret: str, body: bytes, signature_header: str, tolerance_seconds: int = 300,
                   now: Optional[float] = None) -> bool:
    """Check a Probative-Signature header (t=<unix>,v1=<hex hmac>) over the raw request body."""
    try:
        parts = dict(p.split("=", 1) for p in signature_header.split(","))
        t = int(parts["t"])
    except (ValueError, KeyError):
        return False
    if abs((now or time.time()) - t) > tolerance_seconds:
        return False
    expected = hmac.new(secret.encode(), f"{t}.".encode() + body, hashlib.sha256).hexdigest()
    return hmac.compare_digest(expected, parts.get("v1", ""))


__all__: List[str] = ["canonical_json", "verify_receipt_offline", "receipt_leaf_hash", "verify_merkle_proof",
                      "verify_webhook"]
