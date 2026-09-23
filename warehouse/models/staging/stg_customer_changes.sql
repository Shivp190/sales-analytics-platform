with source as (

    select * from {{ source('raw', 'customer_changes') }}

),

cleaned as (

    select
        trim(change_id) as change_id,
        trim(customer_id) as customer_id,
        cast(trim(changed_at) as date) as changed_at,
        trim(field_name) as field_name,
        trim(old_value) as old_value,
        trim(new_value) as new_value,
        _loaded_at as loaded_at,
        _batch_id as batch_id

    from source

)

select * from cleaned
