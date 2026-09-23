{{
    config(indexes=[{'columns': ['rate_date', 'quote_currency']}])
}}

{#
    A complete daily FX spine.

    The ECB publishes on business days only, so raw.fx_rates has weekend and
    holiday gaps. Orders happen every day, so joining raw rates directly would
    silently drop roughly two days in seven. Here each currency's last published
    rate is carried forward onto every calendar day — which is also what a
    finance team does in practice.

    Postgres has no `ignore nulls` window frame, so the carry-forward uses the
    standard trick: a running count of non-null rates forms a group id, and the
    first value within each group is the rate to carry.
#}

{#
    The spine starts before the warehouse window so the carry-forward has a
    published rate to seed from: 2023-01-01 is a holiday with no rate of its
    own, and a spine starting there would leave the first day null. The lead-in
    is trimmed off at the end.
#}
{% set fill_lead_in_days = 45 %}

with spine as (

    {{ dbt_utils.date_spine(
        datepart="day",
        start_date="cast('" ~ var('warehouse_start_date') ~ "' as date) - " ~ fill_lead_in_days,
        end_date="cast('" ~ var('warehouse_end_date') ~ "' as date) + 1"
    ) }}

),

published as (

    select
        cast(trim(rate_date) as date) as rate_date,
        upper(trim(base_currency)) as base_currency,
        upper(trim(quote_currency)) as quote_currency,
        cast(trim(rate) as numeric(18, 8)) as rate
    from {{ source('raw', 'fx_rates') }}

),

currencies as (

    select distinct
        base_currency,
        quote_currency
    from published

),

-- The base currency always converts to itself at par, and is never published.
par as (

    select distinct
        base_currency,
        base_currency as quote_currency
    from published

),

all_currencies as (

    select * from currencies
    union
    select * from par

),

spine_currencies as (

    select
        cast(spine.date_day as date) as rate_date,
        all_currencies.base_currency,
        all_currencies.quote_currency
    from spine
    cross join all_currencies

),

joined as (

    select
        spine_currencies.rate_date,
        spine_currencies.base_currency,
        spine_currencies.quote_currency,
        case
            when spine_currencies.quote_currency = spine_currencies.base_currency
                then cast(1 as numeric(18, 8))
            else published.rate
        end as published_rate
    from spine_currencies
    left join published
        on spine_currencies.rate_date = published.rate_date
            and spine_currencies.base_currency = published.base_currency
            and spine_currencies.quote_currency = published.quote_currency

),

grouped as (

    select
        joined.*,
        count(published_rate) over (
            partition by base_currency, quote_currency
            order by rate_date
            rows between unbounded preceding and current row
        ) as fill_group
    from joined

),

filled as (

    select
        rate_date,
        base_currency,
        quote_currency,
        published_rate,
        first_value(published_rate) over (
            partition by base_currency, quote_currency, fill_group
            order by rate_date
            rows between unbounded preceding and current row
        ) as rate,
        published_rate is null as is_carried_forward
    from grouped

)

select
    rate_date,
    base_currency,
    quote_currency,
    rate,
    is_carried_forward

from filled
where rate_date >= cast('{{ var('warehouse_start_date') }}' as date)
