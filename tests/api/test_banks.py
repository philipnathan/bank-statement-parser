from flask.testing import FlaskClient

from app.parsers.registry import PARSERS

EXPECTED_CODES = {
    "BCA",
    "BNI",
    "BPJS",
    "CIMB",
    "CIMB_V2",
    "JTRUST",
    "MANDIRI",
    "MANDIRI_V2",
    "MEGA",
    "OCTOBIZ",
    "PERMATA",
    "PERMATA_V2",
}


def test_list_banks_returns_every_registered_format(client: FlaskClient) -> None:
    response = client.get("/api/v1/banks")

    assert response.status_code == 200
    assert response.is_json
    assert response.headers["X-Request-ID"]

    body = response.get_json()
    banks = body["banks"]
    assert {bank["code"] for bank in banks} == EXPECTED_CODES == set(PARSERS)

    for bank in banks:
        assert set(bank) == {
            "code",
            "display_name",
            "aliases",
            "engine",
            "available",
        }
        assert bank["display_name"]
        assert isinstance(bank["aliases"], list)
        assert bank["engine"] in {"text", "ocr"}
        assert isinstance(bank["available"], bool)

    jtrust = next(bank for bank in banks if bank["code"] == "JTRUST")
    assert jtrust["engine"] == "ocr"

    permata = next(bank for bank in banks if bank["code"] == "PERMATA_V2")
    assert set(permata["aliases"]) == {"PERMATA_NEW", "NEW_PERMATA_1", "PERMATA NEW"}
