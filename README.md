# Sales Analytics Platform

End-to-end analytics engineering project: deterministic synthetic sales data plus a real FX API,
ingested with Python into PostgreSQL, modelled into a dimensional warehouse with dbt, tested for
data quality, and surfaced in a Power BI executive dashboard.

> Status: **Phase 0 — scaffold**. See [PLAN.md](PLAN.md) for the full build plan.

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

## Repo layout

```
ingestion/     generate/ (synthetic data), extract/ (API clients), load/ (Postgres loaders), cli.py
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

_To be filled in as phases land: pytest for ingestion, dbt schema + singular tests for the warehouse,
dbt_expectations for distributions, and reconciliation tests between facts and cleaned staging._

## License

MIT
