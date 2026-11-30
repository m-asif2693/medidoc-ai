"""Dependency container, built once at startup and swappable in tests."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from pgvector.psycopg import register_vector
from psycopg import Connection
from psycopg_pool import ConnectionPool

from .config import Settings, get_settings
from .embeddings import Embedder, build_embedder
from .llm import build_openai_client
from .ocr import OcrProvider, build_ocr_provider
from .tokenizer import TiktokenTokenizer, Tokenizer

logger = logging.getLogger(__name__)


@dataclass
class Services:
    settings: Settings
    pool: ConnectionPool
    llm: Any  # OpenAI-compatible chat client (Groq / OpenAI / Azure / test double)
    embedder: Embedder
    ocr: OcrProvider
    tokenizer: Tokenizer

    def close(self) -> None:
        self.pool.close()


def check_embedding_dimensions(pool: ConnectionPool, expected: int) -> None:
    """Fail fast if chunks.embedding was created with another size than the model's.

    Otherwise the first upload would fail with an obscure pgvector error, e.g. after
    switching embedding providers without recreating the database.
    """
    with pool.connection() as conn:
        row = conn.execute(
            "SELECT atttypmod FROM pg_attribute "
            "WHERE attrelid = to_regclass('chunks') AND attname = 'embedding'"
        ).fetchone()
    if row is None:
        return  # schema not created yet (fresh test database)
    actual = row[0]  # for pgvector, atttypmod is the declared dimension count
    if actual not in (-1, expected):
        raise RuntimeError(
            f"chunks.embedding is vector({actual}) but EMBEDDING_DIMENSIONS={expected}. "
            "Recreate the database (docker compose down -v) or match the setting."
        )


def _configure_connection(conn: Connection) -> None:
    # Teach this connection the pgvector `vector` type (numpy arrays <-> vector).
    register_vector(conn)
    # register_vector runs a catalog query; end that implicit transaction so the
    # pool receives an idle connection.
    conn.commit()


def create_pool(database_url: str, *, min_size: int = 1, max_size: int = 10) -> ConnectionPool:
    pool = ConnectionPool(
        conninfo=database_url,
        min_size=min_size,
        max_size=max_size,
        configure=_configure_connection,
        open=False,
    )
    pool.open(wait=True, timeout=30)
    return pool


def build_services(settings: Settings | None = None) -> Services:
    settings = settings or get_settings()
    pool = create_pool(settings.database_url.get_secret_value())
    check_embedding_dimensions(pool, settings.embedding_dimensions)
    return Services(
        settings=settings,
        pool=pool,
        llm=build_openai_client(settings),
        embedder=build_embedder(settings),
        ocr=build_ocr_provider(settings),
        tokenizer=TiktokenTokenizer(),
    )
