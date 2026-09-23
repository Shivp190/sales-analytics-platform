{#
    dim_date holds every day of the warehouse window and nothing outside it.

    A missing day silently drops a day of orders from every report built on the
    date table, which is the kind of gap nobody notices until a month total is
    queried twice and disagrees.
#}

with bounds as (

    select
        cast('{{ var('warehouse_start_date') }}' as date) as window_start,
        cast('{{ var('warehouse_end_date') }}' as date) as window_end

),

actual as (

    select
        min(date_day) as first_day,
        max(date_day) as last_day,
        count(*) as day_count,
        count(distinct date_day) as distinct_days
    from {{ ref('dim_date') }}
    where date_key <> {{ var('unknown_member_key') }}

)

select
    actual.first_day,
    actual.last_day,
    actual.day_count,
    actual.distinct_days,
    bounds.window_start,
    bounds.window_end
from actual
cross join bounds
where
    actual.first_day <> bounds.window_start
    or actual.last_day <> bounds.window_end
    or actual.distinct_days <> actual.day_count
    or actual.day_count <> (bounds.window_end - bounds.window_start) + 1
