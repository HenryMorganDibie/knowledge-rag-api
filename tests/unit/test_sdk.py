"""SDKs: Python offline verification, and cross-language agreement with the TypeScript SDK."""

import json
import shutil
import subprocess
import sys
import time
from pathlib import Path

import pytest

from drift.webhooks import signature_header
from receipts import merkle, signing

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "sdk" / "python"))

from probative import canonical_json, verify_merkle_proof, verify_receipt_offline, verify_webhook  # noqa: E402

TRICKY = {
    "v": "probative.receipt.v1", "receipt_id": "rcpt_abc", "tenant_id": "t",
    "answer_sha256": "a" * 64, "query_sha256": "b" * 64,
    "principal": {"kind": "user_token", "subject_ref": None, "acl_groups": ["compliance-team", "Zürich desk"]},
    "citations": [{"index": 1, "external_id": 'path/with "quotes"\nand newline\ttab', "revision_number": 3,
                   "content_hash": "c" * 64}],
    "model": "extractive", "verification": {"status": "verified", "claims_total": 2, "claims_supported": 2},
    "issued_at": "2026-11-30T12:00:00.000Z", "note": "émoji 🧾 and   separator",
}


def _signed():
    sig, kid = signing.sign(TRICKY)
    return {"payload": TRICKY, "signature": sig, "key_id": kid}


def test_python_sdk_matches_server_canonicalisation_and_verifies():
    assert canonical_json(TRICKY) == signing.canonical_json(TRICKY)
    keys = signing.public_key_set()
    receipt = _signed()
    assert verify_receipt_offline(receipt, keys)
    assert not verify_receipt_offline({**receipt, "payload": {**TRICKY, "model": "gpt"}}, keys)


def test_merkle_proofs_for_every_leaf_and_tree_size():
    for n in (1, 2, 3, 5, 8, 13):
        leaves = [signing.leaf_hash({"i": i}) for i in range(n)]
        root = merkle.merkle_root(leaves)
        for i, leaf in enumerate(leaves):
            proof = merkle.merkle_proof(leaves, i)
            assert merkle.verify_proof(leaf, proof, root)
            assert verify_merkle_proof(leaf, proof, root)            # SDK agrees with server
        assert not verify_merkle_proof(leaves[0], merkle.merkle_proof(leaves, 0), "00" * 32)


def test_merkle_leaf_cannot_masquerade_as_interior_node():
    leaves = [signing.leaf_hash({"i": i}) for i in range(4)]
    levels = merkle.build_levels(leaves)
    fake_leaf = levels[1][0].hex()   # an interior node presented as a leaf
    assert not merkle.verify_proof(fake_leaf, merkle.merkle_proof(leaves, 0)[1:], merkle.merkle_root(leaves))


def test_python_sdk_webhook_verification():
    body = b'{"type":"ping"}'
    assert verify_webhook("whsec_x", body, signature_header("whsec_x", body))
    assert not verify_webhook("whsec_x", body, signature_header("whsec_x", body, timestamp=int(time.time()) - 999))


@pytest.mark.skipif(not shutil.which("node"), reason="node not installed")
def test_typescript_sdk_agrees_with_python(tmp_path):
    leaves = [signing.leaf_hash({"i": i}) for i in range(5)]
    t = int(time.time())
    body = '{"type":"drift.detected","data":{"receipts_affected":3}}'
    vectors = {
        "receipt": _signed(), "keys": signing.public_key_set(),
        "canonical": signing.canonical_json(TRICKY).decode("utf-8"),
        "merkle": {"leaf": leaves[3], "proof": merkle.merkle_proof(leaves, 3), "root": merkle.merkle_root(leaves)},
        "webhook": {"secret": "whsec_x", "body": body, "header": signature_header("whsec_x", body.encode(), t), "t": t},
    }
    path = tmp_path / "vectors.json"
    path.write_text(json.dumps(vectors, ensure_ascii=False), encoding="utf-8")
    proc = subprocess.run(["node", "--experimental-strip-types", "--test", "test/sdk.test.ts"],
                          cwd=ROOT / "sdk" / "typescript", capture_output=True, text=True, timeout=120,
                          env={"PROBATIVE_VECTORS": str(path), "PATH": "/usr/bin:/usr/local/bin:/bin"})
    assert proc.returncode == 0, proc.stdout[-2000:] + proc.stderr[-2000:]
    assert "# pass 5" in proc.stdout and "# fail 0" in proc.stdout
