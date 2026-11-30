"""Measure parse time and peak memory for one statement PDF.

This is a development tool, not part of the API. It runs the same
``ConversionService.parse`` path as a request and prints only counts, timings,
and process memory. It never prints statement text, account numbers, amounts, or
the input filename.
"""

import argparse
import json
import platform
import resource
import statistics
import sys
import time
from pathlib import Path

# Running a script directly puts ``scripts/`` on sys.path, not the repository
# root, so add the root before importing the application package.
_ROOT = Path(__file__).resolve().parents[1]
if str(_ROOT) not in sys.path:
    sys.path.insert(0, str(_ROOT))

from app.config import Settings  # noqa: E402
from app.domain.errors import DomainError  # noqa: E402
from app.services.conversion import ConversionService  # noqa: E402


def _peak_rss_mb() -> float:
    """Return this process's peak resident memory in megabytes.

    ``ru_maxrss`` is bytes on macOS and kilobytes on Linux.
    """
    value = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
    divisor = 1024 * 1024 if sys.platform == "darwin" else 1024
    return round(value / divisor, 1)


def _measure(pdf: Path, bank: str, repeat: int) -> dict[str, object]:
    service = ConversionService.from_settings(Settings())
    durations: list[float] = []
    pages: int | None = None
    rows = 0

    for _ in range(repeat):
        started = time.perf_counter()
        with pdf.open("rb") as stream:
            result = service.parse(stream, bank=bank)
        durations.append((time.perf_counter() - started) * 1000)
        rows = len(result.transactions)
        reported_pages = result.metadata.get("pages")
        if isinstance(reported_pages, int):
            pages = reported_pages

    return {
        "bank": bank.upper(),
        "pages": pages,
        "transactions": rows,
        "runs": repeat,
        "min_ms": round(min(durations), 1),
        "median_ms": round(statistics.median(durations), 1),
        "max_ms": round(max(durations), 1),
        "peak_rss_mb": _peak_rss_mb(),
        "python": platform.python_version(),
        "platform": platform.platform(),
    }


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(
        description="Measure parse time and peak RSS for one statement PDF.",
    )
    parser.add_argument("pdf", type=Path, help="Path to the statement PDF.")
    parser.add_argument("--bank", required=True, help="Stable bank code or alias.")
    parser.add_argument(
        "--repeat",
        type=int,
        default=3,
        help="Number of runs; the median is reported (default: 3).",
    )
    args = parser.parse_args(argv)

    if args.repeat < 1:
        parser.error("--repeat must be at least 1")
    if not args.pdf.is_file():
        parser.error("the statement path is not a file")

    try:
        report = _measure(args.pdf, args.bank, args.repeat)
    except DomainError as exc:
        print(json.dumps({"error": type(exc).__name__}), file=sys.stderr)
        return 1

    print(json.dumps(report, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
