"""
Embedding providers.

- openai: text-embedding-3-* via the OpenAI API (batched, 100 texts per call).
- local:  deterministic signed feature hashing of words and character trigrams.
          No network, no cost, no data leaves the deployment. Retrieval quality
          is below a neural model, but it is exact-match friendly, which suits
          policy text full of defined terms, and it makes air-gapped and test
          deployments possible.

The vector width always equals settings.EMBEDDING_DIM so the pgvector column
does not change when a deployment switches provider (re-ingest after switching).
"""

import math
import zlib
from typing import Dict, List, Protocol

import openai

from core.config import settings
from core.errors import UpstreamUnavailable
from core.logger import get_logger
from core.text import tokenize

logger = get_logger(__name__)


class EmbeddingProvider(Protocol):
    name: str

    async def embed(self, texts: List[str]) -> List[List[float]]: ...


def hashed_embedding(text: str, dim: int) -> List[float]:
    counts: Dict[str, int] = {}
    for tok in tokenize(text):
        padded = f"#{tok}#"
        for feature in [f"w:{tok}"] + [f"t:{padded[i:i + 3]}" for i in range(len(padded) - 2)]:
            counts[feature] = counts.get(feature, 0) + 1
    vec = [0.0] * dim
    for feature, count in counts.items():
        weight = (1.0 + math.log(count)) * (1.0 if feature.startswith("w:") else 0.35)
        h = zlib.crc32(feature.encode("utf-8"))
        vec[h % dim] += weight if (h >> 16) & 1 else -weight
    norm = math.sqrt(sum(v * v for v in vec))
    if norm == 0:
        # A zero vector has no cosine distance; give empty text a fixed direction.
        vec[0] = 1.0
        return vec
    return [v / norm for v in vec]


class LocalHashEmbeddings:
    name = "local"

    def __init__(self, dim: int):
        self.dim = dim

    async def embed(self, texts: List[str]) -> List[List[float]]:
        return [hashed_embedding(t, self.dim) for t in texts]


class OpenAIEmbeddings:
    name = "openai"
    batch_size = 100

    def __init__(self, api_key: str, model: str):
        if not api_key:
            raise UpstreamUnavailable("Embeddings", "OPENAI_API_KEY is not configured")
        self.model = model
        self._client = openai.AsyncOpenAI(api_key=api_key, timeout=settings.PROVIDER_TIMEOUT_SECONDS)

    async def embed(self, texts: List[str]) -> List[List[float]]:
        out: List[List[float]] = []
        for i in range(0, len(texts), self.batch_size):
            batch = texts[i:i + self.batch_size]
            try:
                response = await self._client.embeddings.create(model=self.model, input=batch)
            except openai.APIError as e:
                raise UpstreamUnavailable("Embeddings", f"provider error ({type(e).__name__})") from e
            out.extend(item.embedding for item in response.data)
            logger.info(f"Embedded batch {i // self.batch_size + 1} ({len(batch)} texts)")
        return out


def get_embedder() -> EmbeddingProvider:
    provider = settings.EMBEDDING_PROVIDER.strip().lower()
    if provider == "local":
        return LocalHashEmbeddings(settings.EMBEDDING_DIM)
    if provider == "openai":
        return OpenAIEmbeddings(settings.OPENAI_API_KEY, settings.EMBEDDING_MODEL)
    raise UpstreamUnavailable("Embeddings", f"unknown EMBEDDING_PROVIDER '{provider}'")
