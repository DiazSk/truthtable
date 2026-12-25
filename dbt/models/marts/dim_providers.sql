-- One row per provider per year, not per provider: between 2023 and 2024, 18,326 providers moved state and 6,821 changed specialty.
select
    year, provider_npi,
    any_value(state) as state, any_value(other_location) as other_location, any_value(area_type) as area_type,
    any_value(specialty) as specialty, bool_or(is_organization) as is_organization,
    case when bool_and(is_participating) then 'yes' when bool_or(is_participating) then 'mixed' else 'no' end as participates,
    count(distinct procedure_code) as procedure_codes,
    sum(services) as services,
    cast(sum(submitted_charges) as decimal(18, 4)) as submitted_charges, cast(sum(allowed_amount) as decimal(18, 4)) as allowed_amount,
    cast(sum(medicare_payment) as decimal(18, 4)) as medicare_payment, cast(sum(standardized_payment) as decimal(18, 4)) as standardized_payment
from {{ ref('fct_services') }}
group by year, provider_npi
