{# Use the schema as written ("medicare"), not dbt's default "main_medicare": agents and people both read it. #}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {{ custom_schema_name | trim if custom_schema_name else target.schema }}
{%- endmacro %}
