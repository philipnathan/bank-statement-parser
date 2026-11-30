"""Statement parsing endpoint and JSON serialization.

The route reads the form, validates the request shape, calls the conversion
service, and shapes the response. PDF work, temporary files, and parser selection
stay in the service.
"""

from datetime import date
from decimal import Decimal
from typing import BinaryIO, cast

from flask import Blueprint, Response, current_app, jsonify, request

from app.api.errors import APIError
from app.config import Settings
from app.domain.models import ParseResult, Transaction
from app.logging import get_request_id
from app.services.conversion import ConversionService

statements_bp = Blueprint("statements", __name__, url_prefix="/api/v1")


@statements_bp.post("/statements/parse")
def parse_statement() -> Response:
    """Parse one uploaded statement into the documented JSON shape."""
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

    settings: Settings = current_app.extensions["settings"]
    service = ConversionService.from_settings(settings)
    result = service.parse(cast(BinaryIO, upload.stream), bank=bank)
    return jsonify(_serialize_result(result))


def _serialize_result(result: ParseResult) -> dict[str, object]:
    return {
        "request_id": get_request_id(),
        "bank": result.bank,
        "metadata": dict(result.metadata),
        "opening_balance": _money(result.opening_balance),
        "closing_balance": _money(result.closing_balance),
        "transactions": [_serialize_transaction(row) for row in result.transactions],
        "warnings": list(result.warnings),
    }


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
