# Shadow Desk task runner. Run `just` to list recipes.
# Windows uses PowerShell; elsewhere the default sh. Recipes stick to commands both understand.
set windows-shell := ["powershell.exe", "-NoLogo", "-NoProfile", "-Command"]

default:
    @just --list

# Install Python + web dependencies (from lockfiles) and the git hooks.
setup:
    uv sync --frozen
    pnpm -C web install --frozen-lockfile
    uv run pre-commit install

# API (127.0.0.1:8000, auto-reload) + Vite dev server (127.0.0.1:5173).
dev:
    pnpm -C web exec concurrently --kill-others --names api,web --prefix-colors blue,magenta "uv run shadowdesk api --reload" "pnpm run dev"

# Production build of the UI, served by the API on http://127.0.0.1:8000.
start:
    pnpm -C web build
    uv run shadowdesk api

# The gate for every commit: lint, types, tests, generated-client drift.
check: lint typecheck test drift

lint:
    uv run ruff check .
    uv run ruff format --check .
    pnpm -C web lint

typecheck:
    uv run mypy
    pnpm -C web typecheck

test:
    uv run pytest
    pnpm -C web test

drift:
    uv run python scripts/check_client_drift.py

# Format Python sources and apply safe lint fixes.
fmt:
    uv run ruff format .
    uv run ruff check --fix .

# Regenerate the OpenAPI schema and the typed web client.
gen-client:
    uv run shadowdesk openapi
    pnpm -C web gen-client

# Cross-engine parity suite.
test-parity:
    @echo "Parity suite is not available yet."

# Apply database migrations.
db-migrate:
    @echo "The application database is not available yet."

# Ingest the demo universe core_etf_us from the providers; incremental.
seed-demo-universe:
    uv run shadowdesk ingest --universe core_etf_us
