"""CIMB (CIMB Niaga) statement parser.

Ported from the legacy ``CIMB`` class. The layout is read from word coordinates:
each word is assigned to one of ten horizontal bands and grouped into a row by its
rounded vertical position. A new transaction starts when the first column is an
integer. The legacy code inserts each transaction at the front, so the final order
is reversed; that behavior is preserved.

The legacy DataFrame kept all ten columns. The unified ``Transaction`` covers the
common fields, and the legacy table keeps ``no``, ``transaction``, and both the
cheque and reference numbers so nothing is lost.
"""

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Literal

from app.domain.models import ParseResult, Table, TableColumn, Transaction
from app.parsers.dates import parse_date
from app.parsers.document import open_statement, page_count
from app.parsers.money import try_parse_money

# Left and right X edges (in points) for the ten CIMB columns: no, posting date,
# effective date, cheque number, description, debit, credit, balance,
# transaction, reference number.
COLUMN_BANDS: tuple[tuple[float, float], ...] = (
    (0.0, 30.0),
    (30.0, 128.0),
    (128.0, 228.0),
    (228.0, 298.0),
    (298.0, 558.0),
    (558.0, 688.0),
    (688.0, 818.0),
    (818.0, 948.0),
    (948.0, 1018.0),
    (1018.0, 1250.0),
)

_COLUMN_COUNT = 10

_LEGACY_COLUMNS: tuple[TableColumn, ...] = (
    TableColumn("no"),
    TableColumn("post_date"),
    TableColumn("eff_date"),
    TableColumn("cheque_no"),
    TableColumn("description"),
    TableColumn("debit", "money"),
    TableColumn("credit", "money"),
    TableColumn("balance", "money"),
    TableColumn("transaction"),
    TableColumn("ref_no"),
)


@dataclass(slots=True)
class _Pending:
    page: int
    no: str
    post_date: str
    eff_date: str
    cheque_no: str
    description: str
    debit: Decimal | None
    credit: Decimal | None
    balance: Decimal | None
    transaction: str
    ref_no: str


class CimbParser:
    """Extract CIMB transactions from a text-based statement."""

    code: ClassVar[str] = "CIMB"
    display_name: ClassVar[str] = "Bank CIMB Niaga"
    aliases: ClassVar[tuple[str, ...]] = ()
    engine: ClassVar[Literal["text", "ocr"]] = "text"

    def parse(self, pdf_path: Path) -> ParseResult:
        """Extract every CIMB transaction, preserving the legacy reversed order."""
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
                current.no,
                current.post_date,
                current.eff_date,
                current.cheque_no,
                _clean_text(current.description),
                current.debit,
                current.credit,
                current.balance,
                current.transaction,
                current.ref_no,
            ),
        )
        current = None

    for row, page_number in rows:
        cells = _row_cells(row)

        if cells[0].isdigit():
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
        no=row[0],
        post_date=_date_text(row[1]),
        eff_date=_date_text(row[2]),
        cheque_no=row[3],
        description=row[4],
        debit=try_parse_money(row[5], thousands=",", decimal="."),
        credit=try_parse_money(row[6], thousands=",", decimal="."),
        balance=try_parse_money(row[7], thousands=",", decimal="."),
        transaction=row[8],
        ref_no=row[9],
    )


def _to_transaction(pending: _Pending, warnings: list[str]) -> Transaction:
    posting_date = parse_date(pending.post_date)
    effective_date = parse_date(pending.eff_date)
    if pending.post_date and posting_date is None:
        warnings.append(f"A row on page {pending.page} has an invalid posting date.")
    if pending.eff_date and effective_date is None:
        warnings.append(f"A row on page {pending.page} has an invalid effective date.")

    return Transaction(
        page=pending.page,
        posting_date=posting_date,
        effective_date=effective_date,
        description=_clean_text(pending.description),
        debit=pending.debit,
        credit=pending.credit,
        balance=pending.balance,
        reference=pending.ref_no or pending.cheque_no or None,
    )


def _date_text(value: str) -> str:
    return value.split(" ", 1)[0].strip()


def _row_cells(row: list[str]) -> list[str]:
    cells = [str(value).strip() for value in row]
    if len(cells) < _COLUMN_COUNT:
        cells.extend([""] * (_COLUMN_COUNT - len(cells)))
    return cells


def _clean_text(value: str) -> str:
    return " ".join(value.split())
