"""Tesseract and pypdfium2 adapter for OCR-based statement parsers.

The text parsers read a PDF directly; the OCR parser cannot. This module owns the
one place that renders pages and asks Tesseract for word boxes, so the JTRUST
parser only has to turn OCR data into transactions.

Tesseract is optional at runtime. Availability is checked before rendering, and
a missing binary becomes ``OcrUnavailable`` rather than a library exception.
"""

import os
from collections.abc import Iterator
from dataclasses import dataclass
from functools import lru_cache
from pathlib import Path
from typing import Any, cast

import pypdfium2 as pdfium
import pytesseract

from app.domain.errors import InvalidPDF, OcrUnavailable, ParseFailed

DEFAULT_LANG = "eng"
DEFAULT_MAX_OCR_PAGES = 20
DEFAULT_RENDER_SCALE = 2.0


@dataclass(frozen=True, slots=True)
class OcrConfig:
    """Settings for one OCR run."""

    tesseract_cmd: str | None = None
    lang: str = DEFAULT_LANG
    max_pages: int = DEFAULT_MAX_OCR_PAGES
    scale: float = DEFAULT_RENDER_SCALE


def load_ocr_config() -> OcrConfig:
    """Read the OCR settings from ``BSP_`` environment variables.

    M5 can build the same object from ``Settings`` and pass it explicitly; this
    loader keeps the parser usable before the service layer exists.
    """
    command = os.environ.get("BSP_TESSERACT_CMD", "").strip() or None
    language = os.environ.get("BSP_OCR_LANG", DEFAULT_LANG).strip() or DEFAULT_LANG
    max_pages = _positive_int("BSP_MAX_OCR_PAGES", DEFAULT_MAX_OCR_PAGES)
    return OcrConfig(tesseract_cmd=command, lang=language, max_pages=max_pages)


def tesseract_available(cmd: str | None = None) -> bool:
    """Return whether the Tesseract binary can be executed."""
    return _tesseract_version(cmd) is not None


def ocr_pages(
    pdf_path: Path,
    config: OcrConfig,
) -> Iterator[tuple[int, dict[str, list[Any]]]]:
    """Yield ``(page_number, ocr_data)`` for every page, up to the page limit.

    Raises:
        OcrUnavailable: Tesseract is missing or cannot run the configured language.
        InvalidPDF: the file cannot be opened or rendered as a PDF.
        ParseFailed: the document exceeds the OCR page limit.
    """
    _configure_tesseract(config.tesseract_cmd)
    if not tesseract_available(config.tesseract_cmd):
        raise OcrUnavailable()

    try:
        with pdfium.PdfDocument(str(pdf_path)) as document:
            page_count = len(document)
            if page_count > config.max_pages:
                raise ParseFailed(
                    f"The statement has {page_count} pages; OCR is limited to {config.max_pages}."
                )

            for index in range(page_count):
                page = document.get_page(index)
                try:
                    bitmap = page.render(scale=config.scale)
                finally:
                    page.close()

                try:
                    image = bitmap.to_pil()
                    try:
                        data = pytesseract.image_to_data(
                            image,
                            lang=config.lang,
                            output_type=pytesseract.Output.DICT,
                        )
                    except (pytesseract.TesseractNotFoundError, pytesseract.TesseractError) as exc:
                        raise OcrUnavailable() from exc
                finally:
                    bitmap.close()

                yield index + 1, cast(dict[str, list[Any]], data)
    except (pdfium.PdfiumError, OSError) as exc:
        raise InvalidPDF() from exc


def _configure_tesseract(cmd: str | None) -> None:
    if cmd:
        pytesseract.pytesseract.tesseract_cmd = cmd


@lru_cache(maxsize=8)
def _tesseract_version(cmd: str | None) -> str | None:
    _configure_tesseract(cmd)
    try:
        return str(pytesseract.get_tesseract_version())
    except pytesseract.TesseractNotFoundError, pytesseract.TesseractError, OSError:
        return None


def _positive_int(name: str, default: int) -> int:
    raw = os.environ.get(name, "").strip()
    if not raw:
        return default
    try:
        value = int(raw)
    except ValueError:
        return default
    return value if value > 0 else default
