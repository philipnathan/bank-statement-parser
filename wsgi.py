"""WSGI entry point used by gunicorn and the development server."""

from app import create_app

app = create_app()
