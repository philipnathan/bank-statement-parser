"""Immutable domain objects returned across the parser boundary.

Money is ``Decimal`` and dates are ``date``; missing values are ``None``. No
third-party library is imported here.
"""

from collections.abc import Mapping
from dataclasses import dataclass, field
from datetime import date
from decimal import Decimal
from typing import Any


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
