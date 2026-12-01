"""MANDIRI V2 (newer Bank Mandiri layout) statement parser.

Ported from the legacy ``MANDIRI_V2`` class. Words are grouped into six columns
with a two-pixel vertical tolerance, the table starts just below the word
``Posting``, and the footer is cut relative to the page height. A transaction is a
row whose first column matches ``dd MMM yyyy,`` (the layout includes the comma).

A debit or credit cell containing ``0.00`` means "not present". ``SALDO AWAL``
remains the first transaction, matching the legacy output.
"""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Literal

from pdfplumber.pdf import PDF

from app.domain.models import ParseResult, Table, TableColumn, Transaction
from app.parsers.dates import parse_date
from app.parsers.document import open_statement, page_count
from app.parsers.money import parse_money, try_parse_money

# Left and right X edges (in points) for the six MANDIRI_V2 columns: posting
# date, remark, reference, debit, credit, balance.
COLUMN_BANDS: tuple[tuple[float, float], ...] = (
    (0.0, 110.0),
    (110.0, 235.0),
    (235.0, 350.0),
    (350.0, 430.0),
    (430.0, 510.0),
    (510.0, 850.0),
)

_COLUMN_COUNT = 6
_DATE_PATTERN = re.compile(r"^\d{2}\s[A-Za-z]{3}\s\d{4},$")
_TABLE_TOP_DEFAULT = 275.0
_FOOTER_MARGIN = 50.0
_ZERO = "0.00"

_LEGACY_COLUMNS: tuple[TableColumn, ...] = (
    TableColumn("No", "integer"),
    TableColumn("Posting Date"),
    TableColumn("Remark"),
    TableColumn("Reference No."),
    TableColumn("Debit", "money"),
    TableColumn("Credit", "money"),
    TableColumn("Balance", "money"),
)


@dataclass(slots=True)
class _Pending:
    page: int
    posting_text: str
    remark: str
    reference: str
    debit: Decimal | None
    credit: Decimal | None
    balance: Decimal | None


class MandiriV2Parser:
    """Extract transactions from the newer Bank Mandiri layout."""

    code: ClassVar[str] = "MANDIRI_V2"
    display_name: ClassVar[str] = "Bank Mandiri (new layout)"
    aliases: ClassVar[tuple[str, ...]] = ("MANDIRI V2",)
    engine: ClassVar[Literal["text", "ocr"]] = "text"

    def parse(self, pdf_path: Path) -> ParseResult:
        """Extract every MANDIRI_V2 transaction in document order."""
        warnings: list[str] = []
        rows: list[tuple[list[str], int]] = []
        pages = 0

        with open_statement(pdf_path) as pdf:
            pages = page_count(pdf)
            opening = _opening_balance(pdf, warnings)

            for page_number, page in enumerate(pdf.pages, start=1):
                words = page.extract_words(use_text_flow=True)
                table_top = _find_table_top(words)
                for row in _group_words(words, table_top, float(page.height)):
                    rows.append((row, page_number))

        transactions, pending_rows = _parse_rows(rows, warnings)
        transactions.insert(0, _opening_transaction(opening))

        table_rows = (("", "SALDO AWAL", "", None, None, opening), *pending_rows)
        numbered_rows = tuple((number, *row) for number, row in enumerate(table_rows, start=1))

        return ParseResult(
            bank=self.code,
            transactions=tuple(transactions),
            warnings=tuple(warnings),
            metadata={"pages": pages, "parser_version": "1"},
            table=Table(columns=_LEGACY_COLUMNS, rows=numbered_rows),
        )


def _opening_balance(pdf: PDF, warnings: list[str]) -> Decimal:
    """Read ``Opening Balance`` from the first page, or fall back to zero."""
    text = pdf.pages[0].extract_text() if pdf.pages else None
    lines = (text or "").splitlines()

    for index, line in enumerate(lines):
        if "Opening Balance" not in line:
            continue
        for offset in range(1, 4):
            if index + offset >= len(lines):
                break
            match = re.match(r"^([\d,]+\.\d{2})", lines[index + offset].strip())
            if match is not None:
                amount = parse_money(match.group(1), thousands=",", decimal=".")
                if amount is not None:
                    return amount

    warnings.append("The opening balance could not be read; computed balances start from zero.")
    return Decimal("0")


def _find_table_top(words: list[dict[str, Any]]) -> float:
    for word in words:
        if str(word["text"]) == "Posting":
            return float(word["top"]) + 15.0
    return _TABLE_TOP_DEFAULT


def _group_words(
    words: list[dict[str, Any]],
    table_top: float,
    page_height: float,
) -> list[list[str]]:
    by_position: dict[int, list[str]] = {}
    footer = page_height - _FOOTER_MARGIN

    for word in words:
        top = float(word["top"])
        if top < table_top or top > footer:
            continue

        x_mid = (float(word["x0"]) + float(word["x1"])) / 2
        column = _column_index(x_mid)
        if column is None:
            continue

        position = round(top / 2) * 2
        if position not in by_position:
            by_position[position] = [""] * _COLUMN_COUNT
        by_position[position][column] += " " + str(word["text"])

    return [[cell.strip() for cell in by_position[position]] for position in sorted(by_position)]


def _column_index(x_mid: float) -> int | None:
    for index, (left, right) in enumerate(COLUMN_BANDS):
        if left <= x_mid <= right:
            return index
    return None


def _parse_rows(
    rows: list[tuple[list[str], int]],
    warnings: list[str],
) -> tuple[list[Transaction], list[tuple[str | Decimal | None, ...]]]:
    transactions: list[Transaction] = []
    table_rows: list[tuple[str | Decimal | None, ...]] = []
    current: _Pending | None = None

    def flush_current() -> None:
        nonlocal current
        if current is None:
            return
        transactions.append(_finish(current, warnings))
        table_rows.append(
            (
                current.posting_text,
                current.remark,
                current.reference,
                current.debit,
                current.credit,
                current.balance,
            )
        )
        current = None

    for row, page_number in rows:
        cells = _row_cells(row)
        if not any(cells):
            continue

        if _is_date(cells[0]):
            flush_current()

            current = _Pending(
                page=page_number,
                posting_text=cells[0],
                remark=cells[1],
                reference=cells[2],
                debit=_money_cell(cells[3]),
                credit=_money_cell(cells[4]),
                balance=_money_cell(cells[5]),
            )
            continue

        if current is None:
            continue

        if cells[0]:
            current.posting_text = f"{current.posting_text} {cells[0]}".strip()
        if cells[1]:
            current.remark = _join(current.remark, cells[1])
        if cells[2]:
            current.reference = _join(current.reference, cells[2])

        if cells[3] and current.debit is None and cells[3] != _ZERO:
            current.debit = _money_cell(cells[3])
        if cells[4] and current.credit is None and cells[4] != _ZERO:
            current.credit = _money_cell(cells[4])
        if cells[5] and current.balance is None:
            current.balance = _money_cell(cells[5])

    flush_current()
    return transactions, table_rows


def _finish(pending: _Pending, warnings: list[str]) -> Transaction:
    posting_date = _parse_posting_date(pending.posting_text, pending.page, warnings)
    return Transaction(
        page=pending.page,
        posting_date=posting_date,
        effective_date=None,
        description=_clean_text(pending.remark),
        debit=pending.debit,
        credit=pending.credit,
        balance=pending.balance,
        reference=_clean_text(pending.reference) or None,
    )


def _parse_posting_date(value: str, page_number: int, warnings: list[str]) -> date | None:
    text = " ".join(value.split()[:3]).rstrip(",")
    parsed = parse_date(text)
    if parsed is None and text:
        warnings.append(f"A row on page {page_number} has an invalid posting date.")
    return parsed


def _money_cell(value: str) -> Decimal | None:
    if not value or value == _ZERO:
        return None
    return try_parse_money(value, thousands=",", decimal=".")


def _opening_transaction(opening: Decimal) -> Transaction:
    return Transaction(
        page=1,
        posting_date=None,
        effective_date=None,
        description="SALDO AWAL",
        balance=opening,
    )


def _row_cells(row: list[str]) -> list[str]:
    cells = [str(value).strip() for value in row]
    if len(cells) < _COLUMN_COUNT:
        cells.extend([""] * (_COLUMN_COUNT - len(cells)))
    return cells


def _is_date(value: str) -> bool:
    return _DATE_PATTERN.fullmatch(value) is not None


def _join(first: str, second: str) -> str:
    return f"{first} {second}".strip() if first else second


def _clean_text(value: str) -> str:
    return " ".join(value.split())
