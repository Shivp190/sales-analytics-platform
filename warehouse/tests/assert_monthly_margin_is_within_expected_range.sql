{#
    Monthly gross margin outside the band the business actually runs in.

    Warn, not error: margin genuinely moves with product mix and with Q4
    discounting, and the point is to notice a month that has left the envelope,
    not to block a deploy over it. Full-scale months run between roughly 9% and
    22%, so 5-40% is wide enough to allow real movement and narrow enough that
    a COGS or FX regression shows up.

    A singular test rather than a YAML one because it has to switch off below
    half scale -- see distribution_checks_enabled() -- and dbt's generic-test
    config parser requires a literal boolean for `enabled`, accepting neither a
    macro call nor rendered Jinja. A singular test's own config() takes the
    macro directly.

    Unlike the revenue and customer bands, this one is a ratio and cannot be
    scaled: at 5% a single heavy-discount month dragged margin to 3.3%, which is
    ordinary variance in a thin month rather than anything to look at.
#}

{{ config(severity='warn', enabled=distribution_checks_enabled()) }}

{% set min_margin_pct = 0.05 %}
{% set max_margin_pct = 0.40 %}

select
    month_start_date,
    gross_margin_pct,
    revenue_usd,
    gross_margin_usd,
    {{ min_margin_pct }} as expected_minimum,
    {{ max_margin_pct }} as expected_maximum

from {{ ref('kpi_executive_summary') }}
where gross_margin_pct < {{ min_margin_pct }}
    or gross_margin_pct > {{ max_margin_pct }}
