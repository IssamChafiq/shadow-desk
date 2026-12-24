# Shadow Desk task runner. Run `just` to list recipes.
# Windows uses PowerShell; elsewhere the default sh. Recipes stick to commands both understand.
set windows-shell := ["powershell.exe", "-NoLogo", "-NoProfile", "-Command"]

default:
    @just --list

# Install Python + web dependencies (from lockfiles) and the git hooks.
setup:
    uv sync --frozen --extra nautilus
    pnpm -C web install --frozen-lockfile
    pnpm -C web exec playwright install chromium
    uv run pre-commit install

# Sync once up front: two `uv run` syncing at the same time would fight over the locked .venv executables.
# API (127.0.0.1:8000) + job worker, both auto-reloading, + Vite dev server (127.0.0.1:5173).
dev:
    uv sync --frozen --inexact
    pnpm -C web exec concurrently --kill-others --names api,worker,web --prefix-colors blue,yellow,magenta "uv run --no-sync shadowdesk api --reload" "uv run --no-sync shadowdesk worker --reload" "pnpm run dev"

# Production build of the UI, served by the API on http://127.0.0.1:8000, with the job worker.
start:
    pnpm -C web build
    uv sync --frozen --inexact
    pnpm -C web exec concurrently --kill-others --names api,worker --prefix-colors blue,yellow "uv run --no-sync shadowdesk api" "uv run --no-sync shadowdesk worker"

# Playwright smoke tests of the research loop on synthetic data (port 8765; not part of `check`).
e2e:
    pnpm -C web build
    uv sync --frozen --inexact
    pnpm -C web exec playwright test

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
    uv run pytest -m parity -q

# Apply database migrations.
db-migrate:
    uv run shadowdesk db upgrade

# Ingest the demo universe core_etf_us from the providers; incremental.
seed-demo-universe:
    uv run shadowdesk ingest --universe core_etf_us
