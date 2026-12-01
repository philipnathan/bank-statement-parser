"""BCA (Bank Central Asia) statement parser.

Ported from the legacy ``BCA`` class. BCA rows do not draw reliable column
borders, so the table is found with explicit vertical lines. The lines separate
the date, description, branch, mutation, and balance columns.

The legacy parser collects the raw rows from every page and processes them in one
pass, keeps ``SALDO AKHIR`` as a closing row, and records dates as ``dd/mm``. This
port preserves those rules. The legacy table keeps ``date``, ``description``,
``branch``, ``db``, ``cr``, and ``balance``; the unified ``Transaction`` resolves
the year from the statement period for JSON consumers.
"""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Literal

from app.domain.models import ParseResult, Table, TableColumn, Transaction
from app.parsers.document import open_statement, page_count
from app.parsers.money import try_parse_money
from app.parsers.period import parse_day_month, period_bounds

# X positions (in points) that separate the BCA table columns. They come from the
# legacy parser: date | description | branch | mutation | balance.
COLUMN_EDGES: tuple[float, ...] = (25.0, 88.0, 300.0, 335.0, 455.0, 570.0)

# A BCA transaction date is always day/month; the year lives in the statement
# period, not in the row.
_DATE_PATTERN = re.compile(r"^\d{2}/\d{2}$")

# Every row is read through these five columns; short tables are padded so a
# malformed row cannot raise an IndexError.
_REQUIRED_COLUMNS = 5

_LEGACY_COLUMNS: tuple[TableColumn, ...] = (
    TableColumn("date"),
    TableColumn("description"),
    TableColumn("branch"),
    TableColumn("db", "money"),
    TableColumn("cr", "money"),
    TableColumn("balance", "money"),
)


@dataclass(slots=True)
class _Pending:
    page: int
    date_text: str
    posting_date: date | None
    description: str
    branch: str
    debit: Decimal | None
    credit: Decimal | None
    balance: Decimal | None


class BCAParser:
    """Extract BCA transactions from a text-based statement."""

    code: ClassVar[str] = "BCA"
    display_name: ClassVar[str] = "Bank Central Asia"
    aliases: ClassVar[tuple[str, ...]] = ()
    engine: ClassVar[Literal["text", "ocr"]] = "text"

    def parse(self, pdf_path: Path) -> ParseResult:
        """Extract every BCA transaction in document order."""
        warnings: list[str] = []
        raw_rows: list[tuple[list[str | None], int]] = []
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

            table_settings: dict[str, Any] = {
                "vertical_strategy": "explicit",
                "explicit_vertical_lines": list(COLUMN_EDGES),
                "horizontal_strategy": "text",
                "snap_tolerance": 3,
            }

            for page_number, page in enumerate(pdf.pages, start=1):
                found_table = page.dedupe_chars().find_table(table_settings=table_settings)
                if found_table is None:
                    warnings.append(
                        f"No transaction table was found on page {page_number}; "
                        "the page was skipped."
                    )
                    continue
                raw_rows.extend((row, page_number) for row in found_table.extract())

        transactions, legacy_table = _parse_rows(raw_rows, period, warnings)
        return ParseResult(
            bank=self.code,
            transactions=tuple(transactions),
            warnings=tuple(warnings),
            metadata={"pages": pages, "parser_version": "1"},
            table=legacy_table,
        )


def _parse_rows(
    raw_rows: list[tuple[list[str | None], int]],
    period: tuple[date, date] | None,
    warnings: list[str],
) -> tuple[list[Transaction], Table]:
    """Turn the raw rows into the legacy table and unified transactions."""
    transactions: list[Transaction] = []
    table_rows: list[tuple[str | Decimal | None, ...]] = []
    current: _Pending | None = None

    def flush() -> None:
        nonlocal current
        if current is None:
            return
        transactions.append(_to_transaction(current))
        table_rows.append(_table_row(current))
        current = None

    for raw_row, page_number in raw_rows:
        row = _row_cells(raw_row)

        if _is_continuation(row) or _is_opening_marker(row):
            flush()
            continue

        if _is_closing_marker(row):
            # The legacy parser replaces the pending row with the closing row and
            # stops, so the last real transaction is not emitted. Keep that rule.
            current = _closing_pending(row, page_number)
            break

        if _is_short_date(row[0]):
            flush()
            current = _new_pending(row, page_number, period, warnings)
            continue

        if current is not None and row[1]:
            current.description = f"{current.description} {row[1]}"

    flush()
    return transactions, Table(columns=_LEGACY_COLUMNS, rows=tuple(table_rows))


def _new_pending(
    row: list[str],
    page_number: int,
    period: tuple[date, date] | None,
    warnings: list[str],
) -> _Pending:
    mutation = row[3]
    if mutation.endswith(" DB"):
        debit_text = mutation.removesuffix(" DB")
        credit_text = ""
    else:
        debit_text = ""
        credit_text = mutation

    posting_date = parse_day_month(row[0], period)
    if period is not None and posting_date is None:
        warnings.append(f"A row on page {page_number} has an invalid date.")

    return _Pending(
        page=page_number,
        date_text=row[0],
        posting_date=posting_date,
        description=row[1],
        branch=row[2],
        debit=try_parse_money(debit_text, thousands=",", decimal="."),
        credit=try_parse_money(credit_text, thousands=",", decimal="."),
        balance=try_parse_money(row[4], thousands=",", decimal="."),
    )


def _closing_pending(row: list[str], page_number: int) -> _Pending:
    return _Pending(
        page=page_number,
        date_text="",
        posting_date=None,
        description=row[1].replace(":", "").strip(),
        branch="",
        debit=None,
        credit=None,
        balance=try_parse_money(row[3], thousands=",", decimal="."),
    )


def _to_transaction(pending: _Pending) -> Transaction:
    return Transaction(
        page=pending.page,
        posting_date=pending.posting_date,
        effective_date=None,
        description=_clean_text(pending.description),
        debit=pending.debit,
        credit=pending.credit,
        balance=pending.balance,
        branch=pending.branch or None,
    )


def _table_row(pending: _Pending) -> tuple[str | Decimal | None, ...]:
    return (
        pending.date_text,
        _clean_text(pending.description),
        pending.branch,
        pending.debit,
        pending.credit,
        pending.balance,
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


def _clean_text(value: str) -> str:
    return " ".join(value.split())
