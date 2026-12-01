"""PERMATA (Bank Permata) statement parser.

Ported from the legacy ``Permata`` class. The table is bordered, so extraction
uses the line strategy. The legacy code keeps the header row and only the rows
whose first cell is the next sequential transaction number, then merges the last
two cells of every row.

The parsers map columns by header name because PERMATA names them only inside the
PDF. If the header cannot be recognized the parser raises ``ParseFailed`` rather
than guessing an index.
"""

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Literal

from app.domain.errors import ParseFailed
from app.domain.models import ParseResult, Table, TableColumn, Transaction
from app.parsers.dates import parse_date
from app.parsers.document import open_statement, page_count
from app.parsers.money import try_parse_money

# Header words are matched case-insensitively. The order below is the order in
# which the columns are claimed, so a balance header named "Credit Balance"
# cannot steal the credit column.
_POSTING_HEADERS = ("post date", "posting date", "tanggal posting", "tanggal transaksi", "tanggal")
_EFFECTIVE_HEADERS = ("value date", "effective date", "tanggal efektif", "tanggal valuta")
_DESCRIPTION_HEADERS = ("description", "keterangan", "uraian", "remark", "berita")
_DEBIT_HEADERS = ("debit", "debet", "pengeluaran")
_CREDIT_HEADERS = ("credit", "kredit", "pemasukan")
_BALANCE_HEADERS = ("balance", "saldo")
_BRANCH_HEADERS = ("branch", "cabang")
_REFERENCE_HEADERS = ("reference", "referensi", "no. ref", "nomor ref")


@dataclass(slots=True)
class _Row:
    """One cleaned data row and the page it came from."""

    values: list[str]
    page: int


@dataclass(frozen=True, slots=True)
class _Columns:
    """Header positions for the fields the unified transaction can hold."""

    posting_date: int
    effective_date: int | None
    description: int | None
    debit: int | None
    credit: int | None
    balance: int | None
    branch: int | None
    reference: int | None


class PermataParser:
    """Extract PERMATA transactions from a text-based statement."""

    code: ClassVar[str] = "PERMATA"
    display_name: ClassVar[str] = "Bank Permata"
    aliases: ClassVar[tuple[str, ...]] = ()
    engine: ClassVar[Literal["text", "ocr"]] = "text"

    def parse(self, pdf_path: Path) -> ParseResult:
        """Extract every PERMATA transaction in document order."""
        warnings: list[str] = []
        rows: list[_Row] = []
        header: list[str] | None = None
        header_found = False
        expected_number = 1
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
                    continue

                for raw_row in table.extract():
                    if not raw_row:
                        continue

                    values = ["" if value is None else str(value) for value in raw_row]
                    if (
                        not header_found
                        and len(values) >= 2
                        and values[0] == "No."
                        and values[1] == "Post Date"
                    ):
                        cleaned_header = _clean_row(raw_row)
                        if cleaned_header is not None:
                            header = cleaned_header
                        header_found = True
                        continue

                    if values[0] == str(expected_number):
                        cleaned_row = _clean_row(raw_row)
                        if cleaned_row is not None:
                            rows.append(_Row(values=cleaned_row, page=page_number))
                        expected_number += 1

        if header is None:
            raise ParseFailed("The PERMATA table header could not be found.")

        try:
            columns = _columns_from_header(header)
        except ParseFailed:
            columns = None

        transactions: list[Transaction] = []
        if columns is not None:
            for row in rows:
                transaction = _to_transaction(row, columns, warnings)
                if transaction is not None:
                    transactions.append(transaction)

        return ParseResult(
            bank=self.code,
            transactions=tuple(transactions),
            warnings=tuple(warnings),
            metadata={"pages": pages, "parser_version": "1"},
            table=_build_table(header, rows),
        )


def _clean_row(raw_row: list[str | None]) -> list[str] | None:
    """Normalize one row the way the legacy ``clean_row`` does.

    A ``None`` cell is removed entirely (which shifts later columns) and the last
    two cells are merged into one. Both behaviors are legacy and intentionally
    preserved.
    """
    if not raw_row:
        return None

    cleaned: list[str] = []
    for cell in raw_row:
        if cell is None:
            continue
        text = " ".join(str(cell).replace("\n", " ").split())
        cleaned.append(text)

    if len(cleaned) >= 2:
        cleaned[-2] = cleaned[-2] + cleaned[-1]
        cleaned.pop()

    return cleaned


def _build_table(header: list[str], rows: list[_Row]) -> Table:
    """Build the legacy table exactly as the cleaned header and rows appear."""
    money_indices = {
        index for index, name in enumerate(header) if name.strip().lower() in {"debit", "credit"}
    }
    columns = tuple(
        TableColumn(
            name=name,
            kind="money" if index in money_indices else "text",
        )
        for index, name in enumerate(header)
    )
    table_rows = tuple(
        tuple(
            _table_cell(row.values, index, index in money_indices) for index in range(len(header))
        )
        for row in rows
    )
    return Table(columns=columns, rows=table_rows)


def _table_cell(
    values: list[str],
    index: int,
    is_money: bool,
) -> str | Decimal | None:
    value = values[index] if index < len(values) else ""
    if is_money:
        return try_parse_money(value, thousands=",", decimal=".")
    return value


def _columns_from_header(header: list[str]) -> _Columns:
    used: set[int] = set()

    posting_date = _find_column(header, _POSTING_HEADERS, used)
    if posting_date is None:
        raise ParseFailed(f"The PERMATA header is missing a posting date: {_header_text(header)}")

    effective_date = _find_column(header, _EFFECTIVE_HEADERS, used)
    description = _find_column(header, _DESCRIPTION_HEADERS, used)
    debit = _find_column(header, _DEBIT_HEADERS, used)
    credit = _find_column(header, _CREDIT_HEADERS, used)
    if debit is None and credit is None:
        raise ParseFailed(f"The PERMATA header is missing debit/credit: {_header_text(header)}")

    balance = _find_column(header, _BALANCE_HEADERS, used)
    branch = _find_column(header, _BRANCH_HEADERS, used)
    reference = _find_column(header, _REFERENCE_HEADERS, used)

    return _Columns(
        posting_date=posting_date,
        effective_date=effective_date,
        description=description,
        debit=debit,
        credit=credit,
        balance=balance,
        branch=branch,
        reference=reference,
    )


def _find_column(header: list[str], needles: tuple[str, ...], used: set[int]) -> int | None:
    # Exact names win before substrings, so a real "Credit" column is claimed
    # before a "Credit Balance" total can be mistaken for it.
    for index, name in enumerate(header):
        if index in used:
            continue
        if name.strip().lower() in needles:
            used.add(index)
            return index

    for index, name in enumerate(header):
        if index in used:
            continue
        normalized = name.strip().lower()
        if any(needle in normalized for needle in needles):
            used.add(index)
            return index
    return None


def _header_text(header: list[str]) -> str:
    return ", ".join(name for name in header if name)


def _to_transaction(
    row: _Row,
    columns: _Columns,
    warnings: list[str],
) -> Transaction:
    posting_text = _cell(row.values, columns.posting_date)
    effective_text = _cell(row.values, columns.effective_date)
    posting_date = parse_date(posting_text)
    effective_date = parse_date(effective_text)

    if posting_text and posting_date is None:
        warnings.append(f"A row on page {row.page} has an invalid posting date.")
    if effective_text and effective_date is None:
        warnings.append(f"A row on page {row.page} has an invalid effective date.")

    debit = _money(_cell(row.values, columns.debit))
    credit = _money(_cell(row.values, columns.credit))
    balance = _money(_cell(row.values, columns.balance))

    return Transaction(
        page=row.page,
        posting_date=posting_date,
        effective_date=effective_date,
        description=_clean_text(_cell(row.values, columns.description)),
        debit=debit,
        credit=credit,
        balance=balance,
        branch=_cell(row.values, columns.branch) or None,
        reference=_cell(row.values, columns.reference) or None,
    )


def _cell(values: list[str], index: int | None) -> str:
    if index is None or index >= len(values):
        return ""
    return values[index].strip()


def _money(value: str) -> Decimal | None:
    """Parse a PERMATA money cell; the layout uses comma thousands and dot decimals."""
    return try_parse_money(value, thousands=",", decimal=".")


def _clean_text(value: str) -> str:
    return " ".join(value.split())
