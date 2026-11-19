"""AWS Textract provider -- a sketch to demonstrate the OcrProvider seam.

Not exercised in tests or the demo (needs boto3, AWS credentials and, for PHI,
a BAA with AWS). Selected with OCR_PROVIDER=textract.

Textract's synchronous DetectDocumentText only accepts single-page documents, so
PDFs are rasterised page-by-page (same helper as the Tesseract path) and each page
image is sent separately. For large files, production code would upload to S3 and
use the asynchronous StartDocumentTextDetection API instead, and would likely use
AnalyzeDocument with FeatureTypes=["TABLES"] to get table cells directly.
"""

from __future__ import annotations

import io
from typing import Any

from PIL import Image

from .base import PDF, OcrError, OcrPage
from .pdf import iter_pdf_page_images


class TextractOcrProvider:
    name = "textract"

    def __init__(
        self,
        *,
        region: str,
        dpi: int = 200,
        max_pages: int = 50,
        poppler_path: str | None = None,
    ) -> None:
        import boto3  # optional dependency, only needed for this provider

        self._client: Any = boto3.client("textract", region_name=region)
        self._dpi = dpi
        self._max_pages = max_pages
        self._poppler_path = poppler_path

    def extract_pages(self, data: bytes, media_type: str) -> list[OcrPage]:
        if media_type != PDF:
            return [OcrPage(page=1, text=self._detect(data))]
        return [
            OcrPage(page=n, text=self._detect(_to_png(image)))
            for n, image in iter_pdf_page_images(
                data, dpi=self._dpi, max_pages=self._max_pages, poppler_path=self._poppler_path
            )
        ]

    def _detect(self, image_bytes: bytes) -> str:
        try:
            response = self._client.detect_document_text(Document={"Bytes": image_bytes})
        except Exception as exc:  # botocore errors; keep boto types out of this module
            raise OcrError("Textract request failed") from exc
        lines = [b["Text"] for b in response.get("Blocks", []) if b.get("BlockType") == "LINE"]
        return "\n".join(lines)


def _to_png(image: Image.Image) -> bytes:
    buf = io.BytesIO()
    image.save(buf, format="PNG")
    return buf.getvalue()
