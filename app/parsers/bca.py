"""BCA (Bank Central Asia) statement parser.

Ported from the legacy ``BCA`` class. BCA rows do not draw reliable column
borders, so the table is found with explicit vertical lines. The lines separate
the date, description, branch, mutation, and balance columns.

The legacy parser records dates as ``dd/mm`` and never carries a year. This port
reads the statement period from the first page and applies its year so the typed
model can store a real ``date``. When the period cannot be read, the date stays
``None`` and the result carries one warning.
"""

import re
from dataclasses import replace
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Literal

from app.domain.models import ParseResult, Transaction
from app.parsers.dates import parse_date
from app.parsers.document import open_statement, page_count
from app.parsers.money import parse_money

# X positions (in points) that separate the BCA table columns. They come from the
# legacy parser: date | description | branch | mutation | balance.
COLUMN_EDGES: tuple[float, ...] = (25.0, 88.0, 300.0, 335.0, 455.0, 570.0)

# A BCA transaction date is always day/month; the year lives in the statement
# period, not in the row.
_DATE_PATTERN = re.compile(r"^\d{2}/\d{2}$")

# Candidates for a full date in the period header. They are handed to
# ``parse_date``, which owns the accepted formats.
_DATE_CANDIDATE = re.compile(
    r"\b(?:"
    r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4}"
    r"|\d{1,2}\s+[A-Za-z]{3,}\.?\s+\d{4}"
    r"|\d{4}-\d{1,2}-\d{1,2}"
    r")\b"
)

_PERIOD_WORD = re.compile(r"(?i)\bperiode?\b")
_YEAR_PATTERN = re.compile(r"\b((?:19|20)\d{2})\b")

# Every row is read through these five columns; short tables are padded so a
# malformed row cannot raise an IndexError.
_REQUIRED_COLUMNS = 5


class BCAParser:
    """Extract BCA transactions from a text-based statement."""

    code: ClassVar[str] = "BCA"
    display_name: ClassVar[str] = "Bank Central Asia"
    aliases: ClassVar[tuple[str, ...]] = ()
    engine: ClassVar[Literal["text", "ocr"]] = "text"

    def parse(self, pdf_path: Path) -> ParseResult:
        """Extract every BCA transaction in document order."""
        warnings: list[str] = []
        transactions: list[Transaction] = []
        pages = 0

        with open_statement(pdf_path) as pdf:
            pages = page_count(pdf)
            first_text = pdf.pages[0].extract_text() if pages else None
            period = _period_bounds(first_text or "")
            if period is None:
                warnings.append(
                    "The statement period could not be read; transaction dates are "
                    "missing their year."
                )

            table_settings: dict[str, Any] = {
                "vertical_strategy": "explicit",
                "explicit_vertical_lines": list(COLUMN_EDGES),
                "horizontal_strategy": "text",
                "snap_tolerance": 3,
            }

            for page_number, page in enumerate(pdf.pages, start=1):
                table = page.dedupe_chars().find_table(table_settings=table_settings)
                if table is None:
                    warnings.append(
                        f"No transaction table was found on page {page_number}; "
                        "the page was skipped."
                    )
                    continue

                page_transactions, stop = _parse_rows(
                    table.extract(), page_number, period, warnings
                )
                transactions.extend(page_transactions)
                if stop:
                    break

        return ParseResult(
            bank=self.code,
            transactions=tuple(transactions),
            warnings=tuple(warnings),
            metadata={"pages": pages, "parser_version": "1"},
        )


def _parse_rows(
    raw_rows: list[list[str | None]],
    page_number: int,
    period: tuple[date, date] | None,
    warnings: list[str],
) -> tuple[list[Transaction], bool]:
    """Turn one page's raw table into transactions.

    Returns the rows and whether parsing should stop after this page, matching
    the legacy ``break`` when the final balance appears.
    """
    transactions: list[Transaction] = []
    current: Transaction | None = None

    def flush() -> None:
        nonlocal current
        if current is not None:
            transactions.append(replace(current, description=_clean_text(current.description)))
            current = None

    for raw_row in raw_rows:
        row = _row_cells(raw_row)

        if _is_continuation(row) or _is_opening_marker(row):
            flush()
            continue

        if _is_closing_marker(row):
            # The legacy code replaced the pending row with the closing row and
            # lost the last real transaction on the final page. Flush first so
            # that row is not dropped.
            flush()
            closing = _closing_transaction(row, page_number, warnings)
            if closing is not None:
                transactions.append(closing)
            return transactions, True

        if _is_short_date(row[0]):
            flush()
            current = _new_transaction(row, page_number, period, warnings)
            continue

        if current is not None and row[1]:
            current = replace(current, description=f"{current.description} {row[1]}")

    flush()
    return transactions, False


def _new_transaction(
    row: list[str],
    page_number: int,
    period: tuple[date, date] | None,
    warnings: list[str],
) -> Transaction | None:
    mutation = row[3]
    if mutation.endswith(" DB"):
        debit_text = mutation.removesuffix(" DB")
        credit_text = ""
    else:
        debit_text = ""
        credit_text = mutation

    try:
        debit = _money(debit_text)
        credit = _money(credit_text)
        balance = _money(row[4])
    except ValueError:
        warnings.append(
            f"A row on page {page_number} was skipped because its amount could not be parsed."
        )
        return None

    posting_date = _posting_date(row[0], period)
    if period is not None and posting_date is None:
        warnings.append(f"A row on page {page_number} has an invalid date.")

    return Transaction(
        page=page_number,
        posting_date=posting_date,
        effective_date=None,
        description=_clean_text(row[1]),
        debit=debit,
        credit=credit,
        balance=balance,
        branch=row[2] or None,
    )


def _closing_transaction(
    row: list[str],
    page_number: int,
    warnings: list[str],
) -> Transaction | None:
    try:
        balance = _money(row[3])
    except ValueError:
        warnings.append(
            f"A row on page {page_number} was skipped because its amount could not be parsed."
        )
        return None

    return Transaction(
        page=page_number,
        posting_date=None,
        effective_date=None,
        description=_clean_text(row[1].replace(":", "")),
        balance=balance,
    )


def _row_cells(raw_row: list[str | None]) -> list[str]:
    cells = ["" if value is None else str(value).strip() for value in raw_row]
    if len(cells) < _REQUIRED_COLUMNS:
        cells.extend([""] * (_REQUIRED_COLUMNS - len(cells)))
    return cells


def _is_continuation(row: list[str]) -> bool:
    return row[3] == "Bersambung ke" and row[4] == "halaman berikut"


def _is_opening_marker(row: list[str]) -> bool:
    return row[0] == "" and row[1] == "SALDO AWAL :"


def _is_closing_marker(row: list[str]) -> bool:
    return row[0] == "" and row[1] == "SALDO AKHIR :"


def _is_short_date(value: str) -> bool:
    return _DATE_PATTERN.fullmatch(value) is not None


def _money(value: str) -> Decimal | None:
    """Parse a BCA money cell; the layout uses comma thousands and dot decimals."""
    return parse_money(value, thousands=",", decimal=".")


def _clean_text(value: str) -> str:
    return " ".join(value.split())


def _posting_date(value: str, period: tuple[date, date] | None) -> date | None:
    if period is None or not _is_short_date(value):
        return None
    day_text, month_text = value.split("/")
    year = _resolve_year(int(month_text), period)
    return parse_date(f"{day_text}/{month_text}/{year:04d}")


def _resolve_year(month: int, period: tuple[date, date]) -> int:
    """Choose the year for a month-only date inside the statement period."""
    start, end = period
    if start.year == end.year:
        return start.year
    if month >= start.month:
        return start.year
    if month <= end.month:
        return end.year
    return start.year


def _period_bounds(text: str) -> tuple[date, date] | None:
    """Read the statement period from the first page, when it is present."""
    if not text.strip():
        return None

    period_lines = [line for line in text.splitlines() if _PERIOD_WORD.search(line)]
    if period_lines:
        candidates = _dates_in("\n".join(period_lines))
        if candidates:
            start, end = candidates[0], candidates[-1]
            if end < start:
                start, end = end, start
            return start, end

    # Fall back to a single unambiguous year. More than one year without a
    # readable period is ambiguous, so the caller warns instead of guessing.
    year = _year_in("\n".join(period_lines) if period_lines else text)
    if year is None:
        return None
    return date(year, 1, 1), date(year, 12, 31)


def _dates_in(text: str) -> list[date]:
    dates: list[date] = []
    for match in _DATE_CANDIDATE.finditer(text):
        parsed = parse_date(match.group(0))
        if parsed is not None:
            dates.append(parsed)
    return dates


def _year_in(text: str) -> int | None:
    years = {int(match) for match in _YEAR_PATTERN.findall(text)}
    return next(iter(years)) if len(years) == 1 else None
