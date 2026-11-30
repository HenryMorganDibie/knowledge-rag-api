"""
Contradiction detection across documents.

Compliance libraries contradict themselves constantly: a bulletin changes a
retention period, the schedule it supersedes is never reissued, and both
stay searchable. This finds pairs of statements in different documents that
talk about the same thing but disagree:

  numeric   same subject, same unit, different value
            ("CDD records ... 5 years" vs "CDD records ... 7 years")
  polarity  near-identical statements where one is negated
            ("may share" vs "must not share")

Deterministic and explainable: every finding names both passages, both
sentences, the conflicting values and a similarity score.
"""

import re
from dataclasses import asdict, dataclass
from itertools import combinations
from typing import Dict, List, Optional, Set, Tuple

from core.text import _WORD_NUMBERS, has_negation, split_sentences, tokenize

_UNITS = {
    "business day": "business_days", "business days": "business_days", "working day": "business_days",
    "working days": "business_days", "day": "days", "days": "days", "calendar days": "days",
    "hour": "hours", "hours": "hours", "minute": "minutes", "minutes": "minutes",
    "week": "weeks", "weeks": "weeks", "month": "months", "months": "months", "year": "years", "years": "years",
    "%": "percent", "percent": "percent", "per cent": "percent",
    "eur": "eur", "usd": "usd", "gbp": "gbp",
}
_NUM = r"(\d[\d,]*(?:\.\d+)?|" + "|".join(sorted(_WORD_NUMBERS, key=len, reverse=True)) + r")"
_UNIT = r"(" + "|".join(sorted((re.escape(u) for u in _UNITS), key=len, reverse=True)) + r")\b"
_QUANTITY = re.compile(_NUM + r"\s*" + _UNIT, re.IGNORECASE)
_PERCENT = re.compile(r"(\d[\d,]*(?:\.\d+)?)\s*%")

NUMERIC_MIN_SIMILARITY = 0.45
POLARITY_MIN_SIMILARITY = 0.7


@dataclass
class Statement:
    chunk_id: str
    source_id: str
    document_title: str
    section_path: str
    sentence: str
    terms: Set[str]
    quantities: Dict[str, Set[str]]     # unit -> values
    negated: bool


@dataclass
class Contradiction:
    kind: str
    similarity: float
    unit: Optional[str]
    values: Tuple[str, str]
    a: dict
    b: dict
    explanation: str


def _value(raw: str) -> str:
    raw = raw.lower().replace(",", "")
    return _WORD_NUMBERS.get(raw, raw)


def quantities(sentence: str) -> Dict[str, Set[str]]:
    found: Dict[str, Set[str]] = {}
    for number, unit in _QUANTITY.findall(sentence):
        found.setdefault(_UNITS[unit.lower()], set()).add(_value(number))
    for number in _PERCENT.findall(sentence):
        found.setdefault("percent", set()).add(_value(number))
    return found


def _subject_terms(sentence: str) -> Set[str]:
    """Content terms without the numbers and units themselves, so '5 years' and '7 years' compare equal."""
    numbers = set(_WORD_NUMBERS) | set(_WORD_NUMBERS.values())
    units = {"day", "dai", "hour", "minut", "week", "month", "year", "percent", "busines", "business", "working"}
    return {t for t in tokenize(sentence) if not t.isdigit() and t not in numbers and t not in units}


def _sentences(chunk: dict) -> List[str]:
    content = chunk.get("content") or ""
    if chunk.get("chunk_type") == "table":
        rows = [r.strip().strip("|").split("|") for r in content.splitlines() if r.strip()]
        rows = [[c.strip() for c in r] for r in rows if not all(set(c.strip()) <= {"-", ":"} for c in r)]
        if len(rows) < 2:
            return []
        # Values only: header words ("Record type", "Owner") repeat on every row and drown the subject.
        return [", ".join(r) for r in rows[1:]]
    heading = chunk.get("heading") or ""
    if heading and content.startswith(heading):
        content = content[len(heading):].strip()
    return split_sentences(content)


def statements(chunks: List[dict]) -> List[Statement]:
    out = []
    for c in chunks:
        for sentence in _sentences(c):
            terms = _subject_terms(sentence)
            if len(terms) < 3:
                continue
            out.append(Statement(
                chunk_id=c["chunk_id"], source_id=str(c["source_id"]),
                document_title=c.get("document_title") or "", section_path=c.get("section_path") or "",
                sentence=sentence, terms=terms, quantities=quantities(sentence), negated=has_negation(sentence),
            ))
    return out


def _jaccard(a: Set[str], b: Set[str]) -> float:
    return len(a & b) / len(a | b) if a and b else 0.0


def _side(s: Statement) -> dict:
    return {"chunk_id": s.chunk_id, "source_id": s.source_id, "document_title": s.document_title,
            "section_path": s.section_path, "sentence": s.sentence}


def find_contradictions(chunks: List[dict], limit: int = 50) -> List[dict]:
    stmts = statements(chunks)
    findings: List[Contradiction] = []
    seen: Set[Tuple[str, str, str]] = set()
    for a, b in combinations(stmts, 2):
        if a.source_id == b.source_id:
            continue
        sim = _jaccard(a.terms, b.terms)
        if sim < NUMERIC_MIN_SIMILARITY:
            continue
        for unit in set(a.quantities) & set(b.quantities):
            va, vb = a.quantities[unit], b.quantities[unit]
            if va & vb or not va or not vb:
                continue
            key = tuple(sorted((a.chunk_id, b.chunk_id))) + (unit,)
            if key in seen:
                continue
            seen.add(key)
            x, y = sorted(va)[0], sorted(vb)[0]
            findings.append(Contradiction(
                kind="numeric", similarity=round(sim, 3), unit=unit, values=(x, y), a=_side(a), b=_side(b),
                explanation=f"'{a.document_title}' says {x} {unit.replace('_', ' ')}; "
                            f"'{b.document_title}' says {y} for what appears to be the same requirement.",
            ))
        if sim >= POLARITY_MIN_SIMILARITY and a.negated != b.negated:
            key = tuple(sorted((a.chunk_id, b.chunk_id))) + ("polarity",)
            if key not in seen:
                seen.add(key)
                findings.append(Contradiction(
                    kind="polarity", similarity=round(sim, 3), unit=None, values=("", ""), a=_side(a), b=_side(b),
                    explanation=f"'{a.document_title}' and '{b.document_title}' make the same statement, "
                                "but one of them negates it.",
                ))
    findings.sort(key=lambda f: -f.similarity)
    return [asdict(f) for f in findings[:limit]]
