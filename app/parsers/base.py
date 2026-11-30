"""The contract every bank parser implements.

A parser is stateless: it receives a path to a temporary PDF and returns a typed
``ParseResult``. It owns its layout knowledge, never imports Flask or the Excel
exporter, and never writes a file.
"""

from pathlib import Path
from typing import ClassVar, Literal, Protocol

from app.domain.models import ParseResult


class Parser(Protocol):
    """Metadata and entry point shared by all bank parsers."""

    code: ClassVar[str]
    display_name: ClassVar[str]
    aliases: ClassVar[tuple[str, ...]]
    engine: ClassVar[Literal["text", "ocr"]]

    def parse(self, pdf_path: Path) -> ParseResult:
        """Extract transactions from the PDF at ``pdf_path``."""
        ...
