{#
    Sales geography at territory grain: territory -> country -> region, with the
    currency orders in that territory are priced in.

    Type 1, not Type 2. A territory's country and continent do not change, and
    the one geographic attribute that *does* move — which territory a customer
    belongs to — is customer history, tracked on dim_customer. Versioning this
    table as well would double-count the same change.

    The unknown member carries the sentinel key so a fact whose territory does
    not resolve still joins, and shows up as "Unknown" in a report rather than
    vanishing from a total.
#}

with regions as (

    select
        territory_id,
        sales_territory,
        country_code,
        country_name,
        region,
        currency_code
    from {{ ref('stg_regions') }}

),

keyed as (

    select
        {{ dbt_utils.generate_surrogate_key(['territory_id']) }} as region_key,
        territory_id,
        sales_territory,
        country_code,
        country_name,
        region,
        currency_code,
        false as is_unknown_member
    from regions

),

unknown_member as (

    select
        cast('{{ var('unknown_member_key') }}' as varchar(32)) as region_key,
        cast('{{ var('unknown_member_key') }}' as varchar(32)) as territory_id,
        cast('Unknown' as varchar(64)) as sales_territory,
        cast('??' as varchar(8)) as country_code,
        cast('Unknown' as varchar(64)) as country_name,
        cast('Unknown' as varchar(64)) as region,
        cast('USD' as varchar(8)) as currency_code,
        true as is_unknown_member

)

select * from keyed
union all
select * from unknown_member
