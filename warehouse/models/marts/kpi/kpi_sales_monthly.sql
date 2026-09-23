{#
    Additive sales measures at month x region x category x segment.

    Everything here sums cleanly across any combination of the four grain
    columns, which is what makes this table safe to hand to a BI tool. Average
    order value, acquisition and retention are deliberately absent: 76% of
    orders span more than one category, so those cannot be attributed to one and
    live in kpi_customer_monthly instead.

    Returns are joined on the *sale's* month and keys, not the return's, so
    return rate's numerator and denominator describe the same cohort. A month
    with sales but no returns keeps its row with zeros rather than dropping out,
    which is why the join is a left join and the measures coalesce.

    The measure arithmetic lives in aggregate_sales_kpis() so the hand-checked
    fixture test exercises this exact SQL.
#}

with sales as (

    select
        month_start_date,
        region,
        category,
        segment,
        sum(quantity) as quantity,
        sum(net_revenue_usd) as net_revenue_usd,
        sum(cogs_usd) as cogs_usd,
        count(*) as order_lines,
        count(distinct order_id) as orders_touching_slice
    from {{ ref('int_sales_enriched') }}
    group by month_start_date, region, category, segment

),

returns as (

    select
        month_start_date,
        region,
        category,
        segment,
        sum(returned_quantity) as returned_quantity,
        sum(refund_usd) as refund_usd
    from {{ ref('int_returns_enriched') }}
    group by month_start_date, region, category, segment

),

combined as (

    select
        sales.month_start_date,
        sales.region,
        sales.category,
        sales.segment,
        sales.order_lines,
        sales.orders_touching_slice,
        sales.quantity,
        sales.net_revenue_usd,
        sales.cogs_usd,
        coalesce(returns.returned_quantity, 0) as returned_quantity,
        coalesce(returns.refund_usd, 0) as refund_usd
    from sales
    left join returns
        on sales.month_start_date = returns.month_start_date
            and sales.region = returns.region
            and sales.category = returns.category
            and sales.segment = returns.segment

)

select
    month_start_date,
    region,
    category,
    segment,
    order_lines,
    -- Not a count of orders "in" this slice: an order spanning three categories
    -- is counted in all three, so this never sums to the company order count.
    -- Named to make that obvious. Average order value uses
    -- kpi_customer_monthly, where an order belongs to exactly one row.
    orders_touching_slice,

    {{ aggregate_sales_kpis() }}

from combined
group by month_start_date, region, category, segment, order_lines, orders_touching_slice
