"""Immutable domain objects returned across the parser boundary.

Money is ``Decimal`` and dates are ``date``; missing values are ``None``. No
third-party library is imported here.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date, datetime
from decimal import Decimal
from typing import Any, Literal


@dataclass(frozen=True, slots=True)
class TableColumn:
    """One column of a bank's legacy output table."""

    name: str
    kind: Literal["text", "integer", "money", "date", "datetime"] = "text"


@dataclass(frozen=True, slots=True)
class Table:
    """A bank's legacy table, preserved instead of forced into transactions.

    Some layouts (for example BPJS and the CIMB/Mandiri exports) carry columns
    that the unified ``Transaction`` model cannot represent. The table keeps the
    legacy column names, order, and rows so JSON and Excel do not lose data.
    """

    columns: tuple[TableColumn, ...]
    rows: tuple[tuple[str | int | Decimal | date | datetime | None, ...], ...]


@dataclass(frozen=True, slots=True)
class Transaction:
    """One transaction row exactly as it appears in the statement."""

    page: int | None
    posting_date: date | None
    effective_date: date | None
    description: str
    debit: Decimal | None = None
    credit: Decimal | None = None
    balance: Decimal | None = None
    branch: str | None = None
    reference: str | None = None


@dataclass(frozen=True, slots=True)
class ParseResult:
    """Everything one parser can extract from one statement."""

    bank: str
    transactions: tuple[Transaction, ...]
    opening_balance: Decimal | None = None
    closing_balance: Decimal | None = None
    warnings: tuple[str, ...] = ()
    metadata: Mapping[str, Any] = field(default_factory=dict)
    table: Table | None = None
