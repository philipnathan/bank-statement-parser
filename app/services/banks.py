"""Read-only bank metadata for the HTTP layer."""

from app.parsers.registry import BankInfo, list_banks


def list_supported_banks() -> list[BankInfo]:
    """Return every registered format in registry order."""
    return list_banks()


def supported_bank_codes() -> list[str]:
    """Return the stable codes a client may ask for."""
    return [bank.code for bank in list_banks()]
