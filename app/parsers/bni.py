"""BNI (Bank Negara Indonesia) statement parser.

Ported from the legacy ``BNI`` class. BNI draws a bordered table, so extraction
uses the line strategy. Rows that continue a transaction are stitched into the
previous row before the columns are mapped.

The legacy code drops the first stitched row as the header and discards rows
that carry ``Ledger Balance``. Both rules are preserved. The journal column has
no dedicated domain field, so it is kept in ``reference``.
"""

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Literal

from app.domain.models import ParseResult, Table, TableColumn, Transaction
from app.parsers.dates import parse_date
from app.parsers.document import open_statement, page_count
from app.parsers.money import try_parse_money

# The eight columns the legacy parser keeps: posting date, effective date,
# branch, journal, description, amount, DB/CR, balance.
_COLUMN_COUNT = 8
_LEDGER_MARKER = "Ledger Balance"

_LEGACY_COLUMNS: tuple[TableColumn, ...] = (
    TableColumn("Posting Date"),
    TableColumn("Effective Date"),
    TableColumn("Branch"),
    TableColumn("Journal"),
    TableColumn("Transaction Description"),
    TableColumn("Amount", "money"),
    TableColumn("DB/CR"),
    TableColumn("Balance", "money"),
)


@dataclass(slots=True)
class _Row:
    """One normalized row and the page it started on."""

    values: list[str]
    page: int


class BNIParser:
    """Extract BNI transactions from a text-based statement."""

    code: ClassVar[str] = "BNI"
    display_name: ClassVar[str] = "Bank Negara Indonesia"
    aliases: ClassVar[tuple[str, ...]] = ()
    engine: ClassVar[Literal["text", "ocr"]] = "text"

    def parse(self, pdf_path: Path) -> ParseResult:
        """Extract every BNI transaction in document order."""
        warnings: list[str] = []
        rows: list[_Row] = []
        pages = 0

        table_settings: dict[str, Any] = {
            "vertical_strategy": "lines",
            "horizontal_strategy": "lines",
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

                raw_rows = table.extract()
                if not raw_rows:
                    warnings.append(
                        f"The transaction table on page {page_number} was empty; "
                        "the page was skipped."
                    )
                    continue

                for raw_row in raw_rows:
                    normalized = _normalize_row(raw_row)
                    if normalized is not None:
                        rows.append(_Row(values=normalized, page=page_number))

        stitched = _stitched_rows(rows)
        data_rows = stitched[1:]
        transactions = [_to_transaction(row, warnings) for row in data_rows]

        return ParseResult(
            bank=self.code,
            transactions=tuple(transactions),
            warnings=tuple(warnings),
            metadata={"pages": pages, "parser_version": "1"},
            table=_build_table(data_rows),
        )


def _normalize_row(raw_row: list[str | None]) -> list[str] | None:
    """Reduce a raw table row to the eight BNI columns the legacy code uses."""
    if not raw_row:
        return None

    values = ["" if value is None else str(value) for value in raw_row]

    if _LEDGER_MARKER in values[0]:
        return None

    if len(values) >= 10:
        values = [
            values[0],  # posting date
            values[2],  # effective date
            values[3],  # branch
            values[4],  # journal
            values[5],  # description
            values[6],  # amount
            values[7],  # DB/CR
            values[9],  # balance
        ]
    elif len(values) != _COLUMN_COUNT:
        return None

    if not any(values):
        return None
    return values


def _stitched_rows(rows: list[_Row]) -> list[_Row]:
    """Merge continuation rows into the transaction they belong to."""
    stitched: list[_Row] = []

    for row in rows:
        if _is_continuation(row.values):
            if stitched:
                previous = stitched.pop()
                stitched.append(
                    _Row(
                        values=_stitch_values(previous.values, row.values),
                        page=previous.page,
                    )
                )
            continue
        stitched.append(row)

    return stitched


def _is_continuation(values: list[str]) -> bool:
    return values[0] == "" and values[1] == "" and bool(values[2] or values[4])


def _stitch_values(main: list[str], continuation: list[str]) -> list[str]:
    values = list(main)
    if continuation[2]:
        values[2] = f"{values[2]} {continuation[2]}".strip()
    if continuation[4]:
        values[4] = f"{values[4]} {continuation[4]}".strip()
    return values


def _to_transaction(row: _Row, warnings: list[str]) -> Transaction:
    values = row.values
    posting_text = _date_part(values[0])
    effective_text = _date_part(values[1])
    posting_date = parse_date(posting_text)
    effective_date = parse_date(effective_text)

    if posting_text and posting_date is None:
        warnings.append(f"A row on page {row.page} has an invalid posting date.")
    if effective_text and effective_date is None:
        warnings.append(f"A row on page {row.page} has an invalid effective date.")

    amount = _money(values[5])
    balance = _money(values[7])

    direction = values[6].strip().upper()
    debit: Decimal | None = None
    credit: Decimal | None = None
    if amount is not None:
        if direction.startswith("DB"):
            debit = amount
        elif direction.startswith("CR"):
            credit = amount
        else:
            warnings.append(f"A row on page {row.page} has an unrecognized debit/credit marker.")

    return Transaction(
        page=row.page,
        posting_date=posting_date,
        effective_date=effective_date,
        description=_clean_text(values[4]),
        debit=debit,
        credit=credit,
        balance=balance,
        branch=values[2].strip() or None,
        reference=values[3].strip() or None,
    )


def _build_table(rows: list[_Row]) -> Table:
    """Build the eight legacy columns exactly as the legacy DataFrame held them."""
    table_rows = tuple(
        (
            _date_part(row.values[0]),
            _date_part(row.values[1]),
            row.values[2],
            row.values[3],
            _clean_text(row.values[4]),
            _money(row.values[5]),
            row.values[6],
            _money(row.values[7]),
        )
        for row in rows
    )
    return Table(columns=_LEGACY_COLUMNS, rows=table_rows)


def _date_part(value: str) -> str:
    """Drop the time part that BNI appends to its date cells."""
    return value.split(" ", 1)[0].strip()


def _money(value: str) -> Decimal | None:
    """Parse a BNI money cell; the layout uses comma thousands and dot decimals."""
    return try_parse_money(value, thousands=",", decimal=".")


def _clean_text(value: str) -> str:
    return " ".join(value.split())
