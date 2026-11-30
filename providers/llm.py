"""
Answer-generation providers.

- openai:     Chat Completions.
- anthropic:  Messages API over HTTPS (no SDK dependency).
- gemini:     Google Gemini API generateContent, with retries and fallback models.
- extractive: no generation. The answer engine assembles the answer from
              retrieved sentences, so every claim is verbatim evidence. The
              safest mode for regulated content and the default for offline use.
"""

import asyncio
from typing import Optional, Protocol

import httpx
import openai

from core.config import settings
from core.errors import UpstreamUnavailable


class LLMProvider(Protocol):
    name: str
    model: str
    generative: bool

    async def complete(self, system: str, user: str, *, max_tokens: Optional[int] = None) -> str: ...


class OpenAILLM:
    name = "openai"
    generative = True

    def __init__(self, api_key: str, model: str):
        if not api_key:
            raise UpstreamUnavailable("LLM", "OPENAI_API_KEY is not configured")
        self.model = model
        self._client = openai.AsyncOpenAI(api_key=api_key, timeout=settings.PROVIDER_TIMEOUT_SECONDS)

    async def complete(self, system: str, user: str, *, max_tokens: Optional[int] = None) -> str:
        try:
            response = await self._client.chat.completions.create(
                model=self.model,
                max_tokens=max_tokens or settings.LLM_MAX_TOKENS,
                temperature=settings.LLM_TEMPERATURE,
                messages=[{"role": "system", "content": system}, {"role": "user", "content": user}],
            )
        except openai.APIError as e:
            raise UpstreamUnavailable("LLM", f"provider error ({type(e).__name__})") from e
        return (response.choices[0].message.content or "").strip()


class AnthropicLLM:
    name = "anthropic"
    generative = True
    api_version = "2023-06-01"

    def __init__(self, api_key: str, model: str, base_url: str, transport: Optional[httpx.AsyncBaseTransport] = None):
        if not api_key:
            raise UpstreamUnavailable("LLM", "ANTHROPIC_API_KEY is not configured")
        self.model = model
        self._api_key = api_key
        self._url = base_url.rstrip("/") + "/v1/messages"
        self._transport = transport

    async def complete(self, system: str, user: str, *, max_tokens: Optional[int] = None) -> str:
        body = {
            "model": self.model,
            "max_tokens": max_tokens or settings.LLM_MAX_TOKENS,
            "system": system,
            "messages": [{"role": "user", "content": user}],
        }
        headers = {"x-api-key": self._api_key, "anthropic-version": self.api_version,
                   "content-type": "application/json"}
        try:
            async with httpx.AsyncClient(timeout=settings.PROVIDER_TIMEOUT_SECONDS, transport=self._transport) as client:
                resp = await client.post(self._url, json=body, headers=headers)
        except httpx.HTTPError as e:
            raise UpstreamUnavailable("LLM", f"provider unreachable ({type(e).__name__})") from e
        if resp.status_code != 200:
            raise UpstreamUnavailable("LLM", f"provider returned HTTP {resp.status_code}")
        blocks = resp.json().get("content", [])
        return "".join(b.get("text", "") for b in blocks if b.get("type") == "text").strip()


class GeminiLLM:
    name = "gemini"
    generative = True

    def __init__(self, api_key: str, model: str, fallbacks: str, base_url: str,
                 transport: Optional[httpx.AsyncBaseTransport] = None):
        if not api_key:
            raise UpstreamUnavailable("LLM", "GEMINI_API_KEY is not configured")
        self._api_key = api_key
        self.models = [model] + [m.strip() for m in fallbacks.split(",") if m.strip() and m.strip() != model]
        self.model = model
        self._base = base_url.rstrip("/")
        self._transport = transport

    async def complete(self, system: str, user: str, *, max_tokens: Optional[int] = None) -> str:
        body = {
            "systemInstruction": {"parts": [{"text": system}]},
            "contents": [{"role": "user", "parts": [{"text": user}]}],
            "generationConfig": {"maxOutputTokens": max_tokens or settings.LLM_MAX_TOKENS,
                                 "temperature": settings.LLM_TEMPERATURE},
        }
        headers = {"x-goog-api-key": self._api_key, "content-type": "application/json"}
        last = "no model available"
        async with httpx.AsyncClient(timeout=settings.PROVIDER_TIMEOUT_SECONDS, transport=self._transport) as client:
            for model in self.models:
                for attempt in range(2):
                    try:
                        resp = await client.post(f"{self._base}/models/{model}:generateContent", json=body, headers=headers)
                    except httpx.HTTPError as e:
                        last = f"unreachable ({type(e).__name__})"
                        break
                    if resp.status_code == 200:
                        self.model = model
                        candidates = resp.json().get("candidates") or []
                        parts = ((candidates[0].get("content") or {}).get("parts") or []) if candidates else []
                        return "".join(p.get("text", "") for p in parts if not p.get("thought")).strip()
                    last = f"HTTP {resp.status_code}"
                    if resp.status_code in (429, 500, 503) and attempt == 0:
                        await asyncio.sleep(1.0)
                        continue
                    break   # 404 (retired model), 400, or a second failure: try the next model
        raise UpstreamUnavailable("LLM", f"Gemini unavailable ({last})")


class ExtractiveLLM:
    """Marker provider: the answer engine composes answers from evidence instead of generating them."""
    name = "extractive"
    model = "extractive"
    generative = False

    async def complete(self, system: str, user: str, *, max_tokens: Optional[int] = None) -> str:
        raise UpstreamUnavailable("LLM", "the extractive provider does not generate text")


def get_llm() -> LLMProvider:
    provider = settings.LLM_PROVIDER.strip().lower()
    if provider == "extractive":
        return ExtractiveLLM()
    if provider == "openai":
        return OpenAILLM(settings.OPENAI_API_KEY, settings.LLM_MODEL)
    if provider == "anthropic":
        return AnthropicLLM(settings.ANTHROPIC_API_KEY, settings.ANTHROPIC_MODEL, settings.ANTHROPIC_BASE_URL)
    if provider == "gemini":
        return GeminiLLM(settings.GEMINI_API_KEY, settings.GEMINI_MODEL, settings.GEMINI_FALLBACK_MODELS,
                         settings.GEMINI_BASE_URL)
    raise UpstreamUnavailable("LLM", f"unknown LLM_PROVIDER '{provider}'")
