# Sales Analytics Platform

End-to-end analytics engineering project: deterministic synthetic sales data plus a real FX API,
ingested with Python into PostgreSQL, modelled into a dimensional warehouse with dbt, tested for
data quality, and surfaced in a Power BI executive dashboard.

> Status: **Phase 1 — Docker + Postgres**. See [PLAN.md](PLAN.md) for the full build plan.

## Architecture

```
synthetic generator ─┐
                     ├─► Python ingestion ─► PostgreSQL (raw) ─► dbt ─► staging ─► intermediate ─► marts ─► kpi ─► Power BI
Frankfurter FX API ──┘                                                                      └─► data quality tests + audit
```

_(Mermaid diagram and star-schema ERD land in Phase 11.)_

## Stack

| Layer | Tooling |
|---|---|
| Language / env | Python 3.12, `uv` |
| Database | PostgreSQL 16 (Docker) |
| Transformation | dbt-core + dbt-postgres, dbt_utils, dbt_expectations, dbt_date |
| Quality | pytest, dbt tests, ruff, sqlfluff, pre-commit |
| CI | GitHub Actions |
| BI | Power BI Desktop (PBIP) |

## Quickstart

```bash
git clone <repo-url> && cd sales-analytics-platform
cp .env.example .env          # adjust credentials
make install                  # uv sync + pre-commit hooks
make all                      # Postgres -> generate -> ingest -> dbt build -> docs
```

## Database

`make up` starts PostgreSQL 16 in Docker and blocks until the container reports healthy.
The host port comes from `POSTGRES_PORT` in `.env` (default `5433`, chosen to avoid clashing
with a local Postgres on 5432). Data lives in the named volume `sales_analytics_pgdata`, so
`make down` is safe; `make db-reset` destroys the volume and re-runs initialisation.

On first start, `docker/initdb/` creates:

- the six schemas — `raw`, `staging`, `intermediate`, `marts`, `kpi`, `audit` — each with a
  `COMMENT` describing its role
- `bi_reader`, the read-only login role Power BI connects as. It gets `USAGE` + `SELECT` on
  `marts` and `kpi` only, plus `ALTER DEFAULT PRIVILEGES` so tables dbt creates later are
  readable without re-granting. It has no access to `raw`, `staging`, `intermediate`, or
  `audit`, and cannot create objects anywhere.

```bash
make up         # start and wait for healthy
make db-check   # print schemas, the bi_reader role, and its privileges
make psql       # interactive shell as the owner role
make down       # stop, keeping data
make db-reset   # destroy the volume and re-initialise
```

Because init scripts only run against an **empty** volume, changing anything in
`docker/initdb/` requires `make db-reset` to take effect.

## Repo layout

```
ingestion/     generate/ (synthetic data), extract/ (API clients), load/ (Postgres loaders), cli.py
docker/        initdb/ (schema + role bootstrap), checks/ (verification SQL)
warehouse/     dbt project: models/{staging,intermediate,marts/core,marts/kpi}, snapshots/, tests/, macros/, seeds/
tests/         pytest suite for ingestion
bi/powerbi/    measures.dax, theme.json, dashboard_spec.md, PBIP project
docs/          architecture.md, kpi_definitions.md, data_dictionary.md, adr/
data/raw/      generated CSVs (gitignored)
```

## Make targets

| Target | Purpose |
|---|---|
| `make install` | Sync `uv` env, install pre-commit hooks |
| `make up` / `make down` | Start / stop Postgres |
| `make psql` | psql shell as the owner role |
| `make db-check` | Verify schemas, `bi_reader` role, and grants |
| `make db-reset` | Destroy the volume and re-initialise |
| `make generate` | Generate synthetic CSVs |
| `make ingest` | Load CSVs + FX rates into `raw` |
| `make dbt-build` | `dbt build` (models + tests + snapshots) |
| `make test` | ruff + sqlfluff + pytest (+ dbt build) |
| `make docs` | `dbt docs generate` |
| `make all` | Full pipeline from an empty DB |

## Documentation

- [Architecture](docs/architecture.md)
- [KPI definitions](docs/kpi_definitions.md)
- [Data dictionary](docs/data_dictionary.md)
- [Architecture decision records](docs/adr/)

## Testing strategy

_Filled in as phases land: pytest for ingestion, dbt schema + singular tests for the warehouse,
dbt_expectations for distributions, and reconciliation tests between facts and cleaned staging._

Tests that need a live database are marked `integration` and **skip** (rather than fail) when
Postgres is unreachable, so `make test` works on a clean checkout:

```bash
uv run pytest                      # everything; integration tests skip if the DB is down
uv run pytest -m "not integration" # unit tests only
```

## License

MIT
