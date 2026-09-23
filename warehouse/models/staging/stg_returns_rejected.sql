with base as (

    select * from {{ ref('base_returns') }}

)

select
    return_id,
    order_line_id,
    order_id,
    return_date,
    returned_quantity,
    refund_amount_local,
    reason_code,
    item_condition,
    rejection_reason,
    loaded_at,
    batch_id

from base
where rejection_reason is not null
