"""MANDIRI (Bank Mandiri) statement parser.

Ported from the legacy ``MANDIRI`` class. Words are grouped into seven columns
with a two-pixel vertical tolerance, the table starts just below the word
``Posting``, and the footer is ignored. A transaction is a row whose first column
matches ``dd/mm/yyyy``.

The amount column encodes direction with a trailing ``-`` (debit); otherwise the
amount is a credit. The legacy code computes a running balance from the opening
balance, so this port does the same. ``SALDO AWAL`` remains the first transaction,
matching the legacy output.
"""

import re
from dataclasses import dataclass
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any, ClassVar, Literal

from pdfplumber.pdf import PDF

from app.domain.models import ParseResult, Transaction
from app.parsers.dates import parse_date
from app.parsers.document import open_statement, page_count
from app.parsers.money import parse_money

# Left and right X edges (in points) for the seven MANDIRI columns: posting date,
# effective date, bank reference, customer reference, remark, by-order, amount.
COLUMN_BANDS: tuple[tuple[float, float], ...] = (
    (0.0, 95.0),
    (95.0, 165.0),
    (165.0, 265.0),
    (265.0, 480.0),
    (480.0, 600.0),
    (600.0, 720.0),
    (720.0, 850.0),
)

_COLUMN_COUNT = 7
_DATE_PATTERN = re.compile(r"^\d{2}/\d{2}/\d{4}$")
_TABLE_TOP_DEFAULT = 275.0
_FOOTER_TOP = 540.0
_CELL = Decimal("0.01")


@dataclass(slots=True)
class _Pending:
    page: int
    posting_date: date | None
    effective_date: date | None
    bank_reference: str
    customer_reference: str
    remark: str
    by_order: str
    debit: Decimal | None
    credit: Decimal | None
    balance: Decimal | None


class MandiriParser:
    """Extract MANDIRI transactions from a text-based statement."""

    code: ClassVar[str] = "MANDIRI"
    display_name: ClassVar[str] = "Bank Mandiri"
    aliases: ClassVar[tuple[str, ...]] = ()
    engine: ClassVar[Literal["text", "ocr"]] = "text"

    def parse(self, pdf_path: Path) -> ParseResult:
        """Extract every MANDIRI transaction in document order."""
        warnings: list[str] = []
        rows: list[tuple[list[str], int]] = []
        pages = 0

        with open_statement(pdf_path) as pdf:
            pages = page_count(pdf)
            opening = _opening_balance(pdf, warnings)

            for page_number, page in enumerate(pdf.pages, start=1):
                words = page.extract_words(use_text_flow=True)
                table_top = _find_table_top(words)
                for row in _group_words(words, table_top):
                    rows.append((row, page_number))

        transactions = _parse_rows(rows, opening, warnings)
        transactions.insert(0, _opening_transaction(opening))

        return ParseResult(
            bank=self.code,
            transactions=tuple(transactions),
            warnings=tuple(warnings),
            metadata={"pages": pages, "parser_version": "1"},
        )


def _opening_balance(pdf: PDF, warnings: list[str]) -> Decimal:
    """Read ``Opening Ledger Balance`` from the first page, or fall back to zero."""
    text = pdf.pages[0].extract_text() if pdf.pages else None
    lines = (text or "").splitlines()

    for index, line in enumerate(lines):
        if "Opening Ledger Balance" not in line:
            continue
        for offset in range(1, 4):
            if index + offset >= len(lines):
                break
            match = re.match(r"^([\d,]+\.\d{2})", lines[index + offset].strip())
            if match is not None:
                amount = parse_money(match.group(1), thousands=",", decimal=".")
                if amount is not None:
                    return amount

    warnings.append("The opening balance could not be read; computed balances start from zero.")
    return Decimal("0")


def _find_table_top(words: list[dict[str, Any]]) -> float:
    for word in words:
        if str(word["text"]) == "Posting":
            return float(word["top"]) + 15.0
    return _TABLE_TOP_DEFAULT


def _group_words(words: list[dict[str, Any]], table_top: float) -> list[list[str]]:
    by_position: dict[int, list[str]] = {}

    for word in words:
        top = float(word["top"])
        if top < table_top or top > _FOOTER_TOP:
            continue

        x_mid = (float(word["x0"]) + float(word["x1"])) / 2
        column = _column_index(x_mid)
        if column is None:
            continue

        position = round(top / 2) * 2
        if position not in by_position:
            by_position[position] = [""] * _COLUMN_COUNT
        by_position[position][column] += " " + str(word["text"])

    return [[cell.strip() for cell in by_position[position]] for position in sorted(by_position)]


def _column_index(x_mid: float) -> int | None:
    for index, (left, right) in enumerate(COLUMN_BANDS):
        if left <= x_mid <= right:
            return index
    return None


def _parse_rows(
    rows: list[tuple[list[str], int]],
    opening: Decimal,
    warnings: list[str],
) -> list[Transaction]:
    transactions: list[Transaction] = []
    current: _Pending | None = None
    running_balance = opening

    for row, page_number in rows:
        cells = _row_cells(row)
        if not any(cells):
            continue

        posting_text, effective_text = cells[0], cells[1]

        if _is_date(posting_text):
            if current is not None:
                transactions.append(_finish(current))

            try:
                debit, credit, balance, running_balance = _amount_fields(cells[6], running_balance)
            except ValueError:
                warnings.append(
                    f"A row on page {page_number} was skipped because its amount "
                    "could not be parsed."
                )
                current = None
                continue

            current = _Pending(
                page=page_number,
                posting_date=parse_date(posting_text),
                effective_date=_parse_effective(effective_text, page_number, warnings),
                bank_reference=cells[2],
                customer_reference=cells[3],
                remark=cells[4],
                by_order=cells[5],
                debit=debit,
                credit=credit,
                balance=balance,
            )
            continue

        if current is None:
            continue

        if effective_text and not _is_date(effective_text) and current.effective_date is None:
            parsed_effective = parse_date(effective_text)
            if parsed_effective is not None:
                current.effective_date = parsed_effective

        if cells[3]:
            current.customer_reference = _join(current.customer_reference, cells[3])
        if cells[4]:
            current.remark = _join(current.remark, cells[4])
        if cells[5]:
            current.by_order = _join(current.by_order, cells[5])

        if cells[6] and current.debit is None and current.credit is None:
            try:
                debit, credit, balance, running_balance = _amount_fields(cells[6], running_balance)
            except ValueError:
                warnings.append(
                    f"A row on page {page_number} has an amount that could not be parsed."
                )
            else:
                current.debit = debit
                current.credit = credit
                current.balance = balance

    if current is not None:
        transactions.append(_finish(current))

    return transactions


def _amount_fields(
    value: str,
    running_balance: Decimal,
) -> tuple[Decimal | None, Decimal | None, Decimal | None, Decimal]:
    text = value.strip()
    if not text:
        return None, None, None, running_balance

    is_debit = text.endswith("-")
    if is_debit:
        text = text[:-1].strip()

    amount = _money(text)
    if amount is None:
        return None, None, None, running_balance

    if is_debit:
        new_balance = running_balance - amount
        return amount, None, new_balance.quantize(_CELL), new_balance

    new_balance = running_balance + amount
    return None, amount, new_balance.quantize(_CELL), new_balance


def _parse_effective(
    value: str,
    page_number: int,
    warnings: list[str],
) -> date | None:
    if not value:
        return None
    parsed = parse_date(value)
    if parsed is None:
        warnings.append(f"A row on page {page_number} has an invalid effective date.")
    return parsed


def _opening_transaction(opening: Decimal) -> Transaction:
    return Transaction(
        page=1,
        posting_date=None,
        effective_date=None,
        description="SALDO AWAL",
        balance=opening,
    )


def _finish(pending: _Pending) -> Transaction:
    return Transaction(
        page=pending.page,
        posting_date=pending.posting_date,
        effective_date=pending.effective_date,
        description=_clean_text(_join(pending.remark, pending.by_order)),
        debit=pending.debit,
        credit=pending.credit,
        balance=pending.balance,
        reference=_clean_text(pending.customer_reference or pending.bank_reference) or None,
    )


def _row_cells(row: list[str]) -> list[str]:
    cells = [str(value).strip() for value in row]
    if len(cells) < _COLUMN_COUNT:
        cells.extend([""] * (_COLUMN_COUNT - len(cells)))
    return cells


def _is_date(value: str) -> bool:
    return _DATE_PATTERN.fullmatch(value) is not None


def _join(first: str, second: str) -> str:
    return f"{first} {second}".strip() if first else second


def _money(value: str) -> Decimal | None:
    """Parse a MANDIRI money cell; the layout uses comma thousands and dot decimals."""
    return parse_money(value, thousands=",", decimal=".")


def _clean_text(value: str) -> str:
    return " ".join(value.split())
