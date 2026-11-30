"""Health probe endpoint.

It must stay dependency-free: no PDF work, no OCR check, no filesystem access.
"""

from flask import Blueprint, Response, jsonify

health_bp = Blueprint("health", __name__)


@health_bp.get("/healthz")
def healthz() -> Response:
    return jsonify({"status": "ok"})
