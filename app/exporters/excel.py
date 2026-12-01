"""In-memory Excel export for one parsed statement.

The exporter is bank-agnostic: it consumes the unified ``ParseResult`` and never
parses a PDF, imports Flask, or writes to disk. Money stays ``Decimal`` in the
domain; Excel stores the numeric cell as a double, which is exact for statement
amounts with two decimals.

Text cells are protected against formula injection. A cell whose text starts
with a formula prefix is forced to the string data type, so a statement
description can never execute when the workbook is opened.
"""

from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from typing import Any, Final, cast

from openpyxl import Workbook
from openpyxl.cell.cell import ILLEGAL_CHARACTERS_RE, Cell
from openpyxl.styles import Alignment, Font, PatternFill
from openpyxl.utils import get_column_letter
from openpyxl.worksheet.worksheet import Worksheet

from app.domain.models import ParseResult, Table, Transaction

XLSX_MEDIA_TYPE: Final = "application/vnd.openxmlformats-officedocument.spreadsheetml.sheet"

_TRANSACTION_HEADERS: Final = (
    "page",
    "posting_date",
    "effective_date",
    "description",
    "branch",
    "reference",
    "debit",
    "credit",
    "balance",
)

# Widths follow the header order above. The description column is the widest
# because statement text is the least predictable content.
_COLUMN_WIDTHS: Final = (6, 12, 14, 50, 20, 20, 16, 16, 16)

_MONEY_FORMAT: Final = "#,##0.00"
_DATE_FORMAT: Final = "yyyy-mm-dd"
_DATETIME_FORMAT: Final = "yyyy-mm-dd hh:mm"
_PAGE_FORMAT: Final = "0"

# Legacy tables have bank-specific columns, so the width follows the column kind
# rather than a fixed position.
_TABLE_WIDTHS_BY_KIND: Final = {
    "integer": 8,
    "money": 16,
    "date": 12,
    "datetime": 20,
    "text": 20,
}

# Excel and LibreOffice can treat these leading characters as the start of a
# formula or a DDE payload. Tab and carriage return are included because some
# spreadsheet versions skip them before evaluating the rest of the cell.
_FORMULA_PREFIXES: Final = ("=", "+", "-", "@", "\t", "\r")

_HEADER_FONT: Final = Font(bold=True)
_HEADER_FILL: Final = PatternFill("solid", fgColor="D9E1F2")
_HEADER_ALIGNMENT: Final = Alignment(horizontal="center", vertical="center")
_RIGHT_ALIGNMENT: Final = Alignment(horizontal="right", vertical="top")
_WRAP_ALIGNMENT: Final = Alignment(wrap_text=True, vertical="top")

_METADATA_HEADERS: Final = ("field", "value")
_METADATA_WIDTHS: Final = (20, 80)


def export_workbook(result: ParseResult, *, sheet_name: str = "Transactions") -> bytes:
    """Return one workbook as bytes.

    The caller owns delivery; this function only builds the file in memory. The
    sheet name is validated by ``Settings`` before it reaches this function.
    """
    workbook = Workbook()
    transactions = cast(Worksheet, workbook.active)
    transactions.title = sheet_name
    if result.table is not None:
        _write_table(transactions, result.table)
    else:
        _write_transactions(transactions, result.transactions)
    _write_metadata(workbook.create_sheet("Metadata"), result)

    buffer = BytesIO()
    try:
        workbook.save(buffer)
        return buffer.getvalue()
    finally:
        workbook.close()


def _write_transactions(worksheet: Worksheet, rows: tuple[Transaction, ...]) -> None:
    _write_header(worksheet, _TRANSACTION_HEADERS)
    _set_widths(worksheet, _COLUMN_WIDTHS)

    for row_index, transaction in enumerate(rows, start=2):
        _write_transaction_row(worksheet, row_index, transaction)

    worksheet.freeze_panes = "A2"
    worksheet.auto_filter.ref = f"A1:I{max(1, len(rows) + 1)}"


def _write_table(worksheet: Worksheet, table: Table) -> None:
    """Write a legacy table with its own column names and order."""
    headers = tuple(column.name for column in table.columns)
    widths = tuple(_TABLE_WIDTHS_BY_KIND.get(column.kind, 20) for column in table.columns)
    _write_header(worksheet, headers)
    _set_widths(worksheet, widths)

    for row_index, row in enumerate(table.rows, start=2):
        for column_index, (column, value) in enumerate(
            zip(table.columns, row, strict=False),
            start=1,
        ):
            _write_table_cell(
                _cell(worksheet, row_index, column_index),
                value,
                column.kind,
            )

    worksheet.freeze_panes = "A2"
    last_column = get_column_letter(max(1, len(table.columns)))
    worksheet.auto_filter.ref = f"A1:{last_column}{max(1, len(table.rows) + 1)}"


def _write_table_cell(
    cell: Cell,
    value: str | int | Decimal | date | datetime | None,
    kind: str,
) -> None:
    if value is None:
        return
    if kind == "money":
        if isinstance(value, Decimal):
            _write_money(cell, value)
        else:
            _write_text(cell, str(value))
        return
    if kind == "date":
        if isinstance(value, datetime):
            _write_date(cell, value.date())
        elif isinstance(value, date):
            _write_date(cell, value)
        else:
            _write_text(cell, str(value))
        return
    if kind == "datetime":
        if isinstance(value, datetime):
            _write_datetime(cell, value)
        elif isinstance(value, date):
            _write_date(cell, value)
        else:
            _write_text(cell, str(value))
        return
    if kind == "integer" and isinstance(value, int):
        _write_number(cell, value, _PAGE_FORMAT)
        return
    _write_text(cell, str(value))


def _write_transaction_row(worksheet: Worksheet, row: int, transaction: Transaction) -> None:
    _write_number(_cell(worksheet, row, 1), transaction.page, _PAGE_FORMAT)
    _write_date(_cell(worksheet, row, 2), transaction.posting_date)
    _write_date(_cell(worksheet, row, 3), transaction.effective_date)
    _write_text(_cell(worksheet, row, 4), transaction.description)
    _write_text(_cell(worksheet, row, 5), transaction.branch)
    _write_text(_cell(worksheet, row, 6), transaction.reference)
    _write_money(_cell(worksheet, row, 7), transaction.debit)
    _write_money(_cell(worksheet, row, 8), transaction.credit)
    _write_money(_cell(worksheet, row, 9), transaction.balance)


def _write_metadata(worksheet: Worksheet, result: ParseResult) -> None:
    _write_header(worksheet, _METADATA_HEADERS)
    _set_widths(worksheet, _METADATA_WIDTHS)

    metadata = result.metadata
    values: tuple[tuple[str, Any], ...] = (
        ("bank", result.bank),
        ("pages", metadata.get("pages")),
        ("parser_version", metadata.get("parser_version")),
        ("duration_ms", metadata.get("duration_ms")),
        ("opening_balance", result.opening_balance),
        ("closing_balance", result.closing_balance),
        ("warnings", "\n".join(result.warnings)),
    )

    for row_index, (label, value) in enumerate(values, start=2):
        _write_text(_cell(worksheet, row_index, 1), label)
        cell = _cell(worksheet, row_index, 2)
        if isinstance(value, Decimal):
            _write_money(cell, value)
        elif isinstance(value, date):
            _write_date(cell, value)
        elif isinstance(value, str):
            _write_text(cell, value)
            if label == "warnings":
                cell.alignment = _WRAP_ALIGNMENT
        elif value is not None:
            cell.value = value

    worksheet.freeze_panes = "A2"


def _write_header(worksheet: Worksheet, headers: tuple[str, ...]) -> None:
    for column, header in enumerate(headers, start=1):
        cell = _cell(worksheet, 1, column)
        cell.value = header
        cell.font = _HEADER_FONT
        cell.fill = _HEADER_FILL
        cell.alignment = _HEADER_ALIGNMENT


def _cell(worksheet: Worksheet, row: int, column: int) -> Cell:
    # The stubs widen ``cell`` to MergedCell; this exporter never merges cells.
    return cast(Cell, worksheet.cell(row=row, column=column))


def _set_widths(worksheet: Worksheet, widths: tuple[int, ...]) -> None:
    for column, width in enumerate(widths, start=1):
        worksheet.column_dimensions[get_column_letter(column)].width = width


def _write_number(cell: Cell, value: int | None, number_format: str) -> None:
    if value is None:
        return
    cell.value = value
    cell.number_format = number_format
    cell.alignment = _RIGHT_ALIGNMENT


def _write_money(cell: Cell, value: Decimal | None) -> None:
    if value is None:
        return
    cell.value = value
    cell.number_format = _MONEY_FORMAT
    cell.alignment = _RIGHT_ALIGNMENT


def _write_date(cell: Cell, value: date | None) -> None:
    if value is None:
        return
    cell.value = value
    cell.number_format = _DATE_FORMAT


def _write_datetime(cell: Cell, value: datetime) -> None:
    cell.value = value
    cell.number_format = _DATETIME_FORMAT


def _write_text(cell: Cell, value: str | None) -> None:
    if value is None:
        return
    # openpyxl rejects a few control characters that can survive PDF extraction.
    # Remove only those; tab and carriage return stay so the prefix guard below
    # still sees them.
    cleaned = ILLEGAL_CHARACTERS_RE.sub("", value)
    cell.value = cleaned
    if cleaned.startswith(_FORMULA_PREFIXES):
        cell.data_type = "s"
