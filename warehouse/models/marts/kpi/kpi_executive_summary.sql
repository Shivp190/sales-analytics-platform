{#
    Every headline KPI at month grain, company-wide, with year-over-year.

    This is the one table where the customer figures are exact. The per-slice
    models count a customer under the segment held at order time, so a customer
    who upgrades can appear in two segments; company-wide there is no slice to
    straddle and every count is a clean distinct.

    Prior year is a self-join on month minus twelve rather than lag(12): a
    missing month would make lag() reach back to the wrong row, and the join
    yields null where there is genuinely no prior year. The first twelve months
    of the window have none, and that null must render as blank rather than as
    -100% growth.

    Aggregated from the fact layer directly, not by rolling up the two slice
    models -- rolling up would inherit their per-slice customer caveats. The
    reconciliation tests assert the two agree where they should.
#}

with monthly_sales as (

    select
        month_start_date,
        sum(quantity) as quantity,
        sum(net_revenue_usd) as net_revenue_usd,
        sum(cogs_usd) as cogs_usd,
        count(*) as order_lines,
        count(distinct order_id) as orders,
        count(distinct customer_id) as active_customers
    from {{ ref('int_sales_enriched') }}
    group by month_start_date

),

monthly_returns as (

    select
        month_start_date,
        sum(returned_quantity) as returned_quantity,
        sum(refund_usd) as refund_usd
    from {{ ref('int_returns_enriched') }}
    group by month_start_date

),

monthly_customers as (

    select
        month_start_date,
        count(distinct customer_id) filter (where is_new_customer) as new_customers
    from {{ ref('int_customer_monthly_activity') }}
    group by month_start_date

),

monthly_retention as (

    select
        current_month.month_start_date,
        count(distinct current_month.customer_id) as retained_customers
    from {{ ref('int_customer_monthly_activity') }} as current_month
    inner join {{ ref('int_customer_monthly_activity') }} as prior_month
        on current_month.customer_id = prior_month.customer_id
            and prior_month.month_start_date
            = current_month.month_start_date - interval '1 month'
    group by current_month.month_start_date

),

combined as (

    select
        monthly_sales.month_start_date,
        monthly_sales.order_lines,
        monthly_sales.orders,
        monthly_sales.active_customers,
        monthly_sales.quantity,
        monthly_sales.net_revenue_usd,
        monthly_sales.cogs_usd,
        coalesce(monthly_returns.returned_quantity, 0) as returned_quantity,
        coalesce(monthly_returns.refund_usd, 0) as refund_usd,
        coalesce(monthly_customers.new_customers, 0) as new_customers,
        coalesce(monthly_retention.retained_customers, 0) as retained_customers
    from monthly_sales
    left join monthly_returns
        on monthly_sales.month_start_date = monthly_returns.month_start_date
    left join monthly_customers
        on monthly_sales.month_start_date = monthly_customers.month_start_date
    left join monthly_retention
        on monthly_sales.month_start_date = monthly_retention.month_start_date

),

measured as (

    select
        month_start_date,
        order_lines,
        orders,
        active_customers,
        new_customers,
        retained_customers,

        {{ aggregate_sales_kpis() }},

        -- Aggregated like the macro's measures: combined is already one row per
        -- month, but mixing a bare column with sum() in one select is not.
        cast(
            round(sum(net_revenue_usd) / nullif(orders, 0), 2) as numeric(12, 2)
        ) as average_order_value_usd

    from combined
    group by
        month_start_date, order_lines, orders, active_customers,
        new_customers, retained_customers

),

with_prior as (

    select
        current_month.*,
        prior_month.active_customers as prior_month_customers,
        prior_year.revenue_usd as prior_year_revenue_usd,
        prior_year.units_sold as prior_year_units_sold,
        prior_year.gross_margin_usd as prior_year_gross_margin_usd,
        prior_year.average_order_value_usd as prior_year_average_order_value_usd,
        prior_year.active_customers as prior_year_active_customers
    from measured as current_month
    left join measured as prior_month
        on prior_month.month_start_date
            = current_month.month_start_date - interval '1 month'
    left join measured as prior_year
        on prior_year.month_start_date
            = current_month.month_start_date - interval '1 year'

)

select
    month_start_date,
    cast(extract(year from month_start_date) as integer) as year_number,
    cast(extract(quarter from month_start_date) as integer) as quarter_of_year,

    order_lines,
    orders,
    units_sold,
    revenue_usd,
    cogs_usd,
    gross_margin_usd,
    gross_margin_pct,
    returned_units,
    refund_usd,
    net_revenue_after_refunds_usd,
    return_rate_units_pct,
    return_rate_value_pct,
    average_order_value_usd,

    active_customers,
    new_customers,
    retained_customers,
    prior_month_customers,
    cast(
        round(cast(retained_customers as numeric) / nullif(prior_month_customers, 0), 6)
        as numeric(10, 6)
    ) as retention_rate_pct,

    prior_year_revenue_usd,
    prior_year_units_sold,
    prior_year_gross_margin_usd,
    prior_year_average_order_value_usd,
    prior_year_active_customers,

    cast(
        round(
            (revenue_usd - prior_year_revenue_usd) / nullif(prior_year_revenue_usd, 0), 6
        ) as numeric(10, 6)
    ) as revenue_yoy_pct,
    cast(
        round(
            cast(units_sold - prior_year_units_sold as numeric)
            / nullif(prior_year_units_sold, 0), 6
        ) as numeric(10, 6)
    ) as units_yoy_pct,
    cast(
        round(
            (gross_margin_usd - prior_year_gross_margin_usd)
            / nullif(prior_year_gross_margin_usd, 0), 6
        ) as numeric(10, 6)
    ) as gross_margin_yoy_pct,
    cast(
        round(
            (average_order_value_usd - prior_year_average_order_value_usd)
            / nullif(prior_year_average_order_value_usd, 0), 6
        ) as numeric(10, 6)
    ) as average_order_value_yoy_pct,
    cast(
        round(
            cast(active_customers - prior_year_active_customers as numeric)
            / nullif(prior_year_active_customers, 0), 6
        ) as numeric(10, 6)
    ) as active_customers_yoy_pct

from with_prior
