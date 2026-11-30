"""CIMB V2 (newer CIMB Niaga layout) statement parser.

Ported from the legacy ``CIMB_V2`` class. The header and footer areas are skipped
by vertical position, the remaining words are grouped into seven columns, and the
table starts at ``SALDO AWAL``. Dates are ``dd/mm`` without a year, so the year
comes from the statement period via ``period.py``.

The legacy code keeps ``SALDO AWAL`` as the first transaction and emits rows in
document order; both behaviors are preserved.
"""

import re
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Literal

from app.domain.models import ParseResult, Transaction
from app.parsers.document import open_statement, page_count
from app.parsers.money import parse_money
from app.parsers.period import parse_day_month, period_bounds

# Left and right X edges (in points) for the seven CIMB_V2 columns: posting date,
# effective date, description, cheque number, debit, credit, balance.
COLUMN_BANDS: tuple[tuple[float, float], ...] = (
    (0.0, 60.0),
    (60.0, 140.0),
    (140.0, 305.0),
    (305.0, 375.0),
    (375.0, 450.0),
    (450.0, 520.0),
    (520.0, 600.0),
)

_COLUMN_COUNT = 7
_DATE_PATTERN = re.compile(r"^\d{2}/\d{2}$")

# The header sits above 315 points and the footer below 750 points in this
# layout; words outside that band are not transaction rows.
TABLE_TOP_MIN = 315.0
TABLE_TOP_MAX = 750.0

_SKIP_TEXT = {
    "uraian transaksi",
    "description",
    "cheque no.",
    "no. cek/bg",
    "debit",
    "credit",
    "balance",
    "debet",
    "kredit",
    "saldo",
}


class CimbV2Parser:
    """Extract transactions from the newer CIMB Niaga layout."""

    code: ClassVar[str] = "CIMB_V2"
    display_name: ClassVar[str] = "Bank CIMB Niaga (new layout)"
    aliases: ClassVar[tuple[str, ...]] = ("CIMB V2",)
    engine: ClassVar[Literal["text", "ocr"]] = "text"

    def parse(self, pdf_path: Path) -> ParseResult:
        """Extract every CIMB_V2 transaction in document order."""
        warnings: list[str] = []
        rows: list[tuple[list[str], int]] = []
        pages = 0

        with open_statement(pdf_path) as pdf:
            pages = page_count(pdf)
            first_text = pdf.pages[0].extract_text() if pages else None
            period = period_bounds(first_text or "")
            if period is None:
                warnings.append(
                    "The statement period could not be read; transaction dates are "
                    "missing their year."
                )

            for page_number, page in enumerate(pdf.pages, start=1):
                words = page.extract_words(use_text_flow=True)
                for row in _group_words(words):
                    rows.append((row, page_number))

        transactions, opening_text = _parse_rows(rows, period, warnings)
        if opening_text:
            transactions.insert(0, _opening_transaction(opening_text, warnings))

        return ParseResult(
            bank=self.code,
            transactions=tuple(transactions),
            warnings=tuple(warnings),
            metadata={"pages": pages, "parser_version": "1"},
        )


def _group_words(words: list[dict[str, Any]]) -> list[list[str]]:
    by_position: dict[int, list[str]] = {}

    for word in words:
        top = float(word["top"])
        if top < TABLE_TOP_MIN or top > TABLE_TOP_MAX:
            continue

        x_mid = (float(word["x0"]) + float(word["x1"])) / 2
        column = _column_index(x_mid)
        if column is None:
            continue

        position = round(top)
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
    period: tuple[date, date] | None,
    warnings: list[str],
) -> tuple[list[Transaction], str | None]:
    transactions: list[Transaction] = []
    current: Transaction | None = None
    opening_text: str | None = None
    table_started = False
    pre_description: list[str] = []

    for row, page_number in rows:
        cells = _row_cells(row)
        posting_text, description = cells[0], cells[2]

        if posting_text.upper() == "TOTAL" or description.upper() == "SALDO AKHIR":
            break

        if posting_text == "" and description.upper() == "SALDO AWAL":
            opening_text = cells[6]
            table_started = True
            continue

        if not table_started:
            continue

        if _is_date(posting_text):
            if current is not None:
                transactions.append(_clean_transaction(current))

            full_description = (
                (" ".join(pre_description) + " " + description).strip()
                if pre_description
                else description
            )
            pre_description = []
            current = _new_transaction(
                cells,
                page_number,
                period,
                full_description,
                warnings,
            )
            continue

        if posting_text == "" and description and description.lower() not in _SKIP_TEXT:
            if current is not None:
                current = replace(
                    current,
                    description=f"{current.description} {description}",
                )
            else:
                pre_description.append(description)

    if current is not None:
        transactions.append(_clean_transaction(current))

    return transactions, opening_text


def _new_transaction(
    row: list[str],
    page_number: int,
    period: tuple[date, date] | None,
    description: str,
    warnings: list[str],
) -> Transaction | None:
    posting_text, effective_text = row[0], row[1]
    posting_date = parse_day_month(posting_text, period)
    effective_date = parse_day_month(effective_text, period)

    if period is not None and posting_text and posting_date is None:
        warnings.append(f"A row on page {page_number} has an invalid posting date.")
    if period is not None and effective_text and effective_date is None:
        warnings.append(f"A row on page {page_number} has an invalid effective date.")

    try:
        debit = _money(row[4])
        credit = _money(row[5])
        balance = _money(row[6])
    except ValueError:
        warnings.append(
            f"A row on page {page_number} was skipped because its amount could not be parsed."
        )
        return None

    return Transaction(
        page=page_number,
        posting_date=posting_date,
        effective_date=effective_date,
        description=_clean_text(description),
        debit=debit,
        credit=credit,
        balance=balance,
        reference=row[3] or None,
    )


def _opening_transaction(opening_text: str, warnings: list[str]) -> Transaction:
    try:
        balance = _money(opening_text)
    except ValueError:
        warnings.append("The opening balance could not be parsed.")
        balance = None

    return Transaction(
        page=1,
        posting_date=None,
        effective_date=None,
        description="SALDO AWAL",
        balance=balance,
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
    """Parse a CIMB_V2 money cell; the layout uses comma thousands and dot decimals."""
    return parse_money(value, thousands=",", decimal=".")


def _clean_text(value: str) -> str:
    return " ".join(value.split())
