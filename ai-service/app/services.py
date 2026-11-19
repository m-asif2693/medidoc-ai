"""Dependency container, built once at startup and swappable in tests."""

from __future__ import annotations

import logging
from dataclasses import dataclass
from typing import Any

from pgvector.psycopg import register_vector
from psycopg import Connection
from psycopg_pool import ConnectionPool

from .config import Settings, get_settings
from .llm import build_openai_client
from .ocr import OcrProvider, build_ocr_provider
from .tokenizer import TiktokenTokenizer, Tokenizer

logger = logging.getLogger(__name__)


@dataclass
class Services:
    settings: Settings
    pool: ConnectionPool
    llm: Any  # OpenAI-compatible client (OpenAI / AzureOpenAI / test double)
    ocr: OcrProvider
    tokenizer: Tokenizer

    def close(self) -> None:
        self.pool.close()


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
    return Services(
        settings=settings,
        pool=create_pool(settings.database_url.get_secret_value()),
        llm=build_openai_client(settings),
        ocr=build_ocr_provider(settings),
        tokenizer=TiktokenTokenizer(),
    )
