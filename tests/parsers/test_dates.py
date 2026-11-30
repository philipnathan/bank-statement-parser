from datetime import date

import pytest

from app.parsers.dates import parse_date


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("02/01/2026", date(2026, 1, 2)),
        ("2/1/2026", date(2026, 1, 2)),
        ("02/01/26", date(2026, 1, 2)),
        ("02-01-2026", date(2026, 1, 2)),
        ("2026-01-02", date(2026, 1, 2)),
        ("2026-1-2", date(2026, 1, 2)),
        ("02 Jan 2026", date(2026, 1, 2)),
        ("2 Januari 2026", date(2026, 1, 2)),
        ("02 JANUARY 2026", date(2026, 1, 2)),
        ("02 Jan. 2026", date(2026, 1, 2)),
        ("02 Okt 2026", date(2026, 10, 2)),
        ("02 Agustus 2026", date(2026, 8, 2)),
        ("02 Agu 2026", date(2026, 8, 2)),
        ("02 Agt 2026", date(2026, 8, 2)),
        ("02 Sept 2026", date(2026, 9, 2)),
        ("29/02/2024", date(2024, 2, 29)),
        ("  02/01/2026  ", date(2026, 1, 2)),
    ],
)
def test_parse_date_supported_formats(value: str, expected: date) -> None:
    assert parse_date(value) == expected


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("01/01/00", date(2000, 1, 1)),
        ("01/01/69", date(2069, 1, 1)),
        ("31/12/99", date(2099, 12, 31)),
    ],
)
def test_parse_date_two_digit_year_uses_the_documented_pivot(
    value: str,
    expected: date,
) -> None:
    assert parse_date(value) == expected


def test_parse_date_accepts_an_explicit_century() -> None:
    assert parse_date("31/12/99", century=1900) == date(1999, 12, 31)


@pytest.mark.parametrize(
    "value",
    [
        None,
        "",
        "   ",
        "31/02/2026",
        "32/01/2026",
        "13/13/2026",
        "2026-02-30",
        "2026-13-01",
        "02 Foo 2026",
        "2026/01/02",
        "02/01",
        "02-01-26",
        "02 Jan 26",
        "00/01/2026",
        "abc",
    ],
)
def test_parse_date_invalid_values_return_none(value: str | None) -> None:
    assert parse_date(value) is None


def test_parse_date_returns_a_date_not_a_datetime() -> None:
    parsed = parse_date("02/01/2026")

    assert type(parsed) is date
