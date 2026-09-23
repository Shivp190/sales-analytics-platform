{#
    Customer dimension, SCD Type 2.

    One row per customer per version of their segment, territory, or contact
    details. The facts join on customer_id and the order date falling inside
    [valid_from, valid_to), which is what makes revenue land in the segment the
    customer actually held at the time rather than the one they hold now.

    Cohort attributes are deliberately *not* versioned. first_order_date and
    cohort_month describe the relationship as a whole, so they repeat unchanged
    across a customer's versions; a retention query can group by cohort_month
    without having to pick a version first. Customers who have never ordered
    carry nulls — they are in the base, but not in any cohort.

    See int_customer_versions for how the timeline is dated.
#}

{% set far_future = "cast('" ~ var('scd_far_future_date') ~ "' as date)" %}

with versions as (

    select * from {{ ref('int_customer_versions') }}

),

first_orders as (

    select * from {{ ref('int_customer_first_order') }}

),

joined as (

    select
        {{ dbt_utils.generate_surrogate_key(
            ['versions.customer_id', 'versions.valid_from']
        ) }} as customer_key,
        versions.customer_id,
        versions.version_number,
        versions.first_name,
        versions.last_name,
        versions.first_name || ' ' || versions.last_name as full_name,
        versions.email,
        versions.company_name,
        versions.signup_date,
        versions.segment,
        versions.acquisition_channel,
        versions.territory_id,
        versions.country_code,
        first_orders.first_order_date,
        first_orders.cohort_month,
        coalesce(first_orders.lifetime_order_count, 0) as lifetime_order_count,
        first_orders.customer_id is not null as has_ordered,
        versions.valid_from,
        versions.valid_to,
        versions.is_current,
        false as is_unknown_member
    from versions
    left join first_orders
        on versions.customer_id = first_orders.customer_id

),

unknown_member as (

    select
        cast('{{ var('unknown_member_key') }}' as varchar(32)) as customer_key,
        cast('{{ var('unknown_member_key') }}' as varchar(32)) as customer_id,
        1 as version_number,
        cast('Unknown' as varchar(64)) as first_name,
        cast('Unknown' as varchar(64)) as last_name,
        cast('Unknown' as varchar(129)) as full_name,
        cast(null as varchar(255)) as email,
        cast(null as varchar(255)) as company_name,
        cast('{{ var('warehouse_start_date') }}' as date) as signup_date,
        cast('Unknown' as varchar(32)) as segment,
        cast('Unknown' as varchar(32)) as acquisition_channel,
        cast('{{ var('unknown_member_key') }}' as varchar(32)) as territory_id,
        cast('??' as varchar(8)) as country_code,
        cast(null as date) as first_order_date,
        cast(null as date) as cohort_month,
        0 as lifetime_order_count,
        false as has_ordered,
        cast('{{ var('warehouse_start_date') }}' as date) as valid_from,
        {{ far_future }} as valid_to,
        true as is_current,
        true as is_unknown_member

)

select * from joined
union all
select * from unknown_member
