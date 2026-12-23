{#
    Returns at returned-order-line grain: one row per return, linked to the sale
    it came from.

    **It carries the sale's dimension keys, not its own lookups.** Return rate is
    defined by order-date cohort — returned units over units sold in the period
    the sale happened — so the return has to inherit customer_key, product_key
    and region_key from the originating line in fact_sales. Re-resolving them at
    return_date would put the numerator and denominator of that ratio in
    different periods and on possibly different dimension versions.
    return_date_key sits alongside order_date_key so the same table also answers
    "what came back this month".

    **The refund converts at return date.** That is when the cash actually moved,
    which is the figure that reconciles to a bank statement. It does mean refund
    and revenue for one line can use different rates when FX has drifted between
    the sale and the return; the local amounts are carried so that difference
    stays inspectable rather than silently absorbed.

    **The incremental filter watches the sale, not just the return.** A return
    whose order line was withheld in a late batch is rejected as an orphan by
    staging until that batch lands, and it keeps its original load timestamp
    throughout. Filtering on the return's own loaded_at would therefore skip it
    forever -- the sale's arrival is what makes the return newly eligible, so the
    high-water mark is the later of the two.
#}

{{
    config(
        materialized='incremental',
        unique_key='return_id',
        incremental_strategy='merge',
        on_schema_change='append_new_columns',
        indexes=[
            {'columns': ['return_id'], 'unique': True},
            {'columns': ['order_line_id']},
            {'columns': ['return_date_key']},
            {'columns': ['order_date_key']},
            {'columns': ['customer_key']},
            {'columns': ['product_key']},
        ]
    )
}}

with returns as (

    select * from {{ ref('stg_returns') }}

),

sales as (

    select
        order_line_id,
        order_id,
        date_key,
        customer_key,
        product_key,
        region_key,
        currency_code,
        quantity,
        net_revenue_usd,
        is_cancelled,
        warehouse_loaded_at
    from {{ ref('fact_sales') }}

),

joined as (

    select
        returns.return_id,
        returns.order_line_id,
        returns.return_date,
        returns.returned_quantity,
        returns.refund_amount_local,
        returns.reason_code,
        returns.item_condition,
        sales.order_id,
        sales.date_key as order_date_key,
        sales.customer_key,
        sales.product_key,
        sales.region_key,
        sales.currency_code,
        sales.quantity as sold_quantity,
        sales.net_revenue_usd as sale_net_revenue_usd,
        sales.is_cancelled,
        greatest(returns.loaded_at, sales.warehouse_loaded_at) as warehouse_loaded_at

    from returns
    inner join sales
        on returns.order_line_id = sales.order_line_id

),

new_rows as (

    select * from joined
    {% if is_incremental() %}
        where joined.warehouse_loaded_at > (
                select coalesce(max(existing.warehouse_loaded_at), cast('1900-01-01' as timestamp))
                from {{ this }} as existing
            )
    {% endif %}

),

converted as (

    select
        new_rows.*,
        fx.rate as fx_rate,
        cast(round(new_rows.refund_amount_local / fx.rate, 2) as numeric(12, 2)) as refund_usd
    from new_rows
    left join {{ ref('stg_fx_rates') }} as fx
        on new_rows.return_date = fx.rate_date
            and new_rows.currency_code = fx.quote_currency

)

select
    {{ dbt_utils.generate_surrogate_key(['return_id']) }} as return_key,
    return_id,
    order_line_id,
    order_id,

    cast(to_char(return_date, 'YYYYMMDD') as integer) as return_date_key,
    order_date_key,
    customer_key,
    product_key,
    region_key,

    return_date,
    reason_code,
    item_condition,

    returned_quantity,
    sold_quantity,
    currency_code,
    fx_rate,
    refund_amount_local,
    refund_usd,
    sale_net_revenue_usd,
    is_cancelled,

    warehouse_loaded_at

from converted
