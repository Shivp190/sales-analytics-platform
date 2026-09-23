{#
    PLAN.md Phase 6, condition 2: no order line may be returned more times than
    it was sold.

    Summed across every return against the line, not per return row -- two
    partial returns that together exceed the sale are the interesting case and a
    row-by-row check would miss it.
#}

with returned as (

    select
        order_line_id,
        sum(returned_quantity) as total_returned
    from {{ ref('fact_returns') }}
    group by order_line_id

)

select
    returned.order_line_id,
    returned.total_returned,
    sales.quantity as sold_quantity

from returned
inner join {{ ref('fact_sales') }} as sales
    on returned.order_line_id = sales.order_line_id
where returned.total_returned > sales.quantity
