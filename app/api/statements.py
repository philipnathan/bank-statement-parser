"""Statement parsing and conversion endpoints.

The routes read the form, validate the request shape, call the conversion
service, and shape the response. PDF work, temporary files, parser selection,
and workbook writing stay in the service and exporter.
"""

from datetime import date, datetime
from decimal import Decimal
from io import BytesIO
from typing import BinaryIO, cast

from flask import Blueprint, Response, current_app, jsonify, request, send_file

from app.api.errors import APIError
from app.config import Settings
from app.domain.models import ParseResult, Table, Transaction
from app.logging import get_request_id
from app.services.conversion import ConversionService

statements_bp = Blueprint("statements", __name__, url_prefix="/api/v1")


@statements_bp.post("/statements/parse")
def parse_statement() -> Response:
    """Parse one uploaded statement into the documented JSON shape."""
    stream, bank = _read_upload()
    settings: Settings = current_app.extensions["settings"]
    result = ConversionService.from_settings(settings).parse(stream, bank=bank)
    return jsonify(_serialize_result(result))


@statements_bp.post("/statements/convert")
def convert_statement() -> Response:
    """Convert one uploaded statement into an Excel workbook download."""
    stream, bank = _read_upload()
    settings: Settings = current_app.extensions["settings"]
    download = ConversionService.from_settings(settings).convert(stream, bank=bank)
    return send_file(
        BytesIO(download.content),
        mimetype=download.media_type,
        as_attachment=True,
        download_name=download.filename,
    )


def _read_upload() -> tuple[BinaryIO, str]:
    """Validate the multipart request and return the stream and bank value."""
    if request.mimetype != "multipart/form-data":
        raise APIError(
            "unsupported_media_type",
            "The request must be multipart/form-data containing a PDF.",
            415,
        )

    uploads = request.files.getlist("file")
    if len(uploads) != 1 or not uploads[0].filename:
        raise APIError(
            "invalid_request",
            "Exactly one PDF file is required.",
            400,
            {"field": "file"},
        )

    bank = request.form.get("bank", "").strip()
    if not bank:
        raise APIError(
            "invalid_request",
            "A bank code is required.",
            400,
            {"field": "bank"},
        )

    upload = uploads[0]
    filename = upload.filename or ""
    if not filename.lower().endswith(".pdf"):
        raise APIError(
            "unsupported_media_type",
            "The uploaded file must be a PDF.",
            415,
        )

    return cast(BinaryIO, upload.stream), bank


def _serialize_result(result: ParseResult) -> dict[str, object]:
    payload: dict[str, object] = {
        "request_id": get_request_id(),
        "bank": result.bank,
        "metadata": dict(result.metadata),
        "opening_balance": _money(result.opening_balance),
        "closing_balance": _money(result.closing_balance),
        "transactions": [_serialize_transaction(row) for row in result.transactions],
        "warnings": list(result.warnings),
    }
    if result.table is not None:
        payload["table"] = _serialize_table(result.table)
    return payload


def _serialize_table(table: Table) -> dict[str, object]:
    return {
        "columns": [{"name": column.name, "kind": column.kind} for column in table.columns],
        "rows": [[_serialize_cell(value) for value in row] for row in table.rows],
    }


def _serialize_cell(value: str | int | Decimal | date | datetime | None) -> object:
    if isinstance(value, Decimal):
        return f"{value:.2f}"
    if isinstance(value, datetime):
        return value.isoformat()
    if isinstance(value, date):
        return value.isoformat()
    return value


def _serialize_transaction(transaction: Transaction) -> dict[str, object]:
    return {
        "page": transaction.page,
        "posting_date": _date(transaction.posting_date),
        "effective_date": _date(transaction.effective_date),
        "description": transaction.description,
        "debit": _money(transaction.debit),
        "credit": _money(transaction.credit),
        "balance": _money(transaction.balance),
        "branch": transaction.branch,
        "reference": transaction.reference,
    }


def _money(value: Decimal | None) -> str | None:
    return None if value is None else f"{value:.2f}"


def _date(value: date | None) -> str | None:
    return None if value is None else value.isoformat()
