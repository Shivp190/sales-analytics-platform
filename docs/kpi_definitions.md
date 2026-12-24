# KPI Definitions

The contract between the warehouse and the dashboard. The `kpi_` models in
`warehouse/models/marts/kpi/` and the measures in `bi/powerbi/measures.dax` must
both match this document exactly. Where the two could disagree, this document
wins and the code is wrong.

Figures quoted are from the shipping dataset (seed 42, scale 1.0) as of the
Phase 7 build.

---

## Scope: what every KPI below excludes

**Cancelled orders are excluded from every metric on this page.** They are
1.83% of gross — 3,493 lines and $5,042,589 — and they were never shipped or
paid for, so counting them would report revenue that does not exist and inflate
average order value.

They are not deleted: `fact_sales` carries every clean line with `order_status`
and `is_cancelled`, so cancellation rate stays answerable from the fact table.
The exclusion happens once, in the KPI layer.

```sql
where not is_cancelled
```

**Rejected rows are already gone.** Staging routes lines that fail a hard rule
to `stg_*_rejected`, so a negative quantity or an orphan product id never
reaches a fact and cannot reach a KPI. `docs/data_quality_injections.md` records
what was rejected and why.

---

## Grain, and what may be sliced by what

Three models, because a measure is only meaningful at the grain it describes.

| Model | Grain | Schema |
|---|---|---|
| `kpi_sales_monthly` | month × region × category × segment | `kpi` |
| `kpi_customer_monthly` | month × region × segment | `kpi` |
| `kpi_executive_summary` | month, company-wide | `kpi` |

**Why order- and customer-level metrics carry no category breakdown.** 43,922 of
58,114 orders — 76% — contain products from more than one category. An order
therefore cannot be attributed to a single category, so average order value,
customer acquisition and retention are undefined per category and are not
offered. Splitting them would produce numbers that look authoritative and are
not.

Region is safe at every grain: no order spans more than one sales territory.

**Ratios are stored with their components.** `gross_margin_pct`,
`return_rate_units_pct`, `return_rate_value_pct` and `retention_rate_pct` cannot
be averaged across slices. Every model carries the numerator and denominator
next to the ratio; Power BI recomputes from those, and the stored ratio is for
reading the table directly.

---

## Revenue

Sum of net line revenue in USD, after discounts and before returns.

```sql
sum(net_revenue_usd)
```

Line amounts are converted from the order's local currency at the ECB rate for
the **order date** (`fact_sales.fx_rate`). Discounts are already deducted:
`net_amount_local = gross_amount_local - discount_amount_local`.

Valid at every grain.

### Net revenue after refunds

Revenue less refunds, with refunds attributed to the month of the **originating
sale**, not the month the refund was issued — so the figure answers "what did
this month's selling ultimately earn?".

```sql
sum(net_revenue_usd) - sum(refund_usd)
```

Refunds convert at the **return date** rate, because that is when the cash left.
Sales and refunds on one line can therefore use different rates when FX has
moved; both local amounts and both rates are carried on the facts so the
difference stays inspectable.

---

## Gross margin %

```sql
(sum(net_revenue_usd) - sum(cogs_usd)) / nullif(sum(net_revenue_usd), 0)
```

`cogs_usd` is `quantity × unit_cost_usd` taken from the `dim_product` version
**valid on the order date**. This is the reason `dim_product` is a Type 2
dimension: valuing COGS at today's cost would restate every prior month's margin
whenever a supplier price changed.

Margin is computed against revenue *after* discount but *before* refunds, so it
measures the profitability of what was sold. A discount erodes margin; a refund
does not retroactively change it.

Valid at every grain. Not additive — recompute from the components.

---

## Units sold

```sql
sum(quantity)
```

Valid at every grain.

---

## Average order value

Revenue divided by the number of distinct orders.

```sql
sum(net_revenue_usd) / nullif(count(distinct order_id), 0)
```

Valid at **month × region × segment** only. An order spanning three categories
cannot be counted as one order in each of them, so this metric is absent from
`kpi_sales_monthly`.

---

## Customer acquisition

Customers whose **first order** falls in the period.

```sql
count(distinct customer_id) where first_order_date is in the month
```

First order, not signup: a customer who signs up in March and buys in June
belongs to June, because that is when the relationship began earning.

**First *completed* order.** A cancelled order is not an acquisition, so the KPI
layer derives the acquisition month from completed orders only, in
`int_customer_monthly_activity`. This deliberately differs from
`dim_customer.first_order_date`, which counts every order the customer placed —
correct for a dimension, which describes the customer rather than the KPI
layer's view of them. 89 customers placed a cancelled order before their first
completed one; taking the dimension's date would leave them active in a later
month but acquired in none, undercounting the base by that much.

Valid at **month × region × segment** only.

---

## Customer retention

Customers who ordered in both the prior and the current month, over customers
who ordered in the prior month.

```sql
count(distinct customers active in both months)
  / nullif(count(distinct customers active in the prior month), 0)
```

Month over month, not against the same month a year earlier. Null for the first
month of the window, which has no prior month.

Valid at **month × region × segment**, with the caveat recorded under Known
limitations below.

---

## Return rate

Two measures, both attributed to the **order-date cohort** — returned units
count against the month the sale happened, not the month the item came back.
Otherwise a spike in returns would appear to reduce a month in which nothing was
sold.

By units:

```sql
sum(returned_quantity) / nullif(sum(quantity), 0)
```

By value:

```sql
sum(refund_usd) / nullif(sum(net_revenue_usd), 0)
```

`fact_returns` carries `order_date_key` alongside `return_date_key` and inherits
the originating sale's dimension keys, so the numerator and denominator always
sit on the same dimension version.

Currently 8.11% by units company-wide, ranging 6.2% (Office Supplies) to 11.7%
(Apparel).

Valid at every grain.

---

## Year-over-year growth

```sql
(current_period - same_period_prior_year) / nullif(same_period_prior_year, 0)
```

"Same period prior year" is the same calendar month twelve months earlier, found
by joining on `month_start_date - interval '1 year'`. `dim_date` also carries
`prior_year_date_key` for day-level comparisons in DAX.

Null for the first twelve months of the window (2023-01 through 2023-12), which
have no prior year in the data. This is a real absence, not a zero, and must
render as blank rather than as -100%.

Computed for revenue, units, gross margin, average order value and active
customers in `kpi_executive_summary`.

---

## Known limitations

Recorded because each one is a real edge in this data, with a known size.

**Customer counts by segment can exceed the company total.** A customer is
counted under the segment held *when the order was placed*, which is what the
Type 2 dimension exists to support. 57 customers of 6,212 have ordered under
more than one segment, so a distinct-customer count summed across segments can
exceed the company-wide figure by up to 57. Revenue and unit slices are
unaffected and sum exactly.

**Retention reads a segment change as churn.** A customer who upgrades from
Consumer to SMB between two months leaves the Consumer prior-month set and is
not in the SMB prior-month set, so they count as churned from one slice and not
retained in the other. Same 57 customers. Company-wide retention is exact;
per-segment retention is slightly pessimistic.

**Retention is null for the first month** (2023-01) and **YoY is null for the
first twelve** (2023-01 through 2023-12).

**Monthly grain is the finest offered.** The dimension history behind these
numbers is observed at month end — a customer whose segment changed on the 10th
carries the old segment until the 31st. See
[ADR-0001](adr/0001-scd2-via-replayed-snapshots.md). A weekly or daily KPI
layer would imply a precision the history does not have.

---

## Where these are implemented

| Layer | Location |
|---|---|
| dbt models | `warehouse/models/marts/kpi/` |
| Shared aggregation | `warehouse/macros/aggregate_sales_kpis.sql` |
| Hand-calculated checks | `warehouse/seeds/kpi_fixture_*.csv` |
| Reconciliation tests | `warehouse/tests/assert_kpi_*.sql` |
| Behavioural tests | `tests/test_kpis.py` |
| Power BI measures | `bi/powerbi/measures.dax` (Phase 10) |
