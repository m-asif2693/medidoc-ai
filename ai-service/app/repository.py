"""All SQL lives here. Functions take an open psycopg connection; callers own the
transaction (psycopg_pool's `pool.connection()` commits on success, rolls back on error).
"""

from __future__ import annotations

from collections.abc import Sequence
from dataclasses import dataclass
from typing import Any
from uuid import UUID

import numpy as np
from psycopg import Connection
from psycopg.rows import dict_row
from psycopg.types.json import Jsonb

from .chunking import TextChunk

INSERT_BATCH_SIZE = 200


@dataclass(frozen=True)
class RetrievedChunk:
    chunk_id: int
    document_id: UUID
    filename: str
    page: int
    chunk_index: int
    content: str


# ---------------------------------------------------------------------------
# documents
# ---------------------------------------------------------------------------

_SUMMARY_COLUMNS = """
    d.id, d.filename, d.content_type, d.page_count, d.created_at,
    d.extracted IS NOT NULL AS has_extraction,
    COALESCE(jsonb_array_length(d.extracted -> 'tests'), 0) AS test_count
"""


def find_document_id_by_sha256(conn: Connection, sha256: str) -> UUID | None:
    row = conn.execute("SELECT id FROM documents WHERE sha256 = %s", (sha256,)).fetchone()
    return row[0] if row else None


def insert_document(
    conn: Connection,
    *,
    filename: str,
    content_type: str,
    sha256: str,
    page_count: int,
    raw_text: str,
    extracted: dict[str, Any] | None,
    extraction_error: str | None,
    ocr_provider: str,
) -> UUID:
    row = conn.execute(
        """
        INSERT INTO documents
            (filename, content_type, sha256, page_count, raw_text,
             extracted, extraction_error, ocr_provider)
        VALUES (%s, %s, %s, %s, %s, %s, %s, %s)
        RETURNING id
        """,
        (
            filename,
            content_type,
            sha256,
            page_count,
            raw_text,
            Jsonb(extracted) if extracted is not None else None,
            extraction_error,
            ocr_provider,
        ),
    ).fetchone()
    assert row is not None
    return row[0]


def insert_chunks(
    conn: Connection,
    document_id: UUID,
    chunks: Sequence[TextChunk],
    embeddings: Sequence[Sequence[float]],
) -> None:
    rows = [
        (
            document_id,
            chunk.page,
            chunk.chunk_index,
            chunk.content,
            chunk.token_count,
            np.asarray(embedding, dtype=np.float32),  # adapted to `vector` by pgvector
        )
        for chunk, embedding in zip(chunks, embeddings, strict=True)
    ]
    with conn.cursor() as cur:
        # executemany pipelines the statements (psycopg 3); batching bounds memory
        # and statement size for very long documents.
        for start in range(0, len(rows), INSERT_BATCH_SIZE):
            cur.executemany(
                """
                INSERT INTO chunks
                    (document_id, page, chunk_index, content, token_count, embedding)
                VALUES (%s, %s, %s, %s, %s, %s)
                """,
                rows[start : start + INSERT_BATCH_SIZE],
            )


def list_documents(conn: Connection, *, limit: int = 100, offset: int = 0) -> list[dict]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            f"SELECT {_SUMMARY_COLUMNS} FROM documents d "
            "ORDER BY d.created_at DESC, d.id LIMIT %s OFFSET %s",
            (limit, offset),
        )
        return cur.fetchall()


def get_document(conn: Connection, document_id: UUID) -> dict | None:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            f"""
            SELECT {_SUMMARY_COLUMNS},
                   d.extracted, d.extraction_error, d.ocr_provider,
                   (SELECT count(*) FROM chunks c WHERE c.document_id = d.id) AS chunk_count
            FROM documents d
            WHERE d.id = %s
            """,
            (document_id,),
        )
        return cur.fetchone()


def delete_document(conn: Connection, document_id: UUID) -> bool:
    cur = conn.execute("DELETE FROM documents WHERE id = %s", (document_id,))
    return cur.rowcount > 0


# ---------------------------------------------------------------------------
# retrieval
# ---------------------------------------------------------------------------

_DOC_FILTER = "(%(doc_ids)s::uuid[] IS NULL OR c.document_id = ANY(%(doc_ids)s::uuid[]))"


def vector_search(
    conn: Connection,
    embedding: Sequence[float],
    *,
    limit: int,
    document_ids: Sequence[UUID] | None,
) -> list[RetrievedChunk]:
    with conn.cursor(row_factory=dict_row) as cur:
        # Filtered ANN pitfall: HNSW returns ef_search candidates and the WHERE clause
        # filters them afterwards, so a selective document filter can yield fewer
        # than `limit` rows. pgvector >= 0.8 iterative scans keep walking the graph
        # until enough rows pass the filter. SET LOCAL scopes it to this transaction.
        cur.execute("SET LOCAL hnsw.iterative_scan = strict_order")
        cur.execute(
            f"""
            SELECT c.id AS chunk_id, c.document_id, d.filename, c.page, c.chunk_index, c.content
            FROM chunks c
            JOIN documents d ON d.id = c.document_id
            WHERE {_DOC_FILTER}
            ORDER BY c.embedding <=> %(embedding)s   -- cosine distance, uses the HNSW index
            LIMIT %(limit)s
            """,
            {
                "embedding": np.asarray(embedding, dtype=np.float32),
                "doc_ids": list(document_ids) if document_ids else None,
                "limit": limit,
            },
        )
        return [RetrievedChunk(**row) for row in cur.fetchall()]


def fulltext_search(
    conn: Connection,
    question: str,
    *,
    limit: int,
    document_ids: Sequence[UUID] | None,
) -> list[RetrievedChunk]:
    with conn.cursor(row_factory=dict_row) as cur:
        cur.execute(
            f"""
            WITH q AS (
                -- plainto_tsquery ANDs every term ('hemoglobin' & 'valu'), so a chunk
                -- missing any one word of a natural-language question would not match.
                -- Rewriting & to | gives OR semantics; ts_rank_cd still ranks chunks
                -- that match more (and closer) terms higher.
                SELECT replace(plainto_tsquery('english', %(question)s)::text, '&', '|')::tsquery
                       AS query
            )
            SELECT c.id AS chunk_id, c.document_id, d.filename, c.page, c.chunk_index, c.content
            FROM q, chunks c
            JOIN documents d ON d.id = c.document_id
            WHERE c.tsv @@ q.query AND {_DOC_FILTER}
            ORDER BY ts_rank_cd(c.tsv, q.query) DESC, c.id
            LIMIT %(limit)s
            """,
            {
                "question": question,
                "doc_ids": list(document_ids) if document_ids else None,
                "limit": limit,
            },
        )
        return [RetrievedChunk(**row) for row in cur.fetchall()]


def ping(conn: Connection) -> bool:
    return conn.execute("SELECT 1").fetchone() == (1,)


# ---------------------------------------------------------------------------
# audit
# ---------------------------------------------------------------------------


def insert_audit_log(
    conn: Connection,
    *,
    user_id: str,
    role: str,
    action: str,
    resource: str | None,
    ip: str | None,
    status_code: int | None,
) -> None:
    conn.execute(
        """
        INSERT INTO audit_logs (user_id, role, action, resource, ip, status_code)
        VALUES (%s, %s, %s, %s, %s::inet, %s)
        """,
        (user_id, role, action, resource, ip, status_code),
    )
