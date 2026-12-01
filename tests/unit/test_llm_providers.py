"""Gemini model auto-selection, the Groq provider and the provider fallback chain (HTTP mocked)."""

import json

import httpx
import pytest

from core.config import settings
from core.errors import UpstreamUnavailable
from providers import llm as L


def test_rank_prefers_newest_stable_flash_then_lite_and_skips_pro():
    ranked = L.rank_gemini_models(["gemini-3.8-pro", "gemini-3.5-flash", "gemini-3.8-flash", "gemini-3.8-flash-lite",
                                   "gemini-3.9-flash-preview-11-2026", "gemini-3.8-flash-image", "text-bison"])
    assert ranked == ["gemini-3.8-flash", "gemini-3.5-flash", "gemini-3.9-flash-preview-11-2026", "gemini-3.8-flash-lite"]


@pytest.mark.asyncio
async def test_gemini_auto_discovers_and_answers(monkeypatch):
    L._gemini_cache.clear()
    seen = []

    def handler(req: httpx.Request):
        seen.append(req.url.path)
        if req.url.path.endswith("/models"):
            return httpx.Response(200, json={"models": [
                {"name": "models/gemini-3.8-flash", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-3.8-flash-lite", "supportedGenerationMethods": ["generateContent"]},
                {"name": "models/gemini-embedding-001", "supportedGenerationMethods": ["embedContent"]}]})
        return httpx.Response(200, json={"candidates": [{"content": {"parts": [{"text": "ok [1]"}]}}]})

    g = L.GeminiLLM("k", "auto", "gemini-flash-latest", "https://g.example/v1beta", transport=httpx.MockTransport(handler))
    assert await g.complete("s", "u") == "ok [1]"
    assert g.model == "gemini-3.8-flash"
    assert g.models[:2] == ["gemini-3.8-flash", "gemini-3.8-flash-lite"] and "gemini-flash-latest" in g.models
    assert seen[-1].endswith("/models/gemini-3.8-flash:generateContent")


@pytest.mark.asyncio
async def test_groq_sends_reasoning_settings_and_falls_back(monkeypatch):
    bodies = []

    def handler(req: httpx.Request):
        body = json.loads(req.content)
        bodies.append(body)
        if body["model"] == "openai/gpt-oss-120b":
            return httpx.Response(404, json={"error": {"message": "model decommissioned"}})
        return httpx.Response(200, json={"choices": [{"message": {"content": "<think>x</think>Answer [1]"}}]})

    g = L.GroqLLM("k", "openai/gpt-oss-120b", "qwen/qwen3.8-27b", "https://groq.example/openai/v1",
                  transport=httpx.MockTransport(handler))
    assert await g.complete("s", "u", max_tokens=800) == "Answer [1]"
    assert g.model == "qwen/qwen3.8-27b"
    assert bodies[0]["reasoning_effort"] == "low" and bodies[0]["include_reasoning"] is False
    assert bodies[0]["max_completion_tokens"] == 2048
    assert bodies[1]["reasoning_format"] == "hidden"


class _Down:
    name, model, generative = "gemini", "gemini-3.8-flash", True

    async def complete(self, *a, **k):
        raise UpstreamUnavailable("LLM", "Gemini unavailable (HTTP 429)")


class _Up:
    name, model, generative = "groq", "openai/gpt-oss-120b", True

    async def complete(self, *a, **k):
        return "fine"


@pytest.mark.asyncio
async def test_chain_uses_next_provider_and_reports_it():
    chain = L.ChainLLM([_Down(), _Up()])
    assert await chain.complete("s", "u") == "fine"
    assert (chain.name, chain.model) == ("groq", "openai/gpt-oss-120b")
    with pytest.raises(UpstreamUnavailable) as e:
        await L.ChainLLM([_Down()]).complete("s", "u")
    assert "gemini" in e.value.reason


def test_get_llm_builds_chain_and_skips_unconfigured_fallbacks(monkeypatch):
    monkeypatch.setattr(settings, "LLM_PROVIDER", "gemini")
    monkeypatch.setattr(settings, "GEMINI_API_KEY", "g")
    monkeypatch.setattr(settings, "LLM_FALLBACK_PROVIDERS", "groq, anthropic")
    monkeypatch.setattr(settings, "GROQ_API_KEY", "q")
    monkeypatch.setattr(settings, "ANTHROPIC_API_KEY", "")
    chain = L.get_llm()
    assert isinstance(chain, L.ChainLLM) and [p.name for p in chain.providers] == ["gemini", "groq"]
    monkeypatch.setattr(settings, "LLM_PROVIDER", "groq")
    monkeypatch.setattr(settings, "LLM_FALLBACK_PROVIDERS", "")
    assert isinstance(L.get_llm(), L.GroqLLM)
