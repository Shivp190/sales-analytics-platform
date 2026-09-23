{#
    Typing and hard-rule evaluation for returns.

    The rule here is a cascade: a return whose originating order line was itself
    rejected cannot be attributed to a sale, so it is rejected too. This is not
    an injected defect — it is the downstream consequence of one, and it would
    otherwise show up as an unexplained referential failure in the fact layer.
#}

with source as (

    select * from {{ source('raw', 'returns') }}

),

typed as (

    select
        trim(return_id) as return_id,
        trim(order_line_id) as order_line_id,
        trim(order_id) as order_id,
        cast(trim(return_date) as date) as return_date,
        cast(trim(returned_quantity) as integer) as returned_quantity,
        cast(trim(refund_amount_local) as numeric(12, 2)) as refund_amount_local,
        lower(trim(reason_code)) as reason_code,
        lower(trim(item_condition)) as item_condition,
        _loaded_at as loaded_at,
        _batch_id as batch_id

    from source

),

validated as (

    select
        typed.*,
        case
            when lines.order_line_id is null then 'orphan_order_line_id'
            when typed.returned_quantity <= 0 then 'non_positive_returned_quantity'
        end as rejection_reason

    from typed
    left join {{ ref('stg_order_lines') }} as lines
        on typed.order_line_id = lines.order_line_id

)

select * from validated
