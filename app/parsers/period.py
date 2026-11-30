"""Read a statement period and resolve month-only dates.

Some layouts print transaction dates as ``dd/mm`` and carry the year only in the
statement period header. These helpers keep that rule in one place: find the
period on the first page, then choose the year for a month, including a Dec-Jan
span. If no period is readable, callers leave the date ``None`` and warn instead
of guessing.
"""

import re
from datetime import date

from app.parsers.dates import parse_date

# Candidates for a full date in the period header. ``parse_date`` owns the
# accepted formats.
_DATE_CANDIDATE = re.compile(
    r"\b(?:"
    r"\d{1,2}[/-]\d{1,2}[/-]\d{2,4}"
    r"|\d{1,2}\s+[A-Za-z]{3,}\.?\s+\d{4}"
    r"|\d{4}-\d{1,2}-\d{1,2}"
    r")\b"
)

_PERIOD_WORD = re.compile(r"(?i)\bperiode?\b")
_YEAR_PATTERN = re.compile(r"\b((?:19|20)\d{2})\b")
_DAY_MONTH = re.compile(r"(\d{1,2})/(\d{1,2})")


def period_bounds(text: str) -> tuple[date, date] | None:
    """Read the statement period from the first page, when it is present."""
    if not text.strip():
        return None

    period_lines = [line for line in text.splitlines() if _PERIOD_WORD.search(line)]
    if period_lines:
        candidates = _dates_in("\n".join(period_lines))
        if candidates:
            start, end = candidates[0], candidates[-1]
            if end < start:
                start, end = end, start
            return start, end

    # Fall back to a single unambiguous year. More than one year without a
    # readable period is ambiguous, so the caller warns instead of guessing.
    year = _year_in("\n".join(period_lines) if period_lines else text)
    if year is None:
        return None
    return date(year, 1, 1), date(year, 12, 31)


def resolve_year(month: int, period: tuple[date, date]) -> int:
    """Choose the year for a month-only date inside the statement period."""
    start, end = period
    if start.year == end.year:
        return start.year
    if month >= start.month:
        return start.year
    if month <= end.month:
        return end.year
    return start.year


def parse_day_month(value: str, period: tuple[date, date] | None) -> date | None:
    """Parse ``dd/mm`` using the year from the statement period."""
    if period is None:
        return None

    match = _DAY_MONTH.fullmatch(value.strip())
    if match is None:
        return None

    day_text, month_text = match.groups()
    year = resolve_year(int(month_text), period)
    return parse_date(f"{day_text}/{month_text}/{year:04d}")


def _dates_in(text: str) -> list[date]:
    dates: list[date] = []
    for match in _DATE_CANDIDATE.finditer(text):
        parsed = parse_date(match.group(0))
        if parsed is not None:
            dates.append(parsed)
    return dates


def _year_in(text: str) -> int | None:
    years = {int(match) for match in _YEAR_PATTERN.findall(text)}
    return next(iter(years)) if len(years) == 1 else None
