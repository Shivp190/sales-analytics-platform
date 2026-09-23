{#
    The date dimension: one row per day across the warehouse window.

    The calendar half comes from dbt_date.get_date_dimension, which already
    supplies the awkward parts — ISO weeks, month and quarter boundaries, and
    prior_year_date_day, the same-date-last-year link the YoY measures need.
    Layered on top:

    * a fiscal calendar, offset from the calendar year by fiscal_year_start_month
      and labelled by the year it *starts* in, so FY2024 runs 2024-02-01 through
      2025-01-31. A plain month offset, not a 4-5-4 retail calendar: the KPI
      layer reports on month grain, and 4-5-4 periods would not line up with the
      monthly revenue definitions in docs/kpi_definitions.md.
    * is_weekend and is_holiday, which is what explains an otherwise alarming
      dip in daily order counts.
    * prior_year_date_key, so a YoY measure is a key join rather than date
      arithmetic repeated in every DAX expression.

    date_key is an integer yyyymmdd, not a hash. Date dimensions are the standard
    exception to the surrogate-key convention: the key is human-readable in a
    query plan, sorts chronologically, and is what Power BI expects to mark as
    the date table.
#}

{% set fiscal_start_month = var('fiscal_year_start_month', 2) %}

{#
    get_date_dimension's spine is end-exclusive, so the window's own last day
    would be missing — and orders land on it. Step the bound forward a day.
#}
{% set window_end = modules.datetime.date.fromisoformat(var('warehouse_end_date')) %}
{% set spine_end = (window_end + modules.datetime.timedelta(days=1)).isoformat() %}

with calendar as (

    {{ dbt_date.get_date_dimension(
        var('warehouse_start_date'),
        spine_end
    ) }}

),

holidays as (

    select
        date_day,
        holiday_name
    from {{ ref('int_us_holidays') }}

),

enriched as (

    select
        cast(to_char(calendar.date_day, 'YYYYMMDD') as integer) as date_key,
        calendar.date_day,
        cast(
            to_char(calendar.prior_year_date_day, 'YYYYMMDD') as integer
        ) as prior_year_date_key,
        calendar.prior_year_date_day,

        calendar.day_of_week,
        calendar.day_of_week_name,
        calendar.day_of_week_name_short,
        calendar.day_of_month,
        calendar.day_of_year,
        calendar.day_of_week in (6, 7) as is_weekend,
        holidays.date_day is not null as is_holiday,
        holidays.holiday_name,

        calendar.week_of_year,
        calendar.iso_week_of_year,
        calendar.iso_week_start_date,
        calendar.iso_week_end_date,

        calendar.month_of_year,
        calendar.month_name,
        calendar.month_name_short,
        calendar.month_start_date,
        calendar.month_end_date,

        calendar.quarter_of_year,
        calendar.quarter_start_date,
        calendar.quarter_end_date,

        calendar.year_number,
        calendar.year_start_date,
        calendar.year_end_date,

        -- Fiscal year turns over on the first of fiscal_year_start_month.
        cast(
            case
                when calendar.month_of_year >= {{ fiscal_start_month }}
                    then calendar.year_number
                else calendar.year_number - 1
            end as integer
        ) as fiscal_year_number,
        cast(
            mod(calendar.month_of_year - {{ fiscal_start_month }} + 12, 12) + 1 as integer
        ) as fiscal_month_of_year,
        cast(
            (mod(calendar.month_of_year - {{ fiscal_start_month }} + 12, 12)) / 3 + 1 as integer
        ) as fiscal_quarter_of_year

    from calendar
    left join holidays
        on calendar.date_day = holidays.date_day

),

unknown_member as (

    select
        cast({{ var('unknown_member_key') }} as integer) as date_key,
        cast(null as date) as date_day,
        cast({{ var('unknown_member_key') }} as integer) as prior_year_date_key,
        cast(null as date) as prior_year_date_day,
        cast(null as integer) as day_of_week,
        cast('Unknown' as varchar(32)) as day_of_week_name,
        cast('Unk' as varchar(16)) as day_of_week_name_short,
        cast(null as integer) as day_of_month,
        cast(null as integer) as day_of_year,
        false as is_weekend,
        false as is_holiday,
        cast(null as varchar(64)) as holiday_name,
        cast(null as integer) as week_of_year,
        cast(null as integer) as iso_week_of_year,
        cast(null as date) as iso_week_start_date,
        cast(null as date) as iso_week_end_date,
        cast(null as integer) as month_of_year,
        cast('Unknown' as varchar(32)) as month_name,
        cast('Unk' as varchar(16)) as month_name_short,
        cast(null as date) as month_start_date,
        cast(null as date) as month_end_date,
        cast(null as integer) as quarter_of_year,
        cast(null as date) as quarter_start_date,
        cast(null as date) as quarter_end_date,
        cast(null as integer) as year_number,
        cast(null as date) as year_start_date,
        cast(null as date) as year_end_date,
        cast(null as integer) as fiscal_year_number,
        cast(null as integer) as fiscal_month_of_year,
        cast(null as integer) as fiscal_quarter_of_year

)

select * from enriched
union all
select * from unknown_member
