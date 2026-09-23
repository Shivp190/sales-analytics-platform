{{
    config(indexes=[{'columns': ['customer_id'], 'unique': True}])
}}

with source as (

    select * from {{ source('raw', 'customers') }}

),

ranked as (

    select
        source.*,
        -- Newest batch wins; within a file the earliest row wins, so a
        -- replayed duplicate never overrides the original. Ordering on
        -- _loaded_at alone is a total tie: every row in a batch shares it.
        row_number() over (
            partition by trim(customer_id)
            order by _loaded_at desc, _source_row_number asc
        ) as row_num
    from source

),

deduplicated as (

    select * from ranked
    where row_num = 1

),

cleaned as (

    select
        trim(customer_id) as customer_id,
        trim(first_name) as first_name,
        trim(last_name) as last_name,
        -- Emails arrive upper-cased and space-padded; blanks are genuinely
        -- missing rather than empty, so they become null here.
        nullif(lower(trim(email)), '') as email,
        nullif(trim(company_name), '') as company_name,
        cast(trim(signup_date) as date) as signup_date,
        -- Not initcap'd: segment is a controlled vocabulary carrying no
        -- injected casing defect, and initcap would turn SMB into Smb.
        trim(segment) as segment,
        trim(acquisition_channel) as acquisition_channel,
        trim(territory_id) as territory_id,
        upper(trim(country_code)) as country_code,
        _loaded_at as loaded_at,
        _batch_id as batch_id

    from deduplicated

)

select * from cleaned
