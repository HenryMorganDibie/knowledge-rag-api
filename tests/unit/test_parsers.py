"""Document parsers: structure (headings, pages, tables) survives conversion to HTML."""

import pytest

from ingestion.parsers import UnsupportedDocument, detect_format, markdown_to_html, parse_document
from ingestion.processors.chunker import StructureAwareChunker
from tests.helpers.documents import make_docx, make_pdf


def test_detect_format_by_extension_then_mime():
    assert detect_format("Policy.PDF") == "pdf"
    assert detect_format("notes", "text/markdown; charset=utf-8") == "markdown"
    with pytest.raises(UnsupportedDocument):
        detect_format("payload.exe", "application/octet-stream")


def test_pdf_numbered_clauses_become_headings_with_pages():
    pdf = make_pdf([["COMPLAINTS POLICY", "3 Timelines", "3.1 Acknowledgement",
                     "We acknowledge complaints within two business days."],
                    ["3.2 Final response", "A final response is sent within 15 business days."]])
    doc = parse_document(pdf, "pdf")
    assert doc.page_count == 2 and doc.title == "COMPLAINTS POLICY"
    chunks = StructureAwareChunker().chunk_html(doc.html, base_title="Complaints")
    final = next(c for c in chunks if "final response" in c.content.lower())
    assert final.metadata["page"] == 2
    assert final.section_path.endswith("3.2 Final response")


def test_sentence_starting_with_number_is_not_a_heading():
    doc = parse_document(b"30 days after detection the file is closed\n\n2 Scope", "text")
    assert "<h2>2 Scope</h2>" in doc.html
    assert "<p>30 days after detection the file is closed</p>" in doc.html


def test_docx_headings_paragraphs_and_tables():
    data = make_docx([("h1", "Retention Standard"), ("h2", "Periods"), ("p", "Keep KYC files five years."),
                      ("table", [["Record", "Period"], ["Recordings", "12 months"]])])
    doc = parse_document(data, "docx")
    assert doc.title == "Retention Standard"
    assert "<h2>Periods</h2>" in doc.html and "<th>Record</th>" in doc.html


def test_markdown_tables_lists_and_escaping():
    html = markdown_to_html("# Title\n\n| A | B |\n|---|---|\n| 1 | 2 |\n\n- item <script>\n\nPara **bold**")
    assert "<h1>Title</h1>" in html and "<td>1</td>" in html
    assert "<script>" not in html and "&lt;script&gt;" in html
    assert "<strong>bold</strong>" in html


def test_corrupt_pdf_raises_unsupported():
    with pytest.raises(UnsupportedDocument):
        parse_document(b"%PDF-1.4 garbage", "pdf")


def test_chunker_never_indexes_script_or_style():
    chunks = StructureAwareChunker().chunk_html(
        "<h1>T</h1><script>steal()</script><style>p{}</style><p>Visible policy text for readers.</p>")
    text = " ".join(c.content for c in chunks)
    assert "steal" not in text and "p{}" not in text and "Visible policy text" in text
