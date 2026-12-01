"""Upload orchestration for a statement conversion.

The route hands over an open stream and a bank value; this service writes the
upload to a per-request temporary file, validates the PDF, resolves the parser,
runs it, and removes the file in a ``with`` block. It never imports Flask and
never logs statement content.

``parse`` returns the typed result. ``convert`` runs the same parse path once and
turns the result into an in-memory workbook with a generated download name.
"""

import re
import shutil
import tempfile
import time
from collections.abc import Callable
from dataclasses import dataclass, replace
from datetime import UTC, datetime
from pathlib import Path
from typing import BinaryIO, cast

from pypdf import PdfReader
from pypdf.errors import PdfReadError

from app.config import Settings
from app.domain.errors import InvalidPDF, NoTransactions, TooManyPages
from app.domain.models import ParseResult
from app.exporters.excel import XLSX_MEDIA_TYPE, export_workbook
from app.parsers.base import Parser
from app.parsers.jtrust import JTrustParser
from app.parsers.ocr import OcrConfig, load_ocr_config
from app.parsers.registry import resolve_bank

_MAGIC = b"%PDF-"
_CHUNK_SIZE = 1024 * 1024
_FILENAME_UNSAFE = re.compile(r"[^A-Z0-9_]+")


def _utc_now() -> datetime:
    """Return the current UTC time; tests replace this with a fixed clock."""
    return datetime.now(UTC)


@dataclass(frozen=True, slots=True)
class WorkbookDownload:
    """A generated workbook and the headers the route needs to deliver it."""

    content: bytes
    filename: str
    media_type: str


class ConversionService:
    """Validate one upload and run the selected bank parser."""

    def __init__(
        self,
        *,
        max_pages: int,
        max_ocr_pages: int,
        ocr_config: OcrConfig | None = None,
        sheet_name: str = "Transactions",
        clock: Callable[[], datetime] | None = None,
    ) -> None:
        self._max_pages = max_pages
        self._max_ocr_pages = max_ocr_pages
        self._ocr_config = ocr_config
        self._sheet_name = sheet_name
        self._clock = clock if clock is not None else _utc_now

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
            sheet_name=settings.excel_sheet_name,
        )

    def parse(self, stream: BinaryIO, *, bank: str) -> ParseResult:
        """Parse one uploaded statement and return its typed result.

        Raises:
            UnsupportedBank: the bank is not registered.
            InvalidPDF: the upload is not a readable, unencrypted PDF.
            TooManyPages: the page count exceeds the configured limit.
            NoTransactions: the parser returned no rows.
        """
        return self._parse(stream, bank=bank)

    def convert(self, stream: BinaryIO, *, bank: str) -> WorkbookDownload:
        """Parse one upload and return its workbook, filename, and media type.

        Raises the same domain errors as :meth:`parse`.
        """
        result = self._parse(stream, bank=bank)
        return WorkbookDownload(
            content=export_workbook(result, sheet_name=self._sheet_name),
            filename=_workbook_filename(result.bank, self._clock()),
            media_type=XLSX_MEDIA_TYPE,
        )

    def _parse(self, stream: BinaryIO, *, bank: str) -> ParseResult:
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

        has_table_rows = result.table is not None and bool(result.table.rows)
        if not result.transactions and not has_table_rows:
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
            # The legacy tool opened permission-only PDFs with an empty user
            # password. Try the same; a real password still fails.
            if reader.is_encrypted and not reader.decrypt(""):
                raise InvalidPDF()
            return len(reader.pages)
        except (PdfReadError, OSError) as exc:
            raise InvalidPDF() from exc


def _workbook_filename(bank: str, now: datetime) -> str:
    """Build a safe download name from the parser code and a UTC timestamp."""
    code = _FILENAME_UNSAFE.sub("_", bank.upper()).strip("_") or "BANK"
    timestamp = now.astimezone(UTC).strftime("%Y%m%d-%H%M%S")
    return f"statement-{code}-{timestamp}.xlsx"
