"""Batched embedding calls."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Any


class EmbeddingError(Exception):
    pass


def embed_texts(
    client: Any,
    texts: Sequence[str],
    *,
    model: str,
    dimensions: int,
    batch_size: int = 64,
) -> list[list[float]]:
    """Embed `texts` in batches, preserving input order.

    One request per batch instead of one per chunk: far fewer round trips and fewer
    rate-limit hits. (The API accepts up to 2048 inputs per request.)
    """
    vectors: list[list[float]] = []
    for start in range(0, len(texts), batch_size):
        batch = list(texts[start : start + batch_size])
        response = client.embeddings.create(model=model, input=batch, dimensions=dimensions)
        # Each item carries the index of its input; sort rather than trust ordering.
        data = sorted(response.data, key=lambda item: item.index)
        if len(data) != len(batch):
            raise EmbeddingError(f"expected {len(batch)} embeddings, got {len(data)}")
        for item in data:
            if len(item.embedding) != dimensions:
                raise EmbeddingError(
                    f"embedding has {len(item.embedding)} dims, expected {dimensions}"
                )
            vectors.append(list(item.embedding))
    return vectors
