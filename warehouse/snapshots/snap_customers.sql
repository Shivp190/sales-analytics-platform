{#
    SCD Type 2 history of customer state.

    `raw.customers` holds exactly one point in time — the loader materialises it
    from customers.csv plus the changes up to its --as-of date, and each load
    replaces the last. History therefore comes from *replaying* that timeline:
    `make replay` walks the window month by month, reloading customers at each
    step and snapshotting, so this table accumulates one version per genuine
    change. Snapshotting a single current-state load would give every customer
    exactly one version, and the SCD2 tests downstream would pass while proving
    nothing.

    Business dates, not wall clock. dbt's check strategy stamps dbt_valid_from
    with `snapshot_get_time()` unless `updated_at` is configured, and a replay
    loop runs all 44 steps within a minute or two — every version would be dated
    to the same afternoon, and Phase 6's "join the dimension version valid at
    transaction time" would be meaningless. `updated_at` is rendered straight
    into the snapshot query as a SQL expression, so pinning it to the as-of date
    dates each version to when the change actually happened.

    Outside a replay the var is unset and this falls back to the run date, so a
    plain `dbt build` still works.
#}

{% snapshot snap_customers %}

{{
    config(
        unique_key='customer_id',
        strategy='check',
        check_cols=[
            'segment',
            'territory_id',
            'country_code',
            'acquisition_channel',
            'email',
            'company_name',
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
        customer_id,
        first_name,
        last_name,
        email,
        company_name,
        signup_date,
        segment,
        acquisition_channel,
        territory_id,
        country_code

    from {{ ref('stg_customers') }}

{% endsnapshot %}
