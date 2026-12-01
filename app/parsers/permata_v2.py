"""PERMATA_V2 (newer Bank Permata layout) statement parser.

Ported from the earlier ``NEW_PERMATA_1`` layout class. The table is found with
explicit vertical lines because this layout does not draw reliable column
borders. The earlier parser inserted each new transaction at the front of the
list, so the final order is reversed; that behavior is intentionally preserved.
Opening and closing balance rows also remain transactions, with their amount
mapped to ``balance``.

The legacy table keeps ``transaction date``, ``value date``, ``reference no.``,
``description``, ``transaction type``, and ``amount``.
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

# X positions (in points) that separate transaction date, value date, reference,
# description, amount, and the page marker in the legacy layout.
COLUMN_EDGES: tuple[float, ...] = (24.0, 75.0, 130.0, 245.0, 482.0, 572.0)

_DATE_PATTERN = re.compile(r"^\d{2}\s[A-Za-z]{3}\s\d{4}$")
_REQUIRED_COLUMNS = 5

_LEGACY_COLUMNS: tuple[TableColumn, ...] = (
    TableColumn("transaction date"),
    TableColumn("value date"),
    TableColumn("reference no."),
    TableColumn("description"),
    TableColumn("transaction type"),
    TableColumn("amount", "money"),
)


@dataclass(slots=True)
class _Pending:
    page: int
    transaction_date: str
    value_date: str
    reference: str
    description: str
    transaction_type: str
    amount: Decimal | None


class PermataV2Parser:
    """Extract transactions from the newer PERMATA statement layout."""

    code: ClassVar[str] = "PERMATA_V2"
    display_name: ClassVar[str] = "Bank Permata (new layout)"
    aliases: ClassVar[tuple[str, ...]] = ("PERMATA V2",)
    engine: ClassVar[Literal["text", "ocr"]] = "text"

    def parse(self, pdf_path: Path) -> ParseResult:
        """Extract every transaction, preserving the legacy reversed order."""
        warnings: list[str] = []
        rows: list[tuple[list[str], int]] = []
        pages = 0

        table_settings: dict[str, Any] = {
            "vertical_strategy": "explicit",
            "explicit_vertical_lines": list(COLUMN_EDGES),
            "horizontal_strategy": "text",
            "snap_tolerance": 3,
        }

        with open_statement(pdf_path) as pdf:
            pages = page_count(pdf)
            for page_number, page in enumerate(pdf.pages, start=1):
                found_table = page.dedupe_chars().find_table(table_settings=table_settings)
                if found_table is None:
                    warnings.append(
                        f"No transaction table was found on page {page_number}; "
                        "the page was skipped."
                    )
                    continue

                for raw_row in found_table.extract():
                    rows.append((_row_cells(raw_row), page_number))

        transactions, legacy_table = _parse_rows(rows, warnings)
        return ParseResult(
            bank=self.code,
            transactions=tuple(transactions),
            warnings=tuple(warnings),
            metadata={"pages": pages, "parser_version": "1"},
            table=legacy_table,
        )


def _parse_rows(
    rows: list[tuple[list[str], int]],
    warnings: list[str],
) -> tuple[list[Transaction], Table]:
    transactions: list[Transaction] = []
    table_rows: list[tuple[str | Decimal | None, ...]] = []
    current: _Pending | None = None
    opening: _Pending | None = None
    closing: _Pending | None = None
    opening_seen = False
    closing_seen = False

    def flush_current() -> None:
        nonlocal current
        if current is None:
            return
        transactions.insert(0, _to_transaction(current))
        table_rows.insert(0, _table_row(current))
        current = None

    for row, page_number in rows:
        if _is_page_continuation(row):
            flush_current()
            continue

        if not opening_seen and _is_opening(row):
            opening_seen = True
            opening = _balance_pending(row, page_number)
            continue

        if not closing_seen and _is_closing(row):
            closing_seen = True
            closing = _balance_pending(row, page_number)
            continue

        if _is_date(row[0]):
            flush_current()
            current = _new_pending(row, page_number, warnings)
            continue

        if current is not None and row[3]:
            current.description = f"{current.description} {row[3]}"
        if current is not None and row[2] and row[2] != "-":
            current.reference = f"{current.reference} {row[2]}".strip()

    flush_current()
    if opening is not None:
        transactions.insert(0, _to_balance_transaction(opening))
        table_rows.insert(0, _table_row(opening))
    if closing is not None:
        transactions.append(_to_balance_transaction(closing))
        table_rows.append(_table_row(closing))

    return transactions, Table(columns=_LEGACY_COLUMNS, rows=tuple(table_rows))


def _new_pending(
    row: list[str],
    page_number: int,
    warnings: list[str],
) -> _Pending:
    amount_text = row[4]
    if amount_text.startswith("-"):
        transaction_type = "DB"
        # The legacy parser removes only "- " (dash plus space). Preserve that
        # exact rule so a dash without a space keeps its sign in the table.
        amount_text = amount_text.replace("- ", "")
    else:
        transaction_type = "CR"

    if row[0] and parse_date(row[0]) is None:
        warnings.append(f"A row on page {page_number} has an invalid transaction date.")
    if row[1] and parse_date(row[1]) is None:
        warnings.append(f"A row on page {page_number} has an invalid value date.")

    return _Pending(
        page=page_number,
        transaction_date=row[0],
        value_date=row[1],
        reference=row[2] if row[2] and row[2] != "-" else "",
        description=row[3],
        transaction_type=transaction_type,
        amount=try_parse_money(amount_text, thousands=",", decimal="."),
    )


def _balance_pending(row: list[str], page_number: int) -> _Pending:
    return _Pending(
        page=page_number,
        transaction_date="",
        value_date="",
        reference="",
        description=row[3],
        transaction_type="",
        amount=try_parse_money(row[4], thousands=",", decimal="."),
    )


def _to_transaction(pending: _Pending) -> Transaction:
    debit: Decimal | None = None
    credit: Decimal | None = None
    if pending.transaction_type == "DB":
        debit = pending.amount
    else:
        credit = pending.amount

    return Transaction(
        page=pending.page,
        posting_date=parse_date(pending.transaction_date),
        effective_date=parse_date(pending.value_date),
        description=_clean_text(pending.description),
        debit=debit,
        credit=credit,
        reference=_clean_text(pending.reference) or None,
    )


def _to_balance_transaction(pending: _Pending) -> Transaction:
    return Transaction(
        page=pending.page,
        posting_date=None,
        effective_date=None,
        description=_clean_text(pending.description),
        balance=pending.amount,
    )


def _table_row(pending: _Pending) -> tuple[str | Decimal | None, ...]:
    return (
        pending.transaction_date,
        pending.value_date,
        pending.reference,
        _clean_text(pending.description),
        pending.transaction_type,
        pending.amount,
    )


def _row_cells(raw_row: list[str | None]) -> list[str]:
    cells = ["" if value is None else str(value).strip() for value in raw_row]
    if len(cells) < _REQUIRED_COLUMNS:
        cells.extend([""] * (_REQUIRED_COLUMNS - len(cells)))
    return cells


def _is_page_continuation(row: list[str]) -> bool:
    return row[4].startswith("Page")


def _is_opening(row: list[str]) -> bool:
    return row[3].strip().lower() == "opening balance"


def _is_closing(row: list[str]) -> bool:
    return row[3].strip().lower() == "closing balance"


def _is_date(value: str) -> bool:
    return _DATE_PATTERN.fullmatch(value) is not None


def _clean_text(value: str) -> str:
    return " ".join(value.split())
