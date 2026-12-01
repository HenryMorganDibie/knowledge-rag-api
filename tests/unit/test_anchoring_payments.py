"""Solana memo transactions, base58, and x402 helpers."""

import base64
import json
import os

import httpx
import pytest
from cryptography.hazmat.primitives.asymmetric.ed25519 import Ed25519PrivateKey

from anchoring import solana
from payments import x402


def test_base58_round_trip_and_known_vectors():
    assert len(solana.b58decode(solana.MEMO_PROGRAM_ID)) == 32
    assert solana.b58encode(solana.b58decode(solana.MEMO_PROGRAM_ID)) == solana.MEMO_PROGRAM_ID
    assert solana.b58encode(b"\0\0\x01") == "112"
    assert solana.b58decode("11111111111111111111111111111111") == b"\0" * 32     # system program
    with pytest.raises(ValueError):
        solana.b58decode("0OIl")


@pytest.mark.parametrize("n,encoded", [(0, b"\x00"), (127, b"\x7f"), (128, b"\x80\x01"), (16383, b"\xff\x7f"),
                                       (16384, b"\x80\x80\x01")])
def test_compact_u16(n, encoded):
    assert solana.compact_u16(n) == encoded


def test_keypair_formats():
    seed = os.urandom(32)
    key = Ed25519PrivateKey.from_private_bytes(seed)
    full = seed + solana.public_key(key)
    a = solana.load_keypair(json.dumps(list(full)))
    b = solana.load_keypair(solana.b58encode(full))
    assert solana.public_key(a) == solana.public_key(b) == solana.public_key(key)


def test_memo_transaction_matches_reference_implementation():
    solders = pytest.importorskip("solders.transaction")
    key = Ed25519PrivateKey.from_private_bytes(os.urandom(32))
    tx, signature = solana.sign_transaction(key, solana.memo_message(solana.public_key(key), os.urandom(32),
                                                                     b"probative:v1:" + b"ab" * 32 + b":3"))
    parsed = solders.Transaction.from_bytes(tx)
    parsed.verify()                                            # raises if the signature is invalid
    assert str(parsed.signatures[0]) == signature
    assert str(parsed.message.account_keys[1]) == solana.MEMO_PROGRAM_ID
    ix = parsed.message.instructions[0]
    assert ix.program_id_index == 1 and list(ix.accounts) == [0] and bytes(ix.data).startswith(b"probative:v1:")


@pytest.mark.asyncio
async def test_submit_memo_uses_rpc_and_checks_signature():
    key = Ed25519PrivateKey.from_private_bytes(os.urandom(32))
    blockhash = solana.b58encode(os.urandom(32))
    sent = {}

    def handler(request):
        body = json.loads(request.content)
        if body["method"] == "getLatestBlockhash":
            return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": {"value": {"blockhash": blockhash}}})
        raw = base64.b64decode(body["params"][0])
        sent["tx"] = raw
        return httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "result": solana.b58encode(raw[1:65])})

    rpc = solana.SolanaRPC("https://rpc.example", transport=httpx.MockTransport(handler))
    sig = await solana.submit_memo(rpc, key, "probative:v1:root:1")
    assert sig == solana.b58encode(sent["tx"][1:65]) and b"probative:v1:root:1" in sent["tx"]

    failing = solana.SolanaRPC("https://rpc.example", transport=httpx.MockTransport(
        lambda r: httpx.Response(200, json={"jsonrpc": "2.0", "id": 1, "error": {"message": "blockhash not found"}})))
    with pytest.raises(solana.SolanaError, match="blockhash"):
        await solana.submit_memo(failing, key, "m")


def test_usdc_amounts():
    assert x402.usdc_to_atomic("0.05") == 50_000 and x402.atomic_to_usdc(50_000) == "0.05"
    for bad in ("0", "-1", "0.0000001", "abc", "5000"):
        with pytest.raises(ValueError):
            x402.usdc_to_atomic(bad)


def test_payment_header_decoding():
    good = base64.b64encode(json.dumps({"x402Version": 1, "scheme": "exact"}).encode()).decode()
    assert x402.decode_payment_header(good)["scheme"] == "exact"
    for bad in ("%%%", base64.b64encode(b"[1]").decode(), base64.b64encode(b'{"x402Version":2}').decode()):
        with pytest.raises(x402.PaymentError):
            x402.decode_payment_header(bad)
