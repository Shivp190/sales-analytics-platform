{#
    The product SCD2 timeline: catalogue history and price history merged.

    Two independent timelines describe a product. Catalogue attributes (name,
    taxonomy, brand, active flag) change when someone edits the catalogue, and
    snap_products records that. List price and unit cost change on their own
    schedule, and product_price_history already carries them as dated periods —
    business-dated at source, so they need no snapshot.

    Merging them is an interval split, not a join: a version of the product runs
    from one boundary to the next, where a boundary is a change on *either*
    timeline. Collecting every boundary and re-joining each resulting slice to
    the version and price period covering it is correct however the two
    timelines interleave.

    The generator never moves a catalogue attribute today, so this collapses to
    the price periods — one slice per price change. That is the intended steady
    state, not a shortcut: the day a category is renamed, margin history splits
    correctly instead of silently restating every prior month.

    Price history starts at min(launch_date, warehouse_start_date) and runs to
    the far-future sentinel, so it always spans the catalogue. Its first boundary
    anchors the first catalogue version, which keeps coverage gapless.
#}

{% set far_future = "cast('" ~ var('scd_far_future_date') ~ "' as date)" %}

with price_periods as (

    select
        product_id,
        valid_from,
        valid_to,
        list_price_usd,
        unit_cost_usd,
        change_reason
    from {{ ref('stg_product_price_history') }}

),

anchors as (

    select
        product_id,
        min(valid_from) as anchor_from
    from price_periods
    group by product_id

),

catalogue as (

    select
        product_id,
        product_name,
        category,
        subcategory,
        brand,
        launch_date,
        is_active,
        cast(dbt_valid_from as date) as observed_from,
        row_number() over (
            partition by product_id order by dbt_valid_from
        ) as version_number

    from {{ ref('snap_products') }}

),

catalogue_anchored as (

    select
        catalogue.product_id,
        catalogue.product_name,
        catalogue.category,
        catalogue.subcategory,
        catalogue.brand,
        catalogue.launch_date,
        catalogue.is_active,
        case
            when catalogue.version_number = 1 then anchors.anchor_from
            else catalogue.observed_from
        end as valid_from
    from catalogue
    inner join anchors
        on catalogue.product_id = anchors.product_id

),

catalogue_ranged as (

    select
        catalogue_anchored.*,
        coalesce(
            lead(valid_from) over (partition by product_id order by valid_from),
            {{ far_future }}
        ) as valid_to
    from catalogue_anchored

),

-- Every date on which either timeline changes.
boundaries as (

    select
        product_id,
        valid_from
    from price_periods

    union

    select
        product_id,
        valid_from
    from catalogue_ranged

),

slices as (

    select
        product_id,
        valid_from,
        coalesce(
            lead(valid_from) over (partition by product_id order by valid_from),
            {{ far_future }}
        ) as valid_to
    from boundaries

),

merged as (

    select
        slices.product_id,
        catalogue_ranged.product_name,
        catalogue_ranged.category,
        catalogue_ranged.subcategory,
        catalogue_ranged.brand,
        catalogue_ranged.launch_date,
        catalogue_ranged.is_active,
        price_periods.list_price_usd,
        price_periods.unit_cost_usd,
        price_periods.change_reason as price_change_reason,
        slices.valid_from,
        slices.valid_to
    from slices
    inner join catalogue_ranged
        on slices.product_id = catalogue_ranged.product_id
            and slices.valid_from >= catalogue_ranged.valid_from
            and slices.valid_from < catalogue_ranged.valid_to
    inner join price_periods
        on slices.product_id = price_periods.product_id
            and slices.valid_from >= price_periods.valid_from
            and slices.valid_from < price_periods.valid_to

)

select
    product_id,
    row_number() over (
        partition by product_id order by valid_from
    ) as version_number,
    product_name,
    category,
    subcategory,
    brand,
    launch_date,
    is_active,
    list_price_usd,
    unit_cost_usd,
    price_change_reason,
    valid_from,
    valid_to,
    valid_to = {{ far_future }} as is_current

from merged
