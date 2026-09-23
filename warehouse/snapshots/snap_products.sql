{#
    SCD Type 2 history of the product catalogue.

    Catalogue attributes only — name, taxonomy, brand, active flag. Price and
    cost are deliberately absent: product_price_history.csv already carries them
    as dated [valid_from, valid_to) periods, so stg_product_price_history is the
    authoritative price timeline and needs no snapshot. dim_product merges the
    two, splitting on the boundaries of both.

    The generator never moves a catalogue attribute, so today this holds one
    version per product. That is the point: it is the safety net that makes a
    future recategorisation visible as history rather than a silent overwrite of
    every prior month's reporting.

    See snap_customers for why `updated_at` is pinned to the replay date.
#}

{% snapshot snap_products %}

{{
    config(
        unique_key='product_id',
        strategy='check',
        check_cols=[
            'product_name',
            'category',
            'subcategory',
            'brand',
            'is_active',
        ],
        updated_at=(
            "cast('"
            ~ var('snapshot_as_of', run_started_at.strftime('%Y-%m-%d'))
            ~ "' as timestamp)"
        ),
        invalidate_hard_deletes=false,
    )
}}

    select
        product_id,
        product_name,
        category,
        subcategory,
        brand,
        launch_date,
        is_active

    from {{ ref('stg_products') }}

{% endsnapshot %}
