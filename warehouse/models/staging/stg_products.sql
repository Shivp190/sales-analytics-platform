{{
    config(indexes=[{'columns': ['product_id'], 'unique': True}])
}}

with source as (

    select * from {{ source('raw', 'products') }}

),

ranked as (

    -- The catalogue is reloaded whole each batch; keep the most recent row per
    -- product so a replayed load cannot fan out downstream joins.
    select
        source.*,
        -- Newest batch wins; within a file the earliest row wins, so a
        -- replayed duplicate never overrides the original. Ordering on
        -- _loaded_at alone is a total tie: every row in a batch shares it.
        row_number() over (
            partition by trim(product_id)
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
        trim(product_id) as product_id,
        trim(product_name) as product_name,
        -- Category and brand carry injected casing and whitespace defects;
        -- without this every group-by would split one category into several.
        initcap(lower(trim(category))) as category,
        initcap(lower(trim(subcategory))) as subcategory,
        initcap(lower(trim(brand))) as brand,
        cast(trim(launch_date) as date) as launch_date,
        cast(trim(is_active) as boolean) as is_active,
        _loaded_at as loaded_at,
        _batch_id as batch_id

    from deduplicated

)

select * from cleaned
