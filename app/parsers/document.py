"""Open a statement PDF safely.

Every bank parser needs the same three guarantees: the document is closed on
every path, a file that is not a readable PDF becomes the domain ``InvalidPDF``
error, and the page count is available for metadata. Keeping that here means a
parser can focus on its layout instead of repeating error handling.

This module deliberately does not read text or tables; parsers do that.
"""

from collections.abc import Iterator
from contextlib import contextmanager
from pathlib import Path

import pdfplumber
from pdfminer.pdfexceptions import PDFException
from pdfplumber.pdf import PDF
from pdfplumber.utils.exceptions import MalformedPDFException, PdfminerException

from app.domain.errors import InvalidPDF

# Opening a file can fail at the filesystem, at the PDF parser, or while the
# page tree is built. ``PdfminerException`` is pdfplumber's wrapper for the last
# two; the pdfminer classes cover encrypted or text-disabled documents.
_OPEN_ERRORS: tuple[type[BaseException], ...] = (
    OSError,
    PDFException,
    MalformedPDFException,
    PdfminerException,
)


@contextmanager
def open_statement(pdf_path: Path) -> Iterator[PDF]:
    """Yield an opened, readable statement document.

    The document is closed when the caller leaves the ``with`` block, including
    when parsing raises. Any failure to open or enumerate the pages is reported
    as ``InvalidPDF`` so callers never see a pdfminer-specific exception.

    Raises:
        InvalidPDF: the path is missing, unreadable, encrypted, or not a PDF.
    """
    try:
        pdf = pdfplumber.open(pdf_path)
    except _OPEN_ERRORS as exc:
        raise InvalidPDF() from exc

    try:
        try:
            # Force the page tree to load now so a corrupt page structure fails
            # here rather than halfway through a parser.
            len(pdf.pages)
        except _OPEN_ERRORS as exc:
            raise InvalidPDF() from exc

        yield pdf
    finally:
        pdf.close()


def page_count(pdf: PDF) -> int:
    """Return the number of pages in an opened statement."""
    return len(pdf.pages)
