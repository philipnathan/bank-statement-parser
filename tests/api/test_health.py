from flask.testing import FlaskClient


def test_health_returns_ok(client: FlaskClient) -> None:
    response = client.get("/healthz")

    assert response.status_code == 200
    assert response.is_json
    assert response.get_json() == {"status": "ok"}


def test_health_carries_request_id(client: FlaskClient) -> None:
    response = client.get("/healthz")

    assert response.headers["X-Request-ID"]
