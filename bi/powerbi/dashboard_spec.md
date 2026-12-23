# Dashboard Specification

Four pages, in the order a reader should meet them: what happened, where it
happened, who it happened to, and what came back. Each page answers a small
number of questions completely rather than every question partially.

Measures are in [`measures.dax`](measures.dax); definitions are in
[`../../docs/kpi_definitions.md`](../../docs/kpi_definitions.md), which is the
contract for both. Colours and typography come from
[`theme.json`](theme.json).

Canvas is 1280 × 720 (16:9) throughout, so pages can be presented as slides
without rescaling.

**About the numbers in the wireframes.** They are the real figures from the
full-scale warehouse for each page's default selection, so a layout can be
checked against what should render: August 2026 on Executive Overview and
Customers, 2025 on Sales Performance, all months on Returns.

**Why pages open with a period selected.** With nothing selected, a
year-over-year figure would compare 44 months with the 32 that have a prior year.
The YoY measures return blank in that case. The monthly trend charts ignore the
page's period slicer, since a trend of one month is a dot.

---

## Conventions used on every page

**One slicer bar, top, spanning the canvas.** Date range, Region, Segment.
Category is deliberately *not* in the global bar — it is valid on the Sales
Performance and Returns pages and undefined for the order- and customer-level
measures elsewhere. A slicer that silently breaks two pages is worse than a
slicer that only exists where it means something.

**Time is always left to right, and always monthly.** The dimension history
behind these numbers is observed at month end, so a weekly or daily trend would
imply precision the warehouse does not have.

**Blank is not zero.** YoY is blank for 2023-01 through 2023-12 and retention is
blank for 2023-01, because there is no prior period. Cards must show "—", never
0% or -100%.

**Every percentage carries its components within one click.** Margin %, return
rate and retention are ratios and are not additive; a reader who wants to check
one should find the numerator and denominator in the drill-through, not have to
recompute them.

---

## Page 1 — Executive Overview

*The month in one screen. If someone reads only this page, they should leave
with the right impression.*

```
┌──────────────────────────────────────────────────────────────────────────────┐
│  Sales Analytics · Executive Overview          [Date ▾] [Region ▾] [Segment ▾]│
├──────────────┬──────────────┬──────────────┬──────────────┬──────────────────┤
│ REVENUE      │ GROSS MARGIN │ ORDERS       │ AVG ORDER    │ ACTIVE CUSTOMERS │
│ $8.4M        │ 18.8%        │ 1,552        │ $5,422       │ 1,068            │
│ ▲ 26.6% YoY  │ ▼ 0.3pp YoY  │ ▲ 18.3% YoY  │ ▲ 7.0% YoY   │ ▲ 17.1% YoY      │
├──────────────┴──────────────┴──────────────┴─────┬────────────────────────────┤
│                                                   │                            │
│   Revenue by month, with prior year               │   Revenue by region        │
│   ── current   ┄┄ prior year                      │   (horizontal bars,        │
│                                                   │    ranked, data labels)    │
│      ╱╲      ╱╲        ╱╲                         │                            │
│   ╱╲╱  ╲╱╲╱╲╱  ╲╱╲  ╱╲╱  ╲                        │   North America  ████ 71%  │
│   ┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄┄                        │   EMEA           ██   23%  │
│                                                   │   Latin America  █     6%  │
│   Jan ─────────────────────────── Aug             │                            │
├───────────────────────────────────────────────────┴────────────────────────────┤
│   Revenue and margin % by month (combo: columns + line on secondary axis)       │
│   Shows the two together because margin falling while revenue rises is the      │
│   single most important thing this business can be doing, and neither chart     │
│   alone says it.                                                                │
└────────────────────────────────────────────────────────────────────────────────┘
```

| Element | Visual | Fields |
|---|---|---|
| KPI cards | Card | `[Revenue (Card)]`, `[Gross Margin %]`, `[Orders]`, `[Average Order Value]`, `[Active Customers]`, each with its `YoY %` measure beneath |
| Revenue trend | Line chart | Axis `dim_date[month_start_date]`; values `[Revenue]`, `[Revenue PY]` |
| Revenue by region | Bar chart | Axis `dim_region[region]`; value `[Revenue]` |
| Revenue and margin | Line and stacked column | Axis `dim_date[month_start_date]`; column `[Revenue]`; line `[Gross Margin %]` |

**Why margin sits next to revenue rather than on its own page.** At full scale
revenue grows 19–22% a year while margin drifts from 19.2% to 16.7% as the
low-margin Electronics mix grows. Those two facts belong in one eyeline.

---

## Page 2 — Sales Performance

*Where the revenue comes from, and what it costs to earn.*

```
┌──────────────────────────────────────────────────────────────────────────────┐
│  Sales Performance                   [Date ▾] [Region ▾] [Segment ▾] [Cat ▾] │
├────────────────────────────────────────┬─────────────────────────────────────┤
│  Revenue by category and month          │  Margin % by category               │
│  (stacked columns, monthly)             │  (bars, ranked ascending)           │
│                                         │                                     │
│   ███ Electronics                       │   Electronics    ██       10.6%     │
│   ███ Apparel                           │   Furniture      ████     20.2%     │
│   ███ Furniture                         │   Office Supp.   █████    25.2%     │
│   ███ Accessories                       │   Accessories    ███████  39.1%     │
│   ███ Office Supplies                   │   Apparel        ████████ 42.2%     │
├────────────────────────────────────────┴─────────────────────────────────────┤
│  Territory detail (matrix: region → country → territory), 2025                │
│  ┌──────────────────┬──────────┬──────────┬──────────┬──────────┬──────────┐ │
│  │ Region / Country │ Revenue  │ Units    │ Margin % │ AOV      │ YoY %    │ │
│  ├──────────────────┼──────────┼──────────┼──────────┼──────────┼──────────┤ │
│  │ ▾ North America  │  $59.9M  │  151,554 │   15.2%  │  $4,781  │  ▲ 18.8% │ │
│  │     United States│  $51.0M  │  128,020 │   16.0%  │  $4,819  │  ▲ 17.9% │ │
│  │     Canada       │   $8.9M  │   23,534 │   11.0%  │  $4,575  │  ▲ 24.2% │ │
│  │ ▾ EMEA           │  $17.2M  │   40,102 │   22.6%  │  $5,262  │  ▲ 43.4% │ │
│  └──────────────────┴──────────┴──────────┴──────────┴──────────┴──────────┘ │
└──────────────────────────────────────────────────────────────────────────────┘
```

| Element | Visual | Fields |
|---|---|---|
| Revenue by category | Stacked column | Axis `dim_date[month_start_date]`; legend `dim_product[category]`; value `[Revenue]` |
| Margin by category | Bar chart | Axis `dim_product[category]`; value `[Gross Margin %]`, sorted ascending |
| Territory detail | Matrix | Rows `dim_region[region]` → `[country_name]` → `[sales_territory]`; values `[Revenue]`, `[Units Sold]`, `[Gross Margin %]`, `[AOV by Category Guard]`, `[Revenue YoY %]` |

**The AOV column uses the guard measure, not `[Average Order Value]`.** This
page has a category slicer, and 76% of orders contain more than one category.
With a category selected the guard renders "Not defined per product — an order
spans several categories" instead of a number that looks authoritative and is
not. This is the one place in the report where a measure deliberately refuses to
answer.

---

## Page 3 — Customers

*Acquisition, and whether it stuck.*

```
┌──────────────────────────────────────────────────────────────────────────────┐
│  Customers                                  [Date ▾] [Region ▾] [Segment ▾]  │
├──────────────┬──────────────┬──────────────┬─────────────────────────────────┤
│ ACTIVE       │ NEW          │ RETURNING    │ RETENTION (MoM)                 │
│ 1,068        │ 139          │ 929          │ 48.8%                           │
├──────────────┴──────────────┴──────────────┴─────────────────────────────────┤
│  New vs returning customers by month (stacked columns)                        │
│  The stack matters: total active rising on new customers alone is a very       │
│  different business from one where the returning band is thickening.           │
├──────────────────────────────────────────────────────────────────────────────┤
│  Cohort retention matrix                                                      │
│  Rows: cohort month (dim_customer[cohort_month])                              │
│  Cols: months since first order (0, 1, 2 …)                                   │
│  Values: % of cohort ordering, light → dark.                                   │
│                                                                                │
│         │  0  │  1  │  2  │  3  │  4  │  5  │  6  │                            │
│  2023-01│  99%│  42%│  41%│  48%│  45%│  38%│  36%│                            │
│  2023-02│  99%│  37%│  35%│  40%│  33%│  33%│  29%│                            │
│  2026-05│  99%│  60%│  46%│  46%│   – │   – │   – │                            │
│         Later cohorts have had less time. Month 0 is below 100% where a first  │
│         order was cancelled: the cohort month counts it, the measure does not. │
└──────────────────────────────────────────────────────────────────────────────┘
```

| Element | Visual | Fields |
|---|---|---|
| Customer cards | Card | `[Active Customers]`, `[New Customers]`, `[Returning Customers]`, `[Retention Rate]` |
| New vs returning | Stacked column | Axis `dim_date[month_start_date]`; values `[New Customers]`, `[Returning Customers]` |
| Cohort matrix | Matrix | Rows `dim_customer[cohort_month]`; columns a months-since-first-order calculated column; values a cohort retention measure |

**Two things to say on this page, in a text box.** Retention is month over
month, not against the same month last year, and it is blank for 2023-01. And a
customer is counted under the segment they held *when they ordered*, so
filtering by segment can total slightly more than the company figure — 57
customers of 6,212 have ordered under more than one. Both are in the contract
under Known limitations; a reader who spots the discrepancy and finds no
explanation will distrust the whole report.

---

## Page 4 — Returns

*What came back, why, and whether it is getting worse.*

```
┌──────────────────────────────────────────────────────────────────────────────┐
│  Returns                                    [Date ▾] [Region ▾] [Cat ▾]      │
├──────────────┬──────────────┬──────────────┬─────────────────────────────────┤
│ RETURN RATE  │ REFUNDS      │ RETURNED     │ NET REVENUE AFTER REFUNDS       │
│ 8.11%        │ $23.5M       │ 56,427 units │ $247.5M                         │
├──────────────┴──────────────┴─────┬────────┴─────────────────────────────────┤
│  Return rate by category            │  Reasons (bars, ranked)                 │
│  (bars, ranked descending)          │                                         │
│   Apparel          ████████ 11.7%   │   no_longer_needed    ████████          │
│   Electronics      ██████    9.1%   │   not_as_described    ██████            │
│   Furniture        █████     8.4%   │   damaged_in_transit  █████             │
│   Accessories      ████      6.9%   │   quality_issue       ████              │
│   Office Supplies  ███       6.2%   │   wrong_item_shipped  ████              │
│                                     │   late_delivery       ██                │
├─────────────────────────────────────┴─────────────────────────────────────────┤
│  Refunds by order month vs by return month (two lines)                        │
│  The gap between them is the returns lag. Plotting only one invites the        │
│  reader to conclude the wrong thing about which month had a problem.           │
└───────────────────────────────────────────────────────────────────────────────┘
```

| Element | Visual | Fields |
|---|---|---|
| Return cards | Card | `[Return Rate (Units)]`, `[Refunds]`, `[Returned Units]`, `[Net Revenue After Refunds]` |
| Rate by category | Bar chart | Axis `dim_product[category]`; value `[Return Rate (Units)]` |
| Reasons | Bar chart | Axis `fact_returns[reason_code]`; value `[Returned Units]` |
| Lag comparison | Line chart | Axis `dim_date[month_start_date]`; values `[Refunds]`, `[Refunds by Return Month]` |

**Both return-rate measures attribute to the order-date cohort**, so the
numerator and denominator describe the same period. `[Refunds by Return Month]`
is the deliberate exception and is the only measure on this page using the
inactive date relationship — label it clearly on the visual, because the two
lines look interchangeable and are not.

---

## What is deliberately absent

**No daily trends.** The snapshot history is observed at month end, so a daily
line would imply precision the dimensions do not carry.

**No forecast.** Nothing in the warehouse produces one. A trend line extended by
Power BI's built-in forecast would be a chart of its own assumptions, presented
with the authority of the rest of the page. It is on the stretch list in
PLAN.md, where it belongs, behind a model that can be tested.

**No customer-level detail page.** The dataset is synthetic; a drill-through to
named individuals would demonstrate nothing and invites reading fabricated
people as real ones.
