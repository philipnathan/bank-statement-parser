"""BPJS statement parser.

Ported from the legacy ``BPJS`` class. The legacy code returns the whole
18-column table rather than transactions: it merges the first two header rows,
then treats the remaining rows as data. This port keeps that extraction and maps
the columns by their merged header names.

If the header does not expose a date column and at least one debit/credit column,
the parser raises ``ParseFailed`` with the header text. Guessing an index would
invent transactions.
"""

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Literal

from app.domain.errors import ParseFailed
from app.domain.models import ParseResult, Transaction
from app.parsers.dates import parse_date
from app.parsers.document import open_statement, page_count
from app.parsers.money import parse_money

_DATE_HEADERS = ("tanggal", "tgl", "date")
_DESCRIPTION_HEADERS = ("keterangan", "uraian", "description", "nama peserta", "peserta")
_DEBIT_HEADERS = ("debit", "debet", "potongan", "pengeluaran")
_CREDIT_HEADERS = ("credit", "kredit", "pemasukan", "pembayaran")
_BALANCE_HEADERS = ("saldo", "balance")
_BRANCH_HEADERS = ("cabang", "branch")
_REFERENCE_HEADERS = ("referensi", "reference", "no. ref", "nomor referensi")


@dataclass(frozen=True, slots=True)
class _Columns:
    """Header positions for the fields the unified transaction can hold."""

    posting_date: int
    description: int | None
    debit: int | None
    credit: int | None
    balance: int | None
    branch: int | None
    reference: int | None


class BpjsParser:
    """Extract BPJS rows from a text-based statement."""

    code: ClassVar[str] = "BPJS"
    display_name: ClassVar[str] = "BPJS Kesehatan"
    aliases: ClassVar[tuple[str, ...]] = ()
    engine: ClassVar[Literal["text", "ocr"]] = "text"

    def parse(self, pdf_path: Path) -> ParseResult:
        """Extract every mapped BPJS row in document order."""
        warnings: list[str] = []
        rows: list[tuple[list[str], int]] = []
        header: list[str] | None = None
        header_saved = False
        pages = 0

        table_settings: dict[str, Any] = {
            "vertical_strategy": "lines",
            "horizontal_strategy": "lines",
            "snap_tolerance": 3,
        }

        with open_statement(pdf_path) as pdf:
            pages = page_count(pdf)
            for page_number, page in enumerate(pdf.pages, start=1):
                tables = page.dedupe_chars().find_tables(table_settings=table_settings)
                if not tables:
                    warnings.append(
                        f"No transaction table was found on page {page_number}; "
                        "the page was skipped."
                    )
                    continue

                raw_rows = tables[0].extract()
                if not raw_rows or len(raw_rows) < 3:
                    warnings.append(
                        f"The transaction table on page {page_number} had fewer than "
                        "three rows; the page was skipped."
                    )
                    continue

                if not header_saved:
                    header = _merge_headers(raw_rows[0], raw_rows[1])
                    header_saved = True

                for raw_row in raw_rows[2:]:
                    values = ["" if value is None else str(value).strip() for value in raw_row]
                    if not any(values):
                        continue
                    rows.append((values, page_number))

        if header is None:
            raise ParseFailed("The BPJS table header could not be found.")

        columns = _columns_from_header(header)
        transactions: list[Transaction] = []
        for values, page_number in rows:
            transaction = _to_transaction(values, page_number, columns, warnings)
            if transaction is not None:
                transactions.append(transaction)

        return ParseResult(
            bank=self.code,
            transactions=tuple(transactions),
            warnings=tuple(warnings),
            metadata={"pages": pages, "parser_version": "1"},
        )


def _merge_headers(first_row: list[str | None], second_row: list[str | None]) -> list[str]:
    """Merge the two BPJS header rows, as the legacy code does."""
    merged: list[str] = []
    last_main_header = ""

    for first, second in zip(first_row, second_row, strict=False):
        first_clean = _clean_text(first)
        second_clean = _clean_text(second)
        if first_clean:
            last_main_header = first_clean
        if second_clean:
            merged.append(f"{last_main_header} - {second_clean}")
        else:
            merged.append(last_main_header)

    return merged


def _columns_from_header(header: list[str]) -> _Columns:
    used: set[int] = set()

    posting_date = _find_column(header, _DATE_HEADERS, used)
    if posting_date is None:
        raise ParseFailed(f"The BPJS header is missing a date column: {_header_text(header)}")

    description = _find_column(header, _DESCRIPTION_HEADERS, used)
    debit = _find_column(header, _DEBIT_HEADERS, used)
    credit = _find_column(header, _CREDIT_HEADERS, used)
    if debit is None and credit is None:
        raise ParseFailed(
            f"The BPJS header is missing debit/credit columns: {_header_text(header)}"
        )

    balance = _find_column(header, _BALANCE_HEADERS, used)
    branch = _find_column(header, _BRANCH_HEADERS, used)
    reference = _find_column(header, _REFERENCE_HEADERS, used)

    return _Columns(
        posting_date=posting_date,
        description=description,
        debit=debit,
        credit=credit,
        balance=balance,
        branch=branch,
        reference=reference,
    )


def _find_column(header: list[str], needles: tuple[str, ...], used: set[int]) -> int | None:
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
    values: list[str],
    page_number: int,
    columns: _Columns,
    warnings: list[str],
) -> Transaction | None:
    posting_text = _cell(values, columns.posting_date)
    posting_date = parse_date(posting_text)
    if posting_text and posting_date is None:
        warnings.append(f"A row on page {page_number} has an invalid posting date.")

    try:
        debit = _money(_cell(values, columns.debit))
        credit = _money(_cell(values, columns.credit))
        balance = _money(_cell(values, columns.balance))
    except ValueError:
        warnings.append(
            f"A row on page {page_number} was skipped because its amount could not be parsed."
        )
        return None

    return Transaction(
        page=page_number,
        posting_date=posting_date,
        effective_date=None,
        description=_clean_text(_cell(values, columns.description)),
        debit=debit,
        credit=credit,
        balance=balance,
        branch=_cell(values, columns.branch) or None,
        reference=_cell(values, columns.reference) or None,
    )


def _cell(values: list[str], index: int | None) -> str:
    if index is None or index >= len(values):
        return ""
    return values[index].strip()


def _money(value: str) -> Decimal | None:
    """Parse a BPJS money cell; the layout uses comma thousands and dot decimals."""
    return parse_money(value, thousands=",", decimal=".")


def _clean_text(value: str | None) -> str:
    if not value:
        return ""
    return " ".join(str(value).replace("\n", " ").split())
