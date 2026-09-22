# CLAUDE.md — Sales Analytics Platform

## What this is
End-to-end sales analytics platform: synthetic + API data → Python ingestion → PostgreSQL → dbt dimensional warehouse → data quality tests → Power BI executive dashboard. Portfolio flagship; code quality, testing, and documentation matter as much as features.

## Stack
- Python 3.12, managed with `uv`
- PostgreSQL 16 (Docker)
- dbt-core + dbt-postgres, packages: dbt_utils, dbt_expectations, dbt_date
- pytest, ruff, sqlfluff (postgres dialect, dbt templater), pre-commit
- GitHub Actions CI
- Power BI Desktop (built manually by me; you write the semantic layer, DAX, and specs)

## Repo layout
```
ingestion/        generate/ (synthetic data), extract/ (API clients), load/ (Postgres loaders), cli.py
warehouse/        dbt project: models/{staging,intermediate,marts/core,marts/kpi}, snapshots/, tests/, macros/, seeds/
tests/            pytest for ingestion
bi/powerbi/       measures.dax, theme.json, dashboard_spec.md, PBIP project (when built)
docs/             architecture.md, kpi_definitions.md, data_dictionary.md, adr/
data/raw/         generated CSVs (gitignored)
```

## Commands
- `make up` / `make down` — start/stop Postgres
- `make generate` — generate synthetic CSVs
- `make ingest` — load CSVs + API data into `raw` schema
- `make dbt-build` — `dbt build` (models + tests + snapshots)
- `make test` — pytest + dbt build + sqlfluff lint
- `make docs` — `dbt docs generate`
- `make all` — full pipeline from empty DB

## Conventions
- Schemas: `raw` (loaded as-is), `staging`, `intermediate`, `marts`, `kpi`, `audit`
- Model prefixes: `stg_`, `int_`, `dim_`, `fact_`, `kpi_`
- Surrogate keys via `dbt_utils.generate_surrogate_key`; `*_key` = surrogate, `*_id` = natural
- SQL: lowercase keywords, CTE-first style, one model per file, no `select *` in marts
- Every model has a YAML entry with description, column descriptions, and tests. Every PK gets `unique` + `not_null`; every FK gets `relationships`.
- Money stored as `numeric(12,2)` in USD after FX conversion; original currency retained
- Secrets only via `.env` (never committed); `.env.example` kept current
- Ingestion is idempotent: rerunning a load must not duplicate rows
- Conventional commits (`feat:`, `fix:`, `test:`, `docs:`, `chore:`)

## Rules for you
- Work one phase of PLAN.md at a time. Stop at the phase's "Done when" and show me results before continuing.
- Run `make test` before declaring anything done. Don't weaken or delete a failing test to make it pass; tell me why it fails.
- KPI logic must match `docs/kpi_definitions.md` exactly. If a definition is ambiguous, ask.
- Update docs in the same change as the code they describe.
