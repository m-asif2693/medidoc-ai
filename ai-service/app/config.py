"""Runtime configuration, read only from environment variables.

Secrets have no defaults on purpose: the service fails fast at startup if one
is missing, instead of silently running with a placeholder.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, field_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

_SERVICE_DIR = Path(__file__).resolve().parents[1]
_REPO_ROOT = _SERVICE_DIR.parent


class Settings(BaseSettings):
    model_config = SettingsConfigDict(
        # Local-dev convenience only. Containers get real env vars (in AWS they are
        # injected from Secrets Manager). Missing files are ignored; .env is gitignored.
        env_file=(_REPO_ROOT / ".env", _SERVICE_DIR / ".env"),
        env_file_encoding="utf-8",
        extra="ignore",
    )

    # --- secrets (required) -------------------------------------------------
    database_url: SecretStr
    openai_api_key: SecretStr
    # Key for HMAC pseudonymisation of patient identifiers (see identifiers.py).
    pseudonym_secret: SecretStr
    # Shared secret the gateway sends as X-Internal-Token. When set, every route except
    # /health requires it, so the identity headers (X-User-Id/Role) can be trusted.
    # Unset = local development without the gateway.
    internal_api_token: SecretStr | None = None

    # --- LLM ----------------------------------------------------------------
    # "azure" swaps in Azure OpenAI (same SDK surface; can be covered by a BAA).
    # With Azure, the model names below are deployment names.
    llm_provider: Literal["openai", "azure"] = "openai"
    azure_openai_endpoint: str | None = None
    azure_openai_api_version: str = "2024-10-21"
    chat_model: str = "gpt-4o-mini"
    embedding_model: str = "text-embedding-3-small"
    # Must match the vector(N) column in db/init.sql.
    embedding_dimensions: int = 1536
    embedding_batch_size: int = 64
    openai_timeout_seconds: float = 60.0
    # SDK-level retries with exponential backoff (429s, 5xx, timeouts).
    openai_max_retries: int = 3
    # Upper bound on document text sent for extraction (gpt-4o-mini has a 128k context).
    extraction_max_chars: int = 60_000
    # Redact direct identifiers from everything sent to the LLM (embeddings, extraction,
    # chat). Only disable for a use case that truly needs identifiers AND a provider
    # covered by a BAA.
    phi_redaction_enabled: bool = True

    # --- OCR ----------------------------------------------------------------
    ocr_provider: Literal["tesseract", "textract"] = "tesseract"
    # 400 rather than the usual 300: on real output, 300 DPI dropped the decimal point in
    # bold table text ("Creatinine 1.3" -> "13"); 400 reads it correctly for +0.2 s/page.
    ocr_dpi: int = 400
    ocr_lang: str = "eng"
    # Page segmentation mode 6 = "single uniform block of text". It keeps each
    # table row on one line, whereas the default (3) can split lab-report columns
    # into separate blocks and detach values from test names.
    tesseract_psm: int = 6
    ocr_timeout_seconds: int = 120
    # Only needed when running outside Docker on Windows/macOS without PATH entries.
    tesseract_cmd: str | None = None
    poppler_path: str | None = None
    aws_region: str = "us-east-1"

    # --- ingestion limits ---------------------------------------------------
    max_upload_mb: int = 20
    max_pages: int = 50

    # --- chunking & retrieval -----------------------------------------------
    chunk_max_tokens: int = 500
    chunk_overlap_tokens: int = 50
    retrieval_candidates: int = 20  # top-k per retriever (vector, full-text)
    retrieval_context_chunks: int = 6  # chunks sent to the LLM after fusion
    rrf_k: int = 60  # RRF constant from Cormack et al. (2009)

    log_level: str = "INFO"

    @field_validator("pseudonym_secret")
    @classmethod
    def _secret_long_enough(cls, v: SecretStr) -> SecretStr:
        if len(v.get_secret_value()) < 16:
            raise ValueError("PSEUDONYM_SECRET must be at least 16 characters")
        return v

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
