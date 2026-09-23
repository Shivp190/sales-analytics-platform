{#
    No customer may hold two versions at once.

    The load-bearing SCD2 guarantee: if two ranges for one customer overlap, a
    fact joining by order date fans out and revenue is double-counted. Ranges are
    half-open, so touching endpoints (one version's valid_to equal to the next's
    valid_from) are not an overlap.
#}

select
    earlier.customer_id,
    earlier.valid_from as earlier_valid_from,
    earlier.valid_to as earlier_valid_to,
    later.valid_from as later_valid_from,
    later.valid_to as later_valid_to

from {{ ref('dim_customer') }} as earlier
inner join {{ ref('dim_customer') }} as later
    on earlier.customer_id = later.customer_id
        and earlier.customer_key <> later.customer_key
        and earlier.valid_from < later.valid_to
        and earlier.valid_to > later.valid_from
