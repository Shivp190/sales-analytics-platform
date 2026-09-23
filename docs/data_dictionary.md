# Data Dictionary

> Column-level detail is generated from the dbt YAML in **Phase 11**. Until then,
> model and column descriptions live alongside the SQL in
> `warehouse/models/**/*.yml` and `warehouse/snapshots/_snapshots.yml`.

## Dimensional layer (`marts`)

Grains and keys, as built in Phase 5.

| Model | Grain | Key | Type | Notes |
|---|---|---|---|---|
| `dim_customer` | one row per customer per version | `customer_key` = hash(`customer_id`, `valid_from`) | SCD 2 | Segment, territory, and contact details versioned. `first_order_date` and `cohort_month` describe the whole relationship and repeat across versions. |
| `dim_product` | one row per product per version | `product_key` = hash(`product_id`, `valid_from`) | SCD 2 | Catalogue attributes and price/cost versioned together; a version boundary is a change on either timeline. |
| `dim_region` | one row per sales territory | `region_key` = hash(`territory_id`) | SCD 1 | Territory → country → region → currency. Territory *movement* is customer history and lives on `dim_customer`. |
| `dim_date` | one row per calendar day | `date_key` = integer `yyyymmdd` | static | Calendar and fiscal attributes, `is_weekend`, `is_holiday`, and `prior_year_date_key` for YoY joins. Mark as the date table in Power BI. |

### Fact layer (`marts`)

Grains and keys, as built in Phase 6. Both are incremental, merging on the
natural key.

| Model | Grain | Key | Notes |
|---|---|---|---|
| `fact_sales` | one row per clean order line | `sales_key` = hash(`order_line_id`) | Dimension keys resolved as of the order date. Amounts in both local currency and USD. Cancelled orders present and flagged. |
| `fact_returns` | one row per returned order line | `return_key` = hash(`return_id`) | Inherits the originating sale's dimension keys so return rate works by order-date cohort. Refunds convert at the return date. |

Both carry `warehouse_loaded_at`, the incremental high-water mark — the later of
the row's own load timestamp and that of the record it depends on. See
[ADR-0002](adr/0002-incremental-facts-on-load-timestamp.md).

### Conventions

- **Validity ranges are half-open.** A version applies from `valid_from`
  inclusive to `valid_to` exclusive, so a fact join is
  `order_date >= valid_from and order_date < valid_to` with no overlap at the
  boundary. Open-ended versions carry `9999-12-31` rather than null, so the join
  never needs an `is null` branch.
- **`is_current` marks exactly one version** per natural key, asserted by a
  singular test.
- **Every dimension carries an unknown member.** Surrogate keys are varchar
  hashes, so the sentinel is the literal `'-1'`; `dim_date` uses integer `-1`.
  A fact whose reference does not resolve joins to it and reports as "Unknown"
  rather than dropping out of a total. `is_unknown_member` flags the row.
- **Money is `numeric(12,2)`**, stored in USD after conversion with the
  original local amount and the rate retained, so any figure can be traced back
  to what the source system recorded.
- **Fiscal years start in February** and are labelled by the year they start in:
  FY2024 runs 2024-02-01 through 2025-01-31. Set by the
  `fiscal_year_start_month` var.

## KPI layer (`kpi`)

The presentation layer Power BI connects to. Definitions in
[kpi_definitions.md](kpi_definitions.md).

| Model | Grain | Notes |
|---|---|---|
| `kpi_sales_monthly` | month × region × category × segment | Additive line measures only. `orders_touching_slice` counts an order in every category it touches and never sums to the company order count. |
| `kpi_customer_monthly` | month × region × segment | AOV, acquisition, retention, active customers. No category — 76% of orders span several. |
| `kpi_executive_summary` | month, company-wide | Headline KPIs with prior-year values and YoY. The one table where customer counts are exact. |

Cancelled orders are excluded from all three. Ratios are stored alongside their
numerator and denominator, because none of them is additive.

## Audit layer (`audit`)

Operational metadata, written by Python rather than dbt.

| Table | Grain | Written by |
|---|---|---|
| `load_log` | one row per table per load batch | `ingestion/load/audit.py` during ingestion |
| `dq_results` | one row per dbt node outcome per invocation | `ingest dq-publish`, from `run_results.json` and `sources.json` |

`dq_results` appends rather than replaces — the history is what makes "which
tests started failing, and when?" answerable. Each row carries the test's
severity, the model it guards and the column it checks, enriched from
`manifest.json`, none of which `run_results.json` holds on its own.

## Supporting layers

| Model | Layer | Purpose |
|---|---|---|
| `snap_customers` | `snapshots` | SCD2 history of customer state, accumulated by `make replay`. `dbt_valid_from` is the business as-of date, not the clock. |
| `snap_products` | `snapshots` | SCD2 history of catalogue attributes. Price and cost are absent by design — `product_price_history` is already dated. |
| `int_customer_versions` | `intermediate` | Snapshot versions re-dated: version one anchored to signup, ranges closed against the next. |
| `int_customer_first_order` | `intermediate` | First order date and cohort month per customer. |
| `int_product_versions` | `intermediate` | Catalogue and price timelines merged by splitting on the boundaries of both. |
| `int_us_holidays` | `intermediate` | US federal holidays computed from the rules, feeding `dim_date.is_holiday`. |
