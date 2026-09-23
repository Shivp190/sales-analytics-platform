{#
    Shared column descriptions.

    The load-metadata columns appear on every staging model and mean exactly the
    same thing on each. Writing them out eleven times guarantees that the
    eleventh copy eventually drifts from the first, so they are defined once here
    and referenced with `{{ doc('...') }}`.
#}

{% docs loaded_at %}
When the row was written into the `raw` schema. Carried through staging so the
incremental facts have a high-water mark to filter on — see ADR-0002.
{% enddocs %}

{% docs batch_id %}
The ingestion batch that wrote the row. One batch spans every table in a single
`ingest` run, so this joins to `audit.load_log` to answer what else arrived at
the same time.
{% enddocs %}

{% docs source_file %}
The file the row came from. The loader clears and reloads by this value, which is
what makes a reload idempotent and lets a late-arriving delta coexist with the
main file in the same table.
{% enddocs %}

{% docs customer_id %}
Natural key of the customer. Stable across SCD Type 2 versions, so distinct
counts of customers must use this rather than a surrogate key.
{% enddocs %}

{% docs product_id %}
Natural key of the product. Stable across SCD Type 2 versions.
{% enddocs %}

{% docs order_id %}
Natural key of the order. An order has many lines, so a count of rows is not a
count of orders.
{% enddocs %}

{% docs month_start_date %}
First day of the month the row belongs to. The monthly grain is the finest the
KPI layer offers, because the dimension history behind it is observed at month
end.
{% enddocs %}

{% docs segment_at_order_time %}
Customer segment held when the order was placed, not the segment held today.
Counting distinct customers by segment can therefore exceed the company total —
57 customers have ordered under more than one. See Known limitations in
`kpi_definitions.md`.
{% enddocs %}
