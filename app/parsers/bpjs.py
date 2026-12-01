"""BPJS statement parser.

Ported from the legacy ``BPJS`` class. The legacy code returns the whole
18-column table rather than transactions: it merges the first two header rows,
then treats the remaining rows as data. This port keeps that table exactly:
the merged header names, every data row, and the same column order.

The legacy code converted columns 7-17 to numbers. Those cells stay numeric in
the table so the Excel output matches; the other cells remain text. There are no
transactions to derive because this layout has no debit/credit semantics.
"""

from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Literal

from app.domain.errors import ParseFailed
from app.domain.models import ParseResult, Table, TableColumn
from app.parsers.document import open_statement, page_count
from app.parsers.money import try_parse_money

# The legacy ``to_float`` calls convert these zero-based columns to numbers.
_MONEY_COLUMN_START = 7
_MONEY_COLUMN_END = 17


class BpjsParser:
    """Extract the BPJS contribution table from a text-based statement."""

    code: ClassVar[str] = "BPJS"
    display_name: ClassVar[str] = "BPJS Kesehatan"
    aliases: ClassVar[tuple[str, ...]] = ()
    engine: ClassVar[Literal["text", "ocr"]] = "text"

    def parse(self, pdf_path: Path) -> ParseResult:
        """Extract every BPJS row in document order, preserving the legacy table."""
        warnings: list[str] = []
        header: list[str] | None = None
        rows: list[list[str]] = []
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

                if header is None:
                    header = _merge_headers(raw_rows[0], raw_rows[1])

                for raw_row in raw_rows[2:]:
                    values = ["" if value is None else str(value).strip() for value in raw_row]
                    rows.append(values)

        if header is None:
            raise ParseFailed("The BPJS table header could not be found.")

        columns = tuple(
            TableColumn(
                name=name,
                kind="money" if _MONEY_COLUMN_START <= index <= _MONEY_COLUMN_END else "text",
            )
            for index, name in enumerate(header)
        )
        table_rows = tuple(
            tuple(_table_cell(values, index) for index in range(len(header))) for values in rows
        )

        return ParseResult(
            bank=self.code,
            transactions=(),
            warnings=tuple(warnings),
            metadata={"pages": pages, "parser_version": "1"},
            table=Table(columns=columns, rows=table_rows),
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


def _table_cell(values: list[str], index: int) -> str | Decimal | None:
    value = values[index] if index < len(values) else ""
    if _MONEY_COLUMN_START <= index <= _MONEY_COLUMN_END:
        return try_parse_money(value, thousands=",", decimal=".")
    return value


def _clean_text(value: str | None) -> str:
    if not value:
        return ""
    return " ".join(str(value).replace("\n", " ").split())
