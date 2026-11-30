"""
Claim-level verification.

An answer is split into claims (sentences), each with the passages it cites.
Every claim is checked against its cited passages:

  lexical  deterministic: content-word coverage against the best-matching
           cited sentence, with hard checks that every number in the claim
           appears in the source and that negation agrees ("must" vs "must not").
  llm      an entailment judgement by the configured model, with the same
           deterministic number check applied on top (a model cannot overrule
           a missing number).

Policy:
  strict    unsupported and uncited claims are removed; if nothing survives,
            the API abstains. This is the default: no unsupported sentence
            reaches the user.
  annotate  every claim is kept and labelled, for review workflows.
"""

import json
import re
from dataclasses import asdict, dataclass, field
from typing import List, Optional

from core.config import settings
from core.logger import get_logger
from core.text import extract_numbers, has_negation, split_sentences, tokenize

logger = get_logger(__name__)

# A boundary is a sentence end, plus any [n] markers that follow it, then whitespace and the next sentence.
# The next sentence must not itself start with a marker, or "days. [1]" would split before its citation.
_CLAIM_BOUNDARY = re.compile(r"(?<=[.!?])((?:\s*\[\d{1,2}\])*)\s+(?!\[\d{1,2}\])(?=[\"'(\[]?[A-Z0-9])")
_MARKER = re.compile(r"\[(\d{1,2})\]")
# Claims with fewer content terms than this are connective ("In summary:") and are not judged.
_MIN_TERMS = 3


@dataclass
class Claim:
    index: int
    text: str                 # claim without markers
    raw: str                  # claim as written, with markers
    citations: List[int]
    status: str = "pending"   # supported | unsupported | uncited | trivial
    score: float = 0.0
    reason: str = ""


@dataclass
class Verification:
    status: str                         # verified | partial | unverified (annotate only) | abstained
    mode: str                           # strict | annotate
    verifier: str                       # lexical | llm | lexical (llm unavailable)
    claims: List[Claim] = field(default_factory=list)
    answer: str = ""                    # final answer after policy

    @property
    def supported(self) -> int:
        return sum(1 for c in self.claims if c.status == "supported")

    @property
    def judged(self) -> int:
        return sum(1 for c in self.claims if c.status != "trivial")

    def summary(self) -> dict:
        return {
            "status": self.status, "mode": self.mode, "verifier": self.verifier,
            "claims_total": self.judged, "claims_supported": self.supported,
            "claims": [asdict(c) for c in self.claims],
        }


def split_claims(answer_text: str) -> List[Claim]:
    """Split on sentence ends, keeping trailing [n] markers with the sentence they follow."""
    text = (answer_text or "").strip()
    if not text:
        return []
    pieces: List[str] = []
    last = 0
    for m in _CLAIM_BOUNDARY.finditer(text):
        end = m.end(1)
        pieces.append(text[last:end].strip())
        last = m.end()
    pieces.append(text[last:].strip())
    claims = []
    for raw in pieces:
        if not raw:
            continue
        cites = []
        for n in _MARKER.findall(raw):
            if int(n) not in cites:
                cites.append(int(n))
        clean = re.sub(r"\s*\[\d{1,2}\]", "", raw).strip()
        claims.append(Claim(index=len(claims) + 1, text=clean, raw=raw, citations=cites))
    return claims


def _best_sentence(claim_terms: set, passage: str) -> tuple[float, str]:
    best, best_sentence = 0.0, ""
    units = split_sentences(passage) or [passage]
    # Table rows ("| a | b |") are their own units.
    units += [row for row in passage.splitlines() if row.strip().startswith("|")]
    for sentence in units:
        terms = set(tokenize(sentence))
        if not terms:
            continue
        coverage = len(claim_terms & terms) / len(claim_terms)
        if coverage > best:
            best, best_sentence = coverage, sentence
    return best, best_sentence


def _numbers_ok(claim: str, passages: List[str]) -> tuple[bool, str]:
    claim_numbers = extract_numbers(claim)
    if not claim_numbers:
        return True, ""
    source_numbers = set().union(*(extract_numbers(p) for p in passages)) if passages else set()
    missing = sorted(claim_numbers - source_numbers)
    if missing:
        return False, f"number(s) {', '.join(missing)} not stated in the cited passage"
    return True, ""


def judge_lexical(claim: Claim, chunks: List[dict], threshold: float) -> None:
    terms = set(tokenize(claim.text))
    if len(terms) < _MIN_TERMS:
        claim.status, claim.reason = "trivial", "connective text, not a factual claim"
        return
    if not claim.citations:
        claim.status, claim.reason = "uncited", "no supporting passage cited"
        return
    passages = [chunks[i - 1]["content"] for i in claim.citations if 1 <= i <= len(chunks)]
    if not passages:
        claim.status, claim.reason = "uncited", "cited passage number does not exist"
        return
    ok, why = _numbers_ok(claim.text, passages)
    scored = [_best_sentence(terms, p) for p in passages]
    score, sentence = max(scored, key=lambda x: x[0])
    claim.score = round(score, 3)
    if not ok:
        claim.status, claim.reason = "unsupported", why
    elif has_negation(claim.text) != has_negation(sentence):
        claim.status, claim.reason = "unsupported", "negation differs from the cited passage"
    elif score >= threshold:
        claim.status, claim.reason = "supported", f"{round(score * 100)}% of the claim's terms appear in the source"
    else:
        claim.status, claim.reason = "unsupported", f"only {round(score * 100)}% of the claim's terms appear in the source"


LLM_VERIFIER_PROMPT = """You are a strict fact-checker for a compliance team.
For each numbered claim, decide whether the cited passages fully support it. A claim is supported only if every
fact in it (numbers, deadlines, obligations, conditions, who/what) is stated in the cited passages. Paraphrase is
fine; adding, generalising or changing facts is not.

Respond with JSON only: {"verdicts": [{"claim": <number>, "supported": true|false, "reason": "<short>"}]}"""


async def judge_llm(claims: List[Claim], chunks: List[dict]) -> bool:
    """Returns False if the model could not be used (caller falls back to lexical)."""
    from providers.llm import get_llm

    to_judge = [c for c in claims if c.status == "pending"]
    if not to_judge:
        return True
    blocks = []
    for c in to_judge:
        cited = "\n".join(f"  [{i}] {chunks[i - 1]['content']}" for i in c.citations if 1 <= i <= len(chunks))
        blocks.append(f"CLAIM {c.index}: {c.text}\nCITED PASSAGES:\n{cited}")
    try:
        llm = get_llm()
        if not llm.generative:
            return False
        raw = await llm.complete(LLM_VERIFIER_PROMPT, "\n\n".join(blocks), max_tokens=800)
        data = json.loads(raw[raw.index("{"): raw.rindex("}") + 1])
        verdicts = {int(v["claim"]): v for v in data.get("verdicts", [])}
    except Exception as e:  # noqa: BLE001 - any failure degrades to the deterministic verifier
        logger.warning(f"LLM verifier unavailable ({type(e).__name__}); using lexical verification")
        return False
    for c in to_judge:
        v = verdicts.get(c.index)
        if v is None:
            c.status, c.reason = "unsupported", "verifier returned no verdict"
            continue
        passages = [chunks[i - 1]["content"] for i in c.citations if 1 <= i <= len(chunks)]
        ok, why = _numbers_ok(c.text, passages)
        if not ok:
            c.status, c.reason = "unsupported", why
        else:
            c.status = "supported" if v.get("supported") is True else "unsupported"
            c.reason = str(v.get("reason") or "")[:300]
            c.score = 1.0 if c.status == "supported" else 0.0
    return True


def apply_policy(claims: List[Claim], mode: str, answer_text: str) -> tuple[str, str]:
    """Returns (status, final answer text) for the verification policy."""
    judged = [c for c in claims if c.status != "trivial"]
    supported = [c for c in judged if c.status == "supported"]
    if mode == "strict":
        kept = [c for c in claims if c.status in ("supported", "trivial")]
        if not supported:
            status, final = "abstained", ""
        else:
            status = "verified" if len(supported) == len(judged) else "partial"
            final = " ".join(c.raw for c in kept)
    else:
        # Annotate never withholds the answer; the labels carry the judgement.
        final = answer_text.strip()
        if not judged:
            status = "abstained" if not final else "unverified"
        elif len(supported) == len(judged):
            status = "verified"
        else:
            status = "partial" if supported else "unverified"
    return status, final


def verify_lexical(answer_text: str, chunks: List[dict], mode: str = "strict") -> Verification:
    """Synchronous deterministic verification (used by the demo engine)."""
    claims = split_claims(answer_text)
    for c in claims:
        judge_lexical(c, chunks, settings.VERIFIER_LEXICAL_THRESHOLD)
    status, final = apply_policy(claims, mode, answer_text)
    return Verification(status=status, mode=mode, verifier="lexical", claims=claims, answer=final)


def _resolve_verifier(requested: Optional[str], generative: bool) -> str:
    choice = (requested or settings.VERIFIER).lower()
    if choice == "auto":
        return "llm" if generative else "lexical"
    return choice


async def verify(answer_text: str, chunks: List[dict], *, mode: Optional[str] = None,
                 generative: bool = False, verifier: Optional[str] = None) -> Verification:
    mode = (mode or settings.VERIFICATION_MODE).lower()
    claims = split_claims(answer_text)
    chosen = _resolve_verifier(verifier, generative)
    threshold = settings.VERIFIER_LEXICAL_THRESHOLD

    # Pre-pass: trivial and uncited claims are decided without a model.
    for c in claims:
        if len(set(tokenize(c.text))) < _MIN_TERMS:
            c.status, c.reason = "trivial", "connective text, not a factual claim"
        elif not c.citations or not any(1 <= i <= len(chunks) for i in c.citations):
            c.status, c.reason = "uncited", "no supporting passage cited"

    label = chosen
    if chosen == "llm":
        if not await judge_llm(claims, chunks):
            label = "lexical (llm unavailable)"
            chosen = "lexical"
    if chosen == "lexical":
        for c in claims:
            if c.status == "pending":
                judge_lexical(c, chunks, threshold)

    status, final = apply_policy(claims, mode, answer_text)
    return Verification(status=status, mode=mode, verifier=label, claims=claims, answer=final)
