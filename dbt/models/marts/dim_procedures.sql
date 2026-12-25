-- One row per code per year: 20 codes change their drug flag between years, and 52 their description.
select year, procedure_code, max(procedure_description) as description, bool_or(is_drug) as is_drug
from {{ ref('stg_cms__services') }}
group by year, procedure_code
