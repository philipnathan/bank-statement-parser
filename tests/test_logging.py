import json
import logging
import uuid
from collections.abc import Iterator

import pytest
from flask.testing import FlaskClient

from app.config import Settings
from app.logging import (
    JsonFormatter,
    RequestIdFilter,
    TextFormatter,
    configure_logging,
    set_request_id,
)


@pytest.fixture(autouse=True)
def _restore_text_logging() -> Iterator[None]:
    """Leave the root logger in the development format after each test."""
    yield
    configure_logging(Settings(_env_file=None, env="test"))


def _application_handler() -> logging.Handler:
    handlers = [
        handler
        for handler in logging.getLogger().handlers
        if getattr(handler, "_bank_statement_parser_handler", False)
    ]
    assert handlers, "the application logging handler is not installed"
    return handlers[-1]


def _record() -> logging.LogRecord:
    return logging.LogRecord(
        name="app.request",
        level=logging.INFO,
        pathname=__file__,
        lineno=1,
        msg="request",
        args=None,
        exc_info=None,
    )


def test_valid_request_id_is_echoed_unchanged(client: FlaskClient) -> None:
    response = client.get("/healthz", headers={"X-Request-ID": "client-request_1"})

    assert response.headers["X-Request-ID"] == "client-request_1"


@pytest.mark.parametrize(
    "value",
    [
        "contains a space",
        "semicolon;value",
        "x" * 65,
        "emoji-\N{GRINNING FACE}",
    ],
)
def test_invalid_request_id_is_replaced_with_a_uuid4(client: FlaskClient, value: str) -> None:
    response = client.get("/healthz", headers={"X-Request-ID": value})

    replacement = response.headers["X-Request-ID"]
    assert replacement != value
    assert uuid.UUID(replacement).version == 4


def test_request_log_line_contains_the_request_fields(
    client: FlaskClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger="app.request"):
        response = client.get("/healthz", headers={"X-Request-ID": "log-line-1"})

    records = [record for record in caplog.records if record.name == "app.request"]
    assert len(records) == 1

    record = records[0]
    assert record.request_id == "log-line-1"
    assert record.method == "GET"
    assert record.path == "/healthz"
    assert record.status == response.status_code
    assert isinstance(record.duration_ms, float)


def test_request_log_line_omits_the_query_string(
    client: FlaskClient,
    caplog: pytest.LogCaptureFixture,
) -> None:
    with caplog.at_level(logging.INFO, logger="app.request"):
        client.get("/healthz?token=sensitive-value")

    records = [record for record in caplog.records if record.name == "app.request"]
    assert len(records) == 1
    assert records[0].path == "/healthz"
    assert "sensitive-value" not in records[0].getMessage()


def test_request_id_filter_reads_the_current_context() -> None:
    record = _record()
    set_request_id("filter-1")

    assert RequestIdFilter().filter(record) is True
    assert record.request_id == "filter-1"


def test_configure_logging_uses_text_in_development() -> None:
    configure_logging(Settings(_env_file=None, env="development"))

    assert isinstance(_application_handler().formatter, TextFormatter)


def test_configure_logging_uses_json_in_production() -> None:
    configure_logging(Settings(_env_file=None, env="production"))

    assert isinstance(_application_handler().formatter, JsonFormatter)


def test_text_formatter_appends_request_fields() -> None:
    record = _record()
    record.method = "GET"
    record.path = "/healthz"
    record.status = 200
    record.duration_ms = 1.5
    set_request_id("text-1")
    RequestIdFilter().filter(record)

    line = TextFormatter("%(message)s").format(record)

    assert "request_id=text-1" in line
    assert "method=GET" in line
    assert "path=/healthz" in line
    assert "status=200" in line
    assert "duration_ms=1.5" in line


def test_json_formatter_emits_structured_fields() -> None:
    record = _record()
    record.method = "GET"
    record.path = "/healthz"
    record.status = 200
    record.duration_ms = 1.5
    set_request_id("json-1")
    RequestIdFilter().filter(record)

    payload = json.loads(JsonFormatter().format(record))

    assert payload["request_id"] == "json-1"
    assert payload["logger"] == "app.request"
    assert payload["message"] == "request"
    assert payload["method"] == "GET"
    assert payload["path"] == "/healthz"
    assert payload["status"] == 200
    assert payload["duration_ms"] == 1.5
    assert payload["timestamp"].endswith("+00:00")
