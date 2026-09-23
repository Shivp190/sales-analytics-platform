{#
    Exactly one current version per product, so "what does this cost today?" has
    exactly one answer.
#}

select
    product_id,
    count(*) as current_versions

from {{ ref('dim_product') }}
where is_current
group by product_id
having count(*) <> 1
