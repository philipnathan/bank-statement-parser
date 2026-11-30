# bank-statement-parser

A Flask API that turns Indonesian bank statement PDFs (*rekening koran*) into
structured transaction data: JSON for programs, an Excel workbook for people.

The parsing knowledge comes from a desktop tool that already understands the
bank-specific page layouts. This project keeps that knowledge, removes the
desktop UI, and exposes it over HTTP so it can be tested, automated, and called
by other programs.

## Status

Early development. The repository provides the project skeleton and all eleven
text-based bank parsers:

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

The parsers are exposed through `GET /api/v1/banks` and
`POST /api/v1/statements/parse`; Excel export and delivery arrive in M6. JTRUST
renders pages with `pypdfium2` and reads them with Tesseract; when Tesseract is
missing, OCR is reported as unavailable and the eleven text formats still work.
Verification against real statements is manual until golden fixtures land.

## Requirements

- Python 3.14 or newer
- [uv](https://docs.astral.sh/uv/) for dependency and virtualenv management
- Tesseract 5.x for the JTRUST OCR parser only; the other formats work without it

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

## OCR

JTRUST is a scanned layout. It is rendered with `pypdfium2` at 2x and read with
Tesseract using `image_to_data`; no thresholding is applied, matching the legacy
tool. The OCR parser is limited to `BSP_MAX_OCR_PAGES` pages.

| Variable | Default | Meaning |
| --- | --- | --- |
| `BSP_TESSERACT_CMD` | empty | Optional path to the Tesseract binary; empty uses `PATH` |
| `BSP_OCR_LANG` | `eng` | Tesseract language data |
| `BSP_MAX_OCR_PAGES` | `20` | Maximum pages OCR will render |

If Tesseract is missing, JTRUST reports OCR as unavailable and the other parsers
are unaffected.

## Endpoints

| Method | Path      | Purpose                                   |
| ------ | --------- | ----------------------------------------- |
| `GET`  | `/healthz` | Liveness check; returns `{"status":"ok"}` |
| `GET`  | `/api/v1/banks` | List registered formats and availability |
| `POST` | `/api/v1/statements/parse` | Parse one multipart PDF |

Every response carries an `X-Request-ID` header. A caller may send its own ID; it
is echoed when it is at most 64 characters of `A-Z`, `a-z`, `0-9`, `.`, `_`, or
`-`, and replaced with a generated UUID otherwise.

Parse a statement with `bank` set to a stable code or alias:

```bash
curl -F "bank=BCA" -F "file=@statement.pdf" \
  http://127.0.0.1:5000/api/v1/statements/parse
```

The response contains `request_id`, `bank`, `metadata`, opening/closing balances,
transactions, and non-sensitive warnings. Money is a two-decimal string; dates
are ISO. Errors use one envelope:

```json
{"error": {"code": "invalid_pdf", "message": "...", "details": {}}}
```

The full contract is in `docs/openapi.yaml`.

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

- Uploaded statements are processed from a temporary file and deleted after the
  request. Nothing is persisted.
- Parsers return typed domain objects; no tabular or PDF library objects cross a
  layer boundary.
- Money is handled as `Decimal` internally and serialized as a decimal string.
  Dates are ISO `YYYY-MM-DD`.
- Errors share one envelope:
  `{"error": {"code": "...", "message": "...", "details": {}}}`.

## Development commands

| Command          | What it does                                             |
| ---------------- | -------------------------------------------------------- |
| `make test`      | Run the test suite                                       |
| `make cov`       | Run tests with terminal coverage                         |
| `make lint`      | Lint and check formatting with ruff                       |
| `make format`    | Apply formatting and safe lint fixes                      |
| `make typecheck` | Type-check `app/` with mypy in strict mode                |
| `make check`     | Lint, typecheck, and test                                 |
| `make clean`     | Remove caches, coverage data, and build output            |

## Roadmap

1. Domain models, parser protocol, registry, and shared money/date helpers.
2. Text-based bank parsers. All eleven formats are ported (BCA, BNI, BPJS, CIMB,
   CIMB_V2, OCTOBIZ, PERMATA, PERMATA_NEW, MANDIRI, MANDIRI_V2, MEGA); fixtures
   and golden tests follow.
3. OCR support for JTRUST via `pypdfium2` and Tesseract. Implemented; accuracy
   still needs verification with a real scanned sample.
4. HTTP endpoints for listing banks and parsing statements. Implemented; Excel
   conversion and delivery follow.
5. Docker image, measurements, and a complete README.

## Privacy

Bank statements contain personal financial data. This service does not keep them:
uploads live in a per-request temporary directory and are removed in a `finally`
block on every path, including errors. Logs record the request ID, bank code,
file size, page count, duration, and outcome, but never file contents, account
numbers, names, or transaction descriptions. Use synthetic or anonymized
statements for development and tests; never commit a real statement.
