import contextlib
import io
import tempfile
from collections.abc import Iterator
from datetime import UTC, date, datetime
from decimal import Decimal
from pathlib import Path
from typing import Any

import pytest
from flask import Flask
from flask.testing import FlaskClient
from openpyxl import load_workbook

from app.config import Settings
from app.domain.errors import OcrUnavailable, ParseFailed
from app.domain.models import ParseResult, Transaction
from app.exporters.excel import XLSX_MEDIA_TYPE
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
    monkeypatch.setitem(PARSERS, "FAKE_OCR", FakeOcrParser)


@pytest.fixture
def one_page(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        ConversionService,
        "_page_count",
        staticmethod(lambda _path: 1),
    )


@pytest.fixture
def fixed_clock(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr(
        conversion,
        "_utc_now",
        lambda: datetime(2026, 11, 30, 12, 0, 0, tzinfo=UTC),
    )


def _post(
    client: FlaskClient,
    *,
    bank: str = "FAKE",
    filename: str = "statement.pdf",
    content: bytes = b"%PDF-1.4\nsynthetic",
    include_file: bool = True,
    include_bank: bool = True,
) -> Any:
    data: dict[str, Any] = {}
    if include_bank:
        data["bank"] = bank
    if include_file:
        data["file"] = (io.BytesIO(content), filename)
    return client.post(
        "/api/v1/statements/convert",
        data=data,
        content_type="multipart/form-data",
    )


def _error_code(response: Any) -> str:
    return response.get_json()["error"]["code"]


def test_convert_returns_a_workbook_download(
    client: FlaskClient,
    fake_registry: None,
    one_page: None,
    fixed_clock: None,
) -> None:
    response = _post(client)

    assert response.status_code == 200
    assert response.headers["Content-Type"] == XLSX_MEDIA_TYPE
    assert response.headers["X-Request-ID"]
    assert response.data[:2] == b"PK"

    disposition = response.headers["Content-Disposition"]
    assert "attachment" in disposition
    assert "statement-FAKE-20261130-120000.xlsx" in disposition


def test_convert_workbook_contains_the_parsed_values(
    client: FlaskClient,
    fake_registry: None,
    one_page: None,
) -> None:
    response = _post(client)
    workbook = load_workbook(io.BytesIO(response.data))
    sheet = workbook["Transactions"]
    metadata = workbook["Metadata"]

    assert sheet["D2"].value == "TRANSFER MASUK"
    assert float(sheet["H2"].value) == 1500000.0
    assert float(sheet["I2"].value) == 2500000.0
    assert metadata["B2"].value == "FAKE"
    assert metadata["B8"].value == "A non-sensitive warning."


def test_uploaded_filename_is_not_echoed(
    client: FlaskClient,
    fake_registry: None,
    one_page: None,
) -> None:
    response = _post(client, filename="secret-client-name.pdf")

    assert "secret-client-name" not in response.headers["Content-Disposition"]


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
        "/api/v1/statements/convert",
        data=data,
        content_type="multipart/form-data",
    )

    assert response.status_code == 400
    assert _error_code(response) == "invalid_request"


def test_non_multipart_request_returns_unsupported_media_type(
    client: FlaskClient,
    fake_registry: None,
) -> None:
    response = client.post("/api/v1/statements/convert", json={"bank": "FAKE"})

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
