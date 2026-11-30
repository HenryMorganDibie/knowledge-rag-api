"""
Embedding entry points used by ingestion and retrieval. The provider
(OpenAI or local hashing) is chosen by EMBEDDING_PROVIDER; see providers/embeddings.py.
"""

from typing import List

from providers.embeddings import get_embedder


async def embed_texts(texts: List[str]) -> List[List[float]]:
    """Embed texts in input order. Empty input makes no provider call."""
    if not texts:
        return []
    return await get_embedder().embed(texts)


async def embed_query(query: str) -> List[float]:
    return (await get_embedder().embed([query], query=True))[0]
