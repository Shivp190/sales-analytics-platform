{#
    Daily revenue outside a plausible band, after the warehouse window has had
    time to settle.

    Warn, not error. Revenue genuinely varies -- Q4 peaks run several times a
    quiet February day, and the band is wide enough to allow that. What it
    catches is the shape of a real incident: a day that collapses to near zero
    because a load half-failed, or one that spikes tenfold because a file was
    loaded twice and the dedupe key changed.

    Bounds are stated figures rather than a standard deviation from the mean: a
    distribution check that learns its own threshold from the data will happily
    accept a bad day once enough bad days have accumulated. They are scaled by
    dataset_scale so a 5% CI dataset is measured against a 5% band -- scaling the
    yardstick, not learning it from the data.

    Cancelled orders are excluded, matching the KPI layer, so a day of
    cancellations does not read as a day of no sales.
#}

{{ config(severity='warn', enabled=distribution_checks_enabled()) }}

{#  Full-scale figures, scaled to whatever size the dataset was generated at. #}
{% set scale = var('dataset_scale') | float %}
{% set min_daily_revenue = 20000 * scale %}
{% set max_daily_revenue = 2000000 * scale %}

{#
    The whole test is disabled below half scale -- see
    distribution_checks_enabled(). A 5% dataset carries roughly two orders a
    day, so both bounds misfire: a floor flagged 1,022 days of 1,339, and a
    ceiling flagged a perfectly ordinary day of 18 Electronics lines.
#}

with daily as (

    select
        order_date,
        sum(net_revenue_usd) as revenue_usd,
        count(*) as order_lines
    from {{ ref('fact_sales') }}
    where not is_cancelled
    group by order_date

)

select
    order_date,
    revenue_usd,
    order_lines,
    {{ min_daily_revenue }} as expected_minimum,
    {{ max_daily_revenue }} as expected_maximum
from daily
where revenue_usd < {{ min_daily_revenue }}
    or revenue_usd > {{ max_daily_revenue }}
