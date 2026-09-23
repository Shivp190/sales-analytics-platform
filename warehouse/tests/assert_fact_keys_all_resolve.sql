{#
    PLAN.md Phase 6, condition 3: every fact foreign key resolves.

    The unknown member exists so an unresolvable reference degrades to "Unknown"
    in a report instead of dropping out of a total. On this dataset nothing
    should ever reach it: staging rejects orphan product ids and orphan return
    lines, and the dimensions cover their whole timelines. A fact row landing on
    the sentinel therefore means a dimension has a gap, not that the source is
    dirty -- which is exactly the failure this catches.

    Checked as a union across both facts so one test covers the whole star.
#}

with sales_unresolved as (

    select
        'fact_sales' as fact_name,
        order_line_id as natural_key,
        customer_key,
        product_key,
        region_key
    from {{ ref('fact_sales') }}
    where '{{ var('unknown_member_key') }}' in (customer_key, product_key, region_key)

),

returns_unresolved as (

    select
        'fact_returns' as fact_name,
        return_id as natural_key,
        customer_key,
        product_key,
        region_key
    from {{ ref('fact_returns') }}
    where '{{ var('unknown_member_key') }}' in (customer_key, product_key, region_key)

)

select * from sales_unresolved
union all
select * from returns_unresolved
