.DEFAULT_GOAL := help
SHELL := /bin/bash

# Load .env if present so recipes can use POSTGRES_* etc.
ifneq (,$(wildcard .env))
include .env
export
endif

UV ?= uv
DBT ?= $(UV) run --directory warehouse dbt
# dbt and sqlfluff's dbt templater both read the profile from here.
export DBT_PROFILES_DIR ?= $(CURDIR)/warehouse
COMPOSE ?= docker compose
PG_SERVICE ?= postgres
PG_CONTAINER ?= sales_analytics_pg

.PHONY: help install check-env up down psql db-check db-reset generate \
        generate-small generate-late ingest ingest-csv ingest-fx replay replay-dates \
        dbt-deps dbt-build dbt-test freshness test lint format docs all clean

# Replay cadence, in months. 1 walks every month-end of the warehouse window
# (~44 steps); raise it for a coarser, faster history in CI.
REPLAY_STEP_MONTHS ?= 1
REPLAY_START ?= 2023-01-01
REPLAY_END ?= 2026-08-31

help:  ## Show available targets
	@grep -hE '^[a-zA-Z_-]+:.*?## .*$$' $(MAKEFILE_LIST) \
		| awk 'BEGIN {FS = ":.*?## "}; {printf "  \033[36m%-12s\033[0m %s\n", $$1, $$2}'

install:  ## Sync the uv environment and install git hooks
	$(UV) sync
	$(UV) run pre-commit install

check-env:
	@test -f .env || { \
		echo "error: .env not found. Run 'cp .env.example .env' and set the passwords."; \
		exit 1; \
	}

up: check-env  ## Start Postgres and wait for the container to report healthy
	$(COMPOSE) up -d $(PG_SERVICE)
	@printf "waiting for %s to become healthy" $(PG_CONTAINER)
	@for _ in $$(seq 1 60); do \
		status=$$(docker inspect -f '{{.State.Health.Status}}' $(PG_CONTAINER) 2>/dev/null || echo missing); \
		if [ "$$status" = "healthy" ]; then echo " ok"; exit 0; fi; \
		if [ "$$status" = "missing" ]; then echo " container not found"; exit 1; fi; \
		printf "."; sleep 2; \
	done; \
	echo " timed out"; $(COMPOSE) logs --tail=50 $(PG_SERVICE); exit 1

down: check-env  ## Stop Postgres (keeps the named volume)
	$(COMPOSE) down

psql: check-env  ## Open a psql shell against the dev database
	$(COMPOSE) exec $(PG_SERVICE) psql -U "$(POSTGRES_USER)" -d "$(POSTGRES_DB)"

db-check: check-env  ## Verify schemas, bi_reader role, and its grants
	@$(COMPOSE) exec -T $(PG_SERVICE) psql -v ON_ERROR_STOP=1 -v bi_user="$(BI_READER_USER)" \
		-U "$(POSTGRES_USER)" -d "$(POSTGRES_DB)" < docker/checks/db_check.sql

db-reset: check-env  ## Destroy the database volume and re-initialise from scratch
	$(COMPOSE) down -v
	$(MAKE) up

generate: ## Generate the full-scale synthetic dataset into data/raw
	$(UV) run ingest generate --force

generate-small: ## Generate a CI-sized dataset (5% scale)
	$(UV) run ingest generate --scale 0.05 --force

generate-late: ## Generate with a withheld late-arriving delta batch
	$(UV) run ingest generate --late-batch --force

ingest: check-env ## Load CSVs + FX rates into the raw schema
	$(UV) run ingest all

ingest-csv: check-env ## Load only the CSVs into the raw schema
	$(UV) run ingest csv

ingest-fx: check-env ## Fetch and load only the FX rates
	$(UV) run ingest fx

# Month-end dates for the replay, always ending on REPLAY_END itself so the
# final step leaves raw.customers at the same state a plain load would.
define REPLAY_DATES_PY
import sys
from datetime import date, timedelta

start, end, step = sys.argv[1], sys.argv[2], int(sys.argv[3])
start, end = date.fromisoformat(start), date.fromisoformat(end)
dates, y, m = [], start.year, start.month
while True:
    nm_y, nm_m = (y + 1, 1) if m == 12 else (y, m + 1)
    month_end = date(nm_y, nm_m, 1) - timedelta(days=1)
    if month_end >= end:
        break
    if month_end >= start:
        dates.append(month_end)
    for _ in range(step):
        y, m = (y + 1, 1) if m == 12 else (y, m + 1)
dates.append(end)
print("\n".join(d.isoformat() for d in dates))
endef
export REPLAY_DATES_PY

replay-dates:  ## Print the as-of dates `make replay` would walk
	@$(UV) run python -c "$$REPLAY_DATES_PY" $(REPLAY_START) $(REPLAY_END) $(REPLAY_STEP_MONTHS)

replay: check-env  ## Replay the loader timeline to build real SCD2 snapshot history
	@# The snapshots read the staging views, which need not exist yet on a fresh
	@# database. They are views over raw, so each as-of load shows through without
	@# rebuilding them per step.
	@echo "building staging views"
	@$(DBT) run --quiet --select staging
	@echo "resetting snapshot history"
	@$(COMPOSE) exec -T $(PG_SERVICE) psql -q -v ON_ERROR_STOP=1 \
		-U "$(POSTGRES_USER)" -d "$(POSTGRES_DB)" \
		-c "drop table if exists snapshots.snap_customers, snapshots.snap_products;"
	@dates=$$($(UV) run python -c "$$REPLAY_DATES_PY" \
		$(REPLAY_START) $(REPLAY_END) $(REPLAY_STEP_MONTHS)); \
	total=$$(echo "$$dates" | wc -l | tr -d ' '); step=0; \
	for d in $$dates; do \
		step=$$((step + 1)); \
		printf "  [%2d/%2d] %s\n" "$$step" "$$total" "$$d"; \
		$(UV) run ingest csv --only customers --as-of "$$d" > /dev/null || exit 1; \
		$(DBT) snapshot --quiet --vars "{snapshot_as_of: $$d}" || exit 1; \
	done
	@echo "restoring current customer state"
	@$(UV) run ingest csv --only customers > /dev/null

dbt-deps: ## Install dbt packages
	$(DBT) deps

dbt-build: check-env ## Run dbt build (models + tests + snapshots)
	$(DBT) build

dbt-test: check-env ## Run dbt tests only
	$(DBT) test

freshness: check-env ## Check source freshness against _loaded_at
	$(DBT) source freshness

docs: check-env ## Generate and serve dbt docs
	$(DBT) docs generate

lint:  ## Run ruff and sqlfluff
	$(UV) run ruff check .
	$(UV) run ruff format --check .
	@# Lint the whole warehouse, matching the pre-commit hook's ^warehouse/.*\.sql$$
	@# exactly. Scoping this to models/ let snapshot and singular-test SQL through
	@# `make lint` only to fail at commit time. target/ and dbt_packages/ are
	@# excluded by .sqlfluffignore.
	@if compgen -G "warehouse/**/*.sql" > /dev/null; then \
		$(UV) run sqlfluff lint warehouse; \
	else \
		echo "sqlfluff: no SQL yet, skipping"; \
	fi

format:  ## Auto-fix formatting
	$(UV) run ruff check --fix .
	$(UV) run ruff format .

test: lint ## Lint + dbt build + pytest
	@if [ -f warehouse/dbt_project.yml ] && [ -f .env ]; then $(DBT) build; fi
	$(UV) run pytest

all:  ## Full pipeline from an empty database
	$(MAKE) up
	$(MAKE) generate
	$(MAKE) ingest
	$(MAKE) dbt-deps
	$(MAKE) replay
	$(MAKE) dbt-build
	$(MAKE) docs

clean:  ## Remove generated data and caches
	rm -rf data/raw/*.csv .pytest_cache .ruff_cache warehouse/target warehouse/logs
