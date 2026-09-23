{#
    Exactly one current version per customer.

    Zero means "who is this customer now?" has no answer; more than one means a
    report filtered to is_current double-counts them.
#}

select
    customer_id,
    count(*) as current_versions

from {{ ref('dim_customer') }}
where is_current
group by customer_id
having count(*) <> 1
