"""Request-scoped logging: request IDs, and one line per request.

The request ID lives in a ``ContextVar`` so every layer can attach it to a log
record without passing it through function arguments. Development and test runs
use a readable text format; production emits one JSON object per line.

Request lines carry the method, path, status, and duration only. Query strings,
headers, bodies, filenames, and statement content must never be logged.
"""

import json
import logging
import re
import time
import uuid
from contextvars import ContextVar
from datetime import UTC, datetime
from typing import Any

from flask import Flask, Response, g, request

from app.config import Settings

REQUEST_ID_HEADER = "X-Request-ID"

# A caller-supplied request ID is accepted only when it is short and made of
# characters that are safe to echo back in a header and a log line.
_REQUEST_ID_PATTERN = re.compile(r"[A-Za-z0-9._-]{1,64}")

_REQUEST_FIELDS = ("method", "path", "status", "duration_ms")

_LOG_LEVELS: dict[str, int] = {
    "DEBUG": logging.DEBUG,
    "INFO": logging.INFO,
    "WARNING": logging.WARNING,
    "ERROR": logging.ERROR,
    "CRITICAL": logging.CRITICAL,
}

# Marker attribute that lets repeated app creation replace its own handler
# instead of stacking duplicates on the root logger.
_HANDLER_MARKER = "_bank_statement_parser_handler"

_request_id: ContextVar[str] = ContextVar("request_id", default="-")

_request_logger = logging.getLogger("app.request")


def get_request_id() -> str:
    """Return the current request ID, or ``"-"`` outside a request."""
    return _request_id.get()


def set_request_id(value: str) -> None:
    """Set the request ID for the current context."""
    _request_id.set(value)


class RequestIdFilter(logging.Filter):
    """Attach the current request ID to every record that passes through."""

    def filter(self, record: logging.LogRecord) -> bool:
        record.request_id = get_request_id()
        return True


def _append_request_fields(record: logging.LogRecord, line: str) -> str:
    parts = [f"request_id={getattr(record, 'request_id', '-')}"]
    for name in _REQUEST_FIELDS:
        value = getattr(record, name, None)
        if value is not None:
            parts.append(f"{name}={value}")
    return f"{line} {' '.join(parts)}"


class TextFormatter(logging.Formatter):
    """Readable single-line format for development and test runs."""

    def format(self, record: logging.LogRecord) -> str:
        return _append_request_fields(record, super().format(record))


class JsonFormatter(logging.Formatter):
    """One JSON object per line, for production log collectors."""

    def format(self, record: logging.LogRecord) -> str:
        payload: dict[str, Any] = {
            "timestamp": datetime.fromtimestamp(record.created, tz=UTC).isoformat(),
            "level": record.levelname,
            "logger": record.name,
            "message": record.getMessage(),
            "request_id": getattr(record, "request_id", "-"),
        }
        for name in _REQUEST_FIELDS:
            value = getattr(record, name, None)
            if value is not None:
                payload[name] = value
        if record.exc_info is not None:
            payload["exception"] = self.formatException(record.exc_info)
        return json.dumps(payload)


def configure_logging(settings: Settings) -> None:
    """Configure the root logger for the selected environment."""
    root = logging.getLogger()
    root.setLevel(_LOG_LEVELS.get(settings.log_level.upper(), logging.INFO))

    if settings.env == "production":
        formatter: logging.Formatter = JsonFormatter()
    else:
        formatter = TextFormatter("%(asctime)s %(levelname)s %(name)s %(message)s")

    handler = logging.StreamHandler()
    handler.setFormatter(formatter)
    handler.addFilter(RequestIdFilter())
    setattr(handler, _HANDLER_MARKER, True)

    for existing in list(root.handlers):
        if getattr(existing, _HANDLER_MARKER, False):
            root.removeHandler(existing)
    root.addHandler(handler)


def _request_started_at() -> float | None:
    value: object = getattr(g, "request_started_at", None)
    return value if isinstance(value, float) else None


def init_request_context(app: Flask) -> None:
    """Register request ID handling and the single request log line."""

    @app.before_request
    def _assign_request_id() -> None:
        candidate = request.headers.get(REQUEST_ID_HEADER, "")
        if _REQUEST_ID_PATTERN.fullmatch(candidate):
            set_request_id(candidate)
        else:
            set_request_id(str(uuid.uuid4()))
        g.request_started_at = time.perf_counter()

    @app.after_request
    def _log_request(response: Response) -> Response:
        started_at = _request_started_at()
        duration_ms: float | None = None
        if started_at is not None:
            duration_ms = round((time.perf_counter() - started_at) * 1000, 2)

        _request_logger.info(
            "request",
            extra={
                "request_id": get_request_id(),
                "method": request.method,
                "path": request.path,
                "status": response.status_code,
                "duration_ms": duration_ms,
            },
        )
        response.headers[REQUEST_ID_HEADER] = get_request_id()
        return response

    @app.teardown_request
    def _clear_request_id(_exception: BaseException | None = None) -> None:
        set_request_id("-")
