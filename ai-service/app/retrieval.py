"""Hybrid retrieval: pgvector (semantic) + Postgres full-text (lexical), fused with RRF.

Why hybrid: embeddings are good at paraphrase ("blood sugar" ~ "glucose") but weak
at exact tokens such as test abbreviations, codes and numbers ("HbA1c", "eGFR",
"SYN-100234"); keyword search is the opposite. Running both and fusing gets the
strengths of each.

Why Reciprocal Rank Fusion: cosine similarities and ts_rank scores live on different,
uncalibrated scales, so adding them is meaningless. RRF uses only each result's
*rank*: score(d) = sum over lists of 1 / (k + rank(d)). There is nothing to tune
except k (60 is the standard value from Cormack et al., 2009), and documents that
appear high in both lists win.
"""

from __future__ import annotations

import logging
from collections.abc import Hashable, Sequence
from typing import Any, TypeVar
from uuid import UUID

from . import repository
from .embeddings import embed_texts
from .repository import RetrievedChunk

logger = logging.getLogger(__name__)

K = TypeVar("K", bound=Hashable)

__all__ = ["RetrievedChunk", "hybrid_search", "reciprocal_rank_fusion"]


def reciprocal_rank_fusion(
    rankings: Sequence[Sequence[K]], *, k: int = 60
) -> list[tuple[K, float]]:
    """Fuse ranked lists of ids. Returns (id, score) sorted best-first.

    Ties are broken by the best rank the id achieved in any list, then by first
    appearance, so the output is deterministic.
    """
    if k < 0:
        raise ValueError("k must be non-negative")
    scores: dict[K, float] = {}
    best_rank: dict[K, int] = {}
    for ranking in rankings:
        seen: set[K] = set()
        for rank, key in enumerate(ranking, start=1):
            if key in seen:  # a list should not vote twice for the same id
                continue
            seen.add(key)
            scores[key] = scores.get(key, 0.0) + 1.0 / (k + rank)
            best_rank[key] = min(best_rank.get(key, rank), rank)
    # sorted() is stable, so equal (score, best_rank) keep first-appearance order.
    return sorted(scores.items(), key=lambda item: (-item[1], best_rank[item[0]]))


def hybrid_search(
    pool: Any,
    client: Any,
    *,
    question: str,
    document_ids: Sequence[UUID] | None,
    embedding_model: str,
    embedding_dimensions: int,
    candidates: int,
    limit: int,
    rrf_k: int,
) -> list[RetrievedChunk]:
    # Embed first, so no pooled DB connection is held during the network call.
    [query_embedding] = embed_texts(
        client, [question], model=embedding_model, dimensions=embedding_dimensions
    )
    with pool.connection() as conn:
        vector_hits = repository.vector_search(
            conn, query_embedding, limit=candidates, document_ids=document_ids
        )
        keyword_hits = repository.fulltext_search(
            conn, question, limit=candidates, document_ids=document_ids
        )

    by_id = {c.chunk_id: c for c in [*vector_hits, *keyword_hits]}
    fused = reciprocal_rank_fusion(
        [[c.chunk_id for c in vector_hits], [c.chunk_id for c in keyword_hits]], k=rrf_k
    )
    logger.info(
        "hybrid retrieval",
        extra={
            "vector_hits": len(vector_hits),
            "keyword_hits": len(keyword_hits),
            "fused": len(fused),
            "returned": min(limit, len(fused)),
        },
    )
    return [by_id[chunk_id] for chunk_id, _ in fused[:limit]]
