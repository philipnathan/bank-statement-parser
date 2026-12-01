# bank-statement-parser

A Flask API that turns Indonesian bank statement PDFs (*rekening koran*) into
structured transaction data: JSON for programs, an Excel workbook for people.

The layout rules were worked out from the statement samples the accountant
provided; the author's earlier desktop prototype was the first version of those
rules. This repository is the HTTP rewrite: no desktop UI, no installer, and no
third-party bank parser.

## Contents

- [Problem](#problem)
- [Supported bank codes](#supported-bank-codes)
  - [Which code should I use?](#which-code-should-i-use)
  - [Source columns per layout](#source-columns-per-layout)
  - [Telling the variants apart](#telling-the-variants-apart)
- [How parsing works](#how-parsing-works)
  - [Text layer vs OCR](#text-layer-vs-ocr)
  - [Table detection vs coordinates](#table-detection-vs-coordinates)
  - [Parser method by bank](#parser-method-by-bank)
  - [Why the layout is sample-specific](#why-the-layout-is-sample-specific)
- [Architecture](#architecture)
- [Requirements](#requirements)
- [Quickstart](#quickstart)
  - [Docker](#docker)
- [Configuration](#configuration)
- [Endpoints](#endpoints)
  - [List banks](#list-banks)
  - [Parse to JSON](#parse-to-json)
  - [Convert to Excel](#convert-to-excel)
  - [Using Postman](#using-postman)
  - [Common error responses](#common-error-responses)
- [Excel workbook](#excel-workbook)
- [Adding a parser](#adding-a-parser)
- [Testing and verification](#testing-and-verification)
- [Measurements](#measurements)
- [Deployment notes](#deployment-notes)
- [Privacy](#privacy)
- [Limitations](#limitations)

## Problem

An accountant was spending hours opening each statement, finding every
transaction, and retyping it into a spreadsheet. The work is repetitive, easy to
get wrong, and grows with every account and month. The statements come directly
from the bank's official download; some have a text layer, and some are scans.

This project was built at that accountant's request. It automates the row-copying
step: the accountant uploads one statement PDF, chooses the bank code, and gets
the transactions as JSON or an Excel workbook to review. It is a small, focused
tool for one workflow, not a general accounting platform. It is synchronous,
keeps no files, and never logs statement content.

## Supported bank codes

Send the `bank` field using one of these stable codes. The code selects the
parser; it does not read the bank name from the PDF.

| Code | Bank / layout | Aliases | Engine |
| --- | --- | --- | --- |
| `BCA` | Bank Central Asia | — | text |
| `BNI` | Bank Negara Indonesia | — | text |
| `BPJS` | BPJS Kesehatan | — | text |
| `CIMB` | Bank CIMB Niaga, older layout | — | text |
| `CIMB_V2` | Bank CIMB Niaga, newer layout | `CIMB V2` | text |
| `OCTOBIZ` | Octobiz | `OCTO` | text |
| `PERMATA` | Bank Permata, older layout | — | text |
| `PERMATA_V2` | Bank Permata, newer layout | `PERMATA V2` | text |
| `MANDIRI` | Bank Mandiri, older layout | — | text |
| `MANDIRI_V2` | Bank Mandiri, newer layout | `MANDIRI V2` | text |
| `MEGA` | Bank Mega | — | text |
| `JTRUST` | J Trust Bank, scanned statement | — | OCR |

All twelve formats are implemented. `PERMATA_V2` is the canonical code for the
newer Permata layout; `PERMATA V2` is accepted as its alias.

Automated golden tests are not included because they would need statement data,
and real statements are private and cannot be uploaded to GitHub. An anonymized
or synthetic fixture can be added later; until then parser accuracy is checked
manually with private samples.

### Which code should I use?

1. Call `GET /api/v1/banks` to see the exact codes and aliases the running server
   accepts. This is the source of truth if a future parser is added.
2. The value is case-insensitive. Spaces and hyphens are normalized, so
   `CIMB V2`, `cimb-v2`, and `CIMB_V2` all select the same parser.
3. Start with the older code (`CIMB`, `MANDIRI`, `PERMATA`). If it returns
   `parse_failed` or `no_transactions`, try the newer variant
   (`CIMB_V2`, `MANDIRI_V2`, `PERMATA_V2`). The API does **not** auto-detect the
   layout. The source-column table below shows how to tell the layouts apart.
4. Use `JTRUST` only for a scanned statement. It needs Tesseract; the eleven text
   formats do not.
5. The bank code must match the statement's layout, not just the bank's name. A
   wrong code usually returns `422 parse_failed` or `422 no_transactions`; an
   unknown code returns `400 unsupported_bank`.

Examples of valid values:

```text
BCA
BNI
CIMB_V2
cimb v2
PERMATA_V2
PERMATA V2
MANDIRI V2
OCTO
JTRUST
```

### Source columns per layout

This table comes from the parser code. Open the statement and compare its
transaction-table header and column order with the rows below; that is usually
enough to pick the code. The JSON includes `table` with the legacy column names
and rows for every format. Layouts that map cleanly also include `transactions`
for the unified fields. Not every source column becomes a unified field; the
table preserves the ones that do not.

| Code | Source columns, left to right | Mapping and recognition |
| --- | --- | --- |
| `BCA` | `date`, `description`, `branch`, `mutation`, `balance` | `mutation` ending in `DB` is a debit; otherwise it is a credit. Dates are `dd/mm`; the year comes from the statement period. A `SALDO AKHIR` row becomes a balance-only row. |
| `BNI` | `Posting Date`, `Effective Date`, `Branch`, `Journal`, `Transaction Description`, `Amount`, `DB/CR`, `Balance` | `Journal` becomes `reference`; `DB/CR` decides debit or credit. Continuation rows are stitched into the previous transaction; rows with `Ledger Balance` are ignored. |
| `BPJS` | Header-driven. Recognized names: `Tanggal`/`Tgl`/`Date`, `Keterangan`/`Uraian`/`Description`/`Nama Peserta`, `Debit`/`Debet`/`Potongan`/`Pengeluaran`, `Credit`/`Kredit`/`Pemasukan`/`Pembayaran`, `Saldo`/`Balance`, `Cabang`/`Branch`, `Referensi`/`Reference` | Columns are located by header name, not fixed positions. A date column and at least one debit/credit column are required. |
| `CIMB` | `no`, `post_date`, `eff_date`, `cheque_no`, `description`, `debit`, `credit`, `balance`, `transaction`, `ref_no` | `ref_no` (or `cheque_no`) becomes `reference`. `no` and `transaction` are not mapped. Output order is reversed. |
| `CIMB_V2` | `Tgl. Txn` (`post_date`), `Tgl. Valuta` (`eff_date`), `Uraian Transaksi`, `No. Cek/BG`, `Debet`, `Kredit`, `Saldo` | Starts at the `SALDO AWAL` row and stops at `TOTAL`/`SALDO AKHIR`; the opening balance becomes a row. Dates are `dd/mm`; the year comes from the period. |
| `OCTOBIZ` | `Post Date`, `Payment Date`, `Payment Type`, `Other Reference`, `Bank Reference`, `Debit Amount`, `Credit Amount`, `Balance`, `Description`, `Cheque No`, `Transaction` | `reference` prefers Other Reference, then Bank Reference, then Cheque No. `Payment Type` and `Transaction` are not mapped. |
| `PERMATA` | Header-driven; typical columns: `No.`, `Post Date`, `Value Date`, `Description`, `Debit`, `Credit`, `Balance`, `Branch`, `Reference` | Keeps rows whose `No.` is sequential and merges the last two cells. Needs a posting-date header and at least one debit/credit column. An exact `Credit` header wins over `Credit Balance`. |
| `PERMATA_V2` | `transaction date`, `value date`, `reference no.`, `description`, `amount` (or a `Page ...` marker in the last column) | A leading `-` on `amount` means debit; otherwise credit. `Opening Balance` and `Closing Balance` rows become `SALDO AWAL`/closing rows. Output is reversed. |
| `MANDIRI` | `Posting Date`, `Effective Date`, `Bank Reference`, `Customer Reference`, `Remark Transaction Description`, `By Order of Account / ID`, `Amount` | A trailing `-` on `Amount` means debit; otherwise credit. Balance is computed from `Opening Ledger Balance`; a `SALDO AWAL` row is added. |
| `MANDIRI_V2` | `Posting Date`, `Remark`, `Reference No.`, `Debit`, `Credit`, `Balance` | `0.00` means the debit or credit cell is absent. A `SALDO AWAL` row is added. Dates use `dd MMM yyyy,`. |
| `MEGA` | `transaction date`, `posting date`, `branch`, `reference_no`, `description`, `debit`, `credit`, `balance` | `transaction date` becomes `effective_date`; `posting date` becomes `posting_date`. Output is reversed. |
| `JTRUST` | `Date` (with a separate OCR time row), `Reference Number`, `Description`, `Debit`, `Credit`, `Balance` | OCR only. The time value is dropped because the model stores a date. Amounts may carry `Rp.` and use dot thousands/comma decimals. |

### Telling the variants apart

- **CIMB older vs `CIMB_V2`.** The older layout starts with a numeric `no` column
  and has ten columns including `cheque_no`, `transaction`, and `ref_no`. The
  newer layout starts with `Tgl. Txn` and `Tgl. Valuta`, has seven columns, and
  contains a `SALDO AWAL` row.
- **MANDIRI older vs `MANDIRI_V2`.** The older layout has separate
  `Bank Reference` and `Customer Reference` columns plus one signed `Amount`
  column (trailing `-` means debit). The newer layout has separate `Debit`,
  `Credit`, and `Balance` columns.
- **PERMATA older vs `PERMATA_V2`.** The older layout is a bordered table headed
  by `No.` and `Post Date`, with sequential row numbers. The newer layout has
  `transaction date`, `value date`, `reference no.`, `description`, and `amount`,
  plus `Opening Balance`/`Closing Balance` rows.
- **Everything else has one layout.** `BCA`, `BNI`, `BPJS`, `OCTOBIZ`, `MEGA`, and
  `JTRUST` do not have a `_V2` variant.

If the header names and column order do not match any row, the PDF is not one of
the supported layouts. The API deliberately does not guess.

## How parsing works

Each bank and version has its own parser, tuned to the PDF sample it was built
from. Two independent choices decide how a row is read:

- **Where the text comes from:** the PDF's embedded text layer, or OCR.
- **How columns are found:** `pdfplumber`'s table finder, or fixed X coordinates.

`GET /api/v1/banks` exposes the first choice as `engine`; the second is internal
to each parser. The client always chooses the parser with `bank`; the API does not
auto-detect the layout or the engine.

```text
PDF
 ├─ text layer available?
 │   ├─ table borders are reliable
 │   │   └─ pdfplumber find_table(lines)
 │   ├─ borders are missing or unreliable
 │   │   └─ pdfplumber find_table(explicit vertical lines)
 │   └─ no usable table
 │       └─ pdfplumber extract_words + fixed X bands
 └─ scanned image
     └─ pypdfium2 render → Tesseract image_to_data → word boxes + X/Y bands
```

This is a map of parser techniques, not a runtime decision tree. The requested
bank code selects the parser and therefore the path.

### Text layer vs OCR

| Engine | Source | Parsers | Requirements |
| --- | --- | --- | --- |
| `text` | PDF embedded text layer via `pdfplumber` | all except `JTRUST` | none |
| `ocr` | rendered page via `pypdfium2`, read by Tesseract | `JTRUST` | Tesseract installed |

A text PDF sent to `JTRUST` and a scanned PDF sent to a text parser are both
client mistakes; they usually end as `422 parse_failed` or `422 no_transactions`.
`GET /api/v1/banks` reports `engine` and `available`. `available` is false for
`JTRUST` when Tesseract is missing, and requesting it returns
`503 ocr_unavailable`.

A practical check: open the PDF and try to select text. If text is selectable, it
is probably a text-layer PDF. If the page is only an image, it is a scan and
needs OCR. This is a heuristic, not a guarantee; always use the bank code that
matches the statement.

### Table detection vs coordinates

Both text strategies use `pdfplumber`; they differ in how columns are discovered.

- **Drawn table lines.** `find_table(vertical_strategy="lines",
  horizontal_strategy="lines")` uses the table borders drawn in the PDF. Used by
  `BNI`, `BPJS`, and `PERMATA`.
- **Explicit vertical lines.** `find_table(vertical_strategy="explicit",
  explicit_vertical_lines=[...], horizontal_strategy="text")` uses known X
  positions because the borders are missing or unreliable. Used by `BCA` and
  `PERMATA_V2`.
- **Word coordinates.** `extract_words()` returns each word's `x0`, `x1`, and
  `top`. The parser assigns each word to a fixed X band, groups words by Y, and
  reads the resulting rows. Used by `CIMB`, `CIMB_V2`, `OCTOBIZ`, `MANDIRI`,
  `MANDIRI_V2`, and `MEGA`.
- **OCR coordinates.** The scanned parser renders the page, asks Tesseract for
  word boxes, then groups those boxes by X/Y. Used by `JTRUST`.

The table finder is rule-based, not machine learning. It is more robust when the
PDF draws real borders. Coordinate bands are precise for the sample layout but
break when the bank changes column positions.

### Parser method by bank

| Parser | Engine | Extraction | Geometry |
| --- | --- | --- | --- |
| `BCA` | text | `find_table` | explicit vertical lines + text rows |
| `BNI` | text | `find_table` | drawn table lines |
| `BPJS` | text | `find_tables` | drawn table lines + header mapping |
| `CIMB` | text | `extract_words` | 10 X bands |
| `CIMB_V2` | text | `extract_words` | 7 X bands + top/bottom crop |
| `OCTOBIZ` | text | `extract_words` | 11 X bands |
| `PERMATA` | text | `find_table` | drawn table lines + header mapping |
| `PERMATA_V2` | text | `find_table` | explicit lines + text rows |
| `MANDIRI` | text | `extract_words` | 7 X bands + top/footer crop |
| `MANDIRI_V2` | text | `extract_words` | 6 X bands + top/footer crop |
| `MEGA` | text | `extract_words` | 8 X bands |
| `JTRUST` | ocr | Tesseract `image_to_data` | 6 X bands + 20-point Y tolerance |

### Why the layout is sample-specific

The constants behind these strategies (`COLUMN_EDGES`, `COLUMN_BANDS`,
`COLUMN_BOUNDARIES`, table top/footer positions, and Y tolerance) come from the
samples that were available when the parser was written. The project does not
ship a generic layout engine or bank auto-detection.

Consequences:

- The client must send the right `bank` code; the API never guesses.
- A bank can have more than one layout, which is why `CIMB_V2`, `MANDIRI_V2`, and
  `PERMATA_V2` exist.
- A new layout needs a parser or new geometry constants, plus a sample and a
  fixture before it can be trusted. It is not a configuration change.
- Automated golden fixtures are not committed because real statements contain
  personal financial data. A layout change can therefore break a parser without an
  automated test catching it; the author checks it with private samples.
- When the layout does not match, the parser returns `422 parse_failed` or
  `422 no_transactions`; it does not invent rows.

If a statement does not match any row in the source-column table, it is not one of
the supported layouts.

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
`transactions`, a `table` object with the legacy `columns` and `rows`, and
non-sensitive warnings. Money is a two-decimal string; dates are ISO
`YYYY-MM-DD`.

### Convert to Excel

```bash
curl -F "bank=BCA" -F "file=@statement.pdf" \
  -o statement.xlsx \
  http://127.0.0.1:5000/api/v1/statements/convert
```

The response is an `.xlsx` attachment with a generated name such as
`statement-BCA-20261130-120000.xlsx`. The uploaded filename is never echoed.

### Using Postman

Both statement endpoints receive a file upload as `multipart/form-data`. In
Postman:

1. Set the method to `POST`.
2. Enter the URL, for example
   `http://127.0.0.1:5000/api/v1/statements/parse`.
3. Open **Body** and choose **form-data**.
4. Add exactly two fields:

   | Key | Type | Value |
   | --- | --- | --- |
   | `bank` | Text | a code or alias from the table above, e.g. `BCA` |
   | `file` | **File** | choose the statement PDF |

5. Do not set `Content-Type` manually. Postman adds
   `multipart/form-data; boundary=...` itself; a manual header without a boundary
   causes `415`.
6. Click **Send**. For `/convert`, use the arrow next to **Send** and choose
   **Send and Download** to save the workbook.

`GET /api/v1/banks` and `GET /healthz` use `GET`, not `POST`.

The curl examples use `-F` (send a multipart form field; `@` reads a local file)
and `-o` (write the response to a local file). Those are curl client options, not
API parameters; the server only sees the uploaded bytes and the `bank` field.

### Common error responses

| Status | `error.code` | What to check |
| --- | --- | --- |
| `405` | `method_not_allowed` | Use `POST` for parse/convert; `GET` only for health and banks |
| `415` | `unsupported_media_type` | Use Body → form-data, choose a `.pdf` file, and remove a manual `Content-Type` header |
| `400` | `invalid_request` | Send exactly one `file` and one `bank` |
| `400` | `unsupported_bank` | Use a code or alias from the supported table |
| `422` | `invalid_pdf` | The file is not a readable PDF, or it requires a password |
| `422` | `too_many_pages` | Lower the page count or raise `BSP_MAX_PAGES` / `BSP_MAX_OCR_PAGES` |
| `422` | `parse_failed` | The layout is not recognized; check the bank code or try the `_V2` variant |
| `422` | `no_transactions` | The parser found no rows; usually the wrong bank code |
| `503` | `ocr_unavailable` | `JTRUST` was requested but Tesseract is not installed |

The response body always carries the exact code:

```json
{"error": {"code": "parse_failed", "message": "...", "details": {}}}
```

The server log records the status and request ID only, not the error detail or
statement content. The full contract is in `docs/openapi.yaml`.

## Excel workbook

The workbook has two sheets:

- `Transactions` (renamed by `BSP_EXCEL_SHEET_NAME`): the bank's legacy columns
  and rows, taken from the parser's `table`. For layouts that only have unified
  transaction fields, the sheet falls back to `page`, `posting_date`,
  `effective_date`, `description`, `branch`, `reference`, `debit`, `credit`, and
  `balance`. The header is bold and frozen, the used range has an auto-filter,
  dates use `yyyy-mm-dd`, date-times use `yyyy-mm-dd hh:mm`, and money uses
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
   rules, and balance detection. Return a `ParseResult` with `transactions` for
   the unified fields and/or a `table` for the legacy columns; never a DataFrame
   or a PDF library object.
3. Add one entry to `PARSERS` in `app/parsers/registry.py` and any compatibility
   alias to `ALIASES`. There is no dynamic import from user input.
4. Automated golden tests need an anonymized or synthetic statement. Real
   statements cannot be committed because they contain personal financial data.
   Add a fixture under `tests/fixtures/<bank>/` only when a safe sample exists;
   otherwise verify the parser with a private sample.
5. Update the supported bank codes table and the parser's warnings. Never log or
   commit statement content.

## Testing and verification

```bash
make test        # pytest
make cov         # coverage
make check       # ruff, mypy, pytest
```

The automated suite runs without network access and without real bank data; API
tests use synthetic `%PDF-` bytes and fake parsers. OCR tests are opt-in with
`pytest -m ocr` and are skipped when Tesseract is absent.

Parser accuracy is checked manually with private statements. Real statements
cannot be uploaded to GitHub because they contain personal financial data, so the
repository has no golden fixtures yet.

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
| Text statement | pending a private sample | | | | |
| OCR statement (JTRUST) | pending a private sample | | | | |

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
This is also why the repository does not ship real statement fixtures: they cannot
be uploaded to GitHub.

## Limitations

- Real statements cannot be committed, so there are no golden fixtures yet;
  parser accuracy is checked manually with private samples.
- The OCR path needs Tesseract and is slower; `BSP_MAX_OCR_PAGES` bounds it.
- The API is synchronous. There is no queue, database, UI, bank auto-detection, or
  authentication.
- Excel is the only download format.
