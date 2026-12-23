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
| three dimension tests fail | `make dbt-build` was run without `make replay` — see below |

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

`make dbt-build` builds 11 staging tables and runs 120 tests.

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

## Warehouse — dimensions

`make dbt-build` builds four dimensions in `marts` on top of two dbt snapshots
and four intermediate views, and runs 254 tests in total.

| Dimension | Grain | Type |
|---|---|---|
| `dim_customer` | customer × version | SCD 2 — segment, territory, contact details |
| `dim_product` | product × version | SCD 2 — catalogue attributes and price/cost |
| `dim_region` | sales territory | SCD 1 — territory → country → region → currency |
| `dim_date` | calendar day | calendar + fiscal, weekend and US holiday flags, prior-year key |

**Real history needs a replay.** `raw.customers` holds exactly one point in time
— the loader materialises it from the change log and each load replaces the last
— so snapshotting a single load would give every customer one version, and the
SCD2 tests would pass while proving nothing. `make replay` walks the window month
by month, reloading customers as of each date and snapshotting:

```bash
make replay         # ~44 steps; included in `make all`
make replay-dates   # print the as-of dates it would walk
```

```
  [ 1/44] 2023-01-31
  ...
  [44/44] 2026-08-31
restoring current customer state
```

**Versions carry business dates, not the clock.** dbt's check strategy stamps
`dbt_valid_from` with `snapshot_get_time()`, and a replay loop finishes in
minutes — every version would be dated the same afternoon. Both snapshots set
`updated_at` from a `snapshot_as_of` var instead, which dbt renders directly into
the snapshot query, so a version is dated to when the change actually happened.

```
customer_id | segment    | territory_id | valid_from | valid_to   | is_current
C004038     | Enterprise | T-US-W       | 2024-01-26 | 2026-01-31 | f
C004038     | Enterprise | T-US-E       | 2026-01-31 | 2026-08-31 | f
C004038     | Enterprise | T-US-W       | 2026-08-31 | 9999-12-31 | t
```

Version one starts at the customer's `signup_date`, not at the first replay step,
so coverage is gapless from signup onward and every order resolves to exactly one
version. Ranges are half-open and open-ended versions carry `9999-12-31`, so a
fact join needs no `is null` branch. Every dimension carries an unknown member
keyed `'-1'` (`-1` for `dim_date`), so an unresolved reference reports as
"Unknown" rather than dropping out of a total.

**Product history is two timelines merged.** `product_price_history` is already
dated, so it needs no snapshot; `snap_products` tracks catalogue attributes only.
`int_product_versions` splits on the boundaries of both and re-joins each slice,
which stays correct however they interleave.

**What the tests prove.** dbt singular tests assert no overlapping versions,
exactly one current row, gapless ranges, and a complete date spine.
`tests/test_dimensions.py` reconciles version *counts* against the generator's
change log, read the way replay observes it — grouped by month, with changes
predating the first step folded into version one — and asserts every order
resolves to exactly one customer version.

```
8,372 customer versions across 8,000 customers (401 changes -> 372 observed)
1,197 product versions across 400 products   (one per price period)
1,339 days in dim_date, 39 US federal holidays
```

Design rationale, alternatives, and the month-end granularity trade-off are in
[ADR-0001](docs/adr/0001-scd2-via-replayed-snapshots.md).

## Warehouse — facts

Two incremental facts complete the star. `make dbt-build` now builds the whole
warehouse and runs 321 tests in about five seconds.

| Fact | Grain | Rows |
|---|---|---|
| `fact_sales` | one row per clean order line | 177,821 |
| `fact_returns` | one row per returned order line | 16,056 |

```
net revenue    $276,005,990.27
COGS           $225,958,925.44
gross margin    $50,047,064.83   18.1%
```

That 18.1% is 29.0% gross margin less 13.3% discount, weighted toward
low-margin Electronics. Per category the realised margin tracks the catalogue
within a point — 48.0% against 47.3% for Accessories, 23.4% against 22.7% for
Electronics — which is the check that COGS is valued at the right version.

**Dimension lookups are dated.** `dim_customer` and `dim_product` join on the
natural key *and* the order date inside `[valid_from, valid_to)`, so a sale
carries the segment the customer held and the cost the product carried that day.
That is what Phase 5's SCD2 work was for.

**FX is a join, not a constant.** Sales convert at the order-date rate, refunds
at the return-date rate — that is when the cash moved. Local amounts and the
rate are carried alongside, so every USD figure traces back to the source.

**The incremental predicate is the load timestamp.** Late-arriving records have
old order dates, so filtering on `order_date` would skip them silently and no
test would notice. Both facts carry `warehouse_loaded_at` instead:

```bash
make verify-incremental
```

```
3/6 loading the withheld delta
  orders       873 rows from orders_late.csv
  order_lines 2682 rows from order_lines_late.csv
4/6 incremental run
6/6 comparing
NOTICE: incremental run matches full refresh exactly (177821 sales rows, 16056 return rows)
```

The subtle case is returns. A return whose order line is withheld is rejected as
an orphan by staging and keeps its *original* load timestamp throughout — on
this dataset, 239 of them. Watching only the return's own timestamp would miss
them forever, so `fact_returns` watches the later of the return and its sale.
Rationale in [ADR-0002](docs/adr/0002-incremental-facts-on-load-timestamp.md).

**Return rate** lands at 8.11% of units overall, ranging 6.2% (Office Supplies)
to 11.7% (Apparel) — inside the 6–12% band the generator documents.

## Warehouse — KPIs

Three models in the `kpi` schema, the one Power BI connects to.
[docs/kpi_definitions.md](docs/kpi_definitions.md) is written first and is the
contract: where it and the code could disagree, the document wins.

| Model | Grain |
|---|---|
| `kpi_sales_monthly` | month × region × category × segment |
| `kpi_customer_monthly` | month × region × segment |
| `kpi_executive_summary` | month, company-wide, with YoY |

```
year   revenue        margin   customers
2023   $57,491,909    19.2%    8,894
2024   $68,562,355    18.2%   10,552
2025   $83,459,550    16.7%   12,037
2026   $61,449,588    19.0%    8,193   (8 months)
```

Annual growth runs 19.3% and 21.7%. The generator's `ANNUAL_GROWTH_RATE` is 15%,
but that drives *acquisition* only — each year's new cohorts stack on the ones
already ordering, so revenue compounds faster. Margin drifts down as the
low-margin Electronics mix grows.

**Grain follows what the measure is about.** 43,922 of 58,114 orders (76%)
contain more than one category, so an order cannot be attributed to one. Average
order value, acquisition and retention are therefore *absent* from the
category-grained model rather than computed wrongly in it. No order spans a
region, so region slicing is safe everywhere. One wide table would have offered
those numbers and quietly meant nothing by them.

**Cancelled orders are excluded once**, in `int_sales_enriched`, so the rule the
definitions state once is enforced once — $5,042,589, 1.83% of gross.
`fact_sales` still carries them flagged, so cancellation rate stays answerable.

### The arithmetic is checked by hand, not by itself

The measure expressions live in one macro. `kpi_sales_monthly` applies it to the
real data; a test applies it to a four-row fixture whose answers were worked out
on paper:

```
month      region         category     segment  units  revenue   returns
2024-01    North America  Electronics  SMB         30  3000.00   1 / $100
2024-01    EMEA           Apparel      Consumer     5   500.00   2 / $200
2024-02    North America  Electronics  SMB          8   800.00   0 / $0
```

A test that recomputed the model's own SQL would prove only that it agrees with
itself. Sharing the macro means the arithmetic the dashboard reports is the
arithmetic that was hand-checked — down to the sixth decimal, which is where
perturbing an expected value makes it fail.

### What Phase 7 caught

Acquisition undercounted the customer base by 89. `dim_customer.first_order_date`
counts every order including cancelled ones — correct for a dimension, which
describes the customer — but the KPI layer excludes cancelled, so a customer
whose first order was cancelled showed up active in a later month and acquired
in none. Acquisition now derives the month from completed orders only.

## Data quality

Every test already existed. Phase 8 makes the outcomes durable, sets a severity
policy, and proves the suite actually catches things.

**Error means broken; warn means look.** The line is not how bad a number is, it
is whether the warehouse can be trusted. A failed key, an unresolved foreign
key, a total that stops reconciling — those are errors and they stop the build.
Row counts moving sharply, a day's revenue outside its band, the 1.5% of emails
missing by design — those are warns. A suite that fails on things people
routinely ignore teaches them to ignore failures.

**Outcomes are queryable.** dbt knows every result, but it knows it in
`target/run_results.json`. `ingest dq-publish` parses that — enriched from
`manifest.json` with severity, the guarded model and the checked column — and
appends to `audit.dq_results`:

```bash
make dq          # freshness + build, publishing both
make dq-summary  # recent warnings and failures
```

```
when                  status   severity  model           check                                rows
2026-09-23 18:06:34  fail     ERROR     fact_sales      assert_fact_sales_reconciles_to_st…     1
2026-09-23 18:06:34  fail     ERROR     fact_sales      relationships_fact_sales_order_lin…    79
2026-09-23 18:06:34  fail     ERROR     -               source_unique_raw_returns_return_id    25
2026-09-23 18:06:34  warn     warn      fact_sales      assert_daily_revenue_is_within_exp…     1
2026-09-23 18:06:34  warn     warn      stg_customers   not_null_stg_customers_email          120
```

### Watching the tests fail on purpose

A suite nobody has seen fail is a suite of unknown value. `make dq-breakage`
corrupts the raw layer four ways, rebuilds, records what happened, and restores:

| Corruption | Caught by |
|---|---|
| 50 lines pointing at a non-existent product | `relationships` on `fact_sales.order_line_id` |
| 30 negative quantities | the same, via staging's rejection |
| 25 duplicated return ids | `unique` on the `raw.returns` source |
| one day's amounts inflated 100× | the daily-revenue distribution check (warn) |

The fourth is the interesting one. Every money column is scaled together, so
gross still equals net plus discount and every key still resolves — the rows are
structurally flawless and merely absurd. No structural test can see it. That is
what distribution checks are for.

Building it surfaced two things about incremental models, both now in
[ADR-0002](docs/adr/0002-incremental-facts-on-load-timestamp.md): a merge does
not delete rows that stop qualifying upstream (the corruption left 79 fact rows
pointing at rejected lines, and the relationship test caught it), and an
in-place `UPDATE` to `raw` is invisible to the facts until the load timestamp
moves.

## CI

`.github/workflows/ci.yml` runs the whole pipeline on every pull request —
empty Postgres, `uv sync`, generate, ingest, replay, build, both linters,
pytest, the incremental proof, freshness, docs. Nothing is mocked and there are
no CI-only shortcuts: the steps are the same Make targets used locally, so a
green run means the quickstart above still works.

```
db-init → lint python → dbt deps → generate → ingest → replay → build
        → publish dq → lint sql → pytest → verify-incremental → freshness → docs
```

Two constraints fix that order. sqlfluff's dbt templater compiles the project
and the snapshots query the target for existing columns, so SQL linting needs a
built warehouse. And every dbt invocation overwrites `run_results.json`, so the
data-quality publish must come straight after the build or it records whatever
ran last.

`dbt docs generate --static` inlines the manifest and catalog into one file,
which a second job deploys to GitHub Pages from `main` when the repository
variable `PUBLISH_DOCS` is `true`. Pull requests build the
docs and prove they generate, but deploy nothing.

### Making CI honest at 5% scale

CI runs a 5% dataset. Getting that to be genuinely green rather than green by
luck took three fixes, all found by running the CI sequence locally at that
scale first:

**Thresholds scale with the dataset.** Distribution bands stated in dollars are
wrong by twenty-fold at 5%, so they multiply by a `dataset_scale` var read from
the same `GENERATOR_SCALE` the generator uses.

**Some checks switch off instead.** Scaling does not help when the problem is
variance rather than magnitude — at 5% a day holds about two orders, so a daily
revenue floor flagged 1,022 days of 1,339 and the ceiling flagged an ordinary
day of 18 Electronics lines. Volume-dependent checks are disabled below half
scale rather than loosened until they can never fire. A check that cannot fail
is worse than an absent one, because it looks like coverage.

**The Makefile beats the job environment.** `include .env` plus `export` means
`.env` wins over the inherited environment, so setting `GENERATOR_SCALE` in the
workflow's `env:` would have been silently overridden and CI would have measured
a 5% dataset against full-scale bands — which is exactly what the first local
run did, warning on all 44 months. CI writes its own `.env`.

Two pytest assertions were also too tight for a small sample: the realised-margin
tolerance now widens at low scale, and the test covering changes that predate the
replay window skips when that scenario is absent from a smaller dataset rather
than failing.

## Power BI

`bi/powerbi/` holds the report as a Power BI project: text files that diff and
review like code. Open `SalesAnalytics.pbip` in Power BI Desktop, refresh as
`bi_reader`, and validate before trusting it, as the setup guide describes.

| File | What it is |
|---|---|
| `SalesAnalytics.pbip` | The project to open in Desktop |
| `SalesAnalytics.SemanticModel/` | Tables, relationships and measures, as TMDL |
| `SalesAnalytics.Report/` | The four pages, one JSON file per visual |
| `generate_pbip.py` | Scaffolds the project from the files below |
| `measures.dax` | Every KPI as DAX, with YTD, prior-year and YoY |
| `theme.json` | Palette and visual defaults |
| `dashboard_spec.md` | Four pages, wireframed, with the fields for each visual |
| `setup_guide.md` | Connecting as `bi_reader`, relationships, date table, validation |

### Screenshots

<!-- SCREENSHOTS: add after building the report in Power BI Desktop.
     Save PNGs to bi/powerbi/screenshots/ named executive-overview.png,
     sales-performance.png, customers.png and returns.png, then embed one
     per page of dashboard_spec.md using standard image syntax.
     Validate against kpi_executive_summary first - setup_guide.md step 6. -->

_Not yet captured._ The four pages are specified in
[`dashboard_spec.md`](bi/powerbi/dashboard_spec.md) and laid out in the project.
Rendering them needs Power BI Desktop, which runs only on Windows and cannot be
automated here. The project files are checked against Microsoft's schemas and
object model, which does not evaluate the DAX or draw a visual.

**The DAX runs against the star, not the KPI tables.** Those are aggregated to
month, which is the wrong grain for a report that drills to a product. So the
measures reimplement the definitions over `fact_sales` and the dimensions, and
the KPI tables become the validation target — two routes to the same
definitions, which must agree:

```
Revenue, all months   $270,963,401.74
Months                44  (2023-01 … 2026-08)
Gross margin          18.1%
Return rate (units)   8.11%
Revenue YoY %         blank for 2023-01 … 2023-12
Retention Rate        blank for 2023-01 only
```

Four modelling decisions change the numbers rather than the convenience, and the
setup guide says what breaks if each is skipped: marking `dim_date` as the date
table; making `fact_returns[order_date_key]` the *active* date relationship and
`return_date_key` the inactive one; counting customers on `customer_id` rather
than the SCD2 `customer_key`; and keeping the `is_cancelled` filter in a base
measure so new measures inherit it.

One measure deliberately refuses to answer. `[AOV by Category Guard]` renders an
explanation rather than a number when a visual is sliced by product, because 76%
of orders span more than one category and average order value is undefined per
category. The alternative is a figure that looks authoritative and is not.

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
| `make replay` | Replay the loader timeline to build SCD2 snapshot history |
| `make replay-dates` | Print the as-of dates `make replay` would walk |
| `make verify-incremental` | Prove an incremental fact run equals a full refresh |
| `make dq` | Freshness + build, publishing every outcome to `audit.dq_results` |
| `make dq-summary` | Recent warnings and failures |
| `make dq-breakage` | Break the data on purpose and watch the tests catch it |
| `make db-init` | Create schemas and `bi_reader` on a database with no entrypoint (CI) |
| `make docs-serve` | Serve the dbt docs site locally |
| `make dbt-deps` | Install dbt packages |
| `make dbt-build` | `dbt build` (models + tests + snapshots) |
| `make freshness` | Source freshness on `_loaded_at` |
| `make test` | ruff + sqlfluff + pytest (+ dbt build) |
| `make docs` | `dbt docs generate` |
| `make all` | Full pipeline from an empty DB |

## Documentation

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

## Testing strategy

Four layers, each asserting what the one below it cannot.

| Layer | Tool | Asserts |
|---|---|---|
| Ingestion | pytest | Determinism, idempotency, injected defects present, loader metadata correct |
| Structure | dbt generic tests | Keys unique and not null, every FK resolves, controlled vocabularies hold |
| Invariants | dbt singular tests | SCD2 ranges never overlap, exactly one current row, timelines gapless, facts reconcile to staging within $0.01 |
| Behaviour | pytest | Version counts reconcile to the change log, margin tracks the catalogue by category, Q4 outsells, retention is plausible |

Three things are worth calling out, because they are what make the suite worth
having rather than merely large:

**The KPI arithmetic is checked by hand, not by itself.** The measure expressions
live in one macro, applied both by `kpi_sales_monthly` and by a test running it
against a four-row fixture whose answers were worked out on paper. A test that
recomputed the model's own SQL would prove only self-consistency.

**The tests have been watched failing.** `make dq-breakage` corrupts the raw
layer four ways — referential, domain, uniqueness, distribution — and each is
caught by a different class of check. A suite nobody has seen fail is a suite of
unknown value.

**The incremental facts are proved, not assumed.** `make verify-incremental`
withholds a batch, loads it late, and asserts the incremental result equals a
full refresh to the cent.

`make test` runs ruff, sqlfluff (dbt templater), `dbt build`, and pytest.

Tests that need a live database are marked `integration` and **skip** (rather than fail) when
Postgres is unreachable, so `make test` works on a clean checkout:

```bash
uv run pytest                      # everything; integration tests skip if the DB is down
uv run pytest -m "not integration" # unit tests only
```

The dimension tests assume the warehouse was built with `make all`, which runs
`make replay`. Building with `make dbt-build` alone leaves `snap_customers` with
one version per customer, and the three replay-dependent tests **fail rather than
skip** — deliberately, because that warehouse really is missing its history
rather than merely missing a precondition. Run `make replay` and they pass.

## License

MIT
