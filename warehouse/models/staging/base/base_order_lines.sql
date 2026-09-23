{#
    Typing, dedupe, and hard-rule evaluation for order lines, shared by
    stg_order_lines and stg_order_lines_rejected so the two can never disagree
    about what counts as a bad row.

    Hard rules, in priority order:
      1. quantity must be positive
      2. product_id must exist in the catalogue

    Rows are labelled here, not dropped; the two consuming models split on
    rejection_reason.
#}

with source as (

    select * from {{ source('raw', 'order_lines') }}

),

ranked as (

    -- Replayed batches duplicate whole rows, order_line_id included.
    select
        source.*,
        -- Newest batch wins; within a file the earliest row wins, so a
        -- replayed duplicate never overrides the original. Ordering on
        -- _loaded_at alone is a total tie: every row in a batch shares it.
        row_number() over (
            partition by trim(order_line_id)
            order by _loaded_at desc, _source_row_number asc
        ) as row_num
    from source

),

deduplicated as (

    select * from ranked
    where row_num = 1

),

typed as (

    select
        trim(order_line_id) as order_line_id,
        trim(order_id) as order_id,
        cast(trim(line_number) as integer) as line_number,
        trim(product_id) as product_id,
        cast(trim(quantity) as integer) as quantity,
        cast(trim(unit_price_local) as numeric(12, 2)) as unit_price_local,
        cast(trim(gross_amount_local) as numeric(12, 2)) as gross_amount_local,
        cast(trim(discount_amount_local) as numeric(12, 2)) as discount_amount_local,
        cast(trim(net_amount_local) as numeric(12, 2)) as net_amount_local,
        _source_file as source_file,
        _loaded_at as loaded_at,
        _batch_id as batch_id

    from deduplicated

),

validated as (

    select
        typed.*,
        case
            when typed.quantity <= 0 then 'negative_quantity'
            when products.product_id is null then 'orphan_product_id'
        end as rejection_reason

    from typed
    left join {{ ref('stg_products') }} as products
        on typed.product_id = products.product_id

)

select * from validated
