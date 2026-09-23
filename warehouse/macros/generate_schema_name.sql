{#
    Use the configured schema name verbatim instead of dbt's default of
    prefixing it with the target schema. The warehouse's schemas (staging,
    intermediate, marts, kpi) are created by docker/initdb and referenced by
    name in grants and in Power BI, so `analytics_staging` would break both.
#}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if custom_schema_name is none -%}
        {{ target.schema }}
    {%- else -%}
        {{ custom_schema_name | trim }}
    {%- endif -%}
{%- endmacro %}
