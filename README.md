# bank-statement-parser

A Flask API that turns Indonesian bank statement PDFs (*rekening koran*) into
structured transaction data: JSON for programs, an Excel workbook for people.

The parsing knowledge comes from a desktop tool that already understands the
bank-specific page layouts. This project keeps that knowledge, removes the
desktop UI, and exposes it over HTTP so it can be tested, automated, and called
by other programs.

## Problem

Converting a statement is manual today: open the desktop app, pick a PDF, click a
bank button, and download a spreadsheet. That works for one person on one
machine, but it cannot be called by another program, tested in CI, or used from a
web frontend.

This service accepts a PDF plus a bank code and returns normalized transactions.
It is synchronous, keeps no files, and never logs statement content.

## Supported formats

| Code | Format |
| --- | --- |
| `BCA` | Bank Central Asia |
| `BNI` | Bank Negara Indonesia |
| `BPJS` | BPJS Kesehatan |
| `CIMB` | Bank CIMB Niaga |
| `CIMB_V2` | Bank CIMB Niaga, newer layout (`CIMB V2` alias) |
| `OCTOBIZ` | Octobiz (`OCTO` alias) |
| `PERMATA` | Bank Permata |
| `PERMATA_NEW` | Bank Permata, newer layout (`NEW_PERMATA_1` alias) |
| `MANDIRI` | Bank Mandiri |
| `MANDIRI_V2` | Bank Mandiri, newer layout (`MANDIRI V2` alias) |
| `MEGA` | Bank Mega |
| `JTRUST` | J Trust Bank, scanned (OCR; requires Tesseract) |

All twelve formats are implemented. Golden fixtures and automated accuracy checks
against real layouts are still deferred; the owner verifies parsers manually with
sample statements.

## Architecture

```text
HTTP request
    |
    v
app/api          routes, request validation, error envelopes
    |
    v
app/services     orchestration: resolve bank, parse, export, clean up
    |
    v
app/parsers      one module per bank format (PDF extraction)
app/exporters    Excel generation
    |
    v
app/domain       typed models and domain errors (standard library only)
```

Rules that keep the layers independent:

- Routes do HTTP only; they never parse a PDF or write a workbook.
- Services own temporary files, parser selection, export, and cleanup. They never
  import Flask.
- Parsers return typed `ParseResult` objects; no pandas or PDF library object
  crosses a boundary.
- `app/domain` imports only the standard library.
- The registry is an explicit dictionary. A bank is never imported from user
  input.

## Requirements

- Python 3.14 or newer
- [uv](https://docs.astral.sh/uv/) for dependency and virtualenv management
- Tesseract 5.x for the JTRUST OCR parser only; the other formats work without it
- Docker is optional, for the container path

## Quickstart

```bash
make venv       # create the project-local .venv with Python 3.14
make install    # install runtime and development dependencies
make run        # start the Flask development server on 127.0.0.1:5000
```

In another terminal:

```bash
curl http://127.0.0.1:5000/healthz
# {"status":"ok"}
```

`uv run ...` uses `.venv` automatically, so activation is optional. To work with
the interpreter directly:

```bash
source .venv/bin/activate
python -c "import flask; print(flask.__version__)"
```

Configuration is read from environment variables prefixed `BSP_`. Copy
`.env.example` to `.env` for local development; `.env` is git-ignored.

### Docker

```bash
make docker-build
make docker-run
# or: docker run --rm -p 8000:8000 bank-statement-parser:local
```

The image runs as a non-root user and includes Tesseract so JTRUST works out of
the box. It contains no tests, fixtures, PDFs, or `.env` file. The container
starts gunicorn with two workers, a 180-second worker timeout, and no access log
(the app already emits one request line).

```bash
curl http://127.0.0.1:8000/healthz
```

## Configuration

| Variable | Default | Meaning |
| --- | --- | --- |
| `BSP_ENV` | `development` | `development`, `test`, or `production` |
| `BSP_DEBUG` | `false` | Flask debug mode; rejected when `BSP_ENV=production` |
| `BSP_HOST` | `127.0.0.1` | Development bind address (not used by gunicorn) |
| `BSP_PORT` | `5000` | Development port (not used by gunicorn) |
| `BSP_MAX_UPLOAD_MB` | `10` | Maximum upload size |
| `BSP_MAX_PAGES` | `200` | Maximum pages for text parsers |
| `BSP_MAX_OCR_PAGES` | `20` | Maximum pages for OCR parsers |
| `BSP_TESSERACT_CMD` | empty | Optional explicit Tesseract binary |
| `BSP_OCR_LANG` | `eng` | Tesseract language; `ind+eng` if installed |
| `BSP_LOG_LEVEL` | `INFO` | Log level |
| `BSP_CORS_ORIGINS` | empty | Comma-separated origins; empty disables CORS |
| `BSP_EXCEL_SHEET_NAME` | `Transactions` | Main sheet name (1-31 characters, no `[]:*?/\`) |

## Endpoints

| Method | Path | Purpose |
| --- | --- | --- |
| `GET` | `/healthz` | Liveness check; returns `{"status":"ok"}` |
| `GET` | `/api/v1/banks` | List registered formats and availability |
| `POST` | `/api/v1/statements/parse` | Parse one multipart PDF to JSON |
| `POST` | `/api/v1/statements/convert` | Convert one multipart PDF to `.xlsx` |

Every response carries an `X-Request-ID` header. A caller may send its own ID; it
is echoed when it is at most 64 characters of `A-Z`, `a-z`, `0-9`, `.`, `_`, or
`-`, and replaced with a generated UUID otherwise.

### List banks

```bash
curl http://127.0.0.1:5000/api/v1/banks
```

`available` is `false` for an OCR format when Tesseract is missing.

### Parse to JSON

```bash
curl -F "bank=BCA" -F "file=@statement.pdf" \
  http://127.0.0.1:5000/api/v1/statements/parse
```

The response contains `request_id`, `bank`, `metadata`, opening/closing balances,
transactions, and non-sensitive warnings. Money is a two-decimal string; dates
are ISO `YYYY-MM-DD`.

### Convert to Excel

```bash
curl -F "bank=BCA" -F "file=@statement.pdf" \
  -o statement.xlsx \
  http://127.0.0.1:5000/api/v1/statements/convert
```

The response is an `.xlsx` attachment with a generated name such as
`statement-BCA-20261130-120000.xlsx`. The uploaded filename is never echoed.

Errors use one envelope:

```json
{"error": {"code": "invalid_pdf", "message": "...", "details": {}}}
```

The full contract is in `docs/openapi.yaml`.

## Excel workbook

The workbook has two sheets:

- `Transactions` (renamed by `BSP_EXCEL_SHEET_NAME`): one row per transaction
  with `page`, `posting_date`, `effective_date`, `description`, `branch`,
  `reference`, `debit`, `credit`, and `balance`. The header is bold and frozen,
  the used range has an auto-filter, dates use `yyyy-mm-dd`, and money uses
  `#,##0.00`.
- `Metadata`: bank, pages, parser version, duration, opening/closing balance, and
  warnings.

Missing values are blank cells, never `0` or `"None"`. Any text that starts with
`=`, `+`, `-`, `@`, a tab, or a carriage return is written as a string, so
statement text cannot execute as a formula when the file is opened.

## Adding a parser

1. Create `app/parsers/<bank>.py` with `code`, `display_name`, `aliases`,
   `engine`, and `parse(pdf_path: Path) -> ParseResult`.
2. Keep the layout knowledge in that module: column boundaries, continuation
   rules, and balance detection. Return typed `Transaction` objects; never a
   DataFrame or a PDF library object.
3. Add one entry to `PARSERS` in `app/parsers/registry.py` and any legacy alias to
   `ALIASES`. There is no dynamic import from user input.
4. Add a synthetic or anonymized fixture under `tests/fixtures/<bank>/` and an
   expected JSON file, then a golden test. Fixtures are owner-deferred today, but
   the layout is ready for them.
5. Update the supported-formats table and the parser's warnings. Never log or
   commit statement content.

## Testing and verification

```bash
make test        # pytest
make cov         # coverage
make check       # ruff, mypy, pytest
```

The suite runs without network access and without real bank data. OCR tests are
opt-in with `pytest -m ocr` and are skipped when Tesseract is absent.

## Measurements

Parse time and memory depend on the statement and the machine. Measure one
statement with:

```bash
make measure BANK=BCA PDF=path/to/statement.pdf
# or: uv run python scripts/measure.py --bank BCA --repeat 3 path/to/statement.pdf
```

The command prints bank, page count, transaction count, min/median/max wall time,
peak RSS, Python version, and platform. It never prints statement content or the
filename. Run it on a representative text statement and on a scanned JTRUST
statement, then record the results here.

| Case | Pages | Rows | Median parse | Peak RSS | Machine |
| --- | --- | --- | --- | --- | --- |
| Text statement | pending owner sample | | | | |
| OCR statement (JTRUST) | pending owner sample | | | | |

PRD targets, not guarantees: a text statement up to 50 pages under 5 seconds at
p95, an OCR statement up to 10 pages under 60 seconds, and a 50-page text
statement under 512 MB RSS.

## Deployment notes

- Gunicorn is the production server. Parsing is CPU- and memory-heavy, so the
  container starts with two workers instead of the usual 2x-CPU rule. Raise
  `--workers` only when the host has memory to spare.
- `--timeout 180` bounds a single worker. When it fires, gunicorn terminates the
  worker and the client sees a closed connection or a proxy error; the app does
  not return a JSON `504`. A reverse proxy can map that to `504 parse_timeout`.
- No authentication, rate limiting, or public demo is included. A public
  deployment needs a separate decision and an ADR.
- CSV export is not part of the MVP.

## Privacy

Bank statements contain personal financial data. This service does not keep them:
uploads live in a per-request temporary directory and are removed in a `finally`
block on every path, including errors. Logs record the request ID, bank code,
file size, page count, duration, and outcome, but never file contents, account
numbers, names, original filenames, or transaction descriptions. Use synthetic or
anonymized statements for development and tests; never commit a real statement.

## Limitations

- Golden fixtures and automated layout-variant coverage are deferred; parsers are
  verified manually by the owner.
- The OCR path needs Tesseract and is slower; `BSP_MAX_OCR_PAGES` bounds it.
- The API is synchronous. There is no queue, database, UI, bank auto-detection, or
  authentication.
- Excel is the only download format.
