{#
    No product may hold two versions at once. See the dim_customer counterpart —
    an overlap here fans out the fact join and double-counts both revenue and
    COGS.
#}

select
    earlier.product_id,
    earlier.valid_from as earlier_valid_from,
    earlier.valid_to as earlier_valid_to,
    later.valid_from as later_valid_from,
    later.valid_to as later_valid_to

from {{ ref('dim_product') }} as earlier
inner join {{ ref('dim_product') }} as later
    on earlier.product_id = later.product_id
        and earlier.product_key <> later.product_key
        and earlier.valid_from < later.valid_to
        and earlier.valid_to > later.valid_from
