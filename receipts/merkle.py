"""
Merkle trees over receipt leaf hashes, for anchoring many receipts with one
on-chain commitment.

Domain separation (RFC 6962 style) prevents a leaf being passed off as an
interior node:  leaf node = SHA-256(0x00 || leaf_hash),
                interior  = SHA-256(0x01 || left || right).
An unpaired node at the end of a level is promoted unchanged.
"""

import hashlib
from typing import Dict, List


def _leaf(leaf_hash_hex: str) -> bytes:
    return hashlib.sha256(b"\x00" + bytes.fromhex(leaf_hash_hex)).digest()


def _node(left: bytes, right: bytes) -> bytes:
    return hashlib.sha256(b"\x01" + left + right).digest()


def build_levels(leaf_hashes: List[str]) -> List[List[bytes]]:
    if not leaf_hashes:
        raise ValueError("cannot build a Merkle tree with no leaves")
    levels = [[_leaf(h) for h in leaf_hashes]]
    while len(levels[-1]) > 1:
        prev, nxt = levels[-1], []
        for i in range(0, len(prev), 2):
            nxt.append(_node(prev[i], prev[i + 1]) if i + 1 < len(prev) else prev[i])
        levels.append(nxt)
    return levels


def merkle_root(leaf_hashes: List[str]) -> str:
    return build_levels(leaf_hashes)[-1][0].hex()


def merkle_proof(leaf_hashes: List[str], index: int) -> List[Dict[str, str]]:
    levels = build_levels(leaf_hashes)
    proof = []
    for level in levels[:-1]:
        sibling = index ^ 1
        if sibling < len(level):
            proof.append({"position": "left" if sibling < index else "right", "hash": level[sibling].hex()})
        index //= 2
    return proof


def verify_proof(leaf_hash_hex: str, proof: List[Dict[str, str]], root_hex: str) -> bool:
    node = _leaf(leaf_hash_hex)
    for step in proof:
        sibling = bytes.fromhex(step["hash"])
        node = _node(sibling, node) if step["position"] == "left" else _node(node, sibling)
    return node.hex() == root_hex
