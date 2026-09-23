{#
    US federal holidays across the warehouse window, computed rather than seeded.

    The business is US-headquartered and dim_date carries one holiday flag, so
    the US federal calendar is the one that matters. Computing it from the rules
    means the model stays correct as the window moves; a seed would need
    re-cutting every time warehouse_end_date changes.

    Two rule shapes cover every federal holiday, and each is a small table joined
    to the calendar rather than a branch in code: a fixed month and day, or the
    nth weekday of a month (with -1 meaning the last).

    The nth occurrence is expressed as a day-of-month window rather than by
    dividing the day number: the nth weekday of a month is always the only one of
    its weekday landing in days 7(n-1)+1 through 7n, and the last is the only one
    in the final seven days. Arithmetic on the day number would need floor
    division — Postgres divides these as numeric, and a cast to integer rounds.

    Observed-date shifting — a Saturday holiday observed the preceding Friday —
    is deliberately not modelled: the flag marks the holiday itself, which is
    what sales seasonality responds to.

    Juneteenth became a federal holiday in June 2021, before the window opens, so
    every rule here applies across the whole span.
#}

with spine as (

    {{ dbt_utils.date_spine(
        datepart="day",
        start_date="cast('" ~ var('warehouse_start_date') ~ "' as date)",
        end_date="cast('" ~ var('warehouse_end_date') ~ "' as date) + 1"
    ) }}

),

calendar as (

    select
        cast(date_day as date) as date_day,
        cast(extract(month from date_day) as integer) as month_of_year,
        cast(extract(day from date_day) as integer) as day_of_month,
        cast(extract(isodow from date_day) as integer) as iso_weekday,
        cast(
            extract(day from (date_trunc('month', date_day) + interval '1 month - 1 day'))
            as integer
        ) as days_in_month
    from spine

),

fixed_rules as (

    select *
    from (
        values
        (1, 1, 'New Year''s Day'),
        (6, 19, 'Juneteenth'),
        (7, 4, 'Independence Day'),
        (11, 11, 'Veterans Day'),
        (12, 25, 'Christmas Day')
    ) as rules (month_of_year, day_of_month, holiday_name)

),

nth_weekday_rules as (

    select *
    from (
        values
        (1, 1, 3, 'Martin Luther King Jr. Day'),
        (2, 1, 3, 'Presidents'' Day'),
        (5, 1, -1, 'Memorial Day'),
        (9, 1, 1, 'Labor Day'),
        (10, 1, 2, 'Columbus Day'),
        (11, 4, 4, 'Thanksgiving Day')
    ) as rules (month_of_year, iso_weekday, occurrence, holiday_name)

),

fixed_holidays as (

    select
        calendar.date_day,
        fixed_rules.holiday_name
    from calendar
    inner join fixed_rules
        on calendar.month_of_year = fixed_rules.month_of_year
            and calendar.day_of_month = fixed_rules.day_of_month

),

nth_weekday_holidays as (

    select
        calendar.date_day,
        nth_weekday_rules.holiday_name
    from calendar
    inner join nth_weekday_rules
        on calendar.month_of_year = nth_weekday_rules.month_of_year
            and calendar.iso_weekday = nth_weekday_rules.iso_weekday
            and case
                when nth_weekday_rules.occurrence = -1
                    then calendar.day_of_month > calendar.days_in_month - 7
                else calendar.day_of_month
                    between (nth_weekday_rules.occurrence - 1) * 7 + 1
                    and nth_weekday_rules.occurrence * 7
            end

),

all_holidays as (

    select * from fixed_holidays
    union all
    select * from nth_weekday_holidays

)

select
    date_day,
    cast(holiday_name as varchar(64)) as holiday_name

from all_holidays
