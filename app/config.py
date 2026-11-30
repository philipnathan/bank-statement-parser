"""Application settings loaded from ``BSP_`` environment variables."""

from typing import Literal, Self

from pydantic import Field, field_validator, model_validator
from pydantic_settings import BaseSettings, SettingsConfigDict

# Excel rejects these characters in a worksheet name, and a name cannot begin or
# end with an apostrophe.
_SHEET_NAME_FORBIDDEN = set("[]:*?/\\")


class Settings(BaseSettings):
    """Runtime configuration.

    Values come from the environment, an optional local ``.env`` file, or the
    documented defaults. Tests pass ``_env_file=None`` so a developer's ``.env``
    cannot change their results.
    """

    model_config = SettingsConfigDict(
        env_prefix="BSP_",
        env_file=".env",
        env_file_encoding="utf-8",
        extra="ignore",
        case_sensitive=False,
    )

    env: Literal["development", "test", "production"] = "development"
    debug: bool = False
    host: str = "127.0.0.1"
    port: int = Field(default=5000, ge=1, le=65535)
    max_upload_mb: int = Field(default=10, gt=0)
    max_pages: int = Field(default=200, gt=0)
    max_ocr_pages: int = Field(default=20, gt=0)
    tesseract_cmd: str = ""
    ocr_lang: str = "eng"
    log_level: str = "INFO"
    cors_origins: str = ""
    excel_sheet_name: str = Field(default="Transactions", min_length=1, max_length=31)

    @field_validator("excel_sheet_name")
    @classmethod
    def _validate_excel_sheet_name(cls, value: str) -> str:
        if any(character in _SHEET_NAME_FORBIDDEN for character in value):
            raise ValueError("BSP_EXCEL_SHEET_NAME contains a character Excel forbids")
        if value.startswith("'") or value.endswith("'"):
            raise ValueError("BSP_EXCEL_SHEET_NAME cannot start or end with an apostrophe")
        return value

    @model_validator(mode="after")
    def _reject_debug_in_production(self) -> Self:
        if self.env == "production" and self.debug:
            raise ValueError("BSP_DEBUG must be false when BSP_ENV=production")
        return self
