# Sales Analytics Platform

A multi-currency sales business wants to know what it earned, at what margin, to
whom, and what came back — sliced by region, category and customer segment, with
last year to compare against. Answering that honestly is harder than it sounds:

- **Customers change.** Someone who bought as a Consumer in 2023 and as an
  Enterprise account in 2025 must have each order counted under the segment they
  held *at the time*, or every historical comparison silently restates itself.
- **Costs change.** Margin computed against today's supplier cost rewrites last
  year's profitability every time a price moves.
- **Money is not one currency.** Orders are priced in five, from a local price
  book that drifts from spot FX, so converting to USD is the warehouse's job.
- **Data arrives late and wrong.** Records land weeks after the sale, quantities
  come through negative, product ids point at nothing.

This repository is an end-to-end answer: deterministic synthetic data plus a real
FX API, ingested with Python into PostgreSQL, modelled into a dimensional
warehouse with dbt, tested at every layer, and surfaced through a documented
Power BI semantic layer.

> Status: **the pipeline is complete; the Power BI report is scaffolded and has not
> yet been opened in Desktop**. What is left is under "Remaining for v1" in
> [PLAN.md](PLAN.md).

```
178k fact rows · 44 months · 5 currencies · 397 dbt tests · 221 pytest tests
```

## Worth a look

- **Every order keeps the facts of its day.** Customer segment and product cost come from the version in effect on the order date, so history never quietly restates itself. [Why](docs/adr/0001-scd2-via-replayed-snapshots.md)
- **Late data is proved to land.** `make verify-incremental` withholds a batch, loads it late, and checks the result equals a full rebuild. [Why](docs/adr/0002-incremental-facts-on-load-timestamp.md)
- **Bad rows are kept and counted.** Rejected rows must match, id by id, the defects the generator planted. [Why](docs/adr/0004-rejected-rows-are-kept.md)
- **The tests have been watched failing.** `make dq-breakage` corrupts the data four ways, and a different kind of check catches each one.

The [walkthrough](docs/walkthrough.md) goes through every layer in detail.

## Architecture

```mermaid
flowchart LR
    subgraph sources[Sources]
        gen[Synthetic generator<br/>seeded, deterministic]
        fx[Frankfurter API<br/>ECB reference rates]
    end

    subgraph ingest[Python ingestion]
        cli["ingest generate / csv / fx<br/>idempotent, batch-logged"]
    end

    subgraph pg[PostgreSQL 16]
        raw[(raw<br/>text-typed, as-loaded)]
        stg[(staging<br/>typed · deduped · rejected rows split)]
        snap[(snapshots<br/>SCD2 history via replay)]
        int[(intermediate<br/>SCD2 reconstruction · KPI joins)]
        marts[(marts<br/>dim_* SCD2 · fact_* incremental)]
        kpi[(kpi<br/>monthly · executive summary)]
        audit[(audit<br/>load_log · dq_results)]
    end

    bi[Power BI<br/>connects as bi_reader]

    gen --> cli
    fx --> cli
    cli --> raw
    raw --> stg
    stg --> snap
    snap --> int
    stg --> int
    int --> marts
    marts --> kpi
    kpi --> bi
    marts --> bi
    cli -.batch outcomes.-> audit
    kpi -.test outcomes.-> audit
```

## The star schema

`fact_sales` is at order-line grain; `fact_returns` links each return back to the
sale it came from and inherits that sale's dimension keys, so return rate works
by order-date cohort.

```mermaid
erDiagram
    dim_date ||--o{ fact_sales : "date_key"
    dim_customer ||--o{ fact_sales : "customer_key"
    dim_product ||--o{ fact_sales : "product_key"
    dim_region ||--o{ fact_sales : "region_key"

    dim_date ||--o{ fact_returns : "order_date_key (active)"
    dim_date ||--o{ fact_returns : "return_date_key (inactive)"
    dim_customer ||--o{ fact_returns : "customer_key"
    dim_product ||--o{ fact_returns : "product_key"
    dim_region ||--o{ fact_returns : "region_key"

    fact_sales ||--o{ fact_returns : "order_line_id"

    dim_date {
        int date_key PK "yyyymmdd"
        date date_day
        date month_start_date
        int fiscal_year_number
        bool is_weekend
        bool is_holiday
        int prior_year_date_key
    }
    dim_customer {
        varchar customer_key PK "hash(id, valid_from)"
        varchar customer_id "natural, repeats"
        varchar segment "SCD2"
        varchar territory_id "SCD2"
        date cohort_month
        date valid_from
        date valid_to
        bool is_current
    }
    dim_product {
        varchar product_key PK "hash(id, valid_from)"
        varchar product_id "natural, repeats"
        varchar category "SCD2"
        numeric list_price_usd "SCD2"
        numeric unit_cost_usd "SCD2"
        date valid_from
        date valid_to
        bool is_current
    }
    dim_region {
        varchar region_key PK
        varchar territory_id
        varchar country_name
        varchar region
        varchar currency_code
    }
    fact_sales {
        varchar sales_key PK
        varchar order_line_id UK "merge key"
        int quantity
        numeric net_revenue_usd
        numeric cogs_usd "cost at order date"
        numeric gross_margin_usd
        numeric fx_rate "rate at order date"
        bool is_cancelled
    }
    fact_returns {
        varchar return_key PK
        varchar return_id UK "merge key"
        int returned_quantity
        numeric refund_usd "rate at return date"
        varchar reason_code
    }
```

Every dimension carries an **unknown member** keyed `'-1'` (integer `-1` for
`dim_date`), so a fact whose reference does not resolve reports as "Unknown"
rather than dropping out of a total.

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

From a clean clone to a warehouse Power BI can connect to, in four commands.

**Prerequisites:** Docker, [uv](https://docs.astral.sh/uv/), and `make`. Python
itself is installed by uv. No local Postgres is needed — one runs in Docker.

```bash
git clone <repo-url> && cd sales-analytics-platform
cp .env.example .env          # set POSTGRES_PASSWORD and BI_READER_PASSWORD
make install                  # uv sync + pre-commit hooks
make all                      # everything below, in order
```

`make all` runs:

| Step | What it does | Roughly |
|---|---|---|
| `up` | Start Postgres 16, wait for healthy | 15s |
| `generate` | Write the seeded dataset to `data/raw/` | 3s |
| `ingest` | Load CSVs + fetch live FX into `raw` | 30s |
| `dbt-deps` | Install dbt packages | 5s |
| `replay` | Walk 44 month-ends building SCD2 history | 3–4 min |
| `dbt-build` | Models, snapshots and 397 tests | 6s |
| `docs` | dbt docs, including a self-contained page | 5s |
| `data-dictionary` | Regenerate `docs/data_dictionary.md` | 2s |

Expect one warning at the end — `not_null_stg_customers_email`, 120 rows. That
is by design: ~1.5% of customers have no email, the check is set to **warn**
rather than error, and `docs/data_quality_injections.md` records why.

Then verify and explore:

```bash
make db-check          # schemas, bi_reader role, and its grants
make dq-summary        # any warnings or failures, from audit.dq_results
make docs-serve        # browse the lineage graph and model docs
make psql              # a shell on the warehouse
```

```sql
select month_start_date, revenue_usd, gross_margin_pct, active_customers
from kpi.kpi_executive_summary order by month_start_date desc limit 6;
```

**Something went wrong?**

| Symptom | Cause |
|---|---|
| `error: .env not found` | `cp .env.example .env` |
| `container not found` on `make up` | Docker is not running |
| dbt cannot connect | `POSTGRES_PORT` in `.env` is taken; change it and `make db-reset` |
| FX step fails | Frankfurter is unreachable; the rest of the pipeline is offline-safe |
| three dimension tests fail | `make dbt-build` was run without `make replay` — see [the walkthrough](docs/walkthrough.md#testing-strategy) |

## KPIs

Every metric the warehouse publishes, with where it is valid.
[`docs/kpi_definitions.md`](docs/kpi_definitions.md) is the contract: the dbt
models and the DAX measures must both match it, and where they could disagree it
wins.

| KPI | Definition | Valid at |
|---|---|---|
| Revenue | Σ `net_revenue_usd`, after discounts, before returns | any grain |
| Net revenue after refunds | Revenue less refunds, by order-date cohort | any grain |
| Gross margin % | (Revenue − COGS) / Revenue, COGS at the cost valid on the order date | any grain |
| Units sold | Σ `quantity` | any grain |
| Average order value | Revenue / distinct orders | month × region × segment |
| Customer acquisition | Customers whose first **completed** order falls in the period | month × region × segment |
| Customer retention | Active in both prior and current month / active in prior month | month × region × segment |
| Return rate (units) | Returned units / units sold, by order-date cohort | any grain |
| Return rate (value) | Refunds / revenue, by order-date cohort | any grain |
| YoY growth | (Current − same period prior year) / same period prior year | month |

**Cancelled orders are excluded from all of them** — 1.83% of gross, $5,042,589.
`fact_sales` still carries them flagged, so cancellation rate stays answerable.

**Three of them carry no category breakdown**, and that absence is deliberate:
75.6% of orders contain more than one category, so an order cannot be attributed
to one. Offering the split would produce numbers that look authoritative and are
not.

## Design decisions

The four that shaped everything else, each with its own ADR:

| Decision | Why | ADR |
|---|---|---|
| Synthetic data, plus one real API | Control over shape and defects, freedom to publish, and a genuine extract step with retries and gaps | [0003](docs/adr/0003-synthetic-data-with-a-real-api.md) |
| SCD2 history by replaying the loader | `raw.customers` holds one point in time; snapshotting a single load would give every customer one version, and the SCD2 tests would pass while proving nothing | [0001](docs/adr/0001-scd2-via-replayed-snapshots.md) |
| Facts incremental on the load timestamp | Late-arriving records have old order dates, so a business-date watermark skips them silently | [0002](docs/adr/0002-incremental-facts-on-load-timestamp.md) |
| Bad rows rejected, not dropped | A `where` clause makes the volume of bad data invisible, and a bug rejecting 30% looks like one rejecting 1% | [0004](docs/adr/0004-rejected-rows-are-kept.md) |

Two more are documented in [architecture.md](docs/architecture.md) rather than
as ADRs, because they are consequences rather than choices: **staging
materialises as tables** (Postgres cannot estimate selectivity through a window
function, which turned one join into a 300-second query), and **distribution
checks switch off below half scale** (variance, not magnitude, is what breaks
them on a small dataset).

## Repo layout

```
.github/workflows/  ci.yml — the whole pipeline on every PR, plus Pages
ingestion/
  generate/         synthetic data: reference, products, customers, orders, returns, dirty
  extract/          Frankfurter FX client with retries and backoff
  load/             Postgres loaders, idempotent by _source_file; audit.load_log
  quality/          dbt artifacts -> audit.dq_results; data dictionary generator
  cli.py            `ingest` — generate, csv, fx, all, dq-publish, data-dictionary
docker/
  initdb/           schema + role bootstrap, run by the container entrypoint
  sql/              shared SQL both the entrypoint and `make db-init` apply
  checks/           db_check, incremental capture/compare, dq_breakage
warehouse/          dbt: models/{staging,intermediate,marts/core,marts/kpi},
                    snapshots/, tests/ (singular), macros/, seeds/ (KPI fixtures)
tests/              pytest: generate, load, staging, dimensions, facts, kpis, dq, Power BI project
bi/powerbi/         SalesAnalytics.pbip (model + report), measures.dax, theme.json,
                    dashboard_spec.md, setup_guide.md, generate_pbip.py
docs/               architecture, kpi_definitions, data_dictionary, adr/
data/raw/           generated CSVs (gitignored)
```

## Documentation

- [Walkthrough](docs/walkthrough.md) — every layer in detail, plus make targets, CI and the testing strategy
- [Architecture](docs/architecture.md)
- [KPI definitions](docs/kpi_definitions.md) — the contract the models and DAX must both match
- [Dashboard specification](bi/powerbi/dashboard_spec.md) and [Power BI setup guide](bi/powerbi/setup_guide.md)
- [Data dictionary](docs/data_dictionary.md) — generated from the dbt YAML by
  `make data-dictionary`; every one of 31 models and their columns
- [Data quality injections](docs/data_quality_injections.md) — what the generator
  deliberately breaks, and how much of it
- Architecture decision records:
  - [ADR-0001 — SCD2 history from a replayed loader timeline](docs/adr/0001-scd2-via-replayed-snapshots.md)
  - [ADR-0002 — Incremental facts keyed on the load timestamp](docs/adr/0002-incremental-facts-on-load-timestamp.md)
  - [ADR-0003 — Synthetic data, plus one real API](docs/adr/0003-synthetic-data-with-a-real-api.md)
  - [ADR-0004 — Bad rows are rejected, not dropped](docs/adr/0004-rejected-rows-are-kept.md)

## License

[MIT](LICENSE)
