"""MEGA (Bank Mega) statement parser.

Ported from the legacy ``MEGA`` class. This layout is read from word coordinates
rather than a table: each word is assigned to one of eight horizontal bands and
grouped into a row by its rounded vertical position. The legacy code inserts each
new transaction at the front of the list, so the final order is reversed; that
behavior is intentionally preserved.

Column 1 is the posting date. Column 0 holds a separate transaction date; its
date portion becomes ``effective_date`` when it parses. The legacy table keeps
both date strings and all eight columns.
"""

import re
from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Literal

from app.domain.models import ParseResult, Table, TableColumn, Transaction
from app.parsers.dates import parse_date
from app.parsers.document import open_statement, page_count
from app.parsers.money import try_parse_money

# Left and right X edges (in points) for the eight MEGA columns: transaction
# date, posting date, branch, reference, description, debit, credit, balance.
COLUMN_BANDS: tuple[tuple[float, float], ...] = (
    (50.0, 145.0),
    (145.0, 240.0),
    (240.0, 335.0),
    (335.0, 430.0),
    (430.0, 525.0),
    (525.0, 620.0),
    (620.0, 715.0),
    (715.0, 815.0),
)

_DATE_PATTERN = re.compile(r"^\d{2}\s[A-Za-z]{3}\s\d{4}$")
_COLUMN_COUNT = 8

_LEGACY_COLUMNS: tuple[TableColumn, ...] = (
    TableColumn("transaction_date"),
    TableColumn("posting_date"),
    TableColumn("branch"),
    TableColumn("reference_no"),
    TableColumn("description"),
    TableColumn("debit", "money"),
    TableColumn("credit", "money"),
    TableColumn("balance", "money"),
)


@dataclass(slots=True)
class _Pending:
    page: int
    transaction_date: str
    posting_date: str
    branch: str
    reference_no: str
    description: str
    debit: Decimal | None
    credit: Decimal | None
    balance: Decimal | None


class MegaParser:
    """Extract MEGA transactions from a text-based statement."""

    code: ClassVar[str] = "MEGA"
    display_name: ClassVar[str] = "Bank Mega"
    aliases: ClassVar[tuple[str, ...]] = ()
    engine: ClassVar[Literal["text", "ocr"]] = "text"

    def parse(self, pdf_path: Path) -> ParseResult:
        """Extract every MEGA transaction, preserving the legacy reversed order."""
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
    """Group words by rounded vertical position into the eight columns."""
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
    table_rows: list[tuple[str | Decimal | None, ...]] = []
    current: _Pending | None = None

    def flush_current() -> None:
        nonlocal current
        if current is None:
            return
        transactions.insert(0, _to_transaction(current, warnings))
        table_rows.insert(
            0,
            (
                current.transaction_date,
                current.posting_date,
                current.branch,
                current.reference_no,
                _clean_text(current.description),
                current.debit,
                current.credit,
                current.balance,
            ),
        )
        current = None

    for row, page_number in rows:
        cells = _row_cells(row)

        if _is_date(cells[1]):
            flush_current()
            current = _new_pending(cells, page_number)
            continue

        if current is not None and cells[4] and cells[4].lower() != "description":
            current.description = f"{current.description} {cells[4]}"

    flush_current()
    return transactions, Table(columns=_LEGACY_COLUMNS, rows=tuple(table_rows))


def _new_pending(row: list[str], page_number: int) -> _Pending:
    return _Pending(
        page=page_number,
        transaction_date=" ".join(row[0].split()[:3]),
        posting_date=row[1],
        branch=row[2],
        reference_no=row[3],
        description=row[4],
        debit=try_parse_money(row[5], thousands=",", decimal="."),
        credit=try_parse_money(row[6], thousands=",", decimal="."),
        balance=try_parse_money(row[7], thousands=",", decimal="."),
    )


def _to_transaction(pending: _Pending, warnings: list[str]) -> Transaction:
    posting_date = parse_date(pending.posting_date)
    if posting_date is None:
        warnings.append(f"A row on page {pending.page} has an invalid posting date.")

    effective_date = parse_date(pending.transaction_date)
    if _is_date(pending.transaction_date) and effective_date is None:
        warnings.append(f"A row on page {pending.page} has an invalid transaction date.")

    return Transaction(
        page=pending.page,
        posting_date=posting_date,
        effective_date=effective_date,
        description=_clean_text(pending.description),
        debit=pending.debit,
        credit=pending.credit,
        balance=pending.balance,
        branch=pending.branch or None,
        reference=pending.reference_no or None,
    )


def _row_cells(row: list[str]) -> list[str]:
    cells = [str(value).strip() for value in row]
    if len(cells) < _COLUMN_COUNT:
        cells.extend([""] * (_COLUMN_COUNT - len(cells)))
    return cells


def _is_date(value: str) -> bool:
    return _DATE_PATTERN.fullmatch(value) is not None


def _clean_text(value: str) -> str:
    return " ".join(value.split())
