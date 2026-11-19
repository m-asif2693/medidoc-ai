"""HTTP request/response models (the public API contract)."""

from __future__ import annotations

from datetime import datetime
from typing import Literal
from uuid import UUID

from pydantic import BaseModel, Field, field_validator

from .models import LabReport


class DocumentSummary(BaseModel):
    id: UUID
    filename: str
    content_type: str
    page_count: int
    created_at: datetime
    extraction_status: Literal["succeeded", "failed"]
    test_count: int


class DocumentDetail(DocumentSummary):
    chunk_count: int
    ocr_provider: str
    extracted: LabReport | None
    extraction_error: str | None


class UploadResponse(DocumentDetail):
    duplicate: bool = Field(
        default=False, description="True if this exact file was already uploaded."
    )


class ChatRequest(BaseModel):
    question: str = Field(min_length=1, max_length=2000)
    document_ids: list[UUID] | None = Field(
        default=None,
        max_length=100,
        description="Restrict the search to these documents. Omit (or []) to search all.",
    )
    include_context: bool = Field(
        default=False,
        description=(
            "Also return the retrieved chunks that were given to the model, in fused rank "
            "order. For evaluation/debugging; the gateway only allows it for admins."
        ),
    )

    @field_validator("question")
    @classmethod
    def _strip(cls, v: str) -> str:
        v = v.strip()
        if not v:
            raise ValueError("question must not be blank")
        return v


class Citation(BaseModel):
    document_id: UUID
    filename: str
    page: int
    snippet: str
    quote_verified: bool = Field(
        description="True if the model's supporting quote was found verbatim in the source."
    )


class ContextChunk(BaseModel):
    rank: int  # 1-based position after Reciprocal Rank Fusion
    document_id: UUID
    filename: str
    page: int
    content: str


class ChatResponse(BaseModel):
    answer: str
    found: bool
    citations: list[Citation]
    context: list[ContextChunk] | None = Field(
        default=None, description="Only present when include_context=true."
    )


class HealthResponse(BaseModel):
    status: Literal["ok", "degraded"]
    database: Literal["ok", "unavailable"]
