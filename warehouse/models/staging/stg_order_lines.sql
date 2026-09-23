{{
    config(
        indexes=[
            {'columns': ['order_line_id'], 'unique': True},
            {'columns': ['order_id']},
            {'columns': ['product_id']},
        ]
    )
}}

with base as (

    select * from {{ ref('base_order_lines') }}

)

select
    order_line_id,
    order_id,
    line_number,
    product_id,
    quantity,
    unit_price_local,
    gross_amount_local,
    discount_amount_local,
    net_amount_local,
    source_file,
    loaded_at,
    batch_id

from base
where rejection_reason is null
