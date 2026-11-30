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


@pytest.mark.asyncio
async def test_gemini_retries_then_falls_back_to_next_model():
    from providers.llm import GeminiLLM
    calls = []

    def handler(request: httpx.Request):
        model = request.url.path.split("/models/")[1].split(":")[0]
        calls.append(model)
        assert request.headers["x-goog-api-key"] == "g-key"
        if model == "retired":
            return httpx.Response(404, json={"error": {"message": "no longer available"}})
        if model == "busy":
            return httpx.Response(503)
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [
            {"text": "thinking...", "thought": True}, {"text": "Five years [1]."}]}}]})

    llm = GeminiLLM("g-key", "retired", "busy,good", "https://gemini.example/v1beta", httpx.MockTransport(handler))
    assert await llm.complete("sys", "q") == "Five years [1]."
    assert calls == ["retired", "busy", "busy", "good"] and llm.model == "good"

    down = GeminiLLM("g-key", "busy", "", "https://gemini.example/v1beta", httpx.MockTransport(handler))
    with pytest.raises(UpstreamUnavailable):
        await down.complete("s", "u")


@pytest.mark.asyncio
async def test_gemini_embeddings_use_task_types_and_dimension():
    from providers.embeddings import GeminiEmbeddings
    seen = []

    def handler(request: httpx.Request):
        body = __import__("json").loads(request.content)
        seen.append(body["requests"][0]["taskType"])
        assert all(r["outputDimensionality"] == 8 for r in body["requests"])
        return httpx.Response(200, json={"embeddings": [{"values": [0.1] * 8} for _ in body["requests"]]})

    emb = GeminiEmbeddings("g", "gemini-embedding-001", 8, "https://gemini.example/v1beta", httpx.MockTransport(handler))
    assert len(await emb.embed(["a", "b"])) == 2
    await emb.embed(["q"], query=True)
    assert seen == ["RETRIEVAL_DOCUMENT", "RETRIEVAL_QUERY"]


@pytest.mark.asyncio
async def test_answers_fall_back_to_extractive_when_the_model_is_down(monkeypatch):
    from orchestrator import answer_engine

    class Down:
        name, model, generative = "gemini", "x", True

        async def complete(self, *a, **k):
            raise UpstreamUnavailable("LLM", "Gemini unavailable (HTTP 503)")

    monkeypatch.setattr(answer_engine, "get_llm", lambda: Down())
    chunks = [{"content": "Acknowledgement. We acknowledge every complaint within two business days of receipt.",
               "heading": "Acknowledgement", "section_path": "C > Acknowledgement", "chunk_type": "text"}]
    text, model, generative = await answer_engine.generate("How quickly do we acknowledge a complaint?", chunks)
    assert "two business days" in text and model.startswith("extractive (fallback") and generative is False
    monkeypatch.setattr(settings, "LLM_FALLBACK_EXTRACTIVE", False)
    with pytest.raises(UpstreamUnavailable):
        await answer_engine.generate("How quickly do we acknowledge a complaint?", chunks)
