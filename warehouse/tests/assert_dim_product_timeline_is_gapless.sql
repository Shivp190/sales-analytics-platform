{#
    A product's versions tile their timeline without gaps.

    Unlike customers there is no signup to anchor to: the price history starts at
    min(launch_date, warehouse_start_date) and always spans the catalogue, so the
    first version is required to begin on the product's earliest price period
    rather than on a fixed date. A gap would leave an order line unable to resolve
    a cost, and Phase 6 would silently lose its margin.
#}

with versions as (

    select
        product_id,
        version_number,
        valid_from,
        valid_to,
        lag(valid_to) over (
            partition by product_id order by valid_from
        ) as previous_valid_to
    from {{ ref('dim_product') }}
    where not is_unknown_member

),

price_starts as (

    select
        product_id,
        min(valid_from) as earliest_price_from
    from {{ ref('stg_product_price_history') }}
    group by product_id

)

select
    versions.product_id,
    versions.version_number,
    versions.valid_from,
    versions.previous_valid_to,
    price_starts.earliest_price_from
from versions
inner join price_starts
    on versions.product_id = price_starts.product_id
where
    (versions.version_number = 1 and versions.valid_from <> price_starts.earliest_price_from)
    or (versions.version_number > 1 and versions.valid_from <> versions.previous_valid_to)
