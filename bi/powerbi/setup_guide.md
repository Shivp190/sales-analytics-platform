# Power BI Setup Guide

From a running warehouse to a model the measures in
[`measures.dax`](measures.dax) will evaluate correctly. Four of these steps have
a wrong version that still produces numbers, so each says what breaks if it is
skipped.

---

## Start from the project

`SalesAnalytics.pbip` already contains everything steps 2 to 5 describe: tables,
relationships, date table, measures and theme, plus the four pages laid out to
[`dashboard_spec.md`](dashboard_spec.md). Power BI Desktop runs on Windows only.

1. Start the warehouse with `make up`. If Desktop is on another machine, that
   machine needs network access to Postgres.
2. Open `bi/powerbi/SalesAnalytics.pbip`. If Desktop does not offer to open it,
   enable **Power BI Project (.pbip)** under Options ▸ Preview features.
3. If Postgres is not at `localhost:5433`, change the `PgServer` parameter under
   Transform data ▸ Edit parameters.
4. Refresh, signing in as `bi_reader` (step 1). No credentials are stored in the
   project.
5. Do the validation in step 6 before trusting any visual.

The files pass Microsoft's published PBIP schemas, and the model loads in its
Tabular Object Model library. Neither evaluates DAX or draws a visual, so the
first refresh in Desktop is the first real test of both.

The project was scaffolded by [`generate_pbip.py`](generate_pbip.py). Once it has
been edited in Desktop, the saved project is the source of truth: running the
script again with `--force` discards those edits.

The steps below explain what the project sets up and why, and how to do it by
hand.

---

## 1. Connect as `bi_reader`, not as the owner

```
Home ▸ Get Data ▸ PostgreSQL database
  Server:    localhost:5433        (POSTGRES_PORT from .env)
  Database:  sales_analytics
  Data Connectivity mode: Import
```

Credentials: **Database**, user `bi_reader`, password from `BI_READER_PASSWORD`.

`bi_reader` has `usage` on `marts` and `kpi` and on nothing else — not `raw`,
`staging`, `snapshots`, `intermediate` or `audit`. Confirm with `make db-check`:

```
 schema_name  | can_use | can_create
--------------+---------+------------
 kpi          | t       | f
 marts        | t       | f
 raw          | f       | f
 staging      | f       | f
```

Connecting as the owner works and is the wrong habit: the report would then be
able to read the landing zone, and a refresh could hold locks on tables the
pipeline is writing.

**Import, not DirectQuery.** The model is small — 178k fact rows at full scale —
and Import gives the time-intelligence functions a real in-memory date table.
DirectQuery would push `SAMEPERIODLASTYEAR` into generated SQL per visual, and
the cohort matrix on page 3 would be unusable.

---

## 2. Load these tables

| Table | Why |
|---|---|
| `marts.fact_sales` | The grain everything is built on |
| `marts.fact_returns` | Returns, carrying the sale's keys |
| `marts.dim_date` | The date table |
| `marts.dim_customer` | SCD2 — one row per customer per version |
| `marts.dim_product` | SCD2 — one row per product per version |
| `marts.dim_region` | Territory → country → region |
| `kpi.kpi_executive_summary` | For validation only; hide it once the numbers agree |

Leave the `int_*` models and the `kpi_sales_monthly` / `kpi_customer_monthly`
tables out. They are pre-aggregated to month, and having both them and the star
in one model invites someone to build a visual mixing the two — which will
double count without ever looking wrong.

---

## 3. Build the relationships

All single-direction, many-to-one, from fact to dimension. **Do not enable
bidirectional filtering** on any of them: with two fact tables it creates
ambiguous paths, and Power BI resolves those silently rather than by erroring.

| From | To | Cardinality | Active |
|---|---|---|---|
| `fact_sales[date_key]` | `dim_date[date_key]` | many-to-one | yes |
| `fact_sales[customer_key]` | `dim_customer[customer_key]` | many-to-one | yes |
| `fact_sales[product_key]` | `dim_product[product_key]` | many-to-one | yes |
| `fact_sales[region_key]` | `dim_region[region_key]` | many-to-one | yes |
| `fact_returns[order_date_key]` | `dim_date[date_key]` | many-to-one | **yes** |
| `fact_returns[return_date_key]` | `dim_date[date_key]` | many-to-one | **no** |
| `fact_returns[customer_key]` | `dim_customer[customer_key]` | many-to-one | yes |
| `fact_returns[product_key]` | `dim_product[product_key]` | many-to-one | yes |
| `fact_returns[region_key]` | `dim_region[region_key]` | many-to-one | yes |

### The two date relationships on `fact_returns`

This is the one modelling decision on this page that changes numbers rather than
convenience.

`docs/kpi_definitions.md` defines return rate by **order-date cohort**: returned
units count against the month the sale happened. So `order_date_key` is the
*active* relationship and `[Return Rate (Units)]` needs no special handling.
`return_date_key` exists as an *inactive* relationship, used only by
`[Refunds by Return Month]` and `[Returned Units by Return Month]` through
`USERELATIONSHIP`.

Getting this backwards does not error. Return rate simply shifts by the returns
lag, so a month's rate reflects items sold in earlier months — and the KPI layer
and the dashboard quietly disagree.

---

## 4. Mark `dim_date` as the date table

```
Table tools ▸ Mark as date table ▸ Date column: date_day
```

**This is not optional and it fails silently.** Against an unmarked table,
`TOTALYTD`, `SAMEPERIODLASTYEAR` and `DATEADD` return results that look
plausible and are wrong at year boundaries. If the validation in step 6 is off
only in January, this is why.

`dim_date` carries an unknown member with `date_key = -1` and a null `date_day`,
and a date table may not contain nulls. Filter the row out in Power Query with
`date_key <> -1`. Nothing disappears from totals: a fact whose key has no match
is still counted, under the blank row Power BI adds to the dimension. The
current data has no such facts.

---

## 5. Apply the theme and the measures

```
View ▸ Themes ▸ Browse for themes ▸ bi/powerbi/theme.json
```

Then paste the measures from `measures.dax`. Tabular Editor handles the whole
file at once; without it, create them one at a time in the order the file lists
them, since later measures reference earlier ones.

Put every measure in a dedicated `_Measures` table (Home ▸ Enter Data, one empty
table) so they are not scattered across the fact tables. Hide the raw numeric
columns on `fact_sales` and `fact_returns` afterwards: `net_revenue_usd` dragged
straight onto a visual bypasses the `is_cancelled` filter and will disagree with
every card on the page.

---

## 6. Validate before building anything

Do this before laying out a single visual. A layout built on numbers that turn
out to be wrong has to be rebuilt.

Make a table visual: `dim_date[month_start_date]` on rows, and `[Revenue]`,
`[Units Sold]`, `[Gross Margin %]`, `[Orders]`, `[Active Customers]`,
`[New Customers]`, `[Retention Rate]`, `[Return Rate (Units)]` as values.
Compare against the warehouse:

```sql
select month_start_date, revenue_usd, units_sold, gross_margin_pct,
       orders, active_customers, new_customers,
       retention_rate_pct, return_rate_units_pct
from kpi.kpi_executive_summary
order by month_start_date;
```

At full scale, expect:

| | |
|---|---|
| Revenue, all months | **$270,963,401.74** |
| Months | 44, from 2023-01 to 2026-08 |
| Gross margin | 18.1% |
| Return rate (units) | 8.11% |
| `Revenue YoY %` | blank for 2023-01 … 2023-12 |
| `Retention Rate` | blank for 2023-01 only |

The two sides compute the same definitions by different routes — DAX over the
star, SQL over the facts — so agreement is evidence. A mismatch is a defect in
one of them, not rounding: both work in numeric rather than float.

Causes, in order of likelihood:

1. `dim_date` is not marked as the date table → wrong at year boundaries.
2. A measure lost its `is_cancelled = FALSE ()` filter → high by about 1.8%.
3. `fact_returns`' active date relationship is on `return_date_key` → return
   rate shifted by the returns lag.
4. A customer count used `customer_key` instead of `customer_id` → inflated by
   the number of SCD2 versions. If it is the *same* number every month, it counts
   `dim_customer` directly instead of reading ids through `fact_sales`.
5. The unknown member (`date_key = -1`) is not filtered out of a visual → an
   extra row with a blank date.

---

## 7. Save as PBIP, not PBIX

```
File ▸ Options and settings ▸ Options ▸ Preview features ▸ Power BI Project (.pbip)
File ▸ Save as ▸ Power BI project
```

Save into `bi/powerbi/`. PBIP writes the report and model as readable JSON and
TMDL instead of a binary blob, so a measure change shows up as a line in a diff
and can be reviewed. A `.pbix` in git is an opaque file that grows the
repository on every save and can only be compared by opening both copies.

`.gitignore` already excludes the `.pbix` cache directories PBIP creates
alongside the project.

---

## Refreshing after the warehouse changes

`make all` rebuilds the warehouse in place; the tables keep their names, so a
refresh in Power BI picks the change up. Two cases need more:

- **A new column** needs Refresh, then unhiding it in the model view.
- **A `--full-refresh` of the facts** replaces every row. The refresh is fine,
  but re-run the validation in step 6 afterwards: that is exactly when an
  incremental-model bug would first become visible in the report.
