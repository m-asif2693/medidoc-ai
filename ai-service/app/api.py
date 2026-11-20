"""HTTP routes. Endpoints are sync `def`: FastAPI runs them in its threadpool, which
suits the blocking work here (OCR is CPU-bound; psycopg/OpenAI calls are sync)."""

from __future__ import annotations

import hmac
from typing import Annotated, Any
from uuid import UUID

import openai
from fastapi import APIRouter, Depends, File, Query, Request, Response, Security, UploadFile
from fastapi.responses import JSONResponse
from fastapi.security import APIKeyHeader

from . import repository
from .audit import AuditEvent, audited
from .chat import AnswerGenerationError, answer_question
from .errors import ConflictError, NotFoundError, UnauthorizedError, UpstreamError
from .fhir import lab_report_to_bundle
from .ingestion import ingest_document
from .models import LabReport
from .phi import redact
from .retrieval import hybrid_search
from .schemas import (
    ChatRequest,
    ChatResponse,
    ContextChunk,
    DocumentDetail,
    DocumentSummary,
    HealthResponse,
    UploadResponse,
)
from .services import Services


def get_services(request: Request) -> Services:
    return request.app.state.services


ServicesDep = Annotated[Services, Depends(get_services)]

# Declared as an OpenAPI security scheme, so Swagger UI shows an "Authorize" button.
_internal_token_header = APIKeyHeader(name="X-Internal-Token", auto_error=False)


def verify_internal_token(
    services: ServicesDep,
    token: Annotated[str | None, Security(_internal_token_header)],
) -> None:
    """Only the gateway knows the token, which is what makes X-User-Id/X-User-Role
    trustworthy. (In AWS the service is also unreachable except from the gateway's
    security group: two independent controls.)"""
    expected = services.settings.internal_api_token
    if expected is None:
        return  # local development without the gateway
    # Compare bytes: compare_digest raises on non-ASCII str input (crafted headers).
    if token is None or not hmac.compare_digest(
        token.encode("utf-8"), expected.get_secret_value().encode("utf-8")
    ):
        raise UnauthorizedError()


# /health stays open for load-balancer and container health checks.
public_router = APIRouter()
router = APIRouter(dependencies=[Depends(verify_internal_token)])


@public_router.get("/health", response_model=HealthResponse, tags=["ops"])
def health(services: ServicesDep, response: Response) -> HealthResponse:
    try:
        with services.pool.connection(timeout=2) as conn:
            db_ok = repository.ping(conn)
    except Exception:
        db_ok = False
    if not db_ok:
        response.status_code = 503
    return HealthResponse(
        status="ok" if db_ok else "degraded", database="ok" if db_ok else "unavailable"
    )


@router.post(
    "/documents",
    response_model=UploadResponse,
    status_code=201,
    tags=["documents"],
    summary="Upload a PDF/PNG/JPEG: OCR, extract lab results, index for chat",
    responses={200: {"description": "Duplicate: this exact file was already ingested"}},
)
def upload_document(
    services: ServicesDep,
    response: Response,
    file: Annotated[UploadFile, File(description="PDF, PNG or JPEG")],
    audit: Annotated[AuditEvent, audited("document.upload")],
) -> UploadResponse:
    # Read at most limit+1 bytes so an oversized upload is rejected without
    # buffering the whole thing.
    data = file.file.read(services.settings.max_upload_bytes + 1)
    result = ingest_document(services, filename=file.filename, data=data)
    audit.resource = f"document:{result.document_id}"
    if result.duplicate:
        response.status_code = 200
    detail = _load_detail(services, result.document_id)
    return UploadResponse(**detail.model_dump(), duplicate=result.duplicate)


@router.get(
    "/documents",
    response_model=list[DocumentSummary],
    tags=["documents"],
    dependencies=[audited("document.list", resource="documents")],
)
def list_documents(
    services: ServicesDep,
    limit: Annotated[int, Query(ge=1, le=500)] = 100,
    offset: Annotated[int, Query(ge=0)] = 0,
) -> list[DocumentSummary]:
    with services.pool.connection() as conn:
        rows = repository.list_documents(conn, limit=limit, offset=offset)
    return [DocumentSummary(**_summary_fields(row)) for row in rows]


@router.get(
    "/documents/{document_id}",
    response_model=DocumentDetail,
    tags=["documents"],
    dependencies=[audited("document.view", resource="document:{document_id}")],
)
def get_document(document_id: UUID, services: ServicesDep) -> DocumentDetail:
    return _load_detail(services, document_id)


@router.get(
    "/documents/{document_id}/fhir",
    tags=["documents"],
    summary="Export extracted lab results as a FHIR R4 Bundle of Observations",
    responses={200: {"content": {"application/fhir+json": {}}}},
    dependencies=[audited("fhir.export", resource="document:{document_id}")],
)
def export_fhir(document_id: UUID, services: ServicesDep) -> JSONResponse:
    detail = _load_detail(services, document_id)
    if detail.extracted is None:
        raise ConflictError("No structured lab data for this document (extraction failed).")
    bundle = lab_report_to_bundle(detail.extracted, document_id=document_id)
    return JSONResponse(content=bundle, media_type="application/fhir+json")


@router.delete(
    "/documents/{document_id}",
    status_code=204,
    tags=["documents"],
    dependencies=[audited("document.delete", resource="document:{document_id}")],
)
def delete_document(document_id: UUID, services: ServicesDep) -> Response:
    with services.pool.connection() as conn:
        deleted = repository.delete_document(conn, document_id)
    if not deleted:
        raise NotFoundError("Document not found.")
    return Response(status_code=204)


@router.post("/chat", response_model=ChatResponse, tags=["chat"])
def chat(
    body: ChatRequest,
    services: ServicesDep,
    audit: Annotated[AuditEvent, audited("chat.query")],
) -> ChatResponse:
    settings = services.settings
    ids = body.document_ids or []
    # Which documents were queried, never the question text (it may contain PHI).
    audit.resource = "documents:" + (",".join(str(i) for i in ids) or "all")
    # Users can type identifiers into questions; minimise before the LLM sees them.
    question = redact(body.question) if settings.phi_redaction_enabled else body.question
    try:
        chunks = hybrid_search(
            services.pool,
            services.llm,
            question=question,
            document_ids=body.document_ids,
            embedding_model=settings.embedding_model,
            embedding_dimensions=settings.embedding_dimensions,
            candidates=settings.retrieval_candidates,
            limit=settings.retrieval_context_chunks,
            rrf_k=settings.rrf_k,
        )
        response = answer_question(
            services.llm, model=settings.chat_model, question=question, chunks=chunks
        )
    except openai.OpenAIError as exc:
        raise UpstreamError.from_provider(exc) from exc
    except AnswerGenerationError as exc:
        raise UpstreamError("The AI provider returned an invalid answer. Please retry.") from exc

    if body.include_context:
        response.context = [
            ContextChunk(
                rank=rank,
                document_id=chunk.document_id,
                filename=chunk.filename,
                page=chunk.page,
                content=chunk.content,
            )
            for rank, chunk in enumerate(chunks, start=1)
        ]
    return response


def _summary_fields(row: dict[str, Any]) -> dict[str, Any]:
    return {
        "id": row["id"],
        "filename": row["filename"],
        "content_type": row["content_type"],
        "page_count": row["page_count"],
        "created_at": row["created_at"],
        "extraction_status": "succeeded" if row["has_extraction"] else "failed",
        "test_count": row["test_count"],
    }


def _load_detail(services: Services, document_id: UUID) -> DocumentDetail:
    with services.pool.connection() as conn:
        row = repository.get_document(conn, document_id)
    if row is None:
        raise NotFoundError("Document not found.")
    extracted = row["extracted"]
    return DocumentDetail(
        **_summary_fields(row),
        chunk_count=row["chunk_count"],
        ocr_provider=row["ocr_provider"],
        extracted=LabReport.model_validate(extracted) if extracted is not None else None,
        extraction_error=row["extraction_error"],
    )
