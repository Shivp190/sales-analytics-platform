{#
    PLAN.md Phase 6, condition 1: fact net revenue reconciles to cleaned staging
    within $0.01.

    The arithmetic is deliberately recomputed from staging rather than read back
    from the fact, so what this proves is that the joins and the incremental
    merge neither lost a row nor duplicated one. A fanned-out dimension join --
    the classic SCD2 failure -- shows up here immediately as an inflated total.

    Three figures are compared, so a failure says which layer broke: the row
    count isolates a join problem, the local total isolates the fact's own
    arithmetic, and the USD total isolates FX.
#}

with expected as (

    select
        count(*) as row_count,
        sum(order_lines.net_amount_local) as net_local,
        sum(
            cast(round(order_lines.net_amount_local / fx.rate, 2) as numeric(12, 2))
        ) as net_usd
    from {{ ref('stg_order_lines') }} as order_lines
    inner join {{ ref('stg_orders') }} as orders
        on order_lines.order_id = orders.order_id
    inner join {{ ref('stg_fx_rates') }} as fx
        on orders.order_date = fx.rate_date
            and orders.currency_code = fx.quote_currency

),

actual as (

    select
        count(*) as row_count,
        sum(net_amount_local) as net_local,
        sum(net_revenue_usd) as net_usd
    from {{ ref('fact_sales') }}

)

select
    expected.row_count as expected_row_count,
    actual.row_count as actual_row_count,
    expected.net_local as expected_net_local,
    actual.net_local as actual_net_local,
    expected.net_usd as expected_net_usd,
    actual.net_usd as actual_net_usd

from expected
cross join actual
where
    expected.row_count <> actual.row_count
    or abs(expected.net_local - actual.net_local) > 0.01
    or abs(expected.net_usd - actual.net_usd) > 0.01
