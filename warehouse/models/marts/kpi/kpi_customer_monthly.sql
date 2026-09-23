{#
    Order- and customer-level measures at month x region x segment.

    No category, and that absence is the point: 76% of orders contain more than
    one category, so an order cannot be counted as one order in each of them and
    a customer cannot be "active" in each of them. Offering the breakdown would
    produce figures that look authoritative and are not. See
    docs/kpi_definitions.md.

    Retention compares each slice's customer set against the same slice a month
    earlier. A customer who changes segment therefore reads as churned from the
    old slice and not retained in the new one -- 57 customers in this dataset,
    recorded under Known limitations. Company-wide retention, in
    kpi_executive_summary, is exact.

    The prior month is found by date arithmetic rather than lag(), because a
    slice can be absent entirely in a month and lag() would silently reach back
    to whichever month came before in that partition.
#}

with activity as (

    select * from {{ ref('int_customer_monthly_activity') }}

),

by_slice as (

    select
        month_start_date,
        region,
        segment,
        count(distinct customer_id) as active_customers,
        count(distinct customer_id) filter (where is_new_customer) as new_customers,
        count(distinct customer_id) filter (where not is_new_customer)
            as returning_customers,
        sum(orders) as orders,
        sum(revenue_usd) as revenue_usd,
        sum(units_sold) as units_sold
    from activity
    group by month_start_date, region, segment

),

retention as (

    select
        current_month.month_start_date,
        current_month.region,
        current_month.segment,
        count(distinct current_month.customer_id) as retained_customers
    from activity as current_month
    inner join activity as prior_month
        on current_month.customer_id = prior_month.customer_id
            and current_month.region = prior_month.region
            and current_month.segment = prior_month.segment
            and prior_month.month_start_date
            = current_month.month_start_date - interval '1 month'
    group by current_month.month_start_date, current_month.region, current_month.segment

),

prior_totals as (

    select
        by_slice.month_start_date,
        by_slice.region,
        by_slice.segment,
        prior_slice.active_customers as prior_month_customers
    from by_slice
    left join by_slice as prior_slice
        on by_slice.region = prior_slice.region
            and by_slice.segment = prior_slice.segment
            and prior_slice.month_start_date
            = by_slice.month_start_date - interval '1 month'

)

select
    by_slice.month_start_date,
    by_slice.region,
    by_slice.segment,

    by_slice.orders,
    by_slice.revenue_usd,
    by_slice.units_sold,
    cast(
        round(by_slice.revenue_usd / nullif(by_slice.orders, 0), 2) as numeric(12, 2)
    ) as average_order_value_usd,

    by_slice.active_customers,
    by_slice.new_customers,
    by_slice.returning_customers,
    coalesce(retention.retained_customers, 0) as retained_customers,
    prior_totals.prior_month_customers,
    -- Null, not zero, in the first month: there is no prior month to retain
    -- from, and a zero would read as total churn.
    cast(
        round(
            cast(coalesce(retention.retained_customers, 0) as numeric)
            / nullif(prior_totals.prior_month_customers, 0),
            6
        ) as numeric(10, 6)
    ) as retention_rate_pct

from by_slice
left join retention
    on by_slice.month_start_date = retention.month_start_date
        and by_slice.region = retention.region
        and by_slice.segment = retention.segment
left join prior_totals
    on by_slice.month_start_date = prior_totals.month_start_date
        and by_slice.region = prior_totals.region
        and by_slice.segment = prior_totals.segment
