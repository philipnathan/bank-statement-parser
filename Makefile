PYTHON_VERSION := 3.14

.PHONY: venv install run dev test cov lint format typecheck check clean

venv:
	@test -d .venv || uv venv --python $(PYTHON_VERSION) .venv

install: venv
	uv sync --all-extras

run:
	uv run flask --app wsgi run --host 127.0.0.1 --port 5000

dev:
	uv run flask --app wsgi run --debug --host 127.0.0.1 --port 5000

test:
	uv run pytest

cov:
	uv run pytest --cov=app --cov-report=term-missing

lint:
	uv run ruff check .
	uv run ruff format --check .

format:
	uv run ruff format .
	uv run ruff check --fix .

typecheck:
	uv run mypy app

check: lint typecheck test

clean:
	rm -rf .pytest_cache .ruff_cache .mypy_cache .coverage coverage.xml htmlcov build dist
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
