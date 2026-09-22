# Architecture

> Stub — filled in progressively; the full diagram and narrative land in Phase 11.

## Layers

| Layer | Schema | Built by | Phase |
|---|---|---|---|
| Source | — | synthetic generator + Frankfurter FX API | 2 |
| Raw | `raw` | Python loaders (text-typed, as-is, with load metadata) | 3 |
| Staging | `staging` | dbt views: cast, trim, dedupe, rename, reject bad rows | 4 |
| Intermediate | `intermediate` | dbt: reusable business logic | 5–6 |
| Marts | `marts` | dbt: `dim_*` (SCD2 snapshots) and `fact_*` (incremental) | 5–6 |
| KPI | `kpi` | dbt: monthly KPI models + executive summary | 7 |
| Audit | `audit` | load log and data-quality results | 3, 8 |
| BI | — | Power BI connecting as `bi_reader` | 10 |

## Physical setup (Phase 1)

PostgreSQL 16 runs in Docker (`docker-compose.yml`) on the host port from `POSTGRES_PORT`,
backed by the named volume `sales_analytics_pgdata` and gated by a `pg_isready` healthcheck.
The container's first start executes `docker/initdb/`:

| Script | Creates |
|---|---|
| `01_schemas.sql` | the six schemas above, each commented; revokes `CREATE` on `public` |
| `02_bi_reader.sh` | the `bi_reader` login role, its grants, and default privileges |

Two roles exist by design:

- **owner** (`POSTGRES_USER`) — used by the Python loaders and by dbt; owns every object.
- **`bi_reader`** — read-only, `USAGE` + `SELECT` on `marts` and `kpi` only. Power BI connects
  as this role so a dashboard can never reach raw or intermediate data, and can never write.

Init scripts only run against an empty volume; `make db-reset` recreates it.

## Principles

- Raw is immutable and reloadable; all cleaning happens in dbt.
- Rows failing hard rules go to `stg_*_rejected`, never silently dropped.
- Dimension history is preserved (SCD Type 2); facts join the dimension version
  valid at transaction time.
- Every model is documented and tested in YAML alongside its SQL.
