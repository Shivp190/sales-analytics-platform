{#
    fact_returns with the *originating sale's* month and attributes.

    Returns attribute to the order-date cohort, so month comes from
    order_date_key, not return_date_key: returned units count against the month
    the sale happened. Attributing them to the month the item came back would
    let a spike in returns reduce a month in which nothing was sold, and would
    put the numerator and denominator of return rate in different periods.

    return_month is carried too, for the returns page's "what came back this
    month" view, but it is not what the KPI models group on.

    Cancelled sales are excluded to match int_sales_enriched, so return rate's
    numerator and denominator cover the same population.
#}

select
    returns.return_id,
    returns.order_line_id,
    returns.customer_key,
    returns.product_key,
    returns.region_key,
    returns.order_date_key,
    returns.return_date_key,

    order_dates.month_start_date,
    return_dates.month_start_date as return_month_start_date,
    regions.region,
    products.category,
    customers.segment,

    returns.reason_code,
    returns.item_condition,
    returns.returned_quantity,
    returns.refund_usd

from {{ ref('fact_returns') }} as returns
inner join {{ ref('fact_sales') }} as sales
    on returns.order_line_id = sales.order_line_id
inner join {{ ref('dim_date') }} as order_dates
    on returns.order_date_key = order_dates.date_key
inner join {{ ref('dim_date') }} as return_dates
    on returns.return_date_key = return_dates.date_key
inner join {{ ref('dim_region') }} as regions
    on returns.region_key = regions.region_key
inner join {{ ref('dim_product') }} as products
    on returns.product_key = products.product_key
inner join {{ ref('dim_customer') }} as customers
    on returns.customer_key = customers.customer_key
where not sales.is_cancelled
