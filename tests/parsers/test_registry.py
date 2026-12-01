from pathlib import Path

import pytest

from app.domain.errors import UnsupportedBank
from app.domain.models import ParseResult
from app.parsers.base import Parser
from app.parsers.registry import (
    ALIASES,
    PARSERS,
    BankInfo,
    list_banks,
    normalize_bank_code,
    resolve_bank,
)

STABLE_BANK_CODES = {
    "BCA",
    "BNI",
    "BPJS",
    "PERMATA",
    "PERMATA_V2",
    "MEGA",
    "CIMB",
    "CIMB_V2",
    "OCTOBIZ",
    "MANDIRI",
    "MANDIRI_V2",
    "JTRUST",
}


class FakeTextParser:
    code = "FAKE"
    display_name = "Fake Bank"
    aliases = ("FAKE BANK",)
    engine = "text"

    def parse(self, pdf_path: Path) -> ParseResult:
        return ParseResult(bank=self.code, transactions=())


class FakeOcrParser:
    code = "FAKE_OCR"
    display_name = "Fake OCR Bank"
    aliases = ()
    engine = "ocr"

    def parse(self, pdf_path: Path) -> ParseResult:
        return ParseResult(bank=self.code, transactions=())


class FakePermataV2Parser:
    code = "PERMATA_V2"
    display_name = "Fake Permata"
    aliases = ("PERMATA V2",)
    engine = "text"

    def parse(self, pdf_path: Path) -> ParseResult:
        return ParseResult(bank=self.code, transactions=())


@pytest.fixture
def registered(monkeypatch: pytest.MonkeyPatch) -> None:
    # Isolate registry unit tests from the real bank entries and make OCR
    # availability deterministic regardless of the machine's Tesseract install.
    monkeypatch.setattr("app.parsers.registry.tesseract_available", lambda cmd=None: False)
    for code in list(PARSERS):
        monkeypatch.delitem(PARSERS, code)
    monkeypatch.setitem(PARSERS, "FAKE", FakeTextParser)
    monkeypatch.setitem(PARSERS, "FAKE_OCR", FakeOcrParser)


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("bca", "BCA"),
        ("  BCA  ", "BCA"),
        ("Cimb V2", "CIMB_V2"),
        ("mandiri-v2", "MANDIRI_V2"),
        ("cimb--v2", "CIMB_V2"),
        ("new\tpermata 1", "NEW_PERMATA_1"),
        ("", ""),
    ],
)
def test_normalize_bank_code(value: str, expected: str) -> None:
    assert normalize_bank_code(value) == expected


def test_registry_contains_registered_parsers() -> None:
    text_codes = {
        "BCA",
        "BNI",
        "BPJS",
        "CIMB",
        "CIMB_V2",
        "OCTOBIZ",
        "PERMATA",
        "PERMATA_V2",
        "MANDIRI",
        "MANDIRI_V2",
        "MEGA",
    }
    assert text_codes <= set(PARSERS)
    assert all(PARSERS[code].engine == "text" for code in text_codes)
    assert PARSERS["JTRUST"].engine == "ocr"


def test_list_banks_reports_jtrust_availability(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setattr("app.parsers.registry.tesseract_available", lambda cmd=None: True)

    jtrust = next(bank for bank in list_banks() if bank.code == "JTRUST")
    assert jtrust.engine == "ocr"
    assert jtrust.available is True


def test_resolve_bank_accepts_stable_codes(registered: None) -> None:
    assert resolve_bank("fake") is FakeTextParser
    assert resolve_bank("  FaKe  ") is FakeTextParser
    assert resolve_bank("fake_ocr") is FakeOcrParser


def test_resolve_bank_accepts_parser_aliases(registered: None) -> None:
    assert resolve_bank("fake bank") is FakeTextParser
    assert resolve_bank("FAKE-BANK") is FakeTextParser


def test_resolve_bank_accepts_permata_v2_alias(monkeypatch: pytest.MonkeyPatch) -> None:
    monkeypatch.setitem(PARSERS, "PERMATA_V2", FakePermataV2Parser)

    assert resolve_bank("PERMATA_V2") is FakePermataV2Parser
    assert resolve_bank("PERMATA V2") is FakePermataV2Parser
    assert resolve_bank("permata v2") is FakePermataV2Parser

    for legacy_name in ("PERMATA_NEW", "NEW_PERMATA_1", "PERMATA NEW"):
        with pytest.raises(UnsupportedBank):
            resolve_bank(legacy_name)


@pytest.mark.parametrize("value", ["NO_SUCH_BANK", "", "   ", "does-not-exist"])
def test_resolve_bank_rejects_unknown_codes(value: str) -> None:
    with pytest.raises(UnsupportedBank):
        resolve_bank(value)


def test_list_banks_reports_metadata_in_registration_order(registered: None) -> None:
    banks = list_banks()

    assert [bank.code for bank in banks] == ["FAKE", "FAKE_OCR"]
    assert all(isinstance(bank, BankInfo) for bank in banks)

    text, ocr = banks
    assert text.display_name == "Fake Bank"
    assert text.aliases == ("FAKE BANK",)
    assert text.engine == "text"
    assert text.available is True
    assert ocr.display_name == "Fake OCR Bank"
    assert ocr.aliases == ()
    assert ocr.engine == "ocr"
    assert ocr.available is False


def test_registry_keys_match_parser_codes(registered: None) -> None:
    for code, parser in PARSERS.items():
        assert parser.code == code


def test_normalized_aliases_resolve_to_one_code(registered: None) -> None:
    seen: dict[str, str] = {}

    for code, parser in PARSERS.items():
        for alias in parser.aliases:
            normalized = normalize_bank_code(alias)
            assert seen.get(normalized, code) == code
            seen[normalized] = code


def test_compatibility_alias_targets_are_known_bank_codes() -> None:
    assert set(ALIASES.values()) <= STABLE_BANK_CODES


def test_parser_protocol_is_structural() -> None:
    parser: Parser = FakeTextParser()

    assert parser.code == "FAKE"
    assert parser.parse(Path("unused.pdf")).bank == "FAKE"
