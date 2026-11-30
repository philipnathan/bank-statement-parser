PYTHON_VERSION := 3.14

.PHONY: venv install run dev test cov lint format typecheck check clean docker-build docker-run measure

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

docker-build:
	docker build -t bank-statement-parser:local .

docker-run:
	docker run --rm -p 8000:8000 bank-statement-parser:local

# Measure one statement without printing its content. The owner supplies the
# sample path; the agent never reads a PDF.
measure:
	@test -n "$(BANK)" || { echo "BANK is required: make measure BANK=BCA PDF=path/to/statement.pdf"; exit 1; }
	@test -n "$(PDF)" || { echo "PDF is required: make measure BANK=BCA PDF=path/to/statement.pdf"; exit 1; }
	uv run python scripts/measure.py --bank "$(BANK)" "$(PDF)"

clean:
	rm -rf .pytest_cache .ruff_cache .mypy_cache .coverage coverage.xml htmlcov build dist
	find . -type d -name __pycache__ -prune -exec rm -rf {} +
