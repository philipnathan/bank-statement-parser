"""Upload orchestration for a statement conversion.

The route hands over an open stream and a bank value; this service writes the
upload to a per-request temporary file, validates the PDF, resolves the parser,
runs it, and removes the file in a ``with`` block. It never imports Flask and
never logs statement content.
"""

import shutil
import tempfile
import time
from dataclasses import replace
from pathlib import Path
from typing import BinaryIO, cast

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.config import Settings
from app.domain.errors import InvalidPDF, NoTransactions, TooManyPages
from app.domain.models import ParseResult
from app.parsers.base import Parser
from app.parsers.jtrust import JTrustParser
from app.parsers.ocr import OcrConfig, load_ocr_config
from app.parsers.registry import resolve_bank

_MAGIC = b"%PDF-"
_CHUNK_SIZE = 1024 * 1024


class ConversionService:
    """Validate one upload and run the selected bank parser."""

    def __init__(
        self,
        *,
        max_pages: int,
        max_ocr_pages: int,
        ocr_config: OcrConfig | None = None,
    ) -> None:
        self._max_pages = max_pages
        self._max_ocr_pages = max_ocr_pages
        self._ocr_config = ocr_config

    @classmethod
    def from_settings(cls, settings: Settings) -> ConversionService:
        """Build the service from the application settings."""
        return cls(
            max_pages=settings.max_pages,
            max_ocr_pages=settings.max_ocr_pages,
            ocr_config=OcrConfig(
                tesseract_cmd=settings.tesseract_cmd or None,
                lang=settings.ocr_lang,
                max_pages=settings.max_ocr_pages,
            ),
        )

    def parse(self, stream: BinaryIO, *, bank: str) -> ParseResult:
        """Parse one uploaded statement and return its typed result.

        Raises:
            UnsupportedBank: the bank is not registered.
            InvalidPDF: the upload is not a readable, unencrypted PDF.
            TooManyPages: the page count exceeds the configured limit.
            NoTransactions: the parser returned no rows.
        """
        parser_class = resolve_bank(bank)

        with tempfile.TemporaryDirectory(prefix="bsp-") as directory:
            path = Path(directory) / "statement.pdf"
            self._save(stream, path)
            self._check_magic(path)
            pages = self._page_count(path)

            limit = self._max_ocr_pages if parser_class.engine == "ocr" else self._max_pages
            if pages > limit:
                raise TooManyPages()

            parser = self._build_parser(parser_class)
            started = time.perf_counter()
            result = parser.parse(path)
            duration_ms = int(round((time.perf_counter() - started) * 1000))

        if not result.transactions:
            raise NoTransactions()

        metadata = dict(result.metadata)
        metadata["duration_ms"] = duration_ms
        return replace(result, metadata=metadata)

    def _build_parser(self, parser_class: type[Parser]) -> Parser:
        if parser_class.engine == "ocr":
            ocr_parser = cast(type[JTrustParser], parser_class)
            return ocr_parser(self._ocr_config or load_ocr_config())
        return parser_class()

    @staticmethod
    def _save(stream: BinaryIO, path: Path) -> None:
        with path.open("wb") as target:
            shutil.copyfileobj(stream, target, length=_CHUNK_SIZE)

    @staticmethod
    def _check_magic(path: Path) -> None:
        with path.open("rb") as source:
            if source.read(len(_MAGIC)) != _MAGIC:
                raise InvalidPDF()

    @staticmethod
    def _page_count(path: Path) -> int:
        try:
            reader = PdfReader(str(path))
            if reader.is_encrypted:
                raise InvalidPDF()
            return len(reader.pages)
        except (PdfReadError, OSError) as exc:
            raise InvalidPDF() from exc
