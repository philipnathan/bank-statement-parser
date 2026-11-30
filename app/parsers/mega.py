"""MEGA (Bank Mega) statement parser.

Ported from the legacy ``MEGA`` class. This layout is read from word coordinates
rather than a table: each word is assigned to one of eight horizontal bands and
grouped into a row by its rounded vertical position. The legacy code inserts each
new transaction at the front of the list, so the final order is reversed; that
behavior is intentionally preserved.

Column 1 is the posting date. Column 0 holds a separate transaction date; its
date portion becomes ``effective_date`` when it parses.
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

        transactions = _parse_rows(rows, warnings)
        return ParseResult(
            bank=self.code,
            transactions=tuple(transactions),
            warnings=tuple(warnings),
            metadata={"pages": pages, "parser_version": "1"},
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
) -> list[Transaction]:
    transactions: list[Transaction] = []
    current: Transaction | None = None

    def flush_current() -> None:
        nonlocal current
        if current is not None:
            transactions.insert(0, _clean_transaction(current))
            current = None

    for row, page_number in rows:
        cells = _row_cells(row)

        if _is_date(cells[1]):
            flush_current()
            current = _new_transaction(cells, page_number, warnings)
            continue

        if current is not None and cells[4] and cells[4].lower() != "description":
            current = replace(
                current,
                description=f"{current.description} {cells[4]}",
            )

    flush_current()
    return transactions


def _new_transaction(
    row: list[str],
    page_number: int,
    warnings: list[str],
) -> Transaction | None:
    posting_date = parse_date(row[1])
    if posting_date is None:
        warnings.append(f"A row on page {page_number} has an invalid posting date.")

    effective_text = " ".join(row[0].split()[:3])
    effective_date = parse_date(effective_text)
    if _is_date(effective_text) and effective_date is None:
        warnings.append(f"A row on page {page_number} has an invalid transaction date.")

    try:
        debit = _money(row[5])
        credit = _money(row[6])
        balance = _money(row[7])
    except ValueError:
        warnings.append(
            f"A row on page {page_number} was skipped because its amount could not be parsed."
        )
        return None

    return Transaction(
        page=page_number,
        posting_date=posting_date,
        effective_date=effective_date,
        description=_clean_text(row[4]),
        debit=debit,
        credit=credit,
        balance=balance,
        branch=row[2] or None,
        reference=row[3] or None,
    )


def _row_cells(row: list[str]) -> list[str]:
    cells = [str(value).strip() for value in row]
    if len(cells) < _COLUMN_COUNT:
        cells.extend([""] * (_COLUMN_COUNT - len(cells)))
    return cells


def _is_date(value: str) -> bool:
    return _DATE_PATTERN.fullmatch(value) is not None


def _clean_transaction(transaction: Transaction) -> Transaction:
    return replace(transaction, description=_clean_text(transaction.description))


def _money(value: str) -> Decimal | None:
    """Parse a MEGA money cell; the layout uses comma thousands and dot decimals."""
    return parse_money(value, thousands=",", decimal=".")


def _clean_text(value: str) -> str:
    return " ".join(value.split())
