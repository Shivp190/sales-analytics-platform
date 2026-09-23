{#
    Sales at order-line grain: one row per clean order line.

    Every measure is carried twice — once in the currency the sale was priced in
    and once in USD — because the local amount is what the source system says
    happened and the USD amount is what the business reports on. Keeping both
    means a reconciliation can always go back to the source figure.

    Three things make this more than a join:

    **The SCD2 lookups are dated.** dim_customer and dim_product are joined on
    the natural key *and* the order date falling inside [valid_from, valid_to),
    so a sale lands on the customer's segment and the product's cost as they
    stood that day. Valuing COGS at today's cost would restate every prior
    month's margin each time a supplier price moved, which is the entire reason
    those dimensions are Type 2. dim_region is Type 1 and needs no date: the
    order already carries the territory in force when it was placed.

    **FX is a join, not a constant.** The generator prices in local currency and
    never bakes in a rate, so converting is genuinely the warehouse's job.
    stg_fx_rates quotes units of local per USD, so USD = local / rate, and the
    rate used is the one for the order date.

    **Cancelled orders are still facts.** They are flagged, not dropped. The
    table is a record of what happened, and what counts as revenue is a KPI-layer
    decision — see docs/kpi_definitions.md. Dropping them here would also break
    the reconciliation test, which compares this table against all of cleaned
    staging.
#}

{{
    config(
        materialized='incremental',
        unique_key='order_line_id',
        incremental_strategy='merge',
        on_schema_change='append_new_columns',
        indexes=[
            {'columns': ['order_line_id'], 'unique': True},
            {'columns': ['date_key']},
            {'columns': ['customer_key']},
            {'columns': ['product_key']},
            {'columns': ['region_key']},
            {'columns': ['order_id']},
        ]
    )
}}

with order_lines as (

    select * from {{ ref('stg_order_lines') }}

),

orders as (

    select * from {{ ref('stg_orders') }}

),

joined as (

    select
        order_lines.order_line_id,
        order_lines.order_id,
        order_lines.line_number,
        order_lines.product_id,
        order_lines.quantity,
        order_lines.unit_price_local,
        order_lines.gross_amount_local,
        order_lines.discount_amount_local,
        order_lines.net_amount_local,
        orders.customer_id,
        orders.order_date,
        orders.territory_id,
        orders.currency_code,
        orders.order_channel,
        orders.order_status,
        orders.is_late_arriving,
        -- The high-water mark for the incremental load. A late-arriving record
        -- has an old order_date but a new load timestamp, so this is what the
        -- next run filters on -- see ADR-0002.
        greatest(order_lines.loaded_at, orders.loaded_at) as warehouse_loaded_at

    from order_lines
    inner join orders
        on order_lines.order_id = orders.order_id

),

-- Filtered after the join, not before: a row is new to the fact if *either* the
-- line or its order header arrived since the last run.
new_rows as (

    select * from joined
    {% if is_incremental() %}
        where joined.warehouse_loaded_at > (
                select coalesce(max(existing.warehouse_loaded_at), cast('1900-01-01' as timestamp))
                from {{ this }} as existing
            )
    {% endif %}

),

valued as (

    select
        new_rows.*,
        fx.rate as fx_rate,
        customers.customer_key,
        products.product_key,
        products.unit_cost_usd,
        regions.region_key

    from new_rows
    left join {{ ref('stg_fx_rates') }} as fx
        on new_rows.order_date = fx.rate_date
            and new_rows.currency_code = fx.quote_currency
    left join {{ ref('dim_customer') }} as customers
        on new_rows.customer_id = customers.customer_id
            and new_rows.order_date >= customers.valid_from
            and new_rows.order_date < customers.valid_to
    left join {{ ref('dim_product') }} as products
        on new_rows.product_id = products.product_id
            and new_rows.order_date >= products.valid_from
            and new_rows.order_date < products.valid_to
    left join {{ ref('dim_region') }} as regions
        on new_rows.territory_id = regions.territory_id

),

converted as (

    select
        valued.*,
        cast(round(gross_amount_local / fx_rate, 2) as numeric(12, 2)) as gross_amount_usd,
        cast(round(discount_amount_local / fx_rate, 2) as numeric(12, 2))
            as discount_amount_usd,
        cast(round(net_amount_local / fx_rate, 2) as numeric(12, 2)) as net_revenue_usd,
        cast(round(quantity * unit_cost_usd, 2) as numeric(12, 2)) as cogs_usd
    from valued

)

select
    {{ dbt_utils.generate_surrogate_key(['order_line_id']) }} as sales_key,
    order_line_id,
    order_id,
    line_number,

    cast(to_char(order_date, 'YYYYMMDD') as integer) as date_key,
    coalesce(customer_key, '{{ var('unknown_member_key') }}') as customer_key,
    coalesce(product_key, '{{ var('unknown_member_key') }}') as product_key,
    coalesce(region_key, '{{ var('unknown_member_key') }}') as region_key,

    order_date,
    order_status,
    order_status = 'cancelled' as is_cancelled,
    order_channel,
    is_late_arriving,

    quantity,
    currency_code,
    fx_rate,
    unit_price_local,
    gross_amount_local,
    discount_amount_local,
    net_amount_local,

    gross_amount_usd,
    discount_amount_usd,
    net_revenue_usd,
    cogs_usd,
    net_revenue_usd - cogs_usd as gross_margin_usd,

    warehouse_loaded_at

from converted
