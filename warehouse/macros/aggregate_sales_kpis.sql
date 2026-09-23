{#
    The sales KPI measures, in one place.

    kpi_sales_monthly applies this to the real data and
    assert_kpi_math_matches_hand_calculations applies it to a tiny seeded
    fixture whose answers were worked out on paper. That is the whole point: a
    test that recomputed the model's own SQL would prove only that the SQL is
    consistent with itself. Sharing the macro means the arithmetic the dashboard
    reports is the arithmetic that was checked by hand.

    Expects a relation carrying, per row: quantity, net_revenue_usd, cogs_usd,
    returned_quantity and refund_usd, already aggregated to the grain. Returns
    and sales arrive from different tables, so the caller joins them; this macro
    only does the measure arithmetic.

    Every ratio is guarded with nullif so an empty slice yields null rather than
    a division error -- null being the honest answer to "what was the margin on
    nothing?".
#}

{% macro aggregate_sales_kpis() %}

sum(quantity) as units_sold,
sum(net_revenue_usd) as revenue_usd,
sum(cogs_usd) as cogs_usd,
sum(net_revenue_usd) - sum(cogs_usd) as gross_margin_usd,
cast(
    round(
        (sum(net_revenue_usd) - sum(cogs_usd)) / nullif(sum(net_revenue_usd), 0), 6
    ) as numeric(10, 6)
) as gross_margin_pct,

sum(returned_quantity) as returned_units,
sum(refund_usd) as refund_usd,
sum(net_revenue_usd) - sum(refund_usd) as net_revenue_after_refunds_usd,

cast(
    round(cast(sum(returned_quantity) as numeric) / nullif(sum(quantity), 0), 6) as numeric(10, 6)
) as return_rate_units_pct,
cast(
    round(sum(refund_usd) / nullif(sum(net_revenue_usd), 0), 6) as numeric(10, 6)
) as return_rate_value_pct

{% endmacro %}
