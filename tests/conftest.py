"""Shared pytest fixtures.

Tests never read a `.env` file and never depend on the developer's environment,
so every `Settings` instance is built with `_env_file=None`.
"""

from collections.abc import Iterator

import pytest
from flask import Flask
from flask.testing import FlaskClient

from app import create_app
from app.config import Settings


@pytest.fixture
def settings() -> Settings:
    return Settings(_env_file=None, env="test", debug=False)


@pytest.fixture
def app(settings: Settings) -> Flask:
    application = create_app(settings)
    application.config.update(TESTING=True)
    return application


@pytest.fixture
def client(app: Flask) -> FlaskClient:
    return app.test_client()


@pytest.fixture(autouse=True)
def _reset_request_id() -> Iterator[None]:
    """Keep a request ID from leaking into tests that do not use HTTP."""
    from app.logging import set_request_id

    set_request_id("-")
    yield
    set_request_id("-")
