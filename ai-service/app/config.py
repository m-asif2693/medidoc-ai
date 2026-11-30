"""Runtime configuration, read only from environment variables.

Secrets have no defaults on purpose: the service fails fast at startup if one
is missing, instead of silently running with a placeholder.
"""

from __future__ import annotations

from functools import lru_cache
from pathlib import Path
from typing import Literal

from pydantic import SecretStr, field_validator, model_validator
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

    # --- secrets ------------------------------------------------------------
    database_url: SecretStr
    # Key for HMAC pseudonymisation of patient identifiers (see identifiers.py).
    pseudonym_secret: SecretStr
    # Provider keys: which one is required depends on the providers chosen below
    # (checked at startup by _provider_keys_present).
    groq_api_key: SecretStr | None = None
    openai_api_key: SecretStr | None = None
    # Shared secret the gateway sends as X-Internal-Token. When set, every route except
    # /health requires it, so the identity headers (X-User-Id/Role) can be trusted.
    # Unset = local development without the gateway.
    internal_api_token: SecretStr | None = None

    # --- LLM (chat + structured extraction) ----------------------------------
    # All three speak the OpenAI API, so one client type covers them:
    #   groq   - OpenAI-compatible endpoint, open-weight models (default for the demo)
    #   openai - api.openai.com
    #   azure  - Azure OpenAI; can be covered by a BAA (model names = deployment names)
    llm_provider: Literal["groq", "openai", "azure"] = "groq"
    groq_base_url: str = "https://api.groq.com/openai/v1"
    azure_openai_endpoint: str | None = None
    azure_openai_api_version: str = "2024-10-21"
    # Chosen by measurement: on the sample PDFs gpt-oss-120b extracted 35/35 lab values;
    # gpt-oss-20b produced off-schema JSON on 2 of 3 documents.
    chat_model: str = "openai/gpt-oss-120b"
    openai_timeout_seconds: float = 90.0
    # SDK-level retries with exponential backoff (429s, 5xx, timeouts).
    openai_max_retries: int = 3
    # Upper bound on document text sent for extraction.
    extraction_max_chars: int = 60_000

    # --- embeddings -----------------------------------------------------------
    #   local  - bge-small-en-v1.5 on ONNX Runtime inside this service: document text
    #            is never sent anywhere to be indexed (Groq has no embeddings API anyway)
    #   openai - text-embedding-3-small via the OpenAI API (dimensions parameter)
    embedding_provider: Literal["local", "openai"] = "local"
    embedding_model: str | None = None  # None -> provider default (see property)
    local_embedding_onnx_file: str = "onnx/model_quantized.onnx"  # int8, 32 MB
    # Must match the vector(N) column in db/init.sql (verified at startup).
    embedding_dimensions: int = 384
    embedding_batch_size: int = 32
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
    # 300 cl100k tokens keeps a chunk under bge-small's 512-WordPiece input limit even
    # for number-heavy lab tables (WordPiece splits "12.0-16.0" into many pieces).
    chunk_max_tokens: int = 300
    chunk_overlap_tokens: int = 50
    retrieval_candidates: int = 20  # top-k per retriever (vector, full-text)
    retrieval_context_chunks: int = 6  # chunks sent to the LLM after fusion
    rrf_k: int = 60  # RRF constant from Cormack et al. (2009)

    log_level: str = "INFO"

    @field_validator(
        "groq_api_key", "openai_api_key", "internal_api_token", "azure_openai_endpoint",
        "embedding_model", mode="before",
    )  # fmt: skip
    @classmethod
    def _blank_is_unset(cls, v: object) -> object:
        # docker compose passes unset variables as "" (e.g. ${OPENAI_API_KEY:-}).
        return None if isinstance(v, str) and not v.strip() else v

    @field_validator("pseudonym_secret")
    @classmethod
    def _secret_long_enough(cls, v: SecretStr) -> SecretStr:
        if len(v.get_secret_value()) < 16:
            raise ValueError("PSEUDONYM_SECRET must be at least 16 characters")
        return v

    @model_validator(mode="after")
    def _provider_keys_present(self) -> Settings:
        """Fail fast at startup, naming the missing variable."""
        if self.llm_provider == "groq" and self.groq_api_key is None:
            raise ValueError("GROQ_API_KEY is required when LLM_PROVIDER=groq")
        if self.llm_provider in ("openai", "azure") and self.openai_api_key is None:
            raise ValueError(f"OPENAI_API_KEY is required when LLM_PROVIDER={self.llm_provider}")
        if self.embedding_provider == "openai" and self.openai_api_key is None:
            raise ValueError("OPENAI_API_KEY is required when EMBEDDING_PROVIDER=openai")
        return self

    @property
    def resolved_embedding_model(self) -> str:
        if self.embedding_model:
            return self.embedding_model
        if self.embedding_provider == "local":
            return "Xenova/bge-small-en-v1.5"  # ONNX export of BAAI/bge-small-en-v1.5
        return "text-embedding-3-small"

    @property
    def max_upload_bytes(self) -> int:
        return self.max_upload_mb * 1024 * 1024


@lru_cache
def get_settings() -> Settings:
    return Settings()  # type: ignore[call-arg]  # values come from the environment
