"""Local OCR: poppler renders PDF pages, Tesseract reads them."""

from __future__ import annotations

import io

import pytesseract
from PIL import Image, ImageOps, UnidentifiedImageError

from .base import PDF, OcrError, OcrPage, OcrUnavailableError
from .pdf import iter_pdf_page_images


class TesseractOcrProvider:
    name = "tesseract"

    def __init__(
        self,
        *,
        dpi: int = 400,
        lang: str = "eng",
        psm: int = 6,
        max_pages: int = 50,
        timeout_seconds: int = 120,
        tesseract_cmd: str | None = None,
        poppler_path: str | None = None,
    ) -> None:
        if tesseract_cmd:
            pytesseract.pytesseract.tesseract_cmd = tesseract_cmd
        self._dpi = dpi
        self._lang = lang
        # preserve_interword_spaces keeps column gaps instead of collapsing them,
        # which helps the LLM line values up with their columns.
        self._config = f"--psm {psm} -c preserve_interword_spaces=1"
        self._max_pages = max_pages
        self._timeout = timeout_seconds
        self._poppler_path = poppler_path

    def extract_pages(self, data: bytes, media_type: str) -> list[OcrPage]:
        if media_type == PDF:
            return [
                OcrPage(page=n, text=self._ocr_image(image))
                for n, image in iter_pdf_page_images(
                    data,
                    dpi=self._dpi,
                    max_pages=self._max_pages,
                    poppler_path=self._poppler_path,
                    timeout=self._timeout,
                )
            ]
        try:
            image = Image.open(io.BytesIO(data))
            image.load()
        except (UnidentifiedImageError, OSError, Image.DecompressionBombError) as exc:
            raise OcrError("could not decode image") from exc
        # Phone photos carry their rotation in EXIF; apply it before OCR.
        return [OcrPage(page=1, text=self._ocr_image(ImageOps.exif_transpose(image)))]

    def _ocr_image(self, image: Image.Image) -> str:
        if image.mode != "L":
            image = image.convert("L")
        try:
            return pytesseract.image_to_string(
                image, lang=self._lang, config=self._config, timeout=self._timeout
            )
        except pytesseract.TesseractNotFoundError as exc:
            raise OcrUnavailableError(
                "tesseract not found; install tesseract-ocr or set TESSERACT_CMD"
            ) from exc
        # Order matters: TesseractError subclasses RuntimeError, and pytesseract
        # signals timeouts with a bare RuntimeError.
        except pytesseract.TesseractError as exc:
            raise OcrError("OCR failed") from exc
        except RuntimeError as exc:
            raise OcrError("OCR timed out") from exc
