"""Unit tests: outbound URL guard, contradiction detection, webhook signatures, secret box."""

import time

import pytest

from analysis.contradictions import find_contradictions, quantities
from core import secretbox
from core.netguard import UnsafeURL, check_url_shape
from drift.webhooks import signature_header, verify_signature_header


@pytest.mark.parametrize("url", [
    "http://example.com", "ftp://example.com", "https://127.0.0.1", "https://[::1]/", "https://169.254.169.254/",
    "https://10.0.0.8", "https://192.168.1.1", "https://localhost", "https://db.internal", "https://a:b@example.com",
    "https://[::ffff:10.0.0.1]/",
])
def test_unsafe_urls_rejected(url):
    with pytest.raises(UnsafeURL):
        check_url_shape(url)


def test_safe_url_and_host_allowlist():
    assert check_url_shape("https://hooks.example.com/x") == "hooks.example.com"
    assert check_url_shape("http://hooks.example.com", allow_http=True) == "hooks.example.com"
    assert check_url_shape("https://acme.atlassian.net", allowed_host_suffixes=["atlassian.net"]) == "acme.atlassian.net"
    with pytest.raises(UnsafeURL):
        check_url_shape("https://atlassian.net.evil.com", allowed_host_suffixes=["atlassian.net"])


def test_quantities_normalise_words_and_units():
    assert quantities("kept for five years and reviewed every 12 months") == {"years": {"5"}, "months": {"12"}}
    assert quantities("within 2 business days, a 10% fee") == {"business_days": {"2"}, "percent": {"10"}}


def _chunk(cid, sid, title, content, kind="text"):
    return {"chunk_id": cid, "source_id": sid, "document_title": title, "content": content, "chunk_type": kind}


def test_numeric_conflict_found_and_same_document_ignored():
    chunks = [
        _chunk("1", "a", "Policy", "Complaints are acknowledged within 2 business days of receipt by the team."),
        _chunk("2", "b", "Bulletin", "Complaints are now acknowledged within 1 business day of receipt by the team."),
        _chunk("3", "a", "Policy", "Complaints are acknowledged within 5 business days of receipt by the team."),
    ]
    found = find_contradictions(chunks)
    pairs = {tuple(sorted((f["a"]["chunk_id"], f["b"]["chunk_id"]))) for f in found}
    assert pairs == {("1", "2"), ("2", "3")}          # 1 vs 3 is the same document


def test_unrelated_numbers_are_not_conflicts():
    chunks = [_chunk("1", "a", "A", "Call recordings are retained for 12 months by customer operations."),
              _chunk("2", "b", "B", "Staff complete refresher training every 12 months without exception."),
              _chunk("3", "c", "C", "Marketing consent records are kept for 2 years after withdrawal.")]
    assert find_contradictions(chunks) == []


def test_polarity_conflict():
    chunks = [_chunk("1", "a", "A", "Employees may share customer data with approved partners for marketing."),
              _chunk("2", "b", "B", "Employees must not share customer data with approved partners for marketing.")]
    assert [f["kind"] for f in find_contradictions(chunks)] == ["polarity"]


def test_webhook_signature_round_trip_and_replay_window():
    body = b'{"type":"drift.detected"}'
    header = signature_header("whsec_s", body)
    assert verify_signature_header("whsec_s", body, header)
    assert not verify_signature_header("whsec_s", body + b" ", header)
    old = signature_header("whsec_s", body, timestamp=int(time.time()) - 3600)
    assert not verify_signature_header("whsec_s", body, old)
    assert not verify_signature_header("whsec_s", body, "garbage")


def test_secretbox_round_trip():
    token = secretbox.encrypt({"api_token": "x"})
    assert "api_token" not in token and secretbox.decrypt(token) == {"api_token": "x"}
    with pytest.raises(ValueError):
        secretbox.decrypt(token[:-4] + "AAAA")
