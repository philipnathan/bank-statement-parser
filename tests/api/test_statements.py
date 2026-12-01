import contextlib
import io
import tempfile
from collections.abc import Iterator
from datetime import date
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from flask import Flask
from flask.testing import FlaskClient

from app.config import Settings
from app.domain.errors import OcrUnavailable, ParseFailed
from app.domain.models import ParseResult, Table, TableColumn, Transaction
from app.parsers.registry import PARSERS
from app.services import conversion
from app.services.conversion import ConversionService


class FakeParser:
    code = "FAKE"
    display_name = "Fake Bank"
    aliases = ()
    engine = "text"

    def parse(self, pdf_path: Path) -> ParseResult:
        assert pdf_path.exists()
        return ParseResult(
            bank=self.code,
            transactions=(
                Transaction(
                    page=1,
                    posting_date=date(2026, 1, 2),
                    effective_date=None,
                    description="TRANSFER MASUK",
                    credit=Decimal("1500000.00"),
                    balance=Decimal("2500000.00"),
                ),
            ),
            opening_balance=Decimal("1000000.00"),
            closing_balance=Decimal("2500000.00"),
            warnings=("A non-sensitive warning.",),
            metadata={"pages": 1, "parser_version": "1"},
        )


class FailingParser(FakeParser):
    code = "FAIL"

    def parse(self, pdf_path: Path) -> ParseResult:
        raise ParseFailed("sensitive header detail")


class EmptyParser(FakeParser):
    code = "EMPTY"

    def parse(self, pdf_path: Path) -> ParseResult:
        return ParseResult(bank=self.code, transactions=(), metadata={"pages": 1})


class TableParser(FakeParser):
    code = "TABLE"

    def parse(self, pdf_path: Path) -> ParseResult:
        return ParseResult(
            bank=self.code,
            transactions=(),
            warnings=(),
            metadata={"pages": 1, "parser_version": "1"},
            table=Table(
                columns=(
                    TableColumn("No.", "integer"),
                    TableColumn("Amount", "money"),
                    TableColumn("Note"),
                ),
                rows=(
                    (1, Decimal("1234.50"), "baris pertama"),
                    (2, None, "=SUM(A1:A2)"),
                ),
            ),
        )


class FakeOcrParser:
    code = "FAKE_OCR"
    display_name = "Fake OCR Bank"
    aliases = ()
    engine = "ocr"

    def __init__(self, config: Any = None) -> None:
        self.config = config

    def parse(self, pdf_path: Path) -> ParseResult:
        raise OcrUnavailable()


@pytest.fixture
def fake_registry(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(PARSERS, "FAKE", FakeParser)
    monkeypatch.setitem(PARSERS, "FAIL", FailingParser)
    monkeypatch.setitem(PARSERS, "EMPTY", EmptyParser)
    monkeypatch.setitem(PARSERS, "TABLE", TableParser)
    monkeypatch.setitem(PARSERS, "FAKE_OCR", FakeOcrParser)


@pytest.fixture
def one_page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        ConversionService,
        "_page_count",
        staticmethod(lambda _path: 1),
    )


def _post(
    client: FlaskClient,
    *,
    bank: str = "FAKE",
    filename: str = "statement.pdf",
    content: bytes = b"%PDF-1.4\nsynthetic",
    include_file: bool = True,
    include_bank: bool = True,
    headers: dict[str, str] | None = None,
) -> Any:
    data: dict[str, Any] = {}
    if include_bank:
        data["bank"] = bank
    if include_file:
        data["file"] = (io.BytesIO(content), filename)
    return client.post(
        "/api/v1/statements/parse",
        data=data,
        content_type="multipart/form-data",
        headers=headers,
    )


def _error_code(response: Any) -> str:
    return response.get_json()["error"]["code"]


def test_parse_returns_the_documented_shape(
    client: FlaskClient,
    fake_registry: None,
    one_page: None,
) -> None:
    response = _post(client, headers={"X-Request-ID": "test-request-id"})

    assert response.status_code == 200
    assert response.is_json
    assert response.headers["X-Request-ID"] == "test-request-id"

    body = response.get_json()
    assert body["request_id"] == "test-request-id"
    assert body["bank"] == "FAKE"
    assert body["opening_balance"] == "1000000.00"
    assert body["closing_balance"] == "2500000.00"
    assert body["warnings"] == ["A non-sensitive warning."]
    assert body["metadata"]["pages"] == 1
    assert body["metadata"]["parser_version"] == "1"
    assert isinstance(body["metadata"]["duration_ms"], int)
    assert body["metadata"]["duration_ms"] >= 0

    transaction = body["transactions"][0]
    assert set(transaction) == {
        "page",
        "posting_date",
        "effective_date",
        "description",
        "debit",
        "credit",
        "balance",
        "branch",
        "reference",
    }
    assert transaction["posting_date"] == "2026-01-02"
    assert transaction["credit"] == "1500000.00"
    assert transaction["balance"] == "2500000.00"
    assert transaction["debit"] is None


def test_parse_table_only_result_returns_the_legacy_table(
    client: FlaskClient,
    fake_registry: None,
    one_page: None,
) -> None:
    response = _post(client, bank="TABLE")

    assert response.status_code == 200
    body = response.get_json()
    assert body["transactions"] == []
    assert body["table"]["columns"] == [
        {"name": "No.", "kind": "integer"},
        {"name": "Amount", "kind": "money"},
        {"name": "Note", "kind": "text"},
    ]
    assert body["table"]["rows"] == [
        [1, "1234.50", "baris pertama"],
        [2, None, "=SUM(A1:A2)"],
    ]


def test_missing_file_returns_invalid_request(
    client: FlaskClient,
    fake_registry: None,
) -> None:
    response = _post(client, include_file=False)

    assert response.status_code == 400
    assert _error_code(response) == "invalid_request"
    assert response.get_json()["error"]["details"] == {"field": "file"}


def test_missing_bank_returns_invalid_request(
    client: FlaskClient,
    fake_registry: None,
) -> None:
    response = _post(client, include_bank=False)

    assert response.status_code == 400
    assert _error_code(response) == "invalid_request"
    assert response.get_json()["error"]["details"] == {"field": "bank"}


def test_multiple_files_returns_invalid_request(
    client: FlaskClient,
    fake_registry: None,
) -> None:
    data = {
        "bank": "FAKE",
        "file": [
            (io.BytesIO(b"%PDF-1.4"), "a.pdf"),
            (io.BytesIO(b"%PDF-1.4"), "b.pdf"),
        ],
    }
    response = client.post(
        "/api/v1/statements/parse",
        data=data,
        content_type="multipart/form-data",
    )

    assert response.status_code == 400
    assert _error_code(response) == "invalid_request"


def test_non_multipart_request_returns_unsupported_media_type(
    client: FlaskClient,
    fake_registry: None,
) -> None:
    response = client.post("/api/v1/statements/parse", json={"bank": "FAKE"})

    assert response.status_code == 415
    assert _error_code(response) == "unsupported_media_type"


def test_non_pdf_extension_returns_unsupported_media_type(
    client: FlaskClient,
    fake_registry: None,
) -> None:
    response = _post(client, filename="statement.txt")

    assert response.status_code == 415
    assert _error_code(response) == "unsupported_media_type"


def test_missing_magic_bytes_returns_invalid_pdf(
    client: FlaskClient,
    fake_registry: None,
) -> None:
    response = _post(client, content=b"not a pdf")

    assert response.status_code == 422
    assert _error_code(response) == "invalid_pdf"


def test_corrupt_pdf_returns_invalid_pdf(
    client: FlaskClient,
    fake_registry: None,
) -> None:
    response = _post(client, content=b"%PDF-1.4\nnot a real pdf")

    assert response.status_code == 422
    assert _error_code(response) == "invalid_pdf"


def test_encrypted_pdf_returns_invalid_pdf(
    client: FlaskClient,
    fake_registry: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class EncryptedReader:
        is_encrypted = True

        def __init__(self, _path: str) -> None:
            pass

        def decrypt(self, _password: str) -> int:
            return 0

    monkeypatch.setattr(conversion, "PdfReader", EncryptedReader)

    response = _post(client)

    assert response.status_code == 422
    assert _error_code(response) == "invalid_pdf"


def test_permission_only_encrypted_pdf_is_readable(
    client: FlaskClient,
    fake_registry: None,
    monkeypatch: pytest.MonkeyPatch,
) -> None:
    class PermissionOnlyReader:
        is_encrypted = True
        pages = [object()]

        def __init__(self, _path: str) -> None:
            pass

        def decrypt(self, _password: str) -> int:
            return 1

    monkeypatch.setattr(conversion, "PdfReader", PermissionOnlyReader)

    response = _post(client)

    assert response.status_code == 200


def test_text_page_limit_returns_too_many_pages(
    client: FlaskClient,
    fake_registry: None,
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
) -> None:
    monkeypatch.setattr(
        ConversionService,
        "_page_count",
        staticmethod(lambda _path: settings.max_pages + 1),
    )

    response = _post(client)

    assert response.status_code == 422
    assert _error_code(response) == "too_many_pages"


def test_ocr_page_limit_returns_too_many_pages(
    client: FlaskClient,
    fake_registry: None,
    monkeypatch: pytest.MonkeyPatch,
    settings: Settings,
) -> None:
    monkeypatch.setattr(
        ConversionService,
        "_page_count",
        staticmethod(lambda _path: settings.max_ocr_pages + 1),
    )

    response = _post(client, bank="FAKE_OCR")

    assert response.status_code == 422
    assert _error_code(response) == "too_many_pages"


def test_unsupported_bank_returns_supported_codes(
    client: FlaskClient,
    fake_registry: None,
) -> None:
    response = _post(client, bank="NO_SUCH_BANK")

    assert response.status_code == 400
    body = response.get_json()
    assert body["error"]["code"] == "unsupported_bank"
    assert "BCA" in body["error"]["details"]["supported"]
    assert "JTRUST" in body["error"]["details"]["supported"]


def test_parser_failure_does_not_leak_detail(
    client: FlaskClient,
    fake_registry: None,
    one_page: None,
) -> None:
    response = _post(client, bank="FAIL")

    assert response.status_code == 422
    body = response.get_json()
    assert body["error"]["code"] == "parse_failed"
    assert body["error"]["message"] == ParseFailed.default_message
    assert "sensitive header detail" not in response.get_data(as_text=True)


def test_empty_result_returns_no_transactions(
    client: FlaskClient,
    fake_registry: None,
    one_page: None,
) -> None:
    response = _post(client, bank="EMPTY")

    assert response.status_code == 422
    assert _error_code(response) == "no_transactions"


def test_ocr_unavailable_returns_service_unavailable(
    client: FlaskClient,
    fake_registry: None,
    one_page: None,
) -> None:
    response = _post(client, bank="FAKE_OCR")

    assert response.status_code == 503
    assert _error_code(response) == "ocr_unavailable"


@contextlib.contextmanager
def _record_temp_directories(created: list[str]) -> Iterator[None]:
    real = tempfile.TemporaryDirectory

    @contextlib.contextmanager
    def recording(*args: Any, **kwargs: Any) -> Iterator[str]:
        with real(*args, **kwargs) as directory:
            created.append(directory)
            yield directory

    original = tempfile.TemporaryDirectory
    tempfile.TemporaryDirectory = recording  # type: ignore[assignment]
    try:
        yield
    finally:
        tempfile.TemporaryDirectory = original


def test_temp_directory_is_removed_on_success(
    client: FlaskClient,
    fake_registry: None,
    one_page: None,
) -> None:
    created: list[str] = []
    with _record_temp_directories(created):
        response = _post(client)

    assert response.status_code == 200
    assert created
    assert not Path(created[0]).exists()


def test_temp_directory_is_removed_on_failure(
    client: FlaskClient,
    fake_registry: None,
) -> None:
    created: list[str] = []
    with _record_temp_directories(created):
        response = _post(client, content=b"not a pdf")

    assert response.status_code == 422
    assert created
    assert not Path(created[0]).exists()


def test_oversized_request_returns_file_too_large(
    app: Flask,
    client: FlaskClient,
    fake_registry: None,
) -> None:
    app.config["MAX_CONTENT_LENGTH"] = 8

    response = _post(client, content=b"%PDF-" + b"x" * 64)

    assert response.status_code == 413
    assert _error_code(response) == "file_too_large"
