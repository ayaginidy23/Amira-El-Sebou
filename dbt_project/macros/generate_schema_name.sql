{#
  By default dbt names custom schemas "<target>_<custom>" (e.g. gold_staging).
  This macro makes dbt use the custom schema name exactly as written:
  staging models -> schema "staging", marts -> schema "gold".
#}
{% macro generate_schema_name(custom_schema_name, node) -%}
    {%- if custom_schema_name is none -%}
        {{ target.schema }}
    {%- else -%}
        {{ custom_schema_name | trim }}
    {%- endif -%}
{%- endmacro %}