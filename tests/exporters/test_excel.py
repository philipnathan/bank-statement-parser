from datetime import date
from decimal import Decimal
from io import BytesIO

import pytest
from openpyxl import load_workbook
from openpyxl.workbook.workbook import Workbook

from app.domain.models import ParseResult, Table, TableColumn, Transaction
from app.exporters.excel import export_workbook


def _result(
    *,
    bank: str = "BCA",
    description: str = "TRANSFER MASUK",
    branch: str | None = None,
    reference: str | None = None,
    warnings: tuple[str, ...] = (),
) -> ParseResult:
    return ParseResult(
        bank=bank,
        transactions=(
            Transaction(
                page=1,
                posting_date=date(2026, 1, 2),
                effective_date=date(2026, 1, 3),
                description=description,
                debit=None,
                credit=Decimal("1500000.00"),
                balance=Decimal("2500000.00"),
                branch=branch,
                reference=reference,
            ),
            Transaction(
                page=2,
                posting_date=date(2026, 2, 4),
                effective_date=None,
                description="BIAYA ADMIN",
                debit=Decimal("5000.00"),
                credit=None,
                balance=None,
            ),
        ),
        opening_balance=Decimal("1000000.00"),
        closing_balance=Decimal("2500000.00"),
        warnings=warnings,
        metadata={"pages": 2, "parser_version": "1", "duration_ms": 12},
    )


def _load(content: bytes) -> Workbook:
    return load_workbook(BytesIO(content))


def test_workbook_has_the_two_documented_sheets() -> None:
    workbook = _load(export_workbook(_result()))

    assert workbook.sheetnames == ["Transactions", "Metadata"]


def test_table_result_writes_the_legacy_columns_and_values() -> None:
    result = ParseResult(
        bank="BPJS",
        transactions=(),
        metadata={"pages": 2, "parser_version": "1", "duration_ms": 12},
        table=Table(
            columns=(
                TableColumn("No.", "integer"),
                TableColumn("Amount", "money"),
                TableColumn("Note"),
            ),
            rows=(
                (1, Decimal("1234.50"), "baris pertama"),
                (2, None, "=SUM(A1:A2)"),
            ),
        ),
    )

    workbook = _load(export_workbook(result))
    sheet = workbook["Transactions"]

    assert [sheet.cell(row=1, column=column).value for column in range(1, 4)] == [
        "No.",
        "Amount",
        "Note",
    ]
    assert sheet["A2"].value == 1
    assert float(sheet["B2"].value) == 1234.5
    assert sheet["B2"].number_format == "#,##0.00"
    assert sheet["C2"].value == "baris pertama"
    assert sheet["A3"].value == 2
    assert sheet["B3"].value is None
    assert sheet["C3"].value == "=SUM(A1:A2)"
    assert sheet["C3"].data_type == "s"
    assert sheet.freeze_panes == "A2"
    assert sheet.auto_filter.ref == "A1:C3"


def test_transactions_sheet_has_the_unified_columns_and_values() -> None:
    workbook = _load(export_workbook(_result()))
    sheet = workbook["Transactions"]

    assert [sheet.cell(row=1, column=column).value for column in range(1, 10)] == [
        "page",
        "posting_date",
        "effective_date",
        "description",
        "branch",
        "reference",
        "debit",
        "credit",
        "balance",
    ]

    assert sheet["A2"].value == 1
    assert sheet["B2"].value.date() == date(2026, 1, 2)
    assert sheet["C2"].value.date() == date(2026, 1, 3)
    assert sheet["D2"].value == "TRANSFER MASUK"
    assert sheet["G2"].value is None
    assert float(sheet["H2"].value) == 1500000.0
    assert float(sheet["I2"].value) == 2500000.0

    assert sheet["A3"].value == 2
    assert sheet["C3"].value is None
    assert float(sheet["G3"].value) == 5000.0
    assert sheet["H3"].value is None
    assert sheet["I3"].value is None


def test_dates_and_money_use_explicit_number_formats() -> None:
    workbook = _load(export_workbook(_result()))
    sheet = workbook["Transactions"]

    assert sheet["B2"].number_format == "yyyy-mm-dd"
    assert sheet["C2"].number_format == "yyyy-mm-dd"
    assert sheet["G2"].number_format == "General"
    assert sheet["H2"].number_format == "#,##0.00"
    assert sheet["I2"].number_format == "#,##0.00"


def test_header_widths_freeze_and_autofilter_are_set() -> None:
    workbook = _load(export_workbook(_result()))
    sheet = workbook["Transactions"]

    assert sheet["A1"].font.bold is True
    assert sheet.freeze_panes == "A2"
    assert sheet.auto_filter.ref == "A1:I3"
    assert sheet.column_dimensions["A"].width == 6
    assert sheet.column_dimensions["D"].width == 50
    assert sheet.column_dimensions["I"].width == 16


def test_metadata_sheet_contains_the_documented_fields() -> None:
    workbook = _load(export_workbook(_result(warnings=("first warning", "second warning"))))
    sheet = workbook["Metadata"]

    assert [sheet.cell(row=1, column=column).value for column in (1, 2)] == [
        "field",
        "value",
    ]
    rows = {
        sheet.cell(row=row, column=1).value: sheet.cell(row=row, column=2) for row in range(2, 9)
    }

    assert rows["bank"].value == "BCA"
    assert rows["pages"].value == 2
    assert rows["parser_version"].value == "1"
    assert rows["duration_ms"].value == 12
    assert float(rows["opening_balance"].value) == 1000000.0
    assert rows["opening_balance"].number_format == "#,##0.00"
    assert float(rows["closing_balance"].value) == 2500000.0
    assert rows["warnings"].value == "first warning\nsecond warning"
    assert sheet.freeze_panes == "A2"


def test_missing_metadata_and_balances_leave_blank_cells() -> None:
    result = ParseResult(bank="BCA", transactions=_result().transactions)
    workbook = _load(export_workbook(result))
    sheet = workbook["Metadata"]

    assert sheet["B3"].value is None
    assert sheet["B4"].value is None
    assert sheet["B5"].value is None
    assert sheet["B6"].value is None
    assert sheet["B7"].value is None
    assert sheet["B8"].value is None


def test_custom_sheet_name_is_used() -> None:
    workbook = _load(export_workbook(_result(), sheet_name="Rows"))

    assert workbook.sheetnames == ["Rows", "Metadata"]


@pytest.mark.parametrize(
    ("payload", "loaded"),
    [
        ("=1+1", "=1+1"),
        ("+1", "+1"),
        ("-1", "-1"),
        ("@SUM(A1)", "@SUM(A1)"),
        ("\t=1", "\t=1"),
        ("\r=1", "\n=1"),
    ],
)
def test_formula_prefixes_are_written_as_text(payload: str, loaded: str) -> None:
    workbook = _load(
        export_workbook(
            _result(
                bank=payload,
                description=payload,
                branch=payload,
                reference=payload,
                warnings=(payload,),
            )
        )
    )
    transactions = workbook["Transactions"]
    metadata = workbook["Metadata"]

    for cell in (transactions["D2"], transactions["E2"], transactions["F2"]):
        assert cell.data_type == "s"
        assert cell.value == loaded
    assert metadata["B2"].data_type == "s"
    assert metadata["B2"].value == loaded
    assert metadata["B8"].data_type == "s"
    assert metadata["B8"].value == loaded


def test_two_exports_of_the_same_result_have_the_same_cell_values() -> None:
    result = _result(warnings=("one warning",))
    first = _load(export_workbook(result))["Transactions"]
    second = _load(export_workbook(result))["Transactions"]

    assert [
        [first.cell(row=row, column=column).value for column in range(1, 10)] for row in range(1, 4)
    ] == [
        [second.cell(row=row, column=column).value for column in range(1, 10)]
        for row in range(1, 4)
    ]
