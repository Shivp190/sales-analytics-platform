{#
    Rows that failed a hard rule. They are kept rather than dropped so the
    volume of bad data is measurable and reconcilable against the generator's
    injection manifest, instead of silently vanishing between raw and staging.
#}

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
    rejection_reason,
    source_file,
    loaded_at,
    batch_id

from base
where rejection_reason is not null
