"""Explicit statement date parsing.

Supported inputs are the formats the legacy parsers see:

- ``dd/mm/yy``
- ``dd/mm/yyyy``
- ``dd-MM-yyyy``
- ``dd MMM yyyy`` (English and Indonesian month names)
- ``yyyy-mm-dd``

Day and month numbers may be one or two digits. A two-digit year maps into
``century`` through ``century + 99``; the default is 2000-2099, not Python's
``%y`` pivot. Invalid or unknown values return ``None`` so the parser can warn
instead of inventing a date.
"""

import re
from datetime import date

_MONTHS: dict[str, int] = {
    "jan": 1,
    "january": 1,
    "januari": 1,
    "feb": 2,
    "february": 2,
    "februari": 2,
    "mar": 3,
    "march": 3,
    "maret": 3,
    "apr": 4,
    "april": 4,
    "may": 5,
    "mei": 5,
    "jun": 6,
    "june": 6,
    "juni": 6,
    "jul": 7,
    "july": 7,
    "juli": 7,
    "aug": 8,
    "august": 8,
    "agu": 8,
    "agt": 8,
    "agustus": 8,
    "sep": 9,
    "sept": 9,
    "september": 9,
    "oct": 10,
    "october": 10,
    "okt": 10,
    "oktober": 10,
    "nov": 11,
    "november": 11,
    "dec": 12,
    "december": 12,
    "des": 12,
    "desember": 12,
}

_ISO_PATTERN = re.compile(r"([0-9]{4})-([0-9]{1,2})-([0-9]{1,2})")
_SLASH_PATTERN = re.compile(r"([0-9]{1,2})/([0-9]{1,2})/([0-9]{2}|[0-9]{4})")
_DAY_FIRST_DASH_PATTERN = re.compile(r"([0-9]{1,2})-([0-9]{1,2})-([0-9]{4})")
_MONTH_NAME_PATTERN = re.compile(r"([0-9]{1,2})\s+([A-Za-z]+)\.?\s+([0-9]{4})")


def _build_date(year: int, month: int, day: int) -> date | None:
    try:
        return date(year, month, day)
    except ValueError:
        return None


def parse_date(value: str | None, *, century: int = 2000) -> date | None:
    """Parse one statement date, or return ``None`` when it is not valid."""
    if value is None:
        return None
    text = value.strip()
    if not text:
        return None

    match = _ISO_PATTERN.fullmatch(text)
    if match is not None:
        year, month, day = (int(part) for part in match.groups())
        return _build_date(year, month, day)

    match = _SLASH_PATTERN.fullmatch(text)
    if match is not None:
        day_text, month_text, year_text = match.groups()
        year = int(year_text) if len(year_text) == 4 else century + int(year_text)
        return _build_date(year, int(month_text), int(day_text))

    match = _DAY_FIRST_DASH_PATTERN.fullmatch(text)
    if match is not None:
        day_text, month_text, year_text = match.groups()
        return _build_date(int(year_text), int(month_text), int(day_text))

    match = _MONTH_NAME_PATTERN.fullmatch(text)
    if match is not None:
        day_text, month_text, year_text = match.groups()
        month_number = _MONTHS.get(month_text.lower())
        if month_number is None:
            return None
        return _build_date(int(year_text), month_number, int(day_text))

    return None
