"""OCTOBIZ statement parser.

Ported from the legacy ``OCTOBIZ`` class. The layout is read from word
coordinates across eleven horizontal bands. A row starts when column 0 begins
with a date; later rows with description text continue the previous transaction.
Rows are emitted in document order.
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

        transactions = _parse_rows(rows, warnings)
        return ParseResult(
            bank=self.code,
            transactions=tuple(transactions),
            warnings=tuple(warnings),
            metadata={"pages": pages, "parser_version": "1"},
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
) -> list[Transaction]:
    transactions: list[Transaction] = []
    current: Transaction | None = None

    for row, page_number in rows:
        cells = _row_cells(row)

        if _is_date(cells[0]):
            if current is not None:
                transactions.append(_clean_transaction(current))

            current = _new_transaction(cells, page_number, warnings)
            continue

        if current is not None and cells[8] and cells[8].lower() != "description":
            current = replace(
                current,
                description=f"{current.description} {cells[8]}",
            )

    if current is not None:
        transactions.append(_clean_transaction(current))

    return transactions


def _new_transaction(
    row: list[str],
    page_number: int,
    warnings: list[str],
) -> Transaction | None:
    posting_text = _date_text(row[0])
    effective_text = _date_text(row[1])
    posting_date = parse_date(posting_text)
    effective_date = parse_date(effective_text)

    if posting_text and posting_date is None:
        warnings.append(f"A row on page {page_number} has an invalid posting date.")
    if effective_text and effective_date is None:
        warnings.append(f"A row on page {page_number} has an invalid payment date.")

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
        description=_clean_text(row[8]),
        debit=debit,
        credit=credit,
        balance=balance,
        reference=row[3] or row[4] or row[9] or None,
    )


def _date_text(value: str) -> str:
    return " ".join(value.split()[:3])


def _row_cells(row: list[str]) -> list[str]:
    cells = [str(value).strip() for value in row]
    if len(cells) < _COLUMN_COUNT:
        cells.extend([""] * (_COLUMN_COUNT - len(cells)))
    return cells


def _is_date(value: str) -> bool:
    return _DATE_PATTERN.match(value) is not None


def _clean_transaction(transaction: Transaction) -> Transaction:
    return replace(transaction, description=_clean_text(transaction.description))


def _money(value: str) -> Decimal | None:
    """Parse an OCTOBIZ money cell; the layout uses comma thousands and dot decimals."""
    return parse_money(value, thousands=",", decimal=".")


def _clean_text(value: str) -> str:
    return " ".join(value.split())
