"""PDF rasterisation shared by OCR providers (poppler via pdf2image)."""

from __future__ import annotations

from collections.abc import Iterator

from pdf2image import convert_from_bytes, pdfinfo_from_bytes
from pdf2image.exceptions import (
    PDFInfoNotInstalledError,
    PDFPageCountError,
    PDFPopplerTimeoutError,
    PDFSyntaxError,
)
from PIL import Image

from .base import OcrError, OcrUnavailableError


def iter_pdf_page_images(
    data: bytes,
    *,
    dpi: int,
    max_pages: int,
    poppler_path: str | None = None,
    timeout: int = 120,
) -> Iterator[tuple[int, Image.Image]]:
    """Yield (page_number, image) one page at a time.

    Rendering page-by-page (first_page=last_page) keeps memory bounded: a 50-page
    PDF at 300 DPI would otherwise hold ~1.5 GB of bitmaps at once.
    """
    try:
        info = pdfinfo_from_bytes(data, poppler_path=poppler_path, timeout=timeout)
    except PDFInfoNotInstalledError as exc:
        raise OcrUnavailableError(
            "poppler (pdfinfo/pdftoppm) not found; install poppler-utils or set POPPLER_PATH"
        ) from exc
    except (PDFPageCountError, PDFSyntaxError) as exc:
        raise OcrError("could not read PDF (corrupt or password-protected)") from exc

    page_count = int(info.get("Pages", 0))
    if page_count < 1:
        raise OcrError("PDF has no pages")
    if page_count > max_pages:
        raise OcrError(f"PDF has {page_count} pages; the limit is {max_pages}")

    for page in range(1, page_count + 1):
        try:
            images = convert_from_bytes(
                data,
                dpi=dpi,
                first_page=page,
                last_page=page,
                poppler_path=poppler_path,
                grayscale=True,
                timeout=timeout,
            )
        except PDFPopplerTimeoutError as exc:
            raise OcrError(f"timed out rendering page {page}") from exc
        if not images:
            raise OcrError(f"could not render page {page}")
        yield page, images[0]
