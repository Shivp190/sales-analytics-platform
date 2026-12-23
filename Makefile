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

# How recipes reach the database. Locally that is psql inside the compose
# container, so no client is needed on the host. A GitHub Actions `services:`
# container belongs to no compose project, so `compose exec` cannot find it:
# CI sets PSQL_LOCAL=1 to use the runner's own client over TCP instead.
ifeq ($(PSQL_LOCAL),1)
PSQL = PGPASSWORD="$(POSTGRES_PASSWORD)" psql -h "$(POSTGRES_HOST)" -p "$(POSTGRES_PORT)" \
	-U "$(POSTGRES_USER)" -d "$(POSTGRES_DB)"
else
PSQL = $(COMPOSE) exec -T $(PG_SERVICE) psql -U "$(POSTGRES_USER)" -d "$(POSTGRES_DB)"
endif

.PHONY: help install check-env up down psql db-check db-reset generate \
        generate-small generate-late ingest ingest-csv ingest-fx replay replay-dates \
        verify-incremental dq dq-publish dq-summary dq-breakage db-init docs-serve \
        data-dictionary \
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

# Applies the schema and role bootstrap to a database the container entrypoint
# never ran against. docker-compose runs docker/initdb/ automatically on first
# start; a GitHub Actions `services:` container ignores that directory entirely,
# so CI calls this instead. Uses a local psql client rather than `compose exec`,
# because in CI there is no compose project to exec into.
db-init: check-env  ## Create schemas and the bi_reader role via a local psql client
	@command -v psql > /dev/null || { \
		echo "error: psql not found. db-init targets a database with no container"; \
		echo "       entrypoint (CI). For local development use 'make up', which"; \
		echo "       runs docker/initdb/ automatically."; \
		exit 1; \
	}
	@PGPASSWORD="$(POSTGRES_PASSWORD)" psql -v ON_ERROR_STOP=1 -q \
		-h "$(POSTGRES_HOST)" -p "$(POSTGRES_PORT)" \
		-U "$(POSTGRES_USER)" -d "$(POSTGRES_DB)" \
		-f docker/initdb/01_schemas.sql
	@PGPASSWORD="$(POSTGRES_PASSWORD)" psql -v ON_ERROR_STOP=1 -q \
		-h "$(POSTGRES_HOST)" -p "$(POSTGRES_PORT)" \
		-U "$(POSTGRES_USER)" -d "$(POSTGRES_DB)" \
		-v bi_user="$(BI_READER_USER)" \
		-v bi_password="$(BI_READER_PASSWORD)" \
		-v owner="$(POSTGRES_USER)" \
		-v db_name="$(POSTGRES_DB)" \
		-f docker/sql/bi_reader.sql
	@echo "schemas and bi_reader ready on $(POSTGRES_HOST):$(POSTGRES_PORT)/$(POSTGRES_DB)"

db-check: check-env  ## Verify schemas, bi_reader role, and its grants
	@$(PSQL) -v ON_ERROR_STOP=1 -v bi_user="$(BI_READER_USER)" < docker/checks/db_check.sql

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

# Each step rebuilds stg_customers before snapshotting. Staging is materialised
# as tables (see dbt_project.yml), so unlike a view it does not show the new
# as-of load through on its own — without the rebuild every step would snapshot
# the same stale state and the history would be empty. Tests are excluded from
# the per-step build; `make dbt-build` runs them once at the end.
replay: check-env  ## Replay the loader timeline to build real SCD2 snapshot history
	@# The snapshots read the staging models, which need not exist yet on a fresh
	@# database.
	@echo "building staging models"
	@$(DBT) run --quiet --select staging
	@echo "resetting snapshot history"
	@$(PSQL) -q -v ON_ERROR_STOP=1 \
		-c "drop table if exists snapshots.snap_customers, snapshots.snap_products;"
	@dates=$$($(UV) run python -c "$$REPLAY_DATES_PY" \
		$(REPLAY_START) $(REPLAY_END) $(REPLAY_STEP_MONTHS)); \
	total=$$(echo "$$dates" | wc -l | tr -d ' '); step=0; \
	for d in $$dates; do \
		step=$$((step + 1)); \
		printf "  [%2d/%2d] %s\n" "$$step" "$$total" "$$d"; \
		$(UV) run ingest csv --only customers --as-of "$$d" > /dev/null || exit 1; \
		$(DBT) build --quiet --exclude-resource-type test \
			--select stg_customers stg_products snap_customers snap_products \
			--vars "{snapshot_as_of: $$d}" || exit 1; \
	done
	@echo "restoring current customer state"
	@$(UV) run ingest csv --only customers > /dev/null

# PLAN.md Phase 6, condition 4: an incremental run after a late-arriving batch
# must land on the same totals as a full refresh. The generator's --late-batch
# mode withholds 1.5% of orders into orders_late.csv / order_lines_late.csv
# precisely so this can be proved rather than asserted.
#
# Restores the canonical dataset when it finishes. The delta loads under its own
# _source_file, and the loader only clears the file it is loading -- so a later
# plain `make ingest` would reload a full orders.csv while the *_late.csv rows
# sat there untouched, double-counting 873 orders and 2,682 lines in raw.
# Staging's dedupe hides that in the totals, which is exactly why it has to be
# cleaned up here rather than left for someone to notice.
verify-incremental: check-env  ## Prove an incremental fact run equals a full refresh
	@echo "1/7 generating with a withheld late batch"
	@$(UV) run ingest generate --late-batch --force > /dev/null
	@echo "2/7 loading the main batch only"
	@$(UV) run ingest csv > /dev/null
	@$(DBT) run --quiet --select staging
	@$(DBT) run --quiet --full-refresh --select fact_sales fact_returns
	@echo "3/7 loading the withheld delta"
	@$(UV) run ingest csv --include-delta > /dev/null
	@$(DBT) run --quiet --select staging
	@echo "4/7 incremental run"
	@$(DBT) run --quiet --select fact_sales fact_returns
	@$(PSQL) -q -v ON_ERROR_STOP=1 < docker/checks/incremental_capture.sql
	@echo "5/7 full refresh of the same data"
	@$(DBT) run --quiet --full-refresh --select fact_sales fact_returns
	@echo "6/7 comparing"
	@$(PSQL) -q -v ON_ERROR_STOP=1 < docker/checks/incremental_compare.sql
	@echo "7/7 restoring the canonical dataset"
	@$(UV) run ingest generate --force > /dev/null
	@$(UV) run ingest csv > /dev/null
	@$(PSQL) -q -v ON_ERROR_STOP=1 \
		-c "delete from raw.orders where _source_file = 'orders_late.csv';" \
		-c "delete from raw.order_lines where _source_file = 'order_lines_late.csv';"
	@$(DBT) run --quiet --select staging
	@$(DBT) run --quiet --full-refresh --select fact_sales fact_returns

dbt-deps: ## Install dbt packages
	$(DBT) deps

dbt-build: check-env ## Run dbt build (models + tests + snapshots)
	$(DBT) build

dbt-test: check-env ## Run dbt tests only
	$(DBT) test

freshness: check-env ## Check source freshness against _loaded_at
	$(DBT) source freshness

# --- data quality -----------------------------------------------------------

# Freshness is allowed to fail without stopping the run: a stale source is a
# finding to record, not a reason to skip recording everything else. `-` tells
# make to carry on, and the outcome still lands in audit.dq_results.
dq: check-env  ## Run freshness + build and publish every outcome to audit.dq_results
	-@$(DBT) source freshness
	@$(UV) run ingest dq-publish --sources
	-@$(DBT) build
	@$(UV) run ingest dq-publish
	@$(UV) run ingest dq-summary

dq-publish: check-env  ## Publish the last dbt run's artifacts to audit.dq_results
	$(UV) run ingest dq-publish

dq-summary: check-env  ## Show recent warnings and failures from audit.dq_results
	$(UV) run ingest dq-summary

dq-breakage: check-env  ## Break the data on purpose and show the tests catching it
	@$(PSQL) -q -v ON_ERROR_STOP=1 < docker/checks/dq_breakage.sql
	@echo ""
	@echo "running the suite against deliberately broken data"
	-@$(DBT) build
	@$(UV) run ingest dq-publish
	@echo ""
	@echo "restoring"
	@$(UV) run ingest csv > /dev/null
	@$(DBT) build --quiet > /dev/null
	@echo "restored; audit.dq_results keeps the record of what failed"

# --static additionally writes target/static_index.html: the same site with the
# manifest and catalog inlined, so it can be published as a single file with no
# server and no relative fetches. That is what goes to GitHub Pages.
docs: check-env ## Generate dbt docs, including a self-contained static page
	$(DBT) docs generate --static

docs-serve: check-env ## Serve the dbt docs site locally
	$(DBT) docs serve

# Derived from the same YAML dbt reads, joined with the catalogue's real column
# types. A dictionary maintained by hand is wrong within a month.
data-dictionary: check-env ## Regenerate docs/data_dictionary.md from dbt's artifacts
	$(DBT) docs generate --static --quiet
	$(UV) run ingest data-dictionary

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
	$(MAKE) data-dictionary

clean:  ## Remove generated data and caches
	rm -rf data/raw/*.csv .pytest_cache .ruff_cache warehouse/target warehouse/logs
