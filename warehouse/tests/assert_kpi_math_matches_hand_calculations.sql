{#
    PLAN.md Phase 7: hand-calculated fixture tests on a tiny known dataset.

    The measure arithmetic lives in aggregate_sales_kpis(), and this applies that
    same macro to a four-row fixture whose answers were worked out on paper in
    kpi_fixture_expected.csv. A test that recomputed the model's own SQL would
    prove only that the SQL agrees with itself; sharing the macro means the
    arithmetic the dashboard reports is the arithmetic that was checked.

    The fixture covers the three cases worth pinning down: a slice aggregating
    more than one row, a slice with a heavy return rate, and a slice with no
    returns at all -- the last catching a regression where a missing left join
    turns zero returns into a null rate.

    Every measure is compared, not just revenue, so a change to any one of them
    has to be a deliberate edit to the expected answers.
#}

with computed as (

    select
        month_start_date,
        region,
        category,
        segment,
        {{ aggregate_sales_kpis() }}
    from {{ ref('kpi_fixture_sales') }}
    group by month_start_date, region, category, segment

),

compared as (

    select
        coalesce(computed.month_start_date, expected.month_start_date) as month_start_date,
        coalesce(computed.region, expected.region) as region,
        coalesce(computed.category, expected.category) as category,
        coalesce(computed.segment, expected.segment) as segment,
        computed.month_start_date is null as missing_from_computed,
        expected.month_start_date is null as missing_from_expected,

        computed.units_sold,
        expected.units_sold as expected_units_sold,
        computed.revenue_usd,
        expected.revenue_usd as expected_revenue_usd,
        computed.cogs_usd,
        expected.cogs_usd as expected_cogs_usd,
        computed.gross_margin_usd,
        expected.gross_margin_usd as expected_gross_margin_usd,
        computed.gross_margin_pct,
        expected.gross_margin_pct as expected_gross_margin_pct,
        computed.returned_units,
        expected.returned_units as expected_returned_units,
        computed.refund_usd,
        expected.refund_usd as expected_refund_usd,
        computed.net_revenue_after_refunds_usd,
        expected.net_revenue_after_refunds_usd as expected_net_revenue_after_refunds_usd,
        computed.return_rate_units_pct,
        expected.return_rate_units_pct as expected_return_rate_units_pct,
        computed.return_rate_value_pct,
        expected.return_rate_value_pct as expected_return_rate_value_pct

    from computed
    full outer join {{ ref('kpi_fixture_expected') }} as expected
        on computed.month_start_date = expected.month_start_date
            and computed.region = expected.region
            and computed.category = expected.category
            and computed.segment = expected.segment

)

select * from compared
where
    missing_from_computed
    or missing_from_expected
    or units_sold <> expected_units_sold
    or revenue_usd <> expected_revenue_usd
    or cogs_usd <> expected_cogs_usd
    or gross_margin_usd <> expected_gross_margin_usd
    or gross_margin_pct <> expected_gross_margin_pct
    or returned_units <> expected_returned_units
    or refund_usd <> expected_refund_usd
    or net_revenue_after_refunds_usd <> expected_net_revenue_after_refunds_usd
    or return_rate_units_pct <> expected_return_rate_units_pct
    or return_rate_value_pct <> expected_return_rate_value_pct
