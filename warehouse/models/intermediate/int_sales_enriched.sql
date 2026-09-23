{#
    fact_sales with the attributes the KPI layer slices by, joined once.

    Cancelled lines are filtered here rather than in each KPI model, so the
    exclusion docs/kpi_definitions.md states once is enforced once. Anything
    reading this model is already looking at completed business.

    Month comes from dim_date rather than date_trunc on the fact: the date
    dimension is the single definition of what month a day belongs to, and the
    KPI models group on the same column Power BI will.
#}

select
    sales.order_line_id,
    sales.order_id,
    sales.customer_key,
    sales.product_key,
    sales.region_key,
    sales.date_key,

    dates.month_start_date,
    dates.year_number,
    dates.quarter_of_year,
    regions.region,
    regions.country_name,
    regions.sales_territory,
    products.category,
    products.subcategory,
    customers.customer_id,
    customers.segment,
    customers.cohort_month,
    customers.first_order_date,

    sales.quantity,
    sales.net_revenue_usd,
    sales.cogs_usd,
    sales.gross_margin_usd

from {{ ref('fact_sales') }} as sales
inner join {{ ref('dim_date') }} as dates
    on sales.date_key = dates.date_key
inner join {{ ref('dim_region') }} as regions
    on sales.region_key = regions.region_key
inner join {{ ref('dim_product') }} as products
    on sales.product_key = products.product_key
inner join {{ ref('dim_customer') }} as customers
    on sales.customer_key = customers.customer_key
where not sales.is_cancelled
