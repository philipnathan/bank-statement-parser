"""Error envelope and HTTP error handlers.

Every error response uses the same shape:

    {"error": {"code": "...", "message": "...", "details": {...}}}

A client never sees a stack trace, a file path, or a library exception message.
"""

from collections.abc import Mapping
from typing import Any

from flask import Flask, Response, jsonify
from werkzeug.exceptions import HTTPException

from app.domain.errors import (
    DomainError,
    InvalidPDF,
    NoTransactions,
    OcrUnavailable,
    ParseFailed,
    TooManyPages,
    UnsupportedBank,
)
from app.services.banks import supported_bank_codes

_DOMAIN_ERROR_RESPONSES: dict[type[DomainError], tuple[int, str]] = {
    UnsupportedBank: (400, "unsupported_bank"),
    InvalidPDF: (422, "invalid_pdf"),
    TooManyPages: (422, "too_many_pages"),
    ParseFailed: (422, "parse_failed"),
    NoTransactions: (422, "no_transactions"),
    OcrUnavailable: (503, "ocr_unavailable"),
}


class APIError(Exception):
    """An expected failure that maps directly to the error envelope."""

    def __init__(
        self,
        code: str,
        message: str,
        status_code: int = 400,
        details: Mapping[str, Any] | None = None,
    ) -> None:
        super().__init__(message)
        self.code = code
        self.message = message
        self.status_code = status_code
        self.details: Mapping[str, Any] = details if details is not None else {}


def error_response(
    code: str,
    message: str,
    status_code: int,
    details: Mapping[str, Any] | None = None,
) -> tuple[Response, int]:
    """Build a JSON error response with the documented envelope."""
    payload = {
        "error": {
            "code": code,
            "message": message,
            "details": dict(details) if details is not None else {},
        }
    }
    return jsonify(payload), status_code


def register_error_handlers(app: Flask) -> None:
    """Register handlers for API errors and the common HTTP failures."""

    @app.errorhandler(APIError)
    def _handle_api_error(error: APIError) -> tuple[Response, int]:
        return error_response(error.code, error.message, error.status_code, error.details)

    @app.errorhandler(DomainError)
    def _handle_domain_error(error: DomainError) -> tuple[Response, int]:
        status_code, code = _DOMAIN_ERROR_RESPONSES.get(type(error), (422, "parse_failed"))
        details: Mapping[str, Any] = {}
        if isinstance(error, UnsupportedBank):
            details = {"supported": supported_bank_codes()}
        return error_response(code, error.default_message, status_code, details)

    @app.errorhandler(404)
    def _handle_not_found(_error: HTTPException) -> tuple[Response, int]:
        return error_response("not_found", "The requested resource was not found.", 404)

    @app.errorhandler(405)
    def _handle_method_not_allowed(_error: HTTPException) -> tuple[Response, int]:
        return error_response(
            "method_not_allowed",
            "The method is not allowed for the requested URL.",
            405,
        )

    @app.errorhandler(413)
    def _handle_file_too_large(_error: HTTPException) -> tuple[Response, int]:
        return error_response("file_too_large", "The uploaded file is too large.", 413)

    @app.errorhandler(415)
    def _handle_unsupported_media_type(_error: HTTPException) -> tuple[Response, int]:
        return error_response(
            "unsupported_media_type",
            "The request must be multipart/form-data containing a PDF.",
            415,
        )

    @app.errorhandler(500)
    def _handle_internal_error(error: HTTPException) -> tuple[Response, int]:
        # Flask attaches the caught exception to InternalServerError; logging it
        # preserves the original traceback instead of Flask's wrapper exception.
        original = getattr(error, "original_exception", None)
        cause = original if isinstance(original, BaseException) else error
        app.logger.error("unhandled_exception", exc_info=cause)
        return error_response("internal_error", "An unexpected error occurred.", 500)
