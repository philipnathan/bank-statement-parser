import pytest

from app.domain.errors import (
    DomainError,
    InvalidPDF,
    NoTransactions,
    OcrUnavailable,
    ParseFailed,
    TooManyPages,
    UnsupportedBank,
)

ERROR_TYPES = [
    InvalidPDF,
    ParseFailed,
    NoTransactions,
    TooManyPages,
    UnsupportedBank,
    OcrUnavailable,
]


@pytest.mark.parametrize("error_type", ERROR_TYPES)
def test_every_error_is_a_domain_error(error_type: type[DomainError]) -> None:
    assert issubclass(error_type, DomainError)
    assert issubclass(error_type, Exception)


@pytest.mark.parametrize("error_type", ERROR_TYPES)
def test_every_error_has_a_non_empty_default_message(error_type: type[DomainError]) -> None:
    error = error_type()

    assert str(error)
    assert str(error) == error.default_message


@pytest.mark.parametrize("error_type", ERROR_TYPES)
def test_errors_can_be_caught_as_domain_error(error_type: type[DomainError]) -> None:
    with pytest.raises(DomainError):
        raise error_type()


def test_custom_message_replaces_the_default() -> None:
    error = ParseFailed("The table header is missing.")

    assert str(error) == "The table header is missing."


def test_default_messages_are_distinct() -> None:
    messages = {error_type.default_message for error_type in ERROR_TYPES}

    assert len(messages) == len(ERROR_TYPES)
