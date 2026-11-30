"""
Answer-generation providers.

- openai:     Chat Completions.
- anthropic:  Messages API over HTTPS (no SDK dependency).
- extractive: no generation. The answer engine assembles the answer from
              retrieved sentences, so every claim is verbatim evidence. The
              safest mode for regulated content and the default for offline use.
"""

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
    raise UpstreamUnavailable("LLM", f"unknown LLM_PROVIDER '{provider}'")
