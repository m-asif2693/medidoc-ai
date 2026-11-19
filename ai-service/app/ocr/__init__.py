"""OCR providers. Use `build_ocr_provider` to get the configured one."""

from __future__ import annotations

from ..config import Settings
from .base import (
    SUPPORTED_MEDIA_TYPES,
    OcrError,
    OcrPage,
    OcrProvider,
    OcrUnavailableError,
    sniff_media_type,
)

__all__ = [
    "SUPPORTED_MEDIA_TYPES",
    "OcrError",
    "OcrPage",
    "OcrProvider",
    "OcrUnavailableError",
    "build_ocr_provider",
    "sniff_media_type",
]


def build_ocr_provider(settings: Settings) -> OcrProvider:
    if settings.ocr_provider == "textract":
        from .textract import TextractOcrProvider

        return TextractOcrProvider(
            region=settings.aws_region,
            max_pages=settings.max_pages,
            poppler_path=settings.poppler_path,
        )

    from .tesseract import TesseractOcrProvider

    return TesseractOcrProvider(
        dpi=settings.ocr_dpi,
        lang=settings.ocr_lang,
        psm=settings.tesseract_psm,
        max_pages=settings.max_pages,
        timeout_seconds=settings.ocr_timeout_seconds,
        tesseract_cmd=settings.tesseract_cmd,
        poppler_path=settings.poppler_path,
    )
