from dataclasses import FrozenInstanceError
from datetime import date
from decimal import Decimal

import pytest

from app.domain.models import ParseResult, Transaction


def _transaction() -> Transaction:
    return Transaction(
        page=1,
        posting_date=date(2026, 1, 2),
        effective_date=date(2026, 1, 3),
        description="TRANSFER MASUK",
        debit=Decimal("1000.00"),
        balance=Decimal("2500.00"),
        branch="JAKARTA",
        reference="REF-1",
    )


def test_transaction_keeps_typed_values() -> None:
    transaction = _transaction()

    assert transaction.page == 1
    assert transaction.posting_date == date(2026, 1, 2)
    assert transaction.effective_date == date(2026, 1, 3)
    assert transaction.description == "TRANSFER MASUK"
    assert isinstance(transaction.debit, Decimal)
    assert transaction.debit == Decimal("1000.00")
    assert transaction.credit is None
    assert transaction.balance == Decimal("2500.00")
    assert transaction.branch == "JAKARTA"
    assert transaction.reference == "REF-1"


def test_transaction_optional_fields_default_to_none() -> None:
    transaction = Transaction(
        page=None,
        posting_date=None,
        effective_date=None,
        description="",
    )

    assert transaction.debit is None
    assert transaction.credit is None
    assert transaction.balance is None
    assert transaction.branch is None
    assert transaction.reference is None


def test_transaction_requires_a_description() -> None:
    with pytest.raises(TypeError):
        Transaction(page=None, posting_date=None, effective_date=None)  # type: ignore[call-arg]


def test_transaction_is_frozen_and_slotted() -> None:
    transaction = _transaction()

    with pytest.raises(FrozenInstanceError):
        transaction.description = "changed"
    assert not hasattr(transaction, "__dict__")


def test_parse_result_defaults() -> None:
    result = ParseResult(bank="BCA", transactions=())

    assert result.transactions == ()
    assert result.opening_balance is None
    assert result.closing_balance is None
    assert result.warnings == ()
    assert result.metadata == {}


def test_parse_result_keeps_tuple_and_mapping_values() -> None:
    transaction = _transaction()
    result = ParseResult(
        bank="BCA",
        transactions=(transaction,),
        opening_balance=Decimal("500.00"),
        closing_balance=Decimal("1500.00"),
        warnings=("one row was skipped",),
        metadata={"pages": 2},
    )

    assert result.transactions == (transaction,)
    assert result.opening_balance == Decimal("500.00")
    assert result.closing_balance == Decimal("1500.00")
    assert result.warnings == ("one row was skipped",)
    assert result.metadata == {"pages": 2}


def test_parse_result_is_frozen_and_slotted() -> None:
    result = ParseResult(bank="BCA", transactions=())

    with pytest.raises(FrozenInstanceError):
        result.bank = "BNI"
    assert not hasattr(result, "__dict__")


def test_parse_result_metadata_default_is_not_shared() -> None:
    first = ParseResult(bank="BCA", transactions=())
    second = ParseResult(bank="BCA", transactions=())

    assert first.metadata is not second.metadata
