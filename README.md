# Sales Analytics Platform

End-to-end analytics engineering project: deterministic synthetic sales data plus a real FX API,
ingested with Python into PostgreSQL, modelled into a dimensional warehouse with dbt, tested for
data quality, and surfaced in a Power BI executive dashboard.

> Status: **Phase 4 — dbt staging**. See [PLAN.md](PLAN.md) for the full build plan.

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

## Synthetic data

`make generate` writes eight CSVs to `data/raw/` (gitignored) covering
2023-01-01 → 2026-08-31 — about **264k rows** in ~2 seconds.

| File | Rows | Grain |
|---|---:|---|
| `regions.csv` | 7 | sales territory (country → region → territory) |
| `products.csv` | 400 | product |
| `product_price_history.csv` | 1,197 | product × price period |
| `customers.csv` | 8,000 | customer, as at signup |
| `customer_changes.csv` | 401 | segment / territory change event |
| `orders.csv` | 58,186 | order |
| `order_lines.csv` | 179,970 | order line |
| `returns.csv` | 16,169 | returned order line |

```bash
make generate           # full scale
make generate-small     # 5% scale, for CI
make generate-late      # withhold a delta batch into orders_late.csv
uv run ingest generate --scale 0.5 --seed 7 --out /tmp/data --force
```

**Deterministic.** Every random draw comes from a named stream derived from one
seed via `numpy.random.SeedSequence`, so the same seed produces byte-identical
CSVs, and the streams are independent — changing the customer count leaves
`products.csv` untouched. Both properties are tested.

**Realistic, by construction.** Orders are not sampled directly; they emerge from
a per-customer monthly activity model, so the business characteristics follow from
one mechanism rather than three faked signals:

| Property | Value in the shipped dataset |
|---|---|
| Q4 seasonal peak | Q4 averages 1.4× the Jan–Sep monthly average, peaking in December |
| YoY order growth | +17.6% (2024), +14.7% (2025) — PLAN's 12–18% band |
| Cohort retention | 60% at month 1 → 37% at month 6 → 22% at month 12 |
| Return rate | 6.2%–11.7% by category, 8.1% overall (unit-weighted) |
| Currencies | USD, CAD, MXN, GBP, EUR via a local price book, converted to USD downstream |

**Deliberately dirty.** ~1.2% of rows carry one of seven documented defects —
duplicate lines, negative quantities, orphan product ids, null emails, messy
casing, late-arriving records. Every one is recorded in
[`docs/data_quality_injections.md`](docs/data_quality_injections.md) and, with the
exact affected row ids, in `data/raw/_injection_manifest.json`, so Phase 4 can
reconcile its rejected-row counts automatically instead of by inspection.

## Ingestion

`make ingest` loads every CSV plus live ECB exchange rates into the `raw` schema —
about **268k rows** in ~5 seconds.

```bash
make ingest          # CSVs + FX in one batch
make ingest-csv      # CSVs only
make ingest-fx       # FX rates only
uv run ingest csv --as-of 2024-06-30      # customer state at a point in time
uv run ingest csv --include-delta         # also load the late-arriving batch
```

**Raw is a faithful copy.** Every source column lands as `text`, uncast and
uncleaned, alongside four metadata columns — `_loaded_at`, `_source_file`,
`_batch_id`, `_source_row_number` — so any row traces back to the exact line of
the file and the batch that produced it. All cleaning is dbt's job.

`_source_row_number` also makes deduplication deterministic. Every row in a
batch shares one `_loaded_at`, so ordering a dedupe on the timestamp alone is a
total tie and the surviving row would be whatever the scan happened to yield —
the same input could produce different numbers on different runs.

**Loads are idempotent.** Each load deletes the rows previously loaded from the
same `_source_file` and copies the file again, in one transaction. Rerunning
`make ingest` leaves every row count unchanged. Scoping the delete to the source
file rather than truncating is what lets one table hold several files — `orders.csv`
and the late-arriving `orders_late.csv` coexist, and reloading either leaves the
other alone.

**Customer state is replayed, not copied.** `raw.customers` is materialised from
`customers.csv` (state at signup) plus `customer_changes.csv` applied forward.
`--as-of DATE` stops the replay early, which is how Phase 5 walks the timeline so
`dbt snapshot` builds genuine SCD2 history.

**FX rates come from the live API.** The Frankfurter client fetches ECB reference
rates a year at a time, retrying transport failures, timeouts, 429 and 5xx with
exponential backoff — but never a 4xx, which is a bad request rather than a
transient fault. The ECB publishes on **business days only**, so `raw.fx_rates`
has weekend and holiday gaps by design; forward-filling onto a daily spine is
staging's job.

**Every load is audited.** `audit.load_log` records one row per table per batch
with row count, status, duration, and any error. It writes on its own
autocommitting connection, so a failed load's record survives the rollback of the
data transaction that failed.

```sql
select batch_id, table_name, row_count, status, duration_seconds
from audit.load_log order by load_id desc limit 10;
```

## Warehouse — staging

`make dbt-build` builds 11 staging views and runs 120 tests.

```bash
make dbt-deps      # install dbt_utils, dbt_expectations, dbt_date
make dbt-build     # models + tests
make freshness     # source freshness against _loaded_at
make docs          # dbt docs
```

Staging casts every raw text column to its real type, trims and re-cases text,
deduplicates on the natural key, and splits rows that fail a hard rule into a
`_rejected` model rather than dropping them.

| Concern | Handling |
|---|---|
| Duplicate rows | Deduplicated on the natural key, keeping the most recent `_loaded_at` |
| Casing / whitespace | Trimmed and normalised — raw fragments 5 product categories into 20+ |
| Blank emails | Become `null`, tested at **warn** severity since ~1.5% are missing by design |
| Negative quantities | → `stg_order_lines_rejected` |
| Orphan product ids | → `stg_order_lines_rejected` |
| Returns against a rejected line | → `stg_returns_rejected` (the cascade) |
| FX business-day gaps | Carried forward onto a full daily spine, with `is_carried_forward` |

**Rejected rows reconcile to the manifest.** `tests/test_staging.py` asserts the
`_rejected` models contain exactly the row ids the generator recorded in
`_injection_manifest.json` — not just matching counts, the same rows — and that
clean + rejected equals the distinct raw count, so nothing vanishes silently.

```
negative_quantity  716   orphan_product_id  538   (manifest: 716 / 538)
raw 179,970 -> 179,075 distinct -> 177,821 clean + 1,254 rejected
```

**The FX spine is the load-bearing bit.** The ECB publishes on business days
only, so `raw.fx_rates` covers 938 of 1,339 days. `stg_fx_rates` carries each
currency's last rate forward onto every calendar day and adds USD at par —
without it, roughly two days in seven of revenue would lose its exchange rate.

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
| `make generate` | Generate synthetic CSVs (full scale) |
| `make generate-small` | Generate a 5%-scale dataset for CI |
| `make generate-late` | Generate with a withheld late-arriving batch |
| `make ingest` | Load CSVs + FX rates into `raw` |
| `make ingest-csv` / `make ingest-fx` | Load one source only |
| `make dbt-deps` | Install dbt packages |
| `make dbt-build` | `dbt build` (models + tests + snapshots) |
| `make freshness` | Source freshness on `_loaded_at` |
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

`make test` runs ruff, sqlfluff (dbt templater), `dbt build`, and pytest.

Tests that need a live database are marked `integration` and **skip** (rather than fail) when
Postgres is unreachable, so `make test` works on a clean checkout:

```bash
uv run pytest                      # everything; integration tests skip if the DB is down
uv run pytest -m "not integration" # unit tests only
```

## License

MIT
