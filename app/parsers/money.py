"""Separator-aware money parsing.

Statement layouts use different conventions: Indonesian text usually writes
``1.234.567,89`` while some exports use ``1,234,567.89``. The caller knows its
layout and passes the separators explicitly; this module never guesses.

Empty placeholders are ``None``. Malformed values raise ``ValueError`` so a
parser can record a warning and skip the row instead of silently dropping data.
Error messages never repeat the input value.
"""

import re
from decimal import Decimal

_EMPTY_VALUES = frozenset({"", "-"})
_FORBIDDEN_SEPARATOR_CHARACTERS = frozenset("0123456789+-()")

# After the separators are removed, only digits and one decimal point remain.
_NUMBER_PATTERN = re.compile(r"(?:[0-9]+(?:\.[0-9]+)?|\.[0-9]+)")


def _validate_separator(name: str, separator: str, *, allow_whitespace: bool) -> None:
    if len(separator) != 1:
        raise ValueError(f"the {name} separator must be a single character")
    if separator in _FORBIDDEN_SEPARATOR_CHARACTERS:
        raise ValueError(f"the {name} separator cannot be a digit, sign, or parenthesis")
    if separator.isspace() and not allow_whitespace:
        raise ValueError(f"the {name} separator cannot be whitespace")


def _validate_separators(thousands: str, decimal: str) -> None:
    _validate_separator("thousands", thousands, allow_whitespace=True)
    _validate_separator("decimal", decimal, allow_whitespace=False)
    if thousands == decimal:
        raise ValueError("the thousands and decimal separators must differ")


def parse_money(
    value: str | None,
    *,
    thousands: str,
    decimal: str,
) -> Decimal | None:
    """Parse one money cell with the separators the layout actually uses.

    Parentheses and a leading minus both mean a negative amount; a leading plus
    is accepted. ``None`` and blank placeholders return ``None``.

    Raises:
        ValueError: the separators are invalid or the value is not a number.
    """
    _validate_separators(thousands, decimal)

    if value is None:
        return None
    text = value.strip()
    if text in _EMPTY_VALUES:
        return None

    negative = False
    if text.startswith("(") and text.endswith(")"):
        negative = True
        text = text[1:-1].strip()
        if text.startswith(("-", "+")):
            text = text[1:].strip()
    elif text.startswith(("-", "+")):
        negative = text.startswith("-")
        text = text[1:].strip()

    normalized = text.replace(thousands, "").replace(decimal, ".")
    if not _NUMBER_PATTERN.fullmatch(normalized):
        raise ValueError("invalid money value")

    amount = Decimal(normalized)
    return -amount if negative else amount


def try_parse_money(
    value: str | None,
    *,
    thousands: str,
    decimal: str,
) -> Decimal | None:
    """Parse a money cell for a legacy table without dropping the row.

    Legacy ``pd.to_numeric(errors="coerce")`` kept the row and left the cell
    blank when a value was malformed. This helper mirrors that: a bad value
    becomes ``None`` instead of raising, so the table keeps its row.
    """
    try:
        return parse_money(value, thousands=thousands, decimal=decimal)
    except ValueError:
        return None
