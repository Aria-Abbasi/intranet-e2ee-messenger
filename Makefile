PYTHON ?= python3
VENV ?= .venv
PIP_CACHE_DIR ?= .cache/pip

.PHONY: install test lint run audit web-install web-test clean

install:
	$(PYTHON) -m venv $(VENV)
	$(VENV)/bin/python -m pip install --upgrade pip
	PIP_CACHE_DIR=$(PIP_CACHE_DIR) $(VENV)/bin/python -m pip install -e ".[dev]"

test:
	$(PYTHON) -m pytest -q

lint:
	$(PYTHON) -m ruff check server tests scripts

run:
	$(PYTHON) -m server

audit:
	$(PYTHON) scripts/audit_zero_external_deps.py web/dist

web-install:
	cd web && npm install --no-audit --no-fund

web-test:
	cd web && npx tsc --noEmit && npx vitest run

clean:
	rm -rf .pytest_cache .ruff_cache .cache dist build *.egg-info var
	find . -name "__pycache__" -type d -prune -exec rm -rf {} +
