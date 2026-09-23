{#
    One row per customer per month they ordered in, with the region and segment
    they held at the time.

    The basis for every customer-level KPI. Acquisition reads first_order_month,
    retention compares a month's set against the prior month's, and active
    customers is a count of these rows.

    No category: an order spanning three categories cannot make a customer
    active in each of them. See docs/kpi_definitions.md.

    A customer can appear twice in a month only if they changed region or
    segment within it, which the monthly snapshot cadence makes rare; the
    distinct counts downstream are on customer_id, so that resolves itself
    company-wide. Per-segment it is the 57-customer caveat in the definitions.

    First order is derived here rather than taken from dim_customer.
    dim_customer.first_order_date counts every order a customer placed,
    cancelled ones included -- correct for a dimension, which describes the
    customer rather than the KPI layer's view of them. But the KPI layer
    excludes cancelled orders, so 89 customers whose first order was cancelled
    would be active in a later month while never being counted as acquired in
    any month, and acquisition would undercount the base by that much.
    docs/kpi_definitions.md says a cancelled order is not an acquisition, so the
    first *completed* order is what counts.
#}

with activity as (

    select
        customer_id,
        month_start_date,
        region,
        segment,
        count(distinct order_id) as orders,
        sum(net_revenue_usd) as revenue_usd,
        sum(quantity) as units_sold
    from {{ ref('int_sales_enriched') }}
    group by
        customer_id,
        month_start_date,
        region,
        segment

),

with_first_order as (

    select
        activity.*,
        min(month_start_date) over (partition by customer_id) as first_order_month
    from activity

)

select
    customer_id,
    month_start_date,
    region,
    segment,
    first_order_month,
    -- The acquisition flag, evaluated once here so every consumer agrees.
    first_order_month = month_start_date as is_new_customer,
    orders,
    revenue_usd,
    units_sold

from with_first_order
