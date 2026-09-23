{#
    Product dimension, SCD Type 2 on catalogue attributes and price.

    One row per product per period in which both its catalogue attributes and
    its price and cost held steady. The facts join on product_id and the order
    date falling inside [valid_from, valid_to), which is what lets Phase 6 value
    COGS at the cost in force when the sale happened — margin computed against
    today's cost would restate every prior month each time a supplier price moves.

    list_margin_pct is the margin implied by the list price, not realised margin:
    it ignores the order-level discount, which lives on the fact. It is here so a
    report can rank catalogue profitability without touching the fact table.

    See int_product_versions for how the catalogue and price timelines merge.
#}

{% set far_future = "cast('" ~ var('scd_far_future_date') ~ "' as date)" %}

with versions as (

    select * from {{ ref('int_product_versions') }}

),

keyed as (

    select
        {{ dbt_utils.generate_surrogate_key(['product_id', 'valid_from']) }} as product_key,
        product_id,
        version_number,
        product_name,
        category,
        subcategory,
        brand,
        launch_date,
        is_active,
        list_price_usd,
        unit_cost_usd,
        list_price_usd - unit_cost_usd as list_margin_usd,
        round((list_price_usd - unit_cost_usd) / list_price_usd, 4) as list_margin_pct,
        price_change_reason,
        valid_from,
        valid_to,
        is_current,
        false as is_unknown_member
    from versions

),

unknown_member as (

    select
        cast('{{ var('unknown_member_key') }}' as varchar(32)) as product_key,
        cast('{{ var('unknown_member_key') }}' as varchar(32)) as product_id,
        1 as version_number,
        cast('Unknown' as varchar(128)) as product_name,
        cast('Unknown' as varchar(64)) as category,
        cast('Unknown' as varchar(64)) as subcategory,
        cast('Unknown' as varchar(64)) as brand,
        cast('{{ var('warehouse_start_date') }}' as date) as launch_date,
        false as is_active,
        cast(0 as numeric(12, 2)) as list_price_usd,
        cast(0 as numeric(12, 2)) as unit_cost_usd,
        cast(0 as numeric(12, 2)) as list_margin_usd,
        cast(null as numeric(6, 4)) as list_margin_pct,
        cast('unknown_member' as varchar(64)) as price_change_reason,
        cast('{{ var('warehouse_start_date') }}' as date) as valid_from,
        {{ far_future }} as valid_to,
        true as is_current,
        true as is_unknown_member

)

select * from keyed
union all
select * from unknown_member
