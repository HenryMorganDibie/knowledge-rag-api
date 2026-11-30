"""
Extractive answer composition: select the retrieved sentences (or table rows)
that best answer the question and cite each one. No text is generated, so
every claim is a verbatim quotation of a source passage.

Used when LLM_PROVIDER=extractive (offline, air-gapped, or maximum-assurance
deployments) and as the demo engine's answerer.
"""

import math
import re
from dataclasses import dataclass
from typing import Dict, List, Optional, Tuple

from core.text import split_sentences, tokenize

MAX_SENTENCES = 3
RELATIVE_CUTOFF = 0.75       # keep sentences scoring within 75% of the best one
MIN_QUERY_COVERAGE = 0.34    # matched IDF mass / query IDF mass needed to answer at all


@dataclass
class Picked:
    citation_index: int    # 1-based position of the chunk in the context list
    text: str


def answer_units(chunk: dict) -> List[str]:
    """Answerable units: sentences for prose, 'header: value' rows for tables."""
    content = chunk.get("content") or ""
    if chunk.get("chunk_type") == "table":
        rows = [r.strip().strip("|").split("|") for r in content.splitlines() if r.strip()]
        rows = [[cell.strip() for cell in r] for r in rows if not all(set(cell.strip()) <= {"-", ":"} for cell in r)]
        if len(rows) < 2:
            return []
        header, body = rows[0], rows[1:]
        return ["; ".join(f"{h}: {v}" for h, v in zip(header, r)) + "." for r in body]
    heading = chunk.get("heading") or ""
    if heading and content.startswith(heading):
        content = content[len(heading):].strip()
    return [s for s in split_sentences(content) if len(s) > 20]


def compose(query: str, chunks: List[dict], max_sentences: int = MAX_SENTENCES) -> Tuple[str, List[Picked]]:
    """
    Returns (answer_text, picked). answer_text carries [n] markers after each
    sentence. Empty picked means the evidence does not answer the question.
    """
    q_terms = set(tokenize(query))
    if not q_terms or not chunks:
        return "", []

    df: Dict[str, int] = {}
    for c in chunks:
        for t in set(tokenize(c.get("content") or "")):
            df[t] = df.get(t, 0) + 1
    n = len(chunks)

    def idf(terms) -> float:
        return sum(math.log(1 + (n + 1) / (df.get(t, 0) + 0.5)) for t in terms)

    query_mass = idf(q_terms) or 1.0
    candidates: List[Tuple[float, int, int, str, Optional[str]]] = []
    for rank, chunk in enumerate(chunks):
        is_subsection = ">" in (chunk.get("section_path") or "")
        heading_terms = q_terms & set(tokenize(chunk.get("heading") or ""))
        heading_bonus = 0.5 * idf(heading_terms) if is_subsection else 0.0
        units = answer_units(chunk)
        for pos, unit in enumerate(units):
            matched = q_terms & set(tokenize(unit))
            if not matched:
                continue
            coverage = (idf(matched) + 0.5 * idf(heading_terms - matched)) / query_mass
            if coverage < MIN_QUERY_COVERAGE:
                continue
            following = units[pos + 1] if pos + 1 < len(units) else None
            candidates.append((idf(matched) + heading_bonus, rank, pos, unit, following))
    if not candidates:
        return "", []

    candidates.sort(key=lambda x: (-x[0], x[1], x[2]))
    best = candidates[0][0]
    picked: List[Picked] = []
    seen = set()
    for score, rank, _pos, unit, _following in candidates:
        if len(picked) == max_sentences or score < RELATIVE_CUTOFF * best:
            break
        key = re.sub(r"\W+", " ", unit.lower()).strip()
        if key in seen:
            continue
        seen.add(key)
        picked.append(Picked(citation_index=rank + 1, text=unit))

    # A lone prose sentence usually needs the one after it for context.
    top_rank, following = candidates[0][1], candidates[0][4]
    if len(picked) == 1 and chunks[top_rank].get("chunk_type") != "table" and following:
        picked.append(Picked(citation_index=top_rank + 1, text=following))

    return " ".join(f"{p.text} [{p.citation_index}]" for p in picked), picked
