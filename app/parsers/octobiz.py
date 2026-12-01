"""OCTOBIZ statement parser.

Ported from the legacy ``OCTOBIZ`` class. The layout is read from word
coordinates across eleven horizontal bands. A row starts when column 0 begins
with a date; later rows with description text continue the previous transaction.
Rows are emitted in document order.

The legacy DataFrame kept all eleven columns. The unified ``Transaction`` covers
the common fields, and the legacy table keeps the payment type, every reference,
the cheque number, and the transaction column so nothing is lost.
"""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Literal

from app.domain.models import ParseResult, Table, TableColumn, Transaction
from app.parsers.dates import parse_date
from app.parsers.document import open_statement, page_count
from app.parsers.money import try_parse_money

# Left and right X edges (in points) for the eleven OCTOBIZ columns: posting
# date, payment date, payment type, other reference, bank reference, debit,
# credit, balance, description, cheque number, transaction.
COLUMN_BANDS: tuple[tuple[float, float], ...] = (
    (10.0, 84.0),
    (84.0, 160.0),
    (160.0, 225.0),
    (225.0, 300.0),
    (300.0, 375.0),
    (375.0, 450.0),
    (450.0, 520.0),
    (520.0, 590.0),
    (590.0, 695.0),
    (695.0, 770.0),
    (770.0, 832.0),
)

_COLUMN_COUNT = 11
_DATE_PATTERN = re.compile(r"^\d{1,2}\s+\w+\s+\d{4}")

_LEGACY_COLUMNS: tuple[TableColumn, ...] = (
    TableColumn("Post Date", "date"),
    TableColumn("Payment Date", "date"),
    TableColumn("Payment Type"),
    TableColumn("Other Reference"),
    TableColumn("Bank Reference"),
    TableColumn("Debit Amount", "money"),
    TableColumn("Credit Amount", "money"),
    TableColumn("Balance", "money"),
    TableColumn("Description"),
    TableColumn("Cheque No"),
    TableColumn("Transaction"),
)


@dataclass(slots=True)
class _Pending:
    page: int
    post_date: date | str | None
    payment_date: date | str | None
    payment_type: str
    other_reference: str
    bank_reference: str
    debit: Decimal | None
    credit: Decimal | None
    balance: Decimal | None
    description: str
    cheque_no: str
    transaction: str


class OctobizParser:
    """Extract OCTOBIZ transactions from a text-based statement."""

    code: ClassVar[str] = "OCTOBIZ"
    display_name: ClassVar[str] = "Octobiz"
    aliases: ClassVar[tuple[str, ...]] = ("OCTO",)
    engine: ClassVar[Literal["text", "ocr"]] = "text"

    def parse(self, pdf_path: Path) -> ParseResult:
        """Extract every OCTOBIZ transaction in document order."""
        warnings: list[str] = []
        rows: list[tuple[list[str], int]] = []
        pages = 0

        with open_statement(pdf_path) as pdf:
            pages = page_count(pdf)
            for page_number, page in enumerate(pdf.pages, start=1):
                words = page.extract_words(use_text_flow=True)
                for row in _group_words(words):
                    rows.append((row, page_number))

        transactions, table = _parse_rows(rows, warnings)
        return ParseResult(
            bank=self.code,
            transactions=tuple(transactions),
            warnings=tuple(warnings),
            metadata={"pages": pages, "parser_version": "1"},
            table=table,
        )


def _group_words(words: list[dict[str, Any]]) -> list[list[str]]:
    by_position: dict[int, list[str]] = {}

    for word in words:
        x_mid = (float(word["x0"]) + float(word["x1"])) / 2
        column = _column_index(x_mid)
        if column is None:
            continue

        position = round(float(word["top"]))
        if position not in by_position:
            by_position[position] = [""] * _COLUMN_COUNT
        by_position[position][column] += " " + str(word["text"])

    return [[cell.strip() for cell in row] for row in by_position.values()]


def _column_index(x_mid: float) -> int | None:
    for index, (left, right) in enumerate(COLUMN_BANDS):
        if left <= x_mid <= right:
            return index
    return None


def _parse_rows(
    rows: list[tuple[list[str], int]],
    warnings: list[str],
) -> tuple[list[Transaction], Table]:
    transactions: list[Transaction] = []
    table_rows: list[tuple[str | Decimal | date | None, ...]] = []
    current: _Pending | None = None

    def flush_current() -> None:
        nonlocal current
        if current is None:
            return
        transactions.append(_to_transaction(current, warnings))
        table_rows.append(
            (
                current.post_date,
                current.payment_date,
                current.payment_type,
                current.other_reference,
                current.bank_reference,
                current.debit,
                current.credit,
                current.balance,
                _clean_text(current.description),
                current.cheque_no,
                current.transaction,
            )
        )
        current = None

    for row, page_number in rows:
        cells = _row_cells(row)

        if _is_date(cells[0]):
            flush_current()
            current = _new_pending(cells, page_number)
            continue

        if current is not None and cells[8] and cells[8].lower() != "description":
            current.description = f"{current.description} {cells[8]}"

    flush_current()
    return transactions, Table(columns=_LEGACY_COLUMNS, rows=tuple(table_rows))


def _new_pending(row: list[str], page_number: int) -> _Pending:
    return _Pending(
        page=page_number,
        post_date=_table_date(row[0]),
        payment_date=_table_date(row[1]),
        payment_type=row[2],
        other_reference=row[3],
        bank_reference=row[4],
        debit=try_parse_money(row[5], thousands=",", decimal="."),
        credit=try_parse_money(row[6], thousands=",", decimal="."),
        balance=try_parse_money(row[7], thousands=",", decimal="."),
        description=row[8],
        cheque_no=row[9],
        transaction=row[10],
    )


def _to_transaction(pending: _Pending, warnings: list[str]) -> Transaction:
    posting_text = _date_text(str(pending.post_date or ""))
    effective_text = _date_text(str(pending.payment_date or ""))
    posting_date = parse_date(posting_text)
    effective_date = parse_date(effective_text)

    if posting_text and posting_date is None:
        warnings.append(f"A row on page {pending.page} has an invalid posting date.")
    if effective_text and effective_date is None:
        warnings.append(f"A row on page {pending.page} has an invalid payment date.")

    return Transaction(
        page=pending.page,
        posting_date=posting_date,
        effective_date=effective_date,
        description=_clean_text(pending.description),
        debit=pending.debit,
        credit=pending.credit,
        balance=pending.balance,
        reference=(pending.other_reference or pending.bank_reference or pending.cheque_no or None),
    )


def _table_date(value: str) -> date | str | None:
    text = _date_text(value)
    if not text:
        return None
    parsed = parse_date(text)
    return parsed if parsed is not None else text


def _date_text(value: str) -> str:
    return " ".join(value.split()[:3])


def _row_cells(row: list[str]) -> list[str]:
    cells = [str(value).strip() for value in row]
    if len(cells) < _COLUMN_COUNT:
        cells.extend([""] * (_COLUMN_COUNT - len(cells)))
    return cells


def _is_date(value: str) -> bool:
    return _DATE_PATTERN.match(value) is not None


def _clean_text(value: str) -> str:
    return " ".join(value.split())
