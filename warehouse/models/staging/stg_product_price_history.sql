{{
    config(indexes=[{'columns': ['product_id']}])
}}

with source as (

    select * from {{ source('raw', 'product_price_history') }}

),

cleaned as (

    select
        trim(product_id) as product_id,
        cast(trim(valid_from) as date) as valid_from,
        cast(trim(valid_to) as date) as valid_to,
        cast(trim(list_price_usd) as numeric(12, 2)) as list_price_usd,
        cast(trim(unit_cost_usd) as numeric(12, 2)) as unit_cost_usd,
        trim(change_reason) as change_reason,
        _loaded_at as loaded_at,
        _batch_id as batch_id

    from source

)

select * from cleaned
