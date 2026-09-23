# Architecture

> Stub — filled in progressively; the full diagram and narrative land in Phase 11.

## Layers

| Layer | Schema | Built by | Phase |
|---|---|---|---|
| Source | — | synthetic generator + Frankfurter FX API | 2 |
| Raw | `raw` | Python loaders (text-typed, as-is, with load metadata) | 3 |
| Staging | `staging` | dbt tables: cast, trim, dedupe, rename, reject bad rows | 4 |
| Snapshots | `snapshots` | dbt snapshots: SCD2 history of the raw feeds, built by replay | 5 |
| Intermediate | `intermediate` | dbt views: reusable business logic, incl. SCD2 reconstruction | 5–6 |
| Marts | `marts` | dbt: `dim_*` (SCD2, Phase 5) and `fact_*` (incremental, Phase 6) | 5–6 |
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

## Source layer (Phase 2)

`ingestion/generate/` produces the CSVs that stand in for operational systems.
One module per concern — `reference`, `products`, `customers`, `orders`,
`returns`, `dirty`, `writer` — with `config.py` owning the seed, the scale, and
the named random streams.

Two decisions shape everything downstream:

**Customer history is a forward change log.** `customers.csv` records state *as at
signup*; `customer_changes.csv` records every later segment or territory move.
State as-of any date is the signup row plus the changes up to that date. This is
what lets Phase 5 replay the timeline so `dbt snapshot` builds genuine SCD2
history — loading a single batch once would give every customer exactly one
version, and the SCD2 tests would pass while proving nothing.

**Prices are a local price book, not an FX conversion.** Products are priced in
USD; each country has a fixed multiplier producing round local prices, and order
lines are written in local currency only. The generator never bakes in an
exchange rate, so converting to USD is genuinely the warehouse's job, using the
real ECB rate for the order date from the Frankfurter extract. A price book that
drifts from spot FX is also how multi-country pricing behaves in practice.

## Raw layer (Phase 3)

`ingestion/extract/` fetches from the FX API; `ingestion/load/` writes to Postgres.

| Module | Responsibility |
|---|---|
| `extract/fx.py` | Frankfurter client: year-chunked requests, retry with exponential backoff, range filtering |
| `load/postgres.py` | Raw table creation (all `text` + metadata), schema verification, `COPY` streaming |
| `load/audit.py` | `audit.load_log` on a separate autocommitting connection |
| `load/loaders.py` | Per-file idempotent loads, customer as-of materialisation, batch orchestration |

Three properties hold by construction:

**Idempotency is scoped to the source file.** A load deletes
`where _source_file = %s` and re-copies, inside one transaction. Truncating
instead would be simpler but would make a delta batch impossible, since loading
`orders_late.csv` would wipe `orders.csv`.

**Failures are visible.** The audit connection autocommits independently of the
data transaction, so a load that rolls back still leaves a `failed` row with its
error. Logging on the data connection would record only successes.

**Raw keeps the API's gaps.** ECB rates exist for business days only. Those gaps
are preserved rather than filled at load time, because filling is a modelling
decision that belongs in `stg_fx_rates`, where it is visible and testable.

**Dedupe is deterministic.** Rows carry `_source_row_number`, their 1-based
position in the source file. Every row in a batch shares one `_loaded_at`, so a
dedupe ordered on the timestamp alone is a total tie — the surviving row would
be whatever the scan yielded, and identical input could produce different
numbers on different runs. Staging orders by `_loaded_at desc,
_source_row_number asc`: newest batch wins, and within a file the earliest row
wins, so a replayed duplicate never overrides the original.

## Staging layer (Phase 4)

Eleven tables in `staging`, all built from `raw` sources with freshness checks
on `_loaded_at`. Three patterns carry most of the weight:

**Rejected rows, not dropped rows.** `base_order_lines` and `base_returns` are
ephemeral models that type, deduplicate, and label each row with a
`rejection_reason`. `stg_order_lines` takes the rows where that is null and
`stg_order_lines_rejected` takes the rest, so the two can never disagree about
what counts as bad, and the volume of bad data stays measurable.

**The rejection cascade.** A return whose originating line was rejected cannot be
attributed to a sale, so it is rejected too. This is not an injected defect — it
is the downstream consequence of one, and without an explicit rule it would
surface later as an unexplained referential failure in the fact layer.

**The FX spine.** `stg_fx_rates` carries each currency's last published rate
forward onto every calendar day and adds the base currency at par. Postgres has
no `ignore nulls` window frame, so the carry-forward uses a running count of
non-null rates as a group id and takes the first value in each group. The spine
starts 45 days before the warehouse window so the fill has something to seed
from — 2023-01-01 is a holiday with no rate of its own.

## Dimensional layer (Phase 5)

Four dimensions in `marts`, two of them Type 2, fed by two dbt snapshots and
four intermediate views. The detail is in
[ADR-0001](adr/0001-scd2-via-replayed-snapshots.md); the shape is this:

**History comes from replaying the loader, not from watching it.** `raw.customers`
holds one point in time and each load replaces the last, so `make replay` walks
the window month by month — reloading customers as of each date and snapshotting
— and `snap_customers` accumulates one version per genuine change. Without it
every customer would have exactly one version and the SCD2 tests would pass while
proving nothing. `make all` runs it.

**Snapshot versions carry business dates.** dbt's check strategy stamps
`dbt_valid_from` from the clock unless `updated_at` is configured, and a replay
loop finishes in minutes — every version would be dated the same afternoon. Both
snapshots set `updated_at` from a `snapshot_as_of` var, which dbt renders straight
into the snapshot query, so a version is dated to when the change happened. The
var is unset outside a replay, where it falls back to the run date.

**Customer version one starts at signup.** The loader materialises every customer
at every as-of date, including ones who sign up in 2026, so each customer's first
snapshot row carries the date replay began rather than anything about the
customer. `int_customer_versions` anchors it to `signup_date` and closes each
range against the next, which makes coverage gapless from signup to the
far-future sentinel — every order resolves to exactly one version, and the
dimension is still correct on a build that never replayed.

**Product history is two timelines merged.** Catalogue attributes change when
someone edits the catalogue, and `snap_products` records that. Price and cost
change on their own schedule and `product_price_history` already carries them as
dated periods — business-dated at source, so they need no snapshot.
`int_product_versions` splits on the boundaries of both and re-joins each slice,
which is correct however the two interleave. Today it collapses to the price
periods; the day a category is renamed, margin history splits correctly instead
of restating every prior month.

**Every dimension carries an unknown member.** Surrogate keys are
`dbt_utils.generate_surrogate_key` hashes, so the sentinel is the literal `'-1'`
in the same column; `dim_date` uses an integer `-1` alongside its `yyyymmdd`
`date_key`, the standard exception for date dimensions. A fact whose reference
does not resolve joins to the sentinel and shows as "Unknown" in a report rather
than dropping out of a total.

**What the tests actually prove.** The dbt singular tests assert the structural
invariants — no overlapping versions, exactly one current row, gapless ranges,
a complete date spine. `tests/test_dimensions.py` asserts what dbt cannot see:
that version *counts* reconcile to the generator's change log once it is read the
way replay observes it (grouped by month, changes before the first step folded
into version one), and that every order resolves to exactly one customer version.

## Fact layer (Phase 6)

Two incremental facts in `marts`, both merging on their natural key.

| Fact | Grain | Key | Rows |
|---|---|---|---|
| `fact_sales` | one per clean order line | `order_line_id` | 177,821 |
| `fact_returns` | one per returned order line | `return_id` | 16,056 |

**Dimension lookups are dated.** `dim_customer` and `dim_product` are joined on
the natural key *and* the order date falling inside `[valid_from, valid_to)`, so
a sale carries the segment the customer held and the cost the product carried
that day. Valuing COGS at today's cost would restate every prior month's margin
whenever a supplier price moved — the whole reason those dimensions are Type 2.
`dim_region` is Type 1 and needs no date: the order already stamps the territory
in force when it was placed.

**FX is a join.** The generator prices in local currency from a fixed price book
and never bakes in a rate, so conversion is genuinely the warehouse's job.
`stg_fx_rates` quotes units of local per USD, so USD is local / rate. Sales
convert at the order date; refunds convert at the **return** date, because that
is when the cash moved. Local amounts are carried alongside so any difference
stays inspectable.

**Returns inherit the sale's keys.** Return rate is defined by order-date cohort,
so `fact_returns` takes `customer_key`, `product_key` and `region_key` from the
originating line rather than re-resolving them at return date — otherwise the
numerator and denominator of that ratio sit on different dimension versions.
`return_date_key` sits alongside `order_date_key` for return-month reporting.

**Cancelled orders are facts, flagged.** All clean lines become rows carrying
`order_status` and `is_cancelled`. The table records what happened; what counts
as revenue is a KPI-layer decision.

**The incremental predicate is the load timestamp**, not the order date — see
[ADR-0002](adr/0002-incremental-facts-on-load-timestamp.md). Late-arriving
records have old order dates, so a business-date filter would skip them
silently. `make verify-incremental` proves an incremental run after a withheld
batch lands on the same totals as a full refresh.

### Why staging is tables, not views

The dedupe models filter `row_num = 1` after a `row_number()` window, and
Postgres cannot estimate selectivity through a window function: it guessed **4
rows** for `stg_order_lines` (really 177,821) and **291** for `stg_orders`
(really 58,186), chose a nested loop, and turned the order-line-to-order join
the facts need into a **300-second** query. The same query is 61ms against
tables. Views are dbt's default for staging and the reason this is written down.

The change also collapsed the full `dbt build` from 2m46s to about 5 seconds,
most of it the Phase 4 relationships tests that were paying the same cost.

One consequence: `make replay` reloads `raw.customers` at each step and a view
showed that through for free. Each replay step now rebuilds `stg_customers`
before snapshotting.

## KPI layer (Phase 7)

Three models in `kpi`, the schema `bi_reader` connects to. The definitions live
in [kpi_definitions.md](kpi_definitions.md), which CLAUDE.md makes the contract:
where the document and the code could disagree, the document wins.

| Model | Grain | Carries |
|---|---|---|
| `kpi_sales_monthly` | month × region × category × segment | additive line measures |
| `kpi_customer_monthly` | month × region × segment | order- and customer-level measures |
| `kpi_executive_summary` | month, company-wide | headline KPIs plus YoY |

**Grain follows what the measure is about.** 43,922 of 58,114 orders — 76% —
contain more than one product category, so an order cannot be attributed to one.
Average order value, acquisition and retention are therefore absent from the
category-grained model rather than computed wrongly there. No order spans a
region, so region slicing is safe everywhere. One wide table would have made
those figures available and silently meaningless.

**Cancelled orders are excluded once.** `int_sales_enriched` filters them, and
every KPI model reads through it, so the exclusion the definitions state once is
enforced once. `fact_sales` still carries them flagged, so cancellation rate
stays answerable from the fact.

**Acquisition counts the first *completed* order**, not
`dim_customer.first_order_date`, which includes cancelled ones. 89 customers
placed a cancelled order before their first real one; taking the dimension's
date would leave them active in a later month but acquired in none. A dimension
describes the customer; the KPI layer describes completed business, and the two
legitimately differ.

**Returns attribute to the order-date cohort.** `fact_returns` carries
`order_date_key` alongside `return_date_key`, so returned units count against
the month the sale happened. Otherwise a spike in returns would appear to reduce
a month in which nothing was sold.

**Ratios travel with their components.** Margin, return rate and retention are
not additive, so each model stores the numerator and denominator next to the
ratio and Power BI recomputes from those.

### Proving the arithmetic

The measure expressions live in one macro, `aggregate_sales_kpis()`, applied
both by `kpi_sales_monthly` and by a test that runs it against a four-row
fixture whose answers were worked out on paper
(`warehouse/seeds/kpi_fixture_*.csv`). A test that recomputed the model's own
SQL would prove only self-consistency; sharing the macro means the arithmetic
the dashboard reports is the arithmetic that was hand-checked. The fixture
covers multi-row aggregation, a heavy return rate, and a slice with no returns
at all — the last catching a regression where a missing left join turns zero
returns into a null rate.

## Data quality (Phase 8)

Every test already existed; Phase 8 makes the results durable, sets a severity
policy, and proves the suite actually catches things.

### Severity: error means broken, warn means look

The distinction is not about how bad a number is, it is about whether the
warehouse can be trusted:

| | |
|---|---|
| **error** | A structural guarantee failed. Keys are not unique, a foreign key does not resolve, a total no longer reconciles. The warehouse is wrong and the build stops. |
| **warn** | The warehouse is sound and the data looks unusual. Row counts moved sharply, a day's revenue is outside its band, 1.5% of emails are missing by design. Worth a look, not worth blocking a deploy. |

The reason to be strict about this is that a suite which fails on things people
routinely ignore trains them to ignore failures. Every warn here is something a
human should glance at; every error is something that must not reach a
dashboard.

### `audit.dq_results`

dbt already knows every outcome, but it knows it in `target/run_results.json`,
which nobody can join against a table. `ingest dq-publish` parses that artifact —
enriched from `manifest.json` with each test's severity, the column it guards
and the model it attaches to, none of which run_results carries — and appends it
to `audit.dq_results`. `dbt source freshness` writes `sources.json` instead, in
a similar shape, so staleness lands in the same table.

It appends rather than replaces, because the history is the point:

```sql
select node_name, model_name, status, failures
from audit.dq_results
where status not in ('pass', 'success')
order by generated_at desc;
```

`make dq` runs freshness and a build and publishes both. `make dq-summary`
prints the recent non-clean rows.

### Proving the tests fire

A test suite nobody has watched fail is a suite of unknown value, so
`make dq-breakage` corrupts the raw layer four ways and rebuilds. Each
corruption targets a different class of check, because a demonstration that only
trips one kind proves only that one kind works:

| Corruption | Caught by |
|---|---|
| 50 order lines pointing at a non-existent product | `relationships` on `fact_sales.order_line_id` |
| 30 negative quantities | the same, via staging's rejection |
| 25 duplicated return ids | `unique` on the `raw.returns` source |
| one day's amounts inflated 100× | `assert_daily_revenue_is_within_expected_range` (warn) |

The fourth is the one that matters. Every money column is scaled together, so
gross still equals net plus discount and every key still resolves — the rows are
structurally perfect and merely absurd. No structural test can see it, which is
why distribution checks exist alongside them.

The target restores the data afterwards and leaves the record in
`audit.dq_results`.

Two findings came out of building it, both recorded in
[ADR-0002](adr/0002-incremental-facts-on-load-timestamp.md): a merge-based
incremental model does not delete rows that stop qualifying upstream, and an
in-place `UPDATE` to `raw` is invisible to the facts until the load timestamp
moves.

## CI/CD (Phase 9)

`.github/workflows/ci.yml` runs the whole pipeline on every pull request:
an empty Postgres 16, `uv sync`, the dataset, ingestion, the replay, the
warehouse, both linters, pytest, the incremental proof, freshness, and the docs.
Nothing is mocked and nothing is a CI-only shortcut — the steps are the same
Make targets a developer runs, so a green run means the README quickstart still
works rather than having worked once.

**Order is forced by two real constraints.** sqlfluff's dbt templater compiles
the project, and the snapshots' check strategy queries the target for existing
columns, so SQL linting cannot run before the warehouse is built. And every dbt
invocation overwrites `target/run_results.json`, so the data-quality publish has
to happen immediately after the build rather than at the end of the job, or it
records whatever `make freshness` did last. Ruff runs early, because it needs
nothing and fails fast.

**A service container is not docker-compose.** GitHub's `services:` never runs
`docker-entrypoint-initdb.d`, so the schemas and the `bi_reader` role are
created by `make db-init` through a local psql client. The role SQL moved to
`docker/sql/bi_reader.sql` so both paths apply exactly the same grants; it
cannot live in `initdb/` because the entrypoint would then also run it directly
with no variables set.

### Running CI at 5% scale

CI generates a 5% dataset: enough for the reconciliation and SCD2 tests to mean
something, small enough to build in seconds. Three things had to change for that
to be honest rather than merely green.

**The thresholds had to scale.** Distribution bands stated in dollars are wrong
by a factor of twenty on a 5% dataset. They now multiply by a `dataset_scale`
var read from the same `GENERATOR_SCALE` the generator uses, so the two cannot
disagree.

**Some checks had to be switched off instead.** Scaling a threshold does not
help when the problem is variance rather than magnitude. At 5% a day carries
about two orders, so a daily revenue floor flagged 1,022 days of 1,339 and the
ceiling flagged an ordinary day of 18 Electronics lines. Volume-dependent checks
are therefore disabled below half scale rather than loosened until they can
never fire — a check that cannot fail is worse than an absent one, because it
looks like coverage. `macros/distribution_checks_enabled.sql` holds the
reasoning; the cutoff is the `distribution_check_min_scale` var.

**The Makefile fights the job environment.** `include .env` followed by `export`
means a value in `.env` beats the inherited environment, so setting
`GENERATOR_SCALE` in the workflow's `env:` block would have been silently
overridden by `.env.example`. CI writes its own `.env` instead. This was caught
by running the CI sequence locally at 5% and watching all 44 months warn.

### Publishing the docs

`dbt docs generate --static` writes `target/static_index.html` with the manifest
and catalog inlined, so the published site is one file with nothing to fetch.
A second job deploys it to GitHub Pages, gated on `main` — pull requests still
build the docs and prove they generate, but deploy nothing.

## BI layer (Phase 10)

`bi/powerbi/` holds everything around the report: the measures, the theme, the
page specs, and the setup guide. The `.pbix` visuals are built by hand in
Desktop — that part is not automatable and PLAN.md says so.

**The DAX runs against the star, not the KPI tables.** The `kpi_` models are
pre-aggregated to month, which is the wrong grain for a report that drills to a
product or a day. So `measures.dax` reimplements the definitions over
`fact_sales`, `fact_returns` and the dimensions, and the KPI tables become the
*validation target*: two routes to the same definitions — DAX over the star, SQL
over the facts — that must agree. `kpi_executive_summary` is loaded into the
model for exactly that comparison and hidden once it passes.

**Four modelling decisions change numbers rather than convenience**, and the
setup guide says what breaks if each is skipped:

- `dim_date` must be marked as the date table. Unmarked, the time-intelligence
  functions return plausible results that are wrong at year boundaries.
- `fact_returns` gets **two** relationships to `dim_date`. `order_date_key` is
  active, because return rate is defined by order-date cohort; `return_date_key`
  is inactive and reached through `USERELATIONSHIP` only for the
  "what came back this month" view. Backwards, return rate silently shifts by
  the returns lag.
- Customer counts use `dim_customer[customer_id]`, never `customer_key`: the
  dimension is Type 2, so counting keys counts an upgraded customer twice.
- The `is_cancelled = FALSE` filter lives in a base measure, so a new measure
  built on `[Revenue]` inherits it rather than having to remember it.

**One measure deliberately refuses to answer.** `[AOV by Category Guard]`
renders an explanation instead of a number when the visual is sliced by a
product attribute, because 76% of orders span more than one category and average
order value is undefined per category. The alternative is a figure that looks
authoritative and is not.

## Principles

- Raw is immutable and reloadable; all cleaning happens in dbt.
- Rows failing hard rules go to `stg_*_rejected`, never silently dropped.
- Dimension history is preserved (SCD Type 2); facts join the dimension version
  valid at transaction time.
- Every model is documented and tested in YAML alongside its SQL.
