from flask import Flask, abort, request
from flask.testing import FlaskClient

from app.api.errors import APIError, error_response


def test_unknown_route_returns_not_found_envelope(client: FlaskClient) -> None:
    response = client.get("/api/v1/does-not-exist")

    assert response.status_code == 404
    body = response.get_json()
    assert body["error"]["code"] == "not_found"
    assert body["error"]["message"] == "The requested resource was not found."
    assert body["error"]["details"] == {}


def test_wrong_method_returns_method_not_allowed_envelope(client: FlaskClient) -> None:
    response = client.post("/healthz")

    assert response.status_code == 405
    body = response.get_json()
    assert body["error"]["code"] == "method_not_allowed"
    assert body["error"]["details"] == {}


def test_error_response_builds_the_documented_envelope(app: Flask) -> None:
    with app.app_context():
        response, status = error_response(
            "invalid_request",
            "A bank code is required.",
            400,
            {"field": "bank"},
        )

    assert status == 400
    assert response.get_json() == {
        "error": {
            "code": "invalid_request",
            "message": "A bank code is required.",
            "details": {"field": "bank"},
        }
    }


def test_api_error_handler_maps_status_and_details(app: Flask, client: FlaskClient) -> None:
    @app.get("/raise-api-error")
    def _raise_api_error() -> None:
        raise APIError(
            "unsupported_bank",
            "The bank code is not supported.",
            400,
            {"bank": "UNKNOWN"},
        )

    response = client.get("/raise-api-error")

    assert response.status_code == 400
    assert response.get_json() == {
        "error": {
            "code": "unsupported_bank",
            "message": "The bank code is not supported.",
            "details": {"bank": "UNKNOWN"},
        }
    }


def test_unexpected_error_returns_a_generic_envelope(app: Flask, client: FlaskClient) -> None:
    app.config["PROPAGATE_EXCEPTIONS"] = False

    @app.get("/boom")
    def _boom() -> None:
        raise RuntimeError("sensitive internal detail")

    response = client.get("/boom")

    assert response.status_code == 500
    assert response.get_json() == {
        "error": {
            "code": "internal_error",
            "message": "An unexpected error occurred.",
            "details": {},
        }
    }
    assert "sensitive internal detail" not in response.get_data(as_text=True)


def test_oversized_request_returns_file_too_large(app: Flask, client: FlaskClient) -> None:
    app.config["MAX_CONTENT_LENGTH"] = 8

    @app.post("/upload")
    def _upload() -> str:
        _ = request.get_data()
        return "ok"

    response = client.post("/upload", data=b"x" * 64)

    assert response.status_code == 413
    assert response.get_json()["error"]["code"] == "file_too_large"


def test_unsupported_media_type_returns_envelope(app: Flask, client: FlaskClient) -> None:
    @app.post("/typed")
    def _typed() -> None:
        abort(415)

    response = client.post("/typed", data="{}", content_type="application/json")

    assert response.status_code == 415
    assert response.get_json()["error"]["code"] == "unsupported_media_type"
