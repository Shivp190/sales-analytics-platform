with source as (

    select * from {{ source('raw', 'regions') }}

),

renamed as (

    select
        trim(territory_id) as territory_id,
        trim(sales_territory) as sales_territory,
        upper(trim(country_code)) as country_code,
        trim(country_name) as country_name,
        trim(region) as region,
        upper(trim(currency_code)) as currency_code,
        _loaded_at as loaded_at,
        _batch_id as batch_id

    from source

)

select * from renamed
