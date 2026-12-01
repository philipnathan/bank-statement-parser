"""CIMB V2 (newer CIMB Niaga layout) statement parser.

Ported from the legacy ``CIMB_V2`` class. The header and footer areas are skipped
by vertical position, the remaining words are grouped into seven columns, and the
table starts at ``SALDO AWAL``. Dates are ``dd/mm`` without a year, so the year
comes from the statement period via ``period.py``.

The legacy code keeps ``SALDO AWAL`` as the first transaction and emits rows in
document order; both behaviors are preserved. The legacy table keeps
``post_date``, ``eff_date``, ``cheque_no``, ``description``, ``debit``,
``credit``, and ``balance``.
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

_LEGACY_COLUMNS: tuple[TableColumn, ...] = (
    TableColumn("post_date"),
    TableColumn("eff_date"),
    TableColumn("cheque_no"),
    TableColumn("description"),
    TableColumn("debit", "money"),
    TableColumn("credit", "money"),
    TableColumn("balance", "money"),
)


@dataclass(slots=True)
class _Pending:
    page: int
    post_date: str
    eff_date: str
    cheque_no: str
    description: str
    debit: Decimal | None
    credit: Decimal | None
    balance: Decimal | None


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

        transactions, table_rows, opening_text = _parse_rows(rows, period, warnings)
        if opening_text:
            transactions.insert(0, _opening_transaction(opening_text, warnings))
            table_rows.insert(
                0,
                (
                    "",
                    "",
                    "",
                    "SALDO AWAL",
                    None,
                    None,
                    try_parse_money(opening_text, thousands=",", decimal="."),
                ),
            )

        return ParseResult(
            bank=self.code,
            transactions=tuple(transactions),
            warnings=tuple(warnings),
            metadata={"pages": pages, "parser_version": "1"},
            table=Table(columns=_LEGACY_COLUMNS, rows=tuple(table_rows)),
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
) -> tuple[list[Transaction], list[tuple[str | Decimal | None, ...]], str | None]:
    transactions: list[Transaction] = []
    table_rows: list[tuple[str | Decimal | None, ...]] = []
    current: _Pending | None = None
    opening_text: str | None = None
    table_started = False
    pre_description: list[str] = []

    def flush_current() -> None:
        nonlocal current
        if current is None:
            return
        transactions.append(_to_transaction(current, period, warnings))
        table_rows.append(
            (
                current.post_date,
                current.eff_date,
                current.cheque_no,
                _clean_text(current.description),
                current.debit,
                current.credit,
                current.balance,
            )
        )
        current = None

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
            flush_current()

            full_description = (
                (" ".join(pre_description) + " " + description).strip()
                if pre_description
                else description
            )
            pre_description = []
            current = _new_pending(cells, page_number, full_description)
            continue

        if posting_text == "" and description and description.lower() not in _SKIP_TEXT:
            if current is not None:
                current.description = f"{current.description} {description}"
            else:
                pre_description.append(description)

    flush_current()
    return transactions, table_rows, opening_text


def _new_pending(row: list[str], page_number: int, description: str) -> _Pending:
    return _Pending(
        page=page_number,
        post_date=row[0],
        eff_date=row[1],
        cheque_no=row[3],
        description=description,
        debit=try_parse_money(row[4], thousands=",", decimal="."),
        credit=try_parse_money(row[5], thousands=",", decimal="."),
        balance=try_parse_money(row[6], thousands=",", decimal="."),
    )


def _to_transaction(
    pending: _Pending,
    period: tuple[date, date] | None,
    warnings: list[str],
) -> Transaction:
    posting_date = parse_day_month(pending.post_date, period)
    effective_date = parse_day_month(pending.eff_date, period)

    if period is not None and pending.post_date and posting_date is None:
        warnings.append(f"A row on page {pending.page} has an invalid posting date.")
    if period is not None and pending.eff_date and effective_date is None:
        warnings.append(f"A row on page {pending.page} has an invalid effective date.")

    return Transaction(
        page=pending.page,
        posting_date=posting_date,
        effective_date=effective_date,
        description=_clean_text(pending.description),
        debit=pending.debit,
        credit=pending.credit,
        balance=pending.balance,
        reference=pending.cheque_no or None,
    )


def _opening_transaction(opening_text: str, warnings: list[str]) -> Transaction:
    balance = try_parse_money(opening_text, thousands=",", decimal=".")
    if balance is None:
        warnings.append("The opening balance could not be parsed.")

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


def _clean_text(value: str) -> str:
    return " ".join(value.split())
