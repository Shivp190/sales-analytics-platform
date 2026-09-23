{#
    First order per customer, and the cohort month that follows from it.

    Cohort is keyed on first *order*, not signup: a customer who signs up in
    March and buys in June belongs to the June cohort for retention purposes,
    because that is when the relationship started earning. docs/kpi_definitions.md
    defines customer acquisition the same way — "customers whose first order
    falls in the period" — so acquisition and retention agree by construction.

    Cancelled orders still count. The customer ordered; whether the order later
    unwound is a returns question, not an acquisition one.

    Built from stg_orders, so orders whose lines were all rejected still date the
    cohort. Customers who have never ordered are absent here and land on a null
    first_order_date in dim_customer.
#}

select
    customer_id,
    min(order_date) as first_order_date,
    cast(date_trunc('month', min(order_date)) as date) as cohort_month,
    count(distinct order_id) as lifetime_order_count

from {{ ref('stg_orders') }}
group by customer_id
