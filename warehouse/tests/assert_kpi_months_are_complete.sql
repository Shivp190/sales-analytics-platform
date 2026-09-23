{#
    The executive summary has one row per month of the warehouse window, with no
    gaps.

    A missing month is the failure mode nobody notices: the trend line simply
    joins the two neighbours and looks smooth. Checked against dim_date's own
    month list rather than a hard-coded count, so it stays correct when the
    window moves.
#}

with expected_months as (

    select distinct month_start_date
    from {{ ref('dim_date') }}
    where date_key <> {{ var('unknown_member_key') }}
        and date_day between
        cast('{{ var('warehouse_start_date') }}' as date)
        and cast('{{ var('warehouse_end_date') }}' as date)

),

actual_months as (

    select month_start_date
    from {{ ref('kpi_executive_summary') }}

)

select
    coalesce(expected_months.month_start_date, actual_months.month_start_date) as month_start_date,
    expected_months.month_start_date is null as unexpected_month,
    actual_months.month_start_date is null as missing_month
from expected_months
full outer join actual_months
    on expected_months.month_start_date = actual_months.month_start_date
where expected_months.month_start_date is null
    or actual_months.month_start_date is null
