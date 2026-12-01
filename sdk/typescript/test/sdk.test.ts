// Run: node --experimental-strip-types --test test/*.test.ts
// Cross-language vectors are produced by the Python test suite (tests/unit/test_sdk.py) via PROBATIVE_VECTORS.
import { test } from "node:test";
import assert from "node:assert/strict";
import { readFileSync } from "node:fs";
import { canonicalJson, verifyMerkleProof, verifyReceiptOffline, verifyWebhook } from "../src/index.ts";

test("canonical JSON sorts keys and drops whitespace", () => {
  assert.equal(canonicalJson({ b: 1, a: [true, null, "x"], c: { z: "é", y: "\n\"" } }),
    '{"a":[true,null,"x"],"b":1,"c":{"y":"\\n\\"","z":"é"}}');
});

const vectorsPath = process.env.PROBATIVE_VECTORS;
if (vectorsPath) {
  const v = JSON.parse(readFileSync(vectorsPath, "utf8"));

  test("canonical JSON matches Python byte for byte", () => {
    assert.equal(canonicalJson(v.receipt.payload), v.canonical);
  });

  test("receipts signed by the server verify offline", async () => {
    assert.equal(await verifyReceiptOffline(v.receipt, v.keys), true);
    const tampered = { ...v.receipt, payload: { ...v.receipt.payload, answer_sha256: "0".repeat(64) } };
    assert.equal(await verifyReceiptOffline(tampered, v.keys), false);
  });

  test("Merkle proofs verify", async () => {
    assert.equal(await verifyMerkleProof(v.merkle.leaf, v.merkle.proof, v.merkle.root), true);
    assert.equal(await verifyMerkleProof(v.merkle.leaf, v.merkle.proof, "00".repeat(32)), false);
  });

  test("webhook signatures verify", async () => {
    assert.equal(await verifyWebhook(v.webhook.secret, v.webhook.body, v.webhook.header, 300, v.webhook.t), true);
    assert.equal(await verifyWebhook("wrong", v.webhook.body, v.webhook.header, 300, v.webhook.t), false);
  });
}
