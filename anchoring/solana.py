"""
Minimal Solana client for anchoring: builds, signs and submits a legacy
transaction carrying one SPL Memo instruction. No SDK dependency; the wire
format is checked against the reference implementation in tests.

Wire format (legacy message):
  header            [num_required_signatures, num_readonly_signed, num_readonly_unsigned]
  account keys      compact-u16 length, then 32-byte keys (payer first, memo program last)
  recent blockhash  32 bytes
  instructions      compact-u16 length; each: program index (u8), account indexes, data
Transaction = compact-u16 signature count + 64-byte signatures + message.
"""

import base64
import json
from typing import List, Optional, Tuple

import httpx
from cryptography.hazmat.primitives import serialization
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

MEMO_PROGRAM_ID = "MemoSq4gqABAXKb96qnH8TysNcWxMyWCqXgDLGmfcHr"
_ALPHABET = "123456789ABCDEFGHJKLMNPQRSTUVWXYZabcdefghijkmnopqrstuvwxyz"
_INDEX = {c: i for i, c in enumerate(_ALPHABET)}


class SolanaError(RuntimeError):
    pass


def b58encode(data: bytes) -> str:
    n = int.from_bytes(data, "big")
    out = ""
    while n:
        n, r = divmod(n, 58)
        out = _ALPHABET[r] + out
    pad = len(data) - len(data.lstrip(b"\0"))
    return "1" * pad + out


def b58decode(text: str) -> bytes:
    n = 0
    for c in text:
        if c not in _INDEX:
            raise ValueError(f"invalid base58 character {c!r}")
        n = n * 58 + _INDEX[c]
    raw = n.to_bytes((n.bit_length() + 7) // 8, "big") if n else b""
    pad = len(text) - len(text.lstrip("1"))
    return b"\0" * pad + raw


def compact_u16(n: int) -> bytes:
    out = bytearray()
    while True:
        byte = n & 0x7F
        n >>= 7
        if n:
            out.append(byte | 0x80)
        else:
            out.append(byte)
            return bytes(out)


def load_keypair(secret: str) -> Ed25519PrivateKey:
    """Accepts the solana-keygen JSON array (64 bytes) or a base58 64/32-byte secret."""
    secret = secret.strip()
    raw = bytes(json.loads(secret)) if secret.startswith("[") else b58decode(secret)
    if len(raw) not in (32, 64):
        raise ValueError("Solana keypair must be 32 or 64 bytes")
    return Ed25519PrivateKey.from_private_bytes(raw[:32])


def public_key(key: Ed25519PrivateKey) -> bytes:
    return key.public_key().public_bytes(serialization.Encoding.Raw, serialization.PublicFormat.Raw)


def memo_message(payer: bytes, blockhash: bytes, memo: bytes) -> bytes:
    if len(payer) != 32 or len(blockhash) != 32:
        raise ValueError("payer and blockhash must be 32 bytes")
    if len(memo) > 566:
        raise ValueError("memo too long")
    program = b58decode(MEMO_PROGRAM_ID)
    header = bytes([1, 0, 1])                  # payer signs; memo program is read-only unsigned
    keys = compact_u16(2) + payer + program
    # The payer is passed as a signer account so the memo is attributable to the anchoring key.
    instruction = bytes([1]) + compact_u16(1) + bytes([0]) + compact_u16(len(memo)) + memo
    return header + keys + blockhash + compact_u16(1) + instruction


def sign_transaction(key: Ed25519PrivateKey, message: bytes) -> Tuple[bytes, str]:
    signature = key.sign(message)
    return compact_u16(1) + signature + message, b58encode(signature)


class SolanaRPC:
    def __init__(self, url: str, transport: Optional[httpx.AsyncBaseTransport] = None, timeout: float = 20.0):
        self.url = url
        self.transport = transport
        self.timeout = timeout

    async def call(self, method: str, params: List) -> dict:
        async with httpx.AsyncClient(timeout=self.timeout, transport=self.transport) as client:
            try:
                resp = await client.post(self.url, json={"jsonrpc": "2.0", "id": 1, "method": method, "params": params})
            except httpx.HTTPError as e:
                raise SolanaError(f"RPC unreachable ({type(e).__name__})") from e
        body = resp.json()
        if "error" in body:
            raise SolanaError(f"RPC error: {body['error'].get('message', body['error'])}")
        return body["result"]

    async def latest_blockhash(self) -> bytes:
        result = await self.call("getLatestBlockhash", [{"commitment": "finalized"}])
        return b58decode(result["value"]["blockhash"])

    async def send(self, tx: bytes) -> str:
        return await self.call("sendTransaction", [base64.b64encode(tx).decode(),
                                                   {"encoding": "base64", "preflightCommitment": "confirmed"}])

    async def status(self, signature: str) -> Optional[dict]:
        result = await self.call("getSignatureStatuses", [[signature], {"searchTransactionHistory": True}])
        return (result.get("value") or [None])[0]


async def submit_memo(rpc: SolanaRPC, key: Ed25519PrivateKey, memo: str) -> str:
    blockhash = await rpc.latest_blockhash()
    tx, expected = sign_transaction(key, memo_message(public_key(key), blockhash, memo.encode("utf-8")))
    signature = await rpc.send(tx)
    if signature != expected:
        raise SolanaError("RPC returned an unexpected transaction signature")
    return signature


def explorer_url(signature: str, network: str) -> str:
    cluster = "" if network == "solana" else f"?cluster={network.replace('solana-', '')}"
    return f"https://explorer.solana.com/tx/{signature}{cluster}"
