"""OCR provider abstraction.

The rest of the pipeline only depends on `OcrProvider.extract_pages`, so the engine
(local Tesseract today, AWS Textract / Azure Document Intelligence in production) is
a configuration choice: OCR_PROVIDER=tesseract|textract.
"""

from __future__ import annotations

from dataclasses import dataclass
from typing import Protocol

PDF = "application/pdf"
PNG = "image/png"
JPEG = "image/jpeg"
SUPPORTED_MEDIA_TYPES = frozenset({PDF, PNG, JPEG})


@dataclass(frozen=True)
class OcrPage:
    page: int  # 1-based page number, preserved end-to-end for citations
    text: str


class OcrError(Exception):
    """The document could not be read (corrupt, encrypted, too many pages...). -> 422"""


class OcrUnavailableError(Exception):
    """The OCR engine itself is missing/misconfigured (server-side problem). -> 503"""


class OcrProvider(Protocol):
    name: str

    def extract_pages(self, data: bytes, media_type: str) -> list[OcrPage]:
        """Return one OcrPage per page, in order."""
        ...


def sniff_media_type(data: bytes) -> str | None:
    """Identify the file from its magic bytes; the client's Content-Type is not trusted."""
    if data.startswith(b"%PDF-"):
        return PDF
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return PNG
    if data.startswith(b"\xff\xd8\xff"):
        return JPEG
    return None
