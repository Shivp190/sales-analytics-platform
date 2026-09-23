{#
    The KPI layer must equal the fact layer, cancelled orders removed.

    docs/kpi_definitions.md states that exclusion once and every model inherits
    it through int_sales_enriched. This asserts the chain actually holds: if a
    join in the intermediate layer ever fans out, or a filter drifts, the
    dashboard's headline revenue silently stops matching the warehouse and this
    is what catches it.

    Both KPI models and the executive summary are checked against the same fact
    total, so a disagreement names which one broke.
#}

with fact_totals as (

    select
        sum(net_revenue_usd) as revenue_usd,
        sum(cogs_usd) as cogs_usd,
        sum(quantity) as units_sold
    from {{ ref('fact_sales') }}
    where not is_cancelled

),

sales_monthly as (

    select
        sum(revenue_usd) as revenue_usd,
        sum(cogs_usd) as cogs_usd,
        sum(units_sold) as units_sold
    from {{ ref('kpi_sales_monthly') }}

),

executive as (

    select
        sum(revenue_usd) as revenue_usd,
        sum(cogs_usd) as cogs_usd,
        sum(units_sold) as units_sold
    from {{ ref('kpi_executive_summary') }}

)

select
    'kpi_sales_monthly' as model_name,
    fact_totals.revenue_usd as fact_revenue,
    sales_monthly.revenue_usd as model_revenue,
    fact_totals.units_sold as fact_units,
    sales_monthly.units_sold as model_units
from fact_totals
cross join sales_monthly
where
    abs(fact_totals.revenue_usd - sales_monthly.revenue_usd) > 0.01
    or abs(fact_totals.cogs_usd - sales_monthly.cogs_usd) > 0.01
    or fact_totals.units_sold <> sales_monthly.units_sold

union all

select
    'kpi_executive_summary' as model_name,
    fact_totals.revenue_usd as fact_revenue,
    executive.revenue_usd as model_revenue,
    fact_totals.units_sold as fact_units,
    executive.units_sold as model_units
from fact_totals
cross join executive
where
    abs(fact_totals.revenue_usd - executive.revenue_usd) > 0.01
    or abs(fact_totals.cogs_usd - executive.cogs_usd) > 0.01
    or fact_totals.units_sold <> executive.units_sold
