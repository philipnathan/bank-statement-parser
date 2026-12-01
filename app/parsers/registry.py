"""Explicit bank-to-parser registry.

Adding a bank means a parser module plus one ``PARSERS`` entry; nothing is
imported dynamically from user input. The map contains the eleven text parsers
and the JTRUST OCR parser. Tests insert fake parsers when they need an isolated
registry.

``ALIASES`` keeps legacy names working. Resolution normalizes the input, applies
the alias map, then looks up a stable code. Parser classes also declare their
own aliases; those are reported by ``list_banks`` and are merged into resolution
so the metadata and behavior stay together. Tests check for drift.

Integrity expectations for every entry in ``PARSERS``:

- the dictionary key equals the parser's ``code``;
- a normalized alias resolves to exactly one code;
- a parser actually exists for each registered stable code.

Text parsers are always available. The OCR parser is available only when the
Tesseract binary can be executed; the check runs when ``list_banks`` is called.
"""

import re
from dataclasses import dataclass
from typing import Literal

from app.domain.errors import UnsupportedBank
from app.parsers.base import Parser
from app.parsers.bca import BCAParser
from app.parsers.bni import BNIParser
from app.parsers.bpjs import BpjsParser
from app.parsers.cimb import CimbParser
from app.parsers.cimb_v2 import CimbV2Parser
from app.parsers.jtrust import JTrustParser
from app.parsers.mandiri import MandiriParser
from app.parsers.mandiri_v2 import MandiriV2Parser
from app.parsers.mega import MegaParser
from app.parsers.ocr import load_ocr_config, tesseract_available
from app.parsers.octobiz import OctobizParser
from app.parsers.permata import PermataParser
from app.parsers.permata_v2 import PermataV2Parser

PARSERS: dict[str, type[Parser]] = {
    "BCA": BCAParser,
    "BNI": BNIParser,
    "BPJS": BpjsParser,
    "CIMB": CimbParser,
    "CIMB_V2": CimbV2Parser,
    "OCTOBIZ": OctobizParser,
    "PERMATA": PermataParser,
    "PERMATA_V2": PermataV2Parser,
    "MANDIRI": MandiriParser,
    "MANDIRI_V2": MandiriV2Parser,
    "MEGA": MegaParser,
    "JTRUST": JTrustParser,
}

ALIASES: dict[str, str] = {
    "PERMATA_NEW": "PERMATA_V2",
    "NEW_PERMATA_1": "PERMATA_V2",
    "PERMATA NEW": "PERMATA_V2",
    "CIMB V2": "CIMB_V2",
    "MANDIRI V2": "MANDIRI_V2",
    "OCTO": "OCTOBIZ",
}

_SEPARATOR_PATTERN = re.compile(r"[\s-]+")


@dataclass(frozen=True, slots=True)
class BankInfo:
    """Public metadata for one registered bank format."""

    code: str
    display_name: str
    aliases: tuple[str, ...]
    engine: Literal["text", "ocr"]
    available: bool


def normalize_bank_code(value: str) -> str:
    """Trim, uppercase, and turn runs of whitespace or hyphens into one ``_``."""
    return _SEPARATOR_PATTERN.sub("_", value.strip().upper())


def _alias_targets() -> dict[str, str]:
    """Map every normalized alias to its stable code.

    Legacy entries come first; aliases declared by a registered parser win when
    both describe the same normalized name.
    """
    targets = {normalize_bank_code(alias): code for alias, code in ALIASES.items()}
    for code, parser in PARSERS.items():
        for alias in parser.aliases:
            targets[normalize_bank_code(alias)] = code
    return targets


def resolve_bank(value: str) -> type[Parser]:
    """Resolve a bank code or alias to its parser class.

    Raises:
        UnsupportedBank: the value does not name a registered parser.
    """
    normalized = normalize_bank_code(value)
    code = _alias_targets().get(normalized, normalized)
    parser = PARSERS.get(code)
    if parser is None:
        raise UnsupportedBank()
    return parser


def list_banks() -> list[BankInfo]:
    """Return registry metadata in registration order."""
    return [
        BankInfo(
            code=code,
            display_name=parser.display_name,
            aliases=parser.aliases,
            engine=parser.engine,
            available=_is_available(parser),
        )
        for code, parser in PARSERS.items()
    ]


def _is_available(parser: type[Parser]) -> bool:
    if parser.engine == "text":
        return True
    return tesseract_available(load_ocr_config().tesseract_cmd)
