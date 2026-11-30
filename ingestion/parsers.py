"""
Document parsers: PDF, DOCX, Markdown, plain text and HTML to structural HTML.

Everything is normalised to HTML so one structure-aware chunker serves every
format. What matters for compliance content is preserved:

- headings (DOCX heading styles, Markdown #, numbered clauses such as
  "4.2 Refunds" and ALL-CAPS headings in PDFs and text) become h1-h6, so
  chunks carry section paths like "AML Policy > 5 Reporting > 5.2 SAR filing";
- PDF page numbers are kept as <section data-page="n"> so citations can say "p. 12";
- tables become <table> and are chunked as tables.
"""

import html
import io
import re
from dataclasses import dataclass
from pathlib import PurePath
from typing import List, Optional

SUPPORTED_FORMATS = ("pdf", "docx", "html", "markdown", "text")

_EXTENSIONS = {
    ".pdf": "pdf", ".docx": "docx", ".html": "html", ".htm": "html",
    ".md": "markdown", ".markdown": "markdown", ".txt": "text", ".text": "text",
}
_MIME = {
    "application/pdf": "pdf",
    "application/vnd.openxmlformats-officedocument.wordprocessingml.document": "docx",
    "text/html": "html", "text/markdown": "markdown", "text/x-markdown": "markdown", "text/plain": "text",
}

_NUMBERED_HEADING = re.compile(r"^((?:\d+\.){0,3}\d+)\.?\s+([A-Z][^\n]{1,90})$")
_BULLET = re.compile(r"^(?:[•●▪\-\*]|\(?[a-z0-9]{1,3}[\).])\s+")


class UnsupportedDocument(ValueError):
    """The file type is not supported or the file could not be parsed."""


@dataclass
class ParsedDocument:
    html: str
    format: str
    title: Optional[str] = None
    page_count: Optional[int] = None


def detect_format(filename: Optional[str], content_type: Optional[str] = None) -> str:
    if filename:
        ext = PurePath(filename).suffix.lower()
        if ext in _EXTENSIONS:
            return _EXTENSIONS[ext]
    if content_type:
        mime = content_type.split(";")[0].strip().lower()
        if mime in _MIME:
            return _MIME[mime]
    raise UnsupportedDocument(
        f"Unsupported document type (filename={filename!r}, content_type={content_type!r}). "
        "Supported: PDF, DOCX, HTML, Markdown, plain text."
    )


def parse_document(data: bytes, fmt: str, filename: Optional[str] = None) -> ParsedDocument:
    fmt = fmt.lower()
    try:
        if fmt == "pdf":
            doc = _parse_pdf(data)
        elif fmt == "docx":
            doc = _parse_docx(data)
        elif fmt == "markdown":
            doc = ParsedDocument(html=markdown_to_html(_decode(data)), format="markdown")
        elif fmt == "text":
            doc = ParsedDocument(html=_lines_to_html(_decode(data).splitlines()), format="text")
        elif fmt == "html":
            doc = ParsedDocument(html=_decode(data), format="html")
        else:
            raise UnsupportedDocument(f"Unsupported format '{fmt}'.")
    except UnsupportedDocument:
        raise
    except Exception as e:  # noqa: BLE001 - parser libraries raise many types on corrupt input
        raise UnsupportedDocument(f"Could not parse {fmt.upper()} file ({type(e).__name__}).") from e
    if not doc.title:
        doc.title = _first_heading(doc.html) or (PurePath(filename).stem if filename else None)
    return doc


def _decode(data: bytes) -> str:
    for encoding in ("utf-8-sig", "utf-16"):
        try:
            return data.decode(encoding)
        except UnicodeDecodeError:
            continue
    return data.decode("latin-1")


def _first_heading(markup: str) -> Optional[str]:
    m = re.search(r"<h[1-3][^>]*>(.*?)</h[1-3]>", markup, flags=re.S | re.I)
    if not m:
        return None
    text = html.unescape(re.sub(r"<[^>]+>", "", m.group(1))).strip()
    return text or None


# --------------------------------------------------------------------------- line heuristics

def _heading_level(line: str) -> Optional[int]:
    """Numbered clause ("5.2 Filing deadlines") or short ALL-CAPS line = heading."""
    stripped = line.strip()
    if not stripped or len(stripped) > 100 or stripped.endswith((".", ",", ";")):
        return None
    m = _NUMBERED_HEADING.match(stripped)
    if m:
        # Reject sentences that merely start with a number ("30 days after ...").
        words = m.group(2).split()
        if len(words) <= 12 and not re.search(r"\b(days?|hours?|months?|years?|%)\b", m.group(2).lower()[:20]):
            return min(2 + m.group(1).count("."), 6)
    letters = [c for c in stripped if c.isalpha()]
    if len(letters) >= 4 and all(c.isupper() for c in letters) and len(stripped.split()) <= 10:
        return 2
    return None


def _lines_to_html(lines: List[str]) -> str:
    """Rebuild paragraphs and headings from hard-wrapped lines (PDF text, .txt files)."""
    out: List[str] = []
    para: List[str] = []

    def flush():
        if para:
            out.append(f"<p>{html.escape(' '.join(para))}</p>")
            para.clear()

    for raw in lines:
        line = raw.strip()
        if not line:
            flush()
            continue
        level = _heading_level(line)
        if level:
            flush()
            out.append(f"<h{level}>{html.escape(line)}</h{level}>")
            continue
        if _BULLET.match(line) or (para and para[-1].endswith((".", ":", ";")) and line[:1].isupper()):
            flush()
        para.append(line)
    flush()
    return "\n".join(out)


def _rows_to_table(rows: List[List[Optional[str]]]) -> str:
    rows = [[(c or "").replace("\n", " ").strip() for c in r] for r in rows if r and any(c for c in r)]
    if not rows:
        return ""
    head = "".join(f"<th>{html.escape(c)}</th>" for c in rows[0])
    body = "".join("<tr>" + "".join(f"<td>{html.escape(c)}</td>" for c in r) + "</tr>" for r in rows[1:])
    return f"<table><tr>{head}</tr>{body}</table>"


# --------------------------------------------------------------------------- PDF

def _parse_pdf(data: bytes) -> ParsedDocument:
    import pdfplumber

    sections: List[str] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        page_count = len(pdf.pages)
        for number, page in enumerate(pdf.pages, 1):
            tables_html: List[str] = []
            text_page = page
            try:
                for table in page.find_tables():
                    rendered = _rows_to_table(table.extract())
                    if rendered:
                        tables_html.append(rendered)
                        # Remove the table area so its cells are not also read as prose.
                        text_page = text_page.outside_bbox(table.bbox)
            except Exception:  # noqa: BLE001 - table detection is best-effort
                tables_html, text_page = [], page
            text = text_page.extract_text() or ""
            body = _lines_to_html(text.splitlines()) + "".join(tables_html)
            if body.strip():
                sections.append(f'<section data-page="{number}">{body}</section>')
    if not sections:
        raise UnsupportedDocument("The PDF contains no extractable text (it may be a scan; OCR it first).")
    return ParsedDocument(html="\n".join(sections), format="pdf", page_count=page_count)


# --------------------------------------------------------------------------- DOCX

def _parse_docx(data: bytes) -> ParsedDocument:
    import docx
    from docx.table import Table
    from docx.text.paragraph import Paragraph

    document = docx.Document(io.BytesIO(data))
    out: List[str] = []
    title = (document.core_properties.title or "").strip() or None
    for child in document.element.body.iterchildren():
        tag = child.tag.rsplit("}", 1)[-1]
        if tag == "p":
            p = Paragraph(child, document)
            text = p.text.strip()
            if not text:
                continue
            style = (p.style.name if p.style is not None else "") or ""
            m = re.match(r"Heading (\d)", style)
            if style == "Title":
                out.append(f"<h1>{html.escape(text)}</h1>")
            elif m:
                level = min(int(m.group(1)), 6)
                out.append(f"<h{level}>{html.escape(text)}</h{level}>")
            else:
                out.append(f"<p>{html.escape(text)}</p>")
        elif tag == "tbl":
            table = Table(child, document)
            out.append(_rows_to_table([[cell.text for cell in row.cells] for row in table.rows]))
    if not out:
        raise UnsupportedDocument("The DOCX file contains no text.")
    return ParsedDocument(html="\n".join(out), format="docx", title=title)


# --------------------------------------------------------------------------- Markdown

def _inline_md(text: str) -> str:
    escaped = html.escape(text)
    escaped = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", escaped)
    escaped = re.sub(r"`([^`]+)`", r"<code>\1</code>", escaped)
    return re.sub(r"\[([^\]]+)\]\([^)]+\)", r"\1", escaped)


def markdown_to_html(md: str) -> str:
    """Small CommonMark subset: headings, paragraphs, lists, pipe tables, fenced code."""
    out: List[str] = []
    lines = md.splitlines()
    para: List[str] = []
    i = 0

    def flush():
        if para:
            out.append(f"<p>{_inline_md(' '.join(para))}</p>")
            para.clear()

    while i < len(lines):
        line = lines[i].rstrip()
        stripped = line.strip()
        if stripped.startswith("```"):
            flush()
            block = []
            i += 1
            while i < len(lines) and not lines[i].strip().startswith("```"):
                block.append(lines[i])
                i += 1
            out.append(f"<pre>{html.escape(chr(10).join(block))}</pre>")
        elif m := re.match(r"^(#{1,6})\s+(.*)$", stripped):
            flush()
            level = len(m.group(1))
            out.append(f"<h{level}>{_inline_md(m.group(2).strip().rstrip('#').strip())}</h{level}>")
        elif stripped.startswith("|") and i + 1 < len(lines) and re.match(r"^\|?\s*:?-{3,}", lines[i + 1].strip()):
            flush()
            rows = [[c.strip() for c in stripped.strip("|").split("|")]]
            i += 2
            while i < len(lines) and lines[i].strip().startswith("|"):
                rows.append([c.strip() for c in lines[i].strip().strip("|").split("|")])
                i += 1
            out.append(_rows_to_table(rows))
            continue
        elif not stripped:
            flush()
        elif re.match(r"^([-*+]|\d+[.)])\s+", stripped):
            flush()
            para.append(re.sub(r"^([-*+]|\d+[.)])\s+", "", stripped))
            flush()
        else:
            para.append(stripped)
        i += 1
    flush()
    return "\n".join(out)
