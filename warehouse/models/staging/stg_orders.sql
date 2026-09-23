{{
    config(
        indexes=[
            {'columns': ['order_id'], 'unique': True},
            {'columns': ['customer_id']},
            {'columns': ['order_date']},
        ]
    )
}}

with source as (

    select * from {{ source('raw', 'orders') }}

),

ranked as (

    select
        source.*,
        -- Newest batch wins; within a file the earliest row wins, so a
        -- replayed duplicate never overrides the original. Ordering on
        -- _loaded_at alone is a total tie: every row in a batch shares it.
        row_number() over (
            partition by trim(order_id)
            order by _loaded_at desc, _source_row_number asc
        ) as row_num
    from source

),

deduplicated as (

    select * from ranked
    where row_num = 1

),

cleaned as (

    select
        trim(order_id) as order_id,
        trim(customer_id) as customer_id,
        cast(trim(order_date) as date) as order_date,
        cast(trim(order_timestamp) as timestamp) as order_timestamp,
        cast(trim(record_created_at) as timestamp) as record_created_at,
        trim(territory_id) as territory_id,
        upper(trim(country_code)) as country_code,
        upper(trim(currency_code)) as currency_code,
        trim(order_channel) as order_channel,
        cast(trim(discount_pct) as numeric(6, 4)) as discount_pct,
        lower(trim(order_status)) as order_status,
        _source_file as source_file,
        _loaded_at as loaded_at,
        _batch_id as batch_id

    from deduplicated

),

flagged as (

    select
        cleaned.*,
        -- The record landed this long after the sale actually happened.
        cast(record_created_at as date) - order_date as record_lag_days,
        (cast(record_created_at as date) - order_date)
        > {{ var('late_arrival_threshold_days') }} as is_late_arriving

    from cleaned

)

select * from flagged
