"""Upload pipeline: validate -> OCR -> chunk -> (embed || extract) -> one atomic write.

All slow work (OCR, LLM calls) happens *before* the database transaction, and the
document row plus all its chunks are inserted in a single transaction, so there are
never half-ingested documents and no transaction is held open across network calls.
"""

from __future__ import annotations

import hashlib
import logging
import re
import time
from collections import Counter
from concurrent.futures import ThreadPoolExecutor
from dataclasses import dataclass
from uuid import UUID

import openai
from psycopg import errors as pg_errors

from . import repository
from .chunking import PageText, chunk_pages
from .embeddings import EmbeddingError, embed_texts
from .errors import (
    DocumentTooLargeError,
    ServiceUnavailableError,
    UnreadableDocumentError,
    UnsupportedMediaTypeError,
    UpstreamError,
)
from .extraction import ExtractionError, extract_lab_report
from .identifiers import find_patient_identifier, pseudonymize
from .models import LabReport
from .ocr import OcrError, OcrUnavailableError, sniff_media_type
from .phi import redact_with_stats
from .services import Services

logger = logging.getLogger(__name__)

PAGE_SEPARATOR = "\f"  # stored in documents.raw_text between pages


@dataclass(frozen=True)
class IngestResult:
    document_id: UUID
    duplicate: bool


def safe_filename(name: str | None) -> str:
    """Basename only (clients may send full paths), printable, bounded length."""
    base = re.split(r"[\\/]", name or "")[-1].strip()
    base = "".join(ch for ch in base if ch.isprintable())
    return (base or "upload")[:255]


def ingest_document(services: Services, *, filename: str | None, data: bytes) -> IngestResult:
    settings = services.settings
    if not data:
        raise UnreadableDocumentError("The uploaded file is empty.")
    if len(data) > settings.max_upload_bytes:
        raise DocumentTooLargeError(f"File exceeds the {settings.max_upload_mb} MB limit.")
    media_type = sniff_media_type(data)
    if media_type is None:
        raise UnsupportedMediaTypeError()

    sha256 = hashlib.sha256(data).hexdigest()
    with services.pool.connection() as conn:
        existing = repository.find_document_id_by_sha256(conn, sha256)
    if existing is not None:
        logger.info("duplicate upload", extra={"document_id": str(existing)})
        return IngestResult(existing, duplicate=True)

    started = time.perf_counter()

    # 1. OCR, page by page.
    try:
        ocr_pages = services.ocr.extract_pages(data, media_type)
    except OcrUnavailableError as exc:
        logger.error("ocr engine unavailable", extra={"reason": str(exc)})
        raise ServiceUnavailableError("OCR engine unavailable.") from exc
    except OcrError as exc:
        raise UnreadableDocumentError(f"The document could not be read: {exc}") from exc

    pages = [PageText(page=p.page, text=p.text) for p in ocr_pages]
    if not any(p.text.strip() for p in pages):
        raise UnreadableDocumentError("No text could be recognised in the document.")
    ocr_ms = round((time.perf_counter() - started) * 1000)

    # 2. PHI minimisation: everything downstream that reaches the LLM provider
    #    (embeddings, extraction) or is served back as context/snippets is built from
    #    the redacted text. raw_text keeps the original as the record of the document.
    redacted_pages, phi_counts = _redact_pages(pages, enabled=settings.phi_redaction_enabled)

    # 3. Chunk (page-aware) and derive the pseudonymous patient reference locally,
    #    from the unredacted text, so the MRN never leaves the service.
    chunks = chunk_pages(
        redacted_pages,
        services.tokenizer,
        max_tokens=settings.chunk_max_tokens,
        overlap_tokens=settings.chunk_overlap_tokens,
    )
    raw_text = PAGE_SEPARATOR.join(p.text for p in pages)
    identifier = find_patient_identifier(raw_text)
    patient_ref = (
        pseudonymize(identifier, settings.pseudonym_secret.get_secret_value())
        if identifier
        else None
    )

    # 4. Embedding and extraction are independent network-bound calls: run them
    #    concurrently. Embedding failure is fatal (no chunks = no search); extraction
    #    failure is recorded on the document but does not block ingestion.
    with ThreadPoolExecutor(max_workers=2, thread_name_prefix="ingest") as executor:
        embeddings_future = executor.submit(
            embed_texts,
            services.llm,
            [c.content for c in chunks],
            model=settings.embedding_model,
            dimensions=settings.embedding_dimensions,
            batch_size=settings.embedding_batch_size,
        )
        extraction_future = executor.submit(_extract, services, redacted_pages, patient_ref)
        try:
            embeddings = embeddings_future.result()
        except (openai.OpenAIError, EmbeddingError) as exc:
            logger.error("embedding failed", extra={"error_type": type(exc).__name__})
            raise UpstreamError.from_provider(exc) from exc
        report, extraction_error = extraction_future.result()

    # 5. One transaction for the document and all of its chunks.
    try:
        with services.pool.connection() as conn:
            document_id = repository.insert_document(
                conn,
                filename=safe_filename(filename),
                content_type=media_type,
                sha256=sha256,
                page_count=len(pages),
                raw_text=raw_text,
                extracted=report.model_dump(mode="json") if report else None,
                extraction_error=extraction_error,
                ocr_provider=services.ocr.name,
            )
            repository.insert_chunks(conn, document_id, chunks, embeddings)
    except pg_errors.UniqueViolation:
        # The same file was uploaded concurrently and the other request won the race.
        with services.pool.connection() as conn:
            existing = repository.find_document_id_by_sha256(conn, sha256)
        if existing is None:
            raise
        return IngestResult(existing, duplicate=True)

    logger.info(
        "document ingested",
        extra={
            "document_id": str(document_id),
            "media_type": media_type,
            "pages": len(pages),
            "chunks": len(chunks),
            "lab_results": len(report.tests) if report else 0,
            "extraction_ok": report is not None,
            "phi_redactions": dict(phi_counts),  # counts by type only, never values
            "ocr_ms": ocr_ms,
            "total_ms": round((time.perf_counter() - started) * 1000),
        },
    )
    return IngestResult(document_id, duplicate=False)


def _redact_pages(pages: list[PageText], *, enabled: bool) -> tuple[list[PageText], Counter[str]]:
    total: Counter[str] = Counter()
    if not enabled:
        return pages, total
    redacted = []
    for page in pages:
        text, counts = redact_with_stats(page.text)
        total.update(counts)
        redacted.append(PageText(page=page.page, text=text))
    return redacted, total


def _extract(
    services: Services, pages: list[PageText], patient_ref: str | None
) -> tuple[LabReport | None, str | None]:
    """Never raises for expected failures: returns (report, None) or (None, reason).

    `pages` is the redacted text: the extraction model never sees identifiers.
    """
    settings = services.settings
    # Page markers help the model keep multi-page tables straight.
    text = "\n\n".join(f"[Page {p.page}]\n{p.text.strip()}" for p in pages)
    try:
        extracted = extract_lab_report(
            services.llm,
            model=settings.chat_model,
            document_text=text[: settings.extraction_max_chars],
        )
    except ExtractionError as exc:
        logger.warning("extraction failed", extra={"reason": str(exc)})
        return None, str(exc)
    except openai.OpenAIError as exc:
        logger.warning("extraction request failed", extra={"error_type": type(exc).__name__})
        return None, f"LLM request failed ({type(exc).__name__})"
    return LabReport.from_extraction(extracted, patient_ref=patient_ref), None
