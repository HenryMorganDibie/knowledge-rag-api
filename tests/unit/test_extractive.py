"""Extractive answers quote evidence, cite it, and abstain when evidence is weak."""

from orchestrator import extractive
from orchestrator.answer_engine import cited_indices

CHUNKS = [
    {"content": "Acknowledgement. We acknowledge every complaint within two business days of receipt. "
                "The acknowledgement names the case handler.", "heading": "Acknowledgement",
     "section_path": "Complaints > Acknowledgement", "chunk_type": "text"},
    {"content": "| Record | Period |\n| --- | --- |\n| Call recordings | 12 months |",
     "heading": "Retention", "section_path": "Retention > Schedule", "chunk_type": "table"},
]


def test_quotes_and_cites_supporting_sentence():
    text, picked = extractive.compose("How quickly do we acknowledge a complaint?", CHUNKS)
    assert "within two business days of receipt. [1]" in text
    assert all(p.citation_index == 1 for p in picked)


def test_table_rows_are_answerable():
    text, _ = extractive.compose("How long are call recordings retained?", CHUNKS)
    assert "Record: Call recordings; Period: 12 months. [2]" in text


def test_abstains_when_question_is_not_covered():
    text, picked = extractive.compose("What is the parental leave entitlement?", CHUNKS)
    assert text == "" and picked == []


def test_cited_indices_ignores_out_of_range_markers():
    assert cited_indices("A [2]. B [1][2]. C [9].", 3) == [2, 1]
