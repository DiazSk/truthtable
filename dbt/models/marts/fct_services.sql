{{ config(materialized='incremental', incremental_strategy='delete+insert', unique_key='year', on_schema_change='fail') }}
select
    year, provider_npi, procedure_code, place_of_service, state, other_location, area_type, specialty,
    is_organization, is_participating, is_drug, patients_in_row, services,
    submitted_charges, allowed_amount, medicare_payment, standardized_payment
from {{ ref('stg_cms__services') }}
{% if is_incremental() %}
-- CMS publishes whole years, so load the years this table lacks, plus one to replace if asked
where year not in (select distinct year from {{ this }}) {% if var('reload_year') %} or year = {{ var('reload_year') }} {% endif %}
{% endif %}
