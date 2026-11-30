"""Expected failures that the HTTP layer maps to the error envelope.

Messages are fixed and non-sensitive: they never include account numbers,
names, file paths, or transaction text. A caller may pass a different message,
but it must follow the same rule.
"""

from typing import ClassVar


class DomainError(Exception):
    """Base class for expected processing failures."""

    default_message: ClassVar[str] = "The statement could not be processed."

    def __init__(self, message: str | None = None) -> None:
        super().__init__(message if message is not None else self.default_message)


class InvalidPDF(DomainError):
    """The upload is not a readable PDF."""

    default_message = "The uploaded file is not a readable PDF."


class ParseFailed(DomainError):
    """The layout cannot be interpreted."""

    default_message = "The statement layout could not be interpreted."


class NoTransactions(DomainError):
    """The parser returned no transactions."""

    default_message = "No transactions were found in the statement."


class TooManyPages(DomainError):
    """The statement exceeds the configured page limit."""

    default_message = "The statement has too many pages."


class UnsupportedBank(DomainError):
    """The bank code or alias is not registered."""

    default_message = "The bank code is not supported."


class OcrUnavailable(DomainError):
    """An OCR parser was requested but the engine is missing."""

    default_message = "OCR support is not available on this server."
