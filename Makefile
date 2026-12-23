.PHONY: help install lock hooks up down logs ps migrate test lint fmt typecheck check eval eval-retrieval purge-audit db-shell frontend-node frontend-install frontend-dev frontend-check

PYTHON ?= python3.12
VENV := backend/.venv
BIN  := $(VENV)/bin
# CI has no venv; it runs `make lock LOCK_TOOL=pip-compile`. Do not name this PIP_*: make passes
# command-line variables to pip as environment variables, and pip rejects unknown PIP_ options.
LOCK_TOOL ?= $(abspath $(BIN))/pip-compile

help: ## List commands
	@grep -E "^[a-zA-Z_-]+:.*## " $(MAKEFILE_LIST) | awk 'BEGIN {FS = ":.*## "}; {printf "%-12s %s\n", $$1, $$2}'

install: ## Create backend venv and install dev dependencies from the lock file
	$(PYTHON) -m venv $(VENV)
	$(BIN)/python -m pip install --upgrade pip
	$(BIN)/python -m pip install --require-hashes -r backend/requirements-dev.txt
	$(BIN)/python -m pip install --no-deps --no-build-isolation -e backend

# Reads backend/pyproject.toml and keeps the versions already pinned. To upgrade a package, run
# `cd backend && .venv/bin/pip-compile --upgrade-package <name> ...` with the same arguments.
lock: ## Regenerate the backend lock files from pyproject.toml
	cd backend && $(LOCK_TOOL) --quiet --generate-hashes --allow-unsafe --strip-extras -o requirements.txt pyproject.toml
	cd backend && $(LOCK_TOOL) --quiet --generate-hashes --allow-unsafe --strip-extras --extra dev -o requirements-dev.txt pyproject.toml

hooks: ## Install the git pre-commit hook (secret scan)
	$(BIN)/pre-commit install

up: ## Start db and api with Docker Compose
	docker compose up --build -d

down: ## Stop the Compose stack
	docker compose down

logs: ## Follow Compose logs
	docker compose logs -f --tail=100

ps: ## Show Compose service status
	docker compose ps

migrate: ## Apply database migrations to the Compose database
	cd backend && .venv/bin/alembic upgrade head

test: ## Run backend tests (database tests need make up)
	cd backend && .venv/bin/pytest

lint: ## ruff check and format check
	cd backend && .venv/bin/ruff check --config pyproject.toml . ../evals && .venv/bin/ruff format --check --config pyproject.toml . ../evals

fmt: ## ruff format and autofix
	cd backend && .venv/bin/ruff check --fix --config pyproject.toml . ../evals && .venv/bin/ruff format --config pyproject.toml . ../evals

typecheck: ## mypy
	cd backend && .venv/bin/mypy app ../evals/*.py

check: lint typecheck test frontend-check ## Lint, typecheck and test, backend and frontend (must pass before finishing a task)

# The evals never sign a token, but the settings require a JWT secret, so a random one is made
# for the run when none is set. Results go to evals/results/ (gitignored).
EVAL_ENV = JWT_SECRET=$${JWT_SECRET:-$$(.venv/bin/python -c 'import secrets; print(secrets.token_hex(32))')}

eval: ## Run retrieval and generation evals, 3 runs each (calls Claude, costs money)
	cd backend && $(EVAL_ENV) .venv/bin/python ../evals/run.py

eval-retrieval: ## Run the retrieval evals only (free, no model calls)
	cd backend && $(EVAL_ENV) .venv/bin/python ../evals/run.py --layer retrieval

purge-audit: ## Delete audit events older than a year (needs the owner role in production)
	cd backend && $(EVAL_ENV) .venv/bin/python -m app.retention audit

# The frontend is built and tested on Node 22 (frontend/.nvmrc), the version CI uses.
frontend-node:
	@node -e 'process.exit(process.versions.node.split(".")[0] === "22" ? 0 : 1)' || \
		(echo "The frontend needs Node 22 and this shell has $$(node --version). Run: cd frontend && nvm use" && exit 1)

frontend-install: frontend-node ## Install frontend dependencies from the lock file (Node 22)
	cd frontend && npm ci

frontend-dev: frontend-node ## Start the frontend dev server on port 5173 (proxies /api to port 8000)
	cd frontend && npm run dev

frontend-check: frontend-node ## Frontend lint, format check, typecheck and tests
	cd frontend && npm run lint && npm run format:check && npm run typecheck && npm test

db-shell: ## Open psql in the db container
	docker compose exec db sh -c 'psql -U "$$POSTGRES_USER" -d "$$POSTGRES_DB"'
