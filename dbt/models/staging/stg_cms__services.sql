-- One place that turns CMS codes into words and per-service averages into totals.
with src as (
    select *, cast(trunc(try_cast(Rndrng_Prvdr_RUCA as double)) as integer) as ruca
    from {{ source('cms', 'physician_by_provider_service') }}
)
select
    src.year,
    Rndrng_NPI as provider_npi,
    HCPCS_Cd as procedure_code,
    HCPCS_Desc as procedure_description,
    case Place_Of_Srvc when 'F' then 'facility' when 'O' then 'office' end as place_of_service,
    case when loc.is_state then loc.code end as state,
    case when not loc.is_state then loc.code end as other_location,
    case when ruca between 1 and 3 then 'urban' when ruca between 4 and 10 then 'rural' else 'unknown' end as area_type,
    Rndrng_Prvdr_Type as specialty,
    Rndrng_Prvdr_Ent_Cd = 'O' as is_organization,
    Rndrng_Prvdr_Mdcr_Prtcptg_Ind = 'Y' as is_participating,
    HCPCS_Drug_Ind = 'Y' as is_drug,
    Tot_Benes as patients_in_row,
    Tot_Srvcs as services,
    cast(Avg_Sbmtd_Chrg * Tot_Srvcs as decimal(18, 4)) as submitted_charges,
    cast(Avg_Mdcr_Alowd_Amt * Tot_Srvcs as decimal(18, 4)) as allowed_amount,
    cast(Avg_Mdcr_Pymt_Amt * Tot_Srvcs as decimal(18, 4)) as medicare_payment,
    cast(Avg_Mdcr_Stdzd_Amt * Tot_Srvcs as decimal(18, 4)) as standardized_payment
from src
left join {{ ref('dim_locations') }} as loc on loc.code = src.Rndrng_Prvdr_State_Abrvtn
