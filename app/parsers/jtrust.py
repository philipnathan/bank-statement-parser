"""JTRUST (J Trust Bank) scanned statement parser.

Ported from the legacy ``JTRUST`` class. The legacy tool rendered pages with
PyMuPDF and read word boxes with Tesseract. This port renders with pypdfium2 and
uses the OCR adapter in ``app.parsers.ocr``; the column boundaries, confidence
filter, row grouping, and reference stitching are unchanged.

JTRUST is an OCR layout: a date row starts a transaction, a time row attaches the
time and appends the remaining columns, and a reference-only row can be carried
to the next transaction. Transactions are emitted in document order. The model
stores only the date, so the OCR time is dropped.
"""

import re
from dataclasses import dataclass
from datetime import datetime
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Literal

from app.domain.models import ParseResult, Table, TableColumn, Transaction
from app.parsers.dates import parse_date
from app.parsers.money import parse_money
from app.parsers.ocr import OcrConfig, load_ocr_config, ocr_pages

# X positions (in points at the render scale) from the legacy parser. They split
# date/time, reference, description, debit, credit, and balance.
COLUMN_BOUNDARIES: tuple[int, ...] = (30, 180, 350, 630, 780, 950, 1100)
_COLUMN_COUNT = len(COLUMN_BOUNDARIES) - 1

# OCR words whose vertical positions round to the same 20-point bucket belong to
# the same visual row.
Y_TOLERANCE = 20

_DATE_PATTERN = re.compile(r"^\d{2}/\d{2}/\d{4}$")
_TIME_PATTERN = re.compile(r"^\d{2}:\d{2}$")
_CURRENCY_PATTERN = re.compile(r"(?i)\brp\.?\s*")

_LEGACY_COLUMNS: tuple[TableColumn, ...] = (
    TableColumn("Date", "datetime"),
    TableColumn("Reference Number"),
    TableColumn("Description"),
    TableColumn("Debit", "money"),
    TableColumn("Credit", "money"),
    TableColumn("Balance", "money"),
)


@dataclass(slots=True)
class _Pending:
    page: int
    date_text: str
    time_text: str
    reference: str
    description: str
    debit: str
    credit: str
    balance: str


class JTrustParser:
    """Extract JTRUST transactions from a scanned statement."""

    code: ClassVar[str] = "JTRUST"
    display_name: ClassVar[str] = "J Trust Bank"
    aliases: ClassVar[tuple[str, ...]] = ()
    engine: ClassVar[Literal["text", "ocr"]] = "ocr"

    def __init__(self, config: OcrConfig | None = None) -> None:
        self._config = config or load_ocr_config()

    def parse(self, pdf_path: Path) -> ParseResult:
        """Render and OCR the statement, then extract transactions."""
        warnings: list[str] = []
        rows: list[tuple[list[str], int]] = []
        pages = 0

        for page_number, ocr_data in ocr_pages(pdf_path, self._config):
            pages = page_number
            rows.extend(_rows_from_ocr(ocr_data, page_number))

        transactions, table = _parse_rows(rows, warnings)
        return ParseResult(
            bank=self.code,
            transactions=tuple(transactions),
            warnings=tuple(warnings),
            metadata={"pages": pages, "parser_version": "1"},
            table=table,
        )


def _rows_from_ocr(
    ocr_data: dict[str, list[Any]],
    page_number: int,
) -> list[tuple[list[str], int]]:
    """Group OCR words into six-column rows sorted by vertical position."""
    texts = ocr_data.get("text", [])
    confidences = ocr_data.get("conf", [])
    lefts = ocr_data.get("left", [])
    tops = ocr_data.get("top", [])
    count = min(len(texts), len(confidences), len(lefts), len(tops))

    by_position: dict[int, list[str]] = {}

    for index in range(count):
        text = "" if texts[index] is None else str(texts[index]).strip()
        if not text or _confidence(confidences[index]) <= 0:
            continue

        left = int(lefts[index])
        top = int(tops[index])
        column = _column_index(left)
        position = round(top / Y_TOLERANCE) * Y_TOLERANCE

        if position not in by_position:
            by_position[position] = [""] * _COLUMN_COUNT
        if by_position[position][column]:
            by_position[position][column] += " " + text
        else:
            by_position[position][column] = text

    return [
        ([cell.strip() for cell in by_position[position]], page_number)
        for position in sorted(by_position)
    ]


def _parse_rows(
    rows: list[tuple[list[str], int]],
    warnings: list[str],
) -> tuple[list[Transaction], Table]:
    transactions: list[Transaction] = []
    table_rows: list[tuple[datetime | str | Decimal | None, ...]] = []
    current: _Pending | None = None
    orphan_reference: str | None = None

    def flush_current() -> None:
        nonlocal current
        if current is None:
            return
        transactions.append(_finish(current, warnings))
        table_rows.append(_table_row(current))
        current = None

    for row, page_number in rows:
        cells = _row_cells(row)
        date_text, reference = cells[0], cells[1]

        if _is_date(date_text):
            flush_current()

            new_reference = reference or orphan_reference or ""
            if not reference and orphan_reference:
                orphan_reference = None

            current = _Pending(
                page=page_number,
                date_text=date_text,
                time_text="",
                reference=new_reference,
                description=cells[2],
                debit=cells[3],
                credit=cells[4],
                balance=cells[5],
            )
            continue

        if _is_time(date_text) and current is not None:
            current.time_text = date_text
            current.description = _join(current.description, cells[2])
            current.debit = _join(current.debit, cells[3])
            current.credit = _join(current.credit, cells[4])
            current.balance = _join(current.balance, cells[5])
            continue

        if current is not None and not date_text and reference and not any(cells[2:6]):
            orphan_reference = reference
            continue

        if current is not None and not date_text:
            current.reference = _join(current.reference, reference)
            current.description = _join(current.description, cells[2])
            current.debit = _join(current.debit, cells[3])
            current.credit = _join(current.credit, cells[4])
            current.balance = _join(current.balance, cells[5])

    flush_current()
    return transactions, Table(columns=_LEGACY_COLUMNS, rows=tuple(table_rows))


def _table_row(pending: _Pending) -> tuple[datetime | str | Decimal | None, ...]:
    return (
        _table_datetime(pending),
        _clean_text(pending.reference),
        _clean_text(pending.description),
        _table_money(pending.debit),
        _table_money(pending.credit),
        _table_money(pending.balance),
    )


def _table_datetime(pending: _Pending) -> datetime | None:
    try:
        if pending.time_text:
            return datetime.strptime(
                f"{pending.date_text} {pending.time_text}",
                "%d/%m/%Y %H:%M",
            )
        return datetime.strptime(pending.date_text, "%d/%m/%Y")
    except ValueError:
        return None


def _table_money(value: str) -> Decimal | str | None:
    text = _clean_amount(value)
    if not text:
        return Decimal("0")
    try:
        return parse_money(text, thousands=".", decimal=",")
    except ValueError:
        return text


def _finish(pending: _Pending, warnings: list[str]) -> Transaction:
    posting_date = parse_date(pending.date_text)
    if posting_date is None:
        warnings.append(f"A row on page {pending.page} has an invalid transaction date.")

    return Transaction(
        page=pending.page,
        posting_date=posting_date,
        effective_date=None,
        description=_clean_text(pending.description),
        debit=_money(pending.debit, pending.page, warnings),
        credit=_money(pending.credit, pending.page, warnings),
        balance=_money(pending.balance, pending.page, warnings),
        reference=_clean_text(pending.reference) or None,
    )


def _money(value: str, page_number: int, warnings: list[str]) -> Decimal | None:
    text = _clean_amount(value)
    if not text:
        return None
    try:
        return parse_money(text, thousands=".", decimal=",")
    except ValueError:
        warnings.append(f"A row on page {page_number} has an amount that could not be parsed.")
        return None


def _clean_amount(value: str) -> str:
    text = _CURRENCY_PATTERN.sub("", value).replace(" ", "").strip()
    return text.removeprefix("-").strip()


def _column_index(x: int) -> int:
    for index in range(len(COLUMN_BOUNDARIES) - 1):
        if COLUMN_BOUNDARIES[index] <= x < COLUMN_BOUNDARIES[index + 1]:
            return index
    return len(COLUMN_BOUNDARIES) - 2


def _row_cells(row: list[str]) -> list[str]:
    cells = [str(value).strip() for value in row]
    if len(cells) < _COLUMN_COUNT:
        cells.extend([""] * (_COLUMN_COUNT - len(cells)))
    return cells


def _is_date(value: str) -> bool:
    return _DATE_PATTERN.fullmatch(value) is not None


def _is_time(value: str) -> bool:
    return _TIME_PATTERN.fullmatch(value) is not None


def _confidence(value: Any) -> float:
    try:
        return float(value)
    except TypeError, ValueError:
        return -1.0


def _join(first: str, second: str) -> str:
    return f"{first} {second}".strip() if first else second


def _clean_text(value: str) -> str:
    return " ".join(value.split())
