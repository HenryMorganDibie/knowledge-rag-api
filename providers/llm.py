"""
Answer-generation providers.

- openai:     Chat Completions.
- anthropic:  Messages API over HTTPS (no SDK dependency).
- gemini:     Google Gemini API generateContent, with retries and fallback models.
              GEMINI_MODEL=auto picks the newest stable Flash model from the live list.
- groq:       Groq's OpenAI-compatible API (gpt-oss, Qwen), with fallback models.
LLM_FALLBACK_PROVIDERS chains providers: if the primary is down, the next answers.
- extractive: no generation. The answer engine assembles the answer from
              retrieved sentences, so every claim is verbatim evidence. The
              safest mode for regulated content and the default for offline use.
"""

import asyncio
import re
import time
from typing import List, Optional, Protocol, Tuple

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


_GEMINI_NAME = re.compile(r"^gemini-(\d+(?:\.\d+)?)-(flash-lite|flash|pro)(?:-(.+))?$")
_gemini_cache: dict = {}
GEMINI_DISCOVERY_TTL = 6 * 3600


def rank_gemini_models(names: List[str]) -> List[str]:
    """
    Order Gemini models for grounded answering: newest stable Flash first, then
    newer previews of Flash, then Flash-Lite as the fast fallback. Pro is left
    out on purpose (about ten times the cost per answer, and slower).
    """
    scored: List[Tuple[tuple, str]] = []
    for name in names:
        m = _GEMINI_NAME.match(name)
        if not m:
            continue
        version, tier, suffix = float(m.group(1)), m.group(2), m.group(3) or ""
        if tier == "pro" or any(x in suffix for x in ("tts", "image", "audio", "live", "thinking", "exp", "embedding")):
            continue
        stable = suffix == "" or re.fullmatch(r"\d{3}", suffix) is not None
        tier_rank = 0 if tier == "flash" else 1
        scored.append(((tier_rank, 0 if stable else 1, -version, suffix), name))
    return [name for _, name in sorted(scored)]


async def discover_gemini_models(api_key: str, base: str, transport=None) -> List[str]:
    cached = _gemini_cache.get(base)
    if cached and time.monotonic() - cached[0] < GEMINI_DISCOVERY_TTL:
        return cached[1]
    async with httpx.AsyncClient(timeout=10.0, transport=transport) as client:
        resp = await client.get(f"{base}/models", params={"pageSize": 1000}, headers={"x-goog-api-key": api_key})
    if resp.status_code != 200:
        raise UpstreamUnavailable("LLM", f"Gemini model list returned HTTP {resp.status_code}")
    names = [m["name"].split("/", 1)[-1] for m in resp.json().get("models", [])
             if "generateContent" in (m.get("supportedGenerationMethods") or [])]
    ranked = rank_gemini_models(names)
    _gemini_cache[base] = (time.monotonic(), ranked)
    return ranked


class GeminiLLM:
    name = "gemini"
    generative = True

    def __init__(self, api_key: str, model: str, fallbacks: str, base_url: str,
                 transport: Optional[httpx.AsyncBaseTransport] = None):
        if not api_key:
            raise UpstreamUnavailable("LLM", "GEMINI_API_KEY is not configured")
        self._api_key = api_key
        self._auto = model.strip().lower() == "auto"
        self._static = [m.strip() for m in fallbacks.split(",") if m.strip()]
        self.models = self._static if self._auto else [model] + [m for m in self._static if m != model]
        self.model = self.models[0] if self.models else model
        self._base = base_url.rstrip("/")
        self._transport = transport

    async def resolve_models(self) -> List[str]:
        """The ordered models this provider will try (auto: newest stable Flash, then Flash-Lite)."""
        if not self._auto:
            return self.models
        try:
            ranked = await discover_gemini_models(self._api_key, self._base, self._transport)
        except (httpx.HTTPError, UpstreamUnavailable, ValueError):
            ranked = []
        flash = [m for m in ranked if "-flash-lite" not in m][:2]
        lite = [m for m in ranked if "-flash-lite" in m][:1]
        chosen = flash + lite + [m for m in self._static if m not in flash + lite]
        self.models = chosen or self._static
        self.model = self.models[0]
        return self.models

    async def complete(self, system: str, user: str, *, max_tokens: Optional[int] = None) -> str:
        await self.resolve_models()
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


_THINK = re.compile(r"<think>.*?</think>", re.DOTALL)


class GroqLLM:
    """Groq's OpenAI-compatible Chat Completions, trying each configured model in turn."""
    name = "groq"
    generative = True

    def __init__(self, api_key: str, model: str, fallbacks: str, base_url: str, reasoning_effort: str = "low",
                 transport: Optional[httpx.AsyncBaseTransport] = None):
        if not api_key:
            raise UpstreamUnavailable("LLM", "GROQ_API_KEY is not configured")
        self._api_key = api_key
        self.models = [model] + [m.strip() for m in fallbacks.split(",") if m.strip() and m.strip() != model]
        self.model = model
        self._url = base_url.rstrip("/") + "/chat/completions"
        self._effort = reasoning_effort
        self._transport = transport

    async def resolve_models(self) -> List[str]:
        return self.models

    def _body(self, model: str, system: str, user: str, max_tokens: int) -> dict:
        body = {"model": model, "temperature": settings.LLM_TEMPERATURE,
                "messages": [{"role": "system", "content": system}, {"role": "user", "content": user}]}
        if model.startswith("openai/gpt-oss"):
            # Reasoning tokens count against the completion budget, so leave room for them.
            body.update(max_completion_tokens=max(max_tokens * 2, 2048), reasoning_effort=self._effort,
                        include_reasoning=False)
        elif model.startswith("qwen/"):
            body.update(max_completion_tokens=max(max_tokens * 2, 2048), reasoning_format="hidden")
        else:
            body["max_completion_tokens"] = max_tokens
        return body

    async def complete(self, system: str, user: str, *, max_tokens: Optional[int] = None) -> str:
        headers = {"Authorization": f"Bearer {self._api_key}", "content-type": "application/json"}
        last = "no model available"
        async with httpx.AsyncClient(timeout=settings.PROVIDER_TIMEOUT_SECONDS, transport=self._transport) as client:
            for model in self.models:
                for attempt in range(2):
                    try:
                        resp = await client.post(self._url, headers=headers,
                                                 json=self._body(model, system, user, max_tokens or settings.LLM_MAX_TOKENS))
                    except httpx.HTTPError as e:
                        last = f"unreachable ({type(e).__name__})"
                        break
                    if resp.status_code == 200:
                        self.model = model
                        choices = resp.json().get("choices") or []
                        text = ((choices[0].get("message") or {}).get("content") or "") if choices else ""
                        return _THINK.sub("", text).strip()
                    last = f"HTTP {resp.status_code}"
                    if resp.status_code in (429, 500, 502, 503) and attempt == 0:
                        await asyncio.sleep(1.0)
                        continue
                    break
        raise UpstreamUnavailable("LLM", f"Groq unavailable ({last})")


class ChainLLM:
    """Primary provider first, then each fallback provider; reports whichever one answered."""
    generative = True

    def __init__(self, providers: list):
        self.providers = providers
        self.name = providers[0].name
        self.model = providers[0].model

    async def complete(self, system: str, user: str, *, max_tokens: Optional[int] = None) -> str:
        errors = []
        for p in self.providers:
            try:
                text = await p.complete(system, user, max_tokens=max_tokens)
                self.name, self.model = p.name, p.model
                return text
            except UpstreamUnavailable as e:
                errors.append(f"{p.name}: {e.reason}")
        raise UpstreamUnavailable("LLM", "; ".join(errors) or "no provider configured")


class ExtractiveLLM:
    """Marker provider: the answer engine composes answers from evidence instead of generating them."""
    name = "extractive"
    model = "extractive"
    generative = False

    async def complete(self, system: str, user: str, *, max_tokens: Optional[int] = None) -> str:
        raise UpstreamUnavailable("LLM", "the extractive provider does not generate text")


def build_provider(provider: str) -> LLMProvider:
    provider = provider.strip().lower()
    if provider == "extractive":
        return ExtractiveLLM()
    if provider == "openai":
        return OpenAILLM(settings.OPENAI_API_KEY, settings.LLM_MODEL)
    if provider == "anthropic":
        return AnthropicLLM(settings.ANTHROPIC_API_KEY, settings.ANTHROPIC_MODEL, settings.ANTHROPIC_BASE_URL)
    if provider == "gemini":
        return GeminiLLM(settings.GEMINI_API_KEY, settings.GEMINI_MODEL, settings.GEMINI_FALLBACK_MODELS,
                         settings.GEMINI_BASE_URL)
    if provider == "groq":
        return GroqLLM(settings.GROQ_API_KEY, settings.GROQ_MODEL, settings.GROQ_FALLBACK_MODELS,
                       settings.GROQ_BASE_URL, settings.GROQ_REASONING_EFFORT)
    raise UpstreamUnavailable("LLM", f"unknown LLM_PROVIDER '{provider}'")


def get_llm() -> LLMProvider:
    primary = build_provider(settings.LLM_PROVIDER)
    if not primary.generative:
        return primary
    chain = [primary]
    for name in settings.LLM_FALLBACK_PROVIDERS.split(","):
        name = name.strip().lower()
        if name and name != primary.name and name != "extractive":
            try:
                chain.append(build_provider(name))
            except UpstreamUnavailable:
                continue   # a fallback without credentials is skipped, never fatal
    return chain[0] if len(chain) == 1 else ChainLLM(chain)
