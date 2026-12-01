"""PERMATA_V2 (newer Bank Permata layout) statement parser.

Ported from the earlier ``NEW_PERMATA_1`` layout class. The table is found with
explicit vertical lines because this layout does not draw reliable column
borders. The earlier parser inserted each new transaction at the front of the
list, so the final order is reversed; that behavior is intentionally preserved.
Opening and closing balance rows also remain transactions, with their amount
mapped to ``balance``.
"""

import re
from dataclasses import replace
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Literal

from app.domain.models import ParseResult, Transaction
from app.parsers.dates import parse_date
from app.parsers.document import open_statement, page_count
from app.parsers.money import parse_money

# X positions (in points) that separate transaction date, value date, reference,
# description, amount, and the page marker in the legacy layout.
COLUMN_EDGES: tuple[float, ...] = (24.0, 75.0, 130.0, 245.0, 482.0, 572.0)

_DATE_PATTERN = re.compile(r"^\d{2}\s[A-Za-z]{3}\s\d{4}$")
_REQUIRED_COLUMNS = 5


class PermataV2Parser:
    """Extract transactions from the newer PERMATA statement layout."""

    code: ClassVar[str] = "PERMATA_V2"
    display_name: ClassVar[str] = "Bank Permata (new layout)"
    aliases: ClassVar[tuple[str, ...]] = ("PERMATA_NEW", "NEW_PERMATA_1", "PERMATA NEW")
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
                table = page.dedupe_chars().find_table(table_settings=table_settings)
                if table is None:
                    warnings.append(
                        f"No transaction table was found on page {page_number}; "
                        "the page was skipped."
                    )
                    continue

                for raw_row in table.extract():
                    rows.append((_row_cells(raw_row), page_number))

        transactions = _parse_rows(rows, warnings)
        return ParseResult(
            bank=self.code,
            transactions=tuple(transactions),
            warnings=tuple(warnings),
            metadata={"pages": pages, "parser_version": "1"},
        )


def _parse_rows(
    rows: list[tuple[list[str], int]],
    warnings: list[str],
) -> list[Transaction]:
    transactions: list[Transaction] = []
    current: Transaction | None = None
    opening: Transaction | None = None
    closing: Transaction | None = None
    opening_seen = False
    closing_seen = False

    def flush_current() -> None:
        nonlocal current
        if current is not None:
            transactions.insert(0, _clean_transaction(current))
            current = None

    for row, page_number in rows:
        if _is_page_continuation(row):
            flush_current()
            continue

        if not opening_seen and _is_opening(row):
            opening_seen = True
            opening = _balance_transaction(row, page_number, warnings)
            continue

        if not closing_seen and _is_closing(row):
            closing_seen = True
            closing = _balance_transaction(row, page_number, warnings)
            continue

        if _is_date(row[0]):
            flush_current()
            current = _new_transaction(row, page_number, warnings)
            continue

        if current is not None and row[3]:
            current = replace(
                current,
                description=f"{current.description} {row[3]}",
            )
        if current is not None and row[2] and row[2] != "-":
            current = replace(
                current,
                reference=f"{current.reference or ''} {row[2]}".strip(),
            )

    flush_current()
    if opening is not None:
        transactions.insert(0, _clean_transaction(opening))
    if closing is not None:
        transactions.append(_clean_transaction(closing))

    return transactions


def _new_transaction(
    row: list[str],
    page_number: int,
    warnings: list[str],
) -> Transaction | None:
    amount_text = row[4]
    try:
        if amount_text.startswith("-"):
            debit = _money(amount_text.removeprefix("-").strip())
            credit = None
        else:
            debit = None
            credit = _money(amount_text)
    except ValueError:
        warnings.append(
            f"A row on page {page_number} was skipped because its amount could not be parsed."
        )
        return None

    posting_text = row[0]
    effective_text = row[1]
    posting_date = parse_date(posting_text)
    effective_date = parse_date(effective_text)
    if posting_text and posting_date is None:
        warnings.append(f"A row on page {page_number} has an invalid transaction date.")
    if effective_text and effective_date is None:
        warnings.append(f"A row on page {page_number} has an invalid value date.")

    reference = row[2] if row[2] and row[2] != "-" else None

    return Transaction(
        page=page_number,
        posting_date=posting_date,
        effective_date=effective_date,
        description=_clean_text(row[3]),
        debit=debit,
        credit=credit,
        reference=reference,
    )


def _balance_transaction(
    row: list[str],
    page_number: int,
    warnings: list[str],
) -> Transaction | None:
    try:
        balance = _money(row[4])
    except ValueError:
        warnings.append(
            f"A row on page {page_number} was skipped because its amount could not be parsed."
        )
        return None

    return Transaction(
        page=page_number,
        posting_date=None,
        effective_date=None,
        description=_clean_text(row[3]),
        balance=balance,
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


def _clean_transaction(transaction: Transaction) -> Transaction:
    return replace(
        transaction,
        description=_clean_text(transaction.description),
        reference=_clean_text(transaction.reference) if transaction.reference else None,
    )


def _money(value: str) -> Decimal | None:
    """Parse a PERMATA money cell; the layout uses comma thousands and dot decimals."""
    return parse_money(value, thousands=",", decimal=".")


def _clean_text(value: str) -> str:
    return " ".join(value.split())
