{#
    gross_margin_usd must equal net_revenue_usd - cogs_usd on every row, and the
    USD conversion must agree with the local amounts at the row's own rate.

    Cheap to check and it pins the arithmetic down, so a later refactor of the
    conversion cannot quietly change what margin means. The tolerance is one
    cent per row: each USD column is rounded independently, so recomputing from
    the local figures can differ in the last place.
#}

select
    order_line_id,
    net_revenue_usd,
    cogs_usd,
    gross_margin_usd,
    net_amount_local,
    fx_rate

from {{ ref('fact_sales') }}
where
    abs(gross_margin_usd - (net_revenue_usd - cogs_usd)) > 0.001
    or abs(net_revenue_usd - net_amount_local / fx_rate) > 0.01
    or abs(gross_amount_local - (net_amount_local + discount_amount_local)) > 0.01
