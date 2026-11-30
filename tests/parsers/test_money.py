from decimal import Decimal

import pytest

from app.parsers.money import parse_money

INDONESIAN = {"thousands": ".", "decimal": ","}
US = {"thousands": ",", "decimal": "."}
SPACE_THOUSANDS = {"thousands": " ", "decimal": ","}


@pytest.mark.parametrize(
    ("value", "separators", "expected"),
    [
        ("1.234.567,89", INDONESIAN, Decimal("1234567.89")),
        ("1.234", INDONESIAN, Decimal("1234")),
        ("1.234,00", INDONESIAN, Decimal("1234.00")),
        ("0,00", INDONESIAN, Decimal("0.00")),
        ("0", INDONESIAN, Decimal("0")),
        ("  1.234,50  ", INDONESIAN, Decimal("1234.50")),
        ("-1.234,50", INDONESIAN, Decimal("-1234.50")),
        ("(1.234,50)", INDONESIAN, Decimal("-1234.50")),
        ("( 1.234,50 )", INDONESIAN, Decimal("-1234.50")),
        ("(-1.234,50)", INDONESIAN, Decimal("-1234.50")),
        ("+1.234,50", INDONESIAN, Decimal("1234.50")),
        (",50", INDONESIAN, Decimal("0.50")),
        ("1,234,567.89", US, Decimal("1234567.89")),
        ("1,234", US, Decimal("1234")),
        ("0.00", US, Decimal("0.00")),
        ("-1,234.50", US, Decimal("-1234.50")),
        ("1 234,50", SPACE_THOUSANDS, Decimal("1234.50")),
        ("1'234.50", {"thousands": "'", "decimal": "."}, Decimal("1234.50")),
    ],
)
def test_parse_money_valid_values(
    value: str,
    separators: dict[str, str],
    expected: Decimal,
) -> None:
    assert parse_money(value, **separators) == expected


@pytest.mark.parametrize(
    ("value", "separators"),
    [
        (None, INDONESIAN),
        ("", INDONESIAN),
        ("   ", INDONESIAN),
        ("-", INDONESIAN),
        (" - ", INDONESIAN),
    ],
)
def test_parse_money_empty_values_return_none(
    value: str | None,
    separators: dict[str, str],
) -> None:
    assert parse_money(value, **separators) is None


@pytest.mark.parametrize(
    ("value", "separators"),
    [
        ("abc", INDONESIAN),
        ("Rp 1.000", INDONESIAN),
        ("1e3", INDONESIAN),
        ("NaN", INDONESIAN),
        ("Infinity", INDONESIAN),
        ("(1.234,00", INDONESIAN),
        ("1.234,00)", INDONESIAN),
        ("()", INDONESIAN),
        ("( )", INDONESIAN),
        ("1.234,56a", INDONESIAN),
        ("1,234.56.7", US),
        ("12 34", INDONESIAN),
        ("12\t34", INDONESIAN),
    ],
)
def test_parse_money_malformed_values_raise(
    value: str,
    separators: dict[str, str],
) -> None:
    with pytest.raises(ValueError):
        parse_money(value, **separators)


@pytest.mark.parametrize(
    ("thousands", "decimal"),
    [
        ("", ","),
        ("..", ","),
        (".", ""),
        (".", "."),
        ("1", ","),
        (".", "-"),
        (".", " "),
    ],
)
def test_parse_money_rejects_invalid_separators(thousands: str, decimal: str) -> None:
    with pytest.raises(ValueError):
        parse_money("1.000,00", thousands=thousands, decimal=decimal)


def test_parse_money_validates_separators_even_without_a_value() -> None:
    with pytest.raises(ValueError):
        parse_money(None, thousands=".", decimal=".")


def test_parse_money_error_does_not_repeat_the_value() -> None:
    with pytest.raises(ValueError) as error:
        parse_money("secret-amount", thousands=".", decimal=",")

    assert "secret-amount" not in str(error.value)
