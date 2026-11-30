import pytest
from pydantic import ValidationError

from app.config import Settings


def test_defaults_match_the_documented_values() -> None:
    settings = Settings(_env_file=None)

    assert settings.env == "development"
    assert settings.debug is False
    assert settings.host == "127.0.0.1"
    assert settings.port == 5000
    assert settings.max_upload_mb == 10
    assert settings.max_pages == 200
    assert settings.max_ocr_pages == 20
    assert settings.tesseract_cmd == ""
    assert settings.ocr_lang == "eng"
    assert settings.log_level == "INFO"
    assert settings.cors_origins == ""
    assert settings.excel_sheet_name == "Transactions"


def test_environment_variables_override_defaults(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setenv("BSP_ENV", "test")
    monkeypatch.setenv("BSP_MAX_UPLOAD_MB", "25")
    monkeypatch.setenv("BSP_OCR_LANG", "ind+eng")
    monkeypatch.setenv("BSP_EXCEL_SHEET_NAME", "Rows")

    settings = Settings(_env_file=None)

    assert settings.env == "test"
    assert settings.max_upload_mb == 25
    assert settings.ocr_lang == "ind+eng"
    assert settings.excel_sheet_name == "Rows"


def test_debug_is_rejected_in_production() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, env="production", debug=True)


def test_debug_is_allowed_outside_production() -> None:
    settings = Settings(_env_file=None, env="development", debug=True)

    assert settings.debug is True


def test_invalid_environment_is_rejected() -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, env="staging")


def test_valid_excel_sheet_name_is_accepted() -> None:
    settings = Settings(_env_file=None, excel_sheet_name="Rows")

    assert settings.excel_sheet_name == "Rows"


@pytest.mark.parametrize(
    "sheet_name",
    [
        "",
        "a" * 32,
        "Bad:Name",
        "Bad/Name",
        "Bad\\Name",
        "Bad[Name]",
        "Bad*Name",
        "Bad?Name",
        "'Bad'",
    ],
)
def test_invalid_excel_sheet_name_is_rejected(sheet_name: str) -> None:
    with pytest.raises(ValidationError):
        Settings(_env_file=None, excel_sheet_name=sheet_name)
