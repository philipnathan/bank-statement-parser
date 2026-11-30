"""Bank listing endpoint."""

from flask import Blueprint, Response, jsonify

from app.services.banks import list_supported_banks

banks_bp = Blueprint("banks", __name__, url_prefix="/api/v1")


@banks_bp.get("/banks")
def list_banks_endpoint() -> Response:
    """Return the registered bank formats and their availability."""
    return jsonify(
        {
            "banks": [
                {
                    "code": bank.code,
                    "display_name": bank.display_name,
                    "aliases": list(bank.aliases),
                    "engine": bank.engine,
                    "available": bank.available,
                }
                for bank in list_supported_banks()
            ]
        }
    )
