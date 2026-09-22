.DEFAULT_GOAL := help
SHELL := /bin/bash

# Load .env if present so recipes can use POSTGRES_* etc.
ifneq (,$(wildcard .env))
include .env
export
endif

UV ?= uv
DBT ?= $(UV) run --directory warehouse dbt

.PHONY: help install up down psql generate ingest dbt-build test lint format docs all clean

help:  ## Show available targets
	@grep -hE '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

install:  ## Sync the uv environment and install git hooks
	$(UV) sync
	$(UV) run pre-commit install

up:  ## Start Postgres (Phase 1)
	@echo "TODO(Phase 1): docker compose up -d && wait for healthcheck"

down:  ## Stop Postgres (Phase 1)
	@echo "TODO(Phase 1): docker compose down"

psql:  ## Open a psql shell against the dev database (Phase 1)
	@echo "TODO(Phase 1): docker compose exec postgres psql -U $$POSTGRES_USER -d $$POSTGRES_DB"

generate:  ## Generate synthetic CSVs into data/raw (Phase 2)
	@echo "TODO(Phase 2): uv run ingest generate"

ingest:  ## Load CSVs + FX rates into the raw schema (Phase 3)
	@echo "TODO(Phase 3): uv run ingest all"

dbt-build:  ## Run dbt build (models + tests + snapshots) (Phase 4+)
	@echo "TODO(Phase 4): $(DBT) build"

docs:  ## Generate dbt docs (Phase 4+)
	@echo "TODO(Phase 4): $(DBT) docs generate"

lint:  ## Run ruff and sqlfluff
	$(UV) run ruff check .
	$(UV) run ruff format --check .
	@if compgen -G "warehouse/models/**/*.sql" > /dev/null; then \
		$(UV) run sqlfluff lint warehouse; \
	else \
		echo "sqlfluff: no models yet, skipping"; \
	fi

format:  ## Auto-fix formatting
	$(UV) run ruff check --fix .
	$(UV) run ruff format .

test: lint  ## Lint + pytest (+ dbt build once the warehouse exists)
	$(UV) run pytest

all:  ## Full pipeline from an empty database
	$(MAKE) up
	$(MAKE) generate
	$(MAKE) ingest
	$(MAKE) dbt-build
	$(MAKE) docs

clean:  ## Remove generated data and caches
	rm -rf data/raw/*.csv .pytest_cache .ruff_cache warehouse/target warehouse/logs
