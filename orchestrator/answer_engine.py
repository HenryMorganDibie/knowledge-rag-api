"""
Orchestrator: grounded answer generation.

Pipeline: retrieve (tenant + ACL scoped) -> compose or generate an answer
with an inline [n] marker after every sentence -> verify every claim against
the passages it cites -> apply the verification policy -> structure citations.

Generative providers (OpenAI, Anthropic) are instructed to cite every
sentence and to reply INSUFFICIENT_EVIDENCE when the context does not answer
the question. The extractive provider quotes evidence directly.
"""

import re
import uuid
from typing import List, Optional

from core.config import settings
from core.errors import UpstreamUnavailable
from core.logger import get_logger
from orchestrator import extractive
from provenance.records import matched_fields
from provenance.reconcile import reconcile, superseding_documents
from providers.llm import get_llm
from retrieval.hybrid_retriever import retrieve
from verification.verifier import verify

logger = get_logger(__name__)

INSUFFICIENT = "INSUFFICIENT_EVIDENCE"
ABSTAIN_MESSAGE = ("The knowledge base does not contain enough evidence to answer this question. "
                   "No answer was given rather than an unsupported one.")

SYSTEM_PROMPT = f"""You answer questions for a regulated organisation using only its own knowledge base.

Rules:
1. Use ONLY the numbered context passages. Never use prior knowledge.
2. End EVERY sentence with the marker of the passage that supports it, e.g. "Files must be kept for five years [2]."
   Use several markers if needed: [1][3]. Never cite a passage that does not state the claim.
3. Copy numbers, deadlines, thresholds and defined terms exactly as written in the passage.
4. If the passages do not answer the question, reply with exactly: {INSUFFICIENT}
5. Be concise. No preamble, no closing summary, no separate citations section."""

CONTEXT_TEMPLATE = """[{index}] {title}{page}
Section: {section_path}

{content}
"""

_MARKER = re.compile(r"\[(\d{1,2})\]")


def build_context(chunks: List[dict]) -> str:
    parts = []
    for i, chunk in enumerate(chunks, 1):
        page = f" (p. {chunk['page']})" if chunk.get("page") else ""
        parts.append(CONTEXT_TEMPLATE.format(
            index=i, title=chunk.get("document_title") or "Untitled document", page=page,
            section_path=chunk.get("section_path") or "", content=chunk["content"],
        ))
    return "\n".join(parts)


def cited_indices(answer_text: str, n_chunks: int) -> List[int]:
    seen: List[int] = []
    for m in _MARKER.finditer(answer_text):
        i = int(m.group(1))
        if 1 <= i <= n_chunks and i not in seen:
            seen.append(i)
    return seen


def claims_by_citation(answer_text: str) -> dict:
    """Map each citation index to the answer claims that cite it."""
    from verification.verifier import split_claims
    out: dict = {}
    for claim in split_claims(answer_text):
        for i in claim.citations:
            out.setdefault(i, []).append(claim.text)
    return out


def citation_block(index: int, chunk: dict, claims: Optional[List[str]] = None) -> dict:
    content = chunk["content"]
    source = chunk.get("source") or {}
    record = source.get("record") or None
    block = {
        "index": index,
        "chunk_id": chunk["chunk_id"],
        "source_id": chunk.get("source_id"),
        "document_title": chunk.get("document_title"),
        "document_url": chunk.get("document_url"),
        "external_id": chunk.get("external_id"),
        "section_path": chunk.get("section_path", ""),
        "heading": chunk.get("heading", ""),
        "page": chunk.get("page"),
        "revision_id": chunk.get("revision_id"),
        "revision_number": chunk.get("revision_number"),
        "content_hash": chunk.get("content_hash"),
        "excerpt": content[:240] + "..." if len(content) > 240 else content,
        "locator": chunk.get("locator"),
        "source": {k: v for k, v in source.items() if k != "record"},
    }
    if record:
        fields = record.get("fields") or {}
        names = matched_fields(fields, claims or [])
        block["record"] = {"record_id": record.get("record_id"), "matched_fields": names,
                           "values": {n: fields[n] for n in names}}
        block["locator"] = {**(chunk.get("locator") or {}), "fields": names}
    return block


async def generate(query: str, chunks: List[dict]) -> tuple[str, str, bool]:
    """Returns (answer_text, model_label, generative). Empty text means no supported answer."""
    llm = get_llm()
    if not llm.generative:
        text, _ = extractive.compose(query, chunks)
        return text, "extractive", False
    try:
        raw = await llm.complete(SYSTEM_PROMPT, f"CONTEXT:\n{build_context(chunks)}\n\nQUESTION: {query}")
    except UpstreamUnavailable as e:
        if not settings.LLM_FALLBACK_EXTRACTIVE:
            raise
        logger.warning(f"{llm.name} unavailable ({e.reason}); answering extractively")
        text, _ = extractive.compose(query, chunks)
        return text, f"extractive (fallback: {llm.name} unavailable)", False
    if not raw or raw.strip().startswith(INSUFFICIENT):
        return "", f"{llm.name}:{llm.model}", True
    return raw.strip(), f"{llm.name}:{llm.model}", True


def _abstained(model, chunks, verification: dict, reconciliation: Optional[dict] = None) -> dict:
    return {"answer": ABSTAIN_MESSAGE, "abstained": True, "citations": [], "chunks_used": len(chunks),
            "model": model, "verification": verification, "context": chunks,
            "reconciliation": reconciliation or {"mode": "off", "conflicts": [], "excluded": [], "unresolved": 0}}


def _empty_verification(mode: Optional[str], reason: str) -> dict:
    return {"status": "abstained", "mode": (mode or settings.VERIFICATION_MODE).lower(), "verifier": reason,
            "claims_total": 0, "claims_supported": 0, "claims": []}


async def answer(
    db,
    query: str,
    acl_groups: Optional[List[str]] = None,
    top_k: int = None,
    *,
    tenant_id: uuid.UUID,
    verification_mode: Optional[str] = None,
    source_keys: Optional[List[str]] = None,
    as_of=None,
    reconcile_mode: str = "auto",
) -> dict:
    """Retrieve, reconcile, answer, verify and structure citations for one tenant."""
    from core.models import utcnow
    top_k = top_k or settings.RETRIEVAL_FINAL_TOP_K
    as_of = as_of or utcnow()
    retrieval_result = await retrieve(db=db, query=query, acl_groups=acl_groups, top_k=top_k,
                                      diagnostics=False, tenant_id=tenant_id, source_keys=source_keys, as_of=as_of)
    retrieved = retrieval_result["chunks"]
    if not retrieved:
        return _abstained(None, retrieved, _empty_verification(verification_mode, "no passages retrieved"))

    superseded = {}
    if reconcile_mode != "off":
        superseded = await superseding_documents(db, tenant_id, [c.get("external_id") for c in retrieved
                                                                 if c.get("external_id")], as_of)
    chunks, reconciliation = reconcile(retrieved, reconcile_mode, superseded)
    if not chunks:
        return _abstained(None, retrieved, _empty_verification(verification_mode, "all passages set aside by "
                                                                                   "reconciliation"), reconciliation)

    answer_text, model, generative = await generate(query, chunks)
    if not answer_text:
        return _abstained(model, chunks, _empty_verification(verification_mode, "model reported insufficient evidence"),
                          reconciliation)

    checked = await verify(answer_text, chunks, mode=verification_mode, generative=generative)
    verification = checked.summary()
    if checked.status == "abstained":
        return _abstained(model, chunks, verification, reconciliation)

    final = checked.answer
    indices = cited_indices(final, len(chunks))
    claims = claims_by_citation(final)
    return {
        "answer": final,
        "abstained": False,
        "citations": [citation_block(i, chunks[i - 1], claims.get(i)) for i in indices],
        "chunks_used": len(chunks),
        "model": model,
        "verification": verification,
        "reconciliation": reconciliation,
        "as_of": as_of.replace(microsecond=0).isoformat() + "Z",
        "context": chunks,
    }
