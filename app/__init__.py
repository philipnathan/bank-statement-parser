"""Flask application factory.

The factory is the only place that wires settings, logging, request context,
blueprints, and error handlers. Importing this module must not create an app;
``wsgi.py`` owns the process-level instance.
"""

from flask import Flask

from app.api.errors import register_error_handlers
from app.config import Settings
from app.logging import configure_logging, init_request_context


class BankStatementFlask(Flask):
    """Flask app that leaves exception logging to the 500 error handler.

    Flask logs an unhandled exception itself and then invokes the 500 handler.
    Logging in both places would produce two stack traces for one failure, so the
    handler owns the single log line.
    """

    def log_exception(self, exc_info: object) -> None:
        return None


def create_app(settings: Settings | None = None) -> Flask:
    """Create and configure the Flask application."""
    resolved = settings if settings is not None else Settings()

    app = BankStatementFlask(__name__)
    app.config["MAX_CONTENT_LENGTH"] = resolved.max_upload_mb * 1024 * 1024
    app.debug = resolved.debug
    app.extensions["settings"] = resolved

    configure_logging(resolved)
    init_request_context(app)

    # Imported inside the factory so the module graph stays acyclic as blueprints
    # start importing services in later milestones.
    from app.api.banks import banks_bp
    from app.api.health import health_bp
    from app.api.statements import statements_bp

    app.register_blueprint(health_bp)
    app.register_blueprint(banks_bp)
    app.register_blueprint(statements_bp)
    register_error_handlers(app)

    return app
