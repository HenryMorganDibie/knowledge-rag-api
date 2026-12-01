"""Reconciliation precedence and record field matching."""

import pytest

from provenance.reconcile import receipt_digest, reconcile, resolve
from provenance.records import matched_fields, record_html


def chunk(cid, ext, content, **src):
    return {"chunk_id": cid, "external_id": ext, "content_hash": f"h{cid}", "source_id": f"s{cid}",
            "document_title": ext.title(), "content": content, "chunk_type": "text", "heading": "",
            "source": {"authority": 50, **src}}


FIVE = "Customer due diligence records must be retained for 5 years after the relationship ends."
SEVEN = "Customer due diligence records must be retained for 7 years after the relationship ends."


@pytest.mark.parametrize("a_src,b_src,winner,rule", [
    ({"supersedes": ["b"]}, {"authority": 99}, "a", "supersedes"),
    ({"authority": 90}, {"authority": 40}, "a", "authority"),
    ({"effective_from": "2024-01-01T00:00:00Z"}, {"effective_from": "2025-01-01T00:00:00Z"}, "b", "effective_date"),
    ({"retrieved_at": "2026-01-10T00:00:00Z"}, {"retrieved_at": "2026-01-01T00:00:00Z"}, "a", "recency"),
    ({"retrieved_at": "2026-01-01T05:00:00Z"}, {"retrieved_at": "2026-01-01T00:00:00Z"}, None, None),
])
def test_precedence_order(a_src, b_src, winner, rule):
    w, r, reason = resolve(chunk("1", "a", FIVE, **a_src), chunk("2", "b", SEVEN, **b_src))
    assert (w, r) == (winner, rule) and reason


def test_auto_removes_losers_report_keeps_them():
    chunks = [chunk("1", "reg", FIVE, authority=90, key="reg"), chunk("2", "intra", SEVEN, authority=30, key="intra")]
    kept, report = reconcile(chunks, "auto")
    assert [c["chunk_id"] for c in kept] == ["1"]
    assert report["excluded"][0]["rule"] == "authority" and report["excluded"][0]["in_favour_of"] == "h1"
    kept, report = reconcile(chunks, "report")
    assert len(kept) == 2 and report["excluded"]
    kept, report = reconcile(chunks, "off")
    assert len(kept) == 2 and report["conflicts"] == []
    digest = receipt_digest(reconcile(chunks, "auto")[1])
    assert digest["excluded"] == [{"content_hash": "h2", "source_id": "s2", "rule": "authority"}]
    assert "sentence" not in str(digest)


def test_superseded_documents_excluded_without_a_contradiction():
    chunks = [chunk("1", "old", "Unrelated text about office hours and parking spaces."),
              chunk("2", "new", FIVE)]
    kept, report = reconcile(chunks, "auto", {"old": {"external_id": "new", "document_title": "New"}})
    assert [c["chunk_id"] for c in kept] == ["2"] and report["excluded"][0]["rule"] == "supersedes"


def test_invalid_mode():
    with pytest.raises(ValueError):
        reconcile([chunk("1", "a", FIVE)], "sometimes")


def test_matched_fields():
    fields = {"product": "International wire transfer", "fee": "25 USD", "currency": "USD", "limit": 10000,
              "notes": None}
    assert matched_fields(fields, ["The fee for an international wire transfer is 25 USD."]) == \
        ["product", "fee", "currency"]
    assert matched_fields(fields, ["Transfers above 10000 need approval."]) == ["limit"]
    assert matched_fields(fields, ["The fee is 250 USD."]) == ["currency"]
    assert matched_fields(None, ["x"]) == []


def test_record_html_escapes_and_labels():
    out = record_html("Fee <b>", {"waived_for": "Premier & Private", "active": True, "empty": ""})
    assert "<b>" not in out and "Waived for (Fee &lt;b&gt;): Premier &amp; Private." in out
    assert "Active (Fee &lt;b&gt;): yes." in out and "Empty" not in out
