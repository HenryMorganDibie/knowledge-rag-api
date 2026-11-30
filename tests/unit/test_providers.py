"""Provider selection, local embeddings and the Anthropic adapter (mocked HTTP)."""

import math

import httpx
import pytest

from core.config import settings
from core.errors import UpstreamUnavailable
from providers.embeddings import get_embedder, hashed_embedding
from providers.llm import AnthropicLLM, get_llm


def test_local_embeddings_are_unit_length_and_deterministic():
    a = hashed_embedding("Suspicious activity reports must be filed", 64)
    b = hashed_embedding("Suspicious activity reports must be filed", 64)
    assert a == b and len(a) == 64
    assert math.isclose(sum(v * v for v in a), 1.0, rel_tol=1e-9)
    assert hashed_embedding("", 8)[0] == 1.0          # never a zero vector


def test_related_text_scores_higher_than_unrelated():
    q = hashed_embedding("when must a SAR be filed", 512)
    rel = hashed_embedding("A SAR must be filed within 30 days of detection", 512)
    unrel = hashed_embedding("The office canteen opens at noon", 512)
    dot = lambda x, y: sum(i * j for i, j in zip(x, y))  # noqa: E731
    assert dot(q, rel) > dot(q, unrel)


def test_provider_selection(monkeypatch):
    monkeypatch.setattr(settings, "EMBEDDING_PROVIDER", "local")
    assert get_embedder().name == "local"
    monkeypatch.setattr(settings, "LLM_PROVIDER", "extractive")
    assert get_llm().generative is False
    monkeypatch.setattr(settings, "LLM_PROVIDER", "anthropic")
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "")
    with pytest.raises(UpstreamUnavailable):
        get_llm()
    monkeypatch.setattr(settings, "LLM_PROVIDER", "mystery")
    with pytest.raises(UpstreamUnavailable):
        get_llm()


@pytest.mark.asyncio
async def test_anthropic_adapter_request_shape_and_errors():
    seen = {}

    def handler(request: httpx.Request):
        seen["headers"] = request.headers
        seen["body"] = request.read()
        return httpx.Response(200, json={"content": [{"type": "text", "text": "Five years [1]."}]})

    llm = AnthropicLLM("sk-ant-test", "claude-test", "https://api.anthropic.example", httpx.MockTransport(handler))
    assert await llm.complete("sys", "question") == "Five years [1]."
    assert seen["headers"]["x-api-key"] == "sk-ant-test"
    assert seen["headers"]["anthropic-version"] == "2023-06-01"
    assert b'"system":"sys"' in seen["body"].replace(b" ", b"")

    failing = AnthropicLLM("k", "m", "https://x.example", httpx.MockTransport(lambda r: httpx.Response(529)))
    with pytest.raises(UpstreamUnavailable):
        await failing.complete("s", "u")
